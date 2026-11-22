"""Read-only overview formatting and rule identity in isolation."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtGui import QKeyEvent, QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
from qfluentwidgets import CheckBox
from ui.reception_strategy_overview import ReceptionStrategyOverview, _StrategySummaryLabel


def rule(rule_id, reply):
    return {'id': rule_id, 'name': '同名', 'platform': 'douyin', 'shop_id': '', 'priority': 0,
            'enabled': False, 'keywords': ['物流', '发货'], 'reply': reply, 'direct_reply': True}


def tooltip_text(value):
    document = QTextDocument()
    document.setHtml(value)
    return document.toPlainText()


class StrategyOverviewVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = ReceptionStrategyOverview()
        self.view.resize(500, 300)
        self.view.show()
        self.addCleanup(self.view.close)

    def test_multiline_is_preserved_and_actions_use_rule_id(self):
        first = '你好，欢迎咨询。\n请告诉我商品尺码。'
        self.view.set_rules([rule('first', first), rule('second', '第二条')])
        self.app.processEvents()
        item = self.view.table.item(0, 3)
        self.assertEqual(item.text(), first)
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), first)
        self.assertIn(first, tooltip_text(item.toolTip()))
        self.assertTrue(self.view.table.wordWrap())
        self.assertLessEqual(self.view.table.rowHeight(0), 80)
        edit = Mock()
        self.view.edit_requested.connect(edit)
        actions = self.view.table.cellWidget(1, 4)
        next(button for button in actions.findChildren(QPushButton) if button.text() == '编辑').click()
        edit.assert_called_once_with('second')

    def test_compact_summary_refits_after_font_change_without_resize(self):
        value = '这是一段用于验证字体变化的较长策略回复内容'
        label = _StrategySummaryLabel(value, '完整提示')
        self.addCleanup(label.close)
        label.resize(150, 30)
        label.show()
        self.app.processEvents()
        old_text = label.text()
        old_size = label.size()
        font = label.font()
        font.setPointSize(24)
        label.setFont(font)
        self.app.processEvents()
        self.assertEqual(label.size(), old_size)
        self.assertNotEqual(label.text(), old_text)
        self.assertEqual(label.text(), label.fontMetrics().elidedText(
            value, Qt.TextElideMode.ElideRight, label.width()))
        self.assertEqual(label.accessibleName(), value)
        self.assertEqual(label.toolTip(), '完整提示')

    def test_tooltips_show_rule_text_literally_in_wide_and_compact_layouts(self):
        first = rule('first', '<b>实物</b> &amp; 条件\n第二行')
        first['name'] = '<b>同名</b> &amp;'
        first['keywords'] = ['<img src=x>', '&amp;']
        second = rule('second', '另一条')
        second['name'] = first['name']
        self.view.set_rules([first, second])
        for width in (500, 1100):
            with self.subTest(width=width):
                self.view.resize(width, 300)
                self.app.processEvents()
                table = self.view.table
                self.assertIn(first['name'], tooltip_text(table.item(0, 0).toolTip()))
                self.assertIn(first['keywords'][0], tooltip_text(table.item(0, 2).toolTip()))
                self.assertIn(first['reply'], tooltip_text(table.item(0, 3).toolTip()))
                self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 'first')
                self.assertEqual(table.item(1, 0).data(Qt.ItemDataRole.UserRole), 'second')
                if table.compact:
                    labels = {label.objectName(): label for label in table.cellWidget(0, 0).findChildren(QLabel)}
                    self.assertIn(first['name'], tooltip_text(labels['strategy-compact-name'].toolTip()))
                    self.assertIn(first['keywords'][0], tooltip_text(labels['strategy-compact-condition'].toolTip()))
                    self.assertIn(first['reply'], tooltip_text(labels['strategy-compact-reply'].toolTip()))

    def test_extremely_long_reply_has_bounded_preview_and_full_source(self):
        value = ('很长的回复内容\n' * 5000)
        self.view.set_rules([rule('long', value)])
        item = self.view.table.item(0, 3)
        self.assertLessEqual(len(item.text()), 513)
        self.assertTrue(item.text().endswith('…'))
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), value)
        self.assertTrue(tooltip_text(item.toolTip()).endswith(value))
        self.assertEqual(self.view.table.rowHeight(0), 76)

    def test_checkbox_mouse_and_keyboard_emit_exact_rule_identity(self):
        self.view.set_rules([rule('first', '内容'), rule('second', '内容')])
        self.app.processEvents()
        checkbox = self.view.table.cellWidget(1, 1).findChild(CheckBox)
        self.assertIsNotNone(checkbox)
        self.assertFalse(checkbox.isChecked())
        handler = Mock()
        self.view.toggle_requested.connect(handler)
        QTest.mouseClick(checkbox, Qt.MouseButton.LeftButton)
        self.assertTrue(checkbox.isChecked())
        handler.assert_called_once_with('second')
        handler.reset_mock()
        checkbox.setFocus()
        QTest.keyClick(checkbox, Qt.Key.Key_Space)
        self.assertFalse(checkbox.isChecked())
        handler.assert_called_once_with('second')

    def test_table_navigation_space_toggles_current_rule_once_and_marks_focus(self):
        self.view.set_rules([rule('first', '内容'), rule('second', '内容')])
        self.view.activateWindow()
        handler = Mock()
        self.view.toggle_requested.connect(handler)
        table = self.view.table
        for width in (500, 1100):
            with self.subTest(width=width):
                self.view.resize(width, 300)
                self.app.processEvents()
                first_cell = table.visualItemRect(table.item(0, 0))
                QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton, pos=first_cell.center())
                self.app.processEvents()
                self.assertTrue(table.hasFocus())
                self.assertEqual((table.currentRow(), table.currentColumn()), (0, 0))
                checkbox = table.cellWidget(1, 1).findChild(CheckBox)
                normal = checkbox.grab().toImage()
                QTest.keyClick(table, Qt.Key.Key_Right)
                QTest.keyClick(table, Qt.Key.Key_Down)
                self.app.processEvents()
                self.assertTrue(table.hasFocus())
                self.assertEqual((table.currentRow(), table.currentColumn()), (1, 1))
                self.assertNotEqual(normal, checkbox.grab().toImage())
                before = checkbox.isChecked()
                handler.reset_mock()
                QTest.keyClick(table, Qt.Key.Key_Space)
                self.assertNotEqual(checkbox.isChecked(), before)
                handler.assert_called_once_with('second')
                repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space,
                                   Qt.KeyboardModifier.NoModifier, ' ', True, 2)
                QApplication.sendEvent(table, repeat)
                handler.assert_called_once_with('second')
                QTest.keyClick(table, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
                handler.assert_called_once_with('second')
                QTest.keyClick(table, Qt.Key.Key_Left)
                QTest.keyClick(table, Qt.Key.Key_Space)
                handler.assert_called_once_with('second')
                QTest.keyClick(table, Qt.Key.Key_Tab)
                self.assertEqual((table.currentRow(), table.currentColumn()), (1, 1))
                QTest.keyClick(table, Qt.Key.Key_Space)
                self.assertEqual(handler.call_count, 2)
                handler.assert_called_with('second')

    def test_table_space_survives_synchronous_rule_refresh(self):
        self.view.set_rules([rule('first', '内容'), rule('second', '内容')])
        self.view.activateWindow()
        table = self.view.table
        calls = []
        def refresh(rule_id):
            calls.append(rule_id)
            second = rule('second', '内容')
            second['enabled'] = True
            self.view.set_rules([rule('first', '内容'), second])
        self.view.toggle_requested.connect(refresh)
        self.app.processEvents()
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton,
                         pos=table.visualItemRect(table.item(0, 0)).center())
        QTest.keyClick(table, Qt.Key.Key_Right)
        QTest.keyClick(table, Qt.Key.Key_Down)
        QTest.keyClick(table, Qt.Key.Key_Space)
        self.app.processEvents()
        self.assertEqual(calls, ['second'])
        self.assertTrue(table.hasFocus())
        self.assertEqual((table.currentRow(), table.currentColumn()), (1, 1))
        checkbox = table.cellWidget(1, 1).findChild(CheckBox)
        self.assertTrue(checkbox.isChecked())
        self.assertTrue(checkbox._table_current_focus)
    def test_header_matches_reference_at_compact_and_wide_widths(self):
        self.view.set_rules([rule('first', '内容')])
        header = self.view.table.horizontalHeader()
        self.assertEqual(header.defaultAlignment(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        for width in (500, 1100):
            with self.subTest(width=width):
                self.view.resize(width, 300)
                self.app.processEvents()
                self.assertEqual(self.view.width(), width)
                self.assertEqual(header.grab().toImage().pixelColor(10, 4).name(), '#ecf4ff')

    def test_delete_and_double_click_keep_rule_identity(self):
        self.view.set_rules([rule('first', '内容'), rule('second', '内容')])
        edit, delete = Mock(), Mock()
        self.view.edit_requested.connect(edit)
        self.view.delete_requested.connect(delete)
        actions = self.view.table.cellWidget(1, 4)
        next(button for button in actions.findChildren(QPushButton) if button.text() == '删除').click()
        delete.assert_called_once_with('second')
        self.view.table.cellDoubleClicked.emit(1, 0)
        edit.assert_called_once_with('second')

    def test_actions_and_checkbox_focus_are_visible_at_both_widths(self):
        self.view.set_rules([rule('first', '内容')])
        self.view.activateWindow()
        for width in (500, 1100):
            with self.subTest(width=width):
                self.view.resize(width, 300)
                self.app.processEvents()
                cell = self.view.table.cellWidget(0, 4)
                buttons = {button.text(): button for button in cell.findChildren(QPushButton)}
                edit, delete = buttons['编辑'], buttons['删除']
                self.assertEqual(edit.accessibleName(), '编辑策略 同名（当前列表第 1 条）')
                self.assertEqual(delete.accessibleName(), '删除策略 同名（当前列表第 1 条）')
                self.assertEqual(cell.layout().spacing(), 8)
                for button in (edit, delete):
                    self.assertTrue(cell.rect().contains(button.geometry()))
                self.assertIn('#EAF3FF', edit.styleSheet())

                checkbox = self.view.table.cellWidget(0, 1).findChild(CheckBox)
                self.assertEqual(checkbox.accessibleName(), '启用策略 同名（当前列表第 1 条）')
                checkbox.clearFocus()
                self.app.processEvents()
                normal = checkbox.grab().toImage()
                checkbox.setFocus(Qt.FocusReason.TabFocusReason)
                self.app.processEvents()
                self.assertTrue(checkbox.hasFocus())
                self.assertNotEqual(normal, checkbox.grab().toImage())


if __name__ == '__main__':
    unittest.main()
