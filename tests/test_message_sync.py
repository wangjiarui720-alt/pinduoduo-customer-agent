import unittest
from unittest.mock import patch

from Channel.pinduoduo.utils.API.message_sync import MessageSyncClient, parse_sync_response


class MessageSyncParserTests(unittest.TestCase):
    def test_nested_message_is_normalized_and_deduplicated(self):
        message = {
            "message": {
                "msg_id": "m-1",
                "from": {"uid": "buyer-1"},
                "conversation_id": "conversation-1",
                "content": "你好",
            }
        }
        result = parse_sync_response(
            {"result": {"messages": [message, message]}}, "shop-1"
        )
        self.assertEqual(result["state"], "YES")
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["items"][0]["buyer_id"], "buyer-1")

    def test_explicit_empty_list_is_no(self):
        result = parse_sync_response({"result": {"messages": []}}, "shop-1")
        self.assertEqual(result["state"], "NO")
        self.assertEqual(result["items"], [])
        self.assertEqual(result["count"], 0)

    def test_unknown_schema_is_not_no(self):
        result = parse_sync_response({"success": True}, "shop-1")
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertIsNone(result["items"])
        self.assertIsNone(result["count"])

    def test_missing_identity_is_not_admitted(self):
        result = parse_sync_response(
            {"result": {"messages": [{"content": "没有可验证 ID"}]}}, "shop-1"
        )
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertIsNone(result["items"])

    def test_explicit_error_is_failed(self):
        result = parse_sync_response({"error_code": 43001}, "shop-1")
        self.assertEqual(result["state"], "FAILED")

    def test_nested_error_is_failed(self):
        result = parse_sync_response({"result": {"error_code": 43001}}, "shop-1")
        self.assertEqual(result["state"], "FAILED")


class MessageSyncClientTests(unittest.TestCase):
    def test_uses_documented_payload_and_does_not_put_cookie_in_headers(self):
        client = MessageSyncClient(shop_id="shop-1", max_retries=0)
        with patch.object(client, "post", return_value={"result": {"messages": []}}) as post:
            result = client.sync_message(last_msg_id="last-7")

        self.assertEqual(result["state"], "NO")
        url = post.call_args.args[0]
        kwargs = post.call_args.kwargs
        self.assertEqual(url, "https://mms.pinduoduo.com/plateau/sync/message")
        self.assertEqual(kwargs["json_data"]["data"]["cmd"], "sync_message")
        self.assertEqual(kwargs["json_data"]["data"]["last_msg_id"], "last-7")
        self.assertEqual(kwargs["json_data"]["client"], "WEB")
        self.assertNotIn("Cookie", kwargs["headers"])


if __name__ == "__main__":
    unittest.main()
