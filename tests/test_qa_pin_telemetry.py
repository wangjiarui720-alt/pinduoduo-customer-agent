"""QA diagnostics regression using isolated registries and fake pages."""
import io
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from tests import test_run_reception_auto_reply_test as base

from scripts import run_reception_auto_reply_test as qa


class PinTelemetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base.QaSdkPinnedConversationTests.setUpClass()

    def setUp(self):
        self.fixture = base.QaSdkPinnedConversationTests()
        with patch.object(base, "OneShotEngine", qa.OneShotEngine), patch.object(base, "make_controller_factory", qa.make_controller_factory):
            self.fixture.setUp()
        self.c, self.t = self.fixture.controller, self.fixture
        self.output = io.StringIO()
        self.path = Path(self.t.folder.name) / "diagnostic.json"
        self.monitor = qa.OneShotAcceptance(self.t.host, self.t.engine, self.path, output=self.output)

    def tearDown(self):
        self.t.assert_no_attempt()
        self.fixture.tearDown()

    def target(self):
        self.monitor.poll()
        return self.monitor.result["target"].copy()

    def test_checking_timeout_saved_once_and_old_callback_ignored(self):
        self.assertEqual(self.target()["pin_phase"], "not_requested")
        self.assertTrue(self.c.lock_current_test_conversation())
        token = self.c._qa_pin_pending["token"]
        checking = self.target()
        self.assertEqual(checking["pin_phase"], "checking")
        self.assertTrue(checking["pin_pending"])
        count = self.output.getvalue().count("native_one_shot_qa")
        self.target()
        self.assertEqual(self.output.getvalue().count("native_one_shot_qa"), count)
        self.c._pin_expired(token)
        rejected = self.target()
        self.assertEqual(rejected["pin_phase"], "rejected")
        self.assertEqual(rejected["pin_reject_code"], "PIN_READ_TIMEOUT")
        self.assertFalse(rejected["pin_pending"])
        self.assertNotEqual(checking, rejected)
        self.t.transport.respond(self.t.sid, self.t.raw())
        self.assertEqual(self.target(), rejected)

    def test_early_and_request_exception_have_fixed_codes_no_private_text(self):
        self.t.host.current_session_id = "private-other-session"
        self.assertFalse(self.c.lock_current_test_conversation())
        self.assertEqual(self.target()["pin_reject_code"], "PIN_EARLY_REJECTED")
        self.assertEqual(self.t.transport.pending, [])
        self.t.host.current_session_id = self.t.sid
        with patch.object(self.t.transport, "snapshot", side_effect=RuntimeError("PRIVATE_EXCEPTION_BODY")):
            self.assertFalse(self.c.lock_current_test_conversation())
        self.assertEqual(self.target()["pin_reject_code"], "PIN_REQUEST_EXCEPTION")
        self.assertNotIn("PRIVATE_EXCEPTION_BODY", self.path.read_text(encoding="utf-8") + self.output.getvalue())

    def test_guard_rejection_records_boolean_checks_and_discards_private_fields(self):
        self.assertTrue(self.c.lock_current_test_conversation())
        raw = self.t.raw()
        raw.update(at_latest=False, composer_empty=False, private_body="PRIVATE_RAW_BODY")
        self.t.transport.respond(self.t.sid, raw)
        self.c.qa_pin_last_checks.update(private_id="PRIVATE_CHECK_BODY", render_complete="PRIVATE_BOOL_BODY")
        target = self.target()
        self.assertEqual(target["pin_reject_code"], "PIN_SNAPSHOT_GUARD_REJECTED")
        self.assertFalse(target["last_pin_guard_checks"]["at_latest"])
        self.assertFalse(target["last_pin_guard_checks"]["composer_empty"])
        self.assertIsNone(target["last_pin_guard_checks"]["render_complete"])
        self.assertEqual(set(target["last_pin_guard_checks"]), set(qa.QA_PIN_GUARDS))
        evidence = self.path.read_text(encoding="utf-8") + self.output.getvalue()
        for secret in (self.t.sid, "official-", "PRIVATE_", base.EXPECTED_SOURCE, base.CANDIDATE):
            self.assertNotIn(secret, evidence)

    def test_old_request_cannot_override_new_check_or_retirement(self):
        self.assertTrue(self.c.lock_current_test_conversation())
        old = self.c._qa_pin_pending["token"]
        self.c._pin_expired(old)
        self.assertTrue(self.c.lock_current_test_conversation())
        current = self.c._qa_pin_pending["token"]
        checking = self.target()
        self.t.transport.respond(self.t.sid, self.t.raw())  # Expired A callback.
        self.c._pin_expired(old)
        self.assertEqual(self.c._qa_pin_pending["token"], current)
        self.assertEqual(self.target(), checking)
        self.t.transport.respond(self.t.sid, self.t.raw())  # Current B callback.
        self.assertEqual(self.target()["pin_phase"], "locked")
        self.c.set_enabled(self.t.sid, False)
        self.t.browser.view.loadStarted.emit()
        retired = self.target()
        self.assertEqual(retired["pin_phase"], "retired")
        self.assertTrue(retired["pin_runtime_retired"])
        self.assertFalse(retired["armed"])
        self.c._pin_receive(current, self.t.raw())
        self.c._pin_expired(current)
        self.assertEqual(self.target(), retired)

    def test_eligibility_tail_guard_is_classified_without_leaking_raw_details(self):
        self.assertTrue(self.c.lock_current_test_conversation())
        raw = self.t.raw()
        raw.update(at_latest=False, replyable=False, diagnostics=[], account_diagnostics=[],
                   eligibility_diagnostics=["LATEST_POSITION_UNVERIFIED", "PRIVATE_ELIGIBILITY_DETAIL",
                       "LATEST_POSITION_UNVERIFIED:PRIVATE_ELIGIBILITY_SUFFIX"],
                   private_body="PRIVATE_RAW_BODY")
        self.t.transport.respond(self.t.sid, raw)
        target = self.target()
        self.assertEqual(target["diagnostic_codes"], ["NOT_AT_LATEST", "OTHER_GUARD"])
        self.assertEqual(target["pin_reject_code"], "PIN_SNAPSHOT_GUARD_REJECTED")
        self.assertFalse(target["last_pin_guard_checks"]["at_latest"])
        self.assertFalse(target["armed"])
        self.assertFalse(target["at_latest"])
        expected_reader = {
            "frame_kind": "no_fixed_reader_error", "raw_result_present": True,
            "diagnostic_codes": [], "account_diagnostic_codes": [],
            "eligibility_diagnostic_codes": ["LATEST_POSITION_UNVERIFIED", "OTHER"],
            "account_identity_verified": True,
            "identity_fields_present": {key: True for key in
                ("shop_id", "operator_id", "customer_id", "conversation_id")},
            "document_epoch_present": True, "model_baseline_present": False,
            "position_proof_present": False,
        }
        self.assertEqual(target["last_reader_observation"], expected_reader)
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["target"]["last_reader_observation"], expected_reader)
        evidence = self.path.read_text(encoding="utf-8") + self.output.getvalue()
        for secret in ("PRIVATE_ELIGIBILITY_DETAIL", "PRIVATE_ELIGIBILITY_SUFFIX", "PRIVATE_RAW_BODY", self.t.sid,
                       "official-", "old-history", base.EXPECTED_SOURCE, base.CANDIDATE):
            self.assertNotIn(secret, evidence)


if __name__ == "__main__":
    unittest.main()
