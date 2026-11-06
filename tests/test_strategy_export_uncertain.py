"""Export result and modal reentry checks using only temporary files."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6 import sip
from PyQt6.QtWidgets import QApplication, QFileDialog

from core.reception_reply_strategies import ReceptionReplyStrategyError, ReceptionReplyStrategyStore
from ui.reception_strategy_editor import ReceptionStrategyEditorUI


class StrategyExportUncertainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = ReceptionReplyStrategyStore(self.root / 'rules.json')
        self.rule = self.store.save_rule({'name': '示例', 'keywords': ['咨询'], 'reply': '已保存内容'})
        host = SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: []))
        self.ui = ReceptionStrategyEditorUI(host, store=self.store)
        self.ui.refresh_rules(select_id=self.rule['id'])
        self.ui.reply_edit.setPlainText('未保存草稿')
        self.before = self.store.path.read_bytes()
        self.changed = Mock()
        self.ui.rules_changed.connect(self.changed)
        self.target = self.root / 'export.json'

    def tearDown(self):
        if not sip.isdeleted(self.ui):
            self.ui.close()
            self.ui.deleteLater()
        self.app.processEvents()

    def test_write_then_unconfirmed_does_not_report_failure_or_lock_rule_store(self):
        original = self.store.export_rules
        def write_then_raise(path):
            original(path)
            raise ReceptionReplyStrategyError('回复规则保存失败，未确认写入；请检查文件权限或磁盘')
        with patch.object(self.store, 'export_rules', side_effect=write_then_raise):
            self.assertFalse(self.ui.export_rules(path=self.target))
        self.assertEqual(json.loads(self.target.read_text(encoding='utf-8'))['rules'][0]['reply'], '已保存内容')
        self.assertIn('结果未确认', self.ui.status.text())
        self.assertIn('可能已写入或替换', self.ui.status.text())
        self.assertNotIn(str(self.target), self.ui.status.text())
        self.assertFalse(self.ui._read_error)
        self.assertTrue(self.ui.export_button.isEnabled())
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存草稿')
        self.changed.assert_not_called()

    def test_unexpected_exception_after_write_is_unconfirmed(self):
        original = self.store.export_rules
        def write_then_raise(path):
            original(path)
            raise RuntimeError('private exception detail')
        with patch.object(self.store, 'export_rules', side_effect=write_then_raise):
            self.assertFalse(self.ui.export_rules(path=self.target))
        self.assertTrue(self.target.exists())
        self.assertIn('结果未确认', self.ui.status.text())
        self.assertNotIn('private exception detail', self.ui.status.text())
        self.assertFalse(self.ui._read_error)

    def test_confirmed_rejection_keeps_existing_rule_file(self):
        self.assertFalse(self.ui.export_rules(path=self.store.path))
        self.assertIn('不能覆盖', self.ui.status.text())
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertFalse(self.ui._read_error)
        self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存草稿')
        self.assertTrue(self.ui.export_rules(path=self.target))
        self.assertTrue(self.target.exists())
        self.assertEqual(self.store.path.read_bytes(), self.before)

    def test_cancelled_chooser_releases_lock_without_writing(self):
        with patch.object(QFileDialog, 'getSaveFileName', return_value=('', '')):
            self.assertFalse(self.ui.export_rules())
        self.assertFalse(self.ui._mutation_in_flight)
        self.assertFalse(self.target.exists())
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertTrue(self.ui.export_rules(path=self.target))

    def test_modal_reentry_cannot_export_or_save(self):
        nested = self.root / 'nested.json'
        def chooser(*_args):
            self.assertFalse(self.ui.export_rules(path=nested))
            self.assertFalse(self.ui.save_rule())
            self.assertFalse(self.ui.import_rules(path=nested))
            self.assertFalse(self.ui.toggle_rule())
            self.assertFalse(self.ui.delete_rule())
            return str(self.target), ''
        with patch.object(QFileDialog, 'getSaveFileName', side_effect=chooser):
            self.assertTrue(self.ui.export_rules())
        self.assertFalse(nested.exists())
        self.assertTrue(self.target.exists())
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存草稿')
        self.changed.assert_not_called()

    def test_editor_changes_in_chooser_cancel_before_writing_and_keep_draft(self):
        def chooser(*_args):
            self.ui.reply_edit.setPlainText('选择文件期间的新草稿')
            return str(self.target), ''
        with patch.object(QFileDialog, 'getSaveFileName', side_effect=chooser):
            self.assertFalse(self.ui.export_rules())
        self.assertFalse(self.target.exists())
        self.assertIn('未导出', self.ui.status.text())
        self.assertEqual(self.ui.reply_edit.toPlainText(), '选择文件期间的新草稿')
        self.assertEqual(self.ui._drafts[self.rule['id']]['reply'], '选择文件期间的新草稿')

    def test_read_failure_while_chooser_open_does_not_write(self):
        def chooser(*_args):
            self.ui._read_error = True
            return str(self.target), ''
        with patch.object(QFileDialog, 'getSaveFileName', side_effect=chooser):
            self.assertFalse(self.ui.export_rules())
        self.assertFalse(self.target.exists())
        self.assertIn('未导出', self.ui.status.text())

    def test_edit_during_export_keeps_new_draft_and_reports_actual_write(self):
        original = self.store.export_rules
        def write_then_edit(path):
            count = original(path)
            self.ui.reply_edit.setPlainText('导出期间的新草稿')
            return count
        with patch.object(self.store, 'export_rules', side_effect=write_then_edit):
            self.assertTrue(self.ui.export_rules(path=self.target))
        self.assertEqual(json.loads(self.target.read_text(encoding='utf-8'))['rules'][0]['reply'], '已保存内容')
        self.assertEqual(self.ui._drafts[self.rule['id']]['reply'], '导出期间的新草稿')
        self.assertIn('已导出', self.ui.status.text())
        self.assertIn('已变化', self.ui.status.text())
        self.assertEqual(self.store.path.read_bytes(), self.before)

    def test_page_destroyed_in_chooser_does_not_write(self):
        def chooser(*_args):
            sip.delete(self.ui)
            return str(self.target), ''
        with patch.object(QFileDialog, 'getSaveFileName', side_effect=chooser):
            self.assertFalse(self.ui.export_rules())
        self.assertFalse(self.target.exists())
        self.assertEqual(self.store.path.read_bytes(), self.before)

    def test_page_destroyed_after_export_does_not_touch_deleted_widgets(self):
        original = self.store.export_rules
        def write_then_close(path):
            count = original(path)
            sip.delete(self.ui)
            return count
        with patch.object(self.store, 'export_rules', side_effect=write_then_close):
            self.assertTrue(self.ui.export_rules(path=self.target))
        self.assertTrue(self.target.exists())
        self.assertEqual(self.store.path.read_bytes(), self.before)


if __name__ == '__main__':
    unittest.main()
