"""Compact strategy rows retain real rule identities and usable controls."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from unittest.mock import Mock

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
from qfluentwidgets import CheckBox

from tests.test_reception_strategy_overview_visual import rule
from ui.reception_strategy_overview import ReceptionStrategyOverview


class StrategyCompactIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.view = ReceptionStrategyOverview()
        self.first = rule('first', '第一条回复' * 100)
        self.second = rule('second', '第二条回复')
        self.view.set_rules([self.first, self.second])
        self.view.resize(500, 280)
        self.view.show()
        self.view.activateWindow()
        self.app.processEvents()
        self.table = self.view.table

    def tearDown(self):
        self.view.close()
        self.view.deleteLater()
        self.app.processEvents()

    def test_identity_summary_and_actions_share_viewport_at_narrow_widths(self):
        for width in (320, 400, 500):
            self.view.resize(width, 280)
            self.app.processEvents()
            table = self.table
            self.assertTrue(table.compact)
            self.assertEqual(table.horizontalScrollBar().maximum(), 0)
            self.assertEqual(table.item(1, 0).data(Qt.ItemDataRole.UserRole), 'second')
            labels = table.cellWidget(0, 0).findChildren(QLabel)
            self.assertEqual({label.objectName() for label in labels},
                             {'strategy-compact-name', 'strategy-compact-condition', 'strategy-compact-reply'})
            reply = next(label for label in labels if label.objectName() == 'strategy-compact-reply')
            self.assertIn(self.first['reply'], reply.toolTip())
            for column, kind in ((0, QLabel), (1, CheckBox), (4, QPushButton)):
                for control in table.cellWidget(0, column).findChildren(kind):
                    self.assertTrue(control.isVisible())
                    pos = control.mapTo(table.viewport(), QPoint())
                    rect = control.rect().translated(pos)
                    self.assertTrue(table.viewport().rect().contains(rect), (width, column, control.objectName()))

    def test_keyboard_and_selection_remain_bound_across_widths(self):
        handler = Mock()
        self.view.toggle_requested.connect(handler)
        self.table.setCurrentCell(1, 1)
        self.table.selectRow(1)
        self.table.setCurrentCell(1, 1)
        self.table.setFocus()
        for width in (500, 1100, 500):
            self.view.resize(width, 280)
            self.app.processEvents()
            self.assertEqual(self.table.item(self.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), 'second')
            self.assertEqual(self.table.currentColumn(), 1)
            QTest.keyClick(self.table, Qt.Key.Key_Space)
            handler.assert_called_with('second')
        self.assertEqual(handler.call_count, 3)

    def test_stale_controls_are_rejected_after_reorder_and_filter(self):
        edit, delete, toggle = Mock(), Mock(), Mock()
        self.view.edit_requested.connect(edit)
        self.view.delete_requested.connect(delete)
        self.view.toggle_requested.connect(toggle)
        actions = self.table.cellWidget(0, 4)
        old_edit = next(b for b in actions.findChildren(QPushButton) if b.text() == '编辑')
        old_delete = next(b for b in actions.findChildren(QPushButton) if b.text() == '删除')
        old_checkbox = self.table.cellWidget(0, 1).findChild(CheckBox)
        # setCellWidget queues deletion; directly emit before deferred Qt deletion
        # to model a delayed input from an old view.
        self.view.set_rules([self.second, self.first])
        old_edit.clicked.emit(False)
        old_delete.clicked.emit(False)
        old_checkbox.clicked.emit(False)
        edit.assert_not_called(); delete.assert_not_called(); toggle.assert_not_called()
        self.view.set_rules([self.second])
        actions = self.table.cellWidget(0, 4)
        next(b for b in actions.findChildren(QPushButton) if b.text() == '编辑').click()
        edit.assert_called_once_with('second')

    def test_resize_preserves_visible_rows_and_selection_from_hidden_column(self):
        self.view.set_rules([rule(str(i), '内容') for i in range(40)])
        self.view.resize(1100, 280)
        self.app.processEvents()
        self.table.setCurrentCell(0, 2)
        self.table.selectRow(0)
        self.table.setCurrentCell(0, 2)
        bar = self.table.verticalScrollBar()
        for position in (0, bar.maximum() // 2, bar.maximum()):
            bar.setValue(position)
            self.app.processEvents()
            first_row = self.table.rowAt(0)
            self.view.resize(500, 280)
            self.app.processEvents()
            self.assertEqual(self.table.rowAt(0), first_row)
            self.assertEqual(self.table.currentRow(), 0)
            self.assertEqual(self.table.item(0, 0).data(Qt.ItemDataRole.UserRole), '0')
            self.view.resize(1100, 280)
            self.app.processEvents()
            self.assertEqual(self.table.rowAt(0), first_row)

    def test_compact_summary_mouse_select_and_double_click_edit(self):
        edit = Mock()
        self.view.edit_requested.connect(edit)
        label = self.table.cellWidget(1, 0).findChild(QLabel, 'strategy-compact-name')
        QTest.mouseClick(label, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        self.assertEqual(self.table.currentRow(), 1)
        QTest.mouseDClick(label, Qt.MouseButton.LeftButton)
        self.app.processEvents()
        edit.assert_called_once_with('second')

    def test_selection_follows_unique_id_and_filter_clears_removed_selection(self):
        table = self.table
        table.setCurrentCell(1, 1)
        table.selectRow(1)
        table.setCurrentCell(1, 1)
        self.view.set_rules([self.second, self.first])
        self.assertEqual(table.currentRow(), 0)
        self.assertEqual(table.currentColumn(), 1)
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 'second')
        self.assertEqual([i.row() for i in table.selectionModel().selectedRows(0)], [0])
        self.view.set_rules([self.first])
        self.assertEqual(table.currentRow(), -1)
        self.assertFalse(table.selectionModel().selectedRows(0))

    def test_duplicate_ids_do_not_select_ambiguous_rule(self):
        self.table.setCurrentCell(0, 0)
        duplicate = dict(self.first, reply='不同内容')
        self.view.set_rules([self.first, duplicate])
        self.assertEqual(self.table.currentRow(), -1)
        self.assertFalse(self.table.selectionModel().selectedRows(0))
        edit, delete, toggle = Mock(), Mock(), Mock()
        self.view.edit_requested.connect(edit)
        self.view.delete_requested.connect(delete)
        self.view.toggle_requested.connect(toggle)
        for row in range(2):
            checkbox = self.table.cellWidget(row, 1).findChild(CheckBox)
            self.assertFalse(checkbox.isEnabled())
            checkbox.click()
            for button in self.table.cellWidget(row, 4).findChildren(QPushButton):
                self.assertFalse(button.isEnabled())
                button.click()
            self.table.cellDoubleClicked.emit(row, 0)
        edit.assert_not_called(); delete.assert_not_called(); toggle.assert_not_called()

    def test_double_click_after_reorder_does_not_open_a_different_rule(self):
        edit = Mock()
        self.view.edit_requested.connect(edit)
        old = self.table.cellWidget(1, 0).findChild(QLabel, 'strategy-compact-name')
        QTest.mouseClick(old, Qt.MouseButton.LeftButton)
        self.view.set_rules([self.second, self.first])
        replacement = self.table.cellWidget(1, 0).findChild(QLabel, 'strategy-compact-name')
        QTest.mouseDClick(replacement, Qt.MouseButton.LeftButton)
        edit.assert_not_called()
        QTest.mouseClick(replacement, Qt.MouseButton.LeftButton)
        QTest.mouseDClick(replacement, Qt.MouseButton.LeftButton)
        edit.assert_called_once_with('first')


if __name__ == '__main__':
    unittest.main()
