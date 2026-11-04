import unittest
from unittest.mock import patch

from core.message_source import WebSocketSource, ReconciliationSource
from core.message_ingress import persist_message_event


class MessageSourceTests(unittest.TestCase):
    def test_sources_map_to_same_identity(self):
        fields = dict(shop_id="s", buyer_id="b", message_id="m", content="hello", timestamp=1790000000000, sender="buyer")
        ws = WebSocketSource().to_event(**fields)
        scan = ReconciliationSource().to_event(**fields)
        self.assertEqual((ws.shop_id, ws.message_id), (scan.shop_id, scan.message_id))
        self.assertEqual(ws.conversation_id, "s:b")
        self.assertEqual(ws.source, "websocket")
        self.assertEqual(scan.source, "reconcile_scan")
        self.assertIsNotNone(ws.timestamp)

    def test_ingress_rejects_missing_identity_and_nonbuyer(self):
        event = WebSocketSource().to_event(shop_id="s", buyer_id="b", content="hi", sender="buyer")
        with self.assertRaises(ValueError):
            persist_message_event(event)
        event = WebSocketSource().to_event(shop_id="s", buyer_id="b", message_id="m", sender="merchant")
        with self.assertRaises(ValueError):
            persist_message_event(event)

    def test_ingress_forwards_to_inbox(self):
        event = WebSocketSource().to_event(shop_id="s", buyer_id="b", message_id="m", content="hi", sender="buyer")
        with patch("core.message_ingress.message_inbox_service") as service:
            persist_message_event(event)
        self.assertEqual(service.upsert_inbound.call_args.kwargs["platform_message_id"], "m")
        self.assertEqual(service.upsert_inbound.call_args.kwargs["source"], "websocket")


if __name__ == "__main__":
    unittest.main()
