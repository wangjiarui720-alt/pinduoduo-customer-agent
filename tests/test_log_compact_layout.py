"""Offscreen layout and control checks using isolated in-memory log entries."""
import csv
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtTest import QTest
from PyQt6.QtCore import QRect
from PyQt6.QtWidgets import QApplication

from ui.log_ui import LogUI, RuntimeLog


class LogCompactLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Keep the layout fixture isolated from the application's live log sink.
        with patch("ui.log_ui.logger.add", return_value=None):
            self.panel = LogUI()
        self.panel._logs.extend([
            RuntimeLog("2026-01-01 10:00:00", "INFO", "test", "普通日志"),
            RuntimeLog("2026-01-01 10:00:01", "ERROR", "test", "需要检查"),
        ])
        self.panel.show()
        self.panel._render()
        self.app.processEvents()

    def tearDown(self):
        self.panel.close()
        self.panel.deleteLater()
        # LogUI 可能泄漏独立顶层弹窗（详情/确认窗）；不关闭会以活动 popup
        # 身份污染后续套件（knowledge_case_identity 的搜索选择 4F）。
        for widget in self.app.topLevelWidgets():
            if widget.isVisible() and widget.isWindow():
                widget.close()
        self.app.processEvents()

    def test_controls_visible_at_compact_widths_and_table_scrolls(self):
        controls = (self.panel.level_combo, self.panel.search_edit, self.panel.pause_btn,
                    self.panel.clear_btn, self.panel.export_btn)
        for width in (320, 480, 800):
            with self.subTest(width=width):
                self.panel.resize(width, 400)
                self.app.processEvents()
                self.assertEqual(self.panel.width(), width)
                for control in controls:
                    top_left = control.mapTo(self.panel, control.rect().topLeft())
                    self.assertTrue(self.panel.rect().contains(top_left))
                    self.assertTrue(self.panel.rect().contains(top_left + control.rect().bottomRight()))
                if width == 320:
                    self.assertGreater(self.panel.table.horizontalScrollBar().maximum(), 0)

    def test_filter_pause_clear_and_export(self):
        self.panel.resize(320, 400)
        self.panel.level_combo.setCurrentText("ERROR")
        self.panel.search_edit.setText("检查")
        self.assertEqual(self.panel._filter_timer.interval(), 250)
        self.assertTrue(self.panel._filter_timer.isActive())
        # 250ms debounce 在并行 CPU 竞争下可能晚于固定 qWait(320) 完成；
        # 条件等待过滤收敛。
        import time as _t
        _deadline = _t.time() + 3.0
        while self.panel.model.rowCount() != 1 and _t.time() < _deadline:
            self.app.processEvents()
            _t.sleep(0.02)
        self.assertEqual(self.panel.model.rowCount(), 1)

        self.panel.pause_btn.click()
        self.assertTrue(self.panel._paused)
        self.panel.pause_btn.click()
        self.assertFalse(self.panel._paused)

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "logs.csv"
            with patch("ui.log_ui.QFileDialog.getSaveFileName", return_value=(str(path), "CSV 文件 (*.csv)")):
                self.panel.export_btn.click()
            with path.open(encoding="utf-8-sig", newline="") as handle:
                rows = list(csv.reader(handle))
            self.assertEqual(rows[0], ["时间", "级别", "来源", "消息"])
            self.assertEqual(rows[1][3], "需要检查")
            self.assertEqual(len(rows), 2)

        self.panel.clear_btn.click()
        self.assertEqual(self.panel.model.rowCount(), 0)
        self.assertEqual(len(self.panel._logs), 0)

    def test_short_embedded_panel_keeps_a_complete_row(self):
        self.panel.setMinimumHeight(190)
        self.panel.setMaximumHeight(300)
        controls = (self.panel.level_combo, self.panel.search_edit, self.panel.pause_btn,
                    self.panel.clear_btn, self.panel.export_btn)
        for width in (320, 480, 800, 320, 480):
            with self.subTest(width=width):
                self.panel.resize(width, 190)
                self.app.processEvents()
                self.assertEqual(self.panel.height(), 190)
                bounds = []
                for control in controls:
                    self.assertTrue(control.isVisible())
                    origin = control.mapTo(self.panel, control.rect().topLeft())
                    self.assertTrue(self.panel.rect().contains(origin))
                    self.assertTrue(self.panel.rect().contains(origin + control.rect().bottomRight()))
                    bounds.append(QRect(origin, control.size()))
                for index, rect in enumerate(bounds):
                    self.assertTrue(all(not rect.intersects(other) for other in bounds[index + 1:]))
                self.assertGreaterEqual(self.panel.table.viewport().height(),
                                        self.panel.table.verticalHeader().defaultSectionSize())
        self.panel.resize(480, 300)
        self.app.processEvents()
        self.assertEqual(self.panel.layout().contentsMargins().top(), 12)
        self.panel.resize(480, 190)
        self.app.processEvents()
        self.assertEqual(self.panel.layout().contentsMargins().top(), 6)


if __name__ == "__main__":
    unittest.main()
