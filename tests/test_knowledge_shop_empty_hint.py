"""Empty knowledge-shop list messaging using mock services only."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton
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
        self.assertTrue(self.page.shop_setup_hint.isHidden())
        self.assertTrue(self.page.sync_btn.isHidden())
        self.assertFalse(self.page.product_entry_btn.isEnabled())
        self.assertFalse(self.page.clear_btn.isEnabled())
        self.assertEqual(self.page.product_table.empty_hint.text(), '暂无可显示的产品知识')
        self.assertEqual(self.page.cs_table.empty_hint.text(), '暂无可显示的案例')
        self.assertEqual(self.page.scene_product_table.empty_hint.text(), '暂无可显示的场景商品')
        self.assertIn('创建本店知识库', self.page.shop_empty_hint.text())
        requested = Mock()
        self.page.shop_ai_settings_requested.connect(requested)
        self.page.shop_empty_hint.linkActivated.emit('shop-ai-settings')
        self.page.shop_empty_hint.linkActivated.emit('unexpected')
        requested.assert_called_once_with()
        self.assertTrue(self.page.shop_empty_hint.wordWrap())
        self.assertNotIn('账号管理', self.page.shop_empty_hint.text())

    def test_empty_list_does_not_claim_shop_is_unscanned(self):
        # A shop can be scanned while the knowledge service still returns no rows.
        # This fixture deliberately supplies only the service result; it does not
        # pretend to inspect the unrelated platform login state.
        self.page._load_shops()
        self.assertEqual(self.page.shop_combo.currentText(), '暂无可用店铺')
        self.assertIn('首次接入请从左侧', self.page.shop_empty_hint.text())
        self.assertIsNone(self.page.shop_combo.currentData())

    def test_list_recovery_clears_hint_and_preserves_shared_tab(self):
        self.page.show()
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
        self.page._switch_to_cs_tab()
        self.assertTrue(self.page.shop_setup_hint.isVisible())
        requested = Mock()
        self.page.shop_ai_settings_requested.connect(requested)
        self.page.shop_setup_hint.linkActivated.emit("shop-ai-settings")
        requested.assert_called_once_with()
        self.assertIn('添加、导入案例', self.page.cs_table.empty_hint.text())
        self.page._switch_to_scene_tab()
        self.assertEqual(self.page.scene_product_table.empty_hint.text(), self.page._scene_empty_default)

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

    def test_case_count_distinguishes_tag_matches_from_display_limit(self):
        self.service.get_all_shops.return_value = [
            SimpleNamespace(id=7, shop_name="模拟店", channel_id=1, shop_id="official-7"),
        ]
        self.service.get_all_tags.return_value = ["物流", "售后"]
        self.service.list_customer_service_with_disabled.return_value = [
            SimpleNamespace(id=i, title=f"案例 {i}", content="演示内容", tags="物流" if i < 502 else "售后",
                            enabled=True, updated_at=None, created_at=None)
            for i in range(1, 503)
        ]
        self.page.show()
        self.page._switch_to_cs_tab()
        self.assertIn("共 502 条", self.page.cs_hint_label.text())
        self.page.tag_combo.setCurrentIndex(self.page.tag_combo.findData("物流"))
        self.page._cs_search_timer.stop()
        self.page._finish_cs_search()
        self.assertIn("匹配 501 条", self.page.cs_hint_label.text())
        self.assertIn("仅显示前 500 条", self.page.cs_hint_label.text())
        self.assertEqual(self.page.cs_table.rowCount(), 500)
        title = self.page.cs_table.item(0, 0)
        self.assertEqual(title.data(Qt.ItemDataRole.UserRole), 1)
        self.assertEqual(title.data(Qt.ItemDataRole.AccessibleDescriptionRole), "状态：启用\n标签：物流")
        buttons = self.page.cs_table.cellWidget(0, 5).findChildren(QPushButton)
        self.assertEqual([button.text() for button in buttons], ["编辑", "停用", "删除"])
        for button in buttons:
            self.assertIn("案例 1", button.accessibleDescription())
            self.assertIn("标签：物流", button.accessibleDescription())
        QApplication.setActiveWindow(self.page)
        table = self.page.cs_table
        table.selectRow(1)
        table.setFocus()
        self.app.processEvents()
        with patch.object(self.page, "_edit_cs_identity") as edit:
            QTest.keyClick(table, Qt.Key.Key_Return)
            self.app.processEvents()
            edit.assert_called_once_with(7, 2, expected_epoch=self.page._shop_view_epoch)
            self.page.cs_search_edit.setText("另一个筛选")
            self.assertFalse(table.isEnabled())
            QTest.keyClick(table, Qt.Key.Key_Return)
            self.app.processEvents()
            self.assertEqual(edit.call_count, 1)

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
