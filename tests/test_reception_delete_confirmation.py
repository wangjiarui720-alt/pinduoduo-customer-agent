"""The visible delete action confirms and remains bound to its original shop."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI, _confirm_shop_delete


class ReceptionDeleteConfirmationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("douyin", "<b>测试店A</b>")["session_id"]
        self.b = self.registry.create("douyin", "测试店B")["session_id"]
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
                                    enable_auto_reply=False, enable_identity_probe=False)
        self.ui.show()
        self.ui.open_session(self.a)
        self.app.processEvents()
        self.ui.delete_session = Mock()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def test_confirmation_uses_plain_text_and_defaults_to_cancel(self):
        observed = {}
        text = "<b>测试店A</b>\n记录 abc"
        def inspect():
            dialog = QApplication.activeModalWidget()
            observed["text"] = dialog.text()
            observed["format"] = dialog.textFormat()
            observed["default"] = dialog.standardButton(dialog.defaultButton())
            QTest.keyClick(dialog, Qt.Key.Key_Escape)
        QTimer.singleShot(0, inspect)
        result = _confirm_shop_delete(self.ui, text)
        self.assertEqual(result, QMessageBox.StandardButton.Cancel)
        self.assertEqual(observed, {"text": text, "format": Qt.TextFormat.PlainText,
                                    "default": QMessageBox.StandardButton.Cancel})

    def test_cancel_never_requests_delete(self):
        with patch("ui.native_reception._confirm_shop_delete", return_value=QMessageBox.StandardButton.Cancel) as confirm:
            self.ui.delete_shop()
        self.assertIn("<b>测试店A</b>", confirm.call_args.args[1])
        self.assertIn(self.a, confirm.call_args.args[1])
        self.assertIn("知识库和 AI 配置保留", confirm.call_args.args[1])
        self.ui.delete_session.assert_not_called()

    def test_accept_requests_only_the_shown_shop(self):
        with patch("ui.native_reception._confirm_shop_delete", return_value=QMessageBox.StandardButton.Yes):
            self.ui.delete_shop()
        self.ui.delete_session.assert_called_once_with(self.a)

    def test_unverified_offline_shop_needs_no_loaded_browser(self):
        self.assertFalse(self.registry.get(self.a).get("identity_verified"))
        self.ui.browsers.pop(self.a)
        self.ui.pages.setCurrentWidget(self.ui.empty)
        self.ui.current_session_id = ""
        self.ui.delete_shop_button.setEnabled(True)
        with patch("ui.native_reception._confirm_shop_delete", return_value=QMessageBox.StandardButton.Yes):
            self.ui.delete_shop_button.click()
        self.ui.delete_session.assert_called_once_with(self.a)

    def test_rebinding_or_rename_during_confirmation_rejects_delete(self):
        for change in ("binding", "rename"):
            with self.subTest(change=change):
                def confirm(*_):
                    if change == "binding":
                        self.registry.bind_verified_identity(self.a, {"success": True, "platform": "douyin",
                            "shop_id": "other-shop", "user_id": "other-user"})
                    else:
                        self.registry.rename(self.a, "变更后店名")
                    return QMessageBox.StandardButton.Yes
                with patch("ui.native_reception._confirm_shop_delete", side_effect=confirm):
                    self.ui.delete_shop()
                self.ui.delete_session.assert_not_called()

    def test_switch_or_switch_back_during_confirmation_rejects_delete(self):
        for roundtrip in (False, True):
            with self.subTest(roundtrip=roundtrip):
                self.ui.open_session(self.a)
                def confirm(*_):
                    self.ui.open_session(self.b)
                    if roundtrip:
                        self.ui.open_session(self.a)
                    return QMessageBox.StandardButton.Yes
                with patch("ui.native_reception._confirm_shop_delete", side_effect=confirm):
                    self.ui.delete_shop()
                self.ui.delete_session.assert_not_called()

    def test_press_then_switch_rejects_without_opening_confirmation(self):
        button = self.ui.delete_shop_button
        button.setEnabled(True)
        with patch("ui.native_reception._confirm_shop_delete") as confirm:
            button.pressed.emit()
            self.ui.open_session(self.b)
            button.clicked.emit(False)
        confirm.assert_not_called()
        self.ui.delete_session.assert_not_called()

    def test_mouse_or_keyboard_press_then_rebinding_rejects(self):
        button = self.ui.delete_shop_button
        button.setEnabled(True)
        for use_keyboard in (False, True):
            with self.subTest(keyboard=use_keyboard):
                self.ui.open_session(self.a)
                with patch("ui.native_reception._confirm_shop_delete") as confirm:
                    if use_keyboard:
                        QTest.keyPress(button, Qt.Key.Key_Space)
                    else:
                        QTest.mousePress(button, Qt.MouseButton.LeftButton)
                    record = dict(self.registry.get(self.a), user_id="changed")
                    with patch.object(self.registry, "get", return_value=record):
                        if use_keyboard:
                            QTest.keyRelease(button, Qt.Key.Key_Space)
                        else:
                            QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
                confirm.assert_not_called()
                self.ui.delete_session.assert_not_called()

    def test_registry_failure_during_confirmation_rejects_delete(self):
        original = self.registry.get
        def confirm(*_):
            self.registry.get = Mock(side_effect=OSError("synthetic failure"))
            return QMessageBox.StandardButton.Yes
        try:
            with patch("ui.native_reception._confirm_shop_delete", side_effect=confirm):
                self.ui.delete_shop()
            self.ui.delete_session.assert_not_called()
        finally:
            self.registry.get = original

    def test_reentrant_delete_during_confirmation_does_not_open_another_dialog(self):
        def confirm(*_):
            self.ui.delete_shop()
            return QMessageBox.StandardButton.Yes
        with patch("ui.native_reception._confirm_shop_delete", side_effect=confirm) as dialog:
            self.ui.delete_shop()
        dialog.assert_called_once()
        self.ui.delete_session.assert_called_once_with(self.a)

    def test_reentrant_registry_read_before_confirmation_does_not_delete_twice(self):
        original = self.registry.get
        fired = [False]
        def get(sid):
            if not fired[0]:
                fired[0] = True
                self.ui.delete_shop()
            return original(sid)
        with patch.object(self.registry, "get", side_effect=get), \
             patch("ui.native_reception._confirm_shop_delete", return_value=QMessageBox.StandardButton.Yes) as dialog:
            self.ui.delete_shop()
        dialog.assert_called_once()
        self.ui.delete_session.assert_called_once_with(self.a)

    def test_reentrant_registry_read_after_confirmation_does_not_delete_twice(self):
        original = self.registry.get
        confirmed, fired = [False], [False]
        def get(sid):
            if confirmed[0] and not fired[0]:
                fired[0] = True
                self.ui.delete_shop()
            return original(sid)
        def confirm(*_):
            confirmed[0] = True
            return QMessageBox.StandardButton.Yes
        with patch.object(self.registry, "get", side_effect=get), \
             patch("ui.native_reception._confirm_shop_delete", side_effect=confirm) as dialog:
            self.ui.delete_shop()
        dialog.assert_called_once()
        self.ui.delete_session.assert_called_once_with(self.a)

    def test_reentrant_delete_request_is_blocked_and_lock_releases(self):
        self.ui.delete_session.side_effect = lambda _sid: self.ui.delete_shop()
        with patch("ui.native_reception._confirm_shop_delete", return_value=QMessageBox.StandardButton.Yes) as dialog:
            self.ui.delete_shop()
        dialog.assert_called_once()
        self.ui.delete_session.assert_called_once_with(self.a)
        self.assertFalse(self.ui._delete_confirmation_in_progress)

    def test_delete_request_exception_releases_lock_for_retry(self):
        self.ui.delete_session.side_effect = RuntimeError("synthetic failure")
        with patch("ui.native_reception._confirm_shop_delete", return_value=QMessageBox.StandardButton.Yes):
            self.assertIsNone(self.ui.delete_shop())
        self.assertIn("删除请求结果待核验", self.ui.status.text())
        self.assertFalse(self.ui._delete_confirmation_in_progress)
        self.ui.delete_session.assert_called_once_with(self.a)
        self.assertIsNotNone(self.registry.get(self.a))
        self.ui.delete_session.reset_mock(side_effect=True)
        with patch("ui.native_reception._confirm_shop_delete", return_value=QMessageBox.StandardButton.Yes):
            self.ui.delete_shop()
        self.ui.delete_session.assert_called_once_with(self.a)

    def test_button_capture_reentry_does_not_delete_twice(self):
        original, fired = self.registry.get, [False]
        def get(sid):
            if not fired[0]:
                fired[0] = True
                self.ui.delete_shop()
            return original(sid)
        self.ui.delete_shop_button.setEnabled(True)
        with patch.object(self.registry, "get", side_effect=get), \
             patch("ui.native_reception._confirm_shop_delete", return_value=QMessageBox.StandardButton.Yes) as dialog:
            self.ui.delete_shop_button.click()
        dialog.assert_called_once()
        self.ui.delete_session.assert_called_once_with(self.a)

    def test_button_dispatch_reentry_does_not_delete_twice(self):
        original, calls = self.ui._delete_scope_current, [0]
        def current(scope):
            calls[0] += 1
            if calls[0] == 2:
                self.ui.delete_shop()
            return original(scope)
        self.ui.delete_shop_button.setEnabled(True)
        with patch.object(self.ui, "_delete_scope_current", side_effect=current), \
             patch("ui.native_reception._confirm_shop_delete", return_value=QMessageBox.StandardButton.Yes) as dialog:
            self.ui.delete_shop_button.click()
        dialog.assert_called_once()
        self.ui.delete_session.assert_called_once_with(self.a)


if __name__ == "__main__":
    unittest.main()
