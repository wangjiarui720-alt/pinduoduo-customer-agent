"""Read-only overview formatting and rule identity in isolation."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton
from qfluentwidgets import CheckBox
from ui.reception_strategy_overview import ReceptionStrategyOverview


def rule(rule_id, reply):
    return {'id': rule_id, 'name': '同名', 'platform': 'douyin', 'shop_id': '', 'priority': 0,
            'enabled': False, 'keywords': ['物流', '发货'], 'reply': reply, 'direct_reply': True}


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
        self.assertIn(first, item.toolTip())
        self.assertTrue(self.view.table.wordWrap())
        self.assertLessEqual(self.view.table.rowHeight(0), 80)
        edit = Mock()
        self.view.edit_requested.connect(edit)
        actions = self.view.table.cellWidget(1, 4)
        next(button for button in actions.findChildren(QPushButton) if button.text() == '编辑').click()
        edit.assert_called_once_with('second')

    def test_extremely_long_reply_has_bounded_preview_and_full_source(self):
        value = ('很长的回复内容\n' * 5000)
        self.view.set_rules([rule('long', value)])
        item = self.view.table.item(0, 3)
        self.assertLessEqual(len(item.text()), 513)
        self.assertTrue(item.text().endswith('…'))
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), value)
        self.assertTrue(item.toolTip().endswith(value))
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
                self.assertEqual(edit.accessibleName(), '编辑策略 同名')
                self.assertEqual(delete.accessibleName(), '删除策略 同名')
                self.assertEqual(cell.layout().spacing(), 8)
                for button in (edit, delete):
                    self.assertTrue(cell.rect().contains(button.geometry()))
                self.assertIn('#EAF3FF', edit.styleSheet())

                checkbox = self.view.table.cellWidget(0, 1).findChild(CheckBox)
                self.assertEqual(checkbox.accessibleName(), '启用策略 同名')
                checkbox.clearFocus()
                self.app.processEvents()
                normal = checkbox.grab().toImage()
                checkbox.setFocus(Qt.FocusReason.TabFocusReason)
                self.app.processEvents()
                self.assertTrue(checkbox.hasFocus())
                self.assertNotEqual(normal, checkbox.grab().toImage())


if __name__ == '__main__':
    unittest.main()
