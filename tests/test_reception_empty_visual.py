"""Offline empty state layout and add-store routing."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QPushButton, QVBoxLayout, QWidget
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

    def test_keyboard_activation_is_scoped_and_does_not_repeat(self):
        dialog = QDialog(); self.addCleanup(dialog.close)
        layout = QVBoxLayout(dialog)
        action = Mock(); page = ReceptionEmptyPage(action); layout.addWidget(page)
        default_action = Mock(); default = QPushButton('default', dialog)
        default.setDefault(True); default.clicked.connect(default_action); layout.addWidget(default)
        dialog.resize(320, 220); dialog.show(); dialog.activateWindow()
        page.setFocus(); self.app.processEvents()
        for _ in range(10):
            if page.add_button.hasFocus():
                break
            QTest.keyClick(self.app.focusWidget() or page, Qt.Key.Key_Tab)
            self.app.processEvents()
        self.assertTrue(page.add_button.hasFocus())
        QTest.keyClick(page.add_button, Qt.Key.Key_Return)
        QTest.keyClick(page.add_button, Qt.Key.Key_Enter, Qt.KeyboardModifier.KeypadModifier)
        repeat = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Return, Qt.KeyboardModifier.NoModifier, '', True, 1)
        self.app.sendEvent(page.add_button, repeat)
        QTest.keyClick(page.add_button, Qt.Key.Key_Space)
        self.assertEqual(action.call_count, 3)
        default_action.assert_not_called()
        default.setFocus(); self.app.processEvents()
        QTest.keyClick(default, Qt.Key.Key_Return)
        self.assertEqual(action.call_count, 3)
        default_action.assert_called_once()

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

    def test_empty_state_matches_onedesk_copy_and_button_geometry(self):
        page = ReceptionEmptyPage(Mock())
        self.addCleanup(page.close)
        title = page.findChild(QLabel, "reception-title")
        self.assertEqual(title.text(), "暂无店铺")
        texts = " ".join(label.text() for label in page.findChildren(QLabel))
        self.assertIn("先添加一个平台店铺，扫码登录后即可开始聚合接待和 AI 回复。", texts)
        self.assertEqual(page.add_button.text(), "添加店铺")
        self.assertEqual((page.add_button.width(), page.add_button.height()), (124, 34))
        guide = page.findChild(QLabel, "receptionGuide")
        self.assertEqual(guide.text().splitlines()[0], "01 添加店铺")
        self.assertIn("在平台页面完成扫码或账号登录，按要求处理安全验证。", guide.text())

    def test_narrow_content_is_reachable_and_geometry_stabilizes(self):
        for width in (180, 220, 232, 320, 1200):
            for height in (160, 220, 400, 600):
                with self.subTest(width=width, height=height):
                    page = ReceptionEmptyPage(Mock())
                    try:
                        page.resize(width, height); page.show()
                        states = []
                        for _ in range(30):
                            self.app.processEvents()
                            states.append((page.viewport().size(), page.diagram.size(),
                                           page.verticalScrollBar().maximum(), page.horizontalScrollBar().maximum()))
                        self.assertTrue(all(state == states[-1] for state in states[-10:]))
                        self.assertGreaterEqual(page.diagram.height(), 164)
                        self.assertLessEqual(page.diagram.height(), 360)
                        title = page.findChild(QLabel, 'reception-title')
                        note = next(label for label in page.findChildren(QLabel) if '失效后需要重新登录' in label.text())
                        for widget in (title, note, page.add_button):
                            page.ensureWidgetVisible(widget); self.app.processEvents()
                            bar = page.horizontalScrollBar()
                            bar.setValue(bar.minimum()); self.app.processEvents()
                            left = widget.mapTo(page.viewport(), widget.rect().topLeft())
                            self.assertGreaterEqual(left.x(), 0)
                            self.assertGreaterEqual(left.y(), 0)
                            bar.setValue(bar.maximum()); self.app.processEvents()
                            right = widget.mapTo(page.viewport(), widget.rect().bottomRight())
                            self.assertLessEqual(right.x(), page.viewport().rect().right())
                            self.assertLessEqual(right.y(), page.viewport().rect().bottom())
                    finally:
                        page.close(); self.app.processEvents()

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
