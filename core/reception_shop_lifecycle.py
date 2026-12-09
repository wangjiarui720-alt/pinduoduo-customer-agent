"""Quiesce and forget one owned shop, preserving uncertain deliveries/files.

No Qt, account login, message sender or recursive deletion lives here. The UI
injects exact-session lifecycle callbacks. ``shutdown_state(sid)`` must prove
the business runtime AND transport observers have stopped, including pending
callbacks and any uncertain submitted message. ``source_stopped`` must not be
inferred merely from a business switch being off. ``close_browser(sid)`` returns
exact True only after that owned page/profile is fully released. Neither this
class nor callbacks should select another customer's page during deletion.

Profile archival is optional and reversible. If requested, the only permitted
archive root is <workspace>/runtime/shop_archive. Only the registry-owned
<profile_root>/<platform>/<sid> directory moves; symlinks/junctions, alternate
profile/cache paths and paths outside the workspace are refused. No recursive
delete is used. Registry deletion uses a fresh compare-and-swap record.
"""
from __future__ import annotations

from collections.abc import Mapping
import logging
import os
from pathlib import Path
import re
import threading
import time
import uuid


_LOG = logging.getLogger(__name__)


_FALSE_PROOFS = ("enabled", "pending", "in_flight", "unverified_dispatch", "stop_unverified")


def _inside(path, parent):
    try:
        path.relative_to(parent)
        return path != parent
    except ValueError:
        return False


def _no_reparse(path):
    """Check each existing lexical ancestor without following link targets."""
    for item in (path, *path.parents):
        try:
            info = os.lstat(item)
        except FileNotFoundError:
            continue
        if (item.is_symlink() or getattr(info, "st_file_attributes", 0) & 0x400
                or getattr(item, "is_junction", lambda: False)()):
            raise ValueError("PROFILE_REPARSE_POINT")


class ReceptionShopLifecycle:
    def __init__(self, registry, *, pause_shop, shutdown_state, close_browser,
                 clear_local_state, workspace_root=None, archive_root=None):
        if not all(callable(getattr(registry, method, None)) for method in ("get", "remove")):
            raise ValueError("shop_lifecycle_registry_required")
        if not all(callable(callback) for callback in
                   (pause_shop, shutdown_state, close_browser, clear_local_state)):
            raise ValueError("shop_lifecycle_callbacks_required")
        if not hasattr(registry, "profile_root") or not hasattr(registry, "path"):
            raise ValueError("shop_lifecycle_owned_paths_required")
        self.registry = registry
        self.pause_shop, self.shutdown_state = pause_shop, shutdown_state
        self.close_browser, self.clear_local_state = close_browser, clear_local_state
        self.workspace_root = Path(workspace_root or Path(registry.path).parent.parent).expanduser().absolute()
        _no_reparse(self.workspace_root)
        self.workspace_root = self.workspace_root.resolve()
        self.profile_root = Path(registry.profile_root).expanduser().absolute()
        _no_reparse(self.profile_root)
        self.profile_root = self.profile_root.resolve()
        registry_path = Path(registry.path).expanduser().absolute()
        _no_reparse(registry_path)
        if (not _inside(self.profile_root, self.workspace_root)
                or not _inside(registry_path.resolve(), self.workspace_root)):
            raise ValueError("shop_lifecycle_paths_outside_workspace")
        self.archive_root = None
        if archive_root is not None:
            candidate = Path(archive_root).expanduser().absolute()
            _no_reparse(candidate)
            candidate = candidate.resolve()
            allowed = self.workspace_root / "runtime" / "shop_archive"
            if (candidate != allowed or _inside(candidate, self.profile_root)
                    or _inside(self.profile_root, candidate) or candidate == self.profile_root):
                raise ValueError("shop_lifecycle_archive_root_invalid")
            self.archive_root = candidate
        self._owner, self._busy, self._pending_cleanup = threading.get_ident(), set(), {}

    @staticmethod
    def _result(status, reason, *, deleted=False, retryable=False, archive=None):
        return {"status": status, "reason": reason, "deleted": deleted, "retryable": retryable,
                "profile_archived": archive is not None, "archive_path": str(archive) if archive else None,
                "can_send": False}

    def _profile_path(self, sid, record):
        if (not isinstance(record, Mapping) or record.get("session_id") != sid
                or type(record.get("platform")) is not str
                or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", record["platform"])):
            raise ValueError("SESSION_UNVERIFIED")
        base = self.profile_root / record["platform"] / sid
        if not _inside(base, self.profile_root):
            raise ValueError("PROFILE_PATH_UNVERIFIED")
        for key, leaf in (("profile_dir", "storage"), ("cache_dir", "cache")):
            raw = record.get(key)
            if type(raw) is not str:
                raise ValueError("PROFILE_PATH_UNVERIFIED")
            path = Path(raw)
            _no_reparse(path)
            expected = base / leaf
            if not path.is_absolute() or path != expected or path.resolve() != expected:
                raise ValueError("PROFILE_PATH_UNVERIFIED")
        _no_reparse(base)
        if base.exists() and not base.is_dir():
            raise ValueError("PROFILE_PATH_UNVERIFIED")
        return base

    def _archive(self, sid, record, base):
        if self.archive_root is None or not base.exists():
            return None
        parent = self.archive_root / record["platform"]
        _no_reparse(parent)
        parent.mkdir(parents=True, exist_ok=True)
        _no_reparse(parent)
        destination = parent / (sid + "-" + uuid.uuid4().hex)
        _no_reparse(base)
        _no_reparse(destination)
        if not _inside(base, self.profile_root) or not _inside(destination, self.archive_root):
            raise ValueError("PROFILE_PATH_UNVERIFIED")
        # QtWebEngine 释放 profile 的 SQLite 句柄是异步的，且 named profile
        # 的 Chromium 存储在本进程生命周期内可能一直被占用，Windows 下重命名
        # 目录会报 PermissionError(WinError 5)。先短窗口重试，仍失败则放弃
        # 归档（best-effort）：profile 目录留原地，注册表移除继续，店铺照常
        # 删除；遗留目录不会再有店铺引用，可在下次启动时清理。
        for attempt in range(10):
            try:
                os.replace(base, destination)
                return destination
            except OSError:  # PermissionError / WinError 32 共享违例
                time.sleep(0.5)
        _LOG.warning("shop_lifecycle_archive_skipped_locked sid=%s base=%s", sid, base)
        return None

    def _restore_archive(self, base, archive):
        if archive is None:
            return True
        try:
            _no_reparse(base)
            _no_reparse(archive)
            if base.exists() or not archive.is_dir() or not _inside(archive, self.archive_root):
                return False
            os.replace(archive, base)
            return True
        except Exception:
            return False

    def _clear(self, sid, archive):
        try:
            if self.clear_local_state(sid) is not True:
                raise ValueError("local_cleanup_pending")
        except Exception:
            self._pending_cleanup[sid] = archive
            return self._result("DELETED_LOCAL_CLEANUP_PENDING", "LOCAL_CLEANUP_PENDING",
                                deleted=True, retryable=True, archive=archive)
        self._pending_cleanup.pop(sid, None)
        return self._result("DELETED", "SHOP_DELETED", deleted=True, archive=archive)

    def delete(self, sid):
        if threading.get_ident() != self._owner:
            raise RuntimeError("shop_lifecycle_owner_thread_required")
        if type(sid) is not str or not re.fullmatch(r"[0-9a-f]{32}", sid):
            return self._result("BLOCKED", "SESSION_UNVERIFIED")
        if sid in self._busy:
            return self._result("BLOCKED", "DELETE_IN_PROGRESS", retryable=True)
        self._busy.add(sid)
        try:
            return self._delete_once(sid)
        finally:
            self._busy.discard(sid)

    def _delete_once(self, sid):
        try:
            record = self.registry.get(sid)
            if record is None:
                if sid in self._pending_cleanup:
                    return self._clear(sid, self._pending_cleanup[sid])
                return self._result("NOT_FOUND", "SESSION_NOT_FOUND")
            if sid in self._pending_cleanup:
                return self._result("BLOCKED", "REGISTRY_REPLACED")
            base = self._profile_path(sid, record)
        except Exception:
            return self._result("BLOCKED", "PROFILE_OR_REGISTRY_UNVERIFIED")
        try:
            self.pause_shop(sid)
            state = self.shutdown_state(sid)
            if not isinstance(state, Mapping) or any(state.get(key) is not False for key in _FALSE_PROOFS):
                return self._result("BLOCKED", "STOP_OR_DELIVERY_UNVERIFIED", retryable=True)
            if state.get("source_stopped") is not True:
                return self._result("BLOCKED", "SOURCE_CLEANUP_PENDING", retryable=True)
            if self.close_browser(sid) is not True:
                return self._result("BLOCKED", "BROWSER_CLOSE_PENDING", retryable=True)
        except Exception:
            return self._result("BLOCKED", "STOP_OR_BROWSER_CLOSE_FAILED", retryable=True)
        archive = None
        try:
            # Re-read after stop/policy writes and browser closure. A different
            # path or identity is not the record whose lifecycle was stopped.
            current = self.registry.get(sid)
            if (not isinstance(current, Mapping) or self._profile_path(sid, current) != base
                    or any(current.get(key) != record.get(key) for key in
                        ("session_id", "platform", "shop_id", "user_id", "identity_verified", "legacy_account"))):
                return self._result("BLOCKED", "REGISTRY_REPLACED", retryable=True)
            archive = self._archive(sid, current, base)
            removed = self.registry.remove(sid, expected=current)
            if removed is None:
                raise ValueError("registry_removed_elsewhere")
        except Exception as error:
            _LOG.warning("shop_lifecycle_archive_or_commit_failed sid=%s error=%s: %s",
                         sid, type(error).__name__, error)
            if not self._restore_archive(base, archive):
                return self._result("RECOVERY_REQUIRED", "PROFILE_ROLLBACK_FAILED", archive=archive)
            return self._result("BLOCKED", "ARCHIVE_OR_REGISTRY_COMMIT_FAILED", retryable=True)
        return self._clear(sid, archive)
