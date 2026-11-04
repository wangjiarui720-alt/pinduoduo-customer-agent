import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from database.models import Base, Channel, Shop, Account
from core.reception_pdd_login import (
    complete_pdd_native_login, merchant_root_cookies, PddNativeLoginError,
    USER_INFO_URL, SHOP_INFO_URL, _default_requester,
)


SID = "a" * 32
URL = "https://mms.pinduoduo.com/chat-merchant/index.html"


def cookies():
    return [{"name": "PASS_ID", "value": "private-test-pass", "domain": ".pinduoduo.com", "path": "/"},
            {"name": "fingerprint", "value": "merchant-fingerprint", "domain": "mms.pinduoduo.com", "path": "/"},
            {"name": "OTHER_SECRET", "value": "foreign-private", "domain": ".other.example", "path": "/"}]


class NativePddLoginTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.addCleanup(self.engine.dispose)
        self.user = {"success": True, "result": {"id": 101, "username": "official-operator", "mall_id": 202}}
        self.shop = {"success": True, "result": {"mallId": "202", "mallName": "官方店铺", "mallLogo": "https://img.example/logo.png"}}
        self.calls = []
        def request(url, **kwargs):
            self.calls.append((url, kwargs))
            return self.user if url == USER_INFO_URL else self.shop
        self.request = request

    def complete(self, **changes):
        params = dict(session_id=SID, current_url=URL, scan_authorized=True,
                      requester=self.request, session_factory=self.sessions)
        params.update(changes)
        return complete_pdd_native_login(cookies(), **params)

    def account_rows(self):
        with self.sessions() as session:
            return session.scalars(select(Account)).all()

    def test_scan_verifies_both_official_apis_and_syncs_original_schema_with_switches_off(self):
        result = self.complete()
        self.assertTrue(result["success"])
        self.assertEqual((result["shop_id"], result["user_id"]), ("202", "101"))
        self.assertEqual(result["legacy_account"], {"channel_name": "pinduoduo", "shop_id": "202",
            "user_id": "101", "username": "official-operator"})
        self.assertEqual([call[0] for call in self.calls], [USER_INFO_URL, SHOP_INFO_URL])
        self.assertEqual(self.calls[0][1]["data"], "")
        self.assertEqual(self.calls[1][1]["json_data"], {})
        rows = self.account_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].user_id, "101")
        self.assertEqual(rows[0].username, "official-operator")
        self.assertEqual(rows[0].password, "")
        self.assertEqual(rows[0].status, 3)
        self.assertFalse(rows[0].auto_reply_enabled)
        self.assertFalse(rows[0].ai_enabled)
        self.assertEqual(json.loads(rows[0].cookies), {"PASS_ID": "private-test-pass", "fingerprint": "merchant-fingerprint"})

    def test_public_result_contains_no_cookie_password_or_session_value(self):
        result = self.complete()
        text = json.dumps(result)
        for private in ("private-test-pass", "foreign-private", "PASS_ID", "cookies", "password"):
            self.assertNotIn(private, text)

    def test_authorization_must_be_explicit_true(self):
        for value in (False, 1, "true", None):
            result = self.complete(scan_authorized=value)
            self.assertEqual(result["reason"], "PDD_SCAN_AUTHORIZATION_REQUIRED")
        self.assertEqual(self.calls, [])
        self.assertEqual(self.account_rows(), [])

    def test_untrusted_or_login_routes_never_send_credential_request(self):
        for value in ("http://mms.pinduoduo.com/home", "https://mms.pinduoduo.com.evil.example/home",
                      "https://mms.pinduoduo.com:8443/home", "https://a:b@mms.pinduoduo.com/home",
                      "https://mms.pinduoduo.com/login/", "https://mms.pinduoduo.com/goods/list"):
            self.assertFalse(self.complete(current_url=value)["success"])
        self.assertEqual(self.calls, [])

    def test_known_home_routes_remain_eligible_for_explicit_scan_verification(self):
        self.assertTrue(self.complete(current_url="https://mms.pinduoduo.com/home/")["success"])
        self.assertTrue(self.complete(current_url="https://mms.pinduoduo.com/home/index.html")["success"])

    def test_weak_cookie_alone_never_proves_authentication(self):
        result = complete_pdd_native_login([{"name": "fingerprint", "value": "value", "domain": "mms.pinduoduo.com", "path": "/"}],
            session_id=SID, current_url=URL, scan_authorized=True, requester=self.request, session_factory=self.sessions)
        self.assertEqual(result["reason"], "PDD_AUTH_COOKIE_MISSING")
        self.assertEqual(self.calls, [])

    def test_dual_official_shop_mismatch_prevents_any_db_write(self):
        self.shop["result"]["mallId"] = "different-official-shop"
        self.assertEqual(self.complete()["reason"], "PDD_OFFICIAL_SHOP_MISMATCH")
        self.assertEqual(self.account_rows(), [])
        with self.sessions() as session:
            self.assertEqual(session.scalars(select(Shop)).all(), [])

    def test_failed_or_weak_success_schema_never_becomes_verified(self):
        for value in (False, 1, "true", None):
            self.user["success"] = value
            self.assertFalse(self.complete()["success"])
        self.assertEqual(self.account_rows(), [])

    def test_missing_or_placeholder_identity_is_rejected(self):
        for field, value in (("id", None), ("id", True), ("id", "unknown"), ("username", ""), ("mall_id", 0)):
            saved = self.user["result"][field]
            self.user["result"][field] = value
            self.assertFalse(self.complete()["success"])
            self.user["result"][field] = saved
        self.assertEqual(self.account_rows(), [])

    def test_expected_existing_binding_cannot_be_replaced_by_another_scan(self):
        self.assertEqual(self.complete(expected_shop_id="other")["reason"], "PDD_EXISTING_BINDING_MISMATCH")
        self.assertEqual(self.complete(expected_user_id="other")["reason"], "PDD_EXISTING_BINDING_MISMATCH")
        self.assertEqual(self.account_rows(), [])

    def test_cancellation_before_requests_and_between_requests_has_no_db_write(self):
        self.assertEqual(self.complete(is_current=lambda: False)["reason"], "PDD_LOGIN_CONTEXT_CHANGED")
        self.assertEqual(self.calls, [])
        counter = iter([True, False])
        self.assertEqual(self.complete(is_current=lambda: next(counter))["reason"], "PDD_LOGIN_CONTEXT_CHANGED")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.account_rows(), [])

    def test_cancellation_inside_transaction_rolls_back_new_shop_and_account(self):
        counter = iter([True, True, True, False])
        self.assertEqual(self.complete(is_current=lambda: next(counter))["reason"], "PDD_LOGIN_CONTEXT_CHANGED")
        self.assertEqual(self.account_rows(), [])
        with self.sessions() as session:
            self.assertEqual(session.scalars(select(Channel)).all(), [])
            self.assertEqual(session.scalars(select(Shop)).all(), [])

    def test_same_official_account_is_updated_by_id_and_never_duplicated_by_rename(self):
        self.assertTrue(self.complete()["success"])
        self.user["result"]["username"] = "official-renamed-operator"
        self.shop["result"]["mallName"] = "官方新店名"
        self.assertTrue(self.complete()["success"])
        rows = self.account_rows()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0].username, "official-renamed-operator")

    def test_equal_display_names_do_not_bind_different_official_users(self):
        self.assertTrue(self.complete()["success"])
        self.user["result"]["id"] = 303
        result = self.complete()
        self.assertEqual(result["user_id"], "303")
        self.assertEqual({row.user_id for row in self.account_rows()}, {"101", "303"})

    def test_ambiguous_existing_database_account_is_not_overwritten(self):
        self.assertTrue(self.complete()["success"])
        with self.sessions() as session, session.begin():
            row = session.scalar(select(Account))
            session.add(Account(shop_id=row.shop_id, user_id=row.user_id, username="duplicate", password="", cookies="old"))
        self.assertEqual(self.complete()["reason"], "PDD_DATABASE_IDENTITY_AMBIGUOUS")
        self.assertEqual(len(self.account_rows()), 2)

    def test_request_exception_does_not_export_private_exception_body(self):
        def request(*args, **kwargs):
            raise RuntimeError("private-test-pass Cookie: PASS_ID secret")
        result = self.complete(requester=request)
        self.assertEqual(result, {"success": False, "reason": "PDD_LOGIN_VERIFICATION_FAILED"})
        self.assertEqual(self.account_rows(), [])


class CookieScopeTests(unittest.TestCase):
    def test_header_only_mapping_is_rejected_without_origin_proof(self):
        with self.assertRaises(PddNativeLoginError):
            merchant_root_cookies({"PASS_ID": "value"})

    def test_foreign_and_narrow_path_cookies_cannot_cross_into_identity_requests(self):
        values = cookies() + [{"name": "chat_only", "value": "value", "domain": "mms.pinduoduo.com", "path": "/chat-merchant"}]
        result = merchant_root_cookies(values)
        self.assertNotIn("OTHER_SECRET", result)
        self.assertNotIn("chat_only", result)

    def test_expired_strong_cookie_is_rejected(self):
        values = [dict(cookies()[0], expires=50)]
        with self.assertRaisesRegex(PddNativeLoginError, "AUTH_COOKIE_MISSING"):
            merchant_root_cookies(values, now=100)

    def test_conflicting_same_name_cookie_is_rejected(self):
        values = cookies() + [dict(cookies()[0], domain="mms.pinduoduo.com", value="other-account")]
        with self.assertRaisesRegex(PddNativeLoginError, "AMBIGUOUS"):
            merchant_root_cookies(values)

    def test_header_injection_and_invalid_name_are_rejected(self):
        for changes in ({"name": "invalid:name"}, {"value": "secret\r\nInjected: value"}, {"expires": True}):
            with self.assertRaises(PddNativeLoginError):
                merchant_root_cookies([dict(cookies()[0], **changes)])

    def test_default_transport_is_normal_https_without_redirect_or_login_retry(self):
        response = SimpleNamespace(status_code=200, json=lambda: {"success": True, "result": {}})
        with patch("requests.post", return_value=response) as post:
            _default_requester(USER_INFO_URL, cookies={"PASS_ID": "private-test-pass"}, data="")
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
        self.assertEqual(post.call_args.kwargs["timeout"], (5, 10))
        self.assertEqual(post.call_count, 1)


if __name__ == "__main__":
    unittest.main()
