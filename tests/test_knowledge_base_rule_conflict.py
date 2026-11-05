"""Global rule conflict and memory drafts; isolated synthetic data."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog, QTableWidgetItem
from ui.Knowledge_ui import KnowledgeUI, BaseRuleEditDialog


def rule(rule_id=42, answer='旧口径', updated_at='v1'):
    return SimpleNamespace(id=rule_id, scenario='场景', section_title='分类', aliases='问法',
                           answer=answer, enabled=True, updated_at=updated_at)


class BaseRuleConflictTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = []
        self.original = rule()
        self.service.list_base_rules.return_value = [self.original]
        self.service.update_base_rule.return_value = True
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
                patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._show_message = Mock()
        self.page._switch_to_base_rules_tab()
        self.service.list_base_rules.reset_mock()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def accept(self, callback=None):
        def perform(dialog):
            dialog.scenario_edit.setText('  场景草稿  ')
            dialog.aliases_edit.setPlainText('  问法\n  第二行  ')
            dialog.answer_edit.setPlainText('  回答草稿  ')
            dialog.enabled_cb.setChecked(False)
            if callback:
                callback()
            return QDialog.DialogCode.Accepted
        def create(rule_obj, parent):
            dialog = BaseRuleEditDialog(rule_obj, parent)
            dialog.exec = lambda: perform(dialog)
            return dialog
        with patch('ui.Knowledge_ui.BaseRuleEditDialog', side_effect=create):
            self.page._on_edit_base_rule(0)

    def assert_raw_draft(self, state):
        self.assertEqual(len(self.page._base_rule_drafts), 1)
        item = self.page._base_rule_drafts[0]
        self.assertEqual(item['rule_id'], 42)
        self.assertEqual(item['state'], state)
        self.assertEqual(item['snapshot'], dict(scenario='  场景草稿  ', aliases='  问法\n  第二行  ',
                                                answer='  回答草稿  ', enabled=False))

    def test_read_failure_during_modal_preserves_unsubmitted_draft(self):
        self.accept(lambda: self.page._invalidate_base_rules('读取失败'))
        self.service.update_base_rule.assert_not_called()
        self.assert_raw_draft('未提交')

    def test_reordered_unchanged_rule_updates_original_id_once(self):
        other = rule(99, '其他规则')
        self.service.list_base_rules.return_value = [other, self.original]
        self.accept()
        self.service.update_base_rule.assert_called_once_with(42, scenario='场景草稿', aliases='问法\n  第二行',
                                                              answer='回答草稿', enabled=False)
        self.assertEqual(self.page._base_rule_drafts, [])

    def test_changed_missing_duplicate_and_revision_change_do_not_write(self):
        variants = [[rule(answer='更新口径')], [], [self.original, self.original], [rule(updated_at='v2')]]
        for rows in variants:
            with self.subTest(rows=rows):
                self.page._base_rules = [self.original]
                self.page._base_rules_refresh_required = False
                self.page.base_rules_table.setRowCount(1)
                item = QTableWidgetItem('分类')
                item.setData(Qt.ItemDataRole.UserRole, 42)
                self.page.base_rules_table.setItem(0, 0, item)
                self.page._base_rule_drafts.clear()
                self.service.list_base_rules.return_value = rows
                self.accept()
                self.service.update_base_rule.assert_not_called()
                self.assert_raw_draft('未提交')

    def test_prewrite_read_error_preserves_draft_and_blocks_write(self):
        self.service.list_base_rules.side_effect = RuntimeError('fixture')
        self.accept()
        self.service.update_base_rule.assert_not_called()
        self.assertTrue(self.page._base_rules_refresh_required)
        self.assert_raw_draft('未提交')

    def test_uncertain_write_preserves_draft_without_retry(self):
        self.service.update_base_rule.side_effect = RuntimeError('fixture private')
        with patch('ui.Knowledge_ui.logger.warning') as log:
            self.accept()
        self.service.update_base_rule.assert_called_once()
        self.assertNotIn('fixture private', str(log.call_args))
        self.assert_raw_draft('结果未确认')

    def test_validation_failure_preserves_draft_and_warning(self):
        self.service.update_base_rule.side_effect = ValueError('答案不能为空')
        self.accept()
        self.service.update_base_rule.assert_called_once()
        self.page._show_message.assert_called_with('warning', '答案不能为空')
        self.assert_raw_draft('未提交')

    def test_draft_viewer_requires_explicit_copy_and_preserves_raw(self):
        self.page._save_base_rule_draft(42, dict(scenario='  场景  ', aliases='  问\n答  ',
                                                 answer='  口径  ', enabled=False), '未提交')
        with patch('ui.Knowledge_ui.QApplication.clipboard') as clipboard:
            viewer = self.page._create_base_rule_drafts_dialog()
            clipboard.assert_not_called()
            self.assertIn('  问\n答  ', viewer.draft_preview.toPlainText())
            self.assertIn('启用：否', viewer.draft_preview.toPlainText())
            viewer.copy_button.click()
            clipboard.return_value.setText.assert_called_once_with(viewer.draft_preview.toPlainText())
            viewer.close()

    def test_cancel_does_not_create_draft_or_write(self):
        with patch.object(BaseRuleEditDialog, 'exec', return_value=QDialog.DialogCode.Rejected):
            self.page._on_edit_base_rule(0)
        self.service.update_base_rule.assert_not_called()
        self.assertEqual(self.page._base_rule_drafts, [])


if __name__ == '__main__':
    unittest.main()
