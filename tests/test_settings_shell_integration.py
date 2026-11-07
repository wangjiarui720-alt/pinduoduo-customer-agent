"""Settings section rail integrated into the real shell with inert services."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QLabel, QVBoxLayout, QWidget

from ui.setting_ui import SettingUI
from tests import test_main_navigation as shell_fixture


def _fake_sidebar(_reception, parent):
    sidebar = QWidget(parent)
    sidebar.setFixedWidth(280)
    layout = QVBoxLayout(sidebar)
    layout.addWidget(QLabel("演示店铺（隔离）"))
    layout.addStretch(1)
    return sidebar


class SettingsShellIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shell_fixture.MainNavigationTests.setUpClass()
        cls.app = shell_fixture.MainNavigationTests.app

    def setUp(self):
        self.patches = [
            patch.dict(shell_fixture._FAKES, {"ui.setting_ui": ("SettingUI", SettingUI)}),
            patch.object(shell_fixture._Reception, "mount_shared_shop_sidebar", _fake_sidebar, create=True),
            patch.object(SettingUI, "loadConfig"),
            patch.object(SettingUI, "onSaveConfig"),
            patch.object(SettingUI, "onResetConfig"),
        ]
        for current in self.patches:
            current.start()
        self.fixture = shell_fixture.MainNavigationTests(
            methodName="test_native_default_and_supported_business_pages_remain_reachable")
        self.fixture.setUp()
        self.window = self.fixture.window
        self.window.switchTo(self.window.settingInterface)
        QTest.qWait(50)

    def tearDown(self):
        self.fixture.tearDown()
        for current in reversed(self.patches):
            current.stop()

    def test_one_visible_rail_and_section_selection_at_both_sizes(self):
        w, page = self.window, self.window.settingInterface
        for width, height in ((1480, 768), (960, 600)):
            w.resize(width, height)
            QTest.qWait(50)
            self.assertTrue(w._shared_shop_sidebar.isVisible())
            self.assertFalse(w.navigationInterface.isVisible())
            self.assertTrue(w._settings_shell_navigation.isVisible())
            self.assertFalse(page._settings_navigation.isVisible())
            self.assertEqual(w._settings_shell_navigation.width(), 200)
            self.assertGreaterEqual(page._settings_scroll.viewport().width(), 400)
            for index, button in enumerate(w._settings_shell_buttons):
                button.click()
                self.app.processEvents()
                self.assertEqual(page._settings_nav_group.checkedId(), index)
                self.assertTrue(button.isChecked())
                button.click()  # Clicking the current section cannot clear it.
                self.assertTrue(button.isChecked())

    def test_other_navigation_and_page_switch_preserve_settings_draft(self):
        w, page = self.window, self.window.settingInterface
        page.llm_config_card.model_name_edit.setText("未保存的模型")
        w._settings_shell_buttons[3].click()
        self.app.processEvents()
        value = page._settings_scroll.verticalScrollBar().value()
        w._settings_shell_other.click()
        self.assertIs(w.stackedWidget.currentWidget(), page)
        self.assertTrue(w.navigationInterface.isVisible())
        self.assertFalse(w._settings_shell_navigation.isVisible())
        self.assertTrue(w.settings_sections_return.isVisible())
        self.assertEqual(page._settings_scroll.verticalScrollBar().value(), value)
        self.assertEqual(page.llm_config_card.model_name_edit.text(), "未保存的模型")
        QTest.keyClick(w.settings_sections_return, Qt.Key.Key_Space)
        self.assertTrue(w._settings_shell_navigation.isVisible())
        self.assertTrue(w._settings_shell_buttons[3].hasFocus())
        self.assertTrue(w._settings_shell_buttons[3].isChecked())
        w._settings_shell_other.click()
        w.navigationInterface.widget(w.knowledge_view.objectName()).click()
        self.assertIs(w.stackedWidget.currentWidget(), w.knowledge_view)
        self.assertTrue(w.navigationInterface.isVisible())
        w.switchTo(page)
        QTest.qWait(50)
        self.assertEqual(page.llm_config_card.model_name_edit.text(), "未保存的模型")
        self.assertEqual(page._settings_scroll.verticalScrollBar().value(), value)
        self.assertTrue(w._settings_shell_navigation.isVisible())
        w._settings_shell_back.click()
        self.assertIs(w.stackedWidget.currentWidget(), w.native_reception_view)
        self.assertFalse(w._settings_shell_navigation.isVisible())

    def test_model_shortcut_reveals_original_card_and_updates_rail(self):
        w, page = self.window, self.window.settingInterface
        w._settings_shell_buttons[-1].click()
        self.app.processEvents()
        self.assertTrue(w.open_tool("model_settings"))
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 0)
        self.assertTrue(w._settings_shell_buttons[0].isChecked())
        self.assertTrue(page._settings_scroll.viewport().rect().intersects(
            page.llm_config_card.rect().translated(
                page.llm_config_card.mapTo(page._settings_scroll.viewport(),
                                           page.llm_config_card.rect().topLeft()))))

    def test_manual_content_scroll_updates_single_selected_section(self):
        w, page = self.window, self.window.settingInterface
        bar = page._settings_scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 6)
        self.assertEqual([button.isChecked() for button in w._settings_shell_buttons],
                         [False, False, False, False, False, False, True])
        previous = bar.value()
        QTest.qWait(150)
        self.assertEqual(bar.value(), previous)

    def test_section_focus_is_scrollable_in_short_rail(self):
        w = self.window
        # The real window enforces 600px minimum; stress the rail itself.
        w._settings_shell_navigation.setFixedHeight(230)
        QTest.qWait(50)
        target = w._settings_shell_buttons[-1]
        target.setFocus(Qt.FocusReason.TabFocusReason)
        self.app.processEvents()
        scroll = target._section_scroll
        rectangle = target.rect().translated(target.mapTo(scroll.viewport(), target.rect().topLeft()))
        self.assertTrue(scroll.viewport().rect().contains(rectangle))
        QTest.keyClick(target, Qt.Key.Key_Space)
        self.assertTrue(target.isChecked())
        w._settings_shell_back.click()
        self.assertIs(w.stackedWidget.currentWidget(), w.native_reception_view)


if __name__ == "__main__":
    unittest.main()
