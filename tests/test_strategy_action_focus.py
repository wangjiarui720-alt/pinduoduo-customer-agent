"""Offline checks for strategy action sizing, focus and row identity."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton

from tests.test_reception_strategy_overview_visual import rule
from ui.reception_strategy_overview import ReceptionStrategyOverview


class StrategyActionFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = ReceptionStrategyOverview()
        self.view.set_rules([rule('first', '内容一'), rule('second', '内容二')])
        self.edit = Mock()
        self.delete = Mock()
        self.view.edit_requested.connect(self.edit)
        self.view.delete_requested.connect(self.delete)
        self.view.show()
        self.view.activateWindow()
        self.app.processEvents()

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.app.processEvents()

    def test_actions_have_readable_click_area_focus_and_preserve_identity(self):
        for width in (500, 1100):
            with self.subTest(width=width):
                self.view.resize(width, 300)
                self.app.processEvents()
                cell = self.view.table.cellWidget(1, 4)
                buttons = {button.text(): button for button in cell.findChildren(QPushButton)}
                for label in ('编辑', '删除'):
                    button = buttons[label]
                    self.assertEqual(button.height(), 32)
                    self.assertTrue(cell.rect().contains(button.geometry()))
                    self.assertEqual(button.accessibleName(), label + '策略 同名（当前列表第 2 条）')
                    button.clearFocus()
                    self.app.processEvents()
                    normal = button.grab().toImage()
                    button.setFocus(Qt.FocusReason.TabFocusReason)
                    self.app.processEvents()
                    self.assertTrue(button.hasFocus())
                    self.assertNotEqual(normal, button.grab().toImage())
                    QTest.keyClick(button, Qt.Key.Key_Space)
                self.edit.assert_called_with('second')
                self.delete.assert_called_with('second')
                self.edit.reset_mock()
                self.delete.reset_mock()
                for button in buttons.values():
                    button.setEnabled(False)
                    QTest.keyClick(button, Qt.Key.Key_Space)
                    button.click()
                self.edit.assert_not_called()
                self.delete.assert_not_called()
                for button in buttons.values():
                    button.setEnabled(True)


if __name__ == '__main__':
    unittest.main()
