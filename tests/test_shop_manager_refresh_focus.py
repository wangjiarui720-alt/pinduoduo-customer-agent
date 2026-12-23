"""Offline focus safety when store-management rows are rebuilt."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch
from PyQt6.QtCore import Qt, QEvent, QPoint, QSignalBlocker
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QPushButton, QCheckBox
from PyQt6 import sip
from tests import test_shop_manager_wide_reception_status as fixtures


class ShopManagerRefreshFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.WideReceptionStatusTests.setUpClass()
        cls.app = fixtures.WideReceptionStatusTests.app

    def setUp(self):
        self.fixture = fixtures.WideReceptionStatusTests('runTest')
        self.fixture.setUp()
        self.fixture.host._identity_epochs = {}
        self.ui = self.fixture.ui
        self.sid = self.fixture.a['session_id']
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.ui.activateWindow()
        self.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()

    def button(self, title='设置'):
        row = self.fixture.row(self.sid)
        self.ui.table.scrollToItem(self.ui.table.item(row, 7))
        self.app.processEvents()
        return next(b for b in self.ui.table.cellWidget(row, 7).findChildren(QPushButton) if b.text() == title)

    def rebuild(self):
        self.fixture.states[self.sid].update(phase='BLOCKED', enabled=False, ready=False, reason='BLOCKED')
        self.ui.refresh_sessions()
        self.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_status_update_restores_same_row_button(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertTrue(old.hasFocus())
        self.rebuild()
        self.assertTrue(sip.isdeleted(old))
        self.assertTrue(self.button().hasFocus())

    def test_row_cleanup_preserves_control_replaced_during_hide(self):
        row = self.fixture.row(self.sid)
        old = self.ui.table.cellWidget(row, 1)
        replacement = QPushButton("新的控件")

        def replace_control():
            self.ui.table.setCellWidget(row, 1, replacement)

        with patch.object(old, "hide", side_effect=replace_control):
            self.ui._row_controls(row, self.sid)

        self.assertIs(self.ui.table.cellWidget(row, 1), replacement)

    def test_user_focus_change_during_rebuild_is_not_stolen(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        def change(_old, new):
            if new is self.ui.table:
                self.ui.search_edit.setFocus()
        self.app.focusChanged.connect(change)
        try:
            self.rebuild()
        finally:
            self.app.focusChanged.disconnect(change)
        self.assertTrue(self.ui.search_edit.hasFocus())
        self.assertFalse(self.button().hasFocus())

    def test_binding_change_during_rebuild_does_not_restore(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        def change(_old, new):
            if new is self.ui.table:
                self.fixture.registry.rename(self.sid, '重绑定测试店')
        self.app.focusChanged.connect(change)
        try:
            self.rebuild()
        finally:
            self.app.focusChanged.disconnect(change)
        self.assertFalse(self.button().hasFocus())

    def test_binding_change_before_rebuild_does_not_restore(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        self.fixture.registry.rename(self.sid, '刷新前已变化的店铺')
        self.rebuild()
        self.assertTrue(sip.isdeleted(old))
        self.assertFalse(self.button().hasFocus())

    def test_identity_epoch_change_before_rebuild_does_not_restore(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        self.fixture.host._identity_epochs = {self.sid: 1}
        self.rebuild()
        self.assertTrue(sip.isdeleted(old))
        self.assertFalse(self.button().hasFocus())

    def test_missing_identity_epoch_does_not_restore(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        del self.fixture.host._identity_epochs
        self.rebuild()
        self.assertTrue(sip.isdeleted(old))
        self.assertFalse(self.button().hasFocus())

    def test_selection_round_trip_does_not_restore(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        def change(_old, new):
            if new is self.ui.table:
                self.ui.table.selectRow(self.fixture.row(self.fixture.b['session_id']))
                self.ui.table.selectRow(self.fixture.row(self.sid))
        self.app.focusChanged.connect(change)
        try:
            self.rebuild()
        finally:
            self.app.focusChanged.disconnect(change)
        self.assertFalse(self.button().hasFocus())

    def test_filter_change_during_parking_rebuilds_new_scope(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        def change(_old, new):
            if new is self.ui.table:
                with QSignalBlocker(self.ui.search_edit):
                    self.ui.search_edit.setText('不匹配的模拟名称')
        self.app.focusChanged.connect(change)
        try:
            self.rebuild()
            self.app.processEvents()
        finally:
            self.app.focusChanged.disconnect(change)
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertTrue(sip.isdeleted(old))

    def test_compact_row_button_keeps_focus(self):
        self.ui.resize(480, 650)
        QTest.qWait(120)
        row = self.fixture.row(self.sid)
        self.ui.table.scrollToItem(self.ui.table.item(row, 1))
        self.app.processEvents()
        panel = self.ui.table.cellWidget(row, 1)._compact_panel
        old = next(b for b in panel.findChildren(QPushButton) if b.text() == '设置')
        old.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertTrue(old.hasFocus())
        self.rebuild()
        row = self.fixture.row(self.sid)
        panel = self.ui.table.cellWidget(row, 1)._compact_panel
        new = next(b for b in panel.findChildren(QPushButton) if b.text() == '设置')
        self.assertTrue(new.hasFocus())

    def test_compact_keyboard_focus_reveals_last_row_action(self):
        self.ui.resize(480, 425)
        QTest.qWait(120)
        table = self.ui.table
        viewport = table.viewport()
        panel = table.cellWidget(table.rowCount() - 1, 1)._compact_panel
        button = panel.findChild(QPushButton, "compact-shop-settings")
        self.ui.search_edit.setFocus()
        table.scrollToTop()
        self.assertGreater(button.mapTo(viewport, QPoint()).y() + button.height(), viewport.height())
        for _ in range(64):
            focused = self.app.focusWidget()
            if focused is button or focused is None:
                break
            QTest.keyClick(focused, Qt.Key.Key_Tab)
            self.app.processEvents()
        top = button.mapTo(viewport, QPoint()).y()
        self.assertTrue(button.hasFocus())
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(top + button.height(), viewport.height())

    def test_compact_backtab_reveals_first_row_action(self):
        self.ui.resize(480, 340)
        QTest.qWait(120)
        table = self.ui.table
        viewport = table.viewport()
        first = table.cellWidget(0, 1)._compact_panel.findChild(QPushButton, "compact-shop-settings")
        self.ui.search_edit.setFocus()
        table.scrollToBottom()
        self.app.processEvents()
        self.assertLess(first.mapTo(viewport, QPoint()).y(), 0)

        for _ in range(64):
            focused = self.app.focusWidget()
            if focused is first or focused is None:
                break
            QTest.keyClick(focused, Qt.Key.Key_Backtab)
            self.app.processEvents()
        top = first.mapTo(viewport, QPoint()).y()
        self.assertTrue(first.hasFocus())
        self.assertGreaterEqual(top, 0)
        self.assertLessEqual(top + first.height(), viewport.height())

    def test_wide_switch_keeps_focus_without_toggling(self):
        row = self.fixture.row(self.sid)
        self.ui.table.scrollToItem(self.ui.table.item(row, 3))
        self.app.processEvents()
        old = self.ui.table.cellWidget(row, 3).findChild(QCheckBox)
        old.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertTrue(old.hasFocus())
        self.fixture.host.fleet.set_enabled.reset_mock()
        self.rebuild()
        row = self.fixture.row(self.sid)
        new = self.ui.table.cellWidget(row, 3).findChild(QCheckBox)
        self.assertTrue(new.hasFocus())
        self.fixture.host.fleet.set_enabled.assert_not_called()

    def test_user_scroll_during_parking_is_preserved(self):
        for index in range(16):
            session = self.fixture.registry.create('douyin', f'模拟店 {index}')
            self.fixture.states[session['session_id']] = {
                'phase': 'OFF', 'enabled': False, 'ready': False, 'reason': ''}
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.sid = self.ui.table.item(self.ui.table.rowCount() - 1, 0).data(Qt.ItemDataRole.UserRole)
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertTrue(old.hasFocus())
        def change(_old, new):
            if new is self.ui.table:
                self.ui.table.verticalScrollBar().setValue(0)
        self.app.focusChanged.connect(change)
        try:
            self.rebuild()
        finally:
            self.app.focusChanged.disconnect(change)
        self.assertEqual(self.ui.table.verticalScrollBar().value(), 0)
        row = self.fixture.row(self.sid)
        new = next(b for b in self.ui.table.cellWidget(row, 7).findChildren(QPushButton) if b.text() == '设置')
        self.assertFalse(new.hasFocus())

    def test_session_reorder_keeps_the_visible_store_and_scroll_offset(self):
        for index in range(16):
            session = self.fixture.registry.create('douyin', f'模拟店 {index}')
            self.fixture.states[session['session_id']] = {
                'phase': 'OFF', 'enabled': False, 'ready': False, 'reason': ''}
        self.ui.refresh_sessions()
        table = self.ui.table
        role = Qt.ItemDataRole.UserRole
        anchor = table.item(4, 0).data(role)
        promoted = table.item(10, 0).data(role)
        selected = table.item(5, 0).data(role)
        table.selectRow(5)
        self.ui.search_edit.setFocus()
        bar = table.verticalScrollBar()
        bar.setValue(bar.value() + table.rowViewportPosition(4) + 11)
        self.app.processEvents()
        self.assertEqual(table.rowAt(0), 4)

        self.fixture.registry.touch(promoted)
        self.ui.refresh_sessions()
        self.app.processEvents()
        row = table.rowAt(0)
        self.assertEqual(table.item(0, 0).data(role), promoted)
        self.assertEqual(table.item(row, 0).data(role), anchor)
        self.assertEqual(table.rowViewportPosition(row), -11)
        self.assertEqual(self.ui._row_action_selected_sid(), selected)
        self.assertTrue(self.ui.search_edit.hasFocus())

        bar.setValue(0)
        self.fixture.registry.touch(selected)
        self.ui.refresh_sessions()
        self.assertEqual(bar.value(), 0)
        self.assertEqual(table.item(0, 0).data(role), selected)

    def test_partly_visible_row_does_not_scroll_back(self):
        for index in range(16):
            session = self.fixture.registry.create('douyin', f'模拟店 {index}')
            self.fixture.states[session['session_id']] = {
                'phase': 'OFF', 'enabled': False, 'ready': False, 'reason': ''}
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.sid = self.ui.table.item(8, 0).data(Qt.ItemDataRole.UserRole)
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        viewport = self.ui.table.viewport()
        top = old.mapTo(viewport, old.rect().topLeft()).y()
        bar = self.ui.table.verticalScrollBar()
        bar.setValue(bar.value() + top + old.height() // 2)
        self.app.processEvents()
        position = bar.value()
        self.assertLess(old.mapTo(viewport, old.rect().topLeft()).y(), 0)
        self.rebuild()
        self.assertEqual(bar.value(), position)
        row = self.fixture.row(self.sid)
        new = next(b for b in self.ui.table.cellWidget(row, 7).findChildren(QPushButton) if b.text() == '设置')
        self.assertFalse(new.hasFocus())

    def test_reentrant_refresh_during_parking_preserves_newer_refresh(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        triggered = []
        def change(_old, new):
            if new is self.ui.table and not triggered:
                triggered.append(True)
                self.ui.refresh_sessions()
        self.app.focusChanged.connect(change)
        try:
            self.rebuild()
        finally:
            self.app.focusChanged.disconnect(change)
        self.assertEqual(triggered, [True])
        self.assertFalse(self.button().hasFocus())
        self.assertEqual(self.ui.table.rowCount(), 2)

    def test_exception_during_rebuild_does_not_restore(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        with patch.object(self.ui, '_row_controls', side_effect=RuntimeError('synthetic')):
            self.rebuild()
        self.assertTrue(self.ui._read_failed)
        self.assertFalse(old.hasFocus() if not sip.isdeleted(old) else False)

    def test_fleet_failure_does_not_restore(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        with patch.object(self.fixture.host.fleet, 'metadata', side_effect=RuntimeError('synthetic')):
            self.rebuild()
        self.assertTrue(self.ui._read_failed)
        self.assertFalse(self.button().hasFocus())

    def test_binding_read_failure_after_rebuild_does_not_restore(self):
        old = self.button()
        old.setFocus(Qt.FocusReason.TabFocusReason)
        original = self.fixture.registry.get
        def fail_after_rebuild():
            self.fixture.registry.get = Mock(side_effect=OSError('synthetic'))
        try:
            with patch.object(self.ui, '_update_controls', side_effect=fail_after_rebuild):
                self.rebuild()
        finally:
            self.fixture.registry.get = original
        self.assertFalse(self.button().hasFocus())

    def test_close_during_focus_callback_in_subprocess(self):
        code = r'''
from PyQt6 import sip
from PyQt6.QtCore import Qt, QEvent
from PyQt6.QtWidgets import QPushButton
from tests.test_shop_manager_wide_reception_status import WideReceptionStatusTests as T
T.setUpClass()
c = T('runTest'); c.setUp(); c.host._identity_epochs = {}
c.ui._row_snapshot = None; c.ui.refresh_sessions()
row = c.row(c.a['session_id'])
c.ui.table.scrollToItem(c.ui.table.item(row, 7)); c.app.processEvents()
button = next(x for x in c.ui.table.cellWidget(row, 7).findChildren(QPushButton) if x.text() == '设置')
button.setFocus(Qt.FocusReason.TabFocusReason)
page = c.ui
closed = [False]
def dispose(_old, new):
    if not closed[0] and new is page.table:
        closed[0] = True
        page.close()
        page.deleteLater()
c.app.focusChanged.connect(dispose)
c.states[c.a['session_id']].update(phase='BLOCKED', enabled=False, ready=False, reason='BLOCKED')
page.refresh_sessions()
c.app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
c.app.processEvents()
assert closed[0] and sip.isdeleted(page)
print('RETURNED')
'''
        result = subprocess.run([sys.executable, '-X', 'utf8', '-X', 'faulthandler', '-c', code],
                                capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr[-1200:])
        self.assertIn('RETURNED', result.stdout)


if __name__ == '__main__':
    unittest.main()
