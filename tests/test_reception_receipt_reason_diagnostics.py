"""Fixed-code receipt telemetry; all fixtures are temporary and offline."""
import json
import unittest

from tests import test_reception_receipt_recovery as fixture_module
from ui.reception_receipt_recovery import RECEIPT_DIAGNOSTIC_REASONS


class ReceiptReasonDiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_module.ReceiptRecoveryTests.setUpClass()

    def setUp(self):
        self.fixture = fixture_module.ReceiptRecoveryTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.recovery = self.fixture.recovery

    def test_real_account_mismatch_reports_fixed_reason_and_keeps_unknown(self):
        self.recovery.tick()
        self.fixture.page.respond(self.fixture.identity(operator="other-operator"))
        snapshot = self.recovery.diagnostic_snapshot()
        self.assertEqual(snapshot["last_result"], "UNVERIFIED")
        self.assertEqual(snapshot["last_reason"], "RECEIPT_ACCOUNT_IDENTITY_UNVERIFIED")
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
        self.assertEqual(self.fixture.results, [])
        self.assertNotIn("other-operator", json.dumps(snapshot))
        # A later retry delay does not erase the last terminal diagnostic.
        self.recovery.tick()
        self.assertEqual(self.recovery.diagnostic_snapshot()["last_reason"], "RECEIPT_ACCOUNT_IDENTITY_UNVERIFIED")

    def test_bad_account_response_is_distinct_and_never_reaches_history(self):
        self.recovery.tick()
        self.fixture.page.respond("PRIVATE-TOKEN")
        snapshot = self.recovery.diagnostic_snapshot()
        self.assertEqual(snapshot["last_reason"], "RECEIPT_ACCOUNT_RESPONSE_INVALID")
        self.assertEqual(len(self.fixture.page.scripts), 1)
        self.assertEqual(self.fixture.db.status(self.fixture.record.context), "SENT_UNVERIFIED")
        self.assertNotIn("PRIVATE", json.dumps(snapshot))

    def test_arbitrary_and_non_string_reasons_are_never_exposed(self):
        self.assertEqual(self.recovery.diagnostic_snapshot()["last_reason"], "NONE")
        for reason in ("PRIVATE-TOKEN", "RECEIPT_PRIVATE-TOKEN", None, {"message": "PRIVATE"}):
            with self.subTest(reason=type(reason).__name__):
                self.recovery._end(reason)
                snapshot = self.recovery.diagnostic_snapshot()
                self.assertEqual(snapshot["last_reason"], "UNREPORTED")
                self.assertNotIn("PRIVATE", json.dumps(snapshot))

    def test_known_history_reason_and_confirmation_use_fixed_vocabulary(self):
        self.assertIn("RECEIPT_SOURCE_MISSING_OR_AMBIGUOUS", RECEIPT_DIAGNOSTIC_REASONS)
        self.recovery._end("RECEIPT_SOURCE_MISSING_OR_AMBIGUOUS")
        self.assertEqual(self.recovery.diagnostic_snapshot()["last_reason"],
                         "RECEIPT_SOURCE_MISSING_OR_AMBIGUOUS")
        self.recovery._end("RECEIPT_OFFICIAL_ANSWER_PRESENT", confirmed=True)
        state = self.recovery.diagnostic_snapshot()
        self.assertEqual((state["last_result"], state["last_reason"]),
                         ("CONFIRMED", "RECEIPT_OFFICIAL_ANSWER_PRESENT"))
        # Diagnostic snapshot alone must not perform any page read.
        self.assertEqual(self.fixture.page.scripts, [])


if __name__ == "__main__":
    unittest.main()
