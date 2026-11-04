import copy
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

from core.reception_pdd_confirmation import (
    HISTORY_URL, confirm_pdd_delivery, parse_history_confirmation, parse_send_ack,
)


SHOP, USER, BUYER, SERVER, NAME = "shop-A", "operator-A", "buyer-A", "server-A", "official-account-name"


def send_ack(request_id=101):
    return {"success": True, "result": {"response": "send_message", "result": "ok",
        "request_id": request_id, "msg_id": SERVER}}


def message():
    return {"msg_id": SERVER, "from": {"role": "mall_cs", "mall_id": SHOP, "uid": SHOP,
        "csid": NAME, "cs_uid": "different-operator-namespace"},
        "to": {"role": "user", "uid": BUYER}, "type": 0,
        "content": "Independent server history text", "is_aut": 0, "manual_reply": 1}


def history(request_id=201, messages=None):
    return {"success": True, "result": {"response": "list", "result": "ok", "request_id": request_id,
        "messages": [message()] if messages is None else messages}}


class PddConfirmationParserTests(unittest.TestCase):
    def parse(self, raw=None, **changes):
        args = {"request_id": 201, "shop_id": SHOP, "user_id": USER, "buyer_id": BUYER,
            "server_message_id": SERVER, "operator_name": NAME}
        args.update(changes)
        return parse_history_confirmation(history() if raw is None else raw, **args)

    def test_exact_send_ack_is_submission_only_and_never_confirmed(self):
        result = parse_send_ack(send_ack(), request_id=101)
        self.assertEqual(result, {"state": "ACK", "reason": "PDD_SEND_ACK_VERIFIED", "server_message_id": SERVER})
        self.assertNotEqual(result["state"], "CONFIRMED")

    def test_send_ack_requires_exact_response_result_and_request_id(self):
        for changes in ({"response": "list"}, {"result": "error"}, {"request_id": 102},
                        {"error_code": 43001}, {"request_id": True}, {"response": None}):
            with self.subTest(changes=changes):
                raw = send_ack()
                raw["result"].update(changes)
                self.assertEqual(parse_send_ack(raw, request_id=101)["state"], "UNKNOWN")
        for value in (False, 1, "true", None):
            self.assertEqual(parse_send_ack({**send_ack(), "success": value}, request_id=101)["state"], "UNKNOWN")

    def test_generic_nested_message_or_client_identifier_cannot_replace_official_server_id(self):
        for aliases in ({"message": {"msg_id": SERVER}}, {"client_msg_id": SERVER}, {"message_id": SERVER}, {}):
            with self.subTest(aliases=tuple(aliases)):
                raw = send_ack()
                raw["result"].pop("msg_id")
                raw["result"].update(aliases)
                self.assertEqual(parse_send_ack(raw, request_id=101)["state"], "UNKNOWN")

    def test_request_ids_support_only_exact_valid_string_or_positive_integer_values(self):
        self.assertEqual(parse_send_ack(send_ack("read-uuid-A"), request_id="read-uuid-A")["state"], "ACK")
        self.assertEqual(parse_send_ack(send_ack("101"), request_id=101)["state"], "ACK")
        for value in (None, True, False, 0, -1, 1.0, [], {}, "", " 101", "101 ", "unknown"):
            with self.subTest(kind=type(value).__name__):
                self.assertEqual(parse_send_ack(send_ack(), request_id=value)["state"], "UNKNOWN")

    def test_independent_server_history_confirms_only_the_exact_official_outbound(self):
        raw = history()
        before = copy.deepcopy(raw)
        result = self.parse(raw)
        self.assertEqual(result, {"state": "CONFIRMED", "reason": "PDD_CONFIRM_OFFICIAL_HISTORY",
                                 "server_message_id": SERVER})
        self.assertEqual(raw, before)

    def test_each_scope_mismatch_remains_unknown(self):
        for key, value in (("shop_id", "other-shop"), ("buyer_id", "other-buyer"),
                           ("server_message_id", "other-server"), ("operator_name", "another-account"),
                           ("request_id", 202)):
            with self.subTest(key=key):
                self.assertEqual(self.parse(**{key: value})["state"], "UNKNOWN")

    def test_mall_uid_is_not_misused_as_operator_and_operator_alias_is_not_guessed(self):
        raw = history()
        raw["result"]["messages"][0]["from"]["uid"] = USER
        self.assertEqual(self.parse(raw)["reason"], "PDD_CONFIRM_TARGET_MISMATCH")
        raw = history()
        raw["result"]["messages"][0]["from"]["csid"] = USER
        self.assertEqual(self.parse(raw)["reason"], "PDD_CONFIRM_TARGET_MISMATCH")
        raw = history()
        raw["result"]["messages"][0]["from"]["cs_uid"] = USER
        self.assertEqual(self.parse(raw)["state"], "CONFIRMED")  # Separate namespace, never used as proof.

    def test_reversed_roles_or_wrong_mall_buyer_or_operator_never_confirm(self):
        mutations = (("from", "role", "user"), ("to", "role", "mall_cs"),
            ("from", "mall_id", "other-shop"), ("from", "uid", "other-shop"),
            ("from", "csid", "other-account"), ("to", "uid", "other-buyer"))
        for side, key, value in mutations:
            with self.subTest(side=side, key=key):
                raw = history()
                raw["result"]["messages"][0][side][key] = value
                self.assertEqual(self.parse(raw)["state"], "UNKNOWN")

    def test_required_target_fields_cannot_be_replaced_by_missing_or_local_aliases(self):
        for side, key in (("from", "mall_id"), ("from", "csid"), ("from", "role"),
                          ("to", "uid"), ("to", "role")):
            with self.subTest(side=side, key=key):
                raw = history()
                raw["result"]["messages"][0][side].pop(key)
                self.assertEqual(self.parse(raw)["state"], "UNKNOWN")
        self.assertEqual(self.parse(user_id="")["state"], "UNKNOWN")
        self.assertEqual(self.parse(operator_name="")["state"], "UNKNOWN")

    def test_cards_system_messages_nontext_and_incomplete_text_are_unknown(self):
        for changes in ({"type": 1}, {"type": "0"}, {"type": False}, {"type": None},
                        {"content": ""}, {"content": {}}, {"content": None}):
            with self.subTest(changes=changes):
                raw = history()
                raw["result"]["messages"][0].update(changes)
                self.assertEqual(self.parse(raw)["reason"], "PDD_CONFIRM_TEXT_UNVERIFIED")

    def test_automation_conflicts_are_unknown_when_fields_are_present(self):
        for changes in ({"is_aut": 1}, {"manual_reply": 0}, {"is_aut": False}, {"manual_reply": "1"}):
            with self.subTest(changes=changes):
                raw = history()
                raw["result"]["messages"][0].update(changes)
                self.assertEqual(self.parse(raw)["reason"], "PDD_CONFIRM_AUTOMATION_CONFLICT")
        raw = history()
        raw["result"]["messages"][0].pop("is_aut")
        raw["result"]["messages"][0].pop("manual_reply")
        self.assertEqual(self.parse(raw)["state"], "CONFIRMED")

    def test_duplicate_or_unbounded_history_is_ambiguous_not_confirmed(self):
        self.assertEqual(self.parse(history(messages=[message(), message()]))["reason"], "PDD_CONFIRM_AMBIGUOUS")
        self.assertEqual(self.parse(history(messages=[message()] * 12))["reason"], "PDD_CONFIRM_MESSAGES_UNVERIFIED")
        for messages in (None, {}, "messages", [None]):
            raw = history()
            raw["result"]["messages"] = messages
            self.assertEqual(self.parse(raw)["state"], "UNKNOWN")

    def test_wrong_response_envelope_or_sdk_cache_is_not_independent_history(self):
        for raw in ({"messages": [message()]}, {"success": True, "data": {"messages": [message()]}},
                    {"success": True, "result": {"message": [message()]}},
                    {"event": "conversationSyncMessages", "messages": [message()]}):
            with self.subTest(keys=tuple(raw)):
                self.assertEqual(self.parse(raw)["reason"], "PDD_CONFIRM_RESPONSE_UNVERIFIED")
        raw = history()
        raw["result"]["request_id"] = 999
        self.assertEqual(self.parse(raw)["state"], "UNKNOWN")

    def test_no_body_time_client_id_or_nickname_similarity_can_confirm_another_id(self):
        raw = history()
        row = raw["result"]["messages"][0]
        row.update(msg_id="other-server", client_msg_id=SERVER, timestamp=1000, nickname=NAME)
        self.assertEqual(self.parse(raw)["reason"], "PDD_CONFIRM_NOT_FOUND")

    def test_optional_private_members_are_not_exported(self):
        raw = history()
        raw.update(cookies="PRIVATE-COOKIE", token="PRIVATE-TOKEN")
        raw["result"]["messages"][0]["content"] = "PRIVATE-TEXT"
        result = self.parse(raw)
        self.assertEqual(set(result), {"state", "reason", "server_message_id"})
        self.assertNotIn("PRIVATE", str(result))


class PddBoundedConfirmationTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.calls, self.sleeps = [], []
        self.current = True

    def request(self, url, *, json_data, timeout):
        self.calls.append((url, copy.deepcopy(json_data), timeout))
        self.now += 0.1
        return history(json_data["data"]["request_id"])

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds

    def confirm(self, **changes):
        args = {"operator_name": NAME, "is_current": lambda: self.current,
            "requester": self.request, "clock": lambda: self.now, "sleep": self.sleep,
            "request_id_factory": lambda: 1000}
        args.update(changes)
        return confirm_pdd_delivery(SHOP, USER, BUYER, SERVER, **args)

    def test_normal_reader_uses_only_observed_ordinary_list_payload(self):
        self.assertEqual(self.confirm()["state"], "CONFIRMED")
        self.assertEqual(len(self.calls), 1)
        url, payload, timeout = self.calls[0]
        self.assertEqual(url, HISTORY_URL)
        self.assertEqual(payload, {"data": {"cmd": "list", "request_id": 1000,
            "list": {"with": {"role": "user", "id": BUYER}, "start_msg_id": None,
                "start_index": 0, "size": 11}, "notUpdateUnreplyTs": True}, "client": "WEB"})
        self.assertLessEqual(timeout, 2.0)
        self.assertNotIn("conv_id", str(payload))
        self.assertNotIn("chat_type", str(payload))

    def test_not_found_may_read_again_with_a_distinct_request_id_without_resending(self):
        def eventual(url, *, json_data, timeout):
            self.calls.append((url, copy.deepcopy(json_data), timeout))
            return history(json_data["data"]["request_id"], messages=[] if len(self.calls) == 1 else [message()])
        self.assertEqual(self.confirm(requester=eventual)["state"], "CONFIRMED")
        self.assertEqual([payload["data"]["request_id"] for _, payload, _ in self.calls], [1000, 1001])
        self.assertTrue(all(url == HISTORY_URL for url, _, _ in self.calls))
        self.assertEqual(self.sleeps, [0.25])

    def test_maximum_reads_are_three_even_when_no_official_message_has_appeared(self):
        def empty(url, *, json_data, timeout):
            self.calls.append(url)
            return history(json_data["data"]["request_id"], messages=[])
        self.assertEqual(self.confirm(requester=empty)["reason"], "PDD_CONFIRM_NOT_FOUND")
        self.assertEqual(len(self.calls), 3)
        self.assertLessEqual(sum(self.sleeps), 1.0)

    def test_cancel_before_or_after_io_never_confirms_or_retries(self):
        self.current = False
        self.assertEqual(self.confirm()["reason"], "PDD_CONFIRM_CONTEXT_CHANGED")
        self.assertEqual(self.calls, [])
        self.current = True
        def cancelled(url, **kwargs):
            result = self.request(url, **kwargs)
            self.current = False
            return result
        self.assertEqual(self.confirm(requester=cancelled)["reason"], "PDD_CONFIRM_CONTEXT_CHANGED")
        self.assertEqual(len(self.calls), 1)

    def test_late_exact_receipt_after_deadline_stays_unknown(self):
        def late(url, **kwargs):
            result = self.request(url, **kwargs)
            self.now += 4.0
            return result
        self.assertEqual(self.confirm(requester=late)["reason"], "PDD_CONFIRM_EXPIRED")
        self.assertEqual(len(self.calls), 1)

    def test_slow_scope_checks_cannot_start_or_confirm_after_the_deadline(self):
        checks = []
        def slow_before():
            self.now += 4.1
            return True
        self.assertEqual(self.confirm(is_current=slow_before)["reason"], "PDD_CONFIRM_EXPIRED")
        self.assertEqual(self.calls, [])
        self.now = 10.0
        def slow_after():
            checks.append(True)
            if len(checks) == 2:
                self.now += 4.1
            return True
        self.assertEqual(self.confirm(is_current=slow_after)["reason"], "PDD_CONFIRM_EXPIRED")
        self.assertEqual(len(self.calls), 1)

    def test_scope_predicate_must_be_explicit_true_and_exceptions_are_fixed(self):
        self.assertEqual(self.confirm(is_current=None)["reason"], "PDD_CONFIRM_SCOPE_INVALID")
        self.assertEqual(self.confirm(is_current=lambda: 1)["reason"], "PDD_CONFIRM_CONTEXT_CHANGED")
        def private_error(*args, **kwargs):
            raise RuntimeError("PRIVATE_COOKIE_AND_RESPONSE_BODY")
        result = self.confirm(requester=private_error)
        self.assertEqual(result["reason"], "PDD_CONFIRM_READ_FAILED")
        self.assertNotIn("PRIVATE", str(result))

    def test_malformed_or_expired_response_is_not_polled_again(self):
        for raw in (None, {"success": False, "error_code": 43001},
                    {"success": True, "result": {"request_id": 1000}}):
            with self.subTest(kind=type(raw).__name__):
                calls = []
                def malformed(*args, **kwargs):
                    calls.append(True)
                    return raw
                self.assertEqual(self.confirm(requester=malformed)["state"], "UNKNOWN")
                self.assertEqual(len(calls), 1)

    def test_invalid_limits_request_ids_and_clock_never_make_a_request(self):
        for changes in ({"max_reads": 4}, {"max_reads": True}, {"timeout": 0}, {"timeout": 9},
                        {"timeout": float("inf")}, {"poll_interval": 1}, {"timeout": True},
                        {"clock": lambda: float("nan")}, {"request_id_factory": lambda: "uuid"}):
            with self.subTest(keys=tuple(changes)):
                self.assertEqual(self.confirm(**changes)["state"], "UNKNOWN")
                self.assertEqual(self.calls, [])

    def test_backwards_clock_after_io_cannot_confirm(self):
        def backwards(url, **kwargs):
            result = self.request(url, **kwargs)
            self.now = 9.0
            return result
        self.assertEqual(self.confirm(requester=backwards)["reason"], "PDD_CONFIRM_CLOCK_INVALID")

    def test_default_normal_post_disables_authentication_and_uses_bound_account(self):
        module = ModuleType("Channel.pinduoduo.utils.base_request")
        events = []
        class FakeBaseRequest:
            def __init__(self, **kwargs):
                events.append(("init", kwargs))
                self.shop_id, self.user_id, self.account_name = kwargs["shop_id"], kwargs["user_id"], NAME
            def _relogin_and_update_cookies(self):
                raise AssertionError("default reader must not enter authentication")
            def post(self, url, **kwargs):
                events.append(("post", url, kwargs))
                self_result = self._relogin_and_update_cookies()
                if self_result is not None:
                    raise AssertionError("reader must preserve expiry as unknown")
                return history(kwargs["json_data"]["data"]["request_id"])
        module.BaseRequest = FakeBaseRequest
        with patch.dict(sys.modules, {module.__name__: module}):
            self.assertEqual(self.confirm(requester=None)["state"], "CONFIRMED")
        self.assertEqual(events[0], ("init", {"shop_id": SHOP, "user_id": USER,
            "channel_name": "pinduoduo", "max_retries": 0}))
        self.assertEqual(events[1][1], HISTORY_URL)
        self.assertIs(events[1][2]["allow_redirects"], False)
        self.assertNotIn("headers", events[1][2])


if __name__ == "__main__":
    unittest.main()
