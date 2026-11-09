import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from tests.test_add_shop_sidebar import AddShopSidebarTests


class AddShopKeyboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        AddShopSidebarTests.setUpClass()

    def setUp(self):
        self.fixture = AddShopSidebarTests("test_open_and_cancel_preserve_page_drafts_and_registry")
        self.fixture.setUp()
        self.ui = self.fixture.ui
        self.ui._show_add_shop_sidebar()
        self.button = self.fixture.platform_button("抖音")
        self.button.setFocus()
        self.fixture.app.processEvents()

    def tearDown(self):
        self.fixture.tearDown()

    def assert_key_selects_focused_platform_once(self, key, modifiers=Qt.KeyboardModifier.NoModifier):
        self.assertTrue(self.button.hasFocus())
        result = {"session_id": "test", "platform": "douyin"}
        with patch.object(self.ui, "create_shop", return_value=result) as create:
            QTest.keyClick(self.button, key, modifiers)
            create.assert_called_once_with("douyin", "")

    def test_return_selects_focused_platform_once(self):
        self.assert_key_selects_focused_platform_once(Qt.Key.Key_Return)

    def test_enter_selects_focused_platform_once(self):
        self.assert_key_selects_focused_platform_once(Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)

    def test_modified_and_repeated_enter_do_not_create(self):
        with patch.object(self.ui, "create_shop", side_effect=RuntimeError("unknown outcome")) as create:
            QTest.keyClick(self.button, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
            QTest.keyClick(self.button, Qt.Key.Key_Enter, Qt.KeyboardModifier.AltModifier)
            for modifier in (Qt.KeyboardModifier.ControlModifier,
                             Qt.KeyboardModifier.AltModifier,
                             Qt.KeyboardModifier.ShiftModifier):
                QTest.keyClick(self.button, Qt.Key.Key_Space, modifier)
            repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return,
                               Qt.KeyboardModifier.NoModifier, "", True, 1)
            QApplication.sendEvent(self.button, repeat)
            create.assert_not_called()
            self.assertEqual(self.button.accessibleName(), "添加抖音店铺，已配置接收路径，接待状态需核验")
            self.assertTrue(self.button.hasFocus())
            # Space retains the native button behavior and an uncertain outcome
            # locks subsequent Enter or mouse submissions in the same attempt.
            QTest.keyClick(self.button, Qt.Key.Key_Space)
            QTest.keyClick(self.button, Qt.Key.Key_Return)
            self.button.click()
            create.assert_called_once_with("douyin", "")
        self.assertIn("未确认", self.ui.add_shop_sidebar_status.text())

    def test_modified_release_cancels_a_held_space(self):
        with patch.object(self.ui, "create_shop", side_effect=RuntimeError("unknown outcome")) as create:
            QTest.keyPress(self.button, Qt.Key.Key_Space)
            self.assertTrue(self.button.isDown())
            release = QKeyEvent(QEvent.Type.KeyRelease, Qt.Key.Key_Space,
                                Qt.KeyboardModifier.ControlModifier)
            QApplication.sendEvent(self.button, release)
            self.assertFalse(self.button.isDown())
            create.assert_not_called()
            QTest.keyClick(self.button, Qt.Key.Key_Space)
            create.assert_called_once_with("douyin", "")

    def test_space_auto_repeat_does_not_create_before_real_release(self):
        with patch.object(self.ui, "create_shop", side_effect=RuntimeError("unknown outcome")) as create:
            QTest.keyPress(self.button, Qt.Key.Key_Space)
            for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
                repeat = QKeyEvent(kind, Qt.Key.Key_Space, Qt.KeyboardModifier.NoModifier, " ", True, 1)
                QApplication.sendEvent(self.button, repeat)
            create.assert_not_called()
            QTest.keyRelease(self.button, Qt.Key.Key_Space)
            create.assert_called_once_with("douyin", "")


if __name__ == "__main__":
    unittest.main()
