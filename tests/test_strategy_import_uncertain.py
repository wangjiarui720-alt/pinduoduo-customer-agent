"""Rule import must distinguish known rejection from uncertain writes."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QFileDialog
from core.reception_reply_strategies import ReceptionReplyStrategyError, ReceptionReplyStrategyStore
from ui.reception_strategy_editor import ReceptionStrategyEditorUI


class StrategyImportUncertainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.store = ReceptionReplyStrategyStore(root / 'rules.json')
        self.a = self.store.save_rule({'name': 'A', 'keywords': ['甲'], 'reply': 'A saved'})
        self.b = self.store.save_rule({'name': 'B', 'keywords': ['乙'], 'reply': 'B saved'})
        source = ReceptionReplyStrategyStore(root / 'source.json')
        source.save_rule({'name': 'incoming', 'keywords': ['新'], 'reply': '新规则'})
        self.exchange = root / 'exchange.json'
        source.export_rules(self.exchange)
        host = SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: []))
        self.ui = ReceptionStrategyEditorUI(host, store=self.store)
        self.ui.refresh_rules(select_id=self.a['id'])
        self.ui.reply_edit.setPlainText('A draft')
        self.changed = Mock()
        self.ui.rules_changed.connect(self.changed)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()

    def select(self, rule_id):
        for row in range(self.ui.rule_list.count()):
            if self.ui.rule_list.item(row).data(Qt.ItemDataRole.UserRole) == rule_id:
                self.ui.rule_list.setCurrentRow(row)
                return
        self.fail('rule not visible')

    def test_manual_refresh_does_not_replace_edit_made_during_read(self):
        original = self.store.list_rules
        def read():
            result = original()
            self.ui.reply_edit.setPlainText('读取期间的新草稿')
            return result
        with patch.object(self.store, 'list_rules', side_effect=read):
            self.assertFalse(self.ui.refresh_rules())
        self.assertEqual(self.ui.reply_edit.toPlainText(), '读取期间的新草稿')
        self.assertEqual(self.ui._drafts[self.a['id']]['reply'], '读取期间的新草稿')
        self.assertTrue(self.ui._read_error)

    def test_manual_refresh_preserves_new_selection_even_when_read_fails(self):
        def read():
            self.select(self.b['id'])
            self.ui.reply_edit.setPlainText('另一规则的新草稿')
            raise ReceptionReplyStrategyError('synthetic')
        with patch.object(self.store, 'list_rules', side_effect=read):
            self.assertFalse(self.ui.refresh_rules())
        self.assertEqual(self.ui._current_id, self.b['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), '另一规则的新草稿')
        self.assertEqual(self.ui._drafts[self.b['id']]['reply'], '另一规则的新草稿')
        self.assertFalse(self.ui.save_button.isEnabled())

    def test_manual_refresh_preserves_edit_made_during_shop_scope_read(self):
        def read_scopes():
            self.ui.reply_edit.setPlainText('店铺范围读取期间的草稿')
            return []
        with patch.object(self.ui.native_host.registry, 'list_sessions', side_effect=read_scopes):
            self.assertFalse(self.ui.refresh_rules())
        self.assertEqual(self.ui._drafts[self.a['id']]['reply'], '店铺范围读取期间的草稿')
        self.assertEqual(self.ui.reply_edit.toPlainText(), '店铺范围读取期间的草稿')
        self.assertFalse(self.ui.save_button.isEnabled())

    def test_write_then_unconfirmed_blocks_retry_preserves_draft(self):
        original = self.store._write
        def write_then_error(rules):
            original(rules)
            raise ReceptionReplyStrategyError('回复规则保存失败，未确认写入')
        with patch.object(self.store, '_write', side_effect=write_then_error) as writer:
            self.assertFalse(self.ui.import_rules(path=self.exchange))
            self.assertEqual(len(self.store.list_rules()), 3)
            self.assertEqual(writer.call_count, 1)
            self.assertIn('结果未确认', self.ui.status.text())
            self.assertIn('接待状态请另行核对', self.ui.status.text())
            self.assertIn('规则可能已变更，本次未发出变更通知', self.ui.status.text())
            self.assertFalse(self.ui.import_button.isEnabled())
            self.assertFalse(self.ui.save_button.isEnabled())
            self.assertFalse(self.ui.import_rules(path=self.exchange))
            self.assertEqual(writer.call_count, 1)
        self.changed.assert_not_called()
        self.assertTrue(self.ui.refresh_rules(select_id=self.a['id']))
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A draft')

    def test_scope_reread_after_import_preserves_new_selection_and_draft(self):
        registry = self.ui.native_host.registry
        original = registry.list_sessions
        seen = []
        def read():
            sessions = original()
            if not seen:
                seen.append(True)
                self.select(self.b['id'])
                self.ui.reply_edit.setPlainText('B newer draft')
            return sessions
        with patch.object(registry, 'list_sessions', side_effect=read), \
                patch.object(self.store, 'import_rules', wraps=self.store.import_rules) as write:
            self.assertFalse(self.ui.import_rules(path=self.exchange))
            write.assert_called_once()
        self.assertEqual(len(self.store.list_rules()), 3)
        self.assertEqual(self.ui._current_id, self.b['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B newer draft')
        self.assertEqual(self.ui._drafts[self.b['id']]['reply'], 'B newer draft')
        self.assertIn('规则已导入', self.ui.status.text())
        self.assertFalse(self.ui.import_button.isEnabled())
        self.assertTrue(self.ui.refresh_rules())
        self.select(self.b['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B newer draft')
        self.changed.assert_called_once_with()

    def test_bad_exchange_is_known_rejection_and_keeps_controls(self):
        self.exchange.write_text('invalid json', encoding='utf-8')
        before = self.store.path.read_bytes()
        self.assertFalse(self.ui.import_rules(path=self.exchange))
        self.assertIn('导入失败', self.ui.status.text())
        self.assertFalse(self.ui._read_error)
        self.assertTrue(self.ui.import_button.isEnabled())
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A draft')
        self.changed.assert_not_called()

    def test_unknown_exception_is_uncertain_without_duplicate_notification(self):
        with patch.object(self.store, 'import_rules', side_effect=RuntimeError('unexpected')):
            self.assertFalse(self.ui.import_rules(path=self.exchange))
        self.assertIn('结果未确认', self.ui.status.text())
        self.assertFalse(self.ui.import_button.isEnabled())
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A draft')
        self.changed.assert_not_called()

    def test_overview_actions_after_unconfirmed_never_write(self):
        original = self.store._write
        def write_then_error(rules):
            original(rules)
            raise ReceptionReplyStrategyError('未确认写入')
        with patch.object(self.store, '_write', side_effect=write_then_error):
            self.assertFalse(self.ui.import_rules(path=self.exchange))
        with patch.object(self.store, 'set_enabled') as toggle, \
             patch.object(self.store, 'delete_rule') as delete, \
             patch.object(self.store, 'save_rule') as save:
            self.ui._overview_edit(self.b['id'])
            self.ui._overview_delete(self.b['id'])
            self.ui._overview_toggle(self.b['id'])
            toggle.assert_not_called()
            delete.assert_not_called()
            save.assert_not_called()
        self.assertEqual(self.ui._drafts[self.a['id']]['reply'], 'A draft')
        self.assertTrue(self.ui.refresh_button.isEnabled())
        self.assertTrue(self.ui.refresh_rules(select_id=self.a['id']))
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A draft')

    def test_changed_selection_during_file_dialog_does_not_import(self):
        before = self.store.path.read_bytes()
        def choose(*_args):
            self.select(self.b['id'])
            self.ui.reply_edit.setPlainText('B draft')
            return str(self.exchange), ''
        with patch.object(QFileDialog, 'getOpenFileName', side_effect=choose):
            self.assertFalse(self.ui.import_rules())
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B draft')
        self.assertIn('未导入', self.ui.status.text())
        self.changed.assert_not_called()

    def test_import_store_reentry_preserves_new_selection_and_notifies_once(self):
        original = self.store.import_rules
        def reenter(path):
            imported = original(path)
            self.select(self.b['id'])
            self.ui.reply_edit.setPlainText('B draft')
            self.assertFalse(self.ui.import_rules(path=path))
            return imported
        with patch.object(self.store, 'import_rules', side_effect=reenter) as importer:
            self.assertTrue(self.ui.import_rules(path=self.exchange))
        self.assertEqual(importer.call_count, 1)
        self.changed.assert_called_once_with()
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B draft')
        self.assertEqual(self.ui._current_id, self.b['id'])
        self.assertIn('规则已导入', self.ui.status.text())
        self.assertFalse(self.ui.import_button.isEnabled())
        self.assertTrue(self.ui.refresh_rules(select_id=self.b['id']))
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B draft')
        self.select(self.a['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A draft')

    def test_notification_reentry_preserves_same_rule_new_edit(self):
        def edit():
            self.ui.reply_edit.setPlainText('A newer draft')
        self.ui.rules_changed.connect(edit)
        self.addCleanup(lambda: self.ui.rules_changed.disconnect(edit))
        self.assertTrue(self.ui.import_rules(path=self.exchange))
        self.changed.assert_called_once_with()
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A newer draft')
        self.assertTrue(self.ui._read_error)
        self.assertTrue(self.ui.refresh_rules(select_id=self.a['id']))
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A newer draft')

    def test_successful_import_warns_reception_may_pause(self):
        self.assertTrue(self.ui.import_rules(path=self.exchange))
        self.changed.assert_called_once_with()
        self.assertIn('可能暂停接待', self.ui.status.text())
        self.assertIn('逐店核对', self.ui.status.text())

    def test_clearing_search_reentry_preserves_new_selection(self):
        self.ui.search.setText('A')
        def choose_when_cleared(text):
            if not text:
                self.select(self.b['id'])
                self.ui.reply_edit.setPlainText('B from search callback')
        self.ui.search.textChanged.connect(choose_when_cleared)
        self.addCleanup(lambda: self.ui.search.textChanged.disconnect(choose_when_cleared))
        self.assertTrue(self.ui.import_rules(path=self.exchange))
        self.changed.assert_called_once_with()
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B from search callback')
        self.assertIn('清除筛选期间', self.ui.status.text())
        self.assertTrue(self.ui._read_error)
        self.assertTrue(self.ui.refresh_rules(select_id=self.b['id']))
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B from search callback')

    def test_read_reentry_after_import_preserves_new_selection(self):
        original = self.store.list_rules
        def read_and_change():
            self.select(self.b['id'])
            self.ui.reply_edit.setPlainText('B after import')
            return original()
        with patch.object(self.store, 'list_rules', side_effect=read_and_change):
            self.assertFalse(self.ui.import_rules(path=self.exchange))
        self.assertEqual(len(self.store.list_rules()), 3)
        self.changed.assert_called_once_with()
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B after import')
        self.assertIn('读取列表期间', self.ui.status.text())
        self.assertTrue(self.ui._read_error)
        self.assertTrue(self.ui.refresh_rules(select_id=self.b['id']))
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B after import')

    def test_read_error_after_success_reports_write_without_losing_draft(self):
        with patch.object(self.store, 'list_rules', side_effect=ReceptionReplyStrategyError('读取失败')):
            self.assertFalse(self.ui.import_rules(path=self.exchange))
        self.assertEqual(len(self.store.list_rules()), 3)
        self.changed.assert_called_once_with()
        self.assertIn('规则已导入', self.ui.status.text())
        self.assertTrue(self.ui._read_error)
        self.assertTrue(self.ui.refresh_rules(select_id=self.a['id']))
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A draft')

    def test_unexpected_read_error_after_success_disables_retry(self):
        with patch.object(self.store, 'list_rules', side_effect=RuntimeError('unexpected')):
            self.assertFalse(self.ui.import_rules(path=self.exchange))
        self.assertEqual(len(self.store.list_rules()), 3)
        self.changed.assert_called_once_with()
        self.assertIn('规则已导入', self.ui.status.text())
        self.assertFalse(self.ui.import_button.isEnabled())
        self.assertTrue(self.ui.refresh_rules(select_id=self.a['id']))
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A draft')

    def test_reentrant_read_error_preserves_new_selection_and_draft(self):
        def read_and_fail():
            self.select(self.b['id'])
            self.ui.reply_edit.setPlainText('B after read failure')
            raise ReceptionReplyStrategyError('读取失败')
        with patch.object(self.store, 'list_rules', side_effect=read_and_fail):
            self.assertFalse(self.ui.import_rules(path=self.exchange))
        self.assertEqual(len(self.store.list_rules()), 3)
        self.changed.assert_called_once_with()
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B after read failure')
        self.assertIn('读取失败且编辑内容或选择已变化', self.ui.status.text())
        self.assertTrue(self.ui.refresh_rules(select_id=self.b['id']))
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'B after read failure')


if __name__ == '__main__':
    unittest.main()
