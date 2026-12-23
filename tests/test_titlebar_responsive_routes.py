"""Offscreen resize, menu lifetime and route checks; no live services."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget

from ui.main_ui import VutideTitleBar


class TitlebarResponsiveRoutesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QWidget()
        self.parent.open_tool = Mock()
        self.bar = VutideTitleBar(self.parent)
        self.entries = [
            ('shop_manager', '店铺管理', lambda: self.parent.open_tool('shop_manager')),
            ('ai_settings', 'AI配置', lambda: self.parent.open_tool('ai_settings')),
            ('settings', '设置', lambda: self.parent.open_tool('settings'), 'settings'),
            ('help', '使用说明', lambda: self.parent.open_tool('help'), 'help'),
            ('contact', '联系我们', lambda: self.parent.open_tool('contact'), 'contact'),
        ]
        self.bar.set_menu_entries(self.entries)
        self.bar.set_tools_ready()
        self.parent.show()
        self.parent.activateWindow()
        self.resize(1280)

    def tearDown(self):
        self.bar.more_menu.close()
        self.bar.close()
        self.parent.close()
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def resize(self, width):
        self.parent.resize(width, 75)
        self.bar.resize(width, 75)
        QTest.qWait(10)

    def menu_texts(self):
        view = self.bar.more_menu.view
        return [view.item(i).text() for i in range(view.count())]

    def check_geometry(self, width):
        items = ([self.bar._brand_widget] +
                 [button for button in self.bar.shortcut_buttons.values() if not button.isHidden()] +
                 ([] if self.bar.more_button.isHidden() else [self.bar.more_button]) +
                 ([] if self.bar._user_widget.isHidden() else [self.bar._user_widget]) +
                 [self.bar.minBtn, self.bar.maxBtn, self.bar.closeBtn])
        previous = None
        for item in items:
            rect = QRect(item.mapTo(self.bar, QPoint()), item.size())
            self.assertGreaterEqual(rect.left(), 0, item.objectName())
            self.assertLess(rect.right(), width, item.objectName())
            if previous is not None:
                self.assertGreater(rect.left(), previous.right(), item.objectName())
            previous = rect

    def test_geometry_and_menu_rows_across_boundaries(self):
        for width in list(range(400, 1281, 7)) + [400, 450, 550, 580, 640, 699, 700, 720, 900, 960, 1280, 960, 400, 1280]:
            with self.subTest(width=width):
                self.resize(width)
                self.check_geometry(width)
                for control in (self.bar.minBtn, self.bar.maxBtn, self.bar.closeBtn, self.bar.more_button):
                    self.assertGreaterEqual(control.width(), 32)
                texts = self.menu_texts()
                self.assertEqual(len(texts), len(set(texts)))
                self.assertEqual(set(self.bar.more_actions), {'shop_manager', 'ai_settings', 'settings', 'help', 'contact'})
                for key in ('settings', 'help', 'contact'):
                    self.assertIn(self.bar._menu_aliases[key].text(), texts)
                self.assertEqual('ai_management' in self.bar._overflow_actions,
                                 self.bar.shortcut_buttons['ai_management'].isHidden())
        # 「返回聊天」（chat）不在菜单别名集：即便 1280 宽它也是固有溢出项
        # （五按钮 + 更多功能需 ≥1361px）；其余按钮必须全部可见、零溢出。
        self.assertEqual(set(self.bar._overflow_actions),
                         {'chat'} if self.bar.shortcut_buttons['chat'].isHidden() else set())

    def test_overflow_preserves_routes_and_enabled_state(self):
        # 2026-11-25「更多功能」按钮移除：按钮宽度不再占位，720px 下
        # ai_management 已可见；溢出收纳断言改用全收纳宽度 400。
        self.resize(400)
        for key in ('settings', 'help', 'contact'):
            self.bar._menu_aliases[key].trigger()
            self.parent.open_tool.assert_called_with(key)
        self.parent.open_tool.reset_mock()
        ai = self.bar._overflow_actions['ai_management']
        ai.trigger()
        self.parent.open_tool.assert_called_once_with('ai_management')
        self.parent.open_tool.reset_mock()
        self.bar.shortcut_buttons['ai_management'].setEnabled(False)
        self.assertFalse(ai.isEnabled())
        ai.trigger()
        self.parent.open_tool.assert_not_called()
        self.bar.shortcut_buttons['ai_management'].setEnabled(True)
        self.assertTrue(ai.isEnabled())
        self.bar.shortcut_buttons['contact'].setEnabled(False)
        self.assertFalse(self.bar._menu_aliases['contact'].isEnabled())
        self.resize(1280)
        self.assertTrue(self.bar._menu_aliases['contact'].isEnabled())
        self.assertFalse(self.bar.shortcut_buttons['contact'].isEnabled())

    def test_popup_resize_closes_and_updates_routes_in_both_directions(self):
        self.resize(1280)
        focused = self.bar.shortcut_buttons['contact']
        focused.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertTrue(focused.hasFocus())
        self.resize(400)
        self.assertTrue(focused.isHidden())
        # 2026-11-25「更多功能」按钮移除：焦点由 Qt 自动转移，不再回退。
        self.bar.more_menu.popup(QPoint(0, 0))
        QTest.qWait(30)
        self.assertTrue(self.bar.more_menu.isVisible())
        self.resize(1280)
        self.assertFalse(self.bar.more_menu.isVisible())
        focused_menu = QApplication.focusWidget()
        self.assertTrue(focused_menu is None or focused_menu.isHidden()
                        or focused_menu.isVisibleTo(self.bar))
        self.assertNotIn('AI配置（定位当前店铺）', self.menu_texts())
        # 「返回聊天」常驻按钮（f785a55）不在菜单别名里：1280 宽五个快捷
        # 按钮 + 更多功能按钮仍放不下（需 ≥1361px），chat 固有溢出并作为
        # 第 6 个菜单动作保留。菜单 = entries + 溢出动作。
        self.assertEqual(len(self.menu_texts()),
                         len(self.entries) + len(self.bar._overflow_actions))
        self.bar.more_menu.popup(QPoint(0, 0))
        QTest.qWait(30)
        self.resize(400)
        self.assertFalse(self.bar.more_menu.isVisible())
        self.assertIn('AI配置（定位当前店铺）', self.menu_texts())
        self.bar._overflow_actions['ai_management'].trigger()
        self.parent.open_tool.assert_called_once_with('ai_management')

    def test_popup_enabled_updates_and_hidden_active_section_is_announced(self):
        self.bar.set_active_section('contact')
        self.resize(720)
        self.assertIn('联系客服', self.bar.more_button.accessibleName())
        self.assertIn('联系客服', self.bar.more_button.toolTip())
        self.bar.more_menu.popup(QPoint(0, 0))
        QTest.qWait(30)
        self.bar.shortcut_buttons['contact'].setEnabled(False)
        self.assertFalse(self.bar._menu_aliases['contact'].isEnabled())
        self.bar.shortcut_buttons['contact'].setEnabled(True)
        self.assertTrue(self.bar._menu_aliases['contact'].isEnabled())
        self.bar.more_menu.close()
        self.resize(1280)
        self.assertEqual('更多功能', self.bar.more_button.accessibleName())

    def test_hidden_ai_entry_uses_real_current_shop_route(self):
        # Exercise the real MainWindow.switchTo override as well as open_tool;
        # replacing switchTo with a Mock skips the actual selection logic.
        from tests.test_main_navigation import MainNavigationTests

        fixture = MainNavigationTests('runTest')
        fixture.app = self.app
        fixture.setUp()
        try:
            window = fixture.window
            reception = window.native_reception_view
            manager = window.reception_shop_manager_view
            reception.current_session_id = 'current-shop'
            reception.management_session_id = 'old-card-target'
            self.parent.open_tool.side_effect = window.open_tool
            self.resize(400)
            self.bar._overflow_actions['ai_management'].trigger()
            manager.select_current_shop.assert_called_once_with('current-shop')
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            self.assertEqual(reception.management_session_id, '')
        finally:
            fixture.tearDown()

    def test_keyboard_can_open_visible_general_settings(self):
        self.resize(1100)
        button = self.bar.shortcut_buttons['settings']
        self.assertTrue(button.isVisible())
        button.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertTrue(button.hasFocus())
        QTest.keyClick(button, Qt.Key.Key_Space)
        self.parent.open_tool.assert_called_once_with('settings')

    def test_keyboard_can_activate_hidden_shortcut(self):
        self.resize(400)
        self.bar.more_menu.popup(QPoint(0, 0))
        QTest.qWait(30)
        view = self.bar.more_menu.view
        row = self.menu_texts().index('AI配置（定位当前店铺）')
        view.setCurrentRow(row)
        view.setFocus(Qt.FocusReason.TabFocusReason)
        self.bar.shortcut_buttons['ai_management'].setEnabled(False)
        QTest.keyClick(view, Qt.Key.Key_Return)
        self.parent.open_tool.assert_not_called()
        self.bar.shortcut_buttons['ai_management'].setEnabled(True)
        QTest.keyClick(view, Qt.Key.Key_Return)
        QTest.qWait(20)
        self.parent.open_tool.assert_called_once_with('ai_management')


if __name__ == '__main__':
    unittest.main()
