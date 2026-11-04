"""Injected normal-API proof tests; no DB, Qt application or real network."""
import copy
from dataclasses import FrozenInstanceError, replace
import json
import math
import unittest
from unittest.mock import Mock

from core.reception_pdd_confirmation import HISTORY_URL, _envelope
from core.reception_pdd_pending import PddPendingReference, WHOAMI_URL, UNREPLY_URL
from core.reception_pdd_pending_tail import PddPendingTailAdapter


MESSAGE = "90071992547409931"


def incoming(message=MESSAGE, **changes):
    row = {"from": {"role": "user", "uid": "private-buyer"},
           "to": {"role": "mall_cs", "uid": "private-shop", "mall_id": "private-shop"},
           "user_info": {"uid": "private-buyer"}, "msg_id": message, "content": "private-body",
           "last_unreply_time": 123, "type": 0}
    row.update(changes)
    return row


def outgoing(message, **changes):
    row = {"from": {"role": "mall_cs", "uid": "private-shop", "mall_id": "private-shop", "csid": "another-operator"},
           "to": {"role": "user", "uid": "private-buyer"}, "msg_id": message, "type": 0, "content": "private-reply"}
    row.update(changes)
    return row


def envelope(result):
    return {"success": True, "error_code": 1000000, "result": result}


def pending(rows=None):
    return envelope({"conversations": [incoming()] if rows is None else rows, "has_more": False})


def history(rows=None, **changes):
    result = {"response": "list", "result": "ok", "request_id": 88,
              "messages": [incoming(), outgoing("90071992547409930")] if rows is None else rows, "has_more": True}
    result.update(changes)
    return envelope(result)


class TailTests(unittest.TestCase):
    def setUp(self):
        self.reference = PddPendingReference("private-shop", "private-user", "private-login", "private-buyer",
            MESSAGE, "private-body", 123, 4, 0.)
        self.now, self.current, self.watermark = 2., True, 7
        self.calls = []
        self.pending_responses = [pending(), pending()]
        self.history = history()
        self.whoami = envelope({"id": "private-user", "mall_id": "private-shop", "username": "private-login"})
        self.on_post = lambda _url: None
        self.factory = Mock(side_effect=self.make_request)
        self.adapter = PddPendingTailAdapter(request_factory=self.factory, clock=lambda: self.now,
                                             request_id_factory=lambda: 88)
    def make_request(self, shop, user, **kwargs):
        outer = self
        class Request:
            shop_id, user_id, account_name = shop, user, "private-login"
            def post(self, url, **kwargs):
                outer.calls.append((self, url, copy.deepcopy(kwargs)))
                outer.on_post(url)
                if url == WHOAMI_URL: return outer.whoami
                if url == HISTORY_URL: return outer.history
                return outer.pending_responses.pop(0)
        return Request()
    def read(self, **changes):
        fields = {"is_current": lambda: self.current, "receipt_watermark": lambda: self.watermark}
        fields.update(changes)
        return self.adapter.read_once(self.reference, **fields)
    def never_sends(self, result):
        self.assertFalse(result.can_auto_reply)
        self.assertFalse(result.public_metadata()["complete"])
        self.assertEqual(result.public_metadata()["pending_state"], "UNKNOWN")
        self.assertTrue(all(url in {WHOAMI_URL, UNREPLY_URL, HISTORY_URL} for _, url, _ in self.calls))
    def test_inert_construction_then_four_posts_same_account_first_batch_and_private_proof(self):
        self.factory.assert_not_called()
        result = self.read()
        self.assertEqual(result.state, "VERIFIED")
        self.assertTrue(result.tail_verified)
        self.assertEqual([url for _, url, _ in self.calls], [WHOAMI_URL, UNREPLY_URL, HISTORY_URL, UNREPLY_URL])
        self.assertTrue(all(request is self.calls[0][0] for request, _, _ in self.calls))
        payload = self.calls[2][2]["json_data"]
        self.assertIsNone(payload["data"]["list"]["start_msg_id"])
        self.assertEqual(payload["data"]["list"]["size"], 11)
        self.assertIs(payload["data"]["notUpdateUnreplyTs"], True)
        self.assertEqual(result.proof.receipt_watermark, 7)
        self.assertEqual(result.proof.expires_at, 14.)
        self.assertIs(result.proof.reference, self.reference)
        self.assertFalse(result.proof.can_auto_reply)
        with self.assertRaises(FrozenInstanceError): result.proof.receipt_watermark = 8
        self.never_sends(result)
    def test_normalization_is_v1_only_preserves_raw_and_old_parser_contract(self):
        before = copy.deepcopy(self.history)
        self.assertIsNone(_envelope(self.history, 88, "list"))
        self.assertTrue(self.read().tail_verified)
        self.assertEqual(self.history, before)
        self.assertIsNone(_envelope(self.history, 88, "list"))
    def test_unordered_history_and_has_more_do_not_change_maximum_proof(self):
        for marker in (False, True, None, "unknown"):
            self.setUp()
            self.history = history(list(reversed(history()["result"]["messages"])), has_more=marker)
            self.assertTrue(self.read().tail_verified)
    def test_exact_big_ids_detect_newer_outbound_even_other_operator(self):
        self.history = history([incoming(), outgoing("90071992547409932")])
        self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_NEWER_OFFICIAL_RECORD")
        self.assertEqual(len(self.calls), 3)
    def test_any_newer_scoped_record_inbound_or_system_type_blocks(self):
        for row in (incoming("90071992547409932"), outgoing("90071992547409932", type=20),
                    incoming("90071992547409932", no_unreply_hint=1)):
            self.setUp()
            self.history = history([incoming(), row])
            self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_NEWER_OFFICIAL_RECORD")
    def test_unknown_direction_or_wrong_scope_is_never_ignored_even_older(self):
        for row in (incoming("1", **{"from": {"role": "unknown", "uid": "private-buyer"}}),
                incoming("1", **{"from": {"role": "user", "uid": "other"}}),
                outgoing("1", **{"to": {"role": "user", "uid": "other"}}),
                outgoing("1", **{"from": {"role": "mall_cs", "mall_id": "other"}})):
            self.setUp()
            self.history = history([incoming(), row])
            self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_HISTORY_SCOPE_UNVERIFIED")
    def test_unknown_scope_has_priority_over_newer_record_regardless_of_array_order(self):
        wrong = incoming("1", **{"from": {"role": "user", "uid": "other"}})
        newer = outgoing("90071992547409932")
        for rows in ([incoming(), wrong, newer], [newer, incoming(), wrong]):
            self.setUp()
            self.history = history(rows)
            self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_HISTORY_SCOPE_UNVERIFIED")
    def test_noncanonical_decimal_ids_rejected_without_float_or_time_fallback(self):
        for message in ("01", "0", "1e2", "+1", " 1", "opaque-id", True, 1.5, "１２"):
            self.setUp()
            self.history = history([incoming(), outgoing(message)])
            self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_HISTORY_ID_UNVERIFIED")
        self.setUp()
        self.reference = replace(self.reference, server_message_id="opaque-id")
        self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_SCOPE_INVALID")
        self.factory.assert_not_called()
    def test_duplicate_candidate_or_other_official_id_is_ambiguous(self):
        for rows in ([incoming(), incoming()], [incoming(), outgoing("1"), outgoing("1")]):
            self.setUp()
            self.history = history(rows)
            self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_HISTORY_AMBIGUOUS")
    def test_candidate_must_be_unique_exact_inbound_type_body_without_hints(self):
        for rows in ([], [outgoing("1")], [incoming(content="changed")], [incoming(type=True)],
                [incoming(type=20)], [outgoing(MESSAGE)], [incoming(context={})], [incoming(no_unreply_hint=1)]):
            self.setUp()
            self.history = history(rows)
            result = self.read()
            self.assertFalse(result.tail_verified)
            self.assertIsNone(result.proof)
            self.assertIn(result.reason, {"PDD_PENDING_TAIL_HISTORY_CANDIDATE_MISMATCH", "PDD_PENDING_TAIL_HISTORY_UNVERIFIED"})
    def test_pending_first_or_last_changed_id_body_time_or_left_page_refuses(self):
        for index in (0, 1):
            for rows in ([], [incoming(message="90071992547409932")], [incoming(content="changed")],
                         [incoming(last_unreply_time=124)], [incoming(), incoming()]):
                self.setUp()
                self.pending_responses[index] = pending(rows)
                result = self.read()
                self.assertEqual(result.reason, "PDD_PENDING_TAIL_PENDING_CHANGED")
                self.assertIsNone(result.proof)
                self.never_sends(result)
    def test_all_three_observations_and_whoami_have_scope_and_watermark_guards(self):
        for call_number in range(1, 5):
            for kind in ("pause", "watermark"):
                self.setUp()
                def mutate(_url):
                    if len(self.calls) == call_number:
                        if kind == "pause": self.current = False
                        else: self.watermark += 1
                self.on_post = mutate
                result = self.read()
                expected = "PDD_PENDING_TAIL_CONTEXT_CHANGED" if kind == "pause" else "PDD_PENDING_TAIL_WATERMARK_CHANGED"
                self.assertEqual(result.reason, expected)
                self.assertEqual(len(self.calls), call_number)
                self.assertIsNone(result.proof)
    def test_watermark_callback_cannot_pause_reentrantly_then_still_submit(self):
        def watermark():
            self.current = False
            return 7
        self.assertEqual(self.read(receipt_watermark=watermark).reason, "PDD_PENDING_TAIL_CONTEXT_CHANGED")
        self.factory.assert_not_called()
    def test_final_twentieth_current_callback_cannot_advance_receipt_and_keep_old_proof(self):
        calls = []
        def current():
            calls.append(1)
            if len(calls) == 20:
                self.watermark += 1
            return True
        result = self.read(is_current=current)
        self.assertEqual(len(calls), 20)
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(result.reason, "PDD_PENDING_TAIL_WATERMARK_CHANGED")
        self.assertFalse(result.tail_verified)
        self.assertIsNone(result.proof)
    def test_second_watermark_sample_stays_exact_and_does_not_extend_deadline(self):
        calls = []
        def watermark():
            calls.append(1)
            if len(calls) == 2:
                self.now = 14.
            return 7
        self.assertEqual(self.read(receipt_watermark=watermark).reason, "PDD_PENDING_TAIL_EXPIRED")
        self.factory.assert_not_called()
        self.now = 2.
        calls.clear()
        def invalid_second():
            calls.append(1)
            return True if len(calls) == 2 else 7
        self.assertEqual(self.read(receipt_watermark=invalid_second).reason, "PDD_PENDING_TAIL_WATERMARK_UNVERIFIED")
        self.factory.assert_not_called()
    def test_invalid_watermark_scope_or_limits_do_not_request(self):
        for value in (True, -1, None, "7", 9007199254740992):
            self.assertEqual(self.read(receipt_watermark=lambda: value).reason, "PDD_PENDING_TAIL_WATERMARK_UNVERIFIED")
        for changes in ({"timeout": 13}, {"request_timeout": 5}, {"timeout": True}, {"request_timeout": math.nan}):
            self.assertEqual(self.read(**changes).reason, "PDD_PENDING_TAIL_LIMIT_INVALID")
        for changes in ({"shop_id": None}, {"user_id": None}, {"buyer_id": None}, {"generation": True}):
            self.reference = replace(PddPendingReference("private-shop", "private-user", "private-login", "private-buyer",
                MESSAGE, "private-body", 123, 4, 0.), **changes)
            self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_SCOPE_INVALID")
        self.factory.assert_not_called()
    def test_whoami_other_shop_user_or_operator_never_reads_pending(self):
        for field in ("id", "mall_id", "username"):
            self.setUp()
            self.whoami["result"][field] = "other"
            self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_WHOAMI_UNVERIFIED")
            self.assertEqual(len(self.calls), 1)
    def test_history_response_request_identity_and_risk_success_must_all_match(self):
        for changes in ({"request_id": 89}, {"response": "push"}, {"result": "bad"}):
            self.setUp()
            self.history = history(**changes)
            self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_HISTORY_UNVERIFIED")
        for key, value in (("success", False), ("success", 1), ("error_code", 43001),
                           ("error_code", 54001), ("error_code", 5), ("errorMsg", "private-risk")):
            self.setUp()
            self.history[key] = value
            self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_HISTORY_UNVERIFIED")
    def test_original_deadline_is_not_renewed_between_three_observations(self):
        self.on_post = lambda _url: setattr(self, "now", 2. + len(self.calls))
        result = self.read(timeout=4.)
        self.assertEqual(result.reason, "PDD_PENDING_TAIL_EXPIRED")
        self.assertEqual(len(self.calls), 4)
        self.assertEqual(self.calls[-1][2]["timeout"], 1.)
        self.assertIsNone(result.proof)
    def test_clock_regression_and_late_results_never_produce_proof(self):
        self.on_post = lambda _url: setattr(self, "now", 1.)
        self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_CLOCK_INVALID")
        self.setUp()
        self.on_post = lambda _url: setattr(self, "now", 14.)
        self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_EXPIRED")
    def test_request_id_factory_or_bound_account_change_cannot_continue(self):
        def request_id():
            self.watermark += 1
            return 88
        self.adapter.request_id_factory = request_id
        self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_WATERMARK_CHANGED")
        self.assertEqual(len(self.calls), 2)
        self.setUp()
        self.on_post = lambda _url: setattr(self.calls[-1][0], "account_name", "other")
        self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_ACCOUNT_MISMATCH")
        self.assertEqual(len(self.calls), 1)
    def test_request_factory_scope_change_prevents_first_http(self):
        original = self.make_request
        def make_then_pause(*args, **kwargs):
            request = original(*args, **kwargs)
            self.current = False
            return request
        self.factory.side_effect = make_then_pause
        self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_CONTEXT_CHANGED")
        self.assertEqual(self.calls, [])
    def test_metadata_repr_and_exceptions_never_export_private_values(self):
        result = self.read()
        public = json.dumps(result.public_metadata()) + repr(result) + repr(result.proof)
        for private in ("private-shop", "private-user", "private-login", "private-buyer", "private-body", MESSAGE):
            self.assertNotIn(private, public)
        self.setUp()
        self.on_post = Mock(side_effect=RuntimeError("private-secret-error"))
        result = self.read()
        self.assertEqual(result.reason, "PDD_PENDING_TAIL_READ_FAILED")
        self.assertNotIn("private-secret-error", json.dumps(result.public_metadata()))
    def test_original_ref_page_two_is_used_for_both_pending_observations(self):
        self.reference = replace(self.reference, page=2)
        self.pending_responses = [pending(), pending()]
        for raw in self.pending_responses:
            raw["result"]["page"] = 2
        result = self.read()
        self.assertTrue(result.tail_verified)
        self.assertEqual([kwargs["json_data"]["page"] for _, url, kwargs in self.calls if url == UNREPLY_URL], [2, 2])
        self.assertEqual(result.proof.reference.page, 2)
        self.assertIsNone(self.calls[2][2]["json_data"]["data"]["list"]["start_msg_id"])
    def test_page_change_or_same_page_departure_does_not_become_answered(self):
        self.reference = replace(self.reference, page=2)
        self.pending_responses[1]["result"]["page"] = 3
        result = self.read()
        self.assertEqual(result.reason, "PDD_PENDING_TAIL_PENDING_UNVERIFIED")
        self.assertIsNone(result.proof)
        self.assertEqual(result.public_metadata()["pending_state"], "UNKNOWN")
    def test_legacy_ref_defaults_page_one_and_invalid_pages_do_not_request(self):
        self.assertEqual(self.reference.page, 1)
        for page in (0, 257, True, "2", 2., None):
            self.reference = replace(self.reference, page=page)
            self.assertEqual(self.read().reason, "PDD_PENDING_TAIL_SCOPE_INVALID")
        self.factory.assert_not_called()


if __name__ == "__main__":
    unittest.main()
