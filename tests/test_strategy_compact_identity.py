"""Compact strategy rows retain real rule identities and usable controls."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QEvent, QPoint, Qt
from PyQt6.QtGui import QFont, QKeyEvent, QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QWidget, QVBoxLayout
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
            document = QTextDocument()
            document.setHtml(reply.toolTip())
            self.assertIn(self.first['reply'], document.toPlainText())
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

    def test_large_fonts_keep_summary_and_actions_usable(self):
        for width in (500, 1100):
            for size in (10, 20, 32):
                with self.subTest(width=width, point_size=size):
                    font = QFont(self.table.font())
                    font.setPointSize(size)
                    self.table.setFont(font)
                    self.view.resize(width, 350)
                    self.app.processEvents()
                    row = self.table.rowHeight(0)
                    if self.table.compact:
                        for label in self.table.cellWidget(0, 0).findChildren(QLabel):
                            self.assertGreaterEqual(label.height(), label.fontMetrics().height())
                    self.assertGreaterEqual(row, 3 * self.table.fontMetrics().lineSpacing())
                    actions = self.table.cellWidget(0, 4)
                    for button in actions.findChildren(QPushButton):
                        self.assertGreaterEqual(button.height(), button.fontMetrics().height())
                        self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()))
                    self.table.horizontalScrollBar().setValue(self.table.horizontalScrollBar().maximum())
                    self.app.processEvents()
                    for button in actions.findChildren(QPushButton):
                        rect = button.rect().translated(button.mapTo(self.table.viewport(), QPoint()))
                        self.assertTrue(self.table.viewport().rect().contains(rect), (width, size, button.text()))
                    if self.table.horizontalScrollBar().maximum() > 0:
                        self.table.setFocus()
                        self.app.processEvents()
                        self.table.horizontalScrollBar().setValue(0)
                        buttons = actions.findChildren(QPushButton)
                        button = buttons[-1]
                        button.setFocus(Qt.FocusReason.TabFocusReason)
                        self.app.processEvents()
                        self.assertTrue(button.hasFocus())
                        rect = button.rect().translated(button.mapTo(self.table.viewport(), QPoint()))
                        self.assertTrue(self.table.viewport().rect().contains(rect), (width, size, 'keyboard focus'))
                    self.assertEqual(self.table.item(0, 0).data(Qt.ItemDataRole.UserRole), 'first')

    def test_font_relayout_does_not_override_new_selection_or_scroll(self):
        rules = [rule(str(i), '内容') for i in range(30)]
        self.view.set_rules(rules)
        self.table.setCurrentCell(2, 1)
        self.table.selectRow(2)
        self.table.setCurrentCell(2, 1)
        bar = self.table.verticalScrollBar()
        bar.setValue(0)
        original_layout = self.table.doItemsLayout

        def change_during_layout():
            original_layout()
            self.view.set_rules(list(reversed(rules)))
            self.table.setCurrentCell(0, 1)
            self.table.selectRow(0)
            self.table.setCurrentCell(0, 1)
            bar.setValue(bar.maximum())

        font = QFont(self.table.font())
        font.setPointSize(24)
        with patch.object(self.table, 'doItemsLayout', side_effect=change_during_layout) as layout:
            self.table.setFont(font)
            self.app.processEvents()
            layout.assert_called()
        self.assertEqual(self.table.item(self.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), '29')
        self.assertEqual(bar.value(), bar.maximum())

    def test_width_relayout_does_not_override_refreshed_selection_or_scroll(self):
        rules = [rule(str(i), '内容') for i in range(30)]
        self.view.set_rules(rules)
        self.view.resize(1100, 280)
        self.app.processEvents()
        self.assertFalse(self.table.compact)
        bar = self.table.verticalScrollBar()
        bar.setValue(0)
        original_layout = self.table.doItemsLayout

        def change_during_layout():
            original_layout()
            self.view.set_rules(list(reversed(rules)))
            self.table.setCurrentCell(0, 1)
            self.table.selectRow(0)
            self.table.setCurrentCell(0, 1)
            bar.setValue(bar.maximum())

        with patch.object(self.table, 'doItemsLayout', side_effect=change_during_layout) as layout:
            self.view.resize(500, 280)
            self.app.processEvents()
            layout.assert_called()
        self.assertEqual(self.table.item(self.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), '29')
        self.assertEqual(bar.value(), bar.maximum())

    def test_focus_reveal_ignores_rebuilt_row(self):
        font = QFont(self.table.font())
        font.setPointSize(32)
        self.table.setFont(font)
        self.view.resize(1100, 350)
        self.app.processEvents()
        actions = self.table.cellWidget(0, 4)
        old_delete = next(b for b in actions.findChildren(QPushButton) if b.text() == '删除')
        old_delete.setFocus(Qt.FocusReason.TabFocusReason)
        self.view.set_rules([self.second, self.first])
        bar = self.table.horizontalScrollBar()
        bar.setValue(0)
        self.app.processEvents()
        self.assertEqual(bar.value(), 0)

    def test_focus_reveal_does_not_override_intervening_scroll(self):
        font = QFont(self.table.font())
        font.setPointSize(32)
        self.table.setFont(font)
        self.view.resize(1100, 350)
        self.app.processEvents()
        bar = self.table.horizontalScrollBar()
        self.assertGreater(bar.maximum(), 2)
        bar.setValue(0)
        actions = self.table.cellWidget(0, 4)
        button = next(b for b in actions.findChildren(QPushButton) if b.text() == '删除')
        button.setFocus(Qt.FocusReason.TabFocusReason)
        chosen = bar.maximum() // 2
        bar.setValue(chosen)
        self.app.processEvents()
        self.assertEqual(bar.value(), chosen)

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


    def test_action_tab_focus_and_activation_preserve_rule_identity(self):
        edit_handler, delete_handler = Mock(), Mock()
        self.view.edit_requested.connect(edit_handler)
        self.view.delete_requested.connect(delete_handler)
        for width, size in ((500, 10), (1100, 20), (500, 32)):
            with self.subTest(width=width, size=size):
                font = QFont(self.table.font()); font.setPointSize(size)
                self.table.setFont(font); self.view.resize(width, 350)
                self.app.processEvents()
                actions = self.table.cellWidget(0, 4)
                edit = next(b for b in actions.findChildren(QPushButton) if b.text() == '编辑')
                delete = next(b for b in actions.findChildren(QPushButton) if b.text() == '删除')
                edit.setFocus(Qt.FocusReason.TabFocusReason); self.app.processEvents()
                self.assertTrue(edit.hasFocus())
                QTest.keyClick(edit, Qt.Key.Key_Tab); self.app.processEvents()
                self.assertTrue(delete.hasFocus())
                QTest.keyClick(delete, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
                self.app.processEvents()
                self.assertTrue(edit.hasFocus())
                calls_before = edit_handler.call_count
                QTest.keyClick(edit, Qt.Key.Key_Return)
                self.assertEqual(edit_handler.call_count, calls_before + 1)
                QTest.keyClick(edit, Qt.Key.Key_Space)
                edit_handler.assert_called_with('first')
                QTest.keyClick(edit, Qt.Key.Key_Tab); self.app.processEvents()
                self.assertTrue(delete.hasFocus())
                QTest.keyClick(delete, Qt.Key.Key_Return)
                delete_handler.assert_called_with('first')
                QTest.keyClick(delete, Qt.Key.Key_Space)
                delete_handler.assert_called_with('first')
        self.assertEqual(edit_handler.call_count, 6)
        self.assertEqual(delete_handler.call_count, 6)

    def test_action_tab_rebuilt_rows_keep_current_rule_identity(self):
        handler = Mock()
        self.view.delete_requested.connect(handler)
        old = self.table.cellWidget(0, 4).findChildren(QPushButton)[0]
        old.setFocus(Qt.FocusReason.TabFocusReason); self.app.processEvents()
        self.view.set_rules([self.second, self.first]); self.app.processEvents()
        current = self.table.cellWidget(0, 4)
        edit = next(b for b in current.findChildren(QPushButton) if b.text() == '编辑')
        delete = next(b for b in current.findChildren(QPushButton) if b.text() == '删除')
        edit.setFocus(Qt.FocusReason.TabFocusReason); self.app.processEvents()
        QTest.keyClick(edit, Qt.Key.Key_Tab); self.app.processEvents()
        self.assertTrue(delete.hasFocus())
        QTest.keyClick(delete, Qt.Key.Key_Space)
        handler.assert_called_once_with('second')

    def test_action_enter_ignores_modifiers_autorepeat_and_stale_scope(self):
        handler = Mock()
        self.view.edit_requested.connect(handler)
        old_edit = next(b for b in self.table.cellWidget(0, 4).findChildren(QPushButton)
                        if b.text() == '编辑')
        old_edit.setFocus(Qt.FocusReason.TabFocusReason); self.app.processEvents()
        QTest.keyClick(old_edit, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(old_edit, Qt.Key.Key_Enter, Qt.KeyboardModifier.AltModifier)
        repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                           Qt.KeyboardModifier.NoModifier, '', True, 1)
        self.app.sendEvent(old_edit, repeat)
        handler.assert_not_called()
        self.view.set_rules([self.second, self.first])
        # Old widget remains allocated until Qt processes deferred deletion.
        QTest.keyClick(old_edit, Qt.Key.Key_Return)
        handler.assert_not_called()
        current = next(b for b in self.table.cellWidget(0, 4).findChildren(QPushButton)
                       if b.text() == '编辑')
        current.setFocus(Qt.FocusReason.TabFocusReason); self.app.processEvents()
        QTest.keyClick(current, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
        handler.assert_called_once_with('second')

    def test_table_tab_still_navigates_enabled_cell(self):
        self.table.setCurrentCell(0, 0)
        self.table.setFocus(); self.app.processEvents()
        QTest.keyClick(self.table, Qt.Key.Key_Tab); self.app.processEvents()
        self.assertEqual((self.table.currentRow(), self.table.currentColumn()), (0, 1))

    def test_tab_and_backtab_traverse_rows_skip_disabled_and_leave_table(self):
        shell = QWidget(); layout = QVBoxLayout(shell)
        before, after = QPushButton('before'), QPushButton('after')
        view = ReceptionStrategyOverview()
        layout.addWidget(before); layout.addWidget(view); layout.addWidget(after)
        first, duplicate, last = rule('first', 'one'), rule('dup', 'duplicate'), rule('last', 'last')
        view.set_rules([first, duplicate, duplicate, last])
        shell.resize(500, 400); shell.show(); shell.activateWindow(); self.app.processEvents()
        self.addCleanup(shell.close)
        table = view.table
        def controls(row):
            check = table.cellWidget(row, 1).findChild(CheckBox)
            buttons = table.cellWidget(row, 4).findChildren(QPushButton)
            return check, next(b for b in buttons if b.text() == '编辑'), next(b for b in buttons if b.text() == '删除')
        first_check, first_edit, first_delete = controls(0)
        last_check, last_edit, last_delete = controls(3)
        for row in (1, 2):
            self.assertTrue(all(not control.isEnabled() for control in controls(row)))
        for width in (500, 1100):
            shell.resize(width, 400); self.app.processEvents()
            first_edit.setFocus(Qt.FocusReason.TabFocusReason); self.app.processEvents()
            for expected in (first_delete, last_check, last_edit, last_delete, after):
                QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab); self.app.processEvents()
                self.assertIs(self.app.focusWidget(), expected)
            for expected in (last_delete, last_edit, last_check, first_delete, first_edit, first_check, table):
                QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
                self.app.processEvents()
                self.assertIs(self.app.focusWidget(), expected)
            QTest.keyClick(table, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier); self.app.processEvents()
            QTest.keyClick(table, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier); self.app.processEvents()
            self.assertIs(self.app.focusWidget(), before)

    def test_backtab_from_after_reveals_last_control_and_retains_rule_id(self):
        shell = QWidget(); layout = QVBoxLayout(shell)
        before, after = QPushButton('before'), QPushButton('after')
        view = ReceptionStrategyOverview()
        layout.addWidget(before); layout.addWidget(view); layout.addWidget(after)
        view.set_rules([rule(str(i), '内容') for i in range(20)])
        shell.resize(500, 320); shell.show(); shell.activateWindow(); self.app.processEvents()
        self.addCleanup(shell.close)
        handler = Mock(); view.delete_requested.connect(handler)
        after.setFocus(); self.app.processEvents()
        QTest.keyClick(after, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
        self.app.processEvents()
        last_actions = view.table.cellWidget(19, 4)
        last_delete = next(b for b in last_actions.findChildren(QPushButton) if b.text() == '删除')
        self.assertIs(self.app.focusWidget(), last_delete)
        rect = last_delete.rect().translated(last_delete.mapTo(view.table.viewport(), QPoint()))
        self.assertTrue(view.table.viewport().rect().contains(rect))
        QTest.keyClick(last_delete, Qt.Key.Key_Return)
        handler.assert_called_once_with('19')
        for expected_text in ('编辑', None):
            QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier)
            self.app.processEvents()
            focus = self.app.focusWidget()
            if expected_text is not None:
                self.assertEqual(focus.text(), expected_text)
            else:
                self.assertIs(focus, view.table.cellWidget(19, 1).findChild(CheckBox))
            rect = focus.rect().translated(focus.mapTo(view.table.viewport(), QPoint()))
            self.assertTrue(view.table.viewport().rect().contains(rect))

    def test_disabled_duplicate_rule_actions_ignore_enter_and_space(self):
        handler = Mock()
        self.view.delete_requested.connect(handler)
        self.view.set_rules([self.first, self.first]); self.app.processEvents()
        delete = next(b for b in self.table.cellWidget(0, 4).findChildren(QPushButton)
                      if b.text() == '删除')
        self.assertFalse(delete.isEnabled())
        QTest.keyClick(delete, Qt.Key.Key_Return)
        QTest.keyClick(delete, Qt.Key.Key_Space)
        handler.assert_not_called()


if __name__ == '__main__':
    unittest.main()
