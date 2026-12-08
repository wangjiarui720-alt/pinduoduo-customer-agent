"""Read-only PDD receipt recovery on the host's already-owned merchant pages.

Never opens a page, changes a conversation, arms a store or submits a reply.
The durable store owns proof validation and the ledger compare-and-set.
"""
from __future__ import annotations

import json
import math
import time
from typing import NamedTuple

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from core.reception_auto_reply import SendReservation
from core.reception_dom import build_account_identity_script, normalize_account_identity
from core.reception_receipts import (
    PDD_AGED_RECEIPT_SECONDS, PDD_MAX_HISTORY_READ_SECONDS,
    PDD_ALTERNATE_ANSWER_PRESENT, PDD_NEWER_EXCHANGE_VERIFIED, PDD_OUTBOUND_PROOF_DETAILS, PddReceiptContext, PddReceiptStore,
    ReceiptConflict, build_pdd_receipt_reconcile_script,
)
from ui.reception_native_input import hold_owned_page_active, run_owned_page_script


_READ_WORK_SECONDS = 15
_SUBMITTED_READ_BURST = 2
_READ_RETRY_SECONDS = 10
_AGED_HISTORY_RETRY_SECONDS = (_READ_RETRY_SECONDS, 30, 60, 120)
_AGED_HISTORY_FAILURES = frozenset({
    "RECEIPT_HISTORY_TIMEOUT", "RECEIPT_OUTBOUND_MISSING_OR_AMBIGUOUS", PDD_NEWER_EXCHANGE_VERIFIED,
})
_ORDER_FAILURE_WITH_BUYER_HOLD = "ORDER_UNVERIFIED_WITH_BUYER_HOLD"
_EXTENDED_HISTORY_TIMEOUT = "EXTENDED_HISTORY_TIMEOUT"
_DEFERRED_FOR_CURRENT_SEND = "RECEIPT_DEFERRED_FOR_CURRENT_SEND"

# Browser rejection reasons contain no response bodies or routing data.
_HISTORY_READ_REJECTIONS = frozenset({
    "RECEIPT_HISTORY_ENVELOPE_INVALID", "RECEIPT_HISTORY_FETCH_FAILED", "RECEIPT_HISTORY_HTTP_ERROR",
    "RECEIPT_HISTORY_ROWS_INVALID", "RECEIPT_HISTORY_SCOPE_CHANGED", "RECEIPT_HISTORY_TIMEOUT",
})

# Fixed diagnostic vocabulary only. Never expose arbitrary result reasons,
# exception text, account identifiers, message text, or platform payloads.
RECEIPT_DIAGNOSTIC_REASONS = frozenset({
    "RECEIPT_ACCOUNT_IDENTITY_UNVERIFIED", "RECEIPT_ACCOUNT_RESPONSE_INVALID",
    "RECEIPT_BUYER_DELIVERY_HELD",
    "RECEIPT_CONTEXT_CHANGED", "RECEIPT_CURRENT_SCOPE_INVALID", "RECEIPT_GUARD_MISMATCH",
    "RECEIPT_HISTORY_ENVELOPE_INVALID", "RECEIPT_HISTORY_PENDING", "RECEIPT_HISTORY_READ_REJECTED",
    "RECEIPT_HISTORY_ROWS_INVALID", "RECEIPT_HISTORY_UNVERIFIED", "RECEIPT_LEDGER_CHANGED",
    "RECEIPT_NOT_UNRESOLVED", "RECEIPT_OFFICIAL_ANSWER_PRESENT", "RECEIPT_OUTBOUND_ALREADY_CLAIMED",
    "RECEIPT_OUTBOUND_ID_AMBIGUOUS", "RECEIPT_OUTBOUND_MISSING_OR_AMBIGUOUS",
    "RECEIPT_OUTBOUND_ORDER_UNVERIFIED", "RECEIPT_PAGE_CHANGED", "RECEIPT_PAGE_READ_FAILED",
    "RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED", "RECEIPT_READ_EXPIRED_OR_CHANGED", "RECEIPT_READ_UNKNOWN",
    "RECEIPT_READ_UNVERIFIED", "RECEIPT_RESPONSE_SCOPE_INVALID", "RECEIPT_SOURCE_MISSING_OR_AMBIGUOUS",
    "RECEIPT_SOURCE_SCOPE_OR_BODY_MISMATCH",
}) | _HISTORY_READ_REJECTIONS | {_DEFERRED_FOR_CURRENT_SEND, PDD_ALTERNATE_ANSWER_PRESENT, PDD_NEWER_EXCHANGE_VERIFIED}
RECEIPT_DIAGNOSTIC_DETAILS = frozenset({
    "NONE", "CONTEXT_CHANGED", "DEADLINE_EXPIRED",
    "TICKET_SCOPE_REJECTED", "TICKET_LEDGER_CHANGED", "TICKET_CAPACITY",
    _ORDER_FAILURE_WITH_BUYER_HOLD, _EXTENDED_HISTORY_TIMEOUT,
}) | PDD_OUTBOUND_PROOF_DETAILS


class _AgedHistoryRetry(NamedTuple):
    attempt: int = -1
    retry_at: float = 0
    extended_fetch: bool = False
    consecutive_timeouts: int = 0


_INITIAL_HISTORY_RETRY = _AgedHistoryRetry()


def _receipt_identity_expression():
    account = build_account_identity_script("pinduoduo")
    return "({account:(" + account + "),document_epoch:String(performance.timeOrigin)})"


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
        self._aged_history_retry = {}
        self._resume_permits = {}
        self._cursor = 0
        self._submitted_streak = 0
        self.phase, self.reason = "IDLE", "NO_READ_STARTED"
        # Aggregate fixed-code telemetry only; never retain identities, text or
        # exception values. It is not consulted by the recovery state machine.
        self._diagnostic_state = "NOT_SCANNED"
        self._diagnostic_last_result = "NONE"
        self._diagnostic_last_reason = "NONE"
        self._diagnostic_last_detail = "NONE"
        self._diagnostic_last_stage = "NONE"
        self._diagnostic_last_waiting = None
        self._diagnostic_last_final_identity_inline = None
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
                "last_final_identity_inline": self._diagnostic_last_final_identity_inline,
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
        source_kind = getattr(source, "source_kind", "text")
        source_image_url = getattr(source, "image_url", "")
        if source_kind == "image" and (baseline.get("latest_inbound_kind") != source_kind
                or baseline.get("latest_inbound_image_url") != source_image_url):
            raise ValueError("receipt_capture_image_changed")
        if source_kind == "video" and (baseline.get("latest_inbound_kind") != "video"
                or baseline.get("latest_inbound_text") != "[视频]" or source.source_text != "[视频]"
                or baseline.get("latest_inbound_id") != source.message_id or source_image_url):
            raise ValueError("receipt_capture_video_changed")
        ids = tuple(dict.fromkeys((*baseline.get("message_ids", ()), *baseline.get("model_message_ids", ()))))
        context = PddReceiptContext(message_key=reservation.job.message_key,
            reservation_id=reservation.reservation_id, platform="pinduoduo",
            shop_id=source.shop_id, operator_id=source.operator_id, customer_id=source.customer_uid,
            conversation_id=source.conversation_id, source_message_id=source.message_id,
            source_text=source.source_text, candidate_text=reservation.candidate_text,
            baseline_message_ids=ids, created_at=self.wall_clock(),
            baseline_document_epoch=baseline.get("document_epoch", ""),
            source_kind=source_kind, source_image_url=source_image_url)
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
            reservation_id = state.get("not_sent_reservation_id")
            if reservation_id and reservation_id == state["reservation"].reservation_id:
                record = self.store.record_owned_not_sent(state["receipt_id"], reservation_id)
            else:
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

    @staticmethod
    def _release_page_activity(work):
        release = work.pop("release_page_activity", None) if work is not None else None
        if release is not None:
            release()

    def _end(self, reason, *, confirmed=False, diagnostic_detail="NONE", expected_work=None):
        work = self._work
        if expected_work is not None and work is not expected_work:
            return False
        if work:
            ended_at = self.clock()
            # A clock supplied by a host or test may synchronously install a
            # successor; the old work cannot clear or relabel that successor.
            if self._work is not work:
                self._release_page_activity(work)
                return False
        self._work = None
        if work:
            self._schedule_next_read(work, reason, diagnostic_detail, ended_at, confirmed)
            if not work.get("submitted_read") and reason != _DEFERRED_FOR_CURRENT_SEND:
                self._submitted_streak = 0
        # Fixed-code telemetry derived only from the just-ended work. Never
        # let diagnostics change the recovery state or expose page contents.
        try:
            self._diagnostic_last_detail = (diagnostic_detail if type(diagnostic_detail) is str
                and diagnostic_detail in RECEIPT_DIAGNOSTIC_DETAILS else "UNREPORTED")
            stage = work.get("phase") if type(work) is dict else None
            self._diagnostic_last_stage = stage if stage in {"identity", "history", "final_identity"} else "UNREPORTED"
            waiting = work.get("waiting") if type(work) is dict else None
            self._diagnostic_last_waiting = waiting if type(waiting) is bool else None
            self._diagnostic_last_final_identity_inline = (
                work.get("final_identity_inline") if stage == "final_identity" else None)
            started = work.get("started") if type(work) is dict else None
            self._diagnostic_last_elapsed_ms = (int(min(600000, max(0, (ended_at - started) * 1000)))
                if work and type(started) in (float, int) and type(ended_at) in (float, int)
                and math.isfinite(started) and math.isfinite(ended_at) else None)
        except Exception:
            self._diagnostic_last_detail = "UNREPORTED"
            self._diagnostic_last_stage = "UNREPORTED"
            self._diagnostic_last_waiting = None
            self._diagnostic_last_final_identity_inline = None
            self._diagnostic_last_elapsed_ms = None
        self.phase, self.reason = ("CONFIRMED" if confirmed else "WAIT"), reason
        self._diagnostic_state = "CONFIRMED" if confirmed else "READ_UNVERIFIED"
        self._diagnostic_last_result = "CONFIRMED" if confirmed else "UNVERIFIED"
        self._diagnostic_last_reason = (reason if type(reason) is str and reason in RECEIPT_DIAGNOSTIC_REASONS
                                        else "UNREPORTED")
        self._release_page_activity(work)
        return self._work is None

    def _schedule_next_read(self, work, reason, detail, ended_at, confirmed):
        receipt_id = work["record"].receipt_id
        if confirmed:
            self._retry_at.pop(receipt_id, None)
            self._aged_history_retry.pop(receipt_id, None)
            return
        self._retry_at[receipt_id] = ended_at + _READ_RETRY_SECONDS
        # Age and repeated read failure only affect historical work. The
        # committed, currently submitted send path still uses the short retry.
        if not work.get("aged_history") or reason == _DEFERRED_FOR_CURRENT_SEND:
            return
        prior = self._aged_history_retry.get(receipt_id, _INITIAL_HISTORY_RETRY)
        timed_out = reason == "RECEIPT_HISTORY_TIMEOUT" or detail == "DEADLINE_EXPIRED"
        history_phase = work["phase"] in {"history", "final_identity"}
        back_off = (history_phase and (timed_out or reason in _AGED_HISTORY_FAILURES
                                       or detail == _ORDER_FAILURE_WITH_BUYER_HOLD))
        if back_off or (timed_out and work["record"].state == "SUBMITTED"):
            attempt = min(prior.attempt + 1, len(_AGED_HISTORY_RETRY_SECONDS) - 1)
            self._aged_history_retry[receipt_id] = _AgedHistoryRetry(
                attempt, ended_at + _AGED_HISTORY_RETRY_SECONDS[attempt],
                prior.extended_fetch or (timed_out and work["phase"] == "history"),
                min(2, prior.consecutive_timeouts + 1) if timed_out else 0,
            )
        elif prior.consecutive_timeouts:
            self._aged_history_retry[receipt_id] = prior._replace(consecutive_timeouts=0)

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
            now = self.clock()
            if self._work is not work:
                return
            if now >= work["deadline"]:
                self._end("RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED", diagnostic_detail="DEADLINE_EXPIRED", expected_work=work)
            # Waiting for the final callback is still a read. Once that
            # callback begins reconciliation it clears waiting and owns the
            # ledger update, even if a new submission is already queued.
            elif (not work.get("submitted_read") and (work["phase"] != "final_identity" or work["waiting"] is True)
                    and self._submitted_streak < _SUBMITTED_READ_BURST and self._start_submitted_read(work)):
                return
            elif not work["waiting"] and work["phase"] == "history":
                self._read_history(work)
            return
        if self._submitted_streak < _SUBMITTED_READ_BURST and self._start_submitted_read(None):
            return
        try:
            records = self.store.list_unresolved()
            if self._disposed or self._work is not None:
                return
            sessions = self.host.registry.list_sessions()
            if self._disposed or self._work is not None:
                return
            self._diagnostic_unresolved = len(records)
            if self._aged_history_retry:
                unresolved = {record.receipt_id for record in records}
                self._aged_history_retry = {key: state for key, state in self._aged_history_retry.items()
                                            if key in unresolved}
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
                matched = self._match_pages(sessions, record, None)
                if matched is None:
                    return
                matches, sending, not_ready = matched
                waiting_send |= sending
                matched_not_ready |= not_ready
                if len(matches) != 1:
                    if len(matches) > 1:
                        ambiguous = True
                    continue
                sid, browser, page = matches[0]
                submitted = self._matches_submitted_send(sid, self.controller._sends.get(sid), record)
                if submitted and self._submitted_streak >= _SUBMITTED_READ_BURST:
                    continue  # Give an eligible historical record its turn.
                if not submitted and now < self._aged_history_retry.get(record.receipt_id, _INITIAL_HISTORY_RETRY).retry_at:
                    waiting_retry = True
                    continue
                self._cursor = (index + 1) % len(records)
                self._start_read(sid, browser, page, record, submitted=submitted)
                return
            if self._submitted_streak >= _SUBMITTED_READ_BURST and self._start_submitted_read(None):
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

    def _match_pages(self, sessions, record, expected_work):
        matches, waiting_send, not_ready = [], False, False
        context = record.context
        for session in sessions:
            sid = session["session_id"]
            same_account = (session.get("platform") == "pinduoduo" and session.get("identity_verified") is True
                            and (session.get("shop_id"), session.get("user_id")) == (context.shop_id, context.operator_id))
            active_sends = self.controller._sends
            if sid in active_sends and not self._matches_submitted_send(sid, active_sends[sid], record):
                waiting_send |= same_account
                continue
            binding = self._bound(sid, record)
            if self._disposed or self._work is not expected_work:
                return None
            if binding:
                matches.append((sid, *binding))
            else:
                not_ready |= same_account
        return matches, waiting_send, not_ready

    def _start_submitted_read(self, previous):
        """Prefer current sends by exact durable receipt, even outside the catch-up page."""
        sessions = None
        try:
            for sid, send in tuple(self.controller._sends.items()):
                if (type(send) is not dict or send.get("pdd_history_confirmation") is not True
                        or send.get("committed") is not True or send.get("submitted") is not True):
                    continue
                receipt_id = send.get("receipt_id")
                if (not isinstance(receipt_id, str) or not receipt_id
                        or previous is not None and previous["record"].receipt_id == receipt_id
                        or self.clock() < self._retry_at.get(receipt_id, 0)):
                    continue
                record = self.store.get(receipt_id)
                if self._disposed or self._work is not previous:
                    return True
                if record is None or not self._matches_submitted_send(sid, send, record):
                    continue
                if sessions is None:
                    sessions = self.host.registry.list_sessions()
                matched = self._match_pages(sessions, record, previous)
                if matched is None:
                    return True
                matches, _, _ = matched
                if len(matches) != 1 or matches[0][0] != sid or self.controller._sends.get(sid) is not send:
                    continue
                if previous is not None and not self._end(_DEFERRED_FOR_CURRENT_SEND, expected_work=previous):
                    return True
                # Releasing the old page can re-enter the runtime and retire
                # this exact send before the read has actually started.
                if self.controller._sends.get(sid) is send:
                    self._start_read(*matches[0], record, submitted=True)
                return True
        except Exception:
            pass  # Background work can continue when the priority probe fails.
        return self._disposed or self._work is not previous

    def _start_read(self, sid, browser, page, record, *, submitted):
        started = self.clock()
        aged_history = (not submitted and self.wall_clock() - (
            record.submitted_at if record.submitted_at is not None else record.context.created_at
        ) >= PDD_AGED_RECEIPT_SECONDS)
        if self._disposed or self._work is not None:
            return
        if submitted:
            self._submitted_streak = min(_SUBMITTED_READ_BURST, self._submitted_streak + 1)
        prior = self._aged_history_retry.get(record.receipt_id, _INITIAL_HISTORY_RETRY)
        slow_retry = aged_history and record.state == "SUBMITTED" and prior.consecutive_timeouts >= 2
        read_seconds = PDD_MAX_HISTORY_READ_SECONDS if slow_retry else _READ_WORK_SECONDS
        work = {"sid": sid, "record": record, "browser": browser, "page": page,
                "slow_retry": slow_retry, "read_seconds": read_seconds,
                "started": started, "deadline": started + read_seconds,
                "phase": "identity", "waiting": False, "submitted_read": submitted,
                "aged_history": aged_history}
        self._work = work
        self.phase, self.reason = "READING", "RECEIPT_ACCOUNT_CHECK"
        self._diagnostic_state = "CHECKING_ACCOUNT"
        # A PENDING renderer reply ends the current JS call while the history
        # fetch continues between polls on the background page.
        try:
            release = hold_owned_page_active(page)
        except Exception:
            self._end("RECEIPT_PAGE_READ_FAILED", expected_work=work)
            return
        if self._work is not work:
            release()
            return
        work["release_page_activity"] = release
        self._read_identity(work)

    @staticmethod
    def _matches_submitted_send(sid, send, record):
        """Only the current durable native send may reconcile during its wait."""
        if (type(send) is not dict or send.get("pdd_history_confirmation") is not True
                or send.get("committed") is not True or send.get("submitted") is not True
                or record.state != "SUBMITTED" or send.get("receipt_id") != record.receipt_id):
            return False
        reservation = send.get("reservation")
        return (type(reservation) is SendReservation
                and reservation.job.snapshot.session_id == sid
                and reservation.reservation_id == record.context.reservation_id
                and reservation.job.message_key == record.context.message_key)

    def _request(self, work, script, callback):
        if not self._current(work):
            if self._work is work:
                self._end("RECEIPT_PAGE_CHANGED", expected_work=work)
            return
        remaining = work["deadline"] - self.clock()
        if self._work is not work:
            return
        if remaining <= 0:
            self._end("RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED",
                      diagnostic_detail="DEADLINE_EXPIRED", expected_work=work)
            return
        work["waiting"] = True

        def received(raw):
            if not self._current(work):
                if self._work is work:
                    self._end("RECEIPT_PAGE_CHANGED", expected_work=work)
                return
            now = self.clock()
            if self._work is not work:
                return
            if now >= work["deadline"]:
                self._end("RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED",
                          diagnostic_detail="DEADLINE_EXPIRED", expected_work=work)
                return
            work["waiting"] = False
            try:
                callback(raw)
            except Exception:
                if self._work is work:
                    self._end("RECEIPT_READ_UNVERIFIED", expected_work=work)
        try:
            run_owned_page_script(work["page"], script, received, timeout_ms=math.ceil(remaining * 1000))
        except Exception:
            if self._work is work:
                self._end("RECEIPT_PAGE_READ_FAILED", expected_work=work)

    def _read_identity(self, work):
        script = "/* readonly_pdd_receipt_identity */" + _receipt_identity_expression()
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
            sid, original = work["sid"], work["record"]
            stopped_ticket = self._stopped_handoff_ticket(sid, original)
            reconcile = self.store.confirm_history
            if stopped_ticket is not None or self._can_isolate_idle_store(sid):
                reconcile = self.store.reconcile_idle_store_history
            if not self._current(work):
                return
            result = reconcile(work["ticket"], work["envelope"], live_identity=identity)
            if (result.status == "ISOLATED" and stopped_ticket is not None
                    and self._stopped_handoff_ticket(sid, original) is stopped_ticket and self._current(work)):
                self.controller.release_pdd_isolated_handoff(sid, original, stopped_ticket)
            if result.status != "CONFIRMED":
                detail = result.diagnostic_detail
                if (self._work is work and work.get("aged_history")
                        and result.reason == "RECEIPT_OUTBOUND_ORDER_UNVERIFIED"):
                    # Slow only the exact historical submission that no longer
                    # blocks the whole store. A failed hold read uses normal pacing.
                    try:
                        if self.store.is_buyer_isolated(original) is True:
                            detail = _ORDER_FAILURE_WITH_BUYER_HOLD
                    except Exception:
                        pass
                self._end(result.reason, diagnostic_detail=detail, expected_work=work)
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
            begin = self.store.begin_aged_history_retry if work["slow_retry"] else self.store.begin_history_read
            ticket = begin(work["record"].receipt_id, live_identity=identity)
        except ReceiptConflict as exc:
            detail = {
                "receipt_read_scope_rejected": "TICKET_SCOPE_REJECTED",
                "receipt_ledger_not_unverified": "TICKET_LEDGER_CHANGED",
                "receipt_read_capacity": "TICKET_CAPACITY",
            }.get(str(exc), "NONE")
            self._end("RECEIPT_READ_UNVERIFIED", diagnostic_detail=detail, expected_work=work)
            return
        if self._work is not work:
            return
        work["ticket"] = ticket
        if not work["submitted_read"]:
            # The historical ticket starts after the initial account probe.
            # Share its remaining window across history and final identity,
            # without renewing the ticket or the active-send deadline.
            ticket_remaining = ticket.expires_at - self.wall_clock()
            now = self.clock()
            if self._work is not work:
                return
            if now >= work["deadline"]:
                self._end("RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED",
                          diagnostic_detail="DEADLINE_EXPIRED", expected_work=work)
                return
            read_seconds = work["read_seconds"]
            work["deadline"] = min(work["started"] + 2 * read_seconds,
                                   now + min(read_seconds, ticket_remaining))
        work["phase"] = "history"
        self._diagnostic_state = "CHECKING_HISTORY"
        self._read_history(work)

    def _stopped_handoff_ticket(self, sid, record):
        """Require the same runtime stop and an independently cleaned message source."""
        fleet = getattr(self.host, "fleet", None)
        inspect = getattr(fleet, "store_metadata", None)
        inspect_source = getattr(fleet, "_source_metadata", None)
        ticket_for = getattr(self.controller, "pdd_stopped_receipt_ticket", None)
        if (not all(callable(method) for method in (inspect, inspect_source, ticket_for))
                or sid not in getattr(fleet, "_targets", ()) or sid in getattr(fleet, "_explicit_pause", ())):
            return None
        state = inspect(sid)
        if (state.get("phase") != "STOP_UNVERIFIED" or state.get("reason") != "DELIVERY_UNVERIFIED"
                or state.get("dispatch_pending") is True):
            return None
        source = inspect_source(sid)
        if (source.get("cleanup_done") is not True or source.get("cleanup_confirmed") is not True
                or source.get("receive_result_unverified") is True):
            return None
        return ticket_for(sid, record)

    def _can_isolate_idle_store(self, sid):
        """Only release a durable boot-time block, never an in-process send."""
        fleet = getattr(self.host, "fleet", None)
        metadata = getattr(fleet, "store_metadata", None)
        shutdown_state = getattr(self.controller, "shutdown_state", None)
        if not callable(metadata) or not callable(shutdown_state):
            return False
        state = metadata(sid)
        if (state.get("phase") != "BLOCKED" or state.get("reason") != "STORE_DELIVERY_UNVERIFIED"
                or sid in getattr(fleet, "_explicit_pause", ()) or sid in self.controller._sends):
            return False
        stopped = shutdown_state(sid)
        return all(stopped.get(flag) is False for flag in ("enabled", "pending", "in_flight", "unverified_dispatch"))

    def _read_history(self, work):
        prior = self._aged_history_retry.get(work["record"].receipt_id, _INITIAL_HISTORY_RETRY)
        extended_timeout = work.get("aged_history") is True and prior.extended_fetch
        script = build_pdd_receipt_reconcile_script(work["ticket"], extended_timeout=extended_timeout)
        # Qt's QVariant bridge turns large JS integers (including millisecond
        # request IDs) into floats. Keep the JSON wire and read the final
        # identity after READY, within the same browser invocation.
        script = ("JSON.stringify((()=>{const receipt=" + script.rstrip().removesuffix(";")
                  + ";if(receipt?.status==='READY')return {...receipt,final_identity:"
                  + _receipt_identity_expression() + "};return receipt;})())")
        def received(raw):
            if type(raw) is not str or len(raw) > 1_048_576:
                self._end("RECEIPT_HISTORY_UNVERIFIED", expected_work=work)
                return
            raw = json.loads(raw)
            if type(raw) is not dict:
                self._end("RECEIPT_HISTORY_UNVERIFIED", expected_work=work)
                return
            status = raw.get("status")
            final_identity_inline = "final_identity" in raw
            if final_identity_inline and status != "READY":
                self._end("RECEIPT_HISTORY_UNVERIFIED", expected_work=work)
                return
            if status == "PENDING":
                self._diagnostic_state = "WAITING_PLATFORM"
            elif status == "READY":
                work["envelope"], work["phase"] = raw, "final_identity"
                work["final_identity_inline"] = final_identity_inline
                self._diagnostic_state = "CHECKING_ACCOUNT"
                if final_identity_inline:
                    self._identity_received(work, raw.pop("final_identity"))
                else:
                    self._read_identity(work)
            else:
                reason = raw.get("reason")
                if status != "REJECTED" or type(reason) is not str or reason not in _HISTORY_READ_REJECTIONS:
                    reason = "RECEIPT_HISTORY_UNVERIFIED"
                detail = (_EXTENDED_HISTORY_TIMEOUT
                          if extended_timeout and reason == "RECEIPT_HISTORY_TIMEOUT" else "NONE")
                self._end(reason, diagnostic_detail=detail, expected_work=work)
        self._request(work, script, received)

    def dispose(self):
        self._assert_ui()
        self._disposed = True
        self.timer.stop()
        work, self._work = self._work, None
        self._resume_permits.clear()
        self._release_page_activity(work)
