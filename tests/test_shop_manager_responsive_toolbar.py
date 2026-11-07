"""Responsive toolbar layouts use the same controls without operating stores."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path

from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class ShopManagerResponsiveToolbarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / 'sessions.json')
        self.session = self.registry.create('pinduoduo', '店铺 A')
        self.host = FakeNativeHost(self.registry)
        self.before = self.registry.path.read_bytes()
        self.ui = ReceptionShopManagerUI(self.host)
        self.ui.refresh_timer.stop()
        self.ui.table.selectRow(0)
        self.ui.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
        self.ui.resize(400, 525)
        self.ui.show()
        QTest.qWait(100)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def assert_visible_in(self, scroll, widget):
        rect = widget.rect().translated(widget.mapTo(scroll.viewport(), QPoint()))
        self.assertTrue(scroll.viewport().rect().contains(rect),
                        f'{widget.objectName()} {rect} outside {scroll.viewport().rect()}')

    def test_filters_visible_without_horizontal_scroll_and_tab_follows_rows(self):
        ui = self.ui
        for width in (400, 480, 650):
            ui.resize(width, 525)
            QTest.qWait(50)
            self.assertEqual(ui.filter_scroll.horizontalScrollBar().maximum(), 0)
            for widget in (ui.platform_filter, ui.status_filter, ui.search_edit,
                           ui.refresh_button, ui.reset_button):
                self.assert_visible_in(ui.filter_scroll, widget)
        ui.resize(400, 525)
        QTest.qWait(50)
        ui.platform_filter.setFocus()
        QTest.keyClick(ui.platform_filter, Qt.Key.Key_Tab)
        self.assertTrue(ui.status_filter.hasFocus())
        self.assert_visible_in(ui.filter_scroll, ui.status_filter)
        QTest.keyClick(ui.status_filter, Qt.Key.Key_Tab)
        self.assertTrue(ui.search_edit.hasFocus())
        self.assert_visible_in(ui.filter_scroll, ui.search_edit)
        self.assertGreater(ui.table.viewport().height(), 68)
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_resize_preserves_search_focus_selection_and_checked_shop(self):
        ui = self.ui
        ui.search_edit.setText('店铺')
        ui.search_edit.setFocus()
        ui.search_edit.setSelection(0, 1)
        for width, height in ((900, 700), (400, 700), (400, 525), (480, 525)):
            ui.resize(width, height)
            QTest.qWait(50)
            self.assertEqual(ui.search_edit.text(), '店铺')
            self.assertTrue(ui.search_edit.hasFocus())
            self.assertEqual(ui.search_edit.selectedText(), '店')
            self.assertEqual(ui._selected_sid(), self.session['session_id'])
            self.assertEqual(ui.table.item(0, 0).checkState(), Qt.CheckState.Checked)
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_tall_narrow_wraps_actions_short_narrow_focus_scrolls(self):
        ui = self.ui
        ui.resize(400, 700)
        QTest.qWait(100)
        for scroll, controls in ((ui.batch_scroll, (ui.add_button, ui.delete_button,
                                                    ui.start_all_button, ui.pause_all_button)),
                                 (ui.actions_scroll, (ui.open_button, ui.login_button, ui.rename_button,
                                                      ui.settings_button, ui.strategy_button))):
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            for widget in controls:
                self.assert_visible_in(scroll, widget)
        header = ui.table.horizontalHeader().viewport()
        self.assertIs(ui.select_all_check.parentWidget(), header)
        self.assertTrue(header.rect().contains(ui.select_all_check.geometry()))
        ui.resize(400, 525)
        QTest.qWait(100)
        # Moving select-all into the table header can make the remaining
        # toolbar fit. If it does, each action must be visible without scroll.
        if ui.batch_scroll.horizontalScrollBar().maximum() == 0:
            for widget in (ui.add_button, ui.delete_button, ui.start_all_button, ui.pause_all_button):
                self.assert_visible_in(ui.batch_scroll, widget)
        ui.batch_scroll.horizontalScrollBar().setValue(0)
        # The fake host has no fleet, so enable this visual control solely to
        # exercise the keyboard route without invoking its action.
        ui.pause_all_button.setEnabled(True)
        ui.add_button.setFocus()
        QTest.keyClick(ui.add_button, Qt.Key.Key_Tab)
        self.assertTrue(ui.pause_all_button.hasFocus())
        QTest.qWait(20)
        self.assert_visible_in(ui.batch_scroll, ui.pause_all_button)
        self.assertGreater(ui.table.viewport().height(), 68)
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_very_narrow_filter_tab_scrolls_entire_focused_control_into_view(self):
        ui = self.ui
        ui.resize(320, 525)
        QTest.qWait(100)
        self.assertGreater(ui.filter_scroll.horizontalScrollBar().maximum(), 0)
        ui.platform_filter.setFocus()
        for widget in (ui.status_filter, ui.search_edit, ui.refresh_button, ui.reset_button):
            QTest.keyClick(QApplication.focusWidget(), Qt.Key.Key_Tab)
            QTest.qWait(10)
            self.assertTrue(widget.hasFocus())
            self.assert_visible_in(ui.filter_scroll, widget)

    def test_explicit_scroll_supersedes_queued_focus_reveal(self):
        ui = self.ui
        ui.resize(320, 525)
        QTest.qWait(100)
        ui.platform_filter.setFocus()
        QTest.qWait(20)
        ui.status_filter.setFocus()  # schedules a deferred focus correction
        bar = ui.filter_scroll.horizontalScrollBar()
        event = QWheelEvent(QPointF(5, 5), QPointF(5, 5), QPoint(), QPoint(0, 120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(ui.filter_scroll.viewport(), event)
        bar.setValue(0)
        QTest.qWait(30)
        self.assertEqual(bar.value(), 0)


if __name__ == '__main__':
    unittest.main()
