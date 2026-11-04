import unittest
from unittest.mock import Mock, patch

from Channel.pinduoduo.utils.API.send_message import SendMessage


class PddSendTicketTests(unittest.TestCase):
    def setUp(self):
        # No constructor/account lookup: credentials and HTTP are injected.
        self.sender = SendMessage.__new__(SendMessage)
        self.sender.shop_id = "synthetic-shop"
        self.sender.user_id = "synthetic-operator"
        self.sender.account_name = "synthetic-official-account"
        self.sender.cookies = {"synthetic-cookie": "synthetic-only"}
        self.sender.default_headers = {"Content-Type": "application/json"}
        self.sender.generate_request_id = Mock(return_value=123)
        self.sender.post = Mock(side_effect=AssertionError("retry wrapper forbidden"))
        self.sender._execute_with_retry = Mock(side_effect=AssertionError("retry loop forbidden"))
        self.sender._relogin_and_update_cookies = Mock(side_effect=AssertionError("relogin forbidden"))
        self.sender.logger = Mock()
        self.raw = {"success": True, "result": {"response": "send_message",
                    "result": "ok", "request_id": 123, "msg_id": "official-outbound"}}

    def test_one_normal_submission_retains_exact_request_and_raw_response(self):
        response = Mock(status_code=200)
        response.json.return_value = self.raw
        with patch("Channel.pinduoduo.utils.API.send_message.requests.post", return_value=response) as post:
            ticket = self.sender.send_text_ticket("synthetic-buyer", "synthetic-text")
        self.assertEqual(ticket, {"request_id": 123, "raw": self.raw,
            "operator_name": "synthetic-official-account", "shop_id": "synthetic-shop",
            "user_id": "synthetic-operator", "buyer_id": "synthetic-buyer"})
        post.assert_called_once()
        args = post.call_args.kwargs
        self.assertFalse(args["allow_redirects"])
        self.assertEqual(args["timeout"], (2.0, 5.0))
        self.assertIs(args["cookies"], self.sender.cookies)
        self.assertEqual(args["json"]["data"], {"cmd": "send_message", "request_id": 123,
            "message": {"to": {"role": "user", "uid": "synthetic-buyer"},
                "from": {"role": "mall_cs"}, "content": "synthetic-text", "msg_id": None,
                "type": 0, "is_aut": 0, "manual_reply": 1}})
        self.sender.post.assert_not_called()
        self.sender._execute_with_retry.assert_not_called()
        self.sender._relogin_and_update_cookies.assert_not_called()
        self.sender.logger.assert_not_called()
        self.assertEqual(self.sender.logger.method_calls, [])

    def test_timeout_is_unknown_and_never_retried_or_refreshed(self):
        with patch("Channel.pinduoduo.utils.API.send_message.requests.post", side_effect=TimeoutError) as post:
            ticket = self.sender.send_text_ticket("synthetic-buyer", "synthetic-text")
        self.assertIsNone(ticket["raw"])
        post.assert_called_once()
        self.sender._execute_with_retry.assert_not_called()
        self.sender._relogin_and_update_cookies.assert_not_called()

    def test_redirect_and_non_success_http_are_not_followed_or_parsed(self):
        for status in (302, 401, 429, 503):
            response = Mock(status_code=status)
            with self.subTest(status=status), patch(
                    "Channel.pinduoduo.utils.API.send_message.requests.post", return_value=response) as post:
                self.assertIsNone(self.sender.send_text_ticket("synthetic-buyer", "synthetic-text")["raw"])
                post.assert_called_once()
                self.assertIs(post.call_args.kwargs["allow_redirects"], False)
                response.json.assert_not_called()

    def test_bad_json_has_no_retry_and_no_body_log(self):
        response = Mock(status_code=200)
        response.json.side_effect = ValueError("synthetic-private-response")
        with patch("Channel.pinduoduo.utils.API.send_message.requests.post", return_value=response) as post:
            ticket = self.sender.send_text_ticket("synthetic-buyer", "synthetic-text")
        self.assertIsNone(ticket["raw"])
        post.assert_called_once()
        self.assertEqual(self.sender.logger.method_calls, [])

    def test_business_auth_or_risk_errors_are_returned_without_bypass(self):
        for code in (43001, 10002, 40013):
            raw = {"success": False, "error_code": code}
            response = Mock(status_code=200)
            response.json.return_value = raw
            with self.subTest(code=code), patch(
                    "Channel.pinduoduo.utils.API.send_message.requests.post", return_value=response) as post:
                self.assertIs(self.sender.send_text_ticket("synthetic-buyer", "synthetic-text")["raw"], raw)
                post.assert_called_once()
        self.sender._relogin_and_update_cookies.assert_not_called()

    def test_missing_credentials_or_verified_account_name_cannot_submit(self):
        for cookies, name in (({}, "synthetic-account"), ({"synthetic": "only"}, "未知账号"),
                              ({"synthetic": "only"}, "")):
            self.sender.cookies, self.sender.account_name = cookies, name
            with patch("Channel.pinduoduo.utils.API.send_message.requests.post") as post:
                self.assertIsNone(self.sender.send_text_ticket("synthetic-buyer", "synthetic-text")["raw"])
                post.assert_not_called()

    def test_final_permission_check_can_prove_not_submitted(self):
        with patch("Channel.pinduoduo.utils.API.send_message.requests.post") as post:
            ticket = self.sender.send_text_ticket("synthetic-buyer", "synthetic-text", is_current=lambda: False)
        self.assertIs(ticket["not_submitted"], True)
        post.assert_not_called()

    def test_legacy_send_text_keeps_its_original_contract(self):
        self.sender.post = Mock(return_value=self.raw)
        with patch("Channel.pinduoduo.utils.API.send_message.requests.post") as post:
            self.assertIs(self.sender.send_text("synthetic-buyer", "synthetic-text"), self.raw)
        self.sender.post.assert_called_once()
        post.assert_not_called()


if __name__ == "__main__":
    unittest.main()
