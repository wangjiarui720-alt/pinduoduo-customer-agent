"""Read-only PDD receipt recovery on the host's already-owned merchant pages.

Never opens a page, changes a conversation, arms a store or submits a reply.
The durable store owns proof validation and the ledger compare-and-set.
"""
from __future__ import annotations

import json
import math
import time

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from core.reception_dom import build_account_identity_script, normalize_account_identity
from core.reception_receipts import PddReceiptContext, PddReceiptStore, ReceiptConflict, build_pdd_receipt_reconcile_script


# Fixed diagnostic vocabulary only. Never expose arbitrary result reasons,
# exception text, account identifiers, message text, or platform payloads.
RECEIPT_DIAGNOSTIC_REASONS = frozenset({
    "RECEIPT_ACCOUNT_IDENTITY_UNVERIFIED", "RECEIPT_ACCOUNT_RESPONSE_INVALID",
    "RECEIPT_CONTEXT_CHANGED", "RECEIPT_CURRENT_SCOPE_INVALID", "RECEIPT_GUARD_MISMATCH",
    "RECEIPT_HISTORY_ENVELOPE_INVALID", "RECEIPT_HISTORY_PENDING", "RECEIPT_HISTORY_READ_REJECTED",
    "RECEIPT_HISTORY_ROWS_INVALID", "RECEIPT_HISTORY_UNVERIFIED", "RECEIPT_LEDGER_CHANGED",
    "RECEIPT_NOT_UNRESOLVED", "RECEIPT_OFFICIAL_ANSWER_PRESENT", "RECEIPT_OUTBOUND_ALREADY_CLAIMED",
    "RECEIPT_OUTBOUND_ID_AMBIGUOUS", "RECEIPT_OUTBOUND_MISSING_OR_AMBIGUOUS",
    "RECEIPT_OUTBOUND_ORDER_UNVERIFIED", "RECEIPT_PAGE_CHANGED", "RECEIPT_PAGE_READ_FAILED",
    "RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED", "RECEIPT_READ_EXPIRED_OR_CHANGED", "RECEIPT_READ_UNKNOWN",
    "RECEIPT_READ_UNVERIFIED", "RECEIPT_RESPONSE_SCOPE_INVALID", "RECEIPT_SOURCE_MISSING_OR_AMBIGUOUS",
    "RECEIPT_SOURCE_SCOPE_OR_BODY_MISMATCH",
})


class PddReceiptRecovery(QObject):
    receipt_confirmed = pyqtSignal(str, object)

    def __init__(self, controller, *, store=None, clock=time.monotonic, wall_clock=time.time,
                 poll_ms=1000, autostart=True):
        super().__init__(controller)
        self.controller, self.host = controller, controller.host
        self.clock, self.wall_clock = clock, wall_clock
        self.store = store if store is not None else PddReceiptStore(controller.core._ledger.path)
        self._disposed = False
        self._tick_in_progress = False
        self._work = None
        self._retry_at = {}
        self._resume_permits = {}
        self._cursor = 0
        self.phase, self.reason = "IDLE", "NO_READ_STARTED"
        # Aggregate fixed-code telemetry only; never retain identities, text or
        # exception values. It is not consulted by the recovery state machine.
        self._diagnostic_state = "NOT_SCANNED"
        self._diagnostic_last_result = "NONE"
        self._diagnostic_last_reason = "NONE"
        self._diagnostic_last_detail = "NONE"
        self._diagnostic_last_stage = "NONE"
        self._diagnostic_last_waiting = None
        self._diagnostic_last_elapsed_ms = None
        self._diagnostic_unresolved = None
        self.timer = QTimer(self)
        self.timer.setInterval(max(250, int(poll_ms)))
        self.timer.timeout.connect(self.tick)
        if autostart:
            self.timer.start()

    def _assert_ui(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError("receipt_recovery_ui_thread_required")

    def diagnostic_snapshot(self):
        """Read existing local state without starting a database/page read."""
        self._assert_ui()
        return {"timer_active": self.timer.isActive(), "disposed": self._disposed,
                "state": self._diagnostic_state, "last_result": self._diagnostic_last_result,
                "last_reason": self._diagnostic_last_reason,
                "last_detail": self._diagnostic_last_detail, "last_stage": self._diagnostic_last_stage,
                "last_waiting": self._diagnostic_last_waiting,
                "last_elapsed_ms": self._diagnostic_last_elapsed_ms,
                "last_scan_batch_count": self._diagnostic_unresolved}

    def capture_before_send(self, sid, state):
        """Persist exact original context before the possible renderer effect."""
        self._assert_ui()
        reservation = state["reservation"]
        source, expected = reservation.job.snapshot, state["expected"]
        if source.platform != "pinduoduo":
            return None
        if sid != source.session_id or self._disposed:
            raise ValueError("receipt_capture_scope_invalid")
        baseline = expected["baseline"]
        ids = tuple(dict.fromkeys((*baseline.get("message_ids", ()), *baseline.get("model_message_ids", ()))))
        context = PddReceiptContext(message_key=reservation.job.message_key,
            reservation_id=reservation.reservation_id, platform="pinduoduo",
            shop_id=source.shop_id, operator_id=source.operator_id, customer_id=source.customer_uid,
            conversation_id=source.conversation_id, source_message_id=source.message_id,
            source_text=source.source_text, candidate_text=reservation.candidate_text,
            baseline_message_ids=ids, created_at=self.wall_clock(),
            baseline_document_epoch=baseline.get("document_epoch", ""))
        record = self.store.save_before_send(context)
        state["receipt_id"] = record.receipt_id
        capture = getattr(getattr(self.host, "fleet", None), "capture_receipt_resume_permit", None)
        if callable(capture):
            try:
                self._resume_permits[record.receipt_id] = capture(sid)
            except Exception:
                pass  # Receipt recovery does not require permission to resume reception.
        return record

    def mark_submitted(self, state):
        self._assert_ui()
        if state.get("receipt_id"):
            return self.store.mark_submitted(state["receipt_id"], submitted_at=self.wall_clock())
        return None

    def finish_attempt(self, state):
        self._assert_ui()
        if state.get("receipt_id"):
            record = self.store.settle_from_ledger(state["receipt_id"])
            if record.state in {"SETTLED_SENT", "SETTLED_ANSWER_PRESENT", "CANCELLED", "CONFIRMED"}:
                self._resume_permits.pop(record.receipt_id, None)
            return record
        return None

    def _bound(self, sid, record, browser=None, page=None):
        if self._disposed or getattr(self.host, "_disposed", False) or getattr(self.host, "_host_lock_failed", False):
            return None
        if sid in getattr(self.host, "_deleting_sessions", set()):
            return None
        session = self.host.registry.get(sid)
        context = record.context
        if (not session or session.get("platform") != "pinduoduo" or session.get("identity_verified") is not True
                or (session.get("shop_id"), session.get("user_id")) != (context.shop_id, context.operator_id)
                or self.host.account_states.get(sid) != "verified"
                or self.host.page_states.get(sid, ("",))[0] != "ready"):
            return None
        current = self.host.browsers.get(sid)
        current_page = self.controller._page(current) if current is not None else None
        if (current_page is None or not callable(getattr(current_page, "runJavaScript", None))
                or browser is not None and current is not browser or page is not None and current_page is not page):
            return None
        return current, current_page

    def _current(self, work):
        try:
            if self._work is not work:
                return False
            binding = self._bound(work["sid"], work["record"], work["browser"], work["page"])
            # Account/page inspection can synchronously replace the work.
            return self._work is work and binding is not None
        except Exception:
            return False

    def _end(self, reason, *, confirmed=False, diagnostic_detail="NONE", expected_work=None):
        work = self._work
        if expected_work is not None and work is not expected_work:
            return False
        if work:
            ended_at = self.clock()
            # A clock supplied by a host or test may synchronously install a
            # successor; the old work cannot clear or relabel that successor.
            if self._work is not work:
                return False
        self._work = None
        if work:
            self._retry_at[work["record"].receipt_id] = ended_at + (0 if confirmed else 10)
        # Fixed-code telemetry derived only from the just-ended work. Never
        # let diagnostics change the recovery state or expose page contents.
        try:
            self._diagnostic_last_detail = (diagnostic_detail if type(diagnostic_detail) is str
                and diagnostic_detail in {"NONE", "CONTEXT_CHANGED", "DEADLINE_EXPIRED",
                                          "TICKET_SCOPE_REJECTED", "TICKET_LEDGER_CHANGED", "TICKET_CAPACITY"} else "UNREPORTED")
            stage = work.get("phase") if type(work) is dict else None
            self._diagnostic_last_stage = stage if stage in {"identity", "history", "final_identity"} else "UNREPORTED"
            waiting = work.get("waiting") if type(work) is dict else None
            self._diagnostic_last_waiting = waiting if type(waiting) is bool else None
            started = work.get("started") if type(work) is dict else None
            self._diagnostic_last_elapsed_ms = (int(min(600000, max(0, (ended_at - started) * 1000)))
                if work and type(started) in (float, int) and type(ended_at) in (float, int)
                and math.isfinite(started) and math.isfinite(ended_at) else None)
        except Exception:
            self._diagnostic_last_detail = "UNREPORTED"
            self._diagnostic_last_stage = "UNREPORTED"
            self._diagnostic_last_waiting = None
            self._diagnostic_last_elapsed_ms = None
        self.phase, self.reason = ("CONFIRMED" if confirmed else "WAIT"), reason
        self._diagnostic_state = "CONFIRMED" if confirmed else "READ_UNVERIFIED"
        self._diagnostic_last_result = "CONFIRMED" if confirmed else "UNVERIFIED"
        self._diagnostic_last_reason = (reason if type(reason) is str and reason in RECEIPT_DIAGNOSTIC_REASONS
                                        else "UNREPORTED")
        return True

    def tick(self):
        self._assert_ui()
        if self._disposed or self._tick_in_progress:
            return
        self._tick_in_progress = True
        try:
            self._tick_once()
        finally:
            self._tick_in_progress = False

    def _tick_once(self):
        work = self._work
        if work:
            if not self._current(work):
                if self._work is work:
                    self._end("RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED", diagnostic_detail="CONTEXT_CHANGED", expected_work=work)
                return
            elapsed = self.clock() - work["started"]
            if self._work is not work:
                return
            if elapsed >= 15:
                self._end("RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED", diagnostic_detail="DEADLINE_EXPIRED", expected_work=work)
            elif not work["waiting"] and work["phase"] == "history":
                self._read_history(work)
            return
        try:
            records = self.store.list_unresolved()
            if self._disposed or self._work is not None:
                return
            sessions = self.host.registry.list_sessions()
            if self._disposed or self._work is not None:
                return
            self._diagnostic_unresolved = len(records)
            self._diagnostic_state = "NO_UNRESOLVED" if not records else "NO_MATCHING_ACCOUNT"
            waiting_retry = False
            waiting_send = False
            matched_not_ready = False
            ambiguous = False
            for offset in range(len(records)):
                index = (self._cursor + offset) % len(records)
                record = records[index]
                now = self.clock()
                if self._disposed or self._work is not None:
                    return
                if now < self._retry_at.get(record.receipt_id, 0):
                    waiting_retry = True
                    continue
                matches = []
                for session in sessions:
                    sid = session["session_id"]
                    # Diagnostics cannot alter admission if a test or extension
                    # supplies an unexpected session shape.
                    try:
                        context = record.context
                        same_account = (session.get("platform") == "pinduoduo" and session.get("identity_verified") is True
                            and (session.get("shop_id"), session.get("user_id")) == (context.shop_id, context.operator_id))
                    except Exception:
                        same_account = False
                    if sid in self.controller._sends:
                        if same_account:
                            waiting_send = True
                        continue  # The original live confirmation owns this attempt.
                    binding = self._bound(sid, record)
                    if self._disposed or self._work is not None:
                        return
                    if binding:
                        matches.append((sid, *binding))
                    elif same_account:
                        matched_not_ready = True
                if len(matches) != 1:
                    if len(matches) > 1:
                        ambiguous = True
                    continue
                sid, browser, page = matches[0]
                started = self.clock()
                if self._disposed or self._work is not None:
                    return
                self._cursor = (index + 1) % len(records)
                work = {"sid": sid, "record": record, "browser": browser, "page": page,
                        "started": started, "phase": "identity", "waiting": False}
                self._work = work
                self.phase, self.reason = "READING", "RECEIPT_ACCOUNT_CHECK"
                self._diagnostic_state = "CHECKING_ACCOUNT"
                self._read_identity(work)
                return
            if records and waiting_send:
                self._diagnostic_state = "SOME_SEND_IN_PROGRESS"
            elif records and ambiguous:
                self._diagnostic_state = "AMBIGUOUS_ACCOUNT_BINDING"
            elif records and matched_not_ready:
                self._diagnostic_state = "MATCHED_ACCOUNT_NOT_READY"
            elif records and waiting_retry:
                self._diagnostic_state = "SOME_RETRY_DELAY"
        except Exception:
            if self._disposed or self._work is not None:
                return
            self.phase, self.reason = "WAIT", "RECEIPT_STORE_UNAVAILABLE"
            self._diagnostic_state = "STORE_OR_SESSION_UNAVAILABLE"
            self._diagnostic_unresolved = None

    def _request(self, work, script, callback):
        if not self._current(work):
            if self._work is work:
                self._end("RECEIPT_PAGE_CHANGED", expected_work=work)
            return
        work["waiting"] = True
        def received(raw):
            if not self._current(work):
                if self._work is work:
                    self._end("RECEIPT_PAGE_CHANGED", expected_work=work)
                return
            work["waiting"] = False
            try:
                callback(raw)
            except Exception:
                if self._work is work:
                    self._end("RECEIPT_READ_UNVERIFIED", expected_work=work)
        try:
            work["page"].runJavaScript(script, received)
        except Exception:
            if self._work is work:
                self._end("RECEIPT_PAGE_READ_FAILED", expected_work=work)

    def _read_identity(self, work):
        account = build_account_identity_script("pinduoduo")
        script = "/* readonly_pdd_receipt_identity */(()=>({account:(" + account + "),document_epoch:String(performance.timeOrigin)}))()"
        self._request(work, script, lambda raw: self._identity_received(work, raw))

    def _identity_received(self, work, raw):
        if type(raw) is not dict:
            self._end("RECEIPT_ACCOUNT_RESPONSE_INVALID", expected_work=work)
            return
        try:
            normalized = normalize_account_identity(raw.get("account"), "pinduoduo")
        except (TypeError, ValueError, KeyError):
            self._end("RECEIPT_ACCOUNT_RESPONSE_INVALID", expected_work=work)
            return
        context = work["record"].context
        if normalized["verified"] is not True or (normalized["shop_id"], normalized["user_id"]) != (context.shop_id, context.operator_id):
            self._end("RECEIPT_ACCOUNT_IDENTITY_UNVERIFIED", expected_work=work)
            return
        identity = {"shop_id": normalized["shop_id"], "operator_id": normalized["user_id"],
                    "document_epoch": raw.get("document_epoch")}
        if work["phase"] == "final_identity":
            result = self.store.confirm_history(work["ticket"], work["envelope"], live_identity=identity)
            if result.status != "CONFIRMED":
                self._end(result.reason, expected_work=work)
                return
            record = self.store.get(work["record"].receipt_id)
            if not self._end(result.reason, confirmed=True, expected_work=work):
                return
            payload = {"receipt_id": record.receipt_id, "reservation_id": context.reservation_id,
                "platform": "pinduoduo",
                "shop_id": context.shop_id, "operator_id": context.operator_id,
                "customer_id": context.customer_id, "conversation_id": context.conversation_id,
                "source_message_id": context.source_message_id, "outgoing_message_id": result.outgoing_message_id,
                "status": "CONFIRMED", "resume_permit": self._resume_permits.pop(record.receipt_id, None)}
            self.receipt_confirmed.emit(work["sid"], payload)
            return
        try:
            work["ticket"] = self.store.begin_history_read(work["record"].receipt_id, live_identity=identity)
        except ReceiptConflict as exc:
            detail = {
                "receipt_read_scope_rejected": "TICKET_SCOPE_REJECTED",
                "receipt_ledger_not_unverified": "TICKET_LEDGER_CHANGED",
                "receipt_read_capacity": "TICKET_CAPACITY",
            }.get(str(exc), "NONE")
            self._end("RECEIPT_READ_UNVERIFIED", diagnostic_detail=detail, expected_work=work)
            return
        work["phase"] = "history"
        self._diagnostic_state = "CHECKING_HISTORY"
        self._read_history(work)

    def _read_history(self, work):
        script = build_pdd_receipt_reconcile_script(work["ticket"])
        # Qt's QVariant bridge turns large JS integers (including millisecond
        # request IDs) into Python floats. Preserve the validated JSON wire
        # types instead of weakening the durable proof's exact integer checks.
        script = "JSON.stringify(" + script.rstrip().removesuffix(";") + ")"
        def received(raw):
            if type(raw) is not str or len(raw) > 1_048_576:
                self._end("RECEIPT_HISTORY_UNVERIFIED", expected_work=work)
                return
            raw = json.loads(raw)
            if type(raw) is not dict or raw.get("status") not in {"PENDING", "READY"}:
                self._end("RECEIPT_HISTORY_UNVERIFIED", expected_work=work)
            elif raw["status"] == "PENDING":
                self._diagnostic_state = "WAITING_PLATFORM"
            elif raw["status"] == "READY":
                work["envelope"], work["phase"] = raw, "final_identity"
                self._diagnostic_state = "CHECKING_ACCOUNT"
                self._read_identity(work)
        self._request(work, script, received)

    def dispose(self):
        self._assert_ui()
        self._disposed = True
        self.timer.stop()
        self._work = None
        self._resume_permits.clear()
