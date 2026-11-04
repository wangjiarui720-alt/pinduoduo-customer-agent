import unittest
from unittest.mock import patch

from core.platform_message_source import (
    FactState,
    PddSyncMessageSource,
    PlatformMessageSource,
    ReadOnlyObservationSource,
)
from core.message_reconciliation import MessageReconciliationWorker


class PlatformMessageSourceTests(unittest.TestCase):
    def test_unavailable_never_becomes_zero(self):
        source = PlatformMessageSource()
        result = source.get_unanswered_count("shop")
        self.assertEqual(result["state"], FactState.UNKNOWN.value)
        self.assertIsNone(result["count"])

    def test_worker_marks_platform_unknown_without_scanning(self):
        result = MessageReconciliationWorker(source=PlatformMessageSource()).reconcile_shop({"shop_id": "shop"})
        self.assertEqual(result.reason, "UNAVAILABLE")
        self.assertEqual(result.scanned, 0)

    def test_worker_does_not_treat_failed_source_as_empty(self):
        class FailedSource(PlatformMessageSource):
            def list_unanswered_conversations(self, shop_id):
                return {"state": "FAILED", "items": None, "reason": "TIMEOUT"}

        result = MessageReconciliationWorker(source=FailedSource()).reconcile_shop({"shop_id": "shop"})
        self.assertEqual(result.failed, 1)
        self.assertEqual(result.scanned, 0)
        self.assertEqual(result.reason, "TIMEOUT")

    def test_worker_rejects_missing_source_state(self):
        class InvalidSource(PlatformMessageSource):
            def list_unanswered_conversations(self, shop_id):
                return {"items": []}

        result = MessageReconciliationWorker(source=InvalidSource()).reconcile_shop({"shop_id": "shop"})
        self.assertEqual(result.failed, 0)
        self.assertEqual(result.reason, "UNKNOWN")
        self.assertEqual(result.scanned, 0)

    def test_worker_normalizes_empty_unknown_reason(self):
        class EmptyReasonSource(PlatformMessageSource):
            def list_unanswered_conversations(self, shop_id):
                return {"state": "UNKNOWN", "reason": None}

        result = MessageReconciliationWorker(source=EmptyReasonSource()).reconcile_shop({"shop_id": "shop"})
        self.assertEqual(result.reason, "UNKNOWN")

    def test_worker_requires_items_for_positive_source_state(self):
        class MissingItemsSource(PlatformMessageSource):
            def list_unanswered_conversations(self, shop_id):
                return {"state": "YES", "items": None}

        result = MessageReconciliationWorker(source=MissingItemsSource()).reconcile_shop({"shop_id": "shop"})
        self.assertEqual(result.failed, 1)
        self.assertEqual(result.reason, "MISSING_ITEMS")

    def test_worker_accepts_mapping_items_from_platform_source(self):
        class MappingSource(PlatformMessageSource):
            def list_unanswered_conversations(self, shop_id):
                return {
                    "state": "YES",
                    "items": [{
                        "buyer_id": "buyer",
                        "conversation_id": "conversation",
                        "message_id": "message",
                        "content": "hello",
                    }],
                }

        class InboxStub:
            def upsert_inbound(self, **kwargs):
                return object(), True

        with patch("core.message_ingress.message_inbox_service", InboxStub()):
            result = MessageReconciliationWorker(source=MappingSource()).reconcile_shop({"shop_id": "shop"})
        self.assertEqual(result.scanned, 1)
        self.assertEqual(result.recovered, 1)
        self.assertEqual(result.failed, 0)

    def test_read_only_observation_source_keeps_unknown_when_fields_missing(self):
        source = ReadOnlyObservationSource(lambda _shop: {"page_title": "客服工作台"})
        result = source.get_unanswered_count("shop")
        self.assertEqual(result["state"], FactState.UNKNOWN.value)
        self.assertIsNone(result["count"])

    def test_read_only_observation_source_maps_explicit_items_only(self):
        source = ReadOnlyObservationSource(lambda _shop: {
            "unanswered_count": 1,
            "unanswered_conversations": [{"buyer_id": "b", "message_id": "m"}],
        })
        self.assertEqual(source.get_unanswered_count("shop")["state"], FactState.YES.value)
        self.assertEqual(len(source.list_unanswered_conversations("shop")["items"]), 1)

    def test_reply_verification_does_not_promote_send_to_verified(self):
        class Source(PlatformMessageSource):
            def verify_reply(self, *_args):
                return {"state": "UNKNOWN", "reply_state": "UNVERIFIED", "reason": "NO_PLATFORM_READ"}

        result = MessageReconciliationWorker(source=Source()).verify_reply(
            shop_id="shop", conversation_id="conversation", reply_message_id="reply"
        )
        self.assertEqual(result.state, "UNVERIFIED")

    def test_pdd_sync_source_requires_explicit_client_and_preserves_sync_result(self):
        calls = []

        class Client:
            def sync_message(self, *, last_msg_id):
                calls.append(last_msg_id)
                return {"state": "YES", "items": [{"message_id": "m"}], "count": 1}

        source = PddSyncMessageSource(
            lambda shop_id: Client(),
            last_msg_id_provider=lambda shop_id: "last-9",
        )
        result = source.sync_messages("shop")
        self.assertEqual(result["state"], "YES")
        self.assertEqual(calls, ["last-9"])

        unanswered = source.list_unanswered_conversations("shop")
        self.assertEqual(unanswered["state"], FactState.UNKNOWN.value)
        self.assertEqual(unanswered["reason"], "SYNC_INCREMENTAL_NOT_UNANSWERED")

    def test_pdd_sync_source_without_factory_stays_unknown(self):
        source = PddSyncMessageSource(None)
        result = source.sync_messages("shop")
        self.assertEqual(result["state"], FactState.UNKNOWN.value)


if __name__ == "__main__":
    unittest.main()
