# -*- coding: utf-8 -*-
"""我的订单对话框 + 订单 API 客户端方法单元测试。"""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PyQt6.QtWidgets import QApplication  # noqa: E402

from core.quota_client import QuotaClient  # noqa: E402
from ui.membership_orders import MembershipOrdersView  # noqa: E402
from ui.onedesk_settings_cards import MyOrdersCard  # noqa: E402
from PyQt6.QtTest import QSignalSpy, QTest  # noqa: E402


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
            view = MembershipOrdersView()
        self.assertIn("尚未登录", view._empty_label.text())

    def test_orders_rendered(self):
        data = [{"item": "专业版", "price": "¥1699", "status": "paid",
                 "created_at": 1764000000}]
        client = Mock()
        client.logged_in.return_value = True
        client.orders.return_value = data
        with patch("core.quota_client.quota_client", return_value=client):
            view = MembershipOrdersView()
        rows = [w for w in view.findChildren(object)
                if w.__class__.__name__ == "_OrderRow"]
        self.assertEqual(len(rows), 1)


class SettingsOrdersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.client = Mock()
        self.client.phone.return_value = "test-member"
        self.client.logged_in.return_value = True
        self.client.orders.return_value = [
            {"id": 41, "order_no": "DISPLAY-41", "item": "专业版", "price": "¥1699", "status": "pending"},
            {"id": 42, "item": "轻享版", "price": "¥99", "status": "paid"},
            {"id": 43, "item": "企业版", "status": "cancelled"},
        ]
        client_patch = patch("ui.onedesk_settings_cards.quota_client", return_value=self.client)
        client_patch.start()
        self.addCleanup(client_patch.stop)
        self.card = MyOrdersCard()
        self.addCleanup(self.card.close)

    def _wait_for_refresh(self):
        for _ in range(100):
            if self.card._refresh_btn.isEnabled():
                return
            QTest.qWait(10)
        self.fail("order refresh did not complete")

    def test_filters_current_snapshot_and_payment_uses_server_order_id(self):
        self.client.orders.assert_not_called()
        self.card.show()
        self._wait_for_refresh()
        self.assertEqual(self.card._table.rowCount(), 3)
        self.card._filter.setCurrentIndex(2)
        self.assertEqual(self.card._table.rowCount(), 1)
        self.assertEqual(self.card._table.item(0, 0).text(), "42")
        self.assertIsNone(self.card._table.cellWidget(0, 7))
        self.card._filter.setCurrentIndex(1)
        self.assertEqual(self.card._table.item(0, 0).text(), "DISPLAY-41")
        pay_requests = QSignalSpy(self.card.pay_requested)
        self.card._table.cellWidget(0, 7).click()
        self.assertEqual(len(pay_requests), 1)
        self.assertEqual(pay_requests[0], ["41"])
        self.client.orders.assert_called_once_with()

    def test_failed_refresh_and_empty_orders_have_distinct_labels(self):
        self.client.orders.return_value = None
        self.card.show()
        self._wait_for_refresh()
        self.assertIn("无法读取", self.card._order_note.text())
        self.client.orders.return_value = []
        self.card._refresh_btn.click()
        self._wait_for_refresh()
        self.assertEqual(self.card._order_note.text(), "暂无订单。")

    def test_change_of_account_blocks_payment_from_old_rows(self):
        self.card.show()
        self._wait_for_refresh()
        pay_requests = QSignalSpy(self.card.pay_requested)
        self.client.phone.return_value = "different-test-member"
        self.client.orders.return_value = []
        self.card._table.cellWidget(0, 7).click()
        self._wait_for_refresh()
        self.assertEqual(len(pay_requests), 0)
        self.assertEqual(self.card._table.rowCount(), 0)

    def test_logout_clears_visible_orders_on_account_notification(self):
        self.card.show()
        self._wait_for_refresh()
        changed = self.client.add_listener.call_args.args[0]
        self.client.logged_in.return_value = False
        changed(None)
        self.app.processEvents()
        self.assertEqual(self.card._table.rowCount(), 0)
        self.assertIn("请先登录", self.card._order_note.text())
        self.client.orders.assert_called_once_with()

    def test_order_payment_requires_current_account_and_matching_live_order(self):
        from ui.setting_ui import InfoBar, SettingUI

        shell = Mock()
        shell._closing = False
        host = SimpleNamespace(window=lambda: shell, my_orders_card=Mock(isVisible=lambda: True))
        detail = {"id": 41, "item": "专业版", "status": "pending", "price": "¥1699",
                  "code_url": "weixin://wxpay/bizpayurl?pr=fixture"}
        with patch("core.quota_client.quota_client", return_value=self.client), \
             patch("ui.membership_plans._WechatPayDialog") as dialog, patch.object(InfoBar, "warning") as warning:
            SettingUI._show_order_payment(host, "old-test-member", "41", detail)
            SettingUI._show_order_payment(host, "test-member", "42", detail)
            SettingUI._show_order_payment(host, "test-member", "41", {**detail, "status": "paid"})
            SettingUI._show_order_payment(host, "test-member", "41", {**detail, "code_url": "https://example.invalid"})
            dialog.assert_not_called()
            self.assertEqual(warning.call_count, 3)

            SettingUI._show_order_payment(host, "test-member", "41", detail)
            dialog.assert_called_once_with(shell, "41", "专业版", 1699.0, detail["code_url"])
            dialog.return_value.exec.assert_called_once_with()
        self.client.create_order.assert_not_called()


if __name__ == "__main__":
    unittest.main()
