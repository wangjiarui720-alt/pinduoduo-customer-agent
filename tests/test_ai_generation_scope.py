"""AI policy press remains bound to the visible shop in the fake Qt host."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import QEvent, Qt, QSignalBlocker
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI


class AIGenerationScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / 'sessions.json')
        self.a = self.registry.create('pinduoduo', 'FAKE_A')
        self.b = self.registry.create('douyin', 'FAKE_B')
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
                                    import_legacy=False, enable_auto_reply=False,
                                    enable_identity_probe=False)
        self.ui.resize(1100, 650)
        self.ui.open_session(self.a['session_id'])
        self.ui.ensure_session_browser(self.b['session_id'])
        self.ui.show()
        self.ui.shop_tools_menu.popup(self.ui.mapToGlobal(self.ui.rect().center()))
        self.app.processEvents()
        self.ui._restore_auto_controls = Mock()
        self.ui._cancel_pilot_once = Mock()
        self.fleet = SimpleNamespace(set_ai_enabled=Mock(), pause=Mock())
        self.ui.fleet = self.fleet
        self.button = self.ui.ai_generation_button
        self.button.setEnabled(True)
        with QSignalBlocker(self.button):
            self.button.setChecked(False)

    def tearDown(self):
        self.ui.fleet = None
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def switch(self, sid):
        self.ui.fleet = None
        try:
            self.ui.open_session(sid)
        finally:
            self.ui.fleet = self.fleet
        self.button.setEnabled(True)

    def assert_no_policy_change(self):
        self.fleet.set_ai_enabled.assert_not_called()
        self.fleet.pause.assert_not_called()
        self.ui._cancel_pilot_once.assert_not_called()

    def test_mouse_and_space_apply_only_to_same_shop(self):
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.fleet.set_ai_enabled.assert_called_once_with(self.a['session_id'], True)
        self.fleet.pause.assert_not_called()
        self.fleet.set_ai_enabled.reset_mock()
        self.button.setFocus()
        QTest.keyClick(self.button, Qt.Key.Key_Space)
        self.fleet.pause.assert_called_once_with([self.a['session_id']])
        self.fleet.set_ai_enabled.assert_called_once_with(self.a['session_id'], False)

    def test_mouse_press_switch_never_changes_new_or_original_shop(self):
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        self.switch(self.b['session_id'])
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assert_no_policy_change()

    def test_switch_away_and_back_invalidates_original_press(self):
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        self.switch(self.b['session_id'])
        self.switch(self.a['session_id'])
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assert_no_policy_change()

    def test_key_press_then_binding_change_does_not_change_policy(self):
        original = self.registry.get(self.a['session_id'])
        self.button.setFocus()
        QTest.keyPress(self.button, Qt.Key.Key_Space)
        with patch.object(self.registry, 'get', return_value=dict(original, user_id='changed')):
            QTest.keyRelease(self.button, Qt.Key.Key_Space)
        self.assert_no_policy_change()

    def test_ai_state_changes_during_press_do_not_apply_old_click(self):
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        with QSignalBlocker(self.button):
            self.button.setChecked(True)
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assert_no_policy_change()
        self.assertTrue(self.button.isChecked())

    def test_unreadable_binding_and_disabled_button_do_not_change_policy(self):
        with patch.object(self.registry, 'get', side_effect=RuntimeError('unavailable')):
            QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.assert_no_policy_change()
        self.button.setEnabled(False)
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.assert_no_policy_change()

    def test_delete_or_page_switch_during_press_is_rejected(self):
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        self.ui._deleting_sessions.add(self.a['session_id'])
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assert_no_policy_change()
        self.ui._deleting_sessions.clear()
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        self.ui.pages.setCurrentWidget(self.ui.browsers[self.b['session_id']])
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assert_no_policy_change()

    def test_focus_loss_during_key_press_is_rejected(self):
        self.button.setFocus()
        QTest.keyPress(self.button, Qt.Key.Key_Space)
        self.button.clearFocus()
        QTest.keyRelease(self.button, Qt.Key.Key_Space)
        self.assert_no_policy_change()

    def test_modifier_repeat_and_return_keep_prior_keyboard_behavior(self):
        self.button.setFocus()
        QTest.keyClick(self.button, Qt.Key.Key_Space, Qt.KeyboardModifier.ControlModifier)
        repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Space,
                           Qt.KeyboardModifier.NoModifier, ' ', True, 1)
        self.app.sendEvent(self.button, repeat)
        QTest.keyClick(self.button, Qt.Key.Key_Return)
        self.assert_no_policy_change()

    def test_reception_state_changes_during_press_are_rejected(self):
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        with QSignalBlocker(self.ui.auto_reply_button):
            self.ui.auto_reply_button.setChecked(not self.ui.auto_reply_button.isChecked())
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assert_no_policy_change()

    def test_switch_during_pause_does_not_disable_new_shop(self):
        with QSignalBlocker(self.button):
            self.button.setChecked(True)
        self.fleet.pause.side_effect = lambda _ids: self.switch(self.b['session_id'])
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.fleet.pause.assert_called_once_with([self.a['session_id']])
        self.fleet.set_ai_enabled.assert_not_called()
        self.assertIn('结果待确认', self.ui.reception_press_warning.text())
        self.assertIn('AI 设置未更改', self.ui.reception_press_warning.text())

    def test_pause_failure_reports_unknown_and_does_not_change_ai(self):
        with QSignalBlocker(self.button):
            self.button.setChecked(True)
        self.fleet.pause.side_effect = RuntimeError('pause unavailable')
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.fleet.pause.assert_called_once_with([self.a['session_id']])
        self.fleet.set_ai_enabled.assert_not_called()
        self.ui._restore_auto_controls.assert_called()
        self.assertIn('结果待确认', self.ui.reception_press_warning.text())

    def test_unknown_result_survives_stale_press_and_reception_retry(self):
        with QSignalBlocker(self.button):
            self.button.setChecked(True)
        self.fleet.pause.side_effect = RuntimeError('pause unavailable')
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        warning = self.ui.reception_press_warning.text()
        self.assertIn(self.a['session_id'], warning)
        self.assertIn('结果待确认', warning)
        self.assertFalse(self.ui.reception_press_warning.isHidden())

        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        original = self.registry.get(self.a['session_id'])
        with patch.object(self.registry, 'get', return_value=dict(original, user_id='changed')):
            QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assertFalse(self.ui.reception_scope_warning.isHidden())
        self.assertEqual(self.ui.reception_press_warning.text(), warning)
        self.assertFalse(self.ui.reception_press_warning.isHidden())

        self.fleet.set_enabled = Mock()
        self.ui.auto_reply_button.setEnabled(True)
        self.ui.auto_reply_button.click()
        self.assertTrue(self.ui.reception_scope_warning.isHidden())
        self.assertEqual(self.ui.reception_press_warning.text(), warning)
        self.assertFalse(self.ui.reception_press_warning.isHidden())

    def test_unknown_results_remain_attributed_to_original_shops(self):
        with QSignalBlocker(self.button):
            self.button.setChecked(True)
        self.fleet.pause.side_effect = RuntimeError('pause unavailable')
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.switch(self.b['session_id'])
        self.fleet.pause.side_effect = None
        self.fleet.set_ai_enabled.side_effect = RuntimeError('unknown setter outcome')
        with QSignalBlocker(self.button):
            self.button.setChecked(False)
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        warning = self.ui.reception_press_warning.text()
        self.assertIn(self.a['session_id'], warning)
        self.assertIn(self.b['session_id'], warning)
        self.assertIn('FAKE_A', warning)
        self.assertIn('FAKE_B', warning)
        self.assertIn('AI 设置未更改', warning)
        self.assertIn('AI 设置提交结果', warning)

        self.fleet.set_ai_enabled.side_effect = None
        with QSignalBlocker(self.button):
            self.button.setChecked(False)
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.ui.reception_press_warning.text(), warning)
        self.assertFalse(self.ui.reception_press_warning.isHidden())

    def test_unknown_name_requires_original_binding_and_plain_text(self):
        sid = self.a['session_id']
        record = self.registry.get(sid)
        binding = self.ui._shop_card_binding(record)
        with patch.object(self.registry, 'get', return_value=dict(record, user_id='changed', display_name='WRONG_SHOP')):
            self.ui._report_reception_result_uncertain(sid, '结果待确认', binding)
        self.assertNotIn('WRONG_SHOP', self.ui.reception_press_warning.text())
        self.assertIn('名称待核验', self.ui.reception_press_warning.text())
        self.assertEqual(self.ui.reception_press_warning.textFormat(), Qt.TextFormat.PlainText)

    def test_long_markup_names_are_plain_escaped_and_same_names_keep_ids(self):
        for entry in (self.a, self.b):
            sid = entry['session_id']
            record = dict(self.registry.get(sid), display_name='<img src=x>' + '长' * 300)
            binding = self.ui._shop_card_binding(record)
            with patch.object(self.registry, 'get', return_value=record):
                self.ui._report_reception_result_uncertain(sid, '结果待确认', binding)
        text = self.ui.reception_press_warning.text()
        self.assertIn(self.a['session_id'], text)
        self.assertIn(self.b['session_id'], text)
        self.assertEqual(text.count('…'), 2)
        self.assertNotIn('长' * 100, text)
        tip = self.ui.reception_press_warning.toolTip()
        self.assertIn('&lt;img src=x&gt;', tip)
        self.assertNotIn('<img', tip)

    def test_narrow_unknown_results_allow_reading_complete_real_format_ids(self):
        # Registry IDs are unbroken 32-character hex strings; they can force
        # QLabel's minimum width beyond a narrow scroll area's viewport.
        ids = [self.a['session_id'], self.b['session_id']]
        for sid in ids:
            self.assertEqual(len(sid), 32)
            self.ui._report_reception_result_uncertain(sid, '结果待确认')
        self.ui.reception_status_summary.show()
        self.ui.resize(700, 500)
        area = self.ui.reception_warning_scroll
        area.setFixedWidth(180)
        self.ui.shop_tools_menu.hide()
        self.ui.activateWindow()
        self.app.processEvents()
        for sid in ids:
            self.assertIn(sid, self.ui.reception_press_warning.text())
        horizontal = area.horizontalScrollBar()
        self.assertGreater(horizontal.maximum(), 0)
        self.assertTrue(horizontal.isVisible())
        self.assertGreaterEqual(horizontal.maximum() + area.viewport().width(),
                                self.ui.reception_press_warning.width())
        area.setFocus(Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        self.assertTrue(area.hasFocus())
        QTest.keyClick(area, Qt.Key.Key_Right)
        self.assertGreater(horizontal.value(), horizontal.minimum())
        horizontal.setValue(horizontal.maximum())
        self.assertEqual(horizontal.value(), horizontal.maximum())
        self.assertGreater(self.ui.auto_reply_button.height(), 0)
        self.assertGreater(self.ui.shop_list.height(), 0)

    def test_many_unknown_results_have_bounded_scroll_and_remain_readable(self):
        for i in range(16):
            self.ui._report_reception_result_uncertain(f'fake-shop-{i}', f'第 {i} 项结果待确认')
        self.ui.reception_status_summary.show()
        self.ui.resize(700, 500)
        self.app.processEvents()
        area = self.ui.reception_warning_scroll
        self.assertFalse(area.isHidden())
        self.assertLessEqual(area.height(), self.ui.reception_press_warning.fontMetrics().lineSpacing() * 3 + 8)
        self.assertGreater(area.verticalScrollBar().maximum(), 0)
        area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
        self.assertEqual(area.verticalScrollBar().value(), area.verticalScrollBar().maximum())
        area.verticalScrollBar().setValue(area.verticalScrollBar().minimum())
        self.assertEqual(area.verticalScrollBar().value(), area.verticalScrollBar().minimum())
        self.ui.shop_tools_menu.hide()
        self.ui.activateWindow()
        area.setFocus(Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        self.assertTrue(area.hasFocus())
        QTest.keyClick(area, Qt.Key.Key_PageDown)
        self.assertGreater(area.verticalScrollBar().value(), area.verticalScrollBar().minimum())
        self.assertIn('fake-shop-0', self.ui.reception_press_warning.text())
        self.assertIn('fake-shop-15', self.ui.reception_press_warning.text())
        self.assertTrue(self.ui.auto_reply_button.isVisible())
        self.assertGreater(self.ui.auto_reply_button.height(), 0)
        self.assertTrue(self.ui.reception_status_toggle.isVisible())
        self.assertGreater(self.ui.shop_list.height(), 0)

    def test_pause_failure_restores_saved_ai_toggle_without_emitting_change(self):
        self.switch(self.b['session_id'])
        self.registry.set_reply_policy(self.b['session_id'], ai_enabled=True)
        self.fleet.store_metadata = Mock(return_value={})
        self.ui._restore_auto_controls = NativeReceptionUI._restore_auto_controls.__get__(self.ui)
        with QSignalBlocker(self.button):
            self.button.setChecked(True)
        self.fleet.pause.side_effect = RuntimeError('pause unavailable')
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.fleet.set_ai_enabled.assert_not_called()
        self.assertTrue(self.button.isChecked())
        self.assertIn('结果待确认', self.ui.reception_press_warning.text())

    def test_pause_synchronously_updates_reception_state_for_same_shop(self):
        with QSignalBlocker(self.button):
            self.button.setChecked(True)
        with QSignalBlocker(self.ui.auto_reply_button):
            self.ui.auto_reply_button.setChecked(True)

        def paused(_ids):
            with QSignalBlocker(self.ui.auto_reply_button):
                self.ui.auto_reply_button.setChecked(False)

        self.fleet.pause.side_effect = paused
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.fleet.pause.assert_called_once_with([self.a['session_id']])
        self.fleet.set_ai_enabled.assert_called_once_with(self.a['session_id'], False)

    def test_switch_during_cancel_does_not_modify_new_shop(self):
        def cancel():
            self.ui._cancel_pilot_once.side_effect = None
            self.switch(self.b['session_id'])

        self.ui._cancel_pilot_once.side_effect = cancel
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.fleet.pause.assert_not_called()
        self.fleet.set_ai_enabled.assert_not_called()

    def test_reentrant_switch_during_binding_check_is_rejected(self):
        original_get = self.registry.get
        switched = False

        def get_with_switch(sid):
            nonlocal switched
            if not switched:
                switched = True
                self.switch(self.b['session_id'])
            return original_get(sid)

        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        with patch.object(self.registry, 'get', side_effect=get_with_switch):
            QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assert_no_policy_change()

    def test_legacy_runtime_switch_during_pause_does_not_write_policy(self):
        self.ui.fleet = None
        self.ui.store_runtime = object()
        controller = SimpleNamespace(set_ai_enabled=Mock())
        self.ui.auto_controller = controller
        self.ui._auto_capability = Mock(return_value={'can_send': True})

        def switch_while_pausing(_sid, _enabled):
            self.ui.current_session_id = self.b['session_id']
            self.ui._shop_card_menu_epoch += 1
            self.ui.pages.setCurrentWidget(self.ui.browsers[self.b['session_id']])

        self.ui._set_auto_enabled = Mock(side_effect=switch_while_pausing)
        try:
            with patch.object(self.registry, 'set_reply_policy') as policy:
                QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
                policy.assert_not_called()
                controller.set_ai_enabled.assert_not_called()
        finally:
            self.ui.store_runtime = None
            self.ui.auto_controller = None

    def test_legacy_registry_reentry_reports_submitted_but_does_not_apply_controller(self):
        self.ui.fleet = None
        controller = SimpleNamespace(set_ai_enabled=Mock())
        self.ui.auto_controller = controller
        self.ui._auto_capability = Mock(return_value={'can_send': True})

        def write_then_switch(_sid, **_changes):
            self.ui.current_session_id = self.b['session_id']
            self.ui._shop_card_menu_epoch += 1
            self.ui.pages.setCurrentWidget(self.ui.browsers[self.b['session_id']])

        try:
            with patch.object(self.registry, 'set_reply_policy', side_effect=write_then_switch) as policy:
                QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
                policy.assert_called_once_with(self.a['session_id'], ai_enabled=True)
                controller.set_ai_enabled.assert_not_called()
                self.assertIn('提交结果', self.ui.reception_press_warning.text())
        finally:
            self.ui.auto_controller = None

    def test_nested_ai_toggle_does_not_start_second_policy_operation(self):
        self.fleet.set_ai_enabled.side_effect = lambda _sid, _value: self.button.setChecked(False)
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.fleet.set_ai_enabled.assert_called_once_with(self.a['session_id'], True)
        self.fleet.pause.assert_not_called()

    def test_fleet_setter_failure_does_not_claim_ai_saved(self):
        self.fleet.set_ai_enabled.side_effect = RuntimeError('unknown setter outcome')
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.fleet.set_ai_enabled.assert_called_once_with(self.a['session_id'], True)
        self.assertIn('提交结果', self.ui.reception_press_warning.text())
        self.assertIn('待确认', self.ui.reception_press_warning.text())

    def test_legacy_policy_exception_does_not_claim_ai_saved(self):
        self.ui.fleet = None
        controller = SimpleNamespace(set_ai_enabled=Mock())
        self.ui.auto_controller = controller
        self.ui._auto_capability = Mock(return_value={'can_send': True})
        try:
            with patch.object(self.registry, 'set_reply_policy', side_effect=RuntimeError('unknown outcome')):
                QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
                controller.set_ai_enabled.assert_not_called()
                self.assertIn('提交结果', self.ui.reception_press_warning.text())
                self.assertIn('待确认', self.ui.reception_press_warning.text())
        finally:
            self.ui.auto_controller = None

    def test_legacy_controller_switch_after_submission_reports_unknown(self):
        self.ui.fleet = None
        self.ui._auto_capability = Mock(return_value={'can_send': True})

        def apply_then_switch(_sid, _enabled):
            self.ui.current_session_id = self.b['session_id']
            self.ui._shop_card_menu_epoch += 1
            self.ui.pages.setCurrentWidget(self.ui.browsers[self.b['session_id']])

        controller = SimpleNamespace(set_ai_enabled=Mock(side_effect=apply_then_switch))
        self.ui.auto_controller = controller
        try:
            with patch.object(self.registry, 'set_reply_policy') as policy:
                QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
                policy.assert_called_once_with(self.a['session_id'], ai_enabled=True)
                controller.set_ai_enabled.assert_called_once_with(self.a['session_id'], True)
                self.assertIn('提交结果', self.ui.reception_press_warning.text())
        finally:
            self.ui.auto_controller = None

    def test_cancel_exception_restores_controls_without_applying_policy(self):
        self.ui._cancel_pilot_once.side_effect = RuntimeError('cancel unavailable')
        try:
            self.ui._ai_generation_toggled(True)
            self.fleet.pause.assert_not_called()
            self.fleet.set_ai_enabled.assert_not_called()
            self.ui._restore_auto_controls.assert_called()
        finally:
            self.ui._cancel_pilot_once.side_effect = None

    def test_capability_exception_restores_controls_without_applying_policy(self):
        self.ui.fleet = None
        controller = SimpleNamespace(set_ai_enabled=Mock())
        self.ui.auto_controller = controller
        self.ui._auto_capability = Mock(side_effect=RuntimeError('capability unavailable'))
        try:
            with patch.object(self.registry, 'set_reply_policy') as policy:
                self.ui._ai_generation_toggled(True)
                policy.assert_not_called()
                controller.set_ai_enabled.assert_not_called()
                self.ui._restore_auto_controls.assert_called()
        finally:
            self.ui.auto_controller = None

    def test_nested_toggle_restores_real_saved_state(self):
        self.switch(self.b['session_id'])
        self.fleet.store_metadata = Mock(return_value={})
        self.ui._restore_auto_controls = NativeReceptionUI._restore_auto_controls.__get__(self.ui)

        def save_then_nested(sid, enabled):
            self.registry.set_reply_policy(sid, ai_enabled=enabled)
            self.button.setChecked(False)

        self.fleet.set_ai_enabled.side_effect = save_then_nested
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.fleet.set_ai_enabled.assert_called_once_with(self.b['session_id'], True)
        self.assertTrue(self.button.isChecked())
        self.assertTrue(self.registry.get(self.b['session_id'])['ai_enabled'])


if __name__ == '__main__':
    unittest.main()
