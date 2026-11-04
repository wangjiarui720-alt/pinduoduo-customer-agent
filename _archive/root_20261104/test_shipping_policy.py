"""公共发货规则的离线回归测试。"""

from unittest import TestCase

from core.shipping_policy import answer_shipping_query, get_shipping_policy


class ShippingPolicyTests(TestCase):
    def test_default_policy_contains_required_shared_facts(self):
        policy = get_shipping_policy({
            "origin": "广州",
            "dispatch_hours": 48,
            "presale_rule": "按商品页面标注的预售时间发货",
            "carrier": "申通快递",
        })
        self.assertEqual(policy["origin"], "广州")
        self.assertEqual(policy["dispatch_hours"], 48)
        self.assertEqual(policy["carrier"], "申通快递")

    def test_multi_intent_question_uses_all_shared_facts(self):
        answer = answer_shipping_query(
            "发货地址、发货时间、发什么快递？",
            {
                "origin": "广州",
                "dispatch_hours": 48,
                "presale_rule": "按商品页面标注的预售时间发货",
                "carrier": "申通快递",
            },
        )
        self.assertIn("广州", answer)
        self.assertIn("48小时", answer)
        self.assertIn("预售", answer)
        self.assertIn("申通快递", answer)

    def test_invalid_values_are_normalized_without_crashing(self):
        policy = get_shipping_policy({"dispatch_hours": "not-a-number", "carrier": ""})
        self.assertEqual(policy["dispatch_hours"], 48)
        self.assertEqual(policy["carrier"], "申通快递")

    def test_common_spoken_variants_are_supported(self):
        answer = answer_shipping_query("从哪发，快递是什么？")
        self.assertIn("广州", answer)
        self.assertIn("申通快递", answer)


if __name__ == "__main__":
    import unittest

    unittest.main()
