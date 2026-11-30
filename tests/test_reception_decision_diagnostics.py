"""Content/identifier privacy and precise, non-authoritative gate diagnostics."""
import json
import unittest
from core.reception_auto_reply import ReplyOutcome
from core.reception_decision_diagnostics import project_reply_decision


class ReplyDecisionDiagnosticsTests(unittest.TestCase):
    def test_existing_outcome_and_cached_verdict_are_separate_and_read_only(self):
        outcome = ReplyOutcome("DRAFT_REVIEW", "jev_rejected", "PRIVATE_JOB", "PRIVATE_CANDIDATE")
        value = project_reply_decision(outcome, "intent=aftersale(0.97) auto=0.91 anger=0.30 refund_risk=0.85; gate=risk_intent:aftersale")
        self.assertEqual((value["last_status"], value["last_reason"]), ("DRAFT_REVIEW", "jev_rejected"))
        self.assertEqual(value["last_candidate_verdict"], {"available": True, "intent": "aftersale",
            "intent_conf": 0.97, "auto": 0.91, "anger": 0.3, "refund_risk": 0.85, "gate": "risk_intent"})
        self.assertFalse(value["can_send"])
        self.assertNotIn("PRIVATE", json.dumps(value))
        self.assertEqual(outcome.candidate_text, "PRIVATE_CANDIDATE")

    def test_unknown_reasons_and_status_do_not_leak_uppercase_private_values(self):
        value = project_reply_decision(ReplyOutcome("PRIVATE_STATUS", "PRIVATE_REASON", "PRIVATE_JOB", "PRIVATE_BODY"))
        self.assertEqual(value, {"can_send": False, "last_status": "UNREPORTED", "last_reason": "UNREPORTED"})

    def test_a_prior_buyer_hold_is_reported_without_job_or_content(self):
        outcome = ReplyOutcome("DRAFT_REVIEW", "buyer_delivery_held", "PRIVATE_JOB", "PRIVATE_BODY")
        self.assertEqual(project_reply_decision(outcome),
                         {"can_send": False, "last_status": "DRAFT_REVIEW", "last_reason": "buyer_delivery_held"})

    def test_unsafe_summary_values_unknown_intent_extra_text_and_unknown_gate_are_not_exported(self):
        for summary in ("intent=PRIVATE_CUSTOMER(1.00) auto=1.00 anger=0.00 refund_risk=0.00; gate=ok",
                        "intent=other(1.00) auto=1.00 anger=0.00 refund_risk=0.00; gate=PRIVATE_URL",
                        "intent=other(1.00) auto=1.00 anger=0.00 refund_risk=0.00; gate=risk_intent:private_name",
                        "intent=other(1.00) auto=1.00 anger=0.00 refund_risk=0.00 PRIVATE_BODY"):
            with self.subTest(summary=summary):
                self.assertIsNone(project_reply_decision(None, summary))

    def test_nonfinite_negative_and_out_of_range_scores_are_not_exported(self):
        for field, value in (("auto", "NaN"), ("intent_conf", "-0.1"), ("refund_risk", "1.01"), ("anger", "2.01")):
            fields = {"auto": "0.90", "intent_conf": "0.99", "anger": "0.00", "refund_risk": "0.01"}
            fields[field] = value
            summary = "intent=other({intent_conf}) auto={auto} anger={anger} refund_risk={refund_risk}; gate=ok".format(**fields)
            self.assertIsNone(project_reply_decision(None, summary))

    def test_unavailable_summary_exposes_no_free_form_error(self):
        self.assertEqual(project_reply_decision(None, "jev_unavailable(PRIVATE_API_TOKEN_OR_URL)"),
            {"can_send": False, "last_candidate_verdict": {"available": False}})

    def test_missing_scores_are_not_invented(self):
        result = project_reply_decision(None, "intent=other(?) auto=? anger=? refund_risk=?; gate=missing_anger")
        self.assertEqual(result["last_candidate_verdict"], {"available": True, "intent": "other", "gate": "missing_anger"})

    def test_advisory_scores_remain_visible_without_a_send_veto(self):
        result = project_reply_decision(None, "intent=aftersale(0.95) auto=0.20 anger=1.00 refund_risk=0.80; jve_advisory=available; send_gate=not_used")
        self.assertEqual(result["jve_mode"], "advisory")
        self.assertFalse(result["jve_blocks_send"])
        self.assertEqual(result["last_candidate_verdict"]["auto"], .2)
        self.assertNotIn("gate", result["last_candidate_verdict"])
        self.assertFalse(result["can_send"])

    def test_unavailable_advice_does_not_leak_errors_or_invent_scores(self):
        result = project_reply_decision(None, "PRIVATE_ERROR; jve_advisory=unavailable; send_gate=not_used")
        self.assertEqual(result["last_candidate_verdict"], {"available": False})
        self.assertFalse(result["jve_blocks_send"])
        self.assertNotIn("PRIVATE", json.dumps(result))

    def test_arbitrary_objects_and_truthy_inputs_are_not_read(self):
        class Unsafe:
            def __getattribute__(self, key):
                raise AssertionError("must not inspect arbitrary object")
        self.assertIsNone(project_reply_decision(Unsafe(), 1))
        self.assertIsNone(project_reply_decision(None, True))

    def test_returned_projection_cannot_mutate_existing_runtime(self):
        outcome = ReplyOutcome("DRAFT_REVIEW", "policy_rejected")
        first = project_reply_decision(outcome, "intent=other(1.00) auto=0.90 anger=0.00 refund_risk=0.01; gate=configured_auto_reply_scope_blocked")
        first["last_candidate_verdict"]["auto"] = 0
        second = project_reply_decision(outcome, "intent=other(1.00) auto=0.90 anger=0.00 refund_risk=0.01; gate=configured_auto_reply_scope_blocked")
        self.assertEqual(second["last_candidate_verdict"]["auto"], 0.9)
