"""Offline checks for the visible shop tools entry and its existing menu."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QTimer, Qt
from PyQt6.QtGui import QContextMenuEvent
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QDialog
from tests import test_native_reception as fixtures


class ShopToolsEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.NativeReceptionTests.setUp(self)
        self.ui.open_session(self.a["session_id"])
        self.ui.resize(1000, 700)
        self.ui.show()
        self.app.processEvents()

    def tearDown(self):
        self.ui.shop_tools_menu.hide()
        fixtures.NativeReceptionTests.tearDown(self)

    def test_search_row_controls_are_visible_separate_and_inside_sidebar(self):
        controls = (self.ui.search, self.ui.add_shop_button,
                    self.ui.shop_tools_button, self.ui.shops_button)
        sidebar = self.ui.shops_panel
        for width in (640, 850, 1480):
            with self.subTest(window_width=width):
                self.ui.resize(width, 650)
                self.app.processEvents()
                self.assertTrue(all(widget.isVisible() for widget in controls))
                rects = []
                for widget in controls:
                    rect = widget.rect()
                    rect.moveTopLeft(widget.mapTo(sidebar, QPoint()))
                    self.assertTrue(sidebar.rect().contains(rect))
                    rects.append(rect)
                for left, right in zip(rects, rects[1:]):
                    self.assertLess(left.right(), right.left())
                self.assertGreaterEqual(self.ui.search.width(), 80)
        self.assertEqual(self.ui.shop_tools_button.accessibleName(), "店铺工具")

    def test_mouse_and_keyboard_open_same_menu_without_changing_shop_or_draft(self):
        self.ui.source_text.setPlainText("保留的问题")
        self.ui.draft_text.setPlainText("保留的草稿")
        page = self.ui.pages.currentWidget()
        sid = self.ui.current_session_id
        seen = QSignalSpy(self.ui.shop_tools_menu.aboutToShow)
        with patch.object(self.ui.auto_controller, "set_enabled") as set_enabled:
            for mode in ("mouse", "keyboard"):
                QTimer.singleShot(100, self.ui.shop_tools_menu.hide)
                if mode == "mouse":
                    QTest.mouseClick(self.ui.shop_tools_button, Qt.MouseButton.LeftButton)
                else:
                    self.ui.search.setFocus()
                    QTest.keyClick(self.ui.search, Qt.Key.Key_Tab)
                    self.assertTrue(self.ui.add_shop_button.hasFocus())
                    QTest.keyClick(self.ui.add_shop_button, Qt.Key.Key_Tab)
                    self.assertTrue(self.ui.shop_tools_button.hasFocus())
                    QTest.keyClick(self.ui.shop_tools_button, Qt.Key.Key_Space)
                self.app.processEvents()
                self.assertEqual(self.ui.current_session_id, sid)
                self.assertIs(self.ui.pages.currentWidget(), page)
                self.assertEqual(self.ui.source_text.toPlainText(), "保留的问题")
                self.assertEqual(self.ui.draft_text.toPlainText(), "保留的草稿")
            self.assertEqual(len(seen), 2)
            set_enabled.assert_not_called()

    def test_add_button_and_legacy_context_menu_keep_their_actions(self):
        with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected) as dialog, \
             patch.object(self.ui, "create_shop") as create:
            QTest.mouseClick(self.ui.add_shop_button, Qt.MouseButton.LeftButton)
            self.assertEqual(dialog.call_count, 0)
            self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.add_shop_sidebar)
            create.assert_not_called()
            self.ui.add_shop_sidebar_close.click()
            self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.shop_sidebar_list)
            create.assert_not_called()
        with patch.object(self.ui.shop_tools_menu, "popup") as popup:
            position = QPoint(3, 4)
            event = QContextMenuEvent(QContextMenuEvent.Reason.Mouse, position,
                                      self.ui.add_shop_button.mapToGlobal(position))
            QApplication.sendEvent(self.ui.add_shop_button, event)
            popup.assert_called_once_with(self.ui.add_shop_button.mapToGlobal(position))
        self.assertIs(self.ui.shop_tools_button.menu(), self.ui.shop_tools_menu)


if __name__ == "__main__":
    unittest.main()
