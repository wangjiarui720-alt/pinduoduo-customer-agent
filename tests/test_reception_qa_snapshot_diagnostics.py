"""QA metadata only: synthetic owned pages, no account/profile/model or send."""
import copy
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

from scripts import run_reception_auto_reply_test as qa
from tests import test_run_reception_auto_reply_test as fixtures


class QaReaderDiagnosticSanitizerTests(unittest.TestCase):
    def test_raw_codes_are_exact_allowlisted_and_never_infer_from_aggregates(self):
        raw = {"identity": {"customer_id": "private-customer"},
               "diagnostics": ["IDENTITY_UNVERIFIED:private-id", "MESSAGE_UNVERIFIED",
                               "NATIVE_MESSAGE_LIST_UNAVAILABLE:private-detail", {"private": "value"}],
               "account_diagnostics": ["ACCOUNT_NETWORK_STATE_UNVERIFIED"],
               "eligibility_diagnostics": ["NATIVE_RENDER_PENDING"], "text": "private-body"}
        value = qa.sanitized_reader_observation(raw)
        self.assertEqual(value["diagnostic_codes"], ["OTHER"])
        self.assertEqual(value["account_diagnostic_codes"], ["ACCOUNT_NETWORK_STATE_UNVERIFIED"])
        self.assertEqual(value["eligibility_diagnostic_codes"], ["NATIVE_RENDER_PENDING"])
        self.assertNotIn("private", json.dumps(value))
        raw.update(account_diagnostics=[], eligibility_diagnostics=[])
        self.assertEqual(qa.sanitized_reader_observation(raw)["frame_kind"], "unknown")
        self.assertEqual(qa.sanitized_reader_observation({"account_diagnostics": ["private-detail"]})["frame_kind"], "unknown")
        self.assertEqual(qa.sanitized_reader_observation(None)["frame_kind"], "invalid_result")

    def test_retirement_cache_is_sanitized_again_and_non_booleans_remain_unknown(self):
        result = qa.sanitized_retirement_observation({
            "trigger": {"private": "trigger"}, "reason": ["private-reason"],
            "root_cause": "private-cause", "checks": {"context_matches": 1, "owned_page_matches": True,
                                                        "customer_id_matches": "private-id"},
            "reader": {"frame_kind": {"private": "kind"}, "diagnostic_codes": ["private-code"],
                       "identity_fields_present": {"customer_id": "private-customer"},
                       "raw_result_present": True, "raw": {"text": "private-body"}}}, retired=True)
        self.assertEqual(result["trigger"], "unknown")
        self.assertEqual(result["reason"], "unknown")
        self.assertEqual(result["root_cause"], "unknown")
        self.assertIsNone(result["checks"]["context_matches"])
        self.assertTrue(result["checks"]["owned_page_matches"])
        self.assertIsNone(result["checks"]["customer_id_matches"])
        self.assertEqual(result["reader"]["frame_kind"], "unknown")
        self.assertNotIn("private", json.dumps(result))


class QaSnapshotRetirementDiagnosticTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.QaSdkPinnedConversationTests.setUpClass()

    def setUp(self):
        self.fx = fixtures.QaSdkPinnedConversationTests(
            methodName="test_only_explicit_lock_arms_private_runtime_then_new_marker_may_evaluate_once")
        self.fx.setUp()
        self.fx.lock()

    def tearDown(self):
        self.fx.tearDown()

    def assert_no_action_and_retired(self):
        self.fx.assert_no_attempt()
        self.assertTrue(self.fx.controller._qa_runtime_retired)
        self.assertFalse(self.fx.controller.is_enabled(self.fx.sid))
        self.assertFalse(self.fx.controller.lock_current_test_conversation())

    def empty_frame(self, code):
        raw = self.fx.raw()
        raw["identity"].update(customer_id="", conversation_id="")
        for key in ("customer_id", "conversation_id"):
            raw["identity_sources"].pop(key)
        raw.update(diagnostics=[code], messages=[], latest_inbound=None, latest_message=None,
                   baseline={}, at_latest=False, composer_empty=False, send_enabled=False, replyable=False,
                   position_proof={"scroller_count": 0, "rendered_message_count": 0, "model_count": 0})
        raw.pop("attachments_present", None)  # Reader early return has not inspected the composer.
        return raw

    def observe(self, raw):
        self.fx.controller.tick()
        self.fx.transport.respond(self.fx.sid, raw)
        return self.fx.controller.qa_retirement_observation

    def test_list_early_return_retires_without_misreporting_a_verified_identity_change(self):
        record = self.observe(self.empty_frame("NATIVE_MESSAGE_LIST_UNAVAILABLE"))
        self.assert_no_action_and_retired()
        self.assertEqual(record["trigger"], "snapshot_context_guard")
        self.assertEqual(record["reason"], "reader_list_unavailable")
        self.assertEqual(record["root_cause"], "unknown")
        self.assertTrue(record["checks"]["owned_page_matches"])
        self.assertTrue(record["checks"]["controller_epoch_matches"])
        self.assertTrue(record["checks"]["registry_binding_matches"])
        self.assertTrue(record["checks"]["account_identity_verified"])
        self.assertIsNone(record["checks"]["customer_id_matches"])
        self.assertIsNone(record["checks"]["document_epoch_matches"])
        self.assertFalse(record["reader"]["identity_fields_present"]["customer_id"])
        self.assertFalse(record["reader"]["document_epoch_present"])

        before = copy.deepcopy(record)
        self.fx.controller._snapshot(self.fx.sid, self.fx.raw("late-complete-history"))
        output = io.StringIO()
        monitor = qa.OneShotAcceptance(self.fx.host, self.fx.engine,
            Path(self.fx.folder.name) / "diagnostic.json", output=output)
        monitor.poll()
        self.assertEqual(monitor.result["reason"], "test_context_retired_before_attempt")
        self.assertEqual(monitor.result["target"]["retirement_observation"], before)
        self.assertEqual(monitor.result["permit_state"], "available")
        for private in (self.fx.sid, "official-customer", "official-conversation", fixtures.CANDIDATE,
                        qa.EXPECTED_SOURCE, "late-complete-history"):
            self.assertNotIn(private, output.getvalue())

    def test_model_and_mst_failures_keep_their_exact_reader_codes(self):
        for code, reason in (("NATIVE_MESSAGE_MODELS_UNAVAILABLE", "reader_models_unavailable"),
                             ("NATIVE_MST_READ_FAILED", "reader_mst_read_failed")):
            with self.subTest(code=code):
                # Each subcase is an independent authorized-but-unattempted fake run.
                if self.fx.controller._qa_runtime_retired:
                    self.fx.tearDown()
                    self.setUp()
                record = self.observe(self.empty_frame(code))
                self.assertEqual(record["reason"], reason)
                self.assertEqual(record["reader"]["diagnostic_codes"], [code])
                self.assert_no_action_and_retired()

    def test_aggregate_codes_and_default_zero_counts_cannot_identify_reader_failure(self):
        raw = self.empty_frame("MESSAGE_UNVERIFIED")
        raw["diagnostics"].append("IDENTITY_UNVERIFIED")
        record = self.observe(raw)
        self.assertEqual(record["reader"]["diagnostic_codes"], ["OTHER"])
        self.assertEqual(record["reader"]["frame_kind"], "unknown")
        self.assertEqual(record["reason"], "snapshot_context_unverified")
        self.assert_no_action_and_retired()

    def test_route_failure_does_not_claim_user_navigation_or_process_failure(self):
        raw = self.empty_frame("PAGE_ROUTE_MISMATCH")
        raw["identity"].update(shop_id="", operator_id="")
        raw["identity_sources"] = {}
        raw.update(account_identity_verified=False, account_diagnostics=["ACCOUNT_PAGE_ROUTE_MISMATCH"])
        record = self.observe(raw)
        self.assertEqual(record["reason"], "reader_route_unverified")
        self.assertEqual(record["root_cause"], "unknown")
        self.assertTrue(record["checks"]["owned_page_matches"])
        self.assert_no_action_and_retired()

    def test_verified_conversation_difference_is_distinct_from_missing_identity(self):
        raw = self.fx.raw()
        raw["identity"]["customer_id"] = "different-private-customer"
        record = self.observe(raw)
        self.assertEqual(record["reason"], "verified_conversation_identity_mismatch")
        self.assertIs(record["checks"]["customer_id_matches"], False)
        self.assertEqual(record["reader"]["diagnostic_codes"], [])
        self.assertNotIn("different-private", json.dumps(record))
        self.assert_no_action_and_retired()

    def test_verified_account_difference_is_distinct_from_reader_unavailability(self):
        raw = self.fx.raw()
        raw["identity"]["operator_id"] = "different-private-operator"
        record = self.observe(raw)
        self.assertEqual(record["reason"], "verified_account_identity_mismatch")
        self.assertIs(record["checks"]["operator_id_matches"], False)
        self.assert_no_action_and_retired()

    def test_present_changed_document_epoch_is_distinct_from_absent_epoch(self):
        raw = self.fx.raw()
        raw["baseline"]["document_epoch"] = "different-private-document"
        record = self.observe(raw)
        self.assertEqual(record["reason"], "observed_page_context_difference")
        self.assertIs(record["checks"]["document_epoch_matches"], False)
        self.assertTrue(record["reader"]["document_epoch_present"])
        self.assertNotIn("different-private", json.dumps(record))
        self.assert_no_action_and_retired()

    def test_removed_registry_binding_records_the_failed_guard_even_if_normalization_raises(self):
        with patch.object(self.fx.registry, "get", return_value=None):
            with self.assertRaises(ValueError):
                self.fx.controller._snapshot(self.fx.sid, self.fx.raw())
        record = self.fx.controller.qa_retirement_observation
        self.assertEqual(record["trigger"], "snapshot_registry_guard")
        self.assertEqual(record["reason"], "registry_binding_guard_failed")
        self.assertIs(record["checks"]["registry_binding_matches"], False)
        self.assertIsNone(record["checks"]["registry_account_verified"])
        self.assert_no_action_and_retired()

    def test_non_snapshot_retirement_has_unknown_source_instead_of_reusing_last_good_frame(self):
        self.fx.controller.set_enabled(self.fx.sid, False)
        monitor = qa.OneShotAcceptance(self.fx.host, self.fx.engine,
            Path(self.fx.folder.name) / "diagnostic.json", output=io.StringIO())
        monitor.poll()
        record = monitor.result["target"]["retirement_observation"]
        self.assertEqual(record["trigger"], "unknown")
        self.assertEqual(record["reason"], "unknown")
        self.assertIsNone(record["reader"])
        self.assert_no_action_and_retired()


if __name__ == "__main__":
    unittest.main()
