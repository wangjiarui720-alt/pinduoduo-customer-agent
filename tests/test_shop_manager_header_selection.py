"""The visible-only selection control stays usable in the scrolling header."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class ShopHeaderSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / 'sessions.json')
        self.a = self.registry.create('pinduoduo', 'Store A')
        self.b = self.registry.create('douyin', 'Store B')
        self.before = self.registry.path.read_bytes()
        self.host = FakeNativeHost(self.registry)
        self.host.delete_session = Mock()
        self.ui = ReceptionShopManagerUI(self.host)
        self.ui.refresh_timer.stop()
        self.ui.resize(1100, 700)
        self.ui.show()
        QTest.qWait(80)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def row(self, sid):
        return next(row for row in range(self.ui.table.rowCount())
                    if self.ui.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == sid)

    def assert_header_position(self):
        header = self.ui.table.horizontalHeader()
        control = self.ui.select_all_check
        self.assertIs(control.parentWidget(), header.viewport())
        self.assertEqual(control.x(), header.sectionViewportPosition(0) + 8)
        self.assertEqual(control.accessibleName(), '全选当前列表')
        self.assertIn('当前筛选', control.toolTip())

    def test_header_tracks_section_and_focus_restores_scrolled_control(self):
        ui = self.ui
        header = ui.table.horizontalHeader()
        self.assert_header_position()
        self.assertTrue(header.viewport().rect().contains(ui.select_all_check.geometry()))
        self.assertLess(ui.select_all_check.geometry().right(), header.sectionViewportPosition(0)
                        + header.sectionSize(0) // 2 - header.fontMetrics().horizontalAdvance('平台') // 2)
        for width in (400, 1100):
            ui.resize(width, 600)
            QTest.qWait(50)
            self.assert_header_position()
        header.moveSection(0, 1)
        self.app.processEvents()
        self.assert_header_position()
        header.moveSection(1, 0)
        ui.table.horizontalScrollBar().setValue(ui.table.horizontalScrollBar().maximum())
        self.app.processEvents()
        self.assert_header_position()
        ui.select_all_check.setFocus(Qt.FocusReason.TabFocusReason)
        self.app.processEvents()
        self.assertTrue(header.viewport().rect().contains(ui.select_all_check.geometry()))
        header.setSectionHidden(0, True)
        self.app.processEvents()
        self.assertTrue(ui.select_all_check.isHidden())
        header.setSectionHidden(0, False)
        self.app.processEvents()
        self.assertFalse(ui.select_all_check.isHidden())
        self.assert_header_position()
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_checkbox_tracks_checked_partial_and_keyboard(self):
        check = self.ui.select_all_check
        QTest.mouseClick(check, Qt.MouseButton.LeftButton, pos=QPoint(8, 12))
        self.assertEqual(check.checkState(), Qt.CheckState.Checked)
        self.assertEqual(self.ui._checked_sessions, {self.a['session_id'], self.b['session_id']})
        self.ui.table.item(self.row(self.a['session_id']), 0).setCheckState(Qt.CheckState.Unchecked)
        self.assertEqual(check.checkState(), Qt.CheckState.PartiallyChecked)
        check.setFocus()
        QTest.keyClick(check, Qt.Key.Key_Space)
        self.assertEqual(check.checkState(), Qt.CheckState.Checked)
        self.assertEqual(self.ui._checked_sessions, {self.a['session_id'], self.b['session_id']})
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_focus_reveals_header_without_resetting_vertical_scroll(self):
        for i in range(20):
            self.registry.create('pinduoduo', f'Extra {i}')
        self.ui.refresh_sessions()
        self.ui.resize(850, 400)
        QTest.qWait(80)
        vertical = self.ui.table.verticalScrollBar()
        horizontal = self.ui.table.horizontalScrollBar()
        self.assertGreater(vertical.maximum(), 0)
        self.assertGreater(horizontal.maximum(), 0)
        vertical.setValue(vertical.maximum())
        horizontal.setValue(horizontal.maximum())
        saved = vertical.value()
        self.ui.search_edit.setFocus()
        self.ui.select_all_check.setFocus(Qt.FocusReason.TabFocusReason)
        self.app.processEvents()
        self.assertEqual(vertical.value(), saved)
        self.assertTrue(self.ui.table.horizontalHeader().viewport().rect().contains(
            self.ui.select_all_check.geometry()))

    def test_keyboard_tab_and_shift_tab_reach_header_control(self):
        self.ui.add_button.setFocus()
        for _ in range(30):
            if self.ui.select_all_check.hasFocus():
                break
            QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
        self.assertTrue(self.ui.select_all_check.hasFocus())
        QTest.keyClick(self.ui.select_all_check, Qt.Key.Key_Tab)
        next_widget = QApplication.focusWidget()
        self.assertIsNot(next_widget, self.ui.select_all_check)
        QTest.keyClick(next_widget, Qt.Key.Key_Backtab)
        self.assertTrue(self.ui.select_all_check.hasFocus())

    def test_filtered_delete_confirmation_uses_visible_ids_only(self):
        QTest.mouseClick(self.ui.select_all_check, Qt.MouseButton.LeftButton, pos=QPoint(8, 12))
        self.ui.search_edit.setText('Store A')
        self.app.processEvents()
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.select_all_check.checkState(), Qt.CheckState.Checked)
        with patch('ui.reception_shop_manager.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes) as question:
            self.ui.delete_button.click()
        self.assertIn('Store A', question.call_args.args[2])
        self.assertNotIn('Store B', question.call_args.args[2])
        self.host.delete_session.assert_called_once_with(self.a['session_id'])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_empty_or_failed_list_disables_header_control(self):
        with patch.object(self.registry, 'list_sessions', side_effect=OSError('unavailable')):
            self.ui.refresh_sessions()
            self.assertFalse(self.ui.select_all_check.isEnabled())
        with patch.object(self.registry, 'list_sessions', return_value=[]):
            self.ui.refresh_sessions()
            self.assertEqual(self.ui.table.rowCount(), 0)
            self.assertFalse(self.ui.select_all_check.isEnabled())
            self.assertEqual(self.ui.select_all_check.checkState(), Qt.CheckState.Unchecked)
        self.assertEqual(self.registry.path.read_bytes(), self.before)


if __name__ == '__main__':
    unittest.main()
