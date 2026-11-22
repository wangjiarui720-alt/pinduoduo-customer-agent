"""Isolated title-bar sizing; no account, browser, or production services."""
import unittest
from unittest.mock import Mock, patch
from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QWidget
from ui.main_ui import VutideTitleBar
from tests.test_main_navigation import MainNavigationTests

class TitleBarCompactFitTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        MainNavigationTests.setUpClass()
        cls.app = MainNavigationTests.app
        font_id = QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families:
            cls.app.setFont(QFont(families[0], 10))

    def setUp(self):
        self.fx = MainNavigationTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.window = self.fx.window
        self.bar = self.window.titleBar

    def bounds(self, widget):
        origin = widget.mapTo(self.bar, QPoint())
        return QRect(origin, widget.size())

    def settle(self):
        QTest.qWait(150)
        self.app.processEvents()

    def test_return_chat_shortcut_and_overflow_use_main_window_handler(self):
        button = self.bar.shortcut_buttons['chat']
        with patch.object(self.window, '_return_to_reception_chat') as back:
            button.click()
            back.assert_called_once_with()
        self.bar._layout_titlebar(400)
        self.app.processEvents()
        action = self.bar._menu_aliases.get('chat')
        self.assertIs(action, self.bar.more_actions['chat'])
        self.assertNotIn('chat', self.bar._overflow_actions)
        with patch.object(self.window, 'switchTo') as switch:
            action.trigger()
            switch.assert_called_once_with(self.window.native_reception_view)

    def test_titlebar_style_is_initialized_without_account_status_update(self):
        initial = self.bar.styleSheet()
        self.assertIn('VutideTitleBar#main-shell-titlebar', initial)
        self.assertIn('background: #FFFFFF', initial)
        self.assertIn('QWidget#main-shell-user', initial)
        self.bar.set_user_status('额度状态未知')
        self.assertEqual(self.bar.styleSheet(), initial)
        self.assertEqual(self.bar._user_widget.accessibleName(), '账户状态：额度状态未知')

    def test_standalone_small_host_keeps_system_buttons_and_menu_in_bounds(self):
        parent = QWidget()
        parent.open_tool = Mock()
        bar = VutideTitleBar(parent)
        bar.set_menu_entries([('settings', '设置', lambda: parent.open_tool('settings'), 'settings')])
        bar.set_tools_ready()
        parent.show()
        try:
            for width in (1280, 400, 450, 500, 720, 1280, 400):
                parent.resize(width, 75)
                bar.resize(width, 75)
                QTest.qWait(10)
                widgets = ([bar._brand_widget]
                    + [b for b in bar.shortcut_buttons.values() if not b.isHidden()]
                    + ([bar.more_button] if not bar.more_button.isHidden() else [])
                    + [bar._user_widget, bar.minBtn, bar.maxBtn, bar.closeBtn])
                rects = [QRect(w.mapTo(bar, QPoint()), w.size()) for w in widgets]
                for index, rect in enumerate(rects):
                    self.assertTrue(bar.rect().contains(rect), widgets[index].objectName())
                    if index:
                        self.assertGreater(rect.left(), rects[index - 1].right(), widgets[index].objectName())
                if width < 500:
                    self.assertEqual(bar.more_button.text(), '更多')
                    self.assertGreaterEqual(bar.more_button.width(),
                                            bar.more_button.fontMetrics().horizontalAdvance('更多') + 24)
            for pixel_size in (14, 18, 22, 26):
                font = QFont(bar.more_button.font())
                font.setPixelSize(pixel_size)
                bar.more_button.setFont(font)
                QTest.qWait(50)
                self.assertGreaterEqual(bar.more_button.width(),
                                        bar.more_button.fontMetrics().horizontalAdvance('更多') + 24)
                widgets = [bar._brand_widget, bar.more_button, bar._user_widget,
                           bar.minBtn, bar.maxBtn, bar.closeBtn]
                rects = [QRect(w.mapTo(bar, QPoint()), w.size()) for w in widgets]
                for index, rect in enumerate(rects):
                    self.assertTrue(bar.rect().contains(rect), widgets[index].objectName())
                    if index:
                        self.assertGreater(rect.left(), rects[index - 1].right(), widgets[index].objectName())
        finally:
            bar.more_menu.close()
            parent.close()
            parent.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    def test_overflow_focus_callback_can_resize_or_close_the_host(self):
        for action in ('resize', 'close'):
            with self.subTest(action=action):
                parent = QWidget()
                parent.open_tool = Mock()
                bar = VutideTitleBar(parent)
                bar.set_menu_entries([('settings', '设置', lambda: parent.open_tool('settings'), 'settings')])
                bar.set_tools_ready()
                parent.resize(1280, 75)
                bar.resize(1280, 75)
                parent.show()
                parent.activateWindow()
                contact = bar.shortcut_buttons['contact']
                contact.setFocus(Qt.FocusReason.OtherFocusReason)
                QTest.qWait(50)
                self.assertTrue(contact.hasFocus())
                changes = []

                def changed(_old, new):
                    if not changes and new is bar.more_button:
                        changes.append(True)
                        if action == 'resize':
                            parent.resize(720, 75)
                            bar.resize(720, 75)
                        else:
                            parent.close()
                            parent.deleteLater()

                self.app.focusChanged.connect(changed)
                try:
                    parent.resize(400, 75)
                    bar.resize(400, 75)
                    QTest.qWait(150)
                    self.assertTrue(changes)
                    if action == 'resize':
                        self.assertEqual(bar.width(), 720)
                        items = ([bar._brand_widget]
                            + [b for b in bar.shortcut_buttons.values() if not b.isHidden()]
                            + ([bar.more_button] if not bar.more_button.isHidden() else [])
                            + [bar._user_widget, bar.minBtn, bar.maxBtn, bar.closeBtn])
                        rects = [QRect(w.mapTo(bar, QPoint()), w.size()) for w in items]
                        for index, rect in enumerate(rects):
                            self.assertTrue(bar.rect().contains(rect))
                            if index:
                                self.assertGreater(rect.left(), rects[index - 1].right())
                    else:
                        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                        self.assertTrue(sip.isdeleted(parent))
                finally:
                    self.app.focusChanged.disconnect(changed)
                    if not sip.isdeleted(parent):
                        parent.close()
                        parent.deleteLater()
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    self.app.processEvents()

    def check_layout(self):
        bar = self.bar
        self.assertTrue(bar._user_widget.isVisibleTo(bar))
        self.assertTrue(bar._user_name.isVisibleTo(bar))
        ordered = [bar._brand_widget,
                   *[b for b in bar.shortcut_buttons.values() if b.isVisibleTo(bar)],
                   *([bar.more_button] if bar.more_button.isVisibleTo(bar) else []),
                   bar._user_widget, bar.minBtn, bar.maxBtn, bar.closeBtn]
        for widget in ordered:
            self.assertTrue(widget.isVisibleTo(bar), widget.objectName())
            self.assertTrue(bar.rect().contains(self.bounds(widget)), f"{widget.objectName()} {self.bounds(widget)} bar {bar.rect()}")
        shortcuts_rect = self.bounds(bar._shortcuts_widget)
        for button in [b for b in bar.shortcut_buttons.values() if b.isVisibleTo(bar)]:
            self.assertTrue(shortcuts_rect.contains(self.bounds(button)), button.objectName())
            self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()) + 8)
        for i, left in enumerate(ordered):
            for right in ordered[i + 1:]:
                self.assertFalse(self.bounds(left).intersects(self.bounds(right)),
                                 f'{left.objectName()} intersects {right.objectName()}')
            if i:
                self.assertGreater(self.bounds(left).left(), self.bounds(ordered[i - 1]).right(),
                                   left.objectName())

    def test_widths_and_account_status_keep_controls_accessible(self):
        raw='剩余 9223372036854775807/9223372036854775807'
        for width in (400, 450, 475, 500, 580, 600, 640, 720, 800, 960, 1099, 1100, 1101, 1280, 1399, 1400, 1401, 1480, 1920, 960):
            self.window.resize(width, 650)
            self.bar.set_user_status(raw)
            self.settle()
            self.assertEqual(self.window.width(), width)
            self.check_layout()
            self.assertEqual(self.bar._user_name.accessibleName(), raw)
            self.assertIn(raw, self.bar._user_name.toolTip())
            self.assertIn(raw, self.bar._user_widget.toolTip())
            self.assertIn(raw, self.bar._user_widget.accessibleName())
            if self.bar._user_name.fontMetrics().horizontalAdvance(raw) <= self.bar._user_name.maximumWidth():
                self.assertEqual(self.bar._user_name.text(), raw)
            elif self.bar._user_name.text() != raw:
                self.assertTrue(self.bar._user_name.text().endswith('…'))
            if width >= 1100:
                # Version placeholder now lives in the member chip.
                self.assertFalse(self.bar._version_label.isHidden())
        extreme = '额度:' + '9876543210' * 60
        for width in (1099, 1100, 1101, 1399, 1400, 1401, 1480, 1920, 960):
            self.window.resize(width, 650)
            self.bar.set_user_status(extreme)
            self.settle()
            self.check_layout()
            self.assertTrue(self.bar._user_name.text().endswith('…'))
            self.assertEqual(self.bar._user_name.accessibleName(), extreme)
            self.assertIn(extreme, self.bar._user_name.toolTip())
        self.window.resize(960, 650)
        for text in ('本地模式', '今日额度已用完', '额度状态未知'):
            self.bar.set_user_status(text)
            self.settle()
            self.assertEqual(self.bar._user_name.accessibleName(), text)
            self.assertIn(text, self.bar._user_name.toolTip())
            self.check_layout()

    def test_font_and_width_changes_preserve_focus_and_routes(self):
        self.window.resize(960, 650)
        self.bar.set_user_status('剩余 ' + '9' * 75)
        self.settle()
        self.window.activateWindow()
        focused = self.bar.shortcut_buttons['help']
        focused.setFocus(Qt.FocusReason.OtherFocusReason)
        self.settle()
        self.assertIs(self.app.focusWidget(), focused)
        for button in self.bar.shortcut_buttons.values():
            font = QFont(button.font())
            font.setPixelSize(18)
            button.setFont(font)
        self.settle()
        self.check_layout()
        self.assertIs(self.app.focusWidget(), focused if focused.isVisibleTo(self.bar) else self.bar.more_button)
        for width in (1100, 1480, 960):
            self.window.resize(width, 650)
            self.settle()
            self.check_layout()
        self.window.resize(1480, 650)
        self.settle()
        focused.setFocus(Qt.FocusReason.OtherFocusReason)
        with patch.object(self.window, 'open_tool') as opened:
            QTest.keyClick(focused, Qt.Key.Key_Space)
            opened.assert_called_once_with('help')
        self.bar.set_user_status('')
        self.settle()
        self.assertEqual(self.bar._user_name.accessibleName(), '')
        self.check_layout()

    def test_small_screen_overflow_routes_and_focus(self):
        self.window.resize(1480, 650)
        self.settle()
        self.window.activateWindow()
        focused = self.bar.shortcut_buttons['contact']
        focused.setFocus(Qt.FocusReason.OtherFocusReason)
        for width in (720, 640, 500, 450, 400, 720):
            self.window.resize(width, 650)
            self.settle()
            self.check_layout()
            self.assertTrue(self.bar.more_button.isVisibleTo(self.bar))
            self.assertTrue(self.bar.more_button.isEnabled())
            for key, button in self.bar.shortcut_buttons.items():
                if not button.isVisibleTo(self.bar):
                    action = self.bar._menu_aliases.get(key) or self.bar._overflow_actions.get(key)
                    self.assertIsNotNone(action, key)
                    self.assertTrue(action.isEnabled(), key)
                    if key == 'chat':
                        with patch.object(self.window, 'switchTo') as switched:
                            action.trigger()
                            switched.assert_called_once_with(self.window.native_reception_view)
                    else:
                        with patch.object(self.window, 'open_tool') as opened:
                            action.trigger()
                            opened.assert_called_once_with(key)
        self.window.resize(1480, 650)
        self.settle()
        self.check_layout()
        self.assertTrue(self.bar.more_button.isVisibleTo(self.bar))

    def test_open_menu_resize_and_focus_preserves_routes(self):
        self.window.resize(1480, 650)
        self.settle()
        self.window.activateWindow()
        focus = self.bar.shortcut_buttons['contact']
        focus.setFocus(Qt.FocusReason.OtherFocusReason)
        self.settle()
        self.window.resize(720, 650)
        self.settle()
        if not focus.isVisibleTo(self.bar):
            self.assertIs(self.app.focusWidget(), self.bar.more_button)
        self.bar.more_menu.popup(QPoint(0, 0))
        self.settle()
        self.assertTrue(self.bar.more_menu.isVisible())
        self.bar.more_menu.view.setFocus(Qt.FocusReason.OtherFocusReason)
        self.window.resize(1480, 650)
        self.settle()
        self.assertFalse(self.bar.more_menu.isVisible())
        self.assertTrue(self.bar.more_button.isVisibleTo(self.bar))
        target = self.app.focusWidget()
        self.assertTrue(target.isVisibleTo(self.bar))
        self.assertIs(target, self.bar.more_button)
        QTest.keyClick(target, Qt.Key.Key_Space)
        self.settle()
        self.assertTrue(self.bar.more_menu.isVisible())
        self.bar.more_menu.close()
        self.window.resize(720, 650)
        self.settle()
        self.assertTrue(self.bar.more_button.isVisibleTo(self.bar))
        for key, button in self.bar.shortcut_buttons.items():
            if not button.isVisibleTo(self.bar):
                self.assertIsNotNone(self.bar._menu_aliases.get(key) or self.bar._overflow_actions.get(key))

    def test_focus_returns_to_enabled_control_after_expansion(self):
        self.window.resize(720, 650)
        self.settle()
        self.window.activateWindow()
        contact = self.bar.shortcut_buttons['contact']
        contact.setEnabled(False)
        self.bar.more_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self.settle()
        self.assertIs(self.app.focusWidget(), self.bar.more_button)
        self.window.resize(1480, 650)
        self.settle()
        target = self.app.focusWidget()
        self.assertTrue(target.isVisibleTo(self.bar))
        self.assertTrue(target.isEnabled())
        self.assertFalse(contact.isEnabled())
        self.assertIs(target, self.bar.more_button)
        QTest.keyClick(target, Qt.Key.Key_Space)
        self.settle()
        self.assertTrue(self.bar.more_menu.isVisible())
        self.bar.more_menu.close()

    def test_expansion_with_disabled_shortcuts_uses_window_focus(self):
        self.window.resize(720, 650)
        self.settle()
        self.window.activateWindow()
        for button in self.bar.shortcut_buttons.values():
            button.setEnabled(False)
        self.settle()
        self.assertTrue(self.bar.more_button.isEnabled())
        self.bar.more_button.setFocus(Qt.FocusReason.OtherFocusReason)
        self.assertIs(self.app.focusWidget(), self.bar.more_button)
        self.window.resize(1480, 650)
        self.settle()
        self.assertIs(self.app.focusWidget(), self.bar.more_button)
        self.assertTrue(all(not button.isEnabled() for button in self.bar.shortcut_buttons.values()))

    def test_each_visible_shortcut_remains_keyboard_operable(self):
        self.window.resize(960, 650)
        self.settle()
        self.window.activateWindow()
        with patch.object(self.window, 'open_tool') as opened:
            for key, button in self.bar.shortcut_buttons.items():
                if not button.isVisibleTo(self.bar):
                    continue
                button.setFocus(Qt.FocusReason.OtherFocusReason)
                self.settle()
                self.assertIs(self.app.focusWidget(), button)
                if key == 'chat':
                    with patch.object(self.window, '_return_to_reception_chat') as back:
                        QTest.keyClick(button, Qt.Key.Key_Space)
                        back.assert_called_once_with()
                else:
                    QTest.keyClick(button, Qt.Key.Key_Space)
                    opened.assert_called_with(key)
        self.assertTrue(self.bar.more_button.isVisibleTo(self.bar))

if __name__ == '__main__':
    unittest.main()


