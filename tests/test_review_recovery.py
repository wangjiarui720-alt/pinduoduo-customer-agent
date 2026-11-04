import unittest
from core.review_recovery import analyze_review_risk, create_review_task


class ReviewRecoveryTests(unittest.TestCase):
    def test_non_risk_message_is_ignored(self):
        self.assertIsNone(analyze_review_risk("请问什么时候发货"))

    def test_quality_risk_creates_manual_task(self):
        task = create_review_task(shop_id="shop-1", customer_uid="buyer-1", source="chat",
                                  text="质量太差了，我要给差评")
        self.assertIsNotNone(task)
        self.assertEqual(task.problem_type, "quality")
        self.assertEqual(task.status, "pending_review")

    def test_high_risk_is_not_auto_action(self):
        task = create_review_task(shop_id="shop-1", customer_uid="buyer-1", source="chat",
                                  text="你们是骗子，我要投诉")
        self.assertEqual(task.risk_level, "high")
        self.assertIn("人工审核", task.recommended_action)

    def test_task_can_be_persisted_without_execution(self):
        task = create_review_task(shop_id="shop-persist", customer_uid="buyer-2", source="chat",
                                  text="物流太慢了，我要差评")
        self.assertTrue(task.task_id)
        self.assertEqual(task.status, "pending_review")


if __name__ == "__main__":
    unittest.main()
