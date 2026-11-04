"""Dismissal persists without deleting history, learning a reply, or hiding new tasks."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from core.manual_review import (
    dismiss_review, enqueue_review, list_pending_reviews, pending_count,
    resolve_review, search_learned_replies,
)
from database.models import ChatRecord, ManualReviewRecord, MessageInbox


class ManualReviewDismissalTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        self.addCleanup(self.engine.dispose)
        for model in (ManualReviewRecord, ChatRecord, MessageInbox):
            model.__table__.create(self.engine)
        self.Session = sessionmaker(bind=self.engine)
        patcher = patch("database.db_manager.db_manager", SimpleNamespace(engine=self.engine))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_dismiss_removes_only_selected_task_and_preserves_chat_and_delivery(self):
        selected = enqueue_review("shop-a", "buyer-1", "请问材质", "需核实", "vague")
        other_question = enqueue_review("shop-a", "buyer-1", "何时发货", "需核实", "vague")
        other_shop = enqueue_review("shop-b", "buyer-1", "请问材质", "需核实", "vague")
        with self.Session.begin() as session:
            session.add(ChatRecord(
                id=1, shop_key="shop-a", customer_uid="buyer-1", role="customer", content="请问材质",
            ))
            session.add(MessageInbox(
                id=1, channel="pinduoduo", shop_id="shop-a", buyer_id="buyer-1",
                platform_message_id="message-1", message_content="请问材质",
                status="REPLIED", reply_status="SENT_UNVERIFIED",
            ))

        self.assertTrue(dismiss_review(selected))
        self.assertEqual(pending_count(strict=True), 2)
        self.assertEqual({row["id"] for row in list_pending_reviews(strict=True)}, {other_question, other_shop})
        with self.Session() as session:
            review = session.get(ManualReviewRecord, selected)
            self.assertEqual(review.status, "ignored")
            self.assertIsNotNone(review.handled_at)
            self.assertIsNone(review.human_reply)
            self.assertEqual(session.get(ChatRecord, 1).content, "请问材质")
            inbox = session.get(MessageInbox, 1)
            self.assertEqual((inbox.status, inbox.reply_status), ("REPLIED", "SENT_UNVERIFIED"))
        self.assertEqual(search_learned_replies("shop-a", "请问材质"), [])

    def test_repeated_dismissal_is_safe_and_future_questions_can_still_enqueue(self):
        review_id = enqueue_review("shop-a", "buyer-1", "请问材质", "需核实", "vague")
        self.assertTrue(dismiss_review(review_id))
        self.assertTrue(dismiss_review(review_id))
        self.assertEqual(pending_count(strict=True), 0)
        new_id = enqueue_review("shop-a", "buyer-1", "请问材质", "再次需核实", "vague")
        self.assertIsNotNone(new_id)
        self.assertNotEqual(new_id, review_id)
        self.assertEqual([row["id"] for row in list_pending_reviews(strict=True)], [new_id])

    def test_stale_dismissal_cannot_overwrite_handled_case(self):
        review_id = enqueue_review("shop-a", "buyer-1", "请问材质", "需核实", "vague")
        self.assertTrue(resolve_review(review_id, "棉质"))
        self.assertFalse(dismiss_review(review_id))
        self.assertFalse(dismiss_review(99999))
        with self.Session() as session:
            review = session.get(ManualReviewRecord, review_id)
            self.assertEqual((review.status, review.human_reply), ("handled", "棉质"))

    def test_write_failure_keeps_task_pending(self):
        review_id = enqueue_review("shop-a", "buyer-1", "请问材质", "需核实", "vague")
        with patch("sqlalchemy.orm.Session.commit", side_effect=RuntimeError("database locked")):
            self.assertFalse(dismiss_review(review_id))
        self.assertEqual([row["id"] for row in list_pending_reviews(strict=True)], [review_id])


if __name__ == "__main__":
    unittest.main()
