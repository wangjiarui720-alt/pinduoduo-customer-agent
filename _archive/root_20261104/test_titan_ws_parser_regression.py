import gzip
import json
import unittest
from unittest.mock import MagicMock, patch

from core.titan_ws_parser import decode_titan_frame, normalize_push, extract_message_metadata


def frame(payload):
    return b"prefix" + gzip.compress(b"protobuf-prefix" + json.dumps(payload, ensure_ascii=False).encode()) + b"trailer"


def message(uid="buyer", shop="shop", msg_id="m1", content="你好", msg_type=0):
    return {"message": {
        "from": {"uid": uid, "role": "user"},
        "to": {"uid": shop, "role": "mall_cs"},
        "msg_id": msg_id, "type": msg_type, "content": content,
    }}


class TitanRegressionTests(unittest.TestCase):
    def test_heartbeat_is_ignored(self):
        self.assertIsNone(decode_titan_frame(b"\0" * 16))

    def test_json_with_binary_protocol_trailer_is_decoded(self):
        """Real Titan frames may append non-UTF8 protobuf bytes after JSON."""
        payload = {
            "push_type": 2,
            "target_id": "user",
            "push_data": {"data": [message(msg_id="trailer", content="你好")]},
        }
        decoded = b"protobuf-prefix" + json.dumps(
            payload, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8") + b"\xe9\x90\x01"
        raw = b"frame-prefix" + gzip.compress(decoded) + b"frame-trailer"
        result = decode_titan_frame(raw)
        self.assertIsNotNone(result)
        self.assertEqual(result["push_data"]["data"][0]["message"]["content"], "你好")

    def test_invalid_decoded_payload_is_a_rejection_not_an_exception(self):
        accepted, rejected = normalize_push(None, "shop", "user")
        self.assertEqual(accepted, [])
        self.assertEqual(rejected, ["INVALID_PAYLOAD"])

    def test_timestamp_falls_back_to_ts_when_time_is_null(self):
        payload = {"push_type": 2, "target_id": "user", "push_data": {"data": [
            message(msg_id="timestamp", content="你好")
        ]}}
        msg = payload["push_data"]["data"][0]["message"]
        msg["time"] = None
        msg["ts"] = 1790000000
        accepted, rejected = normalize_push(payload, "shop", "user")
        self.assertEqual(rejected, [])
        self.assertEqual(accepted[0]["message"]["time"], 1790000000)
        metadata = extract_message_metadata(payload, "shop", "user")
        self.assertEqual(metadata[0]["timestamp"], 1790000000)

    def test_conversation_id_is_preserved_on_legacy_envelope(self):
        payload = {
            "push_type": 2,
            "target_id": "conversation-1",
            "push_data": {"data": [message(msg_id="conversation-msg")]},
        }
        accepted, rejected = normalize_push(payload, "shop", "conversation-1")
        self.assertEqual(rejected, [])
        self.assertEqual(accepted[0]["message"]["conversation_id"], "conversation-1")

    def test_identity_mismatch_never_enters_inbox(self):
        payload = {"push_type": 2, "target_id": "other-user", "push_data": {"data": [message()]}}
        decoded = decode_titan_frame(frame(payload))
        accepted, rejected = normalize_push(decoded, "shop", "expected-user")
        self.assertEqual(accepted, [])
        self.assertEqual(rejected, ["TARGET_MISMATCH"])

    def test_batch_preserves_only_supported_buyer_text(self):
        payload = {"push_type": 2, "target_id": "user", "push_data": {"data": [
            message(msg_id="m1"),
            message(msg_id="m2", msg_type=1, content="image"),
            {"message": {"from": {"uid": "shop", "role": "mall_cs"}, "to": {"uid": "shop", "role": "mall_cs"}, "msg_id": "m3", "type": 0, "content": "reply"}},
        ]}}
        accepted, rejected = normalize_push(decode_titan_frame(frame(payload)), "shop", "user")
        self.assertEqual([item["message"]["msg_id"] for item in accepted], ["m1"])
        self.assertEqual(rejected, ["UNSUPPORTED_CONTENT", "NON_BUYER"])

    def test_unsupported_content_is_retained_as_metadata(self):
        payload = {"push_type": 2, "target_id": "user", "push_data": {"data": [
            message(msg_id="img", msg_type=1, content={"url": "private"}),
        ]}}
        events = extract_message_metadata(decode_titan_frame(frame(payload)), "shop", "user")
        self.assertEqual(len(events), 1)
        self.assertFalse(events[0]["supported"])
        self.assertEqual(events[0]["content"], "UNSUPPORTED_CONTENT")
        self.assertEqual(events[0]["raw_type"], 1)
        self.assertEqual(events[0]["display_payload"], {"url": "private"})

    def test_empty_content_falls_back_to_info_for_workspace(self):
        payload = {"push_type": 2, "target_id": "user", "push_data": {"data": [{
            "message": {
                "from": {"uid": "buyer", "role": "user"},
                "to": {"uid": "shop", "role": "mall_cs"},
                "msg_id": "card-empty", "type": 41, "content": "",
                "info": {"data": {"goods_name": "春季外套", "goods_price": 2690}},
            },
        }]}}
        events = extract_message_metadata(payload, "shop", "user")
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["content"], "UNSUPPORTED_CONTENT")
        self.assertEqual(events[0]["display_payload"]["data"]["goods_name"], "春季外套")

    def test_structured_type_zero_subtypes_are_not_marked_as_text(self):
        # Titan reserves type=0 for more than plain text.  Sub-types 0/1
        # must remain visible as unsupported metadata instead of being
        # silently omitted before the Inbox persistence layer.
        payload = {"push_type": 2, "target_id": "user", "push_data": {"data": [{
            "message": {
                "from": {"uid": "buyer", "role": "user"},
                "to": {"uid": "shop", "role": "mall_cs"},
                "msg_id": "card", "type": 0, "sub_type": 1,
                "content": "{\"goods_id\":\"\"}",
            },
        }]}}
        events = extract_message_metadata(payload, "shop", "user")
        self.assertEqual(len(events), 1)
        self.assertFalse(events[0]["supported"])
        self.assertEqual(events[0]["content"], "UNSUPPORTED_CONTENT")

    def test_lossy_decoded_text_never_enters_reply_path(self):
        payload = {"push_type": 2, "target_id": "user", "push_data": {"data": [
            message(msg_id="damaged", content="����商品信息"),
        ]}}
        decoded = decode_titan_frame(frame(payload))
        accepted, rejected = normalize_push(decoded, "shop", "user")
        self.assertEqual(accepted, [])
        self.assertEqual(rejected, ["UNSUPPORTED_CONTENT"])
        events = extract_message_metadata(decoded, "shop", "user")
        self.assertEqual(events[0]["content"], "UNSUPPORTED_CONTENT")
        self.assertFalse(events[0]["supported"])
        self.assertEqual(events[0]["degraded_reason"], "INVALID_UTF8_REPLACEMENT")

    def test_unsupported_titan_event_is_persisted_without_reply_path(self):
        from Channel.pinduoduo.core.pdd_message_handler import MessageHandlerMixin

        handler = MessageHandlerMixin()
        handler.logger = MagicMock()
        with patch("core.message_ingress.persist_message_event", return_value=(None, True)) as persist:
            handler._persist_unsupported_titan_events([
                {
                    "supported": False,
                    "shop_id": "shop",
                    "buyer_id": "buyer",
                    "conversation_id": "conv",
                    "message_id": "structured-1",
                    "timestamp": 1790000000000,
                    "raw_type": 41,
                    "degraded_reason": None,
                }
            ], "shop", "user", "shop-name")

        event = persist.call_args.args[0]
        self.assertEqual(event.source, "websocket_structured")
        self.assertEqual(event.content, "UNSUPPORTED_CONTENT")
        self.assertEqual(event.message_id, "structured-1")

    def test_unsupported_display_payload_is_retained_for_workspace(self):
        from Channel.pinduoduo.core.pdd_message_handler import MessageHandlerMixin

        handler = MessageHandlerMixin()
        handler.logger = MagicMock()
        with patch("core.message_ingress.persist_message_event", return_value=(None, True)) as persist:
            handler._persist_unsupported_titan_events([{
                "supported": False,
                "buyer_id": "buyer",
                "conversation_id": "conv",
                "message_id": "image-1",
                "timestamp": 1790000000000,
                "raw_type": 1,
                "display_payload": {"url": "https://img.example/a.jpg"},
            }], "shop", "user", "shop-name")

        event = persist.call_args.args[0]
        self.assertIn("https://img.example/a.jpg", event.content)
        self.assertNotEqual(event.content, "UNSUPPORTED_CONTENT")


if __name__ == "__main__":
    unittest.main()
