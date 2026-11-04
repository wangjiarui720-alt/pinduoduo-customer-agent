import unittest
from unittest.mock import patch

from core.message_reconciliation import MessageReconciliationWorker, ReconciliationItem


class _InboxStub:
    def __init__(self):
        self.keys = set()

    def upsert_inbound(self, **kwargs):
        key = (kwargs["shop_id"], kwargs["platform_message_id"])
        created = key not in self.keys
        self.keys.add(key)
        return object(), created


class _SyncSource:
    def __init__(self, payload):
        self.payload = payload

    def sync_messages(self, shop_id):
        return self.payload


class MessageReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.inbox = _InboxStub()
        self.module = "core.message_ingress.message_inbox_service"

    def test_recovers_new_and_skips_duplicate_and_missing_id(self):
        items = [
            ReconciliationItem("shop-1", "buyer-1", "c-1", "m-1", "hello"),
            ReconciliationItem("shop-1", "buyer-1", "c-1", "m-1", "duplicate"),
            ReconciliationItem("shop-1", "buyer-1", "c-1", "", "missing id"),
        ]
        worker = MessageReconciliationWorker(scanner=lambda window: items)
        with patch(self.module, self.inbox):
            result = worker.reconcile_shop({"shop_id": "shop-1", "user_id": "u-1"})
        self.assertEqual(result.scanned, 3)
        self.assertEqual(result.recovered, 1)
        self.assertEqual(result.skipped, 2)
        self.assertEqual(result.failed, 0)

    def test_scanner_failure_is_reported_without_raise(self):
        def scanner(_window):
            raise RuntimeError("platform unavailable")

        worker = MessageReconciliationWorker(scanner=scanner)
        with patch(self.module, self.inbox):
            result = worker.reconcile_shop({"shop_id": "shop-2"})
        self.assertEqual(result.failed, 1)
        self.assertIn("platform unavailable", result.reason)

    def test_no_scanner_is_safe_skip(self):
        result = MessageReconciliationWorker().reconcile_shop({"shop_id": "shop-3"})
        self.assertEqual(result.scanned, 0)
        self.assertEqual(result.reason, "scanner_not_configured")

    def test_sync_result_is_explicitly_ingested_and_deduplicated(self):
        source = _SyncSource({
            "state": "YES",
            "items": [{
                "shop_id": "shop-4",
                "buyer_id": "buyer-4",
                "conversation_id": "conversation-4",
                "message_id": "sync-1",
                "content": "补偿消息",
                "timestamp": 1790000000000,
            }],
        })
        worker = MessageReconciliationWorker(source=source)
        with patch(self.module, self.inbox):
            first = worker.reconcile_sync_shop({"shop_id": "shop-4"})
            second = worker.reconcile_sync_shop({"shop_id": "shop-4"})
        self.assertEqual((first.scanned, first.recovered, first.skipped), (1, 1, 0))
        self.assertEqual((second.scanned, second.recovered, second.skipped), (1, 0, 1))

    def test_sync_unknown_does_not_write_to_inbox(self):
        source = _SyncSource({"state": "UNKNOWN", "reason": "UNVERIFIED_SCHEMA"})
        worker = MessageReconciliationWorker(source=source)
        with patch(self.module, self.inbox) as inbox:
            result = worker.reconcile_sync_shop({"shop_id": "shop-5"})
        self.assertEqual(result.platform_state, "UNKNOWN")
        self.assertEqual(result.reason, "UNVERIFIED_SCHEMA")
        self.assertEqual(self.inbox.keys, set())

    def test_scanner_rejects_explicit_other_shop_and_keeps_later_items(self):
        items = [
            ReconciliationItem("other", "buyer", "conversation", "foreign", "x"),
            {"shop_id": "other", "buyer_id": "buyer", "message_id": "foreign-map"},
            {"shop_id": [], "buyer_id": "buyer", "message_id": "invalid"},
            {"shop_id": True, "buyer_id": "buyer", "message_id": "boolean"},
            ReconciliationItem(b"shop-1", "buyer", "conversation", "bytes", "x"),
            {"shop_id": 0, "buyer_id": "buyer", "message_id": "zero"},
            {"buyer_id": "buyer", "message_id": "implicit"},
            ReconciliationItem("", "buyer", "conversation", "blank", "x"),
            ReconciliationItem("shop-1", "buyer", "conversation", "own", "x"),
        ]
        with patch(self.module, self.inbox):
            result = MessageReconciliationWorker(scanner=lambda _: items).reconcile_shop({"shop_id": "shop-1"})
        self.assertEqual((result.scanned, result.failed, result.recovered), (9, 6, 3))
        self.assertEqual(self.inbox.keys, {("shop-1", "implicit"), ("shop-1", "blank"), ("shop-1", "own")})

    def test_sync_rejects_foreign_shop_and_keeps_missing_shop_compatible(self):
        source = _SyncSource({"state": "YES", "items": [
            {"shop_id": "other", "buyer_id": "buyer", "message_id": "foreign"},
            {"buyer_id": "buyer", "message_id": "implicit"},
            {"shop_id": "shop-4", "buyer_id": "buyer", "message_id": "own"},
        ]})
        with patch(self.module, self.inbox):
            result = MessageReconciliationWorker(source=source).reconcile_sync_shop({"shop_id": "shop-4"})
        self.assertEqual((result.scanned, result.failed, result.recovered), (3, 1, 2))
        self.assertEqual(self.inbox.keys, {("shop-4", "implicit"), ("shop-4", "own")})


if __name__ == "__main__":
    unittest.main()
