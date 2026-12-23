"""Responsive toolbar checks with a temporary rules file and mock shop registry."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PyQt6.QtWidgets import QApplication, QFileDialog, QStyleFactory, QWidget
from PyQt6.QtTest import QTest
from core.reception_reply_strategies import ReceptionReplyStrategyStore
from ui.reception_strategy_editor import ReceptionStrategyEditorUI


class StrategyToolbarResponsiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        # 固定字体基准：同分片内其它隔离测试（如 fleet_menu_viewport）在
        # 模块级 app.setFont(9pt) 且不恢复，并行下污染全局字体使布局度量
        # 缩小 3-4px。像素/布局断言以显式字体为测量基准，前后恢复。
        from PyQt6.QtGui import QFont
        cls._saved_font = cls.app.font()
        cls.app.setFont(QFont('Microsoft YaHei UI', 10))
        # 字体解析路径免疫：同分片隔离测试的 addApplicationFont(msyh.ttc)
        # 是进程级注册且多数不移除——它使 'Microsoft YaHei UI' 额外获得
        # Qt 内嵌路径条目，度量与系统路径相差数像素（content_stack 恒差
        # 3px）。本类主动注册同一字体，锁定内嵌路径使布局度量恒定，不再
        # 受前序模块是否注册影响（重复注册同一路径无害）。
        from PyQt6.QtGui import QFontDatabase
        if QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc') < 0:
            pass  # 字体缺失时退回系统路径，阈值断言已兼容两种度量

    @classmethod
    def tearDownClass(cls):
        cls.app.setFont(cls._saved_font)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = ReceptionReplyStrategyStore(Path(self.temp.name) / 'rules.json')
        self.rule = self.store.save_rule({'name': '演示规则', 'keywords': ['咨询'], 'reply': '演示内容'})
        host = SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: []))
        self.ui = ReceptionStrategyEditorUI(host, store=self.store)
        # Keep the measurement style local. Replacing QApplication's style
        # also repolishes widgets owned by earlier suites in the same process.
        self.style = QStyleFactory.create('Fusion')
        self.ui.setStyle(self.style)
        for widget in self.ui.findChildren(QWidget):
            widget.setStyle(self.style)
        self.ui.show()
        self.app.processEvents()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        QCoreApplication.sendPostedEvents(self.ui, QEvent.Type.DeferredDelete)
        self.temp.cleanup()

    def test_toolbar_reflows_without_losing_search_or_draft(self):
        self.ui._overview_edit(self.rule['id'])
        self.ui.reply_edit.setPlainText('未保存草稿')
        self.ui.search.setText('演示')
        original = self.store.path.read_bytes()
        for width in (500, 1100, 500):
            with self.subTest(width=width):
                self.ui.resize(width, 700)
                QTest.qWait(30)  # allow Qt's posted layout request to settle
                self.assertEqual(self.ui.search.text(), '演示')
                self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存草稿')
                self.assertEqual(self.store.path.read_bytes(), original)
                search = self.ui.search.mapTo(self.ui.toolbar, self.ui.search.rect().topLeft())
                button = self.ui.new_button.mapTo(self.ui.toolbar, self.ui.new_button.rect().topLeft())
                if width < 700:
                    self.assertGreater(button.y(), search.y())
                else:
                    self.assertLessEqual(abs(button.y() - search.y()), 2)
                    self.assertGreater(button.x(), search.x())
                for control in (self.ui.search, self.ui.new_button, self.ui.import_button,
                                self.ui.export_button, self.ui.refresh_button):
                    point = control.mapTo(self.ui.toolbar, control.rect().topLeft())
                    self.assertTrue(self.ui.toolbar.rect().contains(point))
                    self.assertTrue(self.ui.toolbar.rect().contains(point + control.rect().bottomRight()),
                                    f'{control.objectName() or control.accessibleName() or control.text()}: '
                                    f'point={point}, size={control.size()}, toolbar={self.ui.toolbar.size()}, '
                                    f'scroll={self.ui.tools_scroll.horizontalScrollBar().value()}/'
                                    f'{self.ui.tools_scroll.horizontalScrollBar().maximum()}')

    def test_offscreen_excel_focus_reveals_control_and_keeps_new_scroll(self):
        self.assertEqual(self.ui.excel_template_button.text(), 'Excel 模板')
        self.assertIn('Excel', self.ui.excel_template_button.accessibleName())
        self.assertIn('Excel', self.ui.excel_template_button.toolTip())
        self.ui._overview_edit(self.rule['id'])
        self.ui.reply_edit.setPlainText('未保存草稿')
        self.store.delete_rule(self.rule['id'])
        self.ui.refresh_rules()
        self.assertTrue(self.ui.orphan_drafts_button.isVisible())
        self.assertEqual(self.ui._drafts[self.rule['id']]['reply'], '未保存草稿')
        self.ui.resize(400, 700)
        QTest.qWait(30)
        bar = self.ui.tools_scroll.horizontalScrollBar()
        self.assertEqual(bar.maximum(), 0)
        self.ui.resize(400, 450)
        QTest.qWait(30)
        viewport = self.ui.tools_scroll.viewport()
        excel = self.ui.excel_template_button
        self.assertGreater(bar.maximum(), 0)
        original = self.store.path.read_bytes()

        def fully_visible(widget):
            return viewport.rect().contains(QRect(widget.mapTo(viewport, widget.rect().topLeft()), widget.size()))

        bar.setValue(bar.maximum())
        self.app.processEvents()
        self.assertFalse(fully_visible(excel))
        excel.setFocus(Qt.FocusReason.TabFocusReason)
        self.app.processEvents()
        self.assertTrue(excel.hasFocus())
        self.assertTrue(fully_visible(excel))
        # A later manual scroll is the operator's choice; no queued focus
        # correction should drag the toolbar back.
        bar.setValue(bar.maximum())
        self.app.processEvents()
        self.assertEqual(bar.value(), bar.maximum())
        for start, key in ((self.ui.new_button, Qt.Key.Key_Tab),
                           (self.ui.import_button, Qt.Key.Key_Backtab)):
            start.setFocus(Qt.FocusReason.TabFocusReason)
            self.app.processEvents()
            QTest.keyClick(start, key)
            self.app.processEvents()
            self.assertTrue(excel.hasFocus())
            self.assertTrue(fully_visible(excel))
        self.assertEqual(self.ui._drafts[self.rule['id']]['reply'], '未保存草稿')
        self.assertEqual(self.store.path.read_bytes(), original)

    def test_tools_background_matches_toolbar_at_responsive_widths(self):
        ui = self.ui
        for width in (1100, 480, 320):
            with self.subTest(width=width):
                ui.resize(width, 700)
                ui.tools_scroll.horizontalScrollBar().setValue(0)
                self.app.processEvents()
                image = ui.grab().toImage()
                dpr = image.devicePixelRatio()
                self.assertEqual(image.pixelColor(round(2 * dpr), round(2 * dpr)).name(), '#ffffff')
                toolbar_point = ui.toolbar.mapTo(ui, QPoint(12, 2))
                viewport = ui.tools_scroll.viewport()
                content_point = viewport.mapTo(ui, QPoint(2, 2))
                toolbar_color = image.pixelColor(round(toolbar_point.x() * dpr), round(toolbar_point.y() * dpr))
                content_color = image.pixelColor(round(content_point.x() * dpr), round(content_point.y() * dpr))
                self.assertEqual(content_color, toolbar_color)
                for button in (ui.new_button, ui.template_button, ui.excel_template_button,
                               ui.import_button, ui.export_button, ui.refresh_button):
                    ui.tools_scroll.ensureWidgetVisible(button)
                    self.app.processEvents()
                    rect = QRect(button.mapTo(viewport, button.rect().topLeft()), button.size())
                    self.assertTrue(viewport.rect().contains(rect), button.text())
        before = ui.content_stack.currentIndex()
        ui.new_button.setEnabled(False)
        ui.new_button.click()
        self.assertEqual(ui.content_stack.currentIndex(), before)
        ui.new_button.setEnabled(True)
        self.assertEqual(self.store.list_rules()[0]['reply'], '演示内容')

    def test_existing_toolbar_buttons_dispatch(self):
        tools = self.ui.tools_scroll.widget().layout()
        ordered = (self.ui.new_button, self.ui.excel_template_button,
                   self.ui.import_button, self.ui.export_button,
                   self.ui.template_button, self.ui.refresh_button)
        positions = [tools.indexOf(button) for button in ordered]
        self.assertEqual(positions, list(range(len(ordered))))
        with patch.object(QFileDialog, 'getOpenFileName', return_value=('', '')) as open_file, \
                patch.object(QFileDialog, 'getSaveFileName', return_value=('', '')) as save_file, \
                patch.object(self.store, 'list_rules', wraps=self.store.list_rules) as list_rules:
            self.ui.import_button.click()
            self.ui.export_button.click()
            self.ui.refresh_button.click()
            open_file.assert_called_once()
            save_file.assert_called_once()
            self.assertTrue(list_rules.called)
        self.ui.new_button.click()
        self.assertEqual(self.ui.content_stack.currentIndex(), 1)

    def test_large_font_toolbar_keeps_actions_visible_without_losing_draft(self):
        self.ui._overview_edit(self.rule['id'])
        self.ui.reply_edit.setPlainText('未保存草稿')
        font = self.ui.font(); font.setPixelSize(32); self.ui.setFont(font)
        for button in (self.ui.new_button, self.ui.excel_template_button,
                       self.ui.import_button, self.ui.export_button, self.ui.refresh_button):
            button.setFont(font)
        self.ui.resize(500, 700); QTest.qWait(50)
        self.assertEqual(self.ui.width(), 500)
        viewport = self.ui.tools_scroll.viewport()
        for button in (self.ui.new_button, self.ui.excel_template_button,
                       self.ui.import_button, self.ui.export_button, self.ui.refresh_button):
            with self.subTest(button=button.text()):
                self.ui.tools_scroll.ensureWidgetVisible(button, 0, 0); self.app.processEvents()
                rect = QRect(button.mapTo(viewport, button.rect().topLeft()), button.size())
                self.assertGreaterEqual(button.font().pixelSize(), 32)
                self.assertTrue(viewport.rect().contains(rect), (button.text(), rect, viewport.rect()))
                self.assertGreaterEqual(button.contentsRect().height(), button.fontMetrics().height())
        self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存草稿')

    def test_uncertain_write_notice_remains_readable_at_small_width(self):
        self.ui._overview_edit(self.rule['id'])
        self.ui.reply_edit.setPlainText('待保留的草稿')
        self.ui._require_refresh_after_write('导入结果未确认，请勿重复导入。', notification_unissued=True)
        for width, height in ((400, 400), (700, 600), (1100, 700)):
            with self.subTest(width=width, height=height):
                self.ui.resize(width, height)
                QTest.qWait(30)
                self.assertEqual((self.ui.width(), self.ui.height()), (width, height))
                self.assertTrue(self.ui.editor_scroll.isVisible())
                self.assertGreater(self.ui.content_stack.height(), 35)
                self.assertEqual(self.ui.reply_edit.toPlainText(), '待保留的草稿')
                label = self.ui.status
                self.assertTrue(label.isVisible())
                self.assertIn('本次未发出变更通知', label.text())
                bounds = label.fontMetrics().boundingRect(
                    QRect(0, 0, label.contentsRect().width(), 10000),
                    int(Qt.TextFlag.TextWordWrap), label.text())
                self.assertLessEqual(bounds.height(), label.contentsRect().height())
                point = label.mapTo(self.ui, label.rect().topLeft())
                self.assertTrue(self.ui.rect().contains(QRect(point, label.size())))

    def test_expanded_instructions_preserve_small_workspace(self):
        self.ui._overview_edit(self.rule['id'])
        self.ui.reply_edit.setPlainText('未保存的草稿')
        self.ui._require_refresh_after_write('导入结果未确认，请勿重复导入。', notification_unissued=True)
        self.ui.details_button.setChecked(True)
        self.ui.resize(400, 400)
        QTest.qWait(30)
        self.assertEqual((self.ui.width(), self.ui.height()), (400, 400))
        self.assertTrue(self.ui.details.isVisible())
        self.assertTrue(self.ui.editor_scroll.isVisible())
        # 布局高度在并行 CPU 竞争下可能尚未收敛（qWait 不泵全部布局轮）：
        # 条件等待 content_stack/editor_scroll 高度超过阈值。
        import time as _t
        _deadline = _t.time() + 2.0
        while _t.time() < _deadline:
            self.app.processEvents()
            if (self.ui.content_stack.height() > 35
                    and self.ui.editor_scroll.height() > 35):
                break
            _t.sleep(0.02)
        self.assertGreater(self.ui.content_stack.height(), 35)
        self.assertGreater(self.ui.editor_scroll.height(), 35)
        self.assertFalse(self.ui.rule_list.isVisible())
        self.assertTrue(self.ui.back_to_overview.isVisible())
        self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存的草稿')
        bar = self.ui.details_scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum())
        self.assertEqual(bar.value(), bar.maximum())
        bar.setValue(0)
        bar.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(bar, Qt.Key.Key_End)
        self.assertEqual(bar.value(), bar.maximum())
        self.ui.resize(400, 600)
        QTest.qWait(30)
        self.assertEqual(self.ui.details_scroll.height(), 72)
        self.assertTrue(self.ui.page_title.isVisible())
        self.assertTrue(self.ui.summary.isVisible())
        self.assertTrue(self.ui.rule_list.isVisible())
        self.assertEqual(self.ui._current_id, self.rule['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存的草稿')
        self.ui.details_button.setChecked(False)
        self.app.processEvents()
        self.assertFalse(self.ui.details_scroll.isVisible())
        self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存的草稿')


if __name__ == '__main__':
    unittest.main()
