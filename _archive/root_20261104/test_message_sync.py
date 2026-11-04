import unittest
from unittest.mock import patch

from Channel.pinduoduo.utils.API.message_sync import (
    MessageSyncClient,
    parse_sync_response,
)


class MessageSyncParserTests(unittest.TestCase):
    def test_explicit_nested_message_is_normalized_and_deduplicated(self):
        message = {
            "message": {
                "msg_id": "m-1",
                "from": {"uid": "buyer-1"},
                "conversation_id": "conversation-1",
                "content": "你好",
                "ts": 1700000000,
            }
        }
        result = parse_sync_response(
            {"result": {"messages": [message, message]}},
            "shop-1",
        )

        self.assertEqual(result["state"], "YES")
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["items"][0]["message_id"], "m-1")
        self.assertEqual(result["items"][0]["buyer_id"], "buyer-1")
        self.assertEqual(result["items"][0]["shop_id"], "shop-1")

    def test_explicit_empty_message_list_is_no(self):
        result = parse_sync_response({"result": {"messages": []}}, "shop-1")

        self.assertEqual(result, {
            "state": "NO",
            "items": [],
            "count": 0,
            "reason": "SYNC_EMPTY",
        })

    def test_unverified_schema_does_not_become_no(self):
        result = parse_sync_response({"success": True}, "shop-1")

        self.assertEqual(result["state"], "UNKNOWN")
        self.assertIsNone(result["items"])
        self.assertIsNone(result["count"])
        self.assertEqual(result["reason"], "UNVERIFIED_SCHEMA")

    def test_invalid_response_and_explicit_error_are_failed_states(self):
        invalid = parse_sync_response(None, "shop-1")
        self.assertEqual(invalid["state"], "UNKNOWN")
        self.assertEqual(invalid["reason"], "INVALID_RESPONSE")

        failed = parse_sync_response({"error_code": 43001}, "shop-1")
        self.assertEqual(failed["state"], "FAILED")
        self.assertEqual(failed["reason"], "ERROR_43001")

    def test_item_without_message_or_buyer_id_is_not_admitted(self):
        result = parse_sync_response(
            {"result": {"messages": [{"content": "没有可验证 ID"}]}},
            "shop-1",
        )

        # A non-empty list with an unverified item schema is not safe to call
        # empty: a platform field-name change must not hide a real message.
        self.assertEqual(result["state"], "UNKNOWN")
        self.assertIsNone(result["items"])

    def test_nested_error_code_is_failed(self):
        result = parse_sync_response({"result": {"error_code": 43001}}, "shop-1")
        self.assertEqual(result["state"], "FAILED")


class MessageSyncClientTests(unittest.TestCase):
    def test_sync_message_uses_documented_read_only_payload(self):
        client = MessageSyncClient(shop_id="shop-1", max_retries=0)
        with patch.object(client, "post", return_value={"result": {"messages": []}}) as post:
            result = client.sync_message(last_msg_id="last-7")

        self.assertEqual(result["state"], "NO")
        post.assert_called_once()
        url, = post.call_args.args
        kwargs = post.call_args.kwargs
        self.assertEqual(url, "https://mms.pinduoduo.com/plateau/sync/message")
        self.assertEqual(kwargs["json_data"]["data"]["cmd"], "sync_message")
        self.assertEqual(kwargs["json_data"]["data"]["last_msg_id"], "last-7")
        self.assertEqual(kwargs["json_data"]["client"], "WEB")
        self.assertNotIn("Cookie", kwargs["headers"])


if __name__ == "__main__":
    unittest.main()
