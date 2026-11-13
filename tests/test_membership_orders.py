# -*- coding: utf-8 -*-
"""我的订单对话框 + 订单 API 客户端方法单元测试。"""
import os
import sys
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from core.quota_client import QuotaClient  # noqa: E402
from ui.membership_orders import MembershipOrdersDialog  # noqa: E402


class QuotaOrderApiTests(unittest.TestCase):
    """订单接口方法：未登录/失败一律返回 None，不抛异常。"""

    def _client(self, logged_in=False):
        client = QuotaClient()
        client._token = "tok" if logged_in else None
        client._phone = "13800000000" if logged_in else None
        if logged_in:
            import time
            client._token_expires_at = time.time() + 3600
        return client

    def test_orders_not_logged_in(self):
        self.assertIsNone(self._client(False).orders())

    def test_orders_endpoint_missing(self):
        client = self._client(True)

        class FakeResponse:
            status_code = 404

        with patch("core.quota_client.httpx.get", return_value=FakeResponse()):
            self.assertIsNone(client.orders())

    def test_orders_ok(self):
        client = self._client(True)

        class FakeResponse:
            status_code = 200
            content = b"x"

            def json(self):
                return {"orders": [{"item": "专业版", "price": "¥1699", "status": "paid"}]}

        with patch("core.quota_client.httpx.get", return_value=FakeResponse()):
            orders = client.orders()
        self.assertEqual(orders[0]["item"], "专业版")

    def test_create_order_not_logged_in(self):
        self.assertIsNone(self._client(False).create_order("x", "¥1"))

    def test_create_order_success_refreshes_quota(self):
        client = self._client(True)

        class FakeResponse:
            status_code = 201
            content = b"x"

            def json(self):
                return {"id": "o1", "status": "pending"}

        with patch("core.quota_client.httpx.post", return_value=FakeResponse()) as post, \
             patch.object(client, "refresh_quota", return_value=None) as refresh:
            order = client.create_order("自定义额度 3 万次回复", "¥150",
                                        {"kind": "custom_quota", "units_wan": 3})
        self.assertEqual(order["id"], "o1")
        post.assert_called_once()
        refresh.assert_called_once()  # 额度联动：购买后刷新快照并广播


class OrdersDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_not_logged_in_empty_state(self):
        with patch.object(QuotaClient, "logged_in", return_value=False):
            dialog = MembershipOrdersDialog()
        self.assertIn("尚未登录", dialog._empty_label.text())

    def test_orders_rendered(self):
        data = [{"item": "专业版", "price": "¥1699", "status": "paid",
                 "created_at": 1764000000}]
        with patch.object(QuotaClient, "logged_in", return_value=True), \
             patch.object(QuotaClient, "orders", return_value=data):
            dialog = MembershipOrdersDialog()
        rows = [w for w in dialog.findChildren(object)
                if w.__class__.__name__ == "_OrderRow"]
        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
