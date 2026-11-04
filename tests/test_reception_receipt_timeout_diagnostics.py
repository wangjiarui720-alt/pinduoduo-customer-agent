"""Read-only, fixed-code receipt timeout diagnostics with offline fixtures."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from tests import test_reception_receipt_recovery as fixture_module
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
               "last_elapsed_ms": "PRIVATE-RESPONSE"}
        recovery = SimpleNamespace(diagnostic_snapshot=Mock(return_value=raw))
        output = _receipt_recovery_state(SimpleNamespace(_receipt_recovery_init="CREATED", _receipt_recovery=recovery))
        self.assertEqual(output["last_detail"], "UNREPORTED")
        self.assertEqual(output["last_stage"], "UNREPORTED")
        self.assertNotIn("last_waiting", output)
        self.assertNotIn("last_elapsed_ms", output)
        self.assertNotIn("PRIVATE", json.dumps(output))
        self.assertEqual(recovery.diagnostic_snapshot.call_count, 1)
        raw.update(last_detail="CONTEXT_CHANGED", last_stage="history", last_waiting=False, last_elapsed_ms=100)
        output = _receipt_recovery_state(SimpleNamespace(_receipt_recovery_init="CREATED", _receipt_recovery=recovery))
        self.assertEqual((output["last_detail"], output["last_stage"], output["last_waiting"], output["last_elapsed_ms"]),
                         ("CONTEXT_CHANGED", "history", False, 100))


if __name__ == "__main__":
    unittest.main()
