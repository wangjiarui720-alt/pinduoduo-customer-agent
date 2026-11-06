"""Offline empty state layout and add-store routing."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QWidget
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.reception_empty import ReceptionEmptyPage
from ui.reception_page_stack import ReceptionPageStack
from ui.native_reception import NativeReceptionUI


class ReceptionEmptyVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_add_store_and_stack_selection(self):
        add_shop = Mock()
        stack = ReceptionPageStack()
        self.addCleanup(stack.close)
        empty = ReceptionEmptyPage(add_shop)
        other = QWidget()
        stack.addWidget(empty); stack.addWidget(other)
        stack.setCurrentWidget(empty)
        empty.add_button.click()
        add_shop.assert_called_once_with(False)
        stack.setCurrentWidget(other)
        self.assertIs(stack.currentWidget(), other)
        stack.setCurrentWidget(empty)
        self.assertIs(stack.currentWidget(), empty)
        self.assertEqual(stack.count(), 2)

    def test_small_window_is_scrollable_and_login_notice_is_accurate(self):
        page = ReceptionEmptyPage(Mock())
        self.addCleanup(page.close)
        page.resize(320, 220); page.show(); self.app.processEvents()
        self.assertGreater(page.verticalScrollBar().maximum(), 0)
        page.ensureWidgetVisible(page.add_button)
        self.app.processEvents()
        self.assertTrue(page.add_button.isVisible())
        texts = " ".join(label.text() for label in page.findChildren(QLabel))
        self.assertIn("失效后需要重新登录", texts)
        self.assertNotIn("在线", texts)

    def test_integrated_button_opens_existing_flow_without_creating_shop_on_cancel(self):
        with tempfile.TemporaryDirectory() as folder:
            registry = EmbeddedSessionRegistry(Path(folder) / "sessions.json")
            ui = NativeReceptionUI(registry=registry, browser_factory=FakeBrowser, import_legacy=False)
            try:
                ui.source_text.setPlainText("保留的问题")
                ui.draft_text.setPlainText("保留的草稿")
                with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected) as dialog, \
                        patch.object(ui, "create_shop") as create:
                    ui.empty.add_button.click()
                    dialog.assert_not_called()
                    self.assertIs(ui.shop_sidebar_stack.currentWidget(), ui.add_shop_sidebar)
                    self.assertIs(ui.pages.currentWidget(), ui.empty)
                    ui.add_shop_sidebar_close.click()
                    self.assertIs(ui.shop_sidebar_stack.currentWidget(), ui.shop_sidebar_list)
                    create.assert_not_called()
                self.assertEqual(registry.list_sessions(), [])
                self.assertIs(ui.pages.currentWidget(), ui.empty)
                self.assertEqual(ui.source_text.toPlainText(), "保留的问题")
                self.assertEqual(ui.draft_text.toPlainText(), "保留的草稿")
            finally:
                ui.close(); ui.deleteLater(); self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
