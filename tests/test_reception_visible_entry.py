"""Visible per-shop reception control: isolated Qt and fake fleet only."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt, QSignalBlocker
from PyQt6.QtTest import QTest

from tests import test_native_reception as fixture


class ReceptionVisibleEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.NativeReceptionTests.setUpClass()
        cls.app = fixture.NativeReceptionTests.app

    def setUp(self):
        self.fx = fixture.NativeReceptionTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui = self.fx.ui
        self.ui.resize(1100, 650)
        self.ui.open_session(self.fx.a['session_id'])
        self.ui.ensure_session_browser(self.fx.b['session_id'])
        self.ui.show()
        self.app.processEvents()
        self.ui.reception_status_summary.show()
        self.ui.fleet = SimpleNamespace(set_enabled=Mock(), store_metadata=lambda _sid: {})
        self.ui._restore_auto_controls = Mock()
        self.ui._cancel_pilot_once = Mock()
        self.button = self.ui.auto_reply_button
        self.button.setEnabled(True)
        with QSignalBlocker(self.button):
            self.button.setChecked(False)

    def tearDown(self):
        # The real close path expects a full coordinator, not this UI fake.
        self.ui.fleet = None

    def test_visible_even_when_details_folded_and_click_uses_original_handler(self):
        ui = self.ui
        self.assertTrue(ui.reception_status_summary.isAncestorOf(self.button))
        self.assertTrue(self.button.isVisible())
        ui.reception_status_toggle.setChecked(False)
        self.app.processEvents()
        self.assertTrue(self.button.isVisible())
        self.assertTrue(ui.reception_status_scroll.isVisible())
        self.assertFalse(ui.reception_pending_toggle.isVisible())
        ui.source_text.setPlainText('未发送的问题')
        ui.draft_text.setPlainText('未发送的草稿')
        page = ui.pages.currentWidget()
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        ui.fleet.set_enabled.assert_called_once_with(self.fx.a['session_id'], True)
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertEqual(ui.source_text.toPlainText(), '未发送的问题')
        self.assertEqual(ui.draft_text.toPlainText(), '未发送的草稿')

    def test_mouse_press_then_switch_and_return_does_not_toggle_either_shop(self):
        ui = self.ui
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        ui.current_session_id = self.fx.b['session_id']
        ui._shop_card_menu_epoch += 1
        ui.pages.setCurrentWidget(ui.browsers[self.fx.b['session_id']])
        ui.current_session_id = self.fx.a['session_id']
        ui._shop_card_menu_epoch += 1
        ui.pages.setCurrentWidget(ui.browsers[self.fx.a['session_id']])
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        ui.fleet.set_enabled.assert_not_called()
        self.assertFalse(self.button.isChecked())
        self.assertTrue(ui.reception_press_warning.isVisible())

    def test_keyboard_press_then_rebinding_is_rejected(self):
        ui = self.ui
        sid = self.fx.a['session_id']
        record = self.fx.registry.get(sid)
        self.button.setFocus()
        QTest.keyPress(self.button, Qt.Key.Key_Space)
        with patch.object(ui.registry, 'get', return_value=dict(record, user_id='changed')):
            QTest.keyRelease(self.button, Qt.Key.Key_Space)
        ui.fleet.set_enabled.assert_not_called()
        self.assertFalse(self.button.isChecked())

    def test_real_shop_switch_while_pressed_never_targets_new_shop(self):
        ui = self.ui
        ui.draft_text.setPlainText('原店草稿')
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        fleet = ui.fleet
        ui.fleet = None
        try:
            ui.open_session(self.fx.b['session_id'])
        finally:
            ui.fleet = fleet
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assertEqual(ui.current_session_id, self.fx.b['session_id'])
        ui.fleet.set_enabled.assert_not_called()
        self.assertEqual(ui.draft_states[self.fx.a['session_id']]['draft'], '原店草稿')

    def test_disabled_and_pilot_restriction_do_not_start_reception(self):
        ui = self.ui
        self.button.setEnabled(False)
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        ui.fleet.set_enabled.assert_not_called()
        self.button.setEnabled(True)
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '1'}):
            QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        ui.fleet.set_enabled.assert_not_called()

    def test_refresh_unchanged_scope_keeps_click_and_changed_switch_rejects(self):
        ui = self.ui
        # Establish the visual snapshot with the same fleet before testing a no-op refresh.
        ui.refresh_sessions()
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        with QSignalBlocker(self.button):
            self.button.setChecked(True)
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        ui.fleet.set_enabled.assert_not_called()
        with QSignalBlocker(self.button):
            self.button.setChecked(False)
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        ui.refresh_sessions()
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        ui.fleet.set_enabled.assert_called_once_with(self.fx.a['session_id'], True)

    def test_unreadable_binding_preserves_only_existing_same_shop_stop(self):
        ui = self.ui
        with patch.object(ui.registry, 'get', side_effect=RuntimeError('unreadable')):
            QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
            ui.fleet.set_enabled.assert_not_called()
            with QSignalBlocker(self.button):
                self.button.setChecked(True)
            QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        ui.fleet.set_enabled.assert_called_once_with(self.fx.a['session_id'], False)

    def test_unreadable_binding_and_changed_page_cannot_stop(self):
        ui = self.ui
        with QSignalBlocker(self.button):
            self.button.setChecked(True)
        with patch.object(ui.registry, 'get', side_effect=RuntimeError('unreadable')):
            QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
            ui.pages.setCurrentWidget(ui.browsers[self.fx.b['session_id']])
            QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        ui.fleet.set_enabled.assert_not_called()
        self.assertTrue(self.button.isChecked())

    def test_missing_press_scope_cannot_toggle(self):
        self.button.nextCheckState()
        self.ui.fleet.set_enabled.assert_not_called()
        self.assertFalse(self.button.isChecked())

    def test_page_changes_during_registry_read_reject_start_and_stop(self):
        ui = self.ui
        a = ui.browsers[self.fx.a['session_id']]
        b = ui.browsers[self.fx.b['session_id']]
        record = ui.registry.get(self.fx.a['session_id'])
        for checked in (False, True):
            with self.subTest(stopping=checked):
                ui.pages.setCurrentWidget(a)
                with QSignalBlocker(self.button):
                    self.button.setChecked(checked)
                QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
                changed = [False]
                def read(_sid):
                    if not changed[0]:
                        changed[0] = True
                        ui.pages.setCurrentWidget(b)
                    return record
                with patch.object(ui.registry, 'get', side_effect=read):
                    QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
                ui.fleet.set_enabled.assert_not_called()
                self.assertEqual(self.button.isChecked(), checked)

    def test_page_round_trip_during_registry_read_cannot_reuse_press(self):
        ui = self.ui
        a = ui.browsers[self.fx.a['session_id']]
        b = ui.browsers[self.fx.b['session_id']]
        record = ui.registry.get(self.fx.a['session_id'])
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        changed = [False]
        def read(_sid):
            if not changed[0]:
                changed[0] = True
                ui.pages.setCurrentWidget(b)
                ui.pages.setCurrentWidget(a)
            return record
        with patch.object(ui.registry, 'get', side_effect=read):
            QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        ui.fleet.set_enabled.assert_not_called()
        self.assertFalse(self.button.isChecked())

    def test_page_round_trip_while_press_scope_is_captured_is_rejected(self):
        ui = self.ui
        a = ui.browsers[self.fx.a['session_id']]
        b = ui.browsers[self.fx.b['session_id']]
        record = ui.registry.get(self.fx.a['session_id'])
        changed = [False]
        def read(_sid):
            if not changed[0]:
                changed[0] = True
                ui.pages.setCurrentWidget(b)
                ui.pages.setCurrentWidget(a)
            return record
        with patch.object(ui.registry, 'get', side_effect=read):
            QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        ui.fleet.set_enabled.assert_not_called()
        self.assertFalse(self.button.isChecked())


class ReceptionVisibleEntryRuntimeStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.NativeReceptionTests.setUpClass()
        cls.app = fixture.NativeReceptionTests.app

    def setUp(self):
        self.fx = fixture.NativeReceptionTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui = self.fx.ui
        self.sid = self.fx.b['session_id']
        self.fx.registry.bind_verified_identity(self.sid, {'success': True, 'platform': 'douyin',
                                                          'shop_id': 'shop', 'user_id': 'operator'})
        self.ui.open_session(self.sid)
        self.ui.account_states[self.sid] = 'verified'
        self.ui.resize(1100, 650)
        self.ui.show()
        self.app.processEvents()
        self.ui.reception_status_summary.show()

    def test_actual_restore_keeps_uncertain_and_pilot_restrictions(self):
        ui = self.ui
        state = {'enabled': False, 'ready': False, 'desired': False,
                 'phase': 'STOP_UNVERIFIED', 'stop_unverified': True}
        store = {'enabled': False, 'ready': False, 'phase': 'PAUSED'}
        fleet = SimpleNamespace(store_metadata=lambda _: state, set_enabled=Mock())
        capability = {'mode': 'send', 'can_observe': True, 'can_send': True}
        with patch.object(ui, '_store_factory_requested', True), \
             patch.object(ui, 'fleet', fleet), \
             patch.object(ui, 'store_runtime', SimpleNamespace(metadata=lambda _: store)), \
             patch.object(ui, 'store_source', SimpleNamespace(metadata=lambda _: {})), \
             patch.object(ui.auto_controller, 'has_unverified_dispatch', return_value=False) as uncertain, \
             patch.object(ui, '_auto_capability', return_value=capability):
            ui._restore_auto_controls()
            self.assertTrue(ui.auto_reply_button.isVisible())
            # Existing UI behaviour in this synthetic capability/state
            # combination is a request to the fleet, not proof of a start.
            # Fleet's real admission behaviour is outside this UI test.
            self.assertTrue(ui.auto_reply_button.isEnabled())
            QTest.mouseClick(ui.auto_reply_button, Qt.MouseButton.LeftButton)
            fleet.set_enabled.assert_called_once_with(self.sid, True)
            self.assertEqual(state['phase'], 'STOP_UNVERIFIED')
            self.assertIn('待核验', ui.auto_status_label.text())
            fleet.set_enabled.reset_mock()
            state['desired'] = True
            ui._restore_auto_controls()
            self.assertTrue(ui.auto_reply_button.isEnabled())
            self.assertTrue(ui.auto_reply_button.isChecked())
            QTest.mouseClick(ui.auto_reply_button, Qt.MouseButton.LeftButton)
            fleet.set_enabled.assert_called_once_with(self.sid, False)
            self.assertEqual(state['phase'], 'STOP_UNVERIFIED')
            fleet.set_enabled.reset_mock()
            state.update(phase='BLOCKED', reason='STORE_DELIVERY_UNVERIFIED', stop_unverified=False, desired=False)
            uncertain.return_value = True
            ui._restore_auto_controls()
            self.assertFalse(ui.auto_reply_button.isEnabled())
            self.assertIn('待核验', ui.auto_reply_button.text())
            QTest.mouseClick(ui.auto_reply_button, Qt.MouseButton.LeftButton)
            fleet.set_enabled.assert_not_called()
            state['desired'] = True
            ui._restore_auto_controls()
            self.assertTrue(ui.auto_reply_button.isEnabled())
            self.assertTrue(ui.auto_reply_button.isChecked())
            QTest.mouseClick(ui.auto_reply_button, Qt.MouseButton.LeftButton)
            fleet.set_enabled.assert_called_once_with(self.sid, False)
            self.assertIn('待核验', ui.auto_status_label.text())
            fleet.set_enabled.reset_mock()
            uncertain.return_value = False
            state.update(phase='PAUSED', reason='SOURCE_OR_PAGE_NOT_READY', desired=False)
            with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '1'}):
                ui._restore_auto_controls()
                self.assertFalse(ui.auto_reply_button.isEnabled())
                self.assertTrue(ui._shop_tools_action.defaultWidget().isAncestorOf(ui.pilot_button))
                QTest.mouseClick(ui.auto_reply_button, Qt.MouseButton.LeftButton)
            fleet.set_enabled.assert_not_called()


if __name__ == '__main__':
    unittest.main()
