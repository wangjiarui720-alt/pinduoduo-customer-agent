"""Privacy and limits of the no-send runtime sampler."""
import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from scripts.run_reception_readonly_diagnostics import callback_status, metadata_script, sanitize_sample


class ReadonlyMetadataTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "Node required for the synthetic DOM")
    def test_pdd_sample_distinguishes_missing_composer_and_nonempty_draft(self):
        from tests.test_reception_pinduoduo_send_closure import PddReaderHarnessTests

        harness = PddReaderHarnessTests()
        script = metadata_script("shop-actual-1", "synthetic-operator", platform="pinduoduo")
        for composer, code in ((None, "COMPOSER_UNAVAILABLE"), ("synthetic-draft", "MANUAL_INPUT_PRESENT")):
            with self.subTest(code=code):
                output = harness.run_harness(script, composer=composer)
                sample = sanitize_sample(output["result"])
                self.assertIn(code, sample["codes"])
                self.assertIsNone(sample["message_list_count"])
                self.assertIs(sample["render_pending"], False)
                self.assertIsNone(sample["rendered_tail_matches_model"])
                self.assertEqual(output["clicks"], 0)
                self.assertEqual(output["composer"], composer or "")
                self.assertNotIn("synthetic-draft", json.dumps(output["result"]))

    def test_late_or_previous_document_callbacks_are_rejected_at_receive_time(self):
        values = dict(now=14.9, started=0, duration=90, requested_at=10,
            request_generation=3, current_generation=3, page_ready=True, official_route=True)
        self.assertEqual(callback_status(**values), "current")
        for changes, expected in (({"now": 15}, "sample_timeout"),
                                  ({"now": 90}, "duration_complete"),
                                  ({"current_generation": 4}, "stale_document"),
                                  ({"page_ready": False}, "page_not_ready"),
                                  ({"official_route": False}, "page_not_ready")):
            with self.subTest(changes=changes):
                self.assertEqual(callback_status(**(values | changes)), expected)

    def test_callback_payload_is_allowlisted_and_rejects_coerced_types(self):
        value = sanitize_sample({"raw_kind": "metadata", "account_identity_verified": True,
            "binding_matches": 1, "at_latest": "true", "model_count": True,
            "message_count": -1, "message_list_count": 10001, "rendered_message_count": 3,
            "customer_id": "PRIVATE_ID", "text": "PRIVATE_TEXT", "url": "PRIVATE_URL",
            "codes": ["NATIVE_MESSAGE_LIST_UNAVAILABLE", "PRIVATE_CODE", {"private": "value"}]})
        self.assertTrue(value["account_identity_verified"])
        self.assertIsNone(value["binding_matches"])
        self.assertIsNone(value["at_latest"])
        self.assertIsNone(value["model_count"])
        self.assertIsNone(value["message_count"])
        self.assertIsNone(value["message_list_count"])
        self.assertEqual(value["rendered_message_count"], 3)
        self.assertEqual(value["codes"], ["NATIVE_MESSAGE_LIST_UNAVAILABLE", "OTHER_READER_GUARD"])
        self.assertNotIn("PRIVATE", json.dumps(value))

    @unittest.skipUnless(shutil.which("node"), "Node required for renderer privacy regression")
    def test_renderer_discards_realistic_private_fields_before_bridge(self):
        raw = {"account_identity_verified": True,
            "identity": {"shop_id": "PRIVATE_SHOP", "operator_id": "PRIVATE_OPERATOR",
                         "customer_id": "PRIVATE_CUSTOMER", "conversation_id": "PRIVATE_CONVERSATION"},
            "messages": [{"text": "PRIVATE_CUSTOMER_TEXT", "message_id": "PRIVATE_MESSAGE"}],
            "baseline": {"document_epoch": "PRIVATE_EPOCH"},
            "position_proof": {"model_count": 17, "rendered_message_count": 4,
                               "rendered_tail_matches_model": True},
            "at_latest": True, "composer_empty": True,
            "diagnostics": ["PRIVATE_DIAGNOSTIC", "NATIVE_RENDER_PENDING"],
            "url": "PRIVATE_URL", "token": "PRIVATE_TOKEN"}
        with patch("core.reception_dom.build_snapshot_script", return_value=json.dumps(raw)):
            script = metadata_script("PRIVATE_SHOP", "PRIVATE_OPERATOR")
        program = "globalThis.document={querySelectorAll:()=>[{}]};console.log(JSON.stringify(" + script + "));"
        completed = subprocess.run([shutil.which("node"), "-"], input=program,
                                   capture_output=True, encoding="utf-8", check=True)
        value = sanitize_sample(json.loads(completed.stdout))
        self.assertTrue(value["account_identity_verified"])
        self.assertTrue(value["binding_matches"])
        self.assertTrue(value["customer_identity_present"])
        self.assertTrue(value["document_epoch_present"])
        self.assertEqual(value["model_count"], 17)
        self.assertEqual(value["message_count"], 1)
        self.assertNotIn("PRIVATE", completed.stdout)

    @unittest.skipUnless(shutil.which("node"), "Node required for renderer privacy regression")
    def test_native_reader_removes_identifiers_and_text_before_callback(self):
        script = metadata_script("PRIVATE_SHOP", "PRIVATE_OPERATOR")
        # The reader immediately returns at a mismatched route. No app calls or
        # credentials are used; this executes the real wrapper and reader.
        program = "globalThis.location={protocol:'https:',hostname:'example.invalid',port:'',pathname:'/'};" \
            "globalThis.document={querySelectorAll:()=>[]};console.log(JSON.stringify(" + script + "));"
        completed = subprocess.run([shutil.which("node"), "-"], input=program,
                                   capture_output=True, encoding="utf-8", check=True)
        value = json.loads(completed.stdout)
        self.assertEqual(value["raw_kind"], "metadata")
        self.assertFalse(value["account_identity_verified"])
        self.assertFalse(value["binding_matches"])
        self.assertIn("PAGE_ROUTE_MISMATCH", value["codes"])
        self.assertNotIn("PRIVATE", completed.stdout)
        self.assertNotIn("text", value)
        self.assertNotIn("identity", value)
        self.assertEqual(sanitize_sample(value)["message_count"], 0)


if __name__ == "__main__":
    unittest.main()
