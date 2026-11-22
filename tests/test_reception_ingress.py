"""Offline format evidence only; no account, transport, Inbox or sender."""
import copy
from dataclasses import FrozenInstanceError, replace
import json
import unittest

from core.reception_ingress import (MAX_CONTENT_CHARS, MAX_PAYLOAD_BYTES, OwnedIngressScope,
    ReadonlyIngressObservation, REASONS, _scope_reason, normalize_douyin_ingress)


class ReadonlyReceptionIngressTests(unittest.TestCase):
    def setUp(self):
        self.scope = OwnedIngressScope(platform="douyin", session_id="12345678123442348234123456789abc",
            shop_id="PRIVATE_OFFICIAL_SHOP", operator_id="PRIVATE_OFFICIAL_OPERATOR",
            document_epoch="PRIVATE_DOCUMENT", connection_epoch="PRIVATE_CONNECTION",
            page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace?private=PRIVATE_QUERY_TOKEN",
            session_exists=True, identity_verified=True, owned_page=True)

    def payload(self, **changes):
        raw = {"serverId": "999999999999999999999999999999999999", "conversationId": "PRIVATE_CONVERSATION",
            "sender": "PRIVATE_CUSTOMER", "senderRole": "buyer", "content": "PRIVATE_CUSTOMER_BODY",
            "ext": {"shop_id": self.scope.shop_id}}
        raw.update(changes)
        return raw

    def observe(self, payload=None, scope=None):
        raw = {"type": "Pigeon.Msg", "payload": self.payload() if payload is None else payload}
        return normalize_douyin_ingress(raw, self.scope if scope is None else scope)

    def assert_diagnostic(self, raw, reason, scope=None):
        result = normalize_douyin_ingress(raw, self.scope if scope is None else scope)
        self.assertEqual((result.status, result.reason), ("DIAGNOSTIC", reason))
        self.assertFalse(result.can_schedule)
        self.assertIn(result.reason, REASONS)
        return result

    def test_explicit_pigeon_and_ws_wrappers_unwrap_without_promoting_to_a_queue(self):
        payload = self.payload()
        cases = (({"type": "Pigeon.Msg", "payload": payload}, "pigeon_msg"),
                 (json.dumps({"type": "Pigeon.Msg", "payload": json.dumps(payload)}), "pigeon_msg"),
                 ({"source": "ws_intercept", "dataType": "pigeon_msg", "data": json.dumps(payload)}, "ws_pigeon_msg"),
                 ({"source": "ws_intercept", "dataType": "text", "data": json.dumps({"type": "Pigeon.Msg", "payload": payload})}, "ws_pigeon_msg"))
        for raw, source in cases:
            with self.subTest(source=source):
                result = normalize_douyin_ingress(raw, self.scope)
                self.assertIsInstance(result, ReadonlyIngressObservation)
                self.assertEqual((result.status, result.reason), ("OBSERVATION_ONLY", "OBSERVATION_ONLY"))
                self.assertEqual(result.source, source)
                self.assertEqual(result.platform_message_id, payload["serverId"])
                self.assertEqual(result.customer_id, "PRIVATE_CUSTOMER")
                self.assertEqual(result.direction, "inbound")
                self.assertIn(("platform_message_id", "root.serverId"), result.field_sources)
                self.assertFalse(result.association_verified)
                self.assertFalse(result.can_schedule)
                self.assertIsNone(result.automation)
                self.assertIsNone(result.history)

    def test_only_root_server_id_is_accepted_without_client_guid_or_method_fallback(self):
        for server_id in (None, "", " ", "unknown", True, 12345678901234567890):
            with self.subTest(server_id=server_id):
                payload = self.payload(serverId=server_id, clientId="PRIVATE_CLIENT", message_id="PRIVATE_GUID")
                payload["ext"]["s:client_message_id"] = "PRIVATE_CLIENT_FALLBACK"
                result = self.assert_diagnostic({"type": "Pigeon.Msg", "payload": payload}, "MESSAGE_ID_UNVERIFIED")
                self.assertEqual(result.platform_message_id, "")
        self.assert_diagnostic({"method": "Message", "data": self.payload(), "serverId": "outer-not-authoritative"}, "METHOD_UNVERIFIED")
        for value in (b"PRIVATE_BINARY", {"source": "ws_intercept", "dataType": "binary", "data": "PRIVATE_BASE64"},
                      {"source": "ws_intercept", "dataType": "blob", "data": "PRIVATE_TEXT"}):
            self.assert_diagnostic(value, "BINARY_UNVERIFIED")

    def test_scope_is_independent_and_requires_owned_verified_existing_official_context(self):
        class InvalidPlatform:
            def __eq__(self, other):
                raise RuntimeError("PRIVATE_EQUALITY_MUST_NOT_EXECUTE")

        cases = (({"session_exists": False}, "SCOPE_SESSION_UNVERIFIED"),
                 ({"session_exists": 1}, "SCOPE_SESSION_UNVERIFIED"),
                 ({"session_id": "not-an-existing-uuid"}, "SCOPE_SESSION_UNVERIFIED"),
                 ({"identity_verified": False}, "SCOPE_ACCOUNT_UNVERIFIED"),
                 ({"identity_verified": "true"}, "SCOPE_ACCOUNT_UNVERIFIED"),
                 ({"shop_id": ""}, "SCOPE_ACCOUNT_UNVERIFIED"),
                 ({"operator_id": " "}, "SCOPE_ACCOUNT_UNVERIFIED"),
                 ({"owned_page": False}, "SCOPE_PAGE_UNVERIFIED"),
                 ({"document_epoch": ""}, "SCOPE_EPOCH_UNVERIFIED"),
                 ({"connection_epoch": ""}, "SCOPE_EPOCH_UNVERIFIED"),
                 ({"platform": "pinduoduo"}, "SCOPE_ROUTE_UNVERIFIED"),
                 ({"platform": "pinduoduo", "page_url": "https://im.jinritemai.com/pc_seller_v2/main/workspace"}, "SCOPE_ROUTE_UNVERIFIED"),
                 ({"platform": InvalidPlatform()}, "SCOPE_PLATFORM_UNVERIFIED"),
                 ({"page_url": "https://mms.pinduoduo.com/chat-merchant/index.html#/"}, "SCOPE_ROUTE_UNVERIFIED"),
                 ({"page_url": "https://im.jinritemai.com.evil.example/pc_seller_v2/main/workspace"}, "SCOPE_ROUTE_UNVERIFIED"),
                 ({"page_url": "http://im.jinritemai.com/pc_seller_v2/main/workspace"}, "SCOPE_ROUTE_UNVERIFIED"),
                 ({"page_url": "https://user:PRIVATE_PASSWORD@im.jinritemai.com/pc_seller_v2/main/workspace"}, "SCOPE_ROUTE_UNVERIFIED"),
                 ({"page_url": "https://im.jinritemai.com:444/pc_seller_v2/main/workspace"}, "SCOPE_ROUTE_UNVERIFIED"),
                 ({"page_url": "https://im.jinritemai.com/pc_seller_v2/login"}, "SCOPE_ROUTE_UNVERIFIED"))
        payload = self.payload(identity_verified=True, owned_page=True, session_exists=True,
                               shop_id=self.scope.shop_id, operator_id=self.scope.operator_id)
        for changes, reason in cases:
            with self.subTest(changes=changes):
                scope = replace(self.scope, **changes)
                self.assert_diagnostic(payload, reason, scope)
                self.assertNotIn("PRIVATE_", repr(scope))
        self.assert_diagnostic(payload, "SCOPE_UNAVAILABLE", {})
        # A pinduoduo scope on its own embedded chat route is accepted; the
        # same scope on a douyin route (or a douyin scope on the pdd route) is
        # rejected above. normalize_douyin_ingress only accepts douyin scopes,
        # so assert the scope-level acceptance directly here.
        pdd_scope = replace(self.scope, platform="pinduoduo",
            page_url="https://mms.pinduoduo.com/chat-merchant/index.html#/")
        self.assertIsNone(_scope_reason(pdd_scope))
        self.assertIsNone(_scope_reason(replace(pdd_scope,
            page_url="https://mms.pinduoduo.com/chat-merchant/index.html?page=chat#/")))
        # 2026-11-21 小红书（CDP 托管千帆客服工作台）：SPA 会话页在
        # /cstools/seller/<shop>/dashboard，/cstools 前缀内的子路径接受；
        # 登录页、前缀外路径与站外域名仍必须拒绝。
        xhs_scope = replace(self.scope, platform="xiaohongshu",
            page_url="https://walle.xiaohongshu.com/cstools/seller/x/dashboard")
        self.assertIsNone(_scope_reason(xhs_scope))
        for url in ("https://walle.xiaohongshu.com/cstools/login",
                    "https://walle.xiaohongshu.com/cstoolsx/seller/x/dashboard",
                    "https://walle.xiaohongshu.com.evil.example/cstools/seller/x/dashboard",
                    "http://walle.xiaohongshu.com/cstools/seller/x/dashboard"):
            with self.subTest(url=url):
                self.assertEqual(_scope_reason(replace(xhs_scope, page_url=url)),
                                 "SCOPE_ROUTE_UNVERIFIED")

    def test_shop_conversation_and_customer_candidates_cannot_disagree(self):
        cases = ((self.payload(ext={"shop_id": "OTHER_SHOP"}), "SHOP_ID_CONFLICT"),
                 (self.payload(bizConversationId="OTHER_CONVERSATION"), "CONVERSATION_ID_CONFLICT"),
                 (self.payload(ext={"security_conversation_id": "OTHER_CONVERSATION"}), "CONVERSATION_ID_CONFLICT"),
                 (self.payload(ext={"receiver_id": "OTHER_CUSTOMER"}), "CUSTOMER_ID_CONFLICT"),
                 (self.payload(ext={"biz_ext": json.dumps({"receiver_id": "OTHER_CUSTOMER"})}), "CUSTOMER_ID_CONFLICT"))
        for payload, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(self.observe(payload).reason, reason)
                self.assertEqual(self.observe(payload).status, "DIAGNOSTIC")
        consistent = self.payload(ext={"shop_id": self.scope.shop_id, "receiver_id": "PRIVATE_CUSTOMER",
            "biz_ext": json.dumps({"receiver_id": "PRIVATE_CUSTOMER"}), "security_conversation_id": "PRIVATE_CONVERSATION"})
        self.assertEqual(self.observe(consistent).status, "OBSERVATION_ONLY")
        self.assertFalse(self.observe(consistent).association_verified)

    def test_role_conflicts_are_diagnostics_and_empty_role_does_not_default_to_customer(self):
        for payload, reason in ((self.payload(senderRole="", isFromMe=False), "ROLE_UNVERIFIED"),
                                (self.payload(senderRole="not-a-proven-role"), "ROLE_UNVERIFIED"),
                                (self.payload(isFromMe=True), "ROLE_CONFLICT"),
                                (self.payload(ext={"sender_role": "seller"}), "ROLE_CONFLICT"),
                                (self.payload(isFromMe="false"), "DIRECTION_FLAG_UNVERIFIED")):
            with self.subTest(reason=reason):
                self.assertEqual(self.observe(payload).reason, reason)
                self.assertFalse(self.observe(payload).can_schedule)
        outbound = self.observe(self.payload(senderRole="agent", sender="PRIVATE_OTHER_OPERATOR", isFromMe=False,
            ext={"receiver_id": "PRIVATE_CUSTOMER"}))
        self.assertEqual(outbound.direction, "outbound")
        self.assertIsNone(outbound.automation)  # Another agent is not proof of a human.

    def test_automation_and_history_remain_unknown_for_missing_false_and_nonboolean_hints(self):
        for hint in ({}, {"isAutomatedSenderMessage": False, "isHistorySnapshot": False, "suppressAutoReply": False},
                     {"isAutomatedSenderMessage": "true", "isHistorySnapshot": 1, "suppressAutoReply": "false"}):
            with self.subTest(hint=hint):
                result = self.observe(self.payload(**hint))
                self.assertEqual(result.status, "OBSERVATION_ONLY")
                self.assertIsNone(result.automation)
                self.assertIsNone(result.history)
                self.assertFalse(result.can_schedule)

    def test_recovered_visibility_recall_and_explicit_system_role_are_suppressed(self):
        for changes, reason in (({"isRecalled": True}, "MESSAGE_RECALLED"),
                                ({"visible": False}, "MESSAGE_NOT_VISIBLE"),
                                ({"senderRole": "system"}, "SYSTEM_MESSAGE")):
            with self.subTest(changes=changes):
                result = self.observe(self.payload(**changes))
                self.assertEqual((result.status, result.reason), ("SUPPRESSED", reason))
                self.assertFalse(result.can_schedule)
        result = self.observe(self.payload(visible=True, isRecalled=False))
        self.assertIs(result.visible, True)
        self.assertIs(result.recalled, False)

    def test_unverified_true_hints_only_suppress_without_claiming_bot_or_history_facts(self):
        for key, reason in (("isAutomatedSenderMessage", "unverified_automation_hint"),
                            ("isHistorySnapshot", "unverified_history_hint"),
                            ("suppressAutoReply", "unverified_suppression_hint")):
            with self.subTest(key=key):
                result = self.observe(self.payload(**{key: True}))
                self.assertEqual((result.status, result.reason), ("SUPPRESSED", reason))
                self.assertIsNone(result.automation)
                self.assertIsNone(result.history)
                self.assertIn(("unverified_hint", "unverified_wire_hint:root." + key), result.field_sources)
                self.assertFalse(result.can_schedule)

    def test_invalid_oversize_or_unknown_format_has_fixed_diagnostics_and_never_raises_raw_errors(self):
        nested = {}
        for _ in range(20):
            nested = {"deep": nested}
        cases = ((None, "PAYLOAD_NOT_OBJECT"), ([], "PAYLOAD_NOT_OBJECT"), ("PRIVATE_INVALID_JSON", "PAYLOAD_INVALID"),
                 ('{"serverId":"PRIVATE_ONE","serverId":"PRIVATE_TWO"}', "PAYLOAD_INVALID"),
                 ({"bad": float("nan")}, "PAYLOAD_INVALID"), ({"bad": object()}, "PAYLOAD_INVALID"),
                 ("x" * (MAX_PAYLOAD_BYTES + 1), "PAYLOAD_OVERSIZE"), (nested, "PAYLOAD_OVERSIZE"),
                 ({"type": "Pigeon.Msg", "payload": self.payload(content="x" * (MAX_CONTENT_CHARS + 1))}, "PAYLOAD_OVERSIZE"),
                 ({"source": "PRIVATE_WRONG_SOURCE", "dataType": "text", "data": self.payload()}, "ENVELOPE_UNVERIFIED"),
                 ({"source": "ws_intercept", "dataType": "unknown", "data": self.payload()}, "ENVELOPE_UNVERIFIED"))
        for raw, reason in cases:
            with self.subTest(reason=reason):
                result = self.assert_diagnostic(raw, reason)
                self.assertNotIn("PRIVATE_", repr(result))
        direct = self.assert_diagnostic(self.payload(), "SOURCE_UNVERIFIED")
        self.assertEqual(direct.platform_message_id, self.payload()["serverId"])
        self.assert_diagnostic({"source": "ws_intercept", "dataType": "text", "data": json.dumps(self.payload())}, "SOURCE_UNVERIFIED")

    def test_each_raw_utf8_json_layer_is_bounded_before_padding_or_decode_hides_bytes(self):
        payload = self.payload(ext={"shop_id": self.scope.shop_id, "unused": "😀" * 40000})
        padded = " " * 130000 + json.dumps(payload, ensure_ascii=False)
        self.assertLess(len(padded), MAX_PAYLOAD_BYTES)
        self.assertGreater(len(padded.encode("utf-8")), MAX_PAYLOAD_BYTES)
        outer = " " * 130000 + json.dumps({"type": "Pigeon.Msg", "payload": payload}, ensure_ascii=False)
        self.assertLess(len(outer), MAX_PAYLOAD_BYTES)
        self.assertGreater(len(outer.encode("utf-8")), MAX_PAYLOAD_BYTES)
        for raw in (outer, {"type": "Pigeon.Msg", "payload": padded},
                    {"source": "ws_intercept", "dataType": "pigeon_msg", "data": padded}):
            with self.subTest(nested=type(raw) is dict):
                self.assert_diagnostic(raw, "PAYLOAD_OVERSIZE")
        self.assert_diagnostic("\ud800", "PAYLOAD_INVALID")
        self.assert_diagnostic({"type": "Pigeon.Msg", "payload": "\ud800"}, "PAYLOAD_INVALID")

    def test_frozen_local_observation_and_scope_repr_never_reveal_ids_text_or_credentials(self):
        raw = self.payload()
        result = self.observe(raw)
        raw["content"] = "MUTATED_AFTER_OBSERVATION"
        raw["ext"]["shop_id"] = "MUTATED_SHOP"
        self.assertEqual(result.source_text, "PRIVATE_CUSTOMER_BODY")
        self.assertEqual(result.shop_id, self.scope.shop_id)
        self.assertIsInstance(result.field_sources, tuple)
        with self.assertRaises(FrozenInstanceError):
            result.can_schedule = True
        with self.assertRaises(FrozenInstanceError):
            self.scope.identity_verified = False
        evidence = repr(result) + repr(self.scope)
        for secret in ("PRIVATE_", self.scope.session_id, result.platform_message_id, "https://", "MUTATED_"):
            self.assertNotIn(secret, evidence)
        self.assertFalse(result.can_schedule)
        self.assertFalse(result.association_verified)


if __name__ == "__main__":
    unittest.main()
