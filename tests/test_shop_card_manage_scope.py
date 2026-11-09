"""A card's management action must keep its original store and identity."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt
from PyQt6 import sip
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton

import tests.test_shop_card_status_combination as fixtures


class ShopCardManagementScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.CombinedShopCardStatusTests.setUp(self)
        self.ui.resize(1100, 650)
        self.ui.show()
        self.ui.activateWindow()
        self.ui.refresh_sessions()
        self.app.processEvents()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.sid)
        self.card = self.ui.shop_list.itemWidget(item)
        self.button = self.card.findChild(QPushButton, "receptionCardState")
        self.requests = []
        self.ui.tool_requested.connect(self.requests.append)

    def tearDown(self):
        fixtures.CombinedShopCardStatusTests.tearDown(self)

    def test_normal_mouse_and_keyboard_navigate_without_switching_chat(self):
        self.ui.draft_text.setPlainText("模拟未发送草稿")
        page = self.ui.pages.currentWidget()
        QTest.mouseClick(self.button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.requests, ["shop_manager"])
        self.assertEqual(self.ui.management_session_id, self.sid)
        self.assertEqual(self.ui.current_session_id, self.sid)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.draft_text.toPlainText(), "模拟未发送草稿")
        self.requests.clear()
        self.button.setFocus()
        QTest.keyClick(self.button, Qt.Key.Key_Space)
        self.assertEqual(self.requests, ["shop_manager"])

    def test_rebinding_between_press_and_release_is_rejected(self):
        original = self.registry.get(self.sid)
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        with patch.object(self.registry, "get", return_value=dict(
                original, shop_id="replacement-shop", user_id="replacement-user")):
            QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.requests, [])

    def test_other_card_opens_its_management_without_switching_active_chat(self):
        other = self.registry.create("douyin", "模拟另一家店")["session_id"]
        self.ui.open_session(other)
        self.ui.refresh_sessions()
        self.app.processEvents()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.sid)
        button = self.ui.shop_list.itemWidget(item).findChild(QPushButton, "receptionCardState")
        self.ui.draft_text.setPlainText("另一店未发送的草稿")
        page = self.ui.pages.currentWidget()
        with patch.object(self.ui, "open_session") as open_page, \
             patch.object(self.ui, "_set_auto_enabled") as set_enabled:
            QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.requests, ["shop_manager"])
        self.assertEqual(self.ui.management_session_id, self.sid)
        self.assertEqual(self.ui.current_session_id, other)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.draft_text.toPlainText(), "另一店未发送的草稿")
        open_page.assert_not_called()
        set_enabled.assert_not_called()

    def test_deletion_between_press_and_release_is_rejected(self):
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        self.ui._deleting_sessions.add(self.sid)
        try:
            QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        finally:
            self.ui._deleting_sessions.discard(self.sid)
        self.assertEqual(self.requests, [])

    def test_changed_list_revision_or_selection_roundtrip_is_rejected(self):
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        self.ui._shop_focus_refresh_revision += 1
        QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.requests, [])
        self.ui.refresh_sessions()
        self.app.processEvents()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.sid)
        button = self.ui.shop_list.itemWidget(item).findChild(QPushButton, "receptionCardState")
        QTest.mousePress(button, Qt.MouseButton.LeftButton)
        self.ui._shop_card_menu_epoch += 2  # A -> B -> A invalidates the press.
        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.requests, [])

    def test_refreshed_card_accepts_a_new_press(self):
        self.ui.refresh_sessions()
        self.app.processEvents()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.sid)
        button = self.ui.shop_list.itemWidget(item).findChild(QPushButton, "receptionCardState")
        QTest.mouseClick(button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.requests, ["shop_manager"])
        self.assertEqual(self.ui.management_session_id, self.sid)

    def test_real_rebuild_during_press_does_not_navigate_and_new_card_works(self):
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        self.ui.refresh_sessions()
        self.app.processEvents()
        if not sip.isdeleted(self.button):
            QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assertEqual(self.requests, [])
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.sid)
        replacement = self.ui.shop_list.itemWidget(item).findChild(QPushButton, "receptionCardState")
        QTest.mouseClick(replacement, Qt.MouseButton.LeftButton)
        self.assertEqual(self.requests, ["shop_manager"])

    def test_binding_change_during_navigation_is_rejected(self):
        original = self.registry.get(self.sid)
        QTest.mousePress(self.button, Qt.MouseButton.LeftButton)
        calls = [0]
        def rebind(_sid):
            calls[0] += 1
            if calls[0] >= 3:
                return dict(original, shop_id="replacement-shop")
            return original
        with patch.object(self.registry, "get", side_effect=rebind):
            QTest.mouseRelease(self.button, Qt.MouseButton.LeftButton)
        self.assertGreaterEqual(calls[0], 3)
        self.assertEqual(self.requests, [])
