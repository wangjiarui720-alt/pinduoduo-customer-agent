"""Empty knowledge-shop list messaging using mock services only."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication
from ui.Knowledge_ui import KnowledgeUI


class KnowledgeShopEmptyHintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = []
        self.service.list_products_by_shop.return_value = []
        self.service.get_all_tags.return_value = []
        self.service.list_customer_service_with_disabled.return_value = []
        self.service.list_base_rules.return_value = []
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_empty_list_uses_neutral_text_and_visible_guidance(self):
        self.assertEqual(self.page.shop_combo.currentText(), '暂无可用店铺')
        self.assertIsNone(self.page.shop_combo.currentData())
        self.assertIsNone(self.page.current_shop_id)
        self.assertFalse(self.page.shop_empty_hint.isHidden())
        self.assertEqual(self.page.shop_empty_hint.text(), '请检查店铺接入；如尚未添加，可通过左侧＋扫码登录')
        self.assertTrue(self.page.shop_empty_hint.wordWrap())
        self.assertNotIn('账号管理', self.page.shop_empty_hint.text())

    def test_empty_list_does_not_claim_shop_is_unscanned(self):
        # A shop can be scanned while the knowledge service still returns no rows.
        # This fixture deliberately supplies only the service result; it does not
        # pretend to inspect the unrelated platform login state.
        self.page._load_shops()
        self.assertEqual(self.page.shop_combo.currentText(), '暂无可用店铺')
        self.assertIn('如尚未添加', self.page.shop_empty_hint.text())
        self.assertIsNone(self.page.shop_combo.currentData())

    def test_list_recovery_clears_hint_and_preserves_shared_tab(self):
        self.page._switch_to_base_rules_tab()
        self.service.list_base_rules.reset_mock()
        self.service.list_products_by_shop.reset_mock()
        self.service.get_all_shops.return_value = [
            SimpleNamespace(id=7, shop_name='模拟店', channel_id=1, shop_id='official-7')]
        self.page._load_shops()
        self.assertTrue(self.page.shop_empty_hint.isHidden())
        self.assertEqual(self.page.shop_combo.currentText(), '模拟店')
        self.assertEqual(self.page.shop_combo.currentData(), 7)
        self.assertEqual(self.page.current_shop_id, 7)
        self.assertIs(self.page.stacked_widget.currentWidget(), self.page.base_rules_tab)
        self.service.list_base_rules.assert_not_called()
        self.service.list_products_by_shop.assert_not_called()

    def test_failed_read_does_not_keep_empty_list_guidance(self):
        self.service.get_all_shops.side_effect = RuntimeError('mock read failure')
        with patch.object(self.page, '_show_message') as message:
            self.page._load_shops()
        self.assertTrue(self.page.shop_empty_hint.isHidden())
        self.assertEqual(self.page.shop_combo.currentText(), '店铺读取失败')
        self.assertIsNone(self.page.shop_combo.currentData())
        message.assert_called_once_with('warning', '店铺身份读取失败，暂无法查看草稿或提交案例。')

    def test_failed_read_keeps_existing_selection_but_hides_empty_hint(self):
        self.service.get_all_shops.return_value = [
            SimpleNamespace(id=7, shop_name='模拟店', channel_id=1, shop_id='official-7')]
        self.page._load_shops()
        self.service.get_all_shops.side_effect = RuntimeError('mock read failure')
        with patch.object(self.page, '_show_message'):
            self.page._load_shops()
        self.assertEqual(self.page.shop_combo.currentText(), '模拟店')
        self.assertEqual(self.page.shop_combo.currentData(), 7)
        self.assertTrue(self.page.shop_empty_hint.isHidden())
        self.assertIsNone(self.page._current_shop_identity)
        self.service.get_all_shops.side_effect = None
        self.page._load_shops()
        self.assertEqual(self.page.shop_combo.currentText(), '模拟店')
        self.assertEqual(self.page.shop_combo.currentData(), 7)
        self.assertEqual(self.page.current_shop_id, 7)
        self.assertIsNotNone(self.page._current_shop_identity)
        self.assertTrue(self.page.shop_empty_hint.isHidden())

    def test_initial_load_failure_does_not_claim_list_is_empty(self):
        failing_service = Mock()
        failing_service.get_all_shops.side_effect = RuntimeError('mock initial failure')
        with patch('ui.Knowledge_ui.container.get', return_value=failing_service), \
             patch('ui.Knowledge_ui.ProductSyncService'), \
             patch.object(KnowledgeUI, '_show_message') as message:
            page = KnowledgeUI()
        try:
            self.assertEqual(page.shop_combo.currentText(), '店铺读取失败')
            self.assertIsNone(page.shop_combo.currentData())
            self.assertIsNone(page.current_shop_id)
            self.assertTrue(page.shop_empty_hint.isHidden())
            message.assert_called_once_with('warning', '店铺身份读取失败，暂无法查看草稿或提交案例。')
        finally:
            page.close()
            page.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
