# -*- coding: utf-8 -*-
"""会员支付占位实例：订单流 + 工厂选择。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.membership_payment import (PlaceholderPaymentProvider,
                                     create_payment_provider)


class PaymentTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.provider = PlaceholderPaymentProvider(
            Path(self.folder.name) / "pay.sqlite3")

    def test_create_query_and_simulate_paid(self):
        order = self.provider.create_payment(member_key="m-1", plan_id="month",
                                             amount_cents=2900)
        self.assertEqual(order["status"], "pending")
        self.assertEqual(order["kind"], "placeholder")
        self.assertEqual(order["amount_cents"], 2900)
        self.assertTrue(self.provider.simulate_paid(order["order_id"]))
        paid = self.provider.query_payment(order["order_id"])
        self.assertEqual(paid["status"], "paid")
        self.assertIsNotNone(paid["paid_at"])

    def test_validation_and_unknown_order(self):
        with self.assertRaises(ValueError):
            self.provider.create_payment(member_key="", plan_id="month",
                                         amount_cents=100)
        with self.assertRaises(ValueError):
            self.provider.create_payment(member_key="m", plan_id="month",
                                         amount_cents=0)
        with self.assertRaises(ValueError):
            self.provider.create_payment(member_key="m", plan_id="month",
                                         amount_cents="abc")
        self.assertIsNone(self.provider.query_payment("no-such-order"))

    def test_simulate_paid_idempotent_and_only_pending(self):
        order = self.provider.create_payment(member_key="m", plan_id="m2",
                                             amount_cents=500)
        self.assertTrue(self.provider.simulate_paid(order["order_id"]))
        self.assertFalse(self.provider.simulate_paid(order["order_id"]))

    def test_factory_selection(self):
        provider = create_payment_provider(Path(self.folder.name) / "f.sqlite3")
        self.assertIsInstance(provider, PlaceholderPaymentProvider)
        os.environ["PDD_PAYMENT_PROVIDER"] = "wechatpay"
        try:
            with self.assertRaises(ValueError):
                create_payment_provider(Path(self.folder.name) / "f.sqlite3")
        finally:
            os.environ.pop("PDD_PAYMENT_PROVIDER")


if __name__ == "__main__":
    unittest.main()
