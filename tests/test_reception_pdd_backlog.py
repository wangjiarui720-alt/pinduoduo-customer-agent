"""Pure backlog contracts; no QApplication, actual account DB or HTTP."""
import copy
from dataclasses import FrozenInstanceError
import json
import math
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.reception_pdd_backlog import (PddBacklogReadOnlyAdapter, PddBacklogObservation,
    parse_pdd_backlog_history)
from core.reception_pdd_confirmation import HISTORY_URL


SCOPE = {"shop_id": "official-shop", "user_id": "official-operator", "buyer_id": "buyer",
         "operator_name": "official-login"}


def inbound(message_id="official-inbound"):
    return {"msg_id": message_id, "from": {"role": "user", "uid": "buyer"},
            "to": {"role": "mall_cs", "uid": "official-shop"}, "type": 0,
            "content": "synthetic-private-buyer-content", "ts": 123}


def outbound(message_id="official-outbound"):
    return {"msg_id": message_id, "from": {"role": "mall_cs", "uid": "official-shop",
            "mall_id": "official-shop", "csid": "official-login"},
            "to": {"role": "user", "uid": "buyer"}, "type": 0,
            "content": "synthetic-private-merchant-content", "ts": 124}


def response(messages=None, **changes):
    result = {"response": "list", "result": "ok", "request_id": 100,
              "has_more": False, "messages": [inbound()] if messages is None else messages}
    result.update(changes)
    return {"success": True, "result": result}


def parse(raw, **changes):
    scope = dict(SCOPE, request_id=100)
    scope.update(changes)
    return parse_pdd_backlog_history(raw, **scope)


class PddBacklogParserTests(unittest.TestCase):
    def assert_never_authorizes(self, result):
        self.assertFalse(result.can_auto_reply)
        self.assertFalse(result.tail_verified)
        self.assertEqual(result.pending_state, "UNKNOWN")

    def test_valid_history_is_observation_and_never_a_reply_permit(self):
        result = parse(response([outbound(), inbound()]))
        self.assertEqual(result.state, "OBSERVED")
        self.assertEqual([row.direction for row in result.messages], ["outbound", "inbound"])
        self.assertEqual(result.reason, "PDD_BACKLOG_TAIL_CONTRACT_UNVERIFIED")
        self.assert_never_authorizes(result)

    def test_array_reversal_timestamps_and_ids_do_not_invent_latest_or_tail(self):
        records = [outbound("z"), inbound("a")]
        records[0]["ts"], records[1]["ts"] = 99999999, -5
        for rows in (records, list(reversed(records))):
            result = parse(response(rows))
            self.assertEqual([row.server_message_id for row in result.messages], [row["msg_id"] for row in rows])
            self.assertNotIn("latest", result.public_metadata())
            self.assert_never_authorizes(result)

    def test_empty_list_does_not_claim_no_platform_pending(self):
        result = parse(response([]))
        self.assertEqual(result.state, "OBSERVED")
        self.assertEqual(result.public_metadata()["message_count"], 0)
        self.assert_never_authorizes(result)

    def test_pagination_markers_are_only_typed_observations(self):
        for marker, expected in ((False, "bool"), (True, "bool"), (0, "int"),
                                 (1, "int"), ("false", "other"), ({}, "other"), (None, "other")):
            result = parse(response(has_more=marker))
            self.assertEqual(result.pagination_marker_type, expected)
            self.assert_never_authorizes(result)
        raw = response()
        del raw["result"]["has_more"]
        self.assertEqual(parse(raw).pagination_marker_type, "missing")

    def test_request_identity_and_explicit_success_are_required(self):
        for raw in ({}, {"success": False, "result": response()["result"]},
                    {"success": 1, "result": response()["result"]}, response(request_id=101),
                    response(response="send_message"), response(result="error")):
            self.assertEqual(parse(raw).state, "UNKNOWN")
        self.assertEqual(parse(response(request_id="100")).state, "OBSERVED")

    def test_wrong_account_buyer_and_merchant_direction_are_unknown(self):
        changes = (("from", "uid", "another-buyer"), ("to", "uid", "another-shop"),
                   ("from", "role", "system"), ("to", "role", "user"))
        for container, key, value in changes:
            message = inbound()
            message[container][key] = value
            self.assertEqual(parse(response([message])).state, "UNKNOWN")
        for container, key, value in (("from", "mall_id", "another-shop"),
                                      ("from", "uid", "official-operator"),
                                      ("to", "uid", "another-buyer")):
            message = outbound()
            message[container][key] = value
            self.assertEqual(parse(response([message])).state, "UNKNOWN")

    def test_another_merchant_operator_is_not_assumed_to_match_this_account(self):
        message = outbound()
        message["from"]["csid"] = "another-official-login"
        result = parse(response([message]))
        self.assertEqual(result.reason, "PDD_BACKLOG_OPERATOR_UNVERIFIED")
        self.assertEqual(result.messages, ())

    def test_duplicate_official_ids_and_missing_ids_are_rejected_atomically(self):
        for rows in ([inbound(), inbound()], [inbound(), dict(outbound(), msg_id=None)],
                     [inbound(), dict(outbound(), msg_id="official-inbound")]):
            result = parse(response(rows))
            self.assertEqual(result.state, "UNKNOWN")
            self.assertEqual(result.messages, ())

    def test_system_or_cards_cannot_become_an_automatic_text_candidate(self):
        for kind in (1, 8, 31, 42, 1002):
            result = parse(response([dict(inbound(), type=kind)]))
            self.assertEqual(result.state, "OBSERVED")
            self.assert_never_authorizes(result)
        for kind in (True, "0", -1, 1000001):
            self.assertEqual(parse(response([dict(inbound(), type=kind)])).state, "UNKNOWN")

    def test_message_and_content_capacity_are_bounded(self):
        for rows in (None, "raw-private", {}, [inbound()] * 12):
            raw = response()
            raw["result"]["messages"] = rows
            self.assertEqual(parse(raw).state, "UNKNOWN")
        for content in (None, {}, 1, "x" * 20001):
            self.assertEqual(parse(response([dict(inbound(), content=content)])).state, "UNKNOWN")

    def test_bad_scope_types_and_sentinel_ids_cannot_become_observations(self):
        for key, values in (("shop_id", (True, "", "-1", "wrong value", [])),
                            ("user_id", (None, False, "unknown")),
                            ("buyer_id", (0, "null")),
                            ("operator_name", (None, 5, "bad\nname"))):
            for value in values:
                self.assertEqual(parse(response(), **{key: value}).state, "UNKNOWN")

    def test_private_records_are_detached_immutable_and_not_in_repr_or_metadata(self):
        raw = response()
        before = copy.deepcopy(raw)
        result = parse(raw)
        self.assertEqual(raw, before)
        raw["result"]["messages"][0]["content"] = "changed"
        self.assertEqual(result.messages[0].content, "synthetic-private-buyer-content")
        with self.assertRaises(FrozenInstanceError):
            result.messages[0].content = "cannot-mutate"
        public = json.dumps(result.public_metadata()) + repr(result) + repr(result.messages[0])
        for private in ("official-inbound", "synthetic-private-buyer-content", "official-shop", "official-login"):
            self.assertNotIn(private, public)
        self.assertNotIn("synthetic-private", json.dumps(PddBacklogObservation("UNKNOWN", "synthetic-private").public_metadata()))


class PddBacklogReadOnlyAdapterTests(unittest.TestCase):
    def setUp(self):
        self.now = 0.0
        self.current = True
        self.calls = []

        def request(url, *, json_data, timeout):
            self.calls.append((url, copy.deepcopy(json_data), timeout))
            return response(request_id=json_data["data"]["request_id"])

        self.requester = Mock(side_effect=request)
        self.adapter = PddBacklogReadOnlyAdapter(requester=self.requester,
            clock=lambda: self.now, request_id_factory=lambda: 100)

    def read(self, **changes):
        fields = dict(SCOPE, is_current=lambda: self.current)
        fields.update(changes)
        return self.adapter.read_candidate(**fields)

    def test_construction_is_inert_and_one_explicit_read_uses_only_observed_normal_payload(self):
        self.requester.assert_not_called()
        result = self.read()
        self.assertEqual(result.state, "OBSERVED")
        self.assertFalse(result.can_auto_reply)
        self.assertEqual(self.calls, [(HISTORY_URL, {"data": {"cmd": "list", "request_id": 100,
            "list": {"with": {"role": "user", "id": "buyer"}, "start_msg_id": None,
                     "start_index": 0, "size": 11}, "notUpdateUnreplyTs": True}, "client": "WEB"}, 2.0)])

    def test_explicit_false_or_nonboolean_scope_stops_before_network(self):
        for value in (False, None, 1, "true"):
            self.assertEqual(self.read(is_current=lambda: value).reason, "PDD_BACKLOG_CONTEXT_CHANGED")
        self.requester.assert_not_called()

    def test_scope_cancellation_after_io_discards_all_history(self):
        def request(*_args, **_kwargs):
            self.current = False
            return response()
        self.requester.side_effect = request
        result = self.read()
        self.assertEqual(result.reason, "PDD_BACKLOG_CONTEXT_CHANGED")
        self.assertEqual(result.messages, ())
        self.assertEqual(self.requester.call_count, 1)

    def test_stale_scope_before_submission_cannot_query_even_after_request_factory(self):
        def request_id():
            self.current = False
            return 100
        self.adapter.request_id_factory = request_id
        self.assertEqual(self.read().reason, "PDD_BACKLOG_CONTEXT_CHANGED")
        self.requester.assert_not_called()

    def test_timeout_after_io_or_scope_check_is_unknown_without_retry(self):
        def request(*_args, **_kwargs):
            self.now = 4.0
            return response()
        self.requester.side_effect = request
        self.assertEqual(self.read().reason, "PDD_BACKLOG_EXPIRED")
        self.assertEqual(self.requester.call_count, 1)

    def test_time_spent_in_scope_or_factory_is_included_in_same_original_deadline(self):
        def current():
            self.now += 4.0
            return True
        self.assertEqual(self.read(is_current=current).reason, "PDD_BACKLOG_EXPIRED")
        self.requester.assert_not_called()
        self.now = 0.0
        def request_id():
            self.now = 4.0
            return 100
        self.adapter.request_id_factory = request_id
        self.assertEqual(self.read().reason, "PDD_BACKLOG_EXPIRED")
        self.requester.assert_not_called()

    def test_backward_or_nonfinite_clock_never_returns_an_observation(self):
        for values in ((0.0, -1.0), (float("nan"),), (0.0, float("inf"))):
            self.adapter.clock = Mock(side_effect=values)
            self.assertEqual(self.read().reason, "PDD_BACKLOG_CLOCK_INVALID")
        self.requester.assert_not_called()

    def test_limits_and_request_ids_are_not_coerced(self):
        for value in (True, 0, -1, 9, math.nan, math.inf, "4"):
            self.assertEqual(self.read(timeout=value).reason, "PDD_BACKLOG_LIMIT_INVALID")
        for value in (True, 0, -1, "100", 9007199254740992):
            self.adapter.request_id_factory = lambda: value
            self.assertEqual(self.read().reason, "PDD_BACKLOG_REQUEST_INVALID")
        self.requester.assert_not_called()

    def test_raw_exception_is_fixed_unknown_and_never_retried(self):
        self.requester.side_effect = RuntimeError("synthetic-private-token-body")
        result = self.read()
        self.assertEqual(result.reason, "PDD_BACKLOG_READ_FAILED")
        self.assertNotIn("synthetic-private", repr(result))
        self.assertEqual(self.requester.call_count, 1)

    def test_default_reader_uses_original_post_once_and_disables_auth_mutation_and_redirects(self):
        events = []
        class FakeBaseRequest:
            def __init__(self, **kwargs):
                events.append(("init", kwargs))
                self.shop_id, self.user_id = kwargs["shop_id"], kwargs["user_id"]
                self._init_account_info()

            def _init_account_info(self):
                self.account_name = "official-login"

            def post(self, url, **kwargs):
                events.append(("post", url, kwargs))
                self._log_request("POST", url, **kwargs)
                return self._execute_with_retry(lambda: SimpleNamespace(status_code=200,
                    content=b"{}", json=lambda: response()))

            def _execute_with_retry(self, *_args, **_kwargs):
                self.fail_if_called()

            def fail_if_called(self):
                raise AssertionError("Base retry/auth flow must not run")

        module = ModuleType("Channel.pinduoduo.utils.base_request")
        module.BaseRequest = FakeBaseRequest
        adapter = PddBacklogReadOnlyAdapter(clock=lambda: 0.0, request_id_factory=lambda: 100)
        with patch.dict("sys.modules", {module.__name__: module}):
            result = adapter.read_candidate(**SCOPE, is_current=lambda: True)
        self.assertEqual(result.state, "OBSERVED")
        self.assertEqual(events[0], ("init", {"shop_id": "official-shop", "user_id": "official-operator",
                                             "channel_name": "pinduoduo", "max_retries": 0}))
        self.assertEqual([event[0] for event in events], ["init", "post"])
        self.assertFalse(events[1][2]["allow_redirects"])
        self.assertTrue(events[1][2]["json_data"]["data"]["notUpdateUnreplyTs"])

    def test_local_status_and_unverified_delivery_cannot_grant_any_replay_permission(self):
        raw = response()
        raw["local_inbox"] = {"status": "RECEIVED", "reply_status": "SENT_UNVERIFIED"}
        self.requester.side_effect = lambda *_args, **_kwargs: raw
        result = self.read()
        self.assertEqual(result.pending_state, "UNKNOWN")
        self.assertFalse(result.can_auto_reply)
        self.assertFalse(result.tail_verified)
        self.assertEqual(raw["local_inbox"], {"status": "RECEIVED", "reply_status": "SENT_UNVERIFIED"})

    def test_default_account_mismatch_or_cancelled_initialization_performs_no_http(self):
        calls = []
        account = {"name": "wrong-operator", "current": True, "cancel": False}
        class FakeBaseRequest:
            def __init__(base, **kwargs):
                base.shop_id, base.user_id = kwargs["shop_id"], kwargs["user_id"]
                base.account_name = account["name"]
                if account["cancel"]:
                    account["current"] = False

            def post(base, *_args, **_kwargs):
                calls.append("http")
                raise AssertionError("a mismatched account cannot query history")

        module = ModuleType("Channel.pinduoduo.utils.base_request")
        module.BaseRequest = FakeBaseRequest
        adapter = PddBacklogReadOnlyAdapter(clock=lambda: 0.0, request_id_factory=lambda: 100)
        for name, cancel in (("wrong-operator", False), ("official-login", True)):
            account.update(name=name, cancel=cancel, current=True)
            with patch.dict("sys.modules", {module.__name__: module}):
                result = adapter.read_candidate(**SCOPE, is_current=lambda: account["current"])
            self.assertEqual(result.state, "UNKNOWN")
            self.assertFalse(result.can_auto_reply)
            self.assertEqual(calls, [])

    def test_default_http_errors_and_bad_json_stay_unknown_without_raw_diagnostic(self):
        responses = [SimpleNamespace(status_code=500, content=b"synthetic-private", json=Mock()),
                     SimpleNamespace(status_code=200, content=b"{}",
                                     json=Mock(side_effect=ValueError("synthetic-private-json"))),
                     SimpleNamespace(status_code=200, content=b"x" * 262145, json=Mock())]
        for raw_response in responses:
            calls = []
            class FakeBaseRequest:
                def __init__(base, **kwargs):
                    base.shop_id, base.user_id = kwargs["shop_id"], kwargs["user_id"]
                    base.account_name = "official-login"

                def post(base, *_args, **_kwargs):
                    calls.append("http")
                    return base._execute_with_retry(lambda: raw_response)

            module = ModuleType("Channel.pinduoduo.utils.base_request")
            module.BaseRequest = FakeBaseRequest
            adapter = PddBacklogReadOnlyAdapter(clock=lambda: 0.0, request_id_factory=lambda: 100)
            with patch.dict("sys.modules", {module.__name__: module}):
                result = adapter.read_candidate(**SCOPE, is_current=lambda: True)
            self.assertEqual(result.state, "UNKNOWN")
            self.assertNotIn("synthetic-private", repr(result) + json.dumps(result.public_metadata()))
            self.assertEqual(calls, ["http"])


if __name__ == "__main__":
    unittest.main()
