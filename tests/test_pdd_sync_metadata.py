"""Pure parser/source contracts for PDD sync metadata.

These tests deliberately use captured response-shaped dictionaries only.  They
must not make a network request, create a browser session, or persist Inbox
data.  The two endpoints have different semantics: ``get_init_state`` provides
an initialization baseline, while the workbench status is the only fixture in
this file that can answer the unanswered-count question.
"""

import copy
import unittest

from Channel.pinduoduo.utils.API.message_sync import (
    parse_sync_response,
    parse_init_state_response,
    parse_workbench_status_response,
)
from core.platform_message_source import FactState, PddWorkbenchStatusSource


INIT_SAMPLE = {
    "success": True,
    "result": {
        "init_sync_value": [
            {"seq_type": 1, "seq_id": 2456},
            {"seq_type": 10, "seq_id": 170761546722},
        ],
        "server_time": 1791730494252,
    },
}


def _workbench(count=0, **overrides):
    payload = {
        "success": True,
        # This code is a successful workbench response marker.  It remains a
        # non-zero errorCode for the workbench parser, unlike sync/message.
        "errorCode": 1000000,
        "result": {
            "replyStatus": True,
            "latestMsgDate": 0,
            "waitAnswerCount": count,
        },
    }
    payload["result"].update(overrides)
    return payload


class InitStateParserTests(unittest.TestCase):
    def test_valid_sample_is_parsed_without_aliasing_input(self):
        original = copy.deepcopy(INIT_SAMPLE)
        result = parse_init_state_response(INIT_SAMPLE)

        self.assertEqual(result["state"], "PARSED")
        self.assertEqual(result["init_sync_value"], original["result"]["init_sync_value"])
        self.assertEqual(result["server_time"], 1791730494252)
        self.assertEqual(result["platform_sync_status"], "UNKNOWN")
        self.assertIsNot(result["init_sync_value"], INIT_SAMPLE["result"]["init_sync_value"])

    def test_unknown_seq_type_is_retained(self):
        sample = copy.deepcopy(INIT_SAMPLE)
        sample["result"]["init_sync_value"].append({"seq_type": 999, "seq_id": 7})
        result = parse_init_state_response(sample)
        self.assertEqual(result["state"], "PARSED")
        self.assertEqual(result["init_sync_value"][-1], {"seq_type": 999, "seq_id": 7})

    def test_updated_snapshot_is_dynamic_and_is_not_a_compensation_checkpoint(self):
        previous = parse_init_state_response(INIT_SAMPLE)
        updated_sample = {
            "success": True,
            "result": {
                "init_sync_value": [
                    {"seq_type": 1, "seq_id": 2459},
                    {"seq_type": 10, "seq_id": 170767683190},
                ],
                "server_time": 1791736600191,
            },
        }
        result = parse_init_state_response(updated_sample)

        self.assertEqual(result["state"], "PARSED")
        self.assertEqual(result["init_sync_value"], updated_sample["result"]["init_sync_value"])
        self.assertEqual(result["server_time"], 1791736600191)
        self.assertEqual(previous["init_sync_value"], INIT_SAMPLE["result"]["init_sync_value"])
        self.assertFalse(result["usable_as_checkpoint"])
        self.assertEqual(result["platform_sync_status"], "UNKNOWN")
        message_result = parse_sync_response(updated_sample, "shop")
        self.assertEqual(message_result["state"], "UNKNOWN")
        self.assertIsNone(message_result["items"])
        self.assertIsNone(message_result["count"])

    def test_empty_or_missing_init_state_is_unknown(self):
        for payload in (
            {"success": True, "result": {"init_sync_value": [], "server_time": 1}},
            {"success": True, "result": {"server_time": 1}},
            {"success": True, "result": {"init_sync_value": [{"seq_type": 1, "seq_id": 1}]}},
            {"success": True},
            None,
            [],
        ):
            with self.subTest(payload=payload):
                result = parse_init_state_response(payload)
                self.assertEqual(result["state"], "UNKNOWN")
                self.assertIsNone(result["init_sync_value"])
                self.assertIsNone(result["server_time"])

    def test_invalid_sequence_types_ids_and_duplicate_type_are_unknown(self):
        invalid_values = [True, False, -1, 1.5, "1"]
        for field in ("seq_type", "seq_id"):
            for value in invalid_values:
                sample = copy.deepcopy(INIT_SAMPLE)
                sample["result"]["init_sync_value"][0][field] = value
                with self.subTest(field=field, value=value):
                    self.assertEqual(parse_init_state_response(sample)["state"], "UNKNOWN")

        duplicate = copy.deepcopy(INIT_SAMPLE)
        duplicate["result"]["init_sync_value"].append({"seq_type": 1, "seq_id": 999})
        self.assertEqual(parse_init_state_response(duplicate)["state"], "UNKNOWN")

    def test_conflicting_error_aliases_do_not_parse_baseline(self):
        for location in ("top", "result"):
            for first in (None, 0, "0"):
                sample = copy.deepcopy(INIT_SAMPLE)
                target = sample if location == "top" else sample["result"]
                target.update(error_code=first, errorCode=43001)
                with self.subTest(location=location, first=first):
                    result = parse_init_state_response(sample)
                    self.assertEqual(result["state"], "FAILED")
                    self.assertEqual(result["reason"], "ERROR_43001")
                    self.assertIsNone(result["init_sync_value"])

    def test_nonzero_error_or_success_false_is_failed(self):
        for payload in (
            {"success": False, "result": {"init_sync_value": [], "server_time": 1}},
            {"success": True, "errorCode": 43001, "result": {}},
            {"success": True, "result": {"error_code": 43001}},
        ):
            with self.subTest(payload=payload):
                result = parse_init_state_response(payload)
                self.assertEqual(result["state"], "FAILED")
                self.assertIsNone(result["init_sync_value"])
                self.assertIsNone(result["server_time"])


class WorkbenchStatusParserTests(unittest.TestCase):
    def test_zero_wait_answer_count_is_no_and_preserves_status(self):
        result = parse_workbench_status_response(_workbench(0))
        self.assertEqual(result["state"], "NO")
        self.assertEqual(result["count"], 0)
        self.assertTrue(result["reply_status"])
        self.assertEqual(result["latest_msg_date"], 0)
        self.assertEqual(result["platform_sync_status"], "UNKNOWN")

    def test_positive_wait_answer_count_is_yes(self):
        result = parse_workbench_status_response(_workbench(3))
        self.assertEqual(result["state"], "YES")
        self.assertEqual(result["count"], 3)

    def test_invalid_count_is_unknown_but_valid_fields_remain(self):
        for value in (True, False, -1, 1.5, "3", None):
            with self.subTest(value=value):
                result = parse_workbench_status_response(_workbench(value))
                self.assertEqual(result["state"], "UNKNOWN")
                self.assertIsNone(result["count"])
                self.assertTrue(result["reply_status"])
                self.assertEqual(result["latest_msg_date"], 0)

    def test_failed_workbench_response_clears_all_status_fields(self):
        result = parse_workbench_status_response({"success": False, "errorCode": 43001})
        self.assertEqual(result["state"], "FAILED")
        self.assertIsNone(result["count"])
        self.assertIsNone(result["reply_status"])
        self.assertIsNone(result["latest_msg_date"])

    def test_conflicting_error_aliases_do_not_report_empty_or_positive_count(self):
        for location in ("top", "result"):
            for first in (None, 0, "0", 1000000, "1000000"):
                for count in (0, 3):
                    sample = _workbench(count)
                    target = sample if location == "top" else sample["result"]
                    target.update(error_code=first, errorCode=43001)
                    with self.subTest(location=location, first=first, count=count):
                        result = parse_workbench_status_response(sample)
                        self.assertEqual(result["state"], "FAILED")
                        self.assertEqual(result["reason"], "ERROR_43001")
                        self.assertIsNone(result["count"])

    def test_init_state_sample_is_not_treated_as_sync_message_or_count(self):
        self.assertEqual(parse_sync_response(INIT_SAMPLE, "shop")["state"], "UNKNOWN")
        result = parse_workbench_status_response(INIT_SAMPLE)
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertIsNone(result["count"])


class WorkbenchStatusSourceTests(unittest.TestCase):
    def test_source_does_not_call_observer_in_constructor(self):
        calls = []

        def observer(shop_id):
            calls.append(shop_id)
            return _workbench(2)

        source = PddWorkbenchStatusSource(observer)
        self.assertEqual(calls, [])
        result = source.get_unanswered_count("shop-1")
        self.assertEqual(calls, ["shop-1"])
        self.assertEqual(result["state"], FactState.YES.value)
        self.assertEqual(result["count"], 2)

    def test_conflicting_error_aliases_remain_failed_in_status_source(self):
        sample = _workbench(0)
        sample.update(error_code=1000000, errorCode=43001)
        result = PddWorkbenchStatusSource(lambda _shop: sample).get_unanswered_count("shop")
        self.assertEqual(result["state"], "FAILED")
        self.assertEqual(result["reason"], "ERROR_43001")
        self.assertIsNone(result["count"])

    def test_source_capabilities_do_not_claim_conversation_or_send_verification(self):
        source = PddWorkbenchStatusSource(lambda _shop: _workbench(0))
        capabilities = source.capabilities()
        self.assertTrue(capabilities["unanswered_count"])
        self.assertFalse(capabilities["unanswered_conversations"])
        self.assertFalse(capabilities["reply_verification"])

    def test_source_handles_missing_observer_and_observer_exception_as_unknown(self):
        for source in (
            PddWorkbenchStatusSource(None),
            PddWorkbenchStatusSource(lambda _shop: (_ for _ in ()).throw(RuntimeError("boom"))),
        ):
            result = source.get_unanswered_count("shop")
            self.assertEqual(result["state"], FactState.UNKNOWN.value)
            self.assertIsNone(result["count"])


if __name__ == "__main__":
    unittest.main()

