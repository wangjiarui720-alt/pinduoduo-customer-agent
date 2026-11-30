"""Read-only, fixed-code receipt timeout diagnostics with offline fixtures."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests import test_reception_receipt_recovery as fixture_module
from ui import reception_receipt_recovery as recovery_module
from ui.reception_native_input import run_owned_page_script
from ui.reception_status_reporter import _receipt_recovery_state


class ReceiptTimeoutDiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_module.ReceiptRecoveryTests.setUpClass()

    def setUp(self):
        self.fixture = fixture_module.ReceiptRecoveryTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.recovery = self.fixture.recovery

    def test_deadline_while_identity_callback_waits_keeps_unknown(self):
        self.recovery.tick()
        self.fixture.db.now += 16
        self.recovery.tick()
        diag = self.recovery.diagnostic_snapshot()
        self.assertEqual(diag["last_reason"], "RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED")
        self.assertEqual((diag["last_detail"], diag["last_stage"], diag["last_waiting"], diag["last_elapsed_ms"]),
                         ("DEADLINE_EXPIRED", "identity", True, 16000))
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
        self.assertEqual(len(self.fixture.page.scripts), 1)
        self.assertEqual(self.fixture.results, [])
        # A late callback must not revive the terminated read.
        self.fixture.page.respond(self.fixture.identity())
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
        self.assertEqual(len(self.fixture.page.scripts), 1)

    def test_page_change_reports_context_not_timeout_and_preserves_unknown(self):
        self.recovery.tick()
        self.fixture.db.now += 2
        self.fixture.browser.page = fixture_module.Page()
        self.recovery.tick()
        diag = self.recovery.diagnostic_snapshot()
        self.assertEqual((diag["last_reason"], diag["last_detail"], diag["last_stage"], diag["last_waiting"]),
                         ("RECEIPT_READ_CONTEXT_CHANGED_OR_EXPIRED", "CONTEXT_CHANGED", "identity", True))
        self.assertEqual(diag["last_elapsed_ms"], 2000)
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
        self.assertEqual(self.fixture.results, [])

    def test_history_stage_and_waiting_are_diagnostic_only(self):
        self.fixture.begin_history()
        self.fixture.db.now += 16
        self.recovery.tick()
        diag = self.recovery.diagnostic_snapshot()
        self.assertEqual((diag["last_detail"], diag["last_stage"], diag["last_waiting"]),
                         ("DEADLINE_EXPIRED", "history", True))
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
        self.assertEqual(self.fixture.results, [])

    def test_history_reads_keep_the_owned_background_page_active_for_the_ticket_window(self):
        with patch.object(recovery_module, "run_owned_page_script", create=True,
                          wraps=run_owned_page_script) as run:
            self.recovery.tick()
            self.fixture.db.now += 3
            self.fixture.page.respond(self.fixture.identity())
        self.assertEqual([call.kwargs["timeout_ms"] for call in run.call_args_list], [15000, 15000])
        self.assertTrue(all(call.args[0] is self.fixture.page for call in run.call_args_list))
        self.assertIn("readonly_pdd_receipt_reconcile", self.fixture.page.scripts[-1])

    def test_historical_read_uses_its_ticket_after_a_slow_initial_identity_check(self):
        self.recovery.tick()
        self.fixture.db.now += 9
        self.fixture.page.respond(self.fixture.identity())
        ticket = self.recovery._work["ticket"]
        self.fixture.page.respond({"status": "PENDING"})

        self.fixture.db.now += 8
        self.recovery.tick()
        self.assertIsNotNone(self.recovery._work)
        self.assertEqual(self.recovery._work["phase"], "history")
        self.fixture.page.respond(self.fixture.db.envelope(ticket, self.fixture.record.context))
        self.fixture.db.now += 2
        self.fixture.page.respond(self.fixture.identity())

        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "ANSWER_PRESENT")
        self.assertEqual(self.recovery.diagnostic_snapshot()["last_result"], "CONFIRMED")

    def test_submitted_send_keeps_the_initial_deadline_after_slow_identity(self):
        with patch.object(recovery_module, "run_owned_page_script", wraps=run_owned_page_script) as run:
            self.recovery._start_read(self.fixture.sid, self.fixture.browser, self.fixture.page,
                                      self.fixture.record, submitted=True)
            self.fixture.db.now += 9
            self.fixture.page.respond(self.fixture.identity())
        self.assertEqual([call.kwargs["timeout_ms"] for call in run.call_args_list], [15000, 6000])
        self.fixture.db.now += 6
        self.recovery.tick()
        self.assertIsNone(self.recovery._work)
        self.assertEqual(self.recovery.diagnostic_snapshot()["last_detail"], "DEADLINE_EXPIRED")
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")

    def test_slow_ticket_creation_does_not_revive_an_expired_identity_read(self):
        begin = self.recovery.store.begin_history_read
        def slow_ticket(*args, **kwargs):
            self.fixture.db.now += 16
            return begin(*args, **kwargs)
        self.recovery.tick()
        with patch.object(self.recovery.store, "begin_history_read", side_effect=slow_ticket):
            self.fixture.page.respond(self.fixture.identity())
        self.assertIsNone(self.recovery._work)
        self.assertEqual(len(self.fixture.page.scripts), 1)
        self.assertEqual(self.recovery.diagnostic_snapshot()["last_detail"], "DEADLINE_EXPIRED")
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")

    def test_history_page_activity_spans_pending_and_final_identity(self):
        release = Mock()
        with patch.object(recovery_module, "hold_owned_page_active", create=True, return_value=release) as hold:
            ticket = self.fixture.begin_history()
            self.fixture.page.respond({"status": "PENDING"})
            self.fixture.db.now += 1
            self.recovery.tick()
            hold.assert_called_once_with(self.fixture.page)
            release.assert_not_called()
            self.fixture.page.respond(self.fixture.db.envelope(ticket, self.fixture.record.context))
            release.assert_not_called()
            self.fixture.page.respond(self.fixture.identity())
        release.assert_called_once_with()
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "ANSWER_PRESENT")

    def test_pending_history_timeout_releases_page_once(self):
        release = Mock()
        with patch.object(recovery_module, "hold_owned_page_active", create=True, return_value=release):
            self.fixture.begin_history()
            self.fixture.page.respond({"status": "PENDING"})
            self.fixture.db.now += 1
            self.recovery.tick()
            self.fixture.db.now += 15
            self.recovery.tick()
        self.fixture.page.respond({"status": "PENDING"})
        self.recovery.dispose()
        release.assert_called_once_with()
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
        self.assertEqual(self.fixture.results, [])

    def test_old_receipt_history_failure_spacing_is_bounded_and_keeps_reading(self):
        self.fixture.db.now += 3600
        for index, delay in enumerate((10, 30, 60, 120, 120)):
            self.fixture.begin_history()
            self.fixture.page.respond({"status": "REJECTED", "reason": "RECEIPT_HISTORY_TIMEOUT"})
            detail = self.recovery.diagnostic_snapshot()["last_detail"]
            self.assertEqual(detail, "EXTENDED_HISTORY_TIMEOUT" if index else "NONE")
            self.fixture.db.now += delay - 1
            self.recovery.tick()
            self.assertIsNone(self.recovery._work, f"Read restarted before {delay} seconds")
            self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
            self.fixture.db.now += 1

        self.fixture.finish_history(self.fixture.begin_history())
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "ANSWER_PRESENT")
        self.assertEqual(len(self.fixture.results), 1)

    def test_aged_history_timeout_extends_next_read_without_renewing_ticket(self):
        self.fixture.db.now += 3600
        self.fixture.begin_history()
        self.assertIn('"timeoutMs": 8000', self.fixture.page.scripts[-1])
        self.fixture.page.respond({"status": "REJECTED", "reason": "RECEIPT_HISTORY_TIMEOUT"})
        self.fixture.db.now += 10

        ticket = self.fixture.begin_history()
        self.assertIn('"timeoutMs": 12000', self.fixture.page.scripts[-1])
        self.assertEqual(ticket.expires_at - ticket.started_at, 15)
        self.assertEqual(self.recovery._work["deadline"] - self.fixture.db.now, 15)
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
        self.fixture.finish_history(ticket)
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "ANSWER_PRESENT")

    def test_two_distinct_aged_read_timeouts_give_the_next_read_its_own_bounded_window(self):
        fixture = self.fixture
        fixture.record = fixture.db.store.mark_submitted(fixture.record.receipt_id, submitted_at=fixture.db.now)
        fixture.db.now += 360
        first = fixture.begin_history()
        fixture.page.respond({"status": "REJECTED", "reason": "RECEIPT_HISTORY_TIMEOUT"})
        fixture.db.now += 10
        second = fixture.begin_history()
        self.assertEqual(second.expires_at - second.started_at, 15)
        fixture.page.respond({"status": "PENDING"})
        fixture.db.now += 16
        self.recovery.tick()
        self.assertIsNone(self.recovery._work)
        self.assertEqual(fixture.db.status(fixture.record.context), "SENT_UNVERIFIED")
        fixture.db.now += 30
        self.recovery.tick()
        fixture.db.now += 18  # The initial account callback missed the old 15s limit.
        fixture.page.respond(fixture.identity())
        work = self.recovery._work
        self.assertIsNotNone(work)
        ticket = work["ticket"]
        self.assertNotIn(ticket.read_token, (first.read_token, second.read_token))
        self.assertEqual(ticket.expires_at - ticket.started_at, 30)
        self.assertEqual(work["deadline"] - fixture.db.now, 30)
        self.assertIn('"timeoutMs": 24000', fixture.page.scripts[-1])
        fixture.db.now += 19
        fixture.finish_history(ticket)
        self.assertEqual(fixture.db.status(fixture.record.context), "ANSWER_PRESENT")
        self.assertEqual(len(fixture.results), 1)

    def prepare_guarded_receipt(self, *, isolate, age=3600):
        db = self.fixture.db
        db.ledger(self.fixture.record.context, "CANCELLED")
        db.store.settle_from_ledger(self.fixture.record.receipt_id)
        with patch.object(db, "context", return_value=db.context(source="guarded-source")):
            ledger, record = db.submitted_with_guard()
        self.fixture.record = record
        db.now += age
        if isolate:
            result = db.reconcile_idle(record, [db.rows(record.context)[1]])
            self.assertEqual(result.status, "ISOLATED")
        return ledger, record

    def finish_with_unlinked_answer(self):
        ticket = self.fixture.begin_history()
        context = self.fixture.record.context
        sent, source = self.fixture.db.rows(context)
        sent["pre_msg_id"] = "different-question"
        self.fixture.page.respond(self.fixture.db.envelope(ticket, context, [sent, source]))
        self.fixture.page.respond(self.fixture.identity())
        self.assertEqual(self.recovery.diagnostic_snapshot()["last_reason"], "RECEIPT_OUTBOUND_ORDER_UNVERIFIED")

    def test_aged_buyer_hold_with_unlinked_answer_uses_bounded_history_spacing(self):
        ledger, record = self.prepare_guarded_receipt(isolate=True)
        db, context = self.fixture.db, record.context
        for delay in (10, 30, 60, 120, 120):
            self.finish_with_unlinked_answer()
            self.assertEqual(self.recovery.diagnostic_snapshot()["last_detail"], "ORDER_UNVERIFIED_WITH_BUYER_HOLD")
            db.now += delay - 1
            self.recovery.tick()
            self.assertIsNone(self.recovery._work, f"Unlinked answer retried before {delay} seconds")
            self.assertEqual(db.status(context), "SENT_UNVERIFIED")
            self.assertTrue(ledger.pdd_buyer_delivery_held(context.shop_id, context.customer_id, context.conversation_id))
            db.now += 1

        self.fixture.finish_history(self.fixture.begin_history())
        self.assertEqual(db.status(context), "ANSWER_PRESENT")
        self.assertFalse(ledger.pdd_buyer_delivery_held(context.shop_id, context.customer_id, context.conversation_id))
        self.assertEqual(len(self.fixture.results), 1)

    def test_order_failure_keeps_short_retries_while_whole_store_is_guarded(self):
        ledger, record = self.prepare_guarded_receipt(isolate=False)
        for _ in range(3):
            self.finish_with_unlinked_answer()
            self.assertEqual(self.recovery.diagnostic_snapshot()["last_detail"], "NONE")
            self.assertTrue(ledger.store_guarded(record.context.platform, record.context.shop_id))
            self.fixture.db.now += 10

    def test_young_buyer_hold_with_unlinked_answer_keeps_short_retries(self):
        self.prepare_guarded_receipt(isolate=True, age=181)
        for _ in range(3):
            self.finish_with_unlinked_answer()
            self.fixture.db.now += 10

    def test_late_final_identity_callback_without_timer_cannot_confirm(self):
        ticket = self.fixture.begin_history()
        self.fixture.page.respond(self.fixture.db.envelope(ticket, self.fixture.record.context))
        self.fixture.db.now += 16
        self.fixture.page.respond(self.fixture.identity())
        diag = self.recovery.diagnostic_snapshot()
        self.assertEqual((diag["last_detail"], diag["last_stage"], diag["last_waiting"]),
                         ("DEADLINE_EXPIRED", "final_identity", True))
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
        self.assertEqual(self.fixture.results, [])

    def test_final_identity_deadline_exposes_bounded_elapsed_only(self):
        ticket = self.fixture.begin_history()
        self.fixture.page.respond(self.fixture.db.envelope(ticket, self.fixture.record.context))
        self.fixture.db.now += 1000
        self.recovery.tick()
        diag = self.recovery.diagnostic_snapshot()
        self.assertEqual((diag["last_detail"], diag["last_stage"], diag["last_waiting"], diag["last_elapsed_ms"]),
                         ("DEADLINE_EXPIRED", "final_identity", True, 600000))
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
        self.assertEqual(self.fixture.results, [])

    def test_reporter_revalidates_diagnostics_and_does_not_expose_input(self):
        raw = {"state": "READ_UNVERIFIED", "last_result": "UNVERIFIED", "last_reason": "RECEIPT_READ_UNVERIFIED",
               "last_detail": "PRIVATE-CUSTOMER", "last_stage": "PRIVATE-TOKEN", "last_waiting": 1,
               "last_final_identity_inline": 1,
               "last_elapsed_ms": "PRIVATE-RESPONSE"}
        recovery = SimpleNamespace(diagnostic_snapshot=Mock(return_value=raw))
        output = _receipt_recovery_state(SimpleNamespace(_receipt_recovery_init="CREATED", _receipt_recovery=recovery))
        self.assertEqual(output["last_detail"], "UNREPORTED")
        self.assertEqual(output["last_stage"], "UNREPORTED")
        self.assertNotIn("last_waiting", output)
        self.assertNotIn("last_final_identity_inline", output)
        self.assertNotIn("last_elapsed_ms", output)
        self.assertNotIn("PRIVATE", json.dumps(output))
        self.assertEqual(recovery.diagnostic_snapshot.call_count, 1)
        raw.update(last_detail="CONTEXT_CHANGED", last_stage="final_identity", last_waiting=False,
                   last_final_identity_inline=True, last_elapsed_ms=100)
        output = _receipt_recovery_state(SimpleNamespace(_receipt_recovery_init="CREATED", _receipt_recovery=recovery))
        self.assertEqual((output["last_detail"], output["last_stage"], output["last_waiting"], output["last_elapsed_ms"]),
                         ("CONTEXT_CHANGED", "final_identity", False, 100))
        self.assertIs(output["last_final_identity_inline"], True)


if __name__ == "__main__":
    unittest.main()
