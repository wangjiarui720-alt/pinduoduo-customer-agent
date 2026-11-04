import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from PyQt6.QtWidgets import QApplication, QWidget, QLineEdit
from ui.conversation_context import ConversationContextTabs, conversation_goods


class ConversationContextTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_goods_require_explicit_product_identity(self):
        records = [SimpleNamespace(content='{"goods_id":"123","goods_name":"示例商品"}'),
                   SimpleNamespace(content='{"goods_id":"123","goods_name":"示例商品"}'),
                   SimpleNamespace(content="这个产品29元"),
                   SimpleNamespace(content='{"goods_name":"没有商品ID"}')]
        self.assertEqual(conversation_goods(records), [{"id": "123", "name": "示例商品"}])

    def test_late_order_result_cannot_cross_customer_or_shop(self):
        workspace = QWidget()
        workspace.reply_input = QLineEdit(workspace)
        workspace._on_conversation_search_changed = Mock()
        tabs = ConversationContextTabs(workspace, QWidget())
        first, second = ("shop-a", "buyer-a", "conv-a"), ("shop-b", "buyer-b", "conv-b")
        tabs.select_conversation(first, [])
        tabs.select_conversation(second, [])
        tabs.apply_orders(first, [{"order_id": "private-order-a"}], "")
        self.assertEqual(tabs.orders.count(), 0)
        tabs.apply_orders(second, [{"order_id": "order-b", "business_status": "已发货"}], "")
        self.assertIn("order-b", tabs.orders.item(0).text())
        workspace.deleteLater()

    def test_failure_is_distinct_from_empty_platform_result(self):
        workspace = QWidget()
        workspace.reply_input = QLineEdit(workspace)
        workspace._on_conversation_search_changed = Mock()
        tabs = ConversationContextTabs(workspace, QWidget())
        key = ("shop-a", "buyer-a", "conv-a")
        tabs.select_conversation(key, [])
        tabs.apply_orders(key, [], "平台不可用")
        self.assertEqual(tabs.order_status.text(), "平台不可用")
        tabs.apply_orders(key, [], "")
        self.assertEqual(tabs.order_status.text(), "平台本次未返回近期订单")
        workspace.deleteLater()


if __name__ == "__main__":
    unittest.main()
