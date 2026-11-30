"""Reconcile one persisted Douyin attempt at a time without selecting or sending."""
from __future__ import annotations

from urllib.parse import urlsplit

from PyQt6.QtCore import QObject, QTimer

from core.reception_dom import build_douyin_attempt_read_script, normalize_account_identity


_MISSING_HISTORY_RETRY_SECONDS = 30.0
_CONVERSATION_NOT_CACHED = "SDK_TARGET_CONVERSATION_NOT_CACHED"
_HISTORY_REQUESTED = "SDK_TARGET_RECEIPT_HISTORY_REQUESTED"


class DouyinAnswerRecovery(QObject):
    def __init__(self, controller, store, *, autostart=True):
        super().__init__(controller)
        self.controller, self.host, self.store = controller, controller.host, store
        self._read = None
        self._cursors = {True: 0, False: 0}
        self._missing_history_retry = {}
        self._history_refresh_bindings = {}
        self._disposed = False
        self.timer = QTimer(self)
        self.timer.setInterval(3000)
        self.timer.timeout.connect(self.tick)
        if autostart:
            self.timer.start()

    def _binding(self, sid, context):
        controller, host = self.controller, self.host
        if (self._disposed or controller._disposed or host._disposed or host._host_lock_failed
                or host._host_lock is None or not host._host_lock.isLocked()
                or sid in getattr(host, "_deleting_sessions", ()) or sid in controller._sends
                or host.account_states.get(sid) != "verified" or host.page_states.get(sid, ("",))[0] != "ready"):
            return None
        session = host.registry.get(sid) or {}
        if (session.get("identity_verified") is not True
                or (session.get("session_id"), session.get("platform"), session.get("shop_id"), session.get("user_id"))
                != (sid, "douyin", context["shop_id"], context["operator_id"])):
            return None
        browser = host.browsers.get(sid)
        page = controller._page(browser)
        if (page is None or getattr(browser, "_disposed", True)
                or browser.current_route_kind != "chat_url" or page.profile() is not browser.profile):
            return None
        url = urlsplit(browser.view.url().toString())
        if (url.scheme != "https" or url.hostname != "im.jinritemai.com" or url.port not in (None, 443)
                or url.path.rstrip("/") != "/pc_seller_v2/main/workspace"):
            return None
        return (browser, page, host._identity_epochs.get(sid), controller._epochs.get(sid)), session

    def tick(self):
        if self._disposed:
            return
        now = self.controller.clock()
        pending = self._read if self._read is not None and now < self._read[0] else None
        if pending is not None:
            _, sid, attempt, (browser, _, identity_epoch, controller_epoch) = pending
            if (self.host.browsers.get(sid) is not browser
                    or self.host._identity_epochs.get(sid) != identity_epoch
                    or self.controller._epochs.get(sid) != controller_epoch):
                # The old document can no longer prove delivery. Retire only
                # the read; the exact durable send remains held for review.
                pending = None
            elif attempt.holds_store_guard:
                return
        self._read = pending
        try:
            attempts = self.store.list_unresolved()
            if self._missing_history_retry or self._history_refresh_bindings:
                eligible = {attempt.reservation_id for attempt in attempts}
                self._missing_history_retry = {
                    rid: retry for rid, retry in self._missing_history_retry.items()
                    if rid in eligible and now < retry[0]
                }
                self._history_refresh_bindings = {
                    rid: binding for rid, binding in self._history_refresh_bindings.items() if rid in eligible
                }
            # An active store guard blocks every new reply in that store.
            # Retire the pending read ticket for a historical attempt only
            # once a bound store-guard read can be submitted in its place.
            tiers = (True,) if pending is not None else (True, False)
            for guarded in tiers:
                candidates = [a for a in attempts if a.holds_store_guard is guarded]
                if self._read_next(candidates, guarded, now):
                    return
        except Exception:
            pass  # Keep any still-live historical read when the priority check fails.

    def _read_next(self, candidates, guarded, now):
        prior = self._read
        for _ in candidates:
            attempt = candidates[self._cursors[guarded] % len(candidates)]
            self._cursors[guarded] += 1
            if (attempt.reservation_id in self._missing_history_retry
                    or (prior is not None and prior[2].reservation_id == attempt.reservation_id)):
                continue
            for sid in tuple(self.host.browsers):
                try:
                    bound = self._binding(sid, attempt.context)
                except (AttributeError, RuntimeError, ValueError):
                    # Qt may still have a wrapper for an already deleted page.
                    # It is ineligible without blocking another owned page.
                    continue
                if bound is None:
                    continue
                binding, session = bound
                try:
                    isolate = getattr(self.controller, "isolate_aged_douyin_attempt", None)
                    if not guarded and callable(isolate):
                        isolate(sid, attempt)
                    refresh_history = (
                        not guarded and self._history_refresh_bindings.get(attempt.reservation_id) != binding
                        and self.store.is_buyer_isolated(attempt)
                    )
                    script = build_douyin_attempt_read_script(
                        self.controller._profile(session), attempt.context, refresh_missing_history=refresh_history)
                except (TypeError, ValueError):
                    continue
                work = (now + 10.0, sid, attempt, binding)
                self._read = work
                try:
                    binding[1].runJavaScript(script, lambda raw, current=work: self._received(current, raw))
                except Exception:
                    if self._read is work:
                        self._read = prior
                    continue
                return True
        return False

    @staticmethod
    def _identity(envelope):
        account = normalize_account_identity(envelope["account"], "douyin")
        epoch = envelope.get("document_epoch")
        if account["verified"] is not True or type(epoch) is not str or not epoch:
            raise ValueError("douyin_recovery_identity_unverified")
        return {"shop_id": account["shop_id"], "operator_id": account["user_id"],
                "document_epoch": epoch, "verified": True}

    def _received(self, work, raw):
        if self._read is not work:
            return
        self._read = None
        deadline, sid, attempt, original = work
        try:
            bound = self._binding(sid, attempt.context)
            if (bound is None or bound[0] != original or self.controller.clock() >= deadline
                    or type(raw) is not dict or type(raw.get("snapshot")) is not dict
                    or raw["snapshot"].get("observation_source") != "native_sdk_target"):
                return
            snapshot = raw["snapshot"]
            before, after = self._identity(raw["before"]), self._identity(raw["after"])
            context = attempt.context
            if (before != after or (before["shop_id"], before["operator_id"])
                    != (context["shop_id"], context["operator_id"])):
                return
            snapshot_identity = snapshot.get("identity")
            if (snapshot.get("adapter_verified") is True and snapshot.get("read_only") is True
                    and snapshot.get("account_identity_verified") is True
                    and snapshot.get("render_pending") is True
                    and type(snapshot_identity) is dict
                    and (snapshot_identity.get("shop_id"), snapshot_identity.get("operator_id"))
                    == (context["shop_id"], context["operator_id"])):
                if (not attempt.holds_store_guard and snapshot.get("receipt_history_requested") is True
                        and snapshot.get("diagnostics") == [_HISTORY_REQUESTED]):
                    self._history_refresh_bindings[attempt.reservation_id] = original
                    return
                if snapshot.get("diagnostics") == [_CONVERSATION_NOT_CACHED]:
                    self._defer_isolated(attempt, _CONVERSATION_NOT_CACHED)
                    return
            result = self.store.resolve_answer(attempt, snapshot, before, after,
                                               reader_verified=True, report_unverified=True,
                                               sdk_receipt=raw.get("sdk_receipt"))
            if result is None:
                return
            if result["status"] != "ANSWER_PRESENT":
                # An isolated old attempt may lack its source or matching reply.
                # Leave room for live work while the buyer guard stays held.
                if result["reason"] in {"SOURCE_NOT_PRESENT", "OUTBOUND_MISSING"}:
                    self._defer_isolated(attempt, result["reason"])
                return
            context = attempt.context
            permits = self.controller._douyin_recovery_permits
            reservation, permit = permits.get(sid, (None, None))
            if reservation == attempt.reservation_id:
                permits.pop(sid, None)
            else:
                permit = None
            self.controller._receipt_recovered(sid, {
                "receipt_id": attempt.reservation_id, "reservation_id": attempt.reservation_id,
                "platform": "douyin", "shop_id": context["shop_id"], "operator_id": context["operator_id"],
                "customer_id": context["customer_id"], "conversation_id": context["conversation_id"],
                "source_message_id": context["source_message_id"],
                "outgoing_message_id": result["outgoing_message_id"], "status": "CONFIRMED",
                "sdk_attribution_verified": result.get("sdk_attribution_verified") is True,
                "resume_permit": permit,
            })
        except Exception:
            pass  # A missing or stale read leaves the durable attempt unresolved.

    def _defer_isolated(self, attempt, reason):
        if self.store.is_buyer_isolated(attempt):
            self._missing_history_retry[attempt.reservation_id] = (
                self.controller.clock() + _MISSING_HISTORY_RETRY_SECONDS, reason)

    def dispose(self):
        self._disposed = True
        self._read = None
        self._missing_history_retry.clear()
        self._history_refresh_bindings.clear()
        self.timer.stop()

    def deferred_history_count(self, *, conversation_missing=False):
        now = self.controller.clock()
        reason = _CONVERSATION_NOT_CACHED if conversation_missing else "SOURCE_NOT_PRESENT"
        return sum(retry_at > now and code == reason for retry_at, code in self._missing_history_retry.values())

    def requested_history_count(self):
        return len(self._history_refresh_bindings)
