"""Temporary SQLite and queued fake Qt pages; no network or real accounts."""
import os
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QApplication

from core.reception_receipts import PddReceiptStore
from tests import test_reception_receipts as receipt_fixtures
from ui.reception_receipt_recovery import PddReceiptRecovery


class Page:
    def __init__(self):
        self.scripts, self.callbacks = [], []

    def runJavaScript(self, script, callback):
        self.scripts.append(script)
        self.callbacks.append(callback)

    def respond(self, raw):
        # Match the production JSON wire boundary for history reads; identity
        # callbacks still use Qt's ordinary object bridge.
        if self.scripts[-1].startswith("JSON.stringify(") and type(raw) is dict:
            raw = json.dumps(raw)
        self.callbacks.pop(0)(raw)


class ReceiptRecoveryTests(unittest.TestCase):
    def test_idle_tick_list_reentry_preserves_successor(self):
        successor = {"sid": "other"}
        def reenter():
            self.recovery._work = successor
            return [self.record]
        with patch.object(self.recovery.store, "list_unresolved", side_effect=reenter):
            self.recovery.tick()
        self.assertIs(self.recovery._work, successor)
        self.assertEqual(self.page.scripts, [])

    def test_idle_tick_binding_reentry_preserves_successor(self):
        successor = {"sid": "other"}
        def reenter(*args):
            self.recovery._work = successor
            return self.browser, self.page
        with patch.object(self.recovery, "_bound", side_effect=reenter):
            self.recovery.tick()
        self.assertIs(self.recovery._work, successor)
        self.assertEqual(self.page.scripts, [])

    def test_idle_tick_cannot_reenter_and_duplicate_read(self):
        calls = []
        original = self.recovery.store.list_unresolved
        def reenter():
            calls.append(None)
            if len(calls) == 1:
                self.recovery.tick()
            return original()
        with patch.object(self.recovery.store, "list_unresolved", side_effect=reenter):
            self.recovery.tick()
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(self.page.scripts), 1)

    def test_idle_tick_clock_reentry_preserves_successor(self):
        for reentry_call in (1, 2):
            with self.subTest(reentry_call=reentry_call):
                successor = {"sid": "other"}
                calls = []
                self.recovery._work = None
                def reenter():
                    calls.append(None)
                    if len(calls) == reentry_call:
                        self.recovery._work = successor
                    return self.db.now
                with patch.object(self.recovery, "clock", side_effect=reenter):
                    self.recovery.tick()
                self.assertIs(self.recovery._work, successor)
                self.assertEqual(self.page.scripts, [])

    def test_tick_binding_reentry_does_not_end_successor(self):
        old = {"sid": self.sid, "record": self.record, "browser": self.browser,
               "page": self.page, "started": self.db.now, "phase": "identity", "waiting": True}
        successor = {"sid": "other"}
        self.recovery._work = old
        def reenter(*args):
            self.recovery._work = successor
            return None
        with patch.object(self.recovery, "_bound", side_effect=reenter):
            self.recovery.tick()
        self.assertIs(self.recovery._work, successor)

    def test_tick_clock_reentry_does_not_end_successor(self):
        old = {"sid": self.sid, "record": self.record, "browser": self.browser,
               "page": self.page, "started": self.db.now, "phase": "identity", "waiting": True}
        successor = {"sid": "other"}
        self.recovery._work = old
        def reenter():
            self.recovery._work = successor
            return self.db.now + 20
        with patch.object(self.recovery, "clock", side_effect=reenter):
            self.recovery.tick()
        self.assertIs(self.recovery._work, successor)

    def test_end_clock_reentry_preserves_successor_state(self):
        old = {"sid": self.sid, "record": self.record, "phase": "identity", "waiting": True}
        successor = {"sid": "other"}
        self.recovery._work = old
        def reenter():
            self.recovery._work = successor
            self.recovery.phase = "READING"
            return self.db.now
        with patch.object(self.recovery, "clock", side_effect=reenter):
            self.recovery._end("RECEIPT_PAGE_CHANGED")
        self.assertIs(self.recovery._work, successor)
        self.assertEqual(self.recovery.phase, "READING")

    def test_history_confirm_reentry_does_not_end_or_signal_successor(self):
        ticket = self.begin_history()
        self.page.respond(self.db.envelope(ticket, self.record.context))
        successor = {"sid": "other"}
        def reenter(*args, **kwargs):
            self.recovery._work = successor
            return SimpleNamespace(status="CONFIRMED", reason="RECEIPT_OFFICIAL_ANSWER_PRESENT",
                                   outgoing_message_id="synthetic")
        with patch.object(self.recovery.store, "confirm_history", side_effect=reenter):
            self.page.respond(self.identity())
        self.assertIs(self.recovery._work, successor)
        self.assertEqual(self.results, [])

    def test_current_rechecks_work_after_account_binding_reentry(self):
        old = {"sid": self.sid, "record": self.record, "browser": self.browser, "page": self.page}
        successor = {"sid": "other"}
        self.recovery._work = old
        def reenter(*args):
            self.recovery._work = successor
            return self.browser, self.page
        with patch.object(self.recovery, "_bound", side_effect=reenter):
            self.assertFalse(self.recovery._current(old))
        self.assertIs(self.recovery._work, successor)

    def test_stale_request_cannot_end_reentrant_successor(self):
        old = {"sid": self.sid, "record": self.record, "browser": self.browser, "page": self.page}
        successor = {"sid": "other"}
        self.recovery._work = old
        def reenter(*args):
            self.recovery._work = successor
            return None
        with patch.object(self.recovery, "_bound", side_effect=reenter):
            self.recovery._request(old, "READ_ONLY", lambda raw: None)
        self.assertIs(self.recovery._work, successor)
        self.assertEqual(self.page.scripts, [])

    def test_callback_exception_does_not_end_successor(self):
        old = {"sid": self.sid, "record": self.record, "browser": self.browser,
               "page": self.page, "started": self.db.now, "deadline": self.db.now + 15, "waiting": False}
        successor = {"sid": "other"}
        self.recovery._work = old
        def callback(_raw):
            self.recovery._work = successor
            raise RuntimeError("synthetic callback failure")
        self.recovery._request(old, "READ_ONLY", callback)
        self.page.respond({})
        self.assertIs(self.recovery._work, successor)

    def test_page_exception_after_callback_does_not_end_successor(self):
        old = {"sid": self.sid, "record": self.record, "browser": self.browser,
               "page": self.page, "started": self.db.now, "deadline": self.db.now + 15, "waiting": False}
        successor = {"sid": "other"}
        self.recovery._work = old
        def page_call(_script, callback):
            callback({})
            raise RuntimeError("synthetic page failure")
        self.page.runJavaScript = page_call
        self.recovery._request(old, "READ_ONLY", lambda _raw: setattr(self.recovery, "_work", successor))
        self.assertIs(self.recovery._work, successor)

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["receipt-recovery-offline-tests"])

    def setUp(self):
        self.db = receipt_fixtures.ReceiptStoreTests()
        self.db.setUp()
        self.addCleanup(self.db.doCleanups)
        self.record = self.db.save()
        self.page = Page()
        self.session = dict(session_id="local-session-a", platform="pinduoduo", identity_verified=True,
            shop_id="shop-a", user_id="operator-a", auto_reply_enabled=False)
        self.sid = self.session["session_id"]
        self.controller = QObject()
        self.controller._sends = {}
        self.controller._page = lambda browser: browser.page
        self.browser = SimpleNamespace(page=self.page)
        self.controller.host = SimpleNamespace(
            registry=SimpleNamespace(get=lambda sid: self.session if sid == self.sid else None,
                list_sessions=lambda: [self.session]), browsers={self.sid: self.browser},
            account_states={self.sid: "verified"}, page_states={self.sid: ("ready", "")})
        # A new store instance models reopening an already persisted receipt.
        store = PddReceiptStore(self.db.path, clock=lambda: self.db.now)
        self.recovery = PddReceiptRecovery(self.controller, store=store, autostart=False,
            clock=lambda: self.db.now, wall_clock=lambda: self.db.now)
        self.addCleanup(self.recovery.dispose)
        self.results = []
        self.recovery.receipt_confirmed.connect(lambda sid, value: self.results.append((sid, value)))

    def identity(self, *, epoch="1234567.5", operator="operator-a"):
        return {"document_epoch": epoch, "account": {"schema_version": 1, "platform": "pinduoduo",
            "account_identity_verified": True, "identity": {"shop_id": "shop-a", "operator_id": operator},
            "identity_sources": {key: {"kind": "window_descriptor", "global_key": "synthetic",
                "path": [key], "evidence": "synthetic owned account"} for key in ("shop_id", "operator_id")},
            "account_state": {"login_expired": False, "network_error": False}, "account_diagnostics": []}}

    def begin_history(self):
        self.recovery.tick()
        self.assertIn("readonly_pdd_receipt_identity", self.page.scripts[-1])
        self.page.respond(self.identity())
        self.assertIn("readonly_pdd_receipt_reconcile", self.page.scripts[-1])
        return self.recovery._work["ticket"]

    def finish_history(self, ticket):
        self.page.respond(self.db.envelope(ticket, self.record.context))
        self.assertIn("readonly_pdd_receipt_identity", self.page.scripts[-1])
        self.page.respond(self.identity())

    def test_restart_reads_owned_history_and_confirms_without_arming_or_send(self):
        ticket = self.begin_history()
        self.finish_history(ticket)
        self.assertEqual(self.db.status(self.record.context), "ANSWER_PRESENT")
        self.assertEqual(len(self.results), 1)
        sid, payload = self.results[0]
        self.assertEqual(sid, self.sid)
        self.assertEqual(payload["outgoing_message_id"], "outgoing-a")
        self.assertEqual(payload["platform"], "pinduoduo")
        self.assertIsNone(payload["resume_permit"])
        self.assertNotIn("source_text", payload)
        self.assertNotIn("candidate_text", payload)
        self.assertFalse(self.session["auto_reply_enabled"])
        self.assertEqual(len(self.page.scripts), 3)
        self.recovery.tick()
        self.assertEqual(len(self.page.scripts), 3)

    def test_pending_response_stays_unknown_and_reuses_same_ticket(self):
        ticket = self.begin_history()
        pending = self.db.envelope(ticket, self.record.context)
        pending.update(status="PENDING", raw=None)
        self.page.respond(pending)
        self.assertEqual(self.db.status(self.record.context), "SENT_UNVERIFIED")
        self.assertEqual(self.results, [])
        first_script = self.page.scripts[-1]
        self.recovery.tick()
        self.assertEqual(self.page.scripts[-1], first_script)
        self.finish_history(ticket)
        self.assertEqual(len(self.results), 1)

    def test_invalid_or_oversized_json_wire_never_settles_or_emits(self):
        for raw in ('{broken', '[]', 'null', '"not an envelope"', 'x' * 1_048_577):
            with self.subTest(kind=raw[:20]):
                self.db.now += 11
                self.begin_history()
                self.page.respond(raw)
                self.assertEqual(self.results, [])
                self.assertEqual(self.db.status(self.record.context), "SENT_UNVERIFIED")
                self.assertEqual(self.recovery.phase, "WAIT")

    def test_account_change_before_read_is_rejected(self):
        self.recovery.tick()
        self.page.respond(self.identity(operator="other-operator"))
        self.assertEqual(len(self.page.scripts), 1)
        self.assertEqual(self.results, [])
        self.assertEqual(self.db.status(self.record.context), "SENT_UNVERIFIED")

    def test_current_account_and_document_rechecked_after_history(self):
        for change in ({"operator": "other-operator"}, {"epoch": "9999"}):
            with self.subTest(change=change):
                self.db.now += 11
                ticket = self.begin_history()
                self.page.respond(self.db.envelope(ticket, self.record.context))
                self.page.respond(self.identity(**change))
                self.assertEqual(self.results, [])
                self.assertEqual(self.db.status(self.record.context), "SENT_UNVERIFIED")

    def test_history_result_can_carry_the_fresh_final_identity(self):
        ticket = self.begin_history()
        ready = self.db.envelope(ticket, self.record.context)
        self.db.now += 14
        self.page.respond({**ready, "final_identity": self.identity()})

        self.assertEqual(len(self.page.scripts), 2)
        self.assertEqual(self.db.status(self.record.context), "ANSWER_PRESENT")
        self.assertEqual(len(self.results), 1)
        self.assertIs(self.recovery.diagnostic_snapshot()["last_final_identity_inline"], True)

    def test_inline_final_identity_keeps_the_receipt_pending_if_scope_changes(self):
        for identity in (None, self.identity(operator="other-operator"), self.identity(epoch="9999")):
            with self.subTest(identity=identity):
                self.db.now += 11
                ticket = self.begin_history()
                ready = self.db.envelope(ticket, self.record.context)
                self.page.respond({**ready, "final_identity": identity})

                self.assertEqual(self.db.status(self.record.context), "SENT_UNVERIFIED")
                self.assertEqual(self.recovery.phase, "WAIT")
                self.assertEqual(self.page.callbacks, [])
                self.assertEqual(self.results, [])

    def test_inline_final_identity_after_deadline_cannot_confirm(self):
        ticket = self.begin_history()
        ready = self.db.envelope(ticket, self.record.context)
        self.db.now += 16
        self.page.respond({**ready, "final_identity": self.identity()})

        self.assertEqual(len(self.page.scripts), 2)
        self.assertEqual(self.db.status(self.record.context), "SENT_UNVERIFIED")
        self.assertEqual(self.recovery.diagnostic_snapshot()["last_detail"], "DEADLINE_EXPIRED")
        self.assertEqual(self.results, [])

    def test_replaced_page_discards_late_callback(self):
        ticket = self.begin_history()
        self.browser.page = Page()
        self.page.respond(self.db.envelope(ticket, self.record.context))
        self.assertEqual(self.results, [])
        self.assertEqual(self.db.status(self.record.context), "SENT_UNVERIFIED")

    def test_disposal_discards_callback_without_marking_or_resuming(self):
        ticket = self.begin_history()
        self.recovery.dispose()
        self.page.respond(self.db.envelope(ticket, self.record.context))
        self.assertEqual(self.results, [])
        self.assertEqual(self.db.status(self.record.context), "SENT_UNVERIFIED")

    def test_live_send_keeps_ownership_until_it_finishes(self):
        self.controller._sends[self.sid] = object()
        self.recovery.tick()
        self.assertEqual(self.page.scripts, [])
        self.controller._sends.clear()
        self.begin_history()

    def test_ambiguous_duplicate_account_binding_never_chooses_a_page(self):
        other = dict(self.session, session_id="other-local-session")
        host = self.controller.host
        host.registry = SimpleNamespace(get=lambda sid: self.session if sid == self.sid else other,
            list_sessions=lambda: [self.session, other])
        host.browsers[other["session_id"]] = SimpleNamespace(page=Page())
        host.account_states[other["session_id"]] = "verified"
        host.page_states[other["session_id"]] = ("ready", "")
        self.recovery.tick()
        self.assertEqual(self.page.scripts, [])

    def state(self):
        context = self.record.context
        source = SimpleNamespace(platform=context.platform, session_id=self.sid, shop_id=context.shop_id,
            operator_id=context.operator_id, customer_uid=context.customer_id, conversation_id=context.conversation_id,
            message_id=context.source_message_id, source_text=context.source_text)
        reservation = SimpleNamespace(job=SimpleNamespace(snapshot=source, message_key=context.message_key),
            reservation_id=context.reservation_id, candidate_text=context.candidate_text)
        return {"reservation": reservation, "expected": {"baseline": {
            "message_ids": list(context.baseline_message_ids), "model_message_ids": [context.source_message_id],
            "document_epoch": context.baseline_document_epoch}}}

    def test_capture_persists_before_submission_and_permit_remains_memory_only(self):
        permit = object()
        self.controller.host.fleet = SimpleNamespace(capture_receipt_resume_permit=Mock(return_value=permit))
        state = self.state()
        self.recovery.capture_before_send(self.sid, state)
        self.assertEqual(state["receipt_id"], self.record.receipt_id)
        self.assertEqual(self.recovery.store.get(self.record.receipt_id).state, "RESERVED")
        self.recovery.mark_submitted(state)
        self.assertEqual(self.recovery.store.get(self.record.receipt_id).state, "SUBMITTED")
        ticket = self.begin_history()
        self.finish_history(ticket)
        self.assertIs(self.results[0][1]["resume_permit"], permit)
        self.assertEqual(self.recovery._resume_permits, {})

    def test_normal_confirmed_or_cancelled_attempt_settles_without_recovery_signal(self):
        state = self.state()
        self.recovery.capture_before_send(self.sid, state)
        self.db.ledger(self.record.context, "SENT")
        self.recovery.finish_attempt(state)
        self.assertEqual(self.recovery.store.get(self.record.receipt_id).state, "SETTLED_SENT")
        self.recovery.tick()
        self.assertEqual(self.results, [])
        self.assertEqual(self.page.scripts, [])

    def test_read_timeout_keeps_durable_unknown_and_does_not_retry_send(self):
        self.begin_history()
        self.db.now += 16
        self.recovery.tick()
        self.assertEqual(self.recovery.phase, "WAIT")
        self.assertEqual(self.db.status(self.record.context), "SENT_UNVERIFIED")
        self.assertEqual(self.results, [])


if __name__ == "__main__":
    unittest.main()
