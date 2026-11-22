"""Same-name rules remain distinguishable and bound after a list rebuild."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton
from qfluentwidgets import CheckBox

from tests.test_reception_strategy_overview_visual import rule
from ui.reception_strategy_overview import ReceptionStrategyOverview


class StrategyScreenreaderOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = ReceptionStrategyOverview()
        self.first = rule('synthetic-private-id-a', '内容一')
        self.second = rule('synthetic-private-id-b', '内容二')
        self.edit, self.delete, self.toggle = Mock(), Mock(), Mock()
        self.view.edit_requested.connect(self.edit)
        self.view.delete_requested.connect(self.delete)
        self.view.toggle_requested.connect(self.toggle)
        self.view.show()
        self.view.activateWindow()
        self.app.processEvents()

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.app.processEvents()

    def verify_row(self, index, expected_id):
        table = self.view.table
        self.assertEqual(table.item(index, 0).text(), '同名')
        self.assertEqual(table.item(index, 0).data(Qt.ItemDataRole.UserRole), expected_id)
        suffix = f'同名（当前列表第 {index + 1} 条）'
        checkbox = table.cellWidget(index, 1).findChild(CheckBox)
        buttons = {button.text(): button for button in table.cellWidget(index, 4).findChildren(QPushButton)}
        self.assertEqual(checkbox.accessibleName(), '启用策略 ' + suffix)
        self.assertNotIn(expected_id, checkbox.accessibleName())
        for label, button in buttons.items():
            self.assertEqual(button.accessibleName(), label + '策略 ' + suffix)
            self.assertNotIn(expected_id, button.accessibleName())
            button.setFocus(Qt.FocusReason.TabFocusReason)
            QTest.keyClick(button, Qt.Key.Key_Space)
        self.edit.assert_called_once_with(expected_id)
        self.delete.assert_called_once_with(expected_id)
        table.setCurrentCell(index, 1)
        table.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(table, Qt.Key.Key_Space)
        self.toggle.assert_called_once_with(expected_id)
        self.edit.reset_mock(); self.delete.reset_mock(); self.toggle.reset_mock()

    def test_visible_order_tracks_rebuild_reorder_and_filter(self):
        for width in (500, 1100):
            with self.subTest(width=width):
                self.view.resize(width, 300)
                for rows in ((self.first, self.second), (self.second, self.first), (self.second,)):
                    self.view.set_rules(rows)
                    self.app.processEvents()
                    for index, entry in enumerate(rows):
                        self.verify_row(index, entry['id'])

    def test_enabled_rule_speaks_disable_and_toggles_its_own_id(self):
        enabled = dict(self.first, enabled=True)
        self.view.set_rules([self.second, enabled])
        checkbox = self.view.table.cellWidget(1, 1).findChild(CheckBox)
        self.assertEqual(checkbox.accessibleName(), '停用策略 同名（当前列表第 2 条）')
        self.view.table.setCurrentCell(1, 1)
        QTest.keyClick(self.view.table, Qt.Key.Key_Space)
        self.toggle.assert_called_once_with(enabled['id'])


if __name__ == '__main__':
    unittest.main()
