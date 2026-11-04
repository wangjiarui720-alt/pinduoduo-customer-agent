import unittest
from core.after_sales_agent import assess_after_sales


class AfterSalesAgentTests(unittest.TestCase):
    def test_quality_routes_to_after_sales(self):
        result = assess_after_sales("衣服有瑕疵，质量太差")
        self.assertEqual(result.problem_type, "quality")
        self.assertFalse(result.compensation_allowed)

    def test_complaint_requires_human(self):
        result = assess_after_sales("你们是骗子我要投诉")
        self.assertEqual(result.risk_level, "high")
        self.assertTrue(result.requires_human)

    def test_normal_message_is_ignored(self):
        self.assertIsNone(assess_after_sales("请问有黑色吗"))


if __name__ == "__main__":
    unittest.main()
