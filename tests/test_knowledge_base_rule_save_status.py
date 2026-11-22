"""Base-rule save feedback; all services and rule content are synthetic."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog, QTableWidgetItem
from ui.Knowledge_ui import KnowledgeUI


class BaseRuleSaveStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = []
        self.service.list_base_rules.return_value = []
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
                patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.rule = SimpleNamespace(id=42, section_title='示例', scenario='示例',
                                    aliases='问法', answer='旧回答', enabled=True, updated_at=None)
        self.page._base_rules = [self.rule]
        self.page.base_rules_table.setRowCount(1)
        item = QTableWidgetItem('示例')
        item.setData(Qt.ItemDataRole.UserRole, 42)
        self.page.base_rules_table.setItem(0, 0, item)
        self.service.list_base_rules.return_value = [self.rule]
        self.page._show_message = Mock()
        self.data = dict(scenario='示例', aliases='问法', answer='回答', enabled=True)

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def edit(self):
        with patch('ui.Knowledge_ui.BaseRuleEditDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.get_data.return_value = self.data
            dialog.return_value.get_raw_snapshot.return_value = self.data
            self.page._on_edit_base_rule(0)

    def test_saved_and_refreshed_reports_saved_without_delivery_promise(self):
        self.service.update_base_rule.return_value = True
        self.edit()
        self.service.update_base_rule.assert_called_once_with(42, **self.data)
        self.assertEqual(self.service.list_base_rules.call_count, 2)
        self.page._show_message.assert_called_once_with('success', '已保存')
        self.assertTrue(self.page._base_rules_loaded)

    def test_saved_but_refresh_fails_reports_saved_and_requires_check(self):
        self.service.update_base_rule.return_value = True
        self.service.list_base_rules.side_effect = [[self.rule], RuntimeError('synthetic read failure')]
        with patch('ui.Knowledge_ui.logger.warning') as log:
            self.edit()
        self.assertNotIn('synthetic read failure', str(log.call_args))
        self.service.update_base_rule.assert_called_once_with(42, **self.data)
        self.assertEqual(self.service.list_base_rules.call_count, 2)
        self.page._show_message.assert_called_with('warning', '已保存，但列表读取失败，请刷新核对。')
        self.assertFalse(self.page._base_rules_loaded)
        self.assertFalse(any(call.args[0] == 'success' for call in self.page._show_message.call_args_list))

    def test_validation_error_keeps_existing_feedback_and_does_not_reload(self):
        self.service.update_base_rule.side_effect = ValueError('处理口径不能为空')
        self.edit()
        self.service.update_base_rule.assert_called_once_with(42, **self.data)
        self.service.list_base_rules.assert_called_once_with()
        self.page._show_message.assert_called_once_with('warning', '处理口径不能为空')

    def test_uncertain_write_is_not_retried_and_does_not_log_exception_content(self):
        self.service.update_base_rule.side_effect = RuntimeError('synthetic private content')
        with patch('ui.Knowledge_ui.logger.warning') as log:
            self.edit()
        self.service.update_base_rule.assert_called_once_with(42, **self.data)
        self.service.list_base_rules.assert_called_once_with()
        self.page._show_message.assert_called_once_with(
            'warning', '保存结果未确认。请先刷新核对，修改内容可在「查看全局草稿」中复制。')
        self.assertNotIn('synthetic private content', str(log.call_args))

    def assert_edit_blocked_until_explicit_refresh(self, uncertain_write):
        rule = SimpleNamespace(id=42, section_title='示例', scenario='示例',
                               aliases='问法', answer='已核对口径', enabled=True)
        self.page._base_rules = [rule]
        self.page.base_rules_table.setRowCount(1)
        if uncertain_write:
            self.service.update_base_rule.side_effect = [RuntimeError('synthetic'), True]
            self.service.list_base_rules.side_effect = [[rule], [rule], [rule], [rule]]
        else:
            self.service.update_base_rule.return_value = True
            self.service.list_base_rules.side_effect = [[rule], RuntimeError('synthetic'), [rule], [rule], [rule]]
        with patch('ui.Knowledge_ui.BaseRuleEditDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.get_data.return_value = self.data
            dialog.return_value.get_raw_snapshot.return_value = self.data
            self.page._on_edit_base_rule(0)
            self.assertEqual(self.service.update_base_rule.call_count, 1)
            self.assertEqual(self.page.base_rules_table.rowCount(), 0)
            self.assertTrue(self.page._base_rules_refresh_required)
            reads = self.service.list_base_rules.call_count
            self.page._on_edit_base_rule(0)
            self.assertEqual(self.service.update_base_rule.call_count, 1)
            self.assertEqual(dialog.call_count, 1)
            self.assertEqual(self.service.list_base_rules.call_count, reads)
            self.page.base_rules_refresh_btn.click()
            self.assertFalse(self.page._base_rules_refresh_required)
            self.assertEqual(self.page.base_rules_table.rowCount(), 1)
            self.assertEqual(self.page.base_rules_table.item(0, 2).text(), '已核对口径')
            self.page._on_edit_base_rule(0)
            self.assertEqual(self.service.update_base_rule.call_count, 2)
            self.assertEqual(dialog.call_count, 2)

    def test_saved_then_failed_read_cannot_edit_stale_rule(self):
        self.assert_edit_blocked_until_explicit_refresh(False)

    def test_uncertain_write_cannot_edit_stale_rule(self):
        self.assert_edit_blocked_until_explicit_refresh(True)

    def test_missing_rule_keeps_existing_warning_and_refresh(self):
        self.service.update_base_rule.return_value = False
        self.edit()
        self.service.update_base_rule.assert_called_once_with(42, **self.data)
        self.assertEqual(self.service.list_base_rules.call_count, 2)
        self.page._show_message.assert_called_once_with('warning', '这条规则已不存在，请刷新后重试')


if __name__ == '__main__':
    unittest.main()
