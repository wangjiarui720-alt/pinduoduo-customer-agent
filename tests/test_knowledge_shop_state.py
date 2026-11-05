"""Knowledge UI shop selection, isolated from actual stores and service writes."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import Qt
from ui.Knowledge_ui import KnowledgeUI


class KnowledgeShopStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [SimpleNamespace(id=1, shop_name='演示店A', channel_id=1, shop_id='a'),
                                                    SimpleNamespace(id=2, shop_name='演示店B', channel_id=1, shop_id='b')]
        self.service.list_products_by_shop.return_value = []
        self.service.get_all_tags.return_value = ['物流']
        self.service.list_customer_service_with_disabled.return_value = [
            SimpleNamespace(id=31, title='同标题', content='演示', tags='物流', enabled=True, updated_at=None)]
        self.service.filter_customer_service_by_tag.return_value = self.service.list_customer_service_with_disabled.return_value
        self.service.list_base_rules.return_value = []
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_reenter_keeps_selected_shop_tab_filter_and_case_identity(self):
        page = self.page
        page.shop_combo.setCurrentIndex(1)
        page._switch_to_cs_tab()
        page.tag_combo.setCurrentIndex(1)
        page.cs_table.selectRow(0)
        before = self.service.filter_customer_service_by_tag.call_count
        page.show()
        self.app.processEvents()
        self.assertEqual(page.current_shop_id, 2)
        self.assertEqual(page.shop_combo.currentData(), 2)
        self.assertIs(page.stacked_widget.currentWidget(), page.cs_tab)
        self.assertEqual(page.tag_combo.currentText(), '物流')
        self.assertEqual(page.cs_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 31)
        self.assertEqual(page.cs_table.currentRow(), 0)
        self.assertEqual(self.service.filter_customer_service_by_tag.call_count, before)

    def test_removed_shop_selects_remaining_and_resets_old_tag(self):
        page = self.page
        page.shop_combo.setCurrentIndex(1)
        page._switch_to_cs_tab()
        page.tag_combo.setCurrentIndex(1)
        self.service.get_all_shops.return_value = [SimpleNamespace(id=1, shop_name='演示店A', channel_id=1, shop_id='a')]
        page._load_shops()
        self.assertEqual(page.current_shop_id, 1)
        self.assertEqual(page.shop_combo.currentData(), 1)
        self.assertEqual(page.tag_combo.currentText(), '全部')
        self.service.list_customer_service_with_disabled.assert_called_with(1)

    def test_empty_shops_clears_store_data_but_preserves_shared_rules(self):
        page = self.page
        page._switch_to_cs_tab()
        page.base_rules_table.setRowCount(1)
        self.service.get_all_shops.return_value = []
        page._load_shops()
        self.assertIsNone(page.current_shop_id)
        self.assertIsNone(page.shop_combo.currentData())
        self.assertEqual(page.cs_table.rowCount(), 0)
        self.assertEqual(page.base_rules_table.rowCount(), 1)
        self.assertFalse(page._cs_loaded)

    def test_reenter_shared_rules_does_not_reload_for_shop_list(self):
        page = self.page
        page._switch_to_base_rules_tab()
        self.service.list_base_rules.reset_mock()
        self.service.list_products_by_shop.reset_mock()
        page.show()
        self.app.processEvents()
        self.service.list_base_rules.assert_not_called()
        self.service.list_products_by_shop.assert_not_called()

    def test_rule_validation_warning_uses_correct_info_bar_position(self):
        from PyQt6.QtWidgets import QDialog
        from qfluentwidgets import InfoBarPosition
        rule = SimpleNamespace(id=42, section_title='示例', scenario='示例',
                               aliases='问法', answer='原口径', enabled=True, updated_at=None)
        self.page._base_rules = [rule]
        from PyQt6.QtWidgets import QTableWidgetItem
        self.page.base_rules_table.setRowCount(1)
        item = QTableWidgetItem('示例')
        item.setData(Qt.ItemDataRole.UserRole, 42)
        self.page.base_rules_table.setItem(0, 0, item)
        self.service.list_base_rules.return_value = [rule]
        self.service.update_base_rule.side_effect = ValueError('处理口径不能为空')
        with patch('ui.Knowledge_ui.BaseRuleEditDialog') as dialog_type, \
             patch('ui.Knowledge_ui.InfoBar.warning') as warning:
            dialog = dialog_type.return_value
            dialog.exec.return_value = QDialog.DialogCode.Accepted
            dialog.get_data.return_value = dict(scenario='示例', aliases='问法', answer='', enabled=True)
            dialog.get_raw_snapshot.return_value = dict(scenario='示例', aliases='问法', answer='', enabled=True)
            self.page._on_edit_base_rule(0)
        warning.assert_called_once_with(title='', content='处理口径不能为空',
            orient=Qt.Orientation.Horizontal, position=InfoBarPosition.TOP, parent=self.page)

    def test_rule_read_failure_is_visible_and_retried_on_next_entry(self):
        self.service.list_base_rules.side_effect = [RuntimeError('离线测试异常'), []]
        with patch.object(self.page, '_show_message') as warning:
            self.page._switch_to_base_rules_tab()
            self.assertFalse(self.page._base_rules_loaded)
            self.assertIn('读取失败', self.page.base_rules_table.empty_hint.text())
            warning.assert_called_once_with('warning', '通用规则读取失败，请点击刷新重试')
            self.page._switch_to_product_tab()
            self.page._switch_to_base_rules_tab()
        self.assertEqual(self.service.list_base_rules.call_count, 2)
        self.assertTrue(self.page._base_rules_loaded)
        self.assertIn('暂无可显示', self.page.base_rules_table.empty_hint.text())
