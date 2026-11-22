import csv
import importlib.util
import os
import sys
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication, QWidget

module_path = Path(__file__).resolve().parents[1] / "ui" / "log_ui.py"
spec = importlib.util.spec_from_file_location("staged_log_ui", module_path)
log_module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = log_module
spec.loader.exec_module(log_module)


class RuntimeLogPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.panel = log_module.LogUI()
        self.panel.show()
        self.app.processEvents()

    def tearDown(self):
        self.panel.close()
        self.app.processEvents()

    def test_batch_limit_filter_and_pause(self):
        def add(level, text):
            self.panel._sink(SimpleNamespace(record={
                "time": datetime.now(), "level": SimpleNamespace(name=level),
                "extra": {"module": "test"}, "name": "test", "message": text,
            }))
        for number in range(3100):
            add("INFO", f"批量日志 {number}")
        self.panel._flush()
        self.assertEqual(len(self.panel._logs), 3000)
        self.assertEqual(self.panel.model.rowCount(), 1000)
        self.panel.level_combo.setCurrentText("ERROR")
        self.panel._render()
        self.assertEqual(self.panel.model.rowCount(), 0)
        self.panel._toggle_pause()
        add("ERROR", "暂停后到达")
        self.panel._flush()
        self.assertEqual(self.panel.model.rowCount(), 0)
        self.panel._toggle_pause()
        self.assertEqual(self.panel.model.rowCount(), 1)

    def test_refresh_preserves_reading_position_and_selected_record(self):
        self.panel.resize(800, 320)
        self.panel._logs.extend(log_module.RuntimeLog('时间', 'INFO', '测试', f'日志 {i}')
                                for i in range(80))
        self.panel._dirty = True
        self.panel._render()
        self.app.processEvents()
        self.panel.table.selectRow(10)
        self.panel.table.verticalScrollBar().setValue(5)
        old_position = self.panel.table.verticalScrollBar().value()
        selected = self.panel.model.items[10]
        self.panel._logs.append(log_module.RuntimeLog('时间', 'INFO', '测试', '新日志'))
        self.panel._dirty = True
        self.panel._render()
        self.app.processEvents()
        self.assertEqual(self.panel.table.verticalScrollBar().value(), old_position)
        self.assertIs(self.panel.model.items[self.panel.table.currentIndex().row()], selected)

    def test_refresh_does_not_restore_a_cleared_selection(self):
        panel = self.panel
        panel._logs.append(log_module.RuntimeLog('时间', 'INFO', '测试', '日志'))
        panel._render()
        panel.table.selectRow(0)
        panel.table.clearSelection()
        self.assertTrue(panel.table.currentIndex().isValid())
        panel._render()
        self.assertFalse(panel.table.selectionModel().selectedRows())

    def test_refresh_follows_tail_if_already_at_bottom(self):
        self.panel.resize(800, 320)
        self.panel._logs.extend(log_module.RuntimeLog('时间', 'INFO', '测试', f'日志 {i}')
                                for i in range(80))
        self.panel._dirty = True
        self.panel._render()
        self.app.processEvents()
        self.panel.table.scrollToBottom()
        self.panel._logs.append(log_module.RuntimeLog('时间', 'INFO', '测试', '新日志'))
        self.panel._dirty = True
        self.panel._render()
        self.app.processEvents()
        bar = self.panel.table.verticalScrollBar()
        self.assertEqual(bar.value(), bar.maximum())

    def test_hidden_panel_pauses_timer_and_flushes_when_shown(self):
        panel = self.panel
        panel.hide()
        self.assertFalse(panel._flush_timer.isActive())
        panel._sink(SimpleNamespace(record={
            "time": datetime.now(), "level": SimpleNamespace(name="INFO"),
            "extra": {}, "name": "test", "message": "隐藏时收到",
        }))
        self.assertNotIn("隐藏时收到", [item.message for item in panel.model.items])
        panel.show()
        self.assertTrue(panel._flush_timer.isActive())
        self.assertIn("隐藏时收到", [item.message for item in panel.model.items])

    def test_export_uses_visible_snapshot_before_file_dialog(self):
        panel = self.panel
        panel.model.replace([log_module.RuntimeLog('时间', 'INFO', '测试', '导出时可见')])
        with TemporaryDirectory() as directory:
            target = Path(directory) / 'logs.csv'

            def choose_file(*args):
                panel.model.replace([log_module.RuntimeLog('时间', 'INFO', '测试', '随后到达')])
                return str(target), ''

            with patch.object(log_module.QFileDialog, 'getSaveFileName', side_effect=choose_file):
                panel._export()
            with target.open(encoding='utf-8-sig', newline='') as handle:
                self.assertEqual(list(csv.reader(handle)), [
                    list(log_module.RuntimeLogModel.HEADERS), ['时间', 'INFO', '测试', '导出时可见'],
                ])

    def test_export_failure_warns_and_preserves_visible_records(self):
        panel = self.panel
        record = log_module.RuntimeLog('时间', 'INFO', '测试', '当前日志')
        panel.model.replace([record])
        with TemporaryDirectory() as directory:
            # A directory cannot be opened for writing as a CSV file.
            with patch.object(log_module.QFileDialog, 'getSaveFileName', return_value=(directory, '')), \
                 patch.object(log_module.QMessageBox, 'warning') as warning:
                panel.export_btn.click()
            warning.assert_called_once_with(panel, '导出失败', '无法写入日志文件，请检查路径和权限后重试。')
        self.assertEqual(panel.model.items, [record])

    def test_parent_destruction_detaches_log_sink(self):
        with patch.object(log_module.logger, 'add', return_value=123), \
             patch.object(log_module.logger, 'remove') as remove:
            parent = QWidget()
            panel = log_module.LogUI(parent)
            parent.deleteLater()
            QCoreApplication.sendPostedEvents(parent, QEvent.Type.DeferredDelete)
            remove.assert_called_once_with(123)
            self.assertIsNone(panel._sink_id)

    def test_reopening_closed_panel_reconnects_log_sink(self):
        with patch.object(log_module.logger, 'add', return_value=123) as add, \
             patch.object(log_module.logger, 'remove') as remove:
            panel = log_module.LogUI()
            panel.show()
            panel.close()
            remove.assert_called_once_with(123)
            panel.show()
            self.assertEqual(add.call_count, 2)
            self.assertTrue(panel._flush_timer.isActive())
            panel.close()


if __name__ == "__main__":
    unittest.main()
