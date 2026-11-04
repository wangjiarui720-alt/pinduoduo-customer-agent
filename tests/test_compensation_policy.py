import unittest

from core.compensation_policy import calculate_compensation
from core.merchant_policy import validate_compensation_policy


class CompensationPolicyTests(unittest.TestCase):
    def test_high_risk_is_blocked(self):
        result = calculate_compensation(order_amount_cents=5900, customer_value="高", risk_level="high")
        self.assertFalse(result.allowed)
        self.assertTrue(result.requires_approval)

    def test_amount_is_capped_by_policy_and_percent(self):
        result = calculate_compensation(
            order_amount_cents=10000, customer_value="高", risk_level="medium",
            policy={"max_by_customer_value": {"高": 3000}, "max_percent": 0.1,
                    "absolute_max_cents": 2500, "require_human_approval": True},
        )
        self.assertEqual(result.amount_cents, 1000)
        self.assertTrue(result.requires_approval)

    def test_missing_amount_is_blocked(self):
        self.assertFalse(calculate_compensation(order_amount_cents=0, customer_value="中", risk_level="low").allowed)

    def test_policy_rejects_unsafe_values(self):
        with self.assertRaises(ValueError):
            validate_compensation_policy({"max_percent": 1.2})
        with self.assertRaises(ValueError):
            validate_compensation_policy({"max_by_customer_value": {"高": -1}})


if __name__ == "__main__":
    unittest.main()
