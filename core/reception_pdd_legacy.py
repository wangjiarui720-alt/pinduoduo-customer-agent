"""Explicit, default-off bridge from a reception session to one old PDD account.

Saved references only resolve identity; fresh authenticated backend state is
required for readiness. This never writes browser identity or copies cookies.
"""
from __future__ import annotations

import os
import time
import traceback
from collections.abc import Mapping


MODE = "pdd_native_strict_v1"


def _trace(tag, **fields):
    """TEMP diagnostics: append prepare lifecycle to a file (pythonw has no console)."""
    try:
        log_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "temp", "_prepare_trace.log")
        line = f"{time.strftime('%H:%M:%S')} [{tag}] " + " ".join(f"{k}={v}" for k, v in fields.items())
        with open(log_path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
    except Exception:
        pass


def _id(value):
    return (type(value) is str and value == value.strip() and 0 < len(value) <= 256
            and value.lower() not in {"0", "-1", "none", "null", "undefined", "unknown"}
            and not any(char.isspace() or ord(char) < 32 for char in value))


def legacy_binding(session):
    """Return only an exact official account reference, never login proof."""
    if not isinstance(session, Mapping) or session.get("platform") != "pinduoduo":
        return None
    ref = session.get("legacy_account")
    if (not isinstance(ref, Mapping) or ref.get("channel_name") != "pinduoduo"
            or not all(_id(ref.get(key)) for key in ("shop_id", "user_id"))):
        return None
    return ("pinduoduo", ref["shop_id"], ref["user_id"])


class PddLegacyReceptionAdapter:
    """Fleet adapter. prepare() only observes; set_enabled() controls replies.

    manager is shared with the old UI so old and strict workers cannot coexist
    for one account. Constructor/import never starts a worker or platform call.
    """

    # Capability declarations consumed by ReceptionFleetCoordinator:
    # legacy_titan_recovery gates _pdd_intents creation on start(), and
    # legacy_titan_intents gates the pending-admission completion path —
    # both must be present for the intent-driven Titan recovery loop to run.
    legacy_titan_recovery = True
    legacy_titan_intents = True

    def __init__(self, registry, *, manager=None, account_loader=None,
                 account_flags_writer=None, channel_factory=None,
                 account_cache_ttl=5.0):
        self.registry = registry
        if manager is None:
            from ui.auto_reply.manager import auto_reply_manager
            manager = auto_reply_manager
        if account_loader is None or account_flags_writer is None:
            from database.db_manager import db_manager
            account_loader = account_loader or db_manager.get_all_accounts_with_details
            account_flags_writer = account_flags_writer or db_manager.update_account_flags
        self.manager = manager
        self.account_loader = account_loader
        self.account_flags_writer = self._caching_flags_writer(account_flags_writer)
        self.channel_factory = channel_factory
        self._records = {}
        self._generation = 0
        self._disposed = False
        self._enable_guard = None
        # 店铺列表每次刷新都会对每个拼多多店调 _resolve→account_loader——
        # 那是 UI 线程上的同步三表 JOIN（含 cookies/password 大字段），
        # 页面状态一变就触发，是店铺切换卡顿的根源。绑定价（渠道/店铺/
        # 用户）只在账号变化时变：短 TTL 缓存 + 写开关即失效，稳态下
        # 每 5 秒最多一次 DB 读，其余全部走内存。
        self._accounts_cache = None
        self._accounts_at = 0.0
        self._account_cache_ttl = float(account_cache_ttl)

    def _caching_flags_writer(self, writer):
        def write(*args, **kwargs):
            try:
                return writer(*args, **kwargs)
            finally:
                self._accounts_cache = None
        return write

    def _accounts(self):
        if self._disposed:
            return []
        now = time.monotonic()
        if self._accounts_cache is None or now - self._accounts_at >= self._account_cache_ttl:
            self._accounts_cache = self.account_loader()
            self._accounts_at = now
        return self._accounts_cache

    def set_enable_guard(self, guard):
        if not callable(guard):
            raise ValueError("PDD_ENABLE_GUARD_REQUIRED")
        self._enable_guard = guard

    def recovery_snapshot(self, sid):
        """Private RAM-only owner proof; never projected into health metadata."""
        try:
            record = self._records.get(sid)
            _, account, _ = self._resolve(sid)
            if (self._disposed or record is None or account is None
                    or self._key(account) != self._key(record["account"])
                    or any(record.get(key) is True for key in
                           ("stop_requested", "shutdown_complete", "unverified_dispatch"))):
                return None
            thread = self._thread(record)
            channel = getattr(thread, "channel", None) if thread is not None else None
            query = getattr(channel, "recovery_snapshot", None)
            if (thread is None or not thread.isRunning() or not callable(query)
                    or getattr(thread, "reception_mode", None) != MODE):
                return None
            snapshot = query()
            if (not isinstance(snapshot, dict) or self._records.get(sid) is not record
                    or self._thread(record) is not thread or getattr(thread, "channel", None) is not channel):
                return None
            return {**snapshot, "canonical": self._key(account),
                    "owner": (record, thread, channel, snapshot.get("owner"),
                              snapshot.get("handler"), snapshot.get("engine"))}
        except Exception:
            return None

    def _resolve(self, sid):
        session = self.registry.get(sid)
        binding = legacy_binding(session)
        if binding is None:
            return session, None, "PDD_LEGACY_BINDING_REQUIRED"
        rows = self._accounts()
        matches = [row for row in rows if isinstance(row, Mapping) and tuple(
            str(row.get(key) or "") for key in ("channel_name", "shop_id", "user_id")) == binding]
        if len(matches) != 1:
            return session, None, "PDD_ACCOUNT_MISSING_OR_AMBIGUOUS"
        # Credentials remain in the original DB; no copy in bridge records.
        row = matches[0]
        account = {key: str(row.get(key) or "") for key in
                   ("channel_name", "shop_id", "user_id", "username")}
        return session, account, "BOUND_REFERENCE_ONLY"

    @staticmethod
    def _key(account):
        return tuple(account[key] for key in ("channel_name", "shop_id", "user_id"))

    def _thread(self, record):
        current = self.manager.get_thread(record["account"])
        return current if current is record.get("thread") else None

    def _channel_meta(self, record):
        thread = self._thread(record)
        if thread is None or getattr(thread, "reception_mode", None) != MODE or not thread.isRunning():
            return {"ready": False, "identity_verified": False, "enabled": False,
                    "phase": "STOPPED", "reason": "PDD_WORKER_NOT_RUNNING"}
        channel = getattr(thread, "channel", None)
        if channel is None or getattr(channel, "reception_mode", None) != MODE:
            return {"ready": False, "identity_verified": False, "enabled": False,
                    "phase": "STARTING", "reason": "PDD_AUTH_PENDING"}
        value = channel.reception_metadata()
        return value if isinstance(value, dict) else {"ready": False, "enabled": False}

    def _policy(self, sid, binding, generation):
        try:
            record = self._records.get(sid)
            session = self.registry.get(sid)
            if (self._disposed or record is None or record["generation"] != generation
                    or legacy_binding(session) != binding or session.get("auto_reply_enabled") is not True
                    or session.get("ai_enabled") is not True):
                return False
            from core.shop_reply_policy import automatic_reply_allowed
            return automatic_reply_allowed(binding[1], binding[2]) is True
        except Exception:
            return False

    def _worker_owner(self, sid, binding, generation, channel):
        """Private six-reference scope. Safe on the original worker/executor;
        no QThread method, platform request or database lookup is performed.
        """
        record = self._records.get(sid)
        session = self.registry.get(sid)
        if (self._disposed or record is None or record.get("generation") != generation
                or legacy_binding(session) != binding
                or any(record.get(key) is True for key in
                       ("stop_requested", "shutdown_complete", "unverified_dispatch"))):
            return None
        thread = self.manager.get_thread(record["account"])
        handler = getattr(channel, "_strict_handler", None)
        if (thread is not record.get("thread") or getattr(thread, "channel", None) is not channel
                or handler is None or getattr(handler, "engine", None) is None
                or self._records.get(sid) is not record
                or legacy_binding(self.registry.get(sid)) != binding):
            return None
        if (self._records.get(sid) is not record or self.manager.get_thread(record["account"]) is not thread
                or getattr(thread, "channel", None) is not channel or getattr(channel, "_strict_handler", None) is not handler
                or record.get("generation") != generation or self._disposed
                or any(record.get(key) is True for key in ("stop_requested", "shutdown_complete", "unverified_dispatch"))):
            return None
        return (record, thread, channel, channel._strict_owner, handler, handler.engine)

    def prepare(self, sid):
        if self._disposed:
            return {"started": False, "reason": "PDD_ADAPTER_DISPOSED"}
        record = self._records.get(sid)
        if record is not None:
            if record.get("unverified_dispatch") is True:
                return {"started": False, "reason": "PDD_UNVERIFIED_DISPATCH_RETAINED"}
            if record.get("stop_requested") is True or record.get("shutdown_complete") is True:
                return {"started": False, "reason": "PDD_STOP_PENDING"}
        _trace("prepare_enter", sid=sid, disposed=self._disposed, records=list(self._records.keys()))
        try:
            session, account, reason = self._resolve(sid)
            _trace("prepare_resolve", sid=sid, reason=reason,
                   account=None if account is None else self._key(account),
                   has_session=session is not None)
            if account is None:
                _trace("prepare_fail", sid=sid, reason=reason)
                return {"started": False, "reason": reason}
            binding = self._key(account)
            existing = self.manager.get_thread(account)
            record = self._records.get(sid)
            _trace("prepare_existing", sid=sid, existing=existing is not None,
                   mode=getattr(existing, "reception_mode", None),
                   running=getattr(existing, "running", None),
                   record_present=record is not None,
                   manager_count=len(getattr(self.manager, "running_accounts", {})))
            if existing is not None:
                if (record is not None and record.get("thread") is existing
                        and getattr(existing, "reception_mode", None) == MODE):
                    return {"started": True, "reason": "PDD_ALREADY_PREPARED"}
                _trace("prepare_fail", sid=sid, reason="PDD_ACCOUNT_ENGINE_CONFLICT",
                       existing_mode=getattr(existing, "reception_mode", None))
                return {"started": False, "reason": "PDD_ACCOUNT_ENGINE_CONFLICT"}
            if any(self._key(item["account"]) == binding for key, item in self._records.items() if key != sid):
                _trace("prepare_fail", sid=sid, reason="PDD_ACCOUNT_SESSION_CONFLICT")
                return {"started": False, "reason": "PDD_ACCOUNT_SESSION_CONFLICT"}
            self._generation += 1
            generation = self._generation
            def factory():
                if self.channel_factory is not None:
                    return self.channel_factory(account, sid,
                        lambda *_: self._policy(sid, binding, generation))
                from core.reception_pdd_engine import StrictPddReceptionChannel
                from database.db_manager import db_manager
                return StrictPddReceptionChannel(binding[1], binding[2], session_id=sid,
                    reply_policy=lambda *_: self._policy(sid, binding, generation),
                    claim_session_factory=db_manager.Session,
                    confirmed_delivery=True,
                    pending_owner=lambda channel: self._worker_owner(sid, binding, generation, channel))
            started = self.manager.start_auto_reply(account, channel_factory=factory, mode=MODE)
            _trace("prepare_start", sid=sid, started=started, mode=MODE)
            if not started:
                _trace("prepare_fail", sid=sid, reason="PDD_WORKER_START_REJECTED")
                return {"started": False, "reason": "PDD_WORKER_START_REJECTED"}
            thread = self.manager.get_thread(account)
            self._records[sid] = {"account": account, "thread": thread, "generation": generation}
            _trace("prepare_ok", sid=sid, reason="PDD_OBSERVER_STARTING", thread=thread is not None)
            return {"started": True, "reason": "PDD_OBSERVER_STARTING"}
        except Exception as exc:
            _trace("prepare_exception", sid=sid, error=repr(exc), tb=traceback.format_exc()[-800:])
            return {"started": False, "reason": "PDD_PREPARE_FAILED"}

    def inspect(self, sid):
        base = {"session_id": sid, "platform": "pinduoduo", "shop_id": "", "user_id": "",
                "identity_verified": False, "ready": False, "can_send": False}
        try:
            session, account, reason = self._resolve(sid)
            if account is None:
                return {**base, "reason": reason}
            base.update(shop_id=account["shop_id"], user_id=account["user_id"])
            record = self._records.get(sid)
            if record is None:
                return {**base, "reason": "PDD_OBSERVER_NOT_PREPARED"}
            if record.get("unverified_dispatch") is True:
                return {**base, "reason": "PDD_UNVERIFIED_DISPATCH_RETAINED"}
            if record.get("stop_requested") is True or record.get("shutdown_complete") is True:
                return {**base, "reason": "PDD_STOP_PENDING"}
            if self._key(record["account"]) != self._key(account):
                channel = getattr(record.get("thread"), "channel", None)
                if channel is not None:
                    channel.set_reply_enabled(False)
                return {**base, "reason": "PDD_BINDING_CHANGED"}
            meta = self._channel_meta(record)
            return {**base, "identity_verified": meta.get("identity_verified") is True,
                    "ready": meta.get("ready") is True, "can_send": meta.get("ready") is True,
                    "reason": str(meta.get("reason") or "PDD_NOT_READY")}
        except Exception:
            return {**base, "reason": "PDD_INSPECTION_FAILED"}

    def backend_session_binding(self, sid):
        value = self.inspect(sid)
        if value.get("identity_verified") is not True:
            return None
        return {key: value[key] for key in
                ("session_id", "platform", "shop_id", "user_id", "identity_verified")}

    def set_enabled(self, sid, enabled):
        if type(enabled) is not bool:
            return False
        record = self._records.get(sid)
        if record is None:
            return enabled is False
        if enabled and (record.get("stop_requested") is True
                        or record.get("shutdown_complete") is True
                        or record.get("unverified_dispatch") is True):
            return False
        thread = self._thread(record)
        channel = getattr(thread, "channel", None) if thread is not None else None
        if channel is None:
            return enabled is False
        # First revoke pending generations, even if DB writes later fail.
        channel.set_reply_enabled(False)
        account = record["account"]
        try:
            guard = self._enable_guard
            def current():
                if (self._disposed or self._records.get(sid) is not record
                        or self._thread(record) is not thread or getattr(thread, "channel", None) is not channel
                        or self._enable_guard is not guard
                        or any(record.get(key) is True for key in ("stop_requested", "shutdown_complete", "unverified_dispatch"))):
                    return False
                session = self.registry.get(sid)
                if (legacy_binding(session) != self._key(account)
                        or session.get("auto_reply_enabled") is not True or session.get("ai_enabled") is not True):
                    return False
                return guard is None or guard(sid, self.recovery_snapshot(sid)) is True
            session = self.registry.get(sid)
            if enabled and (self._disposed or legacy_binding(session) != self._key(account)
                    or session.get("auto_reply_enabled") is not True or session.get("ai_enabled") is not True
                    or self.inspect(sid).get("ready") is not True
                    or self._channel_meta(record).get("unverified_dispatch") is True):
                return False
            if enabled and not current():
                return False
            snapshot = self.recovery_snapshot(sid) if enabled and callable(getattr(channel, "arm_reply_if_current", None)) else None
            if not self.account_flags_writer("pinduoduo", account["shop_id"], account["user_id"],
                    auto_reply_enabled=enabled,
                    **({"ai_enabled": session.get("ai_enabled") is True} if enabled else {})):
                return False
            if enabled:
                if not current():
                    return False
                if snapshot is not None:
                    return channel.arm_reply_if_current(snapshot["generation"], snapshot["titan_epoch"], current) is True
                if callable(getattr(channel, "arm_reply_if_current", None)):
                    return False
                channel.set_reply_enabled(True)  # Existing injected/legacy contract.
            return True
        except Exception:
            return False

    def metadata(self, sid):
        record = self._records.get(sid)
        if record is None:
            return {"enabled": False, "ready": False, "phase": "STOPPED", "reason": "PDD_OBSERVER_NOT_PREPARED"}
        meta = self._channel_meta(record)
        if record.get("unverified_dispatch") is True:
            meta = {**meta, "enabled": False, "ready": False, "unverified_dispatch": True,
                    "phase": "SEND_UNVERIFIED", "reason": "PDD_UNVERIFIED_DISPATCH_RETAINED"}
            for key in ("last_reply_phase", "last_reply_reason"):
                if key in record:
                    meta[key] = record[key]
        elif record.get("stop_requested") is True:
            meta = {**meta, "enabled": False, "ready": False, "stop_unverified": True,
                    "phase": "STOPPING", "reason": "CLEANUP_UNCONFIRMED" if
                    record.get("cleanup_unconfirmed") is True else "PDD_STOP_PENDING"}
        allowed = ("enabled", "ready", "phase", "reason", "unverified_dispatch", "in_flight", "stop_unverified", "draft_available",
                   "last_reply_phase", "last_reply_reason", "pending_replies")
        return {key: meta[key] for key in allowed if key in meta}

    @staticmethod
    def _retain_stop_metadata(record, channel):
        """Keep uncertain dispatch facts after the channel/worker is released."""
        meta = channel.reception_metadata()
        if not isinstance(meta, Mapping):
            return False
        if meta.get("unverified_dispatch") is True:
            record["unverified_dispatch"] = True
            for key in ("last_reply_phase", "last_reply_reason"):
                value = meta.get(key)
                if (type(value) is str and 0 < len(value) <= 128
                        and all("A" <= char <= "Z" or "0" <= char <= "9" or char == "_" for char in value)):
                    record[key] = value
        return True

    def _stop_owned_record(self, record):
        """Request asynchronous stop; never enter the manager's running wait.

        The UI retries while the owned QThread drains its network/task cleanup.
        A replacement in the manager is neither stopped nor adopted. Its shared
        account preferences are not changed when it is already present.
        """
        record["generation"] += 1
        record["stop_requested"] = True
        owned = record.get("thread")
        channel = getattr(owned, "channel", None)
        channel_revoked = True
        if channel is not None:
            try:
                channel.set_reply_enabled(False)
                channel_revoked = self._retain_stop_metadata(record, channel)
            except Exception:
                channel_revoked = False

        # A failed DB write must not leave this adapter's network worker alive.
        # Do not write a replacement worker's shared account switch, however.
        account = record["account"]
        try:
            current = self.manager.get_thread(account)
            if ((current is None or current is owned)
                    and record.get("flags_revoked") is not True):
                record["flags_revoked"] = self.account_flags_writer(
                    "pinduoduo", account["shop_id"], account["user_id"], auto_reply_enabled=False) is True
        except Exception:
            pass

        try:
            if owned is not None and owned.isRunning():
                owned.stop()
            if owned is not None and owned.isRunning():
                return False
        except Exception:
            return False
        if getattr(owned, "_reception_cleanup_confirmed", None) is False:
            # A strict QThread that exited after failed executor/loop cleanup
            # is not proof that its submitted HTTP work has actually stopped.
            record["cleanup_unconfirmed"] = True
            return False
        record.pop("cleanup_unconfirmed", None)

        # Shutdown can finish a send whose receipt was still outstanding when
        # stop was requested. Capture that fact before dropping channel access.
        if channel is not None:
            try:
                channel_revoked = self._retain_stop_metadata(record, channel) and channel_revoked
            except Exception:
                channel_revoked = False

        try:
            current = self.manager.get_thread(account)
            if current is not None and current is not owned:
                return False
            if current is owned and current is not None:
                # stop_auto_reply may wait(5000) for a live thread. Call it only
                # as dictionary cleanup after the exact owned worker exited.
                if owned.isRunning() or self.manager.stop_auto_reply(account) is not True:
                    return False
            if self.manager.get_thread(account) is not None:
                return False
            if owned is not None and owned.isRunning():
                return False
        except Exception:
            return False
        if not channel_revoked or record.get("flags_revoked") is not True:
            return False
        record.pop("stop_requested", None)
        record["shutdown_complete"] = True
        return True

    def release_session(self, sid):
        """Revoke and nonblockingly release only this session's owned worker.

        False + STOPPING asks the UI to retry after the worker exits. Unknown
        dispatch is retained even after exit; it cannot be erased by deletion.
        A different current manager worker is never stopped or adopted here.
        """
        record = self._records.get(sid)
        if record is None:
            return True
        if not self._stop_owned_record(record):
            return False
        if record.get("unverified_dispatch") is True:
            return False
        self._records.pop(sid, None)
        return True

    def dispose(self):
        """Nonblocking whole-adapter stop, suitable for repeated UI close ticks.

        Unknown delivery prevents deleting a shop, but does not keep a closed
        application's stopped worker/page alive. Its record and Inbox facts
        remain unverified; no new worker/reply can be started on this adapter.
        """
        self._disposed = True
        ok = True
        for sid, record in tuple(self._records.items()):
            if not self._stop_owned_record(record):
                ok = False
            elif record.get("unverified_dispatch") is not True:
                self._records.pop(sid, None)
        return ok
