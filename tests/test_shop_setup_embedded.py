import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit, QMessageBox, QPlainTextEdit

from tests import test_shop_card_setup as fixture
from ui.reception_shop_setup import ReceptionShopSetupDialog


class EmbeddedShopSetupTests(unittest.TestCase):
    """Exercise the real Qt page stack with temporary stores, never live shops."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    menu = fixture.ShopCardSetupTests.menu
    trigger = staticmethod(fixture.ShopCardSetupTests.trigger)
    assert_untouched = fixture.ShopCardSetupTests.assert_untouched

    def setUp(self):
        fixture.ShopCardSetupTests.setUp(self)
        # The compact fixture does not install a layout around its stack.
        self.window.stackedWidget.setGeometry(self.window.rect())
        self.app.processEvents()

    def tearDown(self):
        if getattr(self.host, "_embedded_shop_setup", None):
            self.host._discard_embedded_shop_setup(force=True)
        fixture.ShopCardSetupTests.tearDown(self)

    def open_setup(self):
        original_page = self.host.pages.currentWidget()
        menu = self.menu(self.b["session_id"])
        with patch.object(ReceptionShopSetupDialog, "exec", autospec=True) as modal:
            self.trigger(menu)
            modal.assert_not_called()
        self.app.processEvents()
        state = self.host._embedded_shop_setup
        self.assertIsInstance(state, dict)
        self.assertEqual(state["sid"], self.b["session_id"])
        dialog = state["dialog"]
        self.assertIsInstance(dialog, ReceptionShopSetupDialog)
        self.assertIs(self.host.pages.currentWidget(), dialog)
        self.assertFalse(dialog.isWindow())
        self.assertEqual(self.host.current_session_id, self.a["session_id"])
        self.assertEqual(self.view._selected_scope, ("pinduoduo", "shop-B"))
        self.assertEqual(self.view._drafts[("douyin", "shop-A")]["instructions"], "A 店未保存配置")
        return original_page, dialog

    def test_other_shop_embeds_and_cancel_restores_original_page_without_write(self):
        page, dialog = self.open_setup()
        label = dialog.findChild(QLabel, "setup-shop-label")
        self.assertIsNotNone(label)
        self.assertIn("同名店", label.text())
        # "Later" returns to A but keeps the unfinished wizard available.
        dialog.reject()
        self.app.processEvents()
        self.assertIs(self.host.pages.currentWidget(), page)
        self.assertIs(self.host._embedded_shop_setup["dialog"], dialog)
        self.assertTrue(self.host._discard_embedded_shop_setup())
        self.assertIsNone(self.host._embedded_shop_setup)
        self.assert_untouched()

    def test_same_shop_selection_returns_to_browser_without_reopening_or_losing_setup(self):
        page, dialog = self.open_setup()
        dialog.controls["origins"].setPlainText("未保存的仓库信息")
        opens = page.opens
        self.host.open_session(self.a["session_id"])
        self.app.processEvents()
        self.assertIs(self.host.pages.currentWidget(), page)
        self.assertEqual(page.opens, opens)
        self.assertIs(self.host._embedded_shop_setup["dialog"], dialog)
        self.assertEqual(dialog.controls["origins"].toPlainText(), "未保存的仓库信息")
        self.assert_untouched()

    def test_later_finish_does_not_replace_a_newly_selected_shop(self):
        _page, dialog = self.open_setup()
        self.host.open_session(self.b["session_id"])
        self.app.processEvents()
        target = self.host.browsers[self.b["session_id"]]
        self.assertIs(self.host.pages.currentWidget(), target)
        self.assertIs(self.host._embedded_shop_setup["dialog"], dialog)
        # Context has changed; the old wizard may not save either shop.
        self.assertFalse(dialog.save_callback(dialog.profile, dialog.initial_style))
        self.assertFalse(self.store.path.exists())
        self.assertTrue(self.host._discard_embedded_shop_setup(force=True))
        self.app.processEvents()
        self.assertIs(self.host.pages.currentWidget(), target)

    def test_covered_browser_cannot_receive_focus_while_setup_is_visible(self):
        page, dialog = self.open_setup()
        hidden_input = QLineEdit(page)
        hidden_input.show()
        dialog.setFocus(Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        hidden_input.setFocus(Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        focus = QApplication.focusWidget()
        self.assertIsNot(focus, hidden_input)
        self.assertFalse(page.isAncestorOf(focus) if focus is not None else False)
        dialog.reject()
        self.app.processEvents()
        self.assert_untouched()

    def test_escape_defers_dirty_wizard_and_explicit_discard_requires_confirmation(self):
        page, dialog = self.open_setup()
        dialog.controls["origins"].setPlainText("尚未保存的仓库")
        QTest.keyClick(dialog, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertIs(self.host.pages.currentWidget(), page)
        self.assertIs(self.host._embedded_shop_setup["dialog"], dialog)
        self.assertEqual(dialog.controls["origins"].toPlainText(), "尚未保存的仓库")
        self.assertFalse(self.store.path.exists())
        self.assertTrue(self.host._resume_embedded_shop_setup())
        self.assertIs(self.host.pages.currentWidget(), dialog)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel):
            self.assertFalse(self.host._discard_embedded_shop_setup())
        self.assertIs(self.host._embedded_shop_setup["dialog"], dialog)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(self.host._discard_embedded_shop_setup())
        self.app.processEvents()
        self.assertIsNone(self.host._embedded_shop_setup)
        self.assertIs(self.host.pages.currentWidget(), page)
        self.assert_untouched()

    def test_dirty_wizard_blocks_window_close_until_confirmed(self):
        _page, dialog = self.open_setup()
        dialog.controls["origins"].setPlainText("关窗前未保存")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Cancel), \
                patch.object(self.host, "pause_native_auto") as pause, \
                patch.object(self.host, "dispose", return_value=True) as dispose:
            event = QCloseEvent()
            self.host.closeEvent(event)
            self.assertFalse(event.isAccepted())
            pause.assert_not_called()
            dispose.assert_not_called()
        self.assertIs(self.host._embedded_shop_setup["dialog"], dialog)
        self.assertEqual(dialog.controls["origins"].toPlainText(), "关窗前未保存")
        self.assertFalse(self.store.path.exists())

    def test_confirmed_window_close_requests_existing_stop_and_dispose(self):
        _page, dialog = self.open_setup()
        dialog.controls["origins"].setPlainText("关窗前未保存")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                patch.object(self.host, "pause_native_auto") as pause, \
                patch.object(self.host, "dispose", return_value=True) as dispose:
            event = QCloseEvent()
            self.host.closeEvent(event)
            self.assertTrue(event.isAccepted())
            pause.assert_called_once()
            dispose.assert_called_once()
        self.assertFalse(self.store.path.exists())

    def test_step_and_final_actions_reachable_in_narrow_and_wide_workspace(self):
        _page, dialog = self.open_setup()
        for width in (640, 1440):
            self.window.resize(width, 700)
            self.window.stackedWidget.setGeometry(self.window.rect())
            self.app.processEvents()
            self.assertGreater(dialog.width(), 0)
            for step in dialog.step_buttons:
                dialog.step_scroll.ensureWidgetVisible(step, 0, 0)
                self.app.processEvents()
                viewport = dialog.step_scroll.viewport()
                rect = step.rect().translated(step.mapTo(viewport, QPoint(0, 0)))
                self.assertTrue(viewport.rect().contains(rect), step.text())
            dialog.set_step(5)
            self.app.processEvents()
            for button in (dialog.cancel_button, dialog.save_button):
                dialog.footer_scroll.ensureWidgetVisible(button, 0, 0)
                self.app.processEvents()
                viewport = dialog.footer_scroll.viewport()
                rect = button.rect().translated(button.mapTo(viewport, QPoint(0, 0)))
                self.assertTrue(viewport.rect().contains(rect), button.text())
        self.assert_untouched()

    def test_existing_page_scroll_and_text_remain_after_cancel(self):
        page = self.host.pages.currentWidget()
        history = QPlainTextEdit(page)
        history.setGeometry(0, 0, 240, 100)
        history.setPlainText("\n".join(f"模拟历史 {i}" for i in range(100)))
        history.show()
        self.app.processEvents()
        bar = history.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum() // 2)
        before = bar.value()
        opens, loads = page.opens, page.loads
        _, dialog = self.open_setup()
        dialog.reject()
        self.app.processEvents()
        self.assertIs(self.host.pages.currentWidget(), page)
        self.assertEqual(bar.value(), before)
        self.assertEqual((page.opens, page.loads), (opens, loads))
        self.assertEqual(page.selected, "客户选中的问题")
        self.assert_untouched()


if __name__ == "__main__":
    unittest.main()
