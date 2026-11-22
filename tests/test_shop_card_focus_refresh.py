"""Offline keyboard-focus checks for the embedded shop list."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton

from tests.test_shop_card_status_combination import CombinedShopCardStatusTests


class ShopCardFocusRefreshTests(CombinedShopCardStatusTests):
    def setUp(self):
        super().setUp()
        self.ui.resize(1200, 700)
        self.ui.show()
        self.ui.activateWindow()
        QTest.qWait(50)

    def focused_button(self):
        item, _ = self.current_card()
        button = self.ui.shop_list.itemWidget(item).findChild(QPushButton, "receptionCardState")
        button.setFocus(Qt.FocusReason.TabFocusReason)
        self.app.processEvents()
        self.assertTrue(button.hasFocus())
        return button

    def test_refresh_preserves_card_focus_draft_and_session(self):
        self.focused_button()
        self.ui.draft_text.setPlainText("模拟未发送草稿")
        page = self.ui.pages.currentWidget()
        scroll = self.ui.shop_list.verticalScrollBar().value()
        self.ui.refresh_sessions()
        self.app.processEvents()
        item, _ = self.current_card()
        button = self.ui.shop_list.itemWidget(item).findChild(QPushButton, "receptionCardState")
        self.assertTrue(button.hasFocus())
        self.assertEqual(self.ui.shop_list.verticalScrollBar().value(), scroll)
        self.assertEqual(self.ui.current_session_id, self.sid)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.draft_text.toPlainText(), "模拟未发送草稿")

    def check_changed_scope(self, change):
        self.focused_button()
        called = []

        def changed(_old, new):
            if new is not self.ui.shop_list or called:
                return
            called.append(True)
            if change == "filter":
                self.ui.search.setText("不存在的店铺")
            else:
                self.registry.bind_verified_identity(self.sid, {
                    "success": True, "platform": "douyin",
                    "shop_id": "synthetic-shop", "user_id": "synthetic-user"})

        self.app.focusChanged.connect(changed)
        try:
            self.ui.refresh_sessions()
        finally:
            self.app.focusChanged.disconnect(changed)
        self.app.processEvents()
        self.assertTrue(called)
        focus = QApplication.focusWidget()
        self.assertFalse(isinstance(focus, QPushButton) and
                         focus.objectName() == "receptionCardState")

    def test_filter_change_does_not_restore_old_card_focus(self):
        self.check_changed_scope("filter")

    def test_identity_change_does_not_restore_old_card_focus(self):
        self.check_changed_scope("identity")

    def test_user_moves_focus_during_refresh_no_steal(self):
        self.focused_button()
        called = []

        def changed(_old, new):
            if new is self.ui.shop_list and not called:
                called.append(True)
                self.ui.search.setFocus(Qt.FocusReason.OtherFocusReason)

        self.app.focusChanged.connect(changed)
        try:
            self.ui.refresh_sessions()
        finally:
            self.app.focusChanged.disconnect(changed)
        self.app.processEvents()
        self.assertTrue(called)
        self.assertTrue(self.ui.search.hasFocus())

    def test_registry_error_or_removed_row_never_restores(self):
        self.focused_button()
        real_get = self.registry.get
        with patch.object(self.registry, "get", side_effect=OSError("synthetic read failure")):
            self.ui.refresh_sessions()
        self.app.processEvents()
        self.assertIsNotNone(real_get(self.sid))
        focus = QApplication.focusWidget()
        self.assertFalse(isinstance(focus, QPushButton) and
                         focus.objectName() == "receptionCardState")

    def test_scope_change_during_final_identity_read_does_not_steal_focus(self):
        self.focused_button()
        finish = self.ui._finish_shop_card_focus
        read = self.registry.get
        called = []

        def final_read(sid):
            result = read(sid)
            called.append(True)
            self.ui.search.setText("不存在的店铺")
            self.ui.search.setFocus(Qt.FocusReason.OtherFocusReason)
            return result

        def finish_with_reentry(guard):
            with patch.object(self.registry, "get", side_effect=final_read):
                finish(guard)

        with patch.object(self.ui, "_finish_shop_card_focus", side_effect=finish_with_reentry):
            self.ui.refresh_sessions()
        self.app.processEvents()
        self.assertTrue(called)
        self.assertTrue(self.ui.search.hasFocus())

    def test_reentrant_refresh_does_not_restore_old_focus(self):
        self.focused_button()
        called = []

        def changed(_old, new):
            if new is self.ui.shop_list and not called:
                called.append(True)
                self.ui.refresh_sessions()
                self.ui.search.setFocus(Qt.FocusReason.OtherFocusReason)

        self.app.focusChanged.connect(changed)
        try:
            self.ui.refresh_sessions()
        finally:
            self.app.focusChanged.disconnect(changed)
        self.app.processEvents()
        self.assertTrue(called)
        self.assertTrue(self.ui.search.hasFocus())

    def test_removed_record_is_not_refocused(self):
        self.focused_button()
        called = []

        def changed(_old, new):
            if new is self.ui.shop_list and not called:
                called.append(True)
                self.registry.remove(self.sid)

        self.app.focusChanged.connect(changed)
        try:
            self.ui.refresh_sessions()
        finally:
            self.app.focusChanged.disconnect(changed)
        self.app.processEvents()
        self.assertTrue(called)
        focus = QApplication.focusWidget()
        self.assertFalse(isinstance(focus, QPushButton) and
                         focus.objectName() == "receptionCardState")

    def test_long_list_keeps_scroll_and_focused_row(self):
        for index in range(14):
            last = self.registry.create("douyin", f"模拟店铺 {index}")
        self.ui.refresh_sessions()
        scroll = self.ui.shop_list.verticalScrollBar()
        scroll.setValue(scroll.maximum())
        self.app.processEvents()
        row = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                   if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == last["session_id"])
        button = self.ui.shop_list.itemWidget(row).findChild(QPushButton, "receptionCardState")
        button.setFocus(Qt.FocusReason.TabFocusReason)
        self.app.processEvents()
        self.assertTrue(button.hasFocus())
        previous = scroll.value()
        self.assertGreater(previous, 0)
        self.ui.refresh_sessions()
        self.app.processEvents()
        row = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                   if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == last["session_id"])
        button = self.ui.shop_list.itemWidget(row).findChild(QPushButton, "receptionCardState")
        self.assertTrue(button.hasFocus())
        self.assertEqual(scroll.value(), previous)
        # The operator may scroll away from the still-focused row.
        scroll.setValue(0)
        self.app.processEvents()
        self.assertTrue(button.hasFocus())
        self.ui.refresh_sessions()
        self.app.processEvents()
        self.assertEqual(scroll.value(), 0)
        row = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                   if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == last["session_id"])
        button = self.ui.shop_list.itemWidget(row).findChild(QPushButton, "receptionCardState")
        self.assertTrue(button.hasFocus())
        scroll.setValue(scroll.maximum())
        self.app.processEvents()
        moved = []

        def moved_on_focus(_old, new):
            if new is self.ui.shop_list and not moved:
                moved.append(True)
                scroll.setValue(0)

        self.app.focusChanged.connect(moved_on_focus)
        try:
            # Unchanged snapshots intentionally keep existing cards and do
            # not park focus. Change one name to exercise a real rebuild.
            self.registry.rename(last['session_id'], '模拟店铺更新')
            self.ui.refresh_sessions()
        finally:
            self.app.focusChanged.disconnect(moved_on_focus)
        self.app.processEvents()
        self.assertTrue(moved)
        self.assertEqual(scroll.value(), 0)


if __name__ == "__main__":
    unittest.main()
