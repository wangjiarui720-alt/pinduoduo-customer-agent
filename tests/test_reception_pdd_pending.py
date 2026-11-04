"""Pure pending discovery tests; no real DB, Qt, HTTP, queue or sender."""
import copy
from dataclasses import FrozenInstanceError
import json
import math
from types import ModuleType
import unittest
from unittest.mock import Mock, patch

from core.reception_pdd_pending import (MAX_RESPONSE_BYTES, PddPendingDiscoveryAdapter,
    PddPendingObservation, WHOAMI_URL, UNREPLY_URL, _default_request_factory,
    parse_pdd_pending_discovery)


SCOPE = {"shop_id": "official-shop", "user_id": "official-operator",
         "operator_name": "official-login", "generation": 3}


def inbound(buyer="private-buyer", message="private-official-id", **changes):
    row = {"from": {"role": "user", "uid": buyer},
           "to": {"role": "mall_cs", "uid": "official-shop", "mall_id": "official-shop"},
           "user_info": {"uid": buyer}, "msg_id": message, "type": 0,
           "content": "private-original-buyer-content", "last_unreply_time": 123}
    row.update(changes)
    return row


def response(rows=None, **changes):
    result = {"conversations": [inbound()] if rows is None else rows, "has_more": False}
    result.update(changes)
    return {"success": True, "error_code": 1000000, "result": result}


def parse(raw, **changes):
    scope = dict(SCOPE, observed_at=8.0)
    scope.update(changes)
    return parse_pdd_pending_discovery(raw, **scope)


class ParserTests(unittest.TestCase):
    def never_permits(self, result):
        self.assertFalse(result.can_auto_reply)
        self.assertFalse(result.tail_verified)
        self.assertEqual(result.pending_state, "UNKNOWN")
        self.assertFalse(result.public_metadata()["complete"])
        for candidate in result.candidates:
            self.assertFalse(candidate.can_auto_reply)
            self.assertFalse(candidate.tail_verified)
    def test_original_direction_scoped_page_produces_only_private_discovery_ref(self):
        result = parse(response())
        self.assertEqual(result.state, "OBSERVED")
        self.assertEqual(result.candidate_count, 1)
        candidate = result.candidates[0]
        self.assertEqual((candidate.shop_id, candidate.user_id, candidate.operator_name),
                         (SCOPE["shop_id"], SCOPE["user_id"], SCOPE["operator_name"]))
        self.assertEqual((candidate.buyer_id, candidate.server_message_id), ("private-buyer", "private-official-id"))
        self.assertEqual((candidate.generation, candidate.observed_at, candidate.last_unreply_time), (3, 8., 123))
        self.never_permits(result)
        with self.assertRaises(FrozenInstanceError): candidate.content = "changed"
    def test_absent_or_zero_or_1000000_code_needs_exact_success(self):
        for code in (None, 0, 1000000):
            raw = response()
            if code is None: raw.pop("error_code")
            else: raw["error_code"] = code
            self.assertEqual(parse(raw).candidate_count, 1)
        for success in (None, False, 1, "true"):
            raw = response()
            if success is None: raw.pop("success")
            else: raw["success"] = success
            self.assertEqual(parse(raw).reason, "PDD_PENDING_RESPONSE_UNVERIFIED")
    def test_auth_risk_errors_aliases_and_nested_contradictions_rejected(self):
        for node_name in ("top", "result"):
            for key, value in (("error_code", 43001), ("error_code", 54001), ("error_code", 7),
                    ("error_code", False), ("error_code", "1000000"), ("errorCode", 54001),
                    ("success", False), ("success", 1), ("risk_info", {"private": "private"}),
                    ("need_login", True), ("auth_expired", True), ("errorMsg", "private-error")):
                with self.subTest(node=node_name, key=key):
                    raw = response()
                    (raw if node_name == "top" else raw["result"])[key] = value
                    result = parse(raw)
                    self.assertEqual(result.reason, "PDD_PENDING_RESPONSE_UNVERIFIED")
                    self.assertEqual(result.candidates, ())
    def test_only_original_exact_inbound_roles_and_buyer_association(self):
        for changes in ({"from": {"role": "mall_cs", "uid": "private-buyer"}},
                {"from": {"role": "USER", "uid": "private-buyer"}},
                {"to": {"role": "user", "uid": "official-shop"}},
                {"user_info": {"uid": "other-buyer"}}, {"user_info": {}}, {"from": None}):
            self.assertEqual(parse(response([inbound(**changes)])).candidate_count, 0)
    def test_wrong_shop_and_optional_mall_id_mismatch_cannot_pass(self):
        for target in ({"role": "mall_cs", "uid": "other"},
                {"role": "mall_cs", "uid": "official-shop", "mall_id": "other"},
                {"role": "mall_cs", "uid": "official-shop", "mall_id": None}):
            self.assertEqual(parse(response([inbound(to=target)])).candidate_count, 0)
        row = inbound(to={"role": "mall_cs", "uid": "official-shop"})
        self.assertEqual(parse(response([row])).candidate_count, 1)
    def test_text_id_and_unreply_time_are_strict_and_bounded(self):
        for changes in ({"type": True}, {"type": "0"}, {"type": 1}, {"type": 20},
                {"type": 24}, {"type": 31}, {"msg_id": ""}, {"msg_id": False},
                {"content": "  "}, {"content": 1}, {"content": "x" * 20001},
                {"last_unreply_time": True}, {"last_unreply_time": "123"}, {"last_unreply_time": 0}):
            self.assertEqual(parse(response([inbound(**changes)])).candidate_count, 0)
    def test_unverified_context_and_system_or_no_reply_hints_are_excluded(self):
        for key in ("is_system_hint", "is_system_hint_mall", "system_hint", "no_unreply_hint"):
            self.assertEqual(parse(response([inbound(**{key: 0})])).candidate_count, 1)
            for value in (1, False, None, "0"):
                self.assertEqual(parse(response([inbound(**{key: value})])).candidate_count, 0)
        for value in ({}, None, {"update_type": 0}):
            self.assertEqual(parse(response([inbound(context=value)])).candidate_count, 0)
            self.assertEqual(parse(response([inbound(mall_context=value)])).candidate_count, 0)
    def test_duplicate_buyer_same_or_conflicting_ids_is_whole_group_excluded(self):
        for second in (inbound(), inbound(message="different"), inbound(type=20), inbound(user_info={"uid": "other"})):
            result = parse(response([inbound(), second]))
            self.assertEqual(result.candidate_count, 0)
            self.assertGreaterEqual(result.duplicate_buyer_count, 1)
    def test_outbound_or_malformed_row_cannot_hide_duplicate_buyer(self):
        second = inbound(message="outbound", **{"from": {"role": "mall_cs", "uid": "official-shop"},
                                                "to": {"role": "user", "uid": "private-buyer"}})
        self.assertEqual(parse(response([inbound(), second])).candidate_count, 0)
        self.assertEqual(parse(response([inbound(), {"user_info": {"uid": "private-buyer"}}])).candidate_count, 0)
    def test_duplicate_official_id_across_distinct_buyers_is_not_selected(self):
        result = parse(response([inbound(), inbound(buyer="other-buyer")]))
        self.assertEqual(result.candidate_count, 0)
    def test_ambiguity_only_excludes_affected_group_and_does_not_sort_or_merge(self):
        result = parse(response([inbound(), inbound(message="another"), inbound("isolated", "official-isolated")]))
        self.assertEqual([ref.buyer_id for ref in result.candidates], ["isolated"])
        self.assertEqual((result.observed_count, result.rejected_count), (3, 2))
    def test_page_limit_and_bool_has_more_do_not_claim_global_completeness(self):
        for marker in (False, True):
            result = parse(response([], has_more=marker))
            self.assertEqual(result.state, "OBSERVED")
            self.assertIs(result.has_more, marker)
            self.never_permits(result)
        for marker in (None, 0, 1, "false"):
            self.assertEqual(parse(response(has_more=marker)).reason, "PDD_PENDING_PAGE_UNVERIFIED")
        raw = response()
        del raw["result"]["has_more"]
        self.assertEqual(parse(raw).reason, "PDD_PENDING_PAGE_UNVERIFIED")
        self.assertEqual(parse(response([inbound()] * 101)).reason, "PDD_PENDING_PAGE_UNVERIFIED")
    def test_scope_generation_observation_clock_and_types_rejected(self):
        for changes in ({"shop_id": ""}, {"user_id": ""}, {"operator_name": " x "},
                {"generation": 0}, {"generation": True}, {"generation": 1000000001},
                {"observed_at": True}, {"observed_at": -1}, {"observed_at": math.nan}):
            self.assertEqual(parse(response(), **changes).reason, "PDD_PENDING_SCOPE_INVALID")
    def test_privacy_metadata_and_repr_never_export_values_or_untrusted_reason(self):
        result = parse(response())
        public = json.dumps(result.public_metadata()) + repr(result) + repr(result.candidates[0])
        for private in ("private-buyer", "private-official-id", "private-original-buyer-content",
                        "official-shop", "official-operator", "official-login"):
            self.assertNotIn(private, public)
        self.assertEqual(PddPendingObservation("UNKNOWN", "private-error").public_metadata()["reason"], "UNREPORTED")
    def test_repeated_parsing_returns_observations_without_queue_or_receipt_mutation(self):
        raw = response()
        before = copy.deepcopy(raw)
        first, second = parse(raw), parse(raw, observed_at=9.)
        self.assertEqual(raw, before)
        self.assertEqual(first.candidates[0].server_message_id, second.candidates[0].server_message_id)
        self.assertEqual(first.candidates[0].last_unreply_time, second.candidates[0].last_unreply_time)
        self.never_permits(first)
        self.never_permits(second)
    def test_page_ref_and_observation_default_compatibility_and_explicit_page_two(self):
        result = parse(response())
        self.assertEqual((result.page, result.candidates[0].page), (1, 1))
        result = parse(response(page=2), page=2)
        self.assertEqual((result.page, result.candidates[0].page), (2, 2))
        self.assertEqual(result.public_metadata()["page"], 2)
        self.never_permits(result)
        for page in (0, 257, True, "2", 2., None):
            self.assertEqual(parse(response(), page=page).reason, "PDD_PENDING_LIMIT_INVALID")
        self.assertEqual(parse(response(page=1), page=2).reason, "PDD_PENDING_PAGE_UNVERIFIED")


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.now, self.current = 0., True
        self.calls = []
        self.raw = response()
        self.whoami = {"success": True, "result": {"mall_id": SCOPE["shop_id"],
            "id": SCOPE["user_id"], "username": SCOPE["operator_name"]}}
        self.on_post = lambda _url: None
        self.factory = Mock(side_effect=self.make_request)
        self.adapter = PddPendingDiscoveryAdapter(request_factory=self.factory, clock=lambda: self.now)
    def make_request(self, shop, user, *, clock, deadline):
        outer = self
        class Request:
            shop_id, user_id, account_name = shop, user, SCOPE["operator_name"]
            def post(self, url, **kwargs):
                outer.calls.append((self, url, kwargs))
                outer.on_post(url)
                return outer.whoami if url == WHOAMI_URL else outer.raw
        return Request()
    def read(self, **changes):
        fields = dict(SCOPE, is_current=lambda: self.current)
        fields.update(changes)
        return self.adapter.read_once(**fields)
    def test_inert_construction_then_same_instance_two_normal_posts_only(self):
        self.factory.assert_not_called()
        self.assertEqual(self.calls, [])
        result = self.read()
        self.assertEqual(result.candidate_count, 1)
        self.factory.assert_called_once()
        self.assertIs(self.calls[0][0], self.calls[1][0])
        self.assertEqual([call[1] for call in self.calls], [WHOAMI_URL, UNREPLY_URL])
        self.assertEqual(self.calls[0][2]["data"], "")
        self.assertEqual(self.calls[1][2]["json_data"], {"page": 1, "size": 100})
        for _, _, kwargs in self.calls:
            self.assertIs(kwargs["allow_redirects"], False)
            self.assertIs(kwargs["stream"], True)
            self.assertLessEqual(kwargs["timeout"], 4.)
    def test_scope_and_limit_failures_never_construct_request(self):
        for changes in ({"is_current": lambda: False}, {"is_current": lambda: 1},
                {"timeout": 13}, {"request_timeout": 5}, {"timeout": True}, {"generation": True}):
            result = self.read(**changes)
            self.assertEqual(result.candidates, ())
        self.factory.assert_not_called()
    def test_factory_scope_change_or_bound_identity_mismatch_stops_before_http(self):
        original = self.make_request
        def changed(*args, **kwargs):
            request = original(*args, **kwargs)
            self.current = False
            return request
        self.factory.side_effect = changed
        self.assertEqual(self.read().reason, "PDD_PENDING_CONTEXT_CHANGED")
        self.assertEqual(self.calls, [])
        self.current = True
        def wrong(*args, **kwargs):
            request = original(*args, **kwargs)
            request.account_name = "other"
            return request
        self.factory.side_effect = wrong
        self.assertEqual(self.read().reason, "PDD_PENDING_ACCOUNT_MISMATCH")
        self.assertEqual(self.calls, [])
    def test_remote_whoami_exact_shop_operator_and_user_required(self):
        for key in ("mall_id", "id", "username"):
            with self.subTest(key=key):
                self.setUp()
                self.whoami["result"][key] = "other"
                self.assertEqual(self.read().reason, "PDD_PENDING_WHOAMI_UNVERIFIED")
                self.assertEqual(len(self.calls), 1)
    def test_bound_account_mutation_after_io_never_returns_candidate(self):
        for target in (WHOAMI_URL, UNREPLY_URL):
            with self.subTest(target=target):
                self.setUp()
                def mutate(url):
                    if url == target:
                        self.calls[-1][0].user_id = "other-user"
                self.on_post = mutate
                result = self.read()
                self.assertEqual(result.reason, "PDD_PENDING_ACCOUNT_MISMATCH")
                self.assertEqual(result.candidates, ())
                self.assertEqual(len(self.calls), 1 if target == WHOAMI_URL else 2)
    def test_pause_or_generation_closure_change_after_either_request_discards_candidates(self):
        for target in (WHOAMI_URL, UNREPLY_URL):
            with self.subTest(target=target):
                self.setUp()
                self.on_post = lambda url: setattr(self, "current", url != target)
                result = self.read()
                self.assertEqual(result.reason, "PDD_PENDING_CONTEXT_CHANGED")
                self.assertEqual(result.candidates, ())
                self.assertEqual(len(self.calls), 1 if target == WHOAMI_URL else 2)
    def test_generation_change_before_return_prevents_late_candidate_revival(self):
        generation = [3]
        self.on_post = lambda url: generation.__setitem__(0, 4) if url == UNREPLY_URL else None
        self.assertEqual(self.read(is_current=lambda: generation[0] == 3).reason, "PDD_PENDING_CONTEXT_CHANGED")
    def test_total_deadline_not_reset_and_each_post_uses_remaining_timeout(self):
        self.on_post = lambda url: setattr(self, "now", 2.5 if url == WHOAMI_URL else 3.)
        result = self.read(timeout=3.)
        self.assertEqual(self.calls[1][2]["timeout"], .5)
        self.assertEqual(result.reason, "PDD_PENDING_EXPIRED")
        self.assertEqual(result.candidates, ())
    def test_clock_regression_invalid_clock_and_exception_text_are_fixed(self):
        self.now = 5.
        self.on_post = lambda _url: setattr(self, "now", 4.)
        self.assertEqual(self.read().reason, "PDD_PENDING_CLOCK_INVALID")
        self.setUp()
        self.now = math.inf
        self.assertEqual(self.read().reason, "PDD_PENDING_CLOCK_INVALID")
        self.factory.assert_not_called()
        self.setUp()
        self.on_post = Mock(side_effect=RuntimeError("private-secret-error"))
        result = self.read()
        self.assertEqual(result.reason, "PDD_PENDING_READ_FAILED")
        self.assertNotIn("private-secret-error", json.dumps(result.public_metadata()))
        self.assertEqual(len(self.calls), 1)
    def test_final_scope_check_after_parser_discards_all_private_refs(self):
        import core.reception_pdd_pending as module
        original = module.parse_pdd_pending_discovery
        def parse_then_pause(*args, **kwargs):
            observation = original(*args, **kwargs)
            self.current = False
            return observation
        with patch.object(module, "parse_pdd_pending_discovery", side_effect=parse_then_pause):
            result = self.read()
        self.assertEqual(result.reason, "PDD_PENDING_CONTEXT_CHANGED")
        self.assertEqual(result.candidates, ())
    def test_requested_page_two_is_explicit_without_scanning_or_resetting(self):
        self.raw = response(page=2)
        result = self.read(page=2)
        self.assertEqual(self.calls[1][2]["json_data"], {"page": 2, "size": 100})
        self.assertEqual((result.page, result.candidates[0].page), (2, 2))
        self.assertEqual(len(self.calls), 2)
        self.assertFalse(result.public_metadata()["complete"])
    def test_invalid_page_never_constructs_request(self):
        for page in (0, 257, True, "2", 2., None):
            self.assertEqual(self.read(page=page).reason, "PDD_PENDING_LIMIT_INVALID")
        self.factory.assert_not_called()


class DefaultRequestTests(unittest.TestCase):
    def make(self, clock=lambda: 0.):
        class Base:
            def __init__(self, **kwargs):
                self.args = kwargs
                self._init_account_info()
            def _init_account_info(self):
                self.logger.warning("private-account")
        module = ModuleType("Channel.pinduoduo.utils.base_request")
        module.BaseRequest = Base
        with patch.dict("sys.modules", {module.__name__: module}):
            return _default_request_factory("shop", "user", clock=clock, deadline=12.)
    def test_default_constructor_is_account_scoped_silent_and_no_reauth_or_offline_write(self):
        request = self.make()
        self.assertEqual(request.args, {"shop_id": "shop", "user_id": "user", "channel_name": "pinduoduo", "max_retries": 0})
        self.assertIsNone(request._relogin_and_update_cookies())
        self.assertIsNone(request._mark_account_offline())
    def test_bounded_stream_is_one_attempt_closed_on_success_error_or_overflow(self):
        for status, chunks, expected in ((200, [b'{"success":true}'], {"success": True}),
                (302, [b'{}'], None), (200, [b'x' * (MAX_RESPONSE_BYTES + 1)], None),
                (200, [b'bad'], None)):
            with self.subTest(status=status, length=sum(map(len, chunks))):
                class Response:
                    status_code = status
                    closed = False
                    def iter_content(self, **kwargs): return iter(chunks)
                    def close(self): self.closed = True
                response = Response()
                call = Mock(return_value=response)
                self.assertEqual(self.make()._execute_with_retry(call), expected)
                call.assert_called_once()
                self.assertTrue(response.closed)
    def test_expired_default_transport_does_not_submit_or_retry(self):
        call = Mock()
        self.assertIsNone(self.make(clock=lambda: 12.)._execute_with_retry(call))
        call.assert_not_called()


if __name__ == "__main__":
    unittest.main()
