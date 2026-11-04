import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from core.inbox_status import context_message_ids, update_context_status
from database.inbox_service import message_inbox_service


class InboxStatusTests(unittest.TestCase):
    def test_merged_context_updates_every_original_message(self):
        context = SimpleNamespace(kwargs=SimpleNamespace(
            msg_id="m1+m2", inbox_message_ids=["m1", "m2", "m2"]))
        self.assertEqual(context_message_ids(context), ["m1", "m2"])
        with patch("core.inbox_status.message_inbox_service") as service:
            service.update_status.return_value = True
            self.assertEqual(update_context_status(context, "shop", "REPLIED"), 2)
            ids = [call.kwargs["platform_message_id"] for call in service.update_status.call_args_list]
        self.assertEqual(ids, ["m1", "m2"])

    def test_single_message_uses_platform_id_without_splitting(self):
        context = SimpleNamespace(kwargs=SimpleNamespace(msg_id="id+with+plus", inbox_message_ids=None))
        self.assertEqual(context_message_ids(context), ["id+with+plus"])

    def test_processing_does_not_set_processed_at(self):
        row = SimpleNamespace(
            status="RECEIVED", reply_status=None, processed_at=None,
            reply_message_id=None, last_error=None,
        )
        session = Mock()
        session.scalar.return_value = row
        db = MagicMock()
        db.session_scope.return_value.__enter__.return_value = session
        with patch("database.inbox_service.db_manager", db):
            self.assertTrue(message_inbox_service.update_status(
                channel="pinduoduo", shop_id="shop", platform_message_id="msg",
                status="PROCESSING",
            ))
        self.assertIsNone(row.processed_at)
        self.assertEqual(row.status, "PROCESSING")


if __name__ == "__main__":
    unittest.main()
