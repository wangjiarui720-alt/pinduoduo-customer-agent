import unittest

from core.order_status_sync import match_order_status, resolve_unique_account


class OrderStatusSyncTests(unittest.TestCase):
    def test_exact_order_only(self):
        orders = [{"order_id": "one", "orderStatusStr": "已发货"},
                  {"order_id": "two", "orderStatusStr": "已退款"}]
        self.assertIsNone(match_order_status("missing", orders))
        self.assertEqual(match_order_status("two", orders).order_id, "two")
        self.assertIsNone(match_order_status("", orders))

    def test_unique_online_account_required(self):
        self.assertEqual(resolve_unique_account([
            {"user_id": "a", "status": 1}, {"user_id": "b", "status": 0}
        ]), "a")
        with self.assertRaises(ValueError):
            resolve_unique_account([{"user_id": "a", "status": 1}, {"user_id": "b", "status": 1}])
        with self.assertRaises(ValueError):
            resolve_unique_account([{"user_id": "a", "status": 0}])


if __name__ == "__main__":
    unittest.main()
