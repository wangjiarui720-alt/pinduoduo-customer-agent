"""Isolated UI checks for rule edits during nested dialogs and store callbacks."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMessageBox, QDialog, QPlainTextEdit
from core.reception_reply_strategies import ReceptionReplyStrategyStore
from core.reception_reply_strategies import ReceptionReplyStrategyError
from ui.reception_strategy_editor import ReceptionStrategyEditorUI


class StrategyMutationReentryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = ReceptionReplyStrategyStore(Path(self.temp.name) / 'rules.json')
        self.a = self.store.save_rule({'name': '同名', 'keywords': ['甲'], 'reply': 'A saved'})
        self.b = self.store.save_rule({'name': '同名', 'keywords': ['乙'], 'reply': 'B saved'})
        self.ui = ReceptionStrategyEditorUI(SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: [])), store=self.store)
        self.ui.refresh_rules(select_id=self.a['id'])

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def select(self, rule_id):
        for row in range(self.ui.rule_list.count()):
            item = self.ui.rule_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == rule_id:
                self.ui.rule_list.setCurrentItem(item)
                return
        self.fail('rule not present')

    def select_b_and_edit(self):
        self.select(self.b['id'])
        self.ui.reply_edit.setPlainText('B draft')

    def assert_b_after_refresh(self):
        self.assertEqual(self.ui._current_id, self.b['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B draft')
        self.assertIn('请刷新', self.ui.status.text())
        self.assertTrue(self.ui.refresh_rules())
        self.select(self.b['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B draft')

    def test_delete_confirmation_switch_preserves_new_rule_and_writes_nothing(self):
        self.ui.reply_edit.setPlainText('A draft')
        before = self.store.path.read_bytes()
        def confirm(*_):
            self.select_b_and_edit()
            return QMessageBox.StandardButton.Yes
        with patch.object(QMessageBox, 'question', side_effect=confirm):
            self.assertFalse(self.ui.delete_rule())
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B draft')
        self.select(self.a['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A draft')

    def test_delete_rechecks_external_same_uuid_change(self):
        def confirm(*_):
            updated = dict(self.a, reply='external change')
            self.store.save_rule(updated)
            return QMessageBox.StandardButton.Yes
        with patch.object(QMessageBox, 'question', side_effect=confirm):
            self.assertFalse(self.ui.delete_rule())
        self.assertEqual(next(x for x in self.store.list_rules() if x['id'] == self.a['id'])['reply'], 'external change')
        self.assertIn('未删除', self.ui.status.text())

    def test_delete_confirmation_reselect_original_is_still_stale(self):
        before = self.store.path.read_bytes()
        def confirm(*_):
            self.select(self.b['id'])
            self.select(self.a['id'])
            return QMessageBox.StandardButton.Yes
        with patch.object(QMessageBox, 'question', side_effect=confirm):
            self.assertFalse(self.ui.delete_rule())
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_delete_precheck_read_failure_never_deletes(self):
        before = self.store.path.read_bytes()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
             patch.object(self.store, 'list_rules', side_effect=ReceptionReplyStrategyError('read failed')), \
             patch.object(self.store, 'delete_rule') as delete:
            self.assertFalse(self.ui.delete_rule())
        delete.assert_not_called()
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_delete_refuses_duplicate_current_identifiers(self):
        self.ui._rules.append(dict(self.a))
        before = self.store.path.read_bytes()
        with patch.object(QMessageBox, 'question') as question:
            self.assertFalse(self.ui.delete_rule())
        question.assert_not_called()
        self.assertEqual(self.store.path.read_bytes(), before)

    def test_save_callback_switch_preserves_other_draft(self):
        self.ui.reply_edit.setPlainText('A submitted')
        original = self.store.save_rule
        def write(rule):
            saved = original(rule)
            self.select_b_and_edit()
            return saved
        with patch.object(self.store, 'save_rule', side_effect=write) as call:
            self.assertTrue(self.ui.save_rule())
        self.assertEqual(call.call_count, 1)
        self.assertEqual(next(x for x in self.store.list_rules() if x['id'] == self.a['id'])['reply'], 'A submitted')
        self.assert_b_after_refresh()

    def test_saved_and_toggled_rules_warn_that_reception_may_pause(self):
        calls = []
        self.ui.rules_changed.connect(lambda: calls.append('changed'))
        self.ui.reply_edit.setPlainText('修改后的规则')
        self.assertTrue(self.ui.save_rule())
        self.assertIn('可能暂停接待', self.ui.status.text())
        self.assertNotIn('开关保持不变', self.ui.status.text())
        self.assertTrue(self.ui.toggle_rule())
        self.assertIn('可能暂停接待', self.ui.status.text())
        self.assertNotIn('开关保持不变', self.ui.status.text())
        self.assertEqual(calls, ['changed', 'changed'])

    def test_delete_warns_that_reception_may_pause(self):
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(self.ui.delete_rule())
        self.assertIn('可能暂停接待', self.ui.status.text())
        self.assertIn('逐店核对', self.ui.status.text())

    def test_save_reread_selection_change_preserves_new_draft(self):
        self.ui.reply_edit.setPlainText('A submitted')
        original = self.store.list_rules
        seen = []
        def read():
            rules = original()
            if not seen:
                seen.append(True)
                self.select_b_and_edit()
            return rules
        with patch.object(self.store, 'list_rules', side_effect=read), \
                patch.object(self.store, 'save_rule', wraps=self.store.save_rule) as write:
            self.assertFalse(self.ui.save_rule())
            write.assert_called_once()
        self.assertIn('规则已写入', self.ui.status.text())
        self.assertFalse(self.ui.save_button.isEnabled())
        self.assert_b_after_refresh()
        rules = {rule['id']: rule for rule in self.store.list_rules()}
        self.assertEqual(rules[self.a['id']]['reply'], 'A submitted')
        self.assertEqual(rules[self.b['id']]['reply'], 'B saved')

    def test_toggle_scope_reread_preserves_new_selection_and_draft(self):
        registry = self.ui.native_host.registry
        original = registry.list_sessions
        seen = []
        def read():
            sessions = original()
            if not seen:
                seen.append(True)
                self.select_b_and_edit()
            return sessions
        with patch.object(registry, 'list_sessions', side_effect=read), \
                patch.object(self.store, 'set_enabled', wraps=self.store.set_enabled) as write:
            self.assertFalse(self.ui.toggle_rule())
            write.assert_called_once()
        self.assertIn('规则启停状态已写入', self.ui.status.text())
        self.assertFalse(self.ui.toggle_button.isEnabled())
        self.assert_b_after_refresh()
        self.assertTrue(next(rule for rule in self.store.list_rules() if rule['id'] == self.a['id'])['enabled'])

    def test_save_scope_reread_same_rule_edit_remains_draft(self):
        self.ui.reply_edit.setPlainText('A submitted')
        registry = self.ui.native_host.registry
        original = registry.list_sessions
        seen = []
        def read():
            sessions = original()
            if not seen:
                seen.append(True)
                self.ui.reply_edit.setPlainText('A newer draft')
            return sessions
        with patch.object(registry, 'list_sessions', side_effect=read):
            self.assertFalse(self.ui.save_rule())
        self.assertEqual(self.ui._current_id, self.a['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A newer draft')
        self.assertEqual(self.ui._drafts[self.a['id']]['reply'], 'A newer draft')
        self.assertIn('规则已写入', self.ui.status.text())
        self.assertTrue(self.ui.refresh_rules())
        self.select(self.a['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A newer draft')
        self.assertEqual(next(rule for rule in self.store.list_rules() if rule['id'] == self.a['id'])['reply'], 'A submitted')

    def test_delete_callback_switch_preserves_other_draft(self):
        original = self.store.delete_rule
        def write(rule_id):
            original(rule_id)
            self.select_b_and_edit()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
             patch.object(self.store, 'delete_rule', side_effect=write) as call:
            self.assertTrue(self.ui.delete_rule())
        self.assertEqual(call.call_count, 1)
        self.assertNotIn(self.a['id'], {x['id'] for x in self.store.list_rules()})
        self.assert_b_after_refresh()

    def test_toggle_callback_switch_preserves_other_draft(self):
        original = self.store.set_enabled
        def write(rule_id, value):
            saved = original(rule_id, value)
            self.select_b_and_edit()
            return saved
        with patch.object(self.store, 'set_enabled', side_effect=write):
            self.assertTrue(self.ui.toggle_rule())
        self.assertTrue(next(x for x in self.store.list_rules() if x['id'] == self.a['id'])['enabled'])
        self.assert_b_after_refresh()

    def test_signal_callback_switch_preserves_other_draft_and_rejects_nested_write(self):
        self.ui.reply_edit.setPlainText('A submitted')
        outcomes = []
        def changed():
            self.select_b_and_edit()
            outcomes.append(self.ui.save_rule())
        self.ui.rules_changed.connect(changed)
        self.assertTrue(self.ui.save_rule())
        self.ui.rules_changed.disconnect(changed)
        self.assertEqual(outcomes, [False])
        self.assertEqual(next(x for x in self.store.list_rules() if x['id'] == self.b['id'])['reply'], 'B saved')
        self.assert_b_after_refresh()

    def test_unexpected_write_error_is_unconfirmed_and_not_retried(self):
        original = self.store.save_rule
        def write_then_raise(rule):
            original(rule)
            self.select_b_and_edit()
            raise RuntimeError('result lost')
        with patch.object(self.store, 'save_rule', side_effect=write_then_raise) as call:
            self.assertFalse(self.ui.save_rule())
        self.assertEqual(call.call_count, 1)
        self.assertIn('未确认', self.ui.status.text())
        self.assertFalse(self.ui.save_button.isEnabled())
        self.assert_b_after_refresh()

    def test_save_same_rule_late_edit_remains_a_draft_after_refresh(self):
        self.ui.reply_edit.setPlainText('A submitted')
        original = self.store.save_rule
        def write(rule):
            saved = original(rule)
            self.ui.reply_edit.setPlainText('A later draft')
            return saved
        with patch.object(self.store, 'save_rule', side_effect=write):
            self.assertTrue(self.ui.save_rule())
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A later draft')
        self.assertTrue(self.ui.refresh_rules())
        self.select(self.a['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A later draft')
        self.assertEqual(next(x for x in self.store.list_rules() if x['id'] == self.a['id'])['reply'], 'A submitted')

    def test_saved_signal_same_rule_late_edit_remains_a_draft(self):
        self.ui.reply_edit.setPlainText('A submitted')
        def changed():
            self.ui.reply_edit.setPlainText('after signal edit')
        self.ui.rules_changed.connect(changed)
        self.assertTrue(self.ui.save_rule())
        self.ui.rules_changed.disconnect(changed)
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'after signal edit')
        self.assertIn('请刷新', self.ui.status.text())
        self.assertTrue(self.ui.refresh_rules())
        self.select(self.a['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'after signal edit')
        self.assertEqual(next(x for x in self.store.list_rules() if x['id'] == self.a['id'])['reply'], 'A submitted')

    def test_new_rule_save_callback_keeps_other_draft_without_duplicate(self):
        self.ui.new_rule()
        self.ui.name_edit.setText('new rule')
        self.ui.keywords_edit.setPlainText('hello')
        self.ui.reply_edit.setPlainText('new reply')
        original = self.store.save_rule
        def write(rule):
            saved = original(rule)
            self.select_b_and_edit()
            return saved
        with patch.object(self.store, 'save_rule', side_effect=write) as call:
            self.assertTrue(self.ui.save_rule())
        self.assertEqual(call.call_count, 1)
        self.assertEqual(len(self.store.list_rules()), 3)
        self.assertNotIn(None, self.ui._drafts)
        self.assert_b_after_refresh()

    def test_service_unconfirmed_error_disables_retry_until_refresh(self):
        with patch.object(self.store, 'save_rule', side_effect=ReceptionReplyStrategyError('回复规则保存失败，未确认写入')):
            self.assertFalse(self.ui.save_rule())
        self.assertTrue(self.ui._read_error)
        self.assertIn('未确认', self.ui.status.text())
        self.assertIn('规则可能已变更，本次未发出变更通知', self.ui.status.text())
        self.assertFalse(self.ui.save_button.isEnabled())

    def test_delete_confirmation_reports_loss_of_target_draft(self):
        self.ui.reply_edit.setPlainText('A draft')
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No) as question:
            self.assertFalse(self.ui.delete_rule())
        self.assertIn('未保存草稿', question.call_args.args[2])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A draft')

    def test_deleted_rule_late_edits_remain_recoverable_after_refresh(self):
        self.ui.new_rule()
        self.ui.name_edit.setText('existing new draft')
        self.select(self.a['id'])
        original = self.store.delete_rule
        def write(rule_id):
            original(rule_id)
            self.ui.reply_edit.setPlainText('late A draft')
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
             patch.object(self.store, 'delete_rule', side_effect=write):
            self.assertTrue(self.ui.delete_rule())
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'late A draft')
        self.assertTrue(self.ui.refresh_rules())
        self.assertIn(self.a['id'], self.ui._orphaned_drafts)
        self.assertEqual(self.ui._drafts[None]['name'], 'existing new draft')
        def inspect(dialog):
            text = dialog.findChild(QPlainTextEdit).toPlainText()
            self.assertIn('late A draft', text)
            self.assertIn(self.a['id'], text)
            return QDialog.DialogCode.Accepted
        with patch.object(QDialog, 'exec', inspect):
            self.ui._show_orphaned_drafts()

    def test_deleted_rule_late_edits_survive_switch_to_another_rule(self):
        self.ui.reply_edit.setPlainText('original A draft')
        original = self.store.delete_rule
        def write(rule_id):
            original(rule_id)
            self.ui.reply_edit.setPlainText('late A draft')
            self.select_b_and_edit()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
             patch.object(self.store, 'delete_rule', side_effect=write):
            self.assertTrue(self.ui.delete_rule())
        self.assertEqual(self.ui._drafts[self.a['id']]['reply'], 'late A draft')
        self.assert_b_after_refresh()
        self.assertIn(self.a['id'], self.ui._orphaned_drafts)


if __name__ == '__main__':
    unittest.main()
