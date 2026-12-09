"""Explicit, default-off admission of independently verified store backends.

This coordinator neither logs in nor reads, generates or sends messages. Each
platform adapter continues to own its page, source, queue, JVE gate, durable
deduplication and delivery confirmation. A saved registry record is never live
login/source proof. Construction and metadata reads do not start any backend.

Adapter contract (all calls stay on the construction/owner thread):
  inspect(sid) -> dict with session_id/platform/shop_id/user_id,
      identity_verified=True, ready=True, can_send=True. These fields represent
      the adapter's independently checked current account, page and full-store
      input capability, including before explicit enable. The latter is not an
      assertion that a backend has already subscribed or sent anything.
  set_enabled(sid, bool) -> any; False revokes, regardless of return value.
  metadata(sid) -> dict with exact bool enabled/ready and textual phase/reason.
      Backend enabled+ready is required before the fleet reports RUNNING.

Only IDs explicitly passed to enable() can start. reconcile() may pause those
IDs, but never retries, restores saved preferences, or arms newly added stores.
Duplicate (platform, shop, operator) identities are admitted once. One AI
operator is admitted per platform/shop; other operators of that shop stay as
standby accounts, preserving the existing shop-wide queue/deduplication owner.
Stopping one store never stops a different store, even on the same platform. A stop failure
is reported separately and must not be presented as a guaranteed cancellation.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
import json
import threading
import time


FLEET_REASONS = frozenset({"NOT_ENABLED", "SESSION_UNVERIFIED", "IDENTITY_UNVERIFIED",
    "PLATFORM_UNSUPPORTED", "LIVE_IDENTITY_UNVERIFIED", "SOURCE_OR_PAGE_NOT_READY",
    "AUTOMATIC_SEND_UNSUPPORTED", "INSPECTION_FAILED", "BINDING_CHANGED",
    # 2026-11-14 P2 失败分类：登录过期需人工扫码 / 登错店（串号）零容忍冻结。
    "ACCOUNT_MISMATCH", "LOGIN_REQUIRED", "PAGE_LOAD_FAILED",
    "DELIVERY_UNVERIFIED", "BACKEND_NOT_ENABLED", "BACKEND_READY", "BACKEND_BASELINE_PENDING",
    "BACKEND_STATE_UNVERIFIED", "DUPLICATE_ACCOUNT", "SHOP_ALREADY_ACTIVE", "SESSION_LIMIT", "SHOP_LIMIT", "RECORD_LIMIT",
    "EXPLICIT_ENABLE", "ENABLE_REVOKED", "BACKEND_ENABLE_FAILED", "EXPLICIT_PAUSE", "BACKEND_DELIVERY_PENDING",
    # 离散监控状态：接收结果待核验（真实故障，立即停）；浏览器/运行时初始化中（不落防抖也不立即停）。
    "RECEIVE_RESULT_UNVERIFIED", "INITIALIZING"})
FLEET_PHASES = frozenset({"OFF", "PAUSED", "STOP_UNVERIFIED", "BLOCKED", "STARTING",
                         "RUNNING", "DISPOSED", "PARTIAL"})
_INACTIVE_BACKEND_PHASES = frozenset({"OFF", "PAUSED", "ERROR", "STOPPED", "UNAVAILABLE",
    "DISCONNECTED", "SCOPE_CHANGED", "UNVERIFIED", "DISPOSED", "BLOCKED", "STOP_UNVERIFIED"})

# 瞬时「源未就绪」的宽限期：消息源在软件渲染下每 30~60s 会间歇抖动（scope 漂移/
# 轮询超时→_retire→ctx.ready=False），若 500ms reconcile 就立即暂停会形成 RUNNING↔PAUSED
# 弹跳。这里给 120s 宽限：只有持续未就绪超过该时长（真故障）才暂停，源短暂抖动不改相位。
_SOURCE_NOT_READY_GRACE = 120.0


def _identifier(value):
    return (type(value) is str and 0 < len(value) <= 256
            and value.strip() == value and not any(ord(char) < 32 for char in value)
            and value not in {"0", "-1", "unknown", "null", "None"})


@dataclass(repr=False)
class _Entry:
    sid: str
    platform: str = ""
    identity: tuple = ()
    requested: bool = False
    enabled: bool = False
    ready: bool = False
    phase: str = "OFF"
    reason: str = "NOT_ENABLED"
    cleanup_ok: bool = True
    dispatch_pending: bool = False
    # 瞬时「源未就绪」的起始时间戳（time.monotonic）；用于 _refresh 的 120s 防抖。
    not_ready_since: float | None = None


class ReceptionFleet:
    """Coordinate per-platform backends without broadening their capabilities."""

    def __init__(self, registry, adapters, *, max_sessions=16, clock=time.monotonic):
        if not callable(getattr(registry, "get", None)):
            raise ValueError("fleet_registry_required")
        if type(max_sessions) is not int or not 1 <= max_sessions <= 256:
            raise ValueError("bounded_fleet_required")
        if not isinstance(adapters, Mapping):
            raise ValueError("fleet_adapters_required")
        for platform, adapter in adapters.items():
            if (not _identifier(platform) or not all(callable(getattr(adapter, name, None))
                    for name in ("inspect", "set_enabled", "metadata"))):
                raise ValueError("fleet_adapter_contract_required")
        self.registry, self.adapters = registry, dict(adapters)
        self.max_sessions = max_sessions
        self._clock = clock
        self._owner = threading.get_ident()
        self._entries, self._busy, self._stopping = {}, set(), set()
        self._disposed = False

    def _assert_owner(self):
        if threading.get_ident() != self._owner:
            raise RuntimeError("fleet_owner_thread_required")

    @staticmethod
    def _ids(session_ids):
        if isinstance(session_ids, (str, bytes)):
            raise ValueError("fleet_session_list_required")
        try:
            values = tuple(session_ids)
        except TypeError as exc:
            raise ValueError("fleet_session_list_required") from exc
        if len(values) > 256 or any(not _identifier(sid) for sid in values):
            raise ValueError("bounded_fleet_session_ids_required")
        return tuple(dict.fromkeys(values))

    def _record(self, sid):
        record = self.registry.get(sid)
        if (not isinstance(record, Mapping) or record.get("session_id") != sid
                or not _identifier(record.get("platform"))):
            raise ValueError("SESSION_UNVERIFIED")
        return record

    @staticmethod
    def _identity(record):
        if (record.get("identity_verified") is not True
                or not all(_identifier(record.get(key)) for key in ("shop_id", "user_id"))):
            raise ValueError("IDENTITY_UNVERIFIED")
        return (record["platform"], record["shop_id"], record["user_id"])

    def _inspect(self, sid):
        try:
            record = self._record(sid)
            adapter = self.adapters.get(record["platform"])
            if adapter is None:
                return None, None, "PLATFORM_UNSUPPORTED"
            identity = self._identity(record)
            view = adapter.inspect(sid)
            # 2026-11-18 预检卡点观测：ready=False 时把 inspect 视图与 host
            # 侧状态落日志，避免 SOURCE_OR_PAGE_NOT_READY 无法区分原因。
            if not isinstance(view, Mapping) or view.get("ready") is not True:
                try:
                    from utils.logger_loguru import get_logger
                    host = getattr(adapter, "host", None)
                    browser = host.browsers.get(sid) if host is not None else None
                    # 2026-11-18 卡点细分：capability（controller 层）与
                    # _capable（source 层）分别取值，区分 can_observe/can_send/
                    # source capability 三个维度。
                    capability = None
                    capable = None
                    try:
                        capability = host.auto_controller.capability(sid)
                    except Exception:
                        capability = "ERR"
                    try:
                        capable = host.store_runtime._capable(sid)
                    except Exception:
                        capable = "ERR"
                    get_logger(__name__).info(
                        "[fleet] inspect sid={} platform={} ready_not_true "
                        "view={} account_state={} page_state={} route={} runtime={} "
                        "capability={} _capable={}",
                        sid[:12], record.get("platform"),
                        json.dumps(view, ensure_ascii=False, default=str)[:260],
                        (host.account_states.get(sid) if host is not None else None),
                        (host.page_states.get(sid, None) if host is not None else None),
                        (getattr(browser, "current_route_kind", None) if browser is not None else None),
                        (host.store_runtime is not None if host is not None else None),
                        json.dumps(capability, ensure_ascii=False, default=str)[:160],
                        capable)
                except Exception:
                    pass
            if (not isinstance(view, Mapping) or view.get("identity_verified") is not True
                    or view.get("session_id") != sid or tuple(view.get(key) for key in
                        ("platform", "shop_id", "user_id")) != identity):
                return adapter, identity, "LIVE_IDENTITY_UNVERIFIED"
            if view.get("ready") is not True:
                # 分类未就绪原因（对齐 OneDesk 的离散监控状态）：
                # 接收结果待核验 → RECEIVE_RESULT_UNVERIFIED（真实故障，立即停）；
                # 浏览器/运行时尚未建立 → INITIALIZING（初始化宽限，不落防抖不立即停）；
                # 登录页/账号未核验 → LOGIN_REQUIRED（AwaitingLogin，立即停）；
                # 页面崩溃 → PAGE_LOAD_FAILED（Failed，立即停）；
                # 页面在接待页但传输瞬时未就绪 → SOURCE_OR_PAGE_NOT_READY（防抖）。
                if view.get("receive_result_unverified") is True:
                    return adapter, identity, "RECEIVE_RESULT_UNVERIFIED"
                # 仅当适配器显式声明未就绪（is False）才判 INITIALIZING；旧 fake
                # adapter 未透出该字段（None）时回退到既有分类，保持向后兼容。
                if (view.get("browser_ready") is False
                        or view.get("store_runtime_ready") is False):
                    return adapter, identity, "INITIALIZING"
                if (view.get("route") == "login"
                        or view.get("account_state") not in (None, "verified")):
                    return adapter, identity, "LOGIN_REQUIRED"
                if view.get("page_state") == "error":
                    return adapter, identity, "PAGE_LOAD_FAILED"
                return adapter, identity, "SOURCE_OR_PAGE_NOT_READY"
            if view.get("can_send") is not True:
                return adapter, identity, "AUTOMATIC_SEND_UNSUPPORTED"
            return adapter, identity, ""
        except ValueError as exc:
            reason = str(exc)
            return None, None, reason if reason in {"SESSION_UNVERIFIED", "IDENTITY_UNVERIFIED"} else "INSPECTION_FAILED"
        except Exception:
            return None, None, "INSPECTION_FAILED"

    def _stop(self, entry, reason):
        # Revoke local permission before an adapter can synchronously re-enter.
        entry.requested = entry.enabled = entry.ready = False
        entry.dispatch_pending = False
        entry.phase, entry.reason = "PAUSED", reason
        entry.not_ready_since = None  # 暂停后重新计数，下次未就绪从零开始防抖
        if entry.sid in self._stopping:
            return
        adapter = self.adapters.get(entry.platform)
        if adapter is None:
            return
        self._stopping.add(entry.sid)
        try:
            # Automatic faults must revoke runtime permission without turning
            # the user's saved preference into an explicit manual pause.
            runtime_stop = getattr(adapter, "stop_runtime", None) if reason != "EXPLICIT_PAUSE" else None
            if callable(runtime_stop):
                runtime_stop(entry.sid)
            else:
                # Preserve compatibility with older injected adapters.
                adapter.set_enabled(entry.sid, False)
            state = adapter.metadata(entry.sid)
            if (not isinstance(state, Mapping) or state.get("enabled") is not False
                    or state.get("unverified_dispatch") is True or state.get("stop_unverified") is True
                    or ("cleanup_ok" in state and state["cleanup_ok"] is not True)):
                raise ValueError("backend_stop_unverified")
            entry.cleanup_ok = True
        except Exception:
            entry.cleanup_ok = False
            entry.phase = "STOP_UNVERIFIED"
        finally:
            self._stopping.discard(entry.sid)

    def _refresh(self, entry, *, startup_capacity_reason=None):
        if not entry.requested:
            return
        adapter, identity, reason = self._inspect(entry.sid)
        if reason == "SOURCE_OR_PAGE_NOT_READY" and identity == entry.identity:
            # A delivery timeout pauses its source synchronously. Preserve the
            # original uncertain-send reason after that cleanup; otherwise the
            # later exact receipt cannot be associated with this stop. Live
            # identity failures retain priority and no readiness check is waived.
            try:
                status = adapter.metadata(entry.sid)
                if (isinstance(status, Mapping) and (
                        status.get("stop_unverified") is True or
                        (status.get("unverified_dispatch") is True
                         and status.get("dispatch_pending") is False))):
                    reason = "DELIVERY_UNVERIFIED"
                elif (isinstance(status, Mapping) and status.get("enabled") is False
                      and status.get("reason") == "RECORD_LIMIT" and status.get("cleanup_ok") is True):
                    reason = "RECORD_LIMIT"
            except Exception:
                pass
        if reason or identity != entry.identity:
            # 分类 + 防抖：LOGIN_REQUIRED/PAGE_LOAD_FAILED/绑定变化是真实状态变化，立即停；
            # SOURCE_OR_PAGE_NOT_READY 是瞬时源抖动，给 _SOURCE_NOT_READY_GRACE 宽限，
            # 期间保持当前相位（继续 RUNNING），等源在 _tick_restore 里恢复；持续超时才暂停。
            if reason == "INITIALIZING" and identity == entry.identity:
                # 浏览器/运行时尚未建立：保持当前相位等待初始化，不落防抖也不立即停。
                entry.not_ready_since = None
                return
            if reason == "SOURCE_OR_PAGE_NOT_READY" and identity == entry.identity:
                now = self._clock()
                if entry.not_ready_since is None:
                    entry.not_ready_since = now
                    return
                if now - entry.not_ready_since < _SOURCE_NOT_READY_GRACE:
                    return
            else:
                entry.not_ready_since = None
            self._stop(entry, "BINDING_CHANGED" if identity is not None and identity != entry.identity else reason)
            return
        entry.not_ready_since = None
        try:
            status = adapter.metadata(entry.sid)
            if (not isinstance(status, Mapping) or type(status.get("enabled")) is not bool
                    or type(status.get("ready")) is not bool
                    or type(status.get("phase")) is not str or not 0 < len(status["phase"]) <= 128
                    or type(status.get("reason")) is not str or not 0 < len(status["reason"]) <= 128):
                raise ValueError("backend_state_unverified")
            pending = status.get("dispatch_pending") is True
            if ((status.get("unverified_dispatch") is True and not pending)
                    or status.get("stop_unverified") is True):
                self._stop(entry, "DELIVERY_UNVERIFIED")
                return
            if status["enabled"] is not True:
                capacity = ("RECORD_LIMIT" if status.get("reason") == "RECORD_LIMIT"
                            and status.get("cleanup_ok") is True else None)
                self._stop(entry, capacity or startup_capacity_reason or "BACKEND_NOT_ENABLED")
                return
            if status["phase"] in _INACTIVE_BACKEND_PHASES:
                self._stop(entry, "BACKEND_STATE_UNVERIFIED")
                return
            entry.enabled = True
            entry.ready = status["ready"] is True
            entry.dispatch_pending = pending
            entry.phase = "RUNNING" if entry.ready or pending else "STARTING"
            entry.reason = ("BACKEND_DELIVERY_PENDING" if pending else
                            "BACKEND_READY" if entry.ready else "BACKEND_BASELINE_PENDING")
        except Exception:
            self._stop(entry, "BACKEND_STATE_UNVERIFIED")

    def enable(self, session_ids):
        """Explicitly admit the requested accounts; failures are isolated per ID."""
        self._assert_owner()
        ids = self._ids(session_ids)
        if self._disposed:
            return self.metadata(ids)
        self.reconcile()
        for sid in ids:
            entry = self._entries.get(sid)
            if sid in self._busy or sid in self._stopping:
                continue
            if entry is not None and entry.requested:
                continue
            if entry is not None and entry.phase == "STOP_UNVERIFIED":
                continue
            adapter, identity, reason = self._inspect(sid)
            platform = identity[0] if identity else ""
            entry = _Entry(sid, platform=platform, identity=identity or ())
            self._entries[sid] = entry
            if reason:
                entry.phase, entry.reason = "BLOCKED", reason
                continue
            # A failed stop still owns its shop/identity until an explicit
            # subsequent stop is confirmed. A second session must not route
            # around that uncertainty and create a duplicate reply path.
            active = [other for other in self._entries.values() if other is not entry
                      and (other.requested or other.phase == "STOP_UNVERIFIED")]
            if any(other.identity == identity for other in active):
                entry.phase, entry.reason = "BLOCKED", "DUPLICATE_ACCOUNT"
                continue
            if any(other.identity[:2] == identity[:2] for other in active):
                entry.phase, entry.reason = "BLOCKED", "SHOP_ALREADY_ACTIVE"
                continue
            if len(active) >= self.max_sessions:
                entry.phase, entry.reason = "BLOCKED", "SESSION_LIMIT"
                continue
            entry.requested, entry.phase, entry.reason = True, "STARTING", "EXPLICIT_ENABLE"
            self._busy.add(sid)
            try:
                result = adapter.set_enabled(sid, True)
                if self._entries.get(sid) is entry and entry.requested and not self._disposed:
                    if (type(result) is dict and result.get("enabled") is False
                            and type(result.get("reason")) is str
                            and result["reason"] in {"SESSION_LIMIT", "SHOP_LIMIT"}):
                        self._refresh(entry, startup_capacity_reason=result["reason"])
                    else:
                        self._refresh(entry)
                else:
                    self._stop(entry, "ENABLE_REVOKED")
            except Exception:
                self._stop(entry, "BACKEND_ENABLE_FAILED")
            finally:
                self._busy.discard(sid)
        return self.metadata(ids)

    def pause_runtime(self, session_ids=None):
        """Stop an internal page/process lifecycle without changing user intent."""
        self._assert_owner()
        ids = tuple(self._entries) if session_ids is None else self._ids(session_ids)
        for sid in ids:
            entry = self._entries.get(sid)
            if entry is not None and (entry.requested or entry.phase == "STOP_UNVERIFIED"):
                self._stop(entry, "SOURCE_OR_PAGE_NOT_READY")
        return self.metadata(ids)

    def disable(self, session_ids=None):
        """Revoke these accounts, or all accounts known to this coordinator."""
        self._assert_owner()
        ids = tuple(self._entries) if session_ids is None else self._ids(session_ids)
        for sid in ids:
            entry = self._entries.get(sid)
            if entry is not None and (entry.requested or entry.phase == "STOP_UNVERIFIED"):
                self._stop(entry, "EXPLICIT_PAUSE")
        return self.metadata(ids)

    def reconcile(self):
        """Refresh live proofs and stop changed/failed stores; never re-enable."""
        self._assert_owner()
        if not self._disposed:
            for entry in tuple(self._entries.values()):
                if entry.sid not in self._busy:
                    self._refresh(entry)
        return self.metadata()

    def metadata(self, session_ids=None):
        """Return fixed codes/counts only; this read does not call adapters."""
        self._assert_owner()
        ids = tuple(self._entries) if session_ids is None else self._ids(session_ids)
        stores = {}
        for sid in ids:
            entry = self._entries.get(sid) or _Entry(sid)
            stores[sid] = {"platform": entry.platform, "enabled": entry.enabled,
                "requested": entry.requested, "ready": entry.ready, "phase": entry.phase,
                "reason": entry.reason, "cleanup_ok": entry.cleanup_ok,
                "dispatch_pending": entry.dispatch_pending,
                "stop_unverified": entry.phase == "STOP_UNVERIFIED", "can_send": False}
        total = len(stores)
        requested = sum(state["requested"] for state in stores.values())
        ready = sum(state["requested"] and state["enabled"] and state["ready"] for state in stores.values())
        all_ready = bool(total and ready == total)
        phase = ("DISPOSED" if self._disposed else "RUNNING" if all_ready else
                 "PARTIAL" if ready else "STARTING" if requested else
                 "BLOCKED" if any(state["phase"] in {"BLOCKED", "STOP_UNVERIFIED"} for state in stores.values()) else "OFF")
        return {"phase": phase, "total": total, "requested": requested, "ready": ready,
                "all_ready": all_ready, "stores": stores, "can_send": False}

    def dispose(self):
        self._assert_owner()
        self._disposed = True
        self.pause_runtime()

