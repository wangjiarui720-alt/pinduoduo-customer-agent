import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication, QLineEdit, QPushButton, QStackedLayout, QVBoxLayout, QWidget,
)

from ui.reception_page_stack import ReceptionPageStack


class ReceptionPageStackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        layout = QVBoxLayout(self.window)
        self.before = QLineEdit("sidebar", self.window)
        layout.addWidget(self.before)
        self.stack = ReceptionPageStack(self.window)
        layout.addWidget(self.stack)
        self.empty = QWidget()
        empty_layout = QVBoxLayout(self.empty)
        self.empty_button = QPushButton("add shop", self.empty)
        empty_layout.addWidget(self.empty_button)
        self.stack.addWidget(self.empty)
        self.current = QWidget()
        current_layout = QVBoxLayout(self.current)
        self.first = QLineEdit("current first", self.current)
        self.last = QLineEdit("unsent draft", self.current)
        current_layout.addWidget(self.first)
        current_layout.addWidget(self.last)
        self.stack.addWidget(self.current)
        self.background = QWidget()
        background_layout = QVBoxLayout(self.background)
        self.background_edit = QLineEdit("background draft", self.background)
        background_layout.addWidget(self.background_edit)
        self.stack.addWidget(self.background)
        self.after = QPushButton("tools", self.window)
        layout.addWidget(self.after)
        self.chain = [self.before, self.empty_button, self.first, self.last,
                      self.background_edit, self.after]
        for left, right in zip(self.chain, self.chain[1:]):
            QWidget.setTabOrder(left, right)
        self.stack.setCurrentWidget(self.current)
        self.window.resize(640, 480)
        self.window.show()
        self.window.activateWindow()
        self.app.processEvents()

    def tearDown(self):
        self.window.close()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def tab(self, widget, backwards=False):
        widget.setFocus()
        self.app.processEvents()
        self.assertIs(self.app.focusWidget(), widget)
        QTest.keyClick(widget, Qt.Key.Key_Backtab if backwards else Qt.Key.Key_Tab)
        self.app.processEvents()

    def test_forward_skips_background_page(self):
        self.tab(self.last)
        self.assertIs(self.app.focusWidget(), self.after)

    def test_backtab_skips_covered_empty_button(self):
        self.tab(self.first, backwards=True)
        self.assertIs(self.app.focusWidget(), self.before)

    def test_focus_proxy_added_after_show_is_also_excluded(self):
        proxy_host = QWidget(self.background)
        proxy_host.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        proxy_layout = QVBoxLayout(proxy_host)
        proxy = QLineEdit("renderer focus proxy", proxy_host)
        proxy_layout.addWidget(proxy)
        proxy_host.setFocusProxy(proxy)
        self.background.layout().addWidget(proxy_host)
        proxy_host.show()
        QWidget.setTabOrder(self.last, proxy_host)
        QWidget.setTabOrder(proxy_host, self.background_edit)
        QWidget.setTabOrder(self.background_edit, self.after)
        self.app.processEvents()
        self.tab(self.last)
        self.assertIs(self.app.focusWidget(), self.after)

    def test_current_page_internal_tab_still_uses_normal_order(self):
        self.tab(self.first)
        self.assertIs(self.app.focusWidget(), self.last)
        self.tab(self.last, backwards=True)
        self.assertIs(self.app.focusWidget(), self.first)

    def test_sidebar_entry_skips_empty_page_but_enters_current(self):
        self.tab(self.before)
        self.assertIs(self.app.focusWidget(), self.first)

    def test_all_pages_keep_geometry_visibility_enabled_and_original_policy(self):
        policies = [widget.focusPolicy() for widget in self.chain]
        self.tab(self.last)
        self.assertEqual(self.stack.layout().stackingMode(), QStackedLayout.StackingMode.StackAll)
        for page in (self.empty, self.current, self.background):
            self.assertTrue(page.isVisible())
            self.assertTrue(page.isEnabled())
            self.assertEqual(page.geometry(), self.current.geometry())
        self.assertEqual([widget.focusPolicy() for widget in self.chain], policies)
        self.assertEqual(self.last.text(), "unsent draft")
        self.assertEqual(self.background_edit.text(), "background draft")
        self.assertIs(self.stack.currentWidget(), self.current)

    def test_empty_guide_hidden_when_real_page_is_current(self):
        self.stack.set_empty_page(self.empty)
        self.app.processEvents()
        self.assertTrue(self.empty.isHidden())
        self.assertTrue(self.current.isVisible())
        self.assertTrue(self.background.isVisible())
        self.stack.setCurrentWidget(self.empty)
        self.app.processEvents()
        self.assertTrue(self.empty.isVisible())
        self.stack.setCurrentWidget(self.background)
        self.app.processEvents()
        self.assertTrue(self.empty.isHidden())
        self.assertTrue(self.current.isVisible())
        self.assertTrue(self.background.isVisible())
        self.assertEqual(self.last.text(), 'unsent draft')

    def test_guide_stays_hidden_after_window_restore_and_page_added(self):
        self.stack.set_empty_page(self.empty)
        new_page = QWidget()
        self.stack.addWidget(new_page)
        self.window.hide()
        self.window.show()
        self.app.processEvents()
        self.assertIs(self.stack.currentWidget(), self.current)
        self.assertTrue(self.empty.isHidden())
        self.assertTrue(self.current.isVisible())
        self.assertTrue(self.background.isVisible())
        self.assertTrue(new_page.isVisible())
        self.stack.setCurrentWidget(self.empty)
        self.app.processEvents()
        self.assertTrue(self.empty.isVisible())
        self.assertEqual(self.last.text(), 'unsent draft')

    def test_guide_reappears_when_last_browser_page_is_removed(self):
        self.stack.set_empty_page(self.empty)
        self.stack.removeWidget(self.background)
        self.stack.removeWidget(self.current)
        self.app.processEvents()
        self.assertIs(self.stack.currentWidget(), self.empty)
        self.assertTrue(self.empty.isVisible())
        self.assertTrue(self.empty_button.isVisible())

    def test_selecting_background_makes_it_focusable_without_recreation(self):
        self.stack.setCurrentWidget(self.background)
        self.app.processEvents()
        self.tab(self.before)
        self.assertIs(self.app.focusWidget(), self.background_edit)
        self.assertIs(self.stack.currentWidget(), self.background)
        self.assertEqual(self.last.text(), "unsent draft")

    def test_background_programmatic_focus_preserves_current_editor(self):
        self.last.setFocus()
        self.app.processEvents()
        self.background_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        self.assertIs(self.app.focusWidget(), self.last)
        QTest.keyClicks(self.app.focusWidget(), "!")
        self.assertTrue(self.last.text().endswith("!"))
        self.assertEqual(self.background_edit.text(), "background draft")

    def test_background_programmatic_focus_preserves_sidebar(self):
        self.before.setFocus()
        self.app.processEvents()
        self.background_edit.setFocus(Qt.FocusReason.OtherFocusReason)
        self.assertIs(self.app.focusWidget(), self.before)

    def test_current_programmatic_focus_is_not_redirected(self):
        self.before.setFocus()
        self.last.setFocus(Qt.FocusReason.OtherFocusReason)
        self.assertIs(self.app.focusWidget(), self.last)

    def test_empty_page_current_button_and_keyboard_activation_work(self):
        self.stack.setCurrentWidget(self.empty)
        clicked = []
        self.empty_button.clicked.connect(lambda: clicked.append(True))
        self.tab(self.before)
        self.assertIs(self.app.focusWidget(), self.empty_button)
        QTest.keyClick(self.empty_button, Qt.Key.Key_Space)
        self.assertEqual(clicked, [True])

    def test_destroying_stack_removes_application_filter(self):
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.window = QWidget()
        layout = QVBoxLayout(self.window)
        first, last = QLineEdit(), QLineEdit()
        layout.addWidget(first)
        layout.addWidget(last)
        self.window.show()
        self.window.activateWindow()
        self.app.processEvents()
        self.tab(first)
        self.assertIs(self.app.focusWidget(), last)


if __name__ == "__main__":
    unittest.main()
