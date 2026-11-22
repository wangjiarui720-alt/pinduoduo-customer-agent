"""Offline Qt checks for store-scoped navigation actions."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import QEvent, QPoint, Qt, QSignalBlocker
from PyQt6.QtGui import QFocusEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI


class ShopActionScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("douyin", "测试店铺A")["session_id"]
        self.b = self.registry.create("douyin", "测试店铺B")["session_id"]
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
                                    enable_auto_reply=False, enable_identity_probe=False)
        self.ui.resize(1100, 650)
        self.ui.show()
        self.ui.open_session(self.a)
        self.ui.open_session(self.b)
        self.ui.open_session(self.a)
        self.app.processEvents()
        self.ui.fleet = SimpleNamespace(pause=Mock(),
                                        store_metadata=lambda _sid: {'phase': 'OFF', 'enabled': False, 'ready': False})
        self.ui._set_auto_enabled = Mock()
        self.registry.set_reply_policy = Mock()
        for browser in self.ui.browsers.values():
            browser.login = Mock()
            browser.open_workbench = Mock()
            browser.reload = Mock()
        self.buttons = (self.ui.login_button, self.ui.logout_button,
                        self.ui.workbench_button, self.ui.refresh_button)
        for button in self.buttons:
            button.setEnabled(True)
            button.show()
        self.app.processEvents()

    def tearDown(self):
        self.ui.fleet = None
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def assert_no_action(self):
        self.ui.fleet.pause.assert_not_called()
        self.ui._set_auto_enabled.assert_not_called()
        self.registry.set_reply_policy.assert_not_called()
        for browser in self.ui.browsers.values():
            browser.login.assert_not_called()
            browser.open_workbench.assert_not_called()
            browser.reload.assert_not_called()

    def test_silent_selection_changes_invalidate_shop_action(self):
        ui = self.ui
        rows = {ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole): ui.shop_list.item(i)
                for i in range(ui.shop_list.count())}
        for roundtrip in (False, True):
            with self.subTest(roundtrip=roundtrip):
                with QSignalBlocker(ui.shop_list):
                    ui.shop_list.setCurrentItem(rows[self.a])
                scope = ui._capture_shop_action_scope()
                self.assertIsNotNone(scope)
                with QSignalBlocker(ui.shop_list):
                    ui.shop_list.setCurrentItem(rows[self.b])
                    if roundtrip:
                        ui.shop_list.setCurrentItem(rows[self.a])
                self.assertFalse(ui._shop_action_scope_current(scope))
        self.assert_no_action()

    def test_refresh_press_rejects_silent_selection_roundtrip(self):
        ui = self.ui
        rows = {ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole): ui.shop_list.item(i)
                for i in range(ui.shop_list.count())}
        button = ui.refresh_button
        QTest.mousePress(button, Qt.MouseButton.LeftButton)
        with QSignalBlocker(ui.shop_list):
            ui.shop_list.setCurrentItem(rows[self.b])
            ui.shop_list.setCurrentItem(rows[self.a])
        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        self.assert_no_action()

    def test_rename_dialog_cannot_write_to_newly_selected_shop(self):
        def switch_during_dialog(*_args, **_kwargs):
            self.ui.open_session(self.b)
            return '错误目标备注', True
        with patch('ui.native_reception.QInputDialog.getText', side_effect=switch_during_dialog), \
                patch.object(self.registry, 'rename') as rename:
            self.ui.rename_shop()
        rename.assert_not_called()

    def test_rename_dialog_rejects_silent_selection_roundtrip(self):
        ui = self.ui
        rows = {ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole): ui.shop_list.item(i)
                for i in range(ui.shop_list.count())}
        def switch_during_dialog(*_args, **_kwargs):
            with QSignalBlocker(ui.shop_list):
                ui.shop_list.setCurrentItem(rows[self.b])
                ui.shop_list.setCurrentItem(rows[self.a])
            return '旧范围备注', True
        with patch('ui.native_reception.QInputDialog.getText', side_effect=switch_during_dialog), \
                patch.object(self.registry, 'rename') as rename:
            ui.rename_shop()
        rename.assert_not_called()

    def test_rename_current_shop_saves_and_keeps_other_shop(self):
        with patch('ui.native_reception.QInputDialog.getText', return_value=('新备注', True)):
            self.ui.rename_shop()
        self.assertEqual(self.registry.get(self.a)['display_name'], '新备注')
        self.assertEqual(self.registry.get(self.b)['display_name'], '测试店铺B')
        self.assertEqual(self.ui.browsers[self.a].session['display_name'], '新备注')

    def test_rename_selected_shop_without_loaded_browser(self):
        self.assertIsNotNone(self.ui._capture_delete_scope(), 'fixture must have a selected current shop')
        browser = self.ui.browsers.pop(self.a)
        try:
            with patch('ui.native_reception.QInputDialog.getText', return_value=('未加载页面备注', True)):
                self.ui.rename_shop()
            self.assertEqual(self.registry.get(self.a)['display_name'], '未加载页面备注')
            self.assertEqual(self.registry.get(self.b)['display_name'], '测试店铺B')
        finally:
            self.ui.browsers[self.a] = browser

    def test_rename_dialog_rejects_concurrent_name_change(self):
        original = self.registry.rename
        def external_rename(*_args, **_kwargs):
            original(self.a, '其他操作的备注')
            return '旧弹窗备注', True
        with patch('ui.native_reception.QInputDialog.getText', side_effect=external_rename):
            self.ui.rename_shop()
        self.assertEqual(self.registry.get(self.a)['display_name'], '其他操作的备注')

    def test_rename_error_after_submit_is_reported_as_unknown(self):
        def uncertain(*_args):
            raise RuntimeError('write result unknown')
        with patch('ui.native_reception.QInputDialog.getText', return_value=('新备注', True)), \
                patch.object(self.registry, 'rename', side_effect=uncertain):
            self.ui.rename_shop()
        self.assertIn('待核验', self.ui.status.text())

    def test_rename_dialog_reentry_does_not_open_a_second_dialog(self):
        def prompt(*_args, **_kwargs):
            self.ui.rename_shop()
            return '新备注', True
        with patch('ui.native_reception.QInputDialog.getText', side_effect=prompt) as dialog:
            self.ui.rename_shop()
        dialog.assert_called_once()
        self.assertEqual(self.registry.get(self.a)['display_name'], '新备注')

    def test_mouse_switch_and_roundtrip_never_operate_on_either_store(self):
        for button in self.buttons:
            for roundtrip in (False, True):
                with self.subTest(button=button.text(), roundtrip=roundtrip):
                    self.ui.open_session(self.a)
                    button.setEnabled(True)
                    QTest.mousePress(button, Qt.MouseButton.LeftButton)
                    self.ui.open_session(self.b)
                    if roundtrip:
                        self.ui.open_session(self.a)
                    QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
                    self.assert_no_action()

    def test_keyboard_switch_and_roundtrip_do_not_execute(self):
        for button in self.buttons:
            for roundtrip in (False, True):
                with self.subTest(button=button.text(), roundtrip=roundtrip):
                    self.ui.open_session(self.a)
                    button.setEnabled(True)
                    button.setFocus()
                    QTest.keyPress(button, Qt.Key.Key_Space)
                    self.ui.open_session(self.b)
                    if roundtrip:
                        self.ui.open_session(self.a)
                    QTest.keyRelease(button, Qt.Key.Key_Space)
                    self.assert_no_action()

    def test_enter_does_not_invoke_these_non_default_buttons(self):
        for button in self.buttons:
            with self.subTest(button=button.text()):
                self.ui.open_session(self.a)
                button.setEnabled(True)
                button.setFocus()
                QTest.keyClick(button, Qt.Key.Key_Return)
                self.assert_no_action()

    def test_normal_mouse_and_space_execute_only_the_selected_action(self):
        for key in (False, True):
            for index, button in enumerate(self.buttons):
                with self.subTest(button=button.text(), space=key):
                    self.ui.open_session(self.a)
                    button.setEnabled(True)
                    button.setFocus()
                    if key:
                        QTest.keyClick(button, Qt.Key.Key_Space)
                    else:
                        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                    browser = self.ui.browsers[self.a]
                    if index < 2:
                        self.ui.fleet.pause.assert_called_once_with([self.a])
                        browser.login.assert_called_once()
                    elif index == 2:
                        browser.open_workbench.assert_called_once()
                    else:
                        browser.reload.assert_called_once()
                    self.ui.fleet.pause.reset_mock()
                    self.ui._set_auto_enabled.reset_mock()
                    self.registry.set_reply_policy.reset_mock()
                    for page in self.ui.browsers.values():
                        page.login.reset_mock()
                        page.open_workbench.reset_mock()
                        page.reload.reset_mock()

    def test_changed_binding_and_page_cancel_action(self):
        for button in self.buttons:
            for changed in ("binding", "page", "fault", "deleting"):
                with self.subTest(button=button.text(), changed=changed):
                    self.ui.open_session(self.a)
                    button.setEnabled(True)
                    QTest.mousePress(button, Qt.MouseButton.LeftButton)
                    if changed == "binding":
                        record = dict(self.registry.get(self.a), user_id="different")
                        with patch.object(self.registry, "get", return_value=record):
                            QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
                    else:
                        if changed == "page":
                            self.ui.pages.setCurrentWidget(self.ui.empty)
                        elif changed == "fault":
                            self.ui._shop_switch_faulted = True
                        else:
                            self.ui._deleting_sessions.add(self.a)
                        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
                        self.ui._shop_switch_faulted = False
                        self.ui._deleting_sessions.discard(self.a)
                    self.assert_no_action()

    def test_cancel_and_focus_loss_never_execute(self):
        for button in self.buttons:
            for focus_loss in (False, True):
                with self.subTest(button=button.text(), focus_loss=focus_loss):
                    self.ui.open_session(self.a)
                    button.setEnabled(True)
                    button.setFocus()
                    self.app.processEvents()
                    QTest.mousePress(button, Qt.MouseButton.LeftButton)
                    if focus_loss:
                        QApplication.sendEvent(button, QFocusEvent(QEvent.Type.FocusOut))
                        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
                    else:
                        QTest.mouseRelease(button, Qt.MouseButton.LeftButton, pos=QPoint(-10, -10))
                    self.assert_no_action()

    def test_pause_reentrant_roundtrip_stops_before_policy_or_navigation(self):
        def switch_roundtrip(_ids):
            self.ui.open_session(self.b)
            self.ui.open_session(self.a)
        self.ui.fleet.pause.side_effect = switch_roundtrip
        self.ui.login_button.setEnabled(True)
        QTest.mouseClick(self.ui.login_button, Qt.MouseButton.LeftButton)
        self.ui.fleet.pause.assert_called_once_with([self.a])
        self.ui._set_auto_enabled.assert_not_called()
        self.registry.set_reply_policy.assert_not_called()
        self.ui.browsers[self.a].login.assert_not_called()
        self.ui.browsers[self.b].login.assert_not_called()

    def test_unverified_new_store_can_open_login_by_click(self):
        record = self.registry.get(self.a)
        self.assertFalse(record.get("identity_verified"))
        self.ui.login_button.setEnabled(True)
        self.ui.login_button.click()
        self.ui.fleet.pause.assert_called_once_with([self.a])
        self.ui.browsers[self.a].login.assert_called_once()
        self.ui.browsers[self.b].login.assert_not_called()

    def test_registry_reentrant_roundtrip_during_release_cancels(self):
        button = self.ui.workbench_button
        button.setEnabled(True)
        QTest.mousePress(button, Qt.MouseButton.LeftButton)
        original = self.registry.get
        switched = False
        def get_with_switch(sid):
            nonlocal switched
            if not switched:
                switched = True
                self.ui.open_session(self.b)
                self.ui.open_session(self.a)
            return original(sid)
        with patch.object(self.registry, "get", side_effect=get_with_switch):
            QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        self.assertTrue(switched)
        self.assert_no_action()

    def test_stale_navigation_notice_is_independent_and_clears_on_valid_retry(self):
        critical = "AI 设置提交结果及实际生效状态待确认；请重新选择店铺核对。"
        for button in self.buttons:
            with self.subTest(button=button.text()):
                self.ui.open_session(self.a)
                button.setEnabled(True)
                self.ui.reception_press_warning.setText(critical)
                self.ui.reception_press_warning.show()
                QTest.mousePress(button, Qt.MouseButton.LeftButton)
                record = dict(self.registry.get(self.a), user_id="different")
                with patch.object(self.registry, "get", return_value=record):
                    QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
                self.assertFalse(self.ui.shop_action_warning.isHidden())
                self.assertIn("页面已变化", self.ui.shop_action_warning.text())
                self.assertFalse(self.ui.reception_press_warning.isHidden())
                self.assertEqual(self.ui.reception_press_warning.text(), critical)
                button.click()
                self.assertTrue(self.ui.shop_action_warning.isHidden())
                self.assertFalse(self.ui.reception_press_warning.isHidden())
                self.assertEqual(self.ui.reception_press_warning.text(), critical)
                self.ui.fleet.pause.reset_mock()
                self.ui._set_auto_enabled.reset_mock()
                self.registry.set_reply_policy.reset_mock()
                for browser in self.ui.browsers.values():
                    browser.login.reset_mock()
                    browser.open_workbench.reset_mock()
                    browser.reload.reset_mock()

    def test_reentrant_invalid_retry_keeps_stale_navigation_notice(self):
        button = self.ui.workbench_button
        self.ui._reject_stale_shop_action()
        button.setEnabled(True)
        QTest.mousePress(button, Qt.MouseButton.LeftButton)
        original = self.registry.get
        switched = False
        def get_with_switch(sid):
            nonlocal switched
            if not switched:
                switched = True
                self.ui.open_session(self.b)
                self.ui.open_session(self.a)
            return original(sid)
        with patch.object(self.registry, "get", side_effect=get_with_switch):
            QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        self.assertTrue(switched)
        self.assertFalse(self.ui.shop_action_warning.isHidden())
        self.assert_no_action()


if __name__ == "__main__":
    unittest.main()
