import unittest
from contextlib import contextmanager
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from database.inbox_service import MessageInboxService
from database.models import Base, MessageInbox


class _DashboardDatabase:
    def __init__(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self._session_factory = sessionmaker(bind=self.engine)

    @contextmanager
    def session_scope(self):
        session = self._session_factory()
        try:
            yield session
            session.commit()
        finally:
            session.close()

    def get_shops_by_channel(self, channel):
        return [{"shop_id": "shop-pdd"}] if channel == "pinduoduo" else []

    def close(self):
        self.engine.dispose()


class InboxDashboardSnapshotTests(unittest.TestCase):
    def test_review_read_failure_keeps_inbox_counts_and_reports_unknown_review(self):
        db = _DashboardDatabase()
        self.addCleanup(db.close)
        with patch("database.inbox_service.db_manager", db), \
             patch("core.manual_review.pending_count", side_effect=RuntimeError("db offline")) as read:
            snapshot = MessageInboxService().dashboard_snapshot()
        read.assert_called_once_with(strict=True)
        self.assertIsNone(snapshot["high_risk"])
        self.assertEqual(snapshot["pending"], 0)
        self.assertEqual(snapshot["today_received"], 0)

    def test_snapshot_excludes_dom_other_channel_and_unverified_success(self):
        db = _DashboardDatabase()
        now = datetime.now()
        try:
            with db.session_scope() as session:
                session.add_all([
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-pdd", buyer_id="buyer-1",
                        platform_message_id="pending", message_content="待处理",
                        source="websocket", status="RECEIVED", received_at=now,
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-pdd", buyer_id="buyer-2",
                        platform_message_id="dom", message_content="DOM预览",
                        source="cdp_dom", status="RECEIVED", received_at=now,
                    ),
                    MessageInbox(
                        channel="other", shop_id="shop-pdd", buyer_id="buyer-3",
                        platform_message_id="other", message_content="其他渠道",
                        source="websocket", status="RECEIVED", received_at=now,
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-pdd", buyer_id="buyer-4",
                        platform_message_id="unverified", message_content="人工发送",
                        source="chat", status="REPLIED", reply_status="SENT_UNVERIFIED",
                        received_at=now,
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-pdd", buyer_id="buyer-5",
                        platform_message_id="verified", message_content="已确认",
                        source="chat", status="REPLIED", reply_status="VERIFIED",
                        received_at=now,
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-pdd", buyer_id="buyer-6",
                        platform_message_id="failed", message_content="失败",
                        source="chat", status="FAILED", reply_status="FAILED",
                        received_at=now,
                    ),
                ])

            with patch("database.inbox_service.db_manager", db), \
                 patch("database.db_manager.db_manager", db):
                snapshot = MessageInboxService().dashboard_snapshot()

            self.assertEqual(snapshot["today_received"], 4)
            self.assertEqual(snapshot["pending"], 1)
            self.assertEqual(snapshot["ai_reply_rate"], 33)
        finally:
            db.close()


if __name__ == "__main__":
    unittest.main()
