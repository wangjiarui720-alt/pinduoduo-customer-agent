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
        # 2026-11-17 侧栏按页面区分（用户要求）：settings 页不再显示全
        # 导航面板（navigationInterface 仅 AI 配置系页面显示），「其他功
        # 能」的 override 语义由 return 按钮承担——保留草稿且 rail 隐藏。
        self.assertFalse(w.navigationInterface.isVisible())
        self.assertFalse(w._settings_shell_navigation.isVisible())
        self.assertTrue(page.settings_sections_return.isVisible())
        self.assertEqual(page._settings_scroll.verticalScrollBar().value(), value)
        self.assertEqual(page.llm_config_card.model_name_edit.text(), "未保存的模型")
        QTest.keyClick(page.settings_sections_return, Qt.Key.Key_Space)
        self.assertTrue(w._settings_shell_navigation.isVisible())
        self.assertTrue(w._settings_shell_buttons[3].hasFocus())
        self.assertTrue(w._settings_shell_buttons[3].isChecked())
        w._settings_shell_other.click()
        # override 态下 navigationInterface 在 settings 页不可见（入口走
        # more_menu/顶栏），改经 switchTo 切说明书页验证草稿保留链。
        w.switchTo(w.knowledge_view)
        self.assertIs(w.stackedWidget.currentWidget(), w.knowledge_view)
        self.assertFalse(w.navigationInterface.isVisible())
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
        self.assertEqual(page._settings_nav_group.checkedId(), 4)  # AI设置（模型配置卡所在组）
        self.assertTrue(w._settings_shell_buttons[4].isChecked())  # AI设置
        self.assertTrue(page._settings_scroll.viewport().rect().intersects(
            page.llm_config_card.rect().translated(
                page.llm_config_card.mapTo(page._settings_scroll.viewport(),
                                           page.llm_config_card.rect().topLeft()))))

    def test_header_settings_reentry_restores_rail_and_preserves_draft(self):
        w, page = self.window, self.window.settingInterface
        page.llm_config_card.model_name_edit.setText("未保存的模型")
        w._settings_shell_buttons[3].click()
        self.app.processEvents()
        offset = page._settings_scroll.verticalScrollBar().value()
        selected = page._settings_nav_group.checkedId()
        w._settings_shell_other.click()
        w.titleBar.shortcut_buttons["settings"].click()
        self.app.processEvents()
        self.assertIs(w.stackedWidget.currentWidget(), page)
        self.assertTrue(w._settings_shell_navigation.isVisible())
        self.assertFalse(w.navigationInterface.isVisible())
        self.assertEqual(page._settings_nav_group.checkedId(), selected)
        self.assertEqual(page._settings_scroll.verticalScrollBar().value(), offset)
        self.assertEqual(page.llm_config_card.model_name_edit.text(), "未保存的模型")

    def test_model_reentry_restores_rail_and_reveals_model(self):
        w, page = self.window, self.window.settingInterface
        page.llm_config_card.model_name_edit.setText("未保存的模型")
        w._settings_shell_buttons[-1].click()
        w._settings_shell_other.click()
        self.assertTrue(w.open_tool("model_settings"))
        self.app.processEvents()
        self.assertTrue(w._settings_shell_navigation.isVisible())
        self.assertEqual(page._settings_nav_group.checkedId(), 4)  # AI设置
        self.assertEqual(page.llm_config_card.model_name_edit.text(), "未保存的模型")

    def test_newer_navigation_keeps_override_and_scroll_on_stale_reentry(self):
        w, page = self.window, self.window.settingInterface
        page.llm_config_card.model_name_edit.setText("未保存的模型")
        w._settings_shell_buttons[-1].click()
        w._settings_shell_other.click()
        switch = w.switchTo
        nested = {"offset": None}

        def reenter(target):
            switch(target)
            switch(w.knowledge_view)
            switch(page)
            page._settings_scroll.verticalScrollBar().setValue(
                page._settings_scroll.verticalScrollBar().maximum())
            w._settings_shell_other.click()
            nested["offset"] = page._settings_scroll.verticalScrollBar().value()

        with patch.object(w, "switchTo", side_effect=reenter):
            self.assertTrue(w.open_tool("model_settings"))
        self.assertIs(w.stackedWidget.currentWidget(), page)
        # override 语义由 return 按钮承担（见 test_other_navigation…）
        self.assertFalse(w.navigationInterface.isVisible())
        self.assertFalse(w._settings_shell_navigation.isVisible())
        self.assertEqual(page._settings_scroll.verticalScrollBar().value(), nested["offset"])
        self.assertEqual(page.llm_config_card.model_name_edit.text(), "未保存的模型")

    def test_newer_same_page_rail_intent_is_not_overwritten(self):
        w, page = self.window, self.window.settingInterface
        for final_sections in (False, True):
            with self.subTest(final_sections=final_sections):
                w._show_settings_shell_navigation(True)
                w._settings_shell_buttons[-1].click()
                w._settings_shell_other.click()
                offset = page._settings_scroll.verticalScrollBar().value()
                original_sync = w._sync_shell_navigation
                entered = False

                def reenter_sync(*args):
                    nonlocal entered
                    original_sync(*args)
                    if not entered and not w._settings_shell_override:
                        entered = True
                        w._show_settings_shell_navigation(False)
                        if final_sections:
                            w._show_settings_shell_navigation(True)

                with patch.object(w, "_sync_shell_navigation", side_effect=reenter_sync):
                    self.assertTrue(w.open_tool("model_settings"))
                self.assertTrue(entered)
                self.assertEqual(w._settings_shell_navigation.isVisible(), final_sections)
                # navigationInterface 与 override 解耦（仅 AI 配置系页面
                # 显示）；override 残留态由 return 按钮可见性表达。
                self.assertEqual(page.settings_sections_return.isVisible(),
                                 not final_sections)
                self.assertEqual(page._settings_scroll.verticalScrollBar().value(), offset)

    def test_section_restore_does_not_steal_focus_after_page_round_trip(self):
        w, page = self.window, self.window.settingInterface
        w._settings_shell_other.click()
        original_sync = w._sync_shell_navigation
        entered = False

        def reenter_sync(*args):
            nonlocal entered
            original_sync(*args)
            if not entered:
                entered = True
                w.switchTo(w.knowledge_view)
                w.switchTo(page)
                page.llm_config_card.model_name_edit.setFocus(Qt.FocusReason.OtherFocusReason)

        with patch.object(w, "_sync_shell_navigation", side_effect=reenter_sync), \
                patch.object(w._settings_shell_buttons[0], "setFocus", wraps=w._settings_shell_buttons[0].setFocus) as focus:
            w._show_settings_shell_navigation(True)
        self.assertTrue(entered)
        focus.assert_not_called()
        self.assertIs(w.stackedWidget.currentWidget(), page)

    def test_closing_during_restore_does_not_scroll_model(self):
        w, page = self.window, self.window.settingInterface
        w._settings_shell_buttons[-1].click()
        w._settings_shell_other.click()
        offset = page._settings_scroll.verticalScrollBar().value()
        restore = w._show_settings_shell_navigation

        def close_during_restore(show):
            restore(show)
            w._closing = True

        try:
            with patch.object(w, "_show_settings_shell_navigation", side_effect=close_during_restore):
                self.assertTrue(w.open_tool("model_settings"))
            self.assertEqual(page._settings_scroll.verticalScrollBar().value(), offset)
        finally:
            w._closing = False

    def test_restoring_settings_rail_does_not_change_current_shop_or_reception(self):
        w, page = self.window, self.window.settingInterface
        reception = w.native_reception_view
        reception.current_session_id = "shop-A"
        page.llm_config_card.model_name_edit.setText("未保存的模型")
        w._settings_shell_other.click()
        original_sync = w._sync_shell_navigation

        def shop_changes(*args):
            original_sync(*args)
            reception.current_session_id = "shop-B"

        with patch.object(w, "_sync_shell_navigation", side_effect=shop_changes):
            self.assertTrue(w.open_tool("settings"))
        self.assertEqual(reception.current_session_id, "shop-B")
        self.assertEqual(page.llm_config_card.model_name_edit.text(), "未保存的模型")
        reception.pause_native_auto.assert_not_called()
        reception.pause_native_scope.assert_not_called()

    def test_manual_content_scroll_updates_single_selected_section(self):
        w, page = self.window, self.window.settingInterface
        # 多页面结构（2026-11-14）：分区 = 独立页面，滚动同步语义已由
        # 「点击末分区切换整页」替代；保留 shell 按钮选中契约与页内
        # 滚动位置不被后续重定位回调改写。
        page._settings_nav_buttons[-1].click()
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(),
                         len(page._settings_sections) - 1)
        self.assertEqual(page._settings_stack.currentIndex(),
                         len(page._settings_sections) - 1)
        bar = page._settings_scroll.verticalScrollBar()
        # 顶栏 shell 按钮数量随导航页增长（学习工作台/会员面板等），
        # 断言"仅当前项选中"而不写死数量。
        self.assertEqual([button.isChecked() for button in w._settings_shell_buttons],
                         [False] * (len(w._settings_shell_buttons) - 1) + [True])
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


def setUpModule():
    # 合成状态机套件与真实凭据/网络/真实 config 解耦：会员配额与营业时间门禁
    # 一律放行（先例：test_native_auto_reply 2026-11-09，网络故障下 fail-closed
    # 门禁把 prepare 全部 CANCELLED 成 quota_exhausted，与被测行为无关）。
    from unittest.mock import patch
    from core.reception_auto_reply import ReceptionAutoReply

    def _allow(*_args, **_kwargs):
        return None

    for _gate in ("_quota_block_reason", "_business_hours_block_reason"):
        _p = patch.object(ReceptionAutoReply, _gate, staticmethod(_allow))
        _p.start()
        unittest.addModuleCleanup(_p.stop)
