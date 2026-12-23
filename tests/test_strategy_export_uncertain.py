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
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication, QFileDialog, QMessageBox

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

    def test_excel_export_uses_saved_rules_and_keeps_official_ids_as_text(self):
        from openpyxl import load_workbook

        shop_id = '0008844771155993311'
        goods_id = '9876543210987654321'
        rule = self.store.save_rule({
            'name': '限定商品', 'enabled': True, 'priority': 18, 'platform': 'douyin',
            'shop_id': shop_id, 'goods_ids': [goods_id], 'match_mode': 'regex',
            'turn_scope': 'followup', 'handoff': True, 'keywords': ['^外套\\s*尺码$'],
            'excluded_keywords': ['不用\n办理'], 'reply': '=请先核对订单',
        })
        self.ui.refresh_rules(select_id=rule['id'])
        self.ui.reply_edit.setPlainText('另一份未保存草稿')
        before = self.store.path.read_bytes()
        target = self.root / '策略.xlsx'
        finished = QSignalSpy(self.ui._excel_export_finished)
        with patch.object(QFileDialog, 'getSaveFileName',
                          return_value=(str(target.with_suffix('')), 'Excel 策略清单 (*.xlsx)')):
            self.ui.export_button.click()
        self.assertFalse(self.ui.export_button.isEnabled())
        self.assertTrue(len(finished) or finished.wait(5000))
        # The worker signal precedes the queued update of the status label.
        self.app.processEvents()

        book = load_workbook(target)
        try:
            self.assertEqual(book.sheetnames, ['策略清单', '触发关键词', '排除关键词', '限定商品'])
            rows = list(book['策略清单'].values)
            self.assertEqual(rows[1][0:2], ('示例', '停用'))
            self.assertEqual(rows[2], (
                '限定商品', '启用', 18, '抖音', shop_id, '正则', '追问', 1, 1, 1,
                '否', '是', '=请先核对订单', rule['id']))
            self.assertEqual(book['策略清单']['E3'].data_type, 's')
            self.assertEqual(book['策略清单']['M3'].data_type, 's')
            self.assertEqual(book['策略清单'].auto_filter.ref, 'A1:N3')
            self.assertEqual(tuple(book['触发关键词'].values)[-1],
                             ('限定商品', rule['id'], 1, '^外套\\s*尺码$'))
            self.assertEqual(book['排除关键词']['D2'].value, '不用\n办理')
            self.assertEqual(book['限定商品']['D2'].value, goods_id)
            self.assertEqual(book['限定商品']['D2'].data_type, 's')
        finally:
            book.close()
        self.assertIn('2 条已保存策略', self.ui.status.text())
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.ui.reply_edit.toPlainText(), '另一份未保存草稿')
        self.changed.assert_not_called()

    def test_excel_export_checks_replacement_after_adding_extension(self):
        target = self.root / '策略.xlsx'
        target.write_bytes(b'existing workbook')
        with patch.object(QFileDialog, 'getSaveFileName',
                          return_value=(str(target.with_suffix('')), 'Excel 策略清单 (*.xlsx)')), \
             patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No) as decide:
            self.assertFalse(self.ui.export_rules())
        self.assertIn(target.name, decide.call_args.args[2])
        self.assertEqual(target.read_bytes(), b'existing workbook')
        self.assertTrue(self.ui.export_button.isEnabled())

    def test_excel_export_rejects_rule_file_alias(self):
        target = self.root / 'rules-alias.xlsx'
        os.link(self.store.path, target)
        finished = QSignalSpy(self.ui._excel_export_finished)
        self.assertTrue(self.ui.export_rules(path=target))
        self.assertTrue(len(finished) or finished.wait(5000))
        # The worker signal precedes the queued update of the status label.
        self.app.processEvents()
        self.assertIn('不能覆盖', self.ui.status.text())
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertEqual(target.read_bytes(), self.before)

    def test_excel_export_replace_error_does_not_truncate_existing_target(self):
        target = self.root / '策略.xlsx'
        target.write_bytes(b'existing workbook')
        finished = QSignalSpy(self.ui._excel_export_finished)
        with patch('ui.reception_strategy_excel_export.os.replace', side_effect=PermissionError()):
            self.assertTrue(self.ui.export_rules(path=target))
            self.assertTrue(len(finished) or finished.wait(5000))
        # The worker signal precedes the queued update of the status label.
        self.app.processEvents()
        self.assertIn('导出结果未确认', self.ui.status.text())
        self.assertEqual(target.read_bytes(), b'existing workbook')
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertEqual(list(self.root.glob('.reply-rules-*.tmp')), [])


if __name__ == '__main__':
    unittest.main()
