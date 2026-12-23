"""Maintain the HTTP cache of application-owned Qt WebEngine shop profiles."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from os import scandir
from pathlib import Path
import re
import shutil
import stat
from threading import Thread
from uuid import uuid4

from PyQt6.QtCore import QObject, QSaveFile, QIODevice, Qt, pyqtSignal


_SESSION_ID = re.compile(r"[0-9a-f]{32}")
_HASH = re.compile(r"[0-9a-f]{64}")
_BINDING_FIELDS = (
    "session_id", "platform", "browser_engine", "mode", "created_at", "cache_dir",
    "profile_dir", "identity_verified", "shop_id", "user_id",
)


@dataclass(frozen=True)
class _UsageSample:
    database_path: Path | None
    database_bytes: int | None
    http: dict[tuple[str, str], int | None]
    storage: dict[tuple[str, str], int | None]


def _binding(session):
    payload = json.dumps([session[key] for key in _BINDING_FIELDS], ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _checked_path(path):
    if not path.is_absolute() or path.is_symlink() or path.resolve() != path:
        raise ValueError("无法核对浏览器缓存目录")
    try:
        attributes = getattr(path.lstat(), "st_file_attributes", 0)
    except FileNotFoundError:
        return path
    if attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError("无法核对浏览器缓存目录")
    return path


def _shop_browser_directory(profile_root, session):
    sid = session["session_id"]
    platform = session["platform"]
    if (_SESSION_ID.fullmatch(sid) is None or not platform or Path(platform).name != platform
            or platform in (".", "..") or session["mode"] != "qt_webengine"
            or session["browser_engine"] != "qt_webengine"):
        raise ValueError("当前店铺的浏览器缓存不在客户端管理范围内")
    root = _checked_path(profile_root)
    base = _checked_path(root / platform / sid)
    if Path(session["cache_dir"]) != base / "cache" or Path(session["profile_dir"]) != base / "storage":
        raise ValueError("店铺浏览器目录与已登记资料不一致")
    return base


def _http_cache_directory(profile_root, session):
    cache = _checked_path(_shop_browser_directory(profile_root, session) / "cache")
    return _checked_path(cache / "Cache")


def _regular_file_bytes(root):
    """Measure ordinary files in an owned directory using metadata."""
    total = 0
    directories = [root]
    while directories:
        directory = _checked_path(directories.pop())
        try:
            with scandir(directory) as entries:
                for entry in entries:
                    try:
                        info = entry.stat(follow_symlinks=False)
                    except FileNotFoundError:
                        continue  # The browser may evict a file during the scan.
                    if (stat.S_ISLNK(info.st_mode)
                            or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                        continue
                    if stat.S_ISDIR(info.st_mode):
                        directories.append(Path(entry.path))
                    elif stat.S_ISREG(info.st_mode):
                        total += info.st_size
        except FileNotFoundError:
            continue
    return total


def _configured_database_path():
    # Follow the same configured path as the knowledge database service
    # without resolving the service or opening an SQLite connection.
    try:
        from config import get_config

        value = get_config("db_path", "./temp/channel_shop.db")
        if (not isinstance(value, str) or not value.strip()
                or value == ":memory:" or value.lower().startswith("file:")):
            return None
        return Path(value).absolute()
    except (OSError, RuntimeError, TypeError, ValueError):
        return None


def _database_file_bytes(path):
    if path is None:
        return None
    # The configured SQLite file can use a Windows short path. Resolve it
    # here, on the worker, before locating the companion files.
    path = path.resolve()
    total = 0
    for suffix in ("", "-wal", "-shm", "-journal"):
        try:
            info = _checked_path(path.with_name(path.name + suffix)).lstat()
        except FileNotFoundError:
            if not suffix:
                return None
            continue  # SQLite may remove an optional sidecar during a checkpoint.
        if not stat.S_ISREG(info.st_mode):
            return None
        total += info.st_size
    return total


class ShopHttpCache(QObject):
    """Queue work for open profiles and detach cache before a new one is created."""

    changed = pyqtSignal()
    _removed = pyqtSignal(str, str, bool)
    _usage_finished = pyqtSignal(int, object)

    def __init__(self, host):
        super().__init__(host)
        self._host = host
        self._journal = host.registry.path.with_name("shop_http_cache.json")
        self._inflight = set()
        self._notice = {}
        self._usage_generation = 0
        self._usage_running = False
        self._usage = None
        self._removed.connect(self._finish_removal)
        self._usage_finished.connect(self._finish_usage, Qt.ConnectionType.QueuedConnection)

    def _owned(self):
        host = self._host
        return (not host._disposed and not host._host_lock_failed
                and host._host_lock is not None and host._host_lock.isLocked()
                and host.registry.path.with_name(self._journal.name) == self._journal)

    def _read(self):
        try:
            jobs = json.loads(_checked_path(self._journal).read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        if not isinstance(jobs, dict):
            raise ValueError("缓存清理记录无法读取")
        for sid, job in jobs.items():
            if (not _SESSION_ID.fullmatch(sid) or not isinstance(job, dict)
                    or set(job) != {"binding", "token", "phase"}
                    or not isinstance(job["binding"], str) or not _HASH.fullmatch(job["binding"])
                    or not isinstance(job["token"], str) or not _SESSION_ID.fullmatch(job["token"])
                    or job["phase"] not in ("pending", "detached")):
                raise ValueError("缓存清理记录无法读取")
        return jobs

    def _write(self, jobs):
        output = QSaveFile(str(_checked_path(self._journal)))
        data = json.dumps(jobs, ensure_ascii=False, indent=2).encode("utf-8")
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(output.errorString())
        if output.write(data) != len(data):
            output.cancelWriting()
            raise OSError(output.errorString())
        if not output.commit():
            raise OSError(output.errorString())

    def refresh_usage(self):
        """Refresh the sample without traversing the filesystem on the UI thread."""
        self._usage_generation += 1
        self._usage = None
        if not self._usage_running:
            self._start_usage_read()
        self.changed.emit()

    def _start_usage_read(self):
        if not self._owned():
            return
        host = self._host
        registry = host.registry
        try:
            sessions = [
                ((session["session_id"], _binding(session)), session)
                for session in registry.list_sessions()
                if session["browser_engine"] == session["mode"] == "qt_webengine"
                and session["session_id"] not in host._deleting_sessions
            ]
        except (OSError, RuntimeError, ValueError):
            sessions = []
        generation = self._usage_generation
        profile_root = registry.profile_root
        database_path = _configured_database_path()

        def read_sizes():
            http, storage = {}, {}
            try:
                database = _database_file_bytes(database_path)
            except (OSError, RuntimeError, ValueError):
                database = None
            for scope, session in sessions:
                try:
                    cache = _http_cache_directory(profile_root, session)
                    http[scope] = _regular_file_bytes(cache)
                except (OSError, RuntimeError, ValueError):
                    http[scope] = None
                try:
                    directory = _shop_browser_directory(profile_root, session) / "storage"
                    storage[scope] = _regular_file_bytes(directory)
                except (OSError, RuntimeError, ValueError):
                    storage[scope] = None
            try:
                self._usage_finished.emit(generation, _UsageSample(database_path, database, http, storage))
            except RuntimeError:
                pass  # The host may close before the read completes.

        self._usage_running = True
        try:
            Thread(target=read_sizes, name="shop-http-cache-usage", daemon=True).start()
        except RuntimeError:
            self._usage_running = False
            unavailable = dict.fromkeys(scope for scope, _ in sessions)
            self._usage = _UsageSample(database_path, None, unavailable, unavailable)

    def _finish_usage(self, generation, sample):
        self._usage_running = False
        if generation != self._usage_generation:
            # Coalesce refreshes and renames that occurred while the old read ran.
            self._start_usage_read()
        elif self._owned():
            self._usage = sample
        self.changed.emit()

    def database_usage(self):
        sample = self._usage
        size = (sample.database_bytes if sample is not None and self._owned()
                and sample.database_path == _configured_database_path() else None)
        return size, self._usage_running

    def targets(self):
        host = self._host
        jobs = self._read()
        platforms = host.registry.platforms()
        owned = self._owned()
        http = self._usage.http if self._usage is not None else {}
        storage = self._usage.storage if self._usage is not None else {}
        rows = []
        for session in host.registry.list_sessions():
            sid = session["session_id"]
            key = _binding(session)
            managed = session["browser_engine"] == session["mode"] == "qt_webengine"
            can_clear = managed and owned and sid not in host._deleting_sessions
            job = jobs.get(sid)
            if not managed:
                status = "由平台客户端管理缓存"
            elif not can_clear:
                status = "当前接待窗口不可使用该店资料"
            elif job is not None and job["binding"] == key and job["phase"] == "pending":
                status = self._notice.get((sid, key), "已安排在重新打开页面前清理")
            elif job is not None and job["binding"] == key and job["phase"] == "detached":
                status = ("旧缓存已移出，正在回收空间" if job["token"] in self._inflight
                          else "旧缓存已移出，空间尚待回收")
            else:
                status = self._notice.get((sid, key), "页面打开中" if sid in host.browsers else "页面已关闭")
            scope = sid, key
            rows.append({
                "id": sid, "binding": key, "enabled": can_clear, "status": status,
                "name": session["display_name"],
                "platform": platforms.get(session["platform"], {}).get("name", session["platform"]),
                "usage_bytes": http.get(scope) if can_clear else None,
                "usage_pending": can_clear and self._usage_running,
                "usage_unavailable": can_clear and scope in http and http[scope] is None,
                "storage_bytes": storage.get(scope) if can_clear else None,
                "storage_unavailable": can_clear and scope in storage and storage[scope] is None,
            })
        return rows

    def request(self, choices):
        """Confirm each displayed binding again after the operator's dialog closes."""
        if not self._owned():
            raise ValueError("当前接待窗口无法使用店铺资料")
        host = self._host
        jobs = self._read()
        accepted = []
        rejected = 0
        for sid, key in choices:
            session = host.registry.get(sid)
            if (session is None or key != _binding(session) or sid in host._deleting_sessions):
                rejected += 1
                continue
            try:
                _http_cache_directory(host.registry.profile_root, session)
            except (OSError, RuntimeError, ValueError):
                rejected += 1
                continue
            job = jobs.get(sid)
            if job is None or job["binding"] != key:
                jobs[sid] = {"binding": key, "token": uuid4().hex, "phase": "pending"}
            accepted.append(session)
        if accepted:
            self._write(jobs)
        for session in accepted:
            sid = session["session_id"]
            self._notice.pop((sid, _binding(session)), None)
            self.process_pending(session)
        self.changed.emit()
        return len(accepted), rejected

    def process_pending(self, session):
        """Detach cache before Qt opens a profile and recover prior moves."""
        host = self._host
        sid = session["session_id"]
        if not self._owned() or sid in host._deleting_sessions:
            return
        key = _binding(session)
        usage_invalidated = False
        try:
            jobs = self._read()
            job = jobs.get(sid)
            if (job is None or job["binding"] != key
                    or job["phase"] == "pending" and sid in host.browsers):
                return
            live = host.registry.get(sid)
            if live is None or _binding(live) != key:
                return
            cache = _http_cache_directory(host.registry.profile_root, live)
            trash = _checked_path(cache.parent / f".vutide-http-cache-{job['token']}")
            if job["phase"] == "pending":
                if not trash.exists():
                    if not cache.exists():
                        usage_invalidated = True
                        del jobs[sid]
                        self._write(jobs)
                        self._notice[(sid, key)] = "暂无可清理的浏览器缓存"
                        return
                    if not cache.is_dir():
                        raise ValueError("浏览器缓存目录格式异常")
                    cache.rename(trash)
                usage_invalidated = True
                # Persist the move before opening the new profile. Recovery
                # only removes this detached tree, never a recreated cache.
                job["phase"] = "detached"
                self._write(jobs)
            self._remove_in_background(sid, job["token"], trash)
        except (OSError, RuntimeError, ValueError):
            self._notice[(sid, key)] = "缓存清理未完成，下次打开页面前再核对"
        finally:
            if usage_invalidated and self._usage_generation:
                self.refresh_usage()

    def _remove_in_background(self, sid, token, trash):
        if token in self._inflight:
            return
        self._inflight.add(token)

        def remove_detached_cache():
            ok = False
            try:
                # This is the validated, uniquely named sibling inside the
                # store cache root. The live cache path is never deleted here.
                _checked_path(trash.parent)
                _checked_path(trash)
                if trash.exists():
                    shutil.rmtree(trash)
                ok = not trash.exists()
            except FileNotFoundError:
                ok = not trash.exists()
            except (OSError, RuntimeError, ValueError):
                pass
            try:
                self._removed.emit(sid, token, ok)
            except RuntimeError:
                pass  # The next host can recover the detached job.

        try:
            Thread(target=remove_detached_cache, name="shop-http-cache", daemon=True).start()
        except RuntimeError:
            self._inflight.discard(token)
            raise

    def _finish_removal(self, sid, token, ok):
        self._inflight.discard(token)
        if not self._owned():
            return
        try:
            jobs = self._read()
            job = jobs.get(sid)
            if job is None or job["token"] != token or job["phase"] != "detached":
                return
            scope = sid, job["binding"]
            if ok:
                del jobs[sid]
                self._write(jobs)
                self._notice[scope] = "浏览器缓存已清理"
            else:
                self._notice[scope] = "旧缓存已移出，空间尚待回收"
        except (OSError, RuntimeError, ValueError):
            pass  # The durable detached job allows recovery after a retry.
        self.changed.emit()
