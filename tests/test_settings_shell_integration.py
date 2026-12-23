"""Settings section rail integrated into the real shell with inert services."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt, QTime, pyqtSignal
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QLabel, QPushButton, QScrollArea, QVBoxLayout, QWidget

from ui.setting_ui import SettingUI
from ui.auto_reply_policy_ui import AutoReplyPolicyUI
from tests import test_main_navigation as shell_fixture


def _fake_sidebar(_reception, parent):
    sidebar = QWidget(parent)
    sidebar.setFixedWidth(280)
    layout = QVBoxLayout(sidebar)
    layout.addWidget(QLabel("演示店铺（隔离）"))
    layout.addStretch(1)
    return sidebar


class _PacingView(QWidget):
    global_settings_requested = pyqtSignal(str)

    def __init__(self, parent=None, *, reception_host=None):
        super().__init__(parent)
        self.setObjectName("回复节奏")
        page = QWidget()
        buttons = QVBoxLayout(page)
        self.global_pacing_button = QPushButton("AI设置", page)
        self.global_fallback_button = QPushButton("全局兜底设置", page)
        for button in (self.global_pacing_button, self.global_fallback_button):
            button.clicked.connect(lambda _checked, current=button: self.global_settings_requested.emit(current.text()))
            buttons.addWidget(button)
        self.settings_scroll = QScrollArea(self)
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setWidget(page)
        QVBoxLayout(self).addWidget(self.settings_scroll)


class SettingsShellIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        shell_fixture.MainNavigationTests.setUpClass()
        cls.app = shell_fixture.MainNavigationTests.app

    def setUp(self):
        self.patches = [
            patch.dict(shell_fixture._FAKES, {
                "ui.setting_ui": ("SettingUI", SettingUI),
                "ui.reception_pacing_ui": ("ReceptionPacingUI", _PacingView),
                "ui.auto_reply_policy_ui": ("AutoReplyPolicyUI", AutoReplyPolicyUI),
            }),
            patch("ui.auto_reply_policy_ui.load_auto_reply_policy", return_value={
                "configured": True, "logistics": True, "presale": True, "goods": True,
            }),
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

    def test_compact_settings_keeps_section_draft_and_keyboard_focus_across_resize(self):
        window, page = self.window, self.window.settingInterface
        width_threshold = window._MIN_AI_RAIL_WIDTH
        window.resize(width_threshold + 80, 600)
        QTest.qWait(50)
        index = page._section_index("更多功能")
        button = window._settings_shell_buttons[index]
        button.click()
        button.setFocus()
        draft = page.llm_config_card.model_name_edit
        draft.setText("未保存的模型")
        wide_viewport = page._settings_scroll.viewport().width()

        window.resize(width_threshold - 20, 600)
        QTest.qWait(50)
        selector = window._compact_settings_selector
        self.assertTrue(selector.isVisible())
        self.assertTrue(selector.hasFocus())
        self.assertFalse(window._settings_shell_navigation.isVisible())
        self.assertFalse(window._compact_ai_navigation.isVisible())
        self.assertGreater(page._settings_scroll.viewport().width(), wide_viewport)
        self.assertEqual(selector.currentIndex(), index)
        QTest.keyClick(selector, Qt.Key.Key_Home)
        for current, (name, _card) in enumerate(page._settings_sections):
            with self.subTest(section=name):
                self.assertEqual(selector.currentText(), name)
                self.assertEqual(page._settings_stack.currentIndex(), current)
                if current + 1 < selector.count():
                    QTest.keyClick(selector, Qt.Key.Key_Down)
        self.assertEqual(draft.text(), "未保存的模型")
        page.onSaveConfig.assert_not_called()

        window.resize(width_threshold + 80, 600)
        QTest.qWait(50)
        last_button = window._settings_shell_buttons[-1]
        self.assertFalse(selector.isVisible())
        self.assertTrue(last_button.isChecked())
        self.assertTrue(last_button.hasFocus())

    def test_narrow_settings_footer_is_visible_immediately_after_opening(self):
        window, page = self.window, self.window.settingInterface
        window.resize(780, 600)
        window.switchTo(window.native_reception_view)
        self.assertTrue(window.open_tool("settings"))
        self.assertTrue(page.open_settings_section("AI设置"))
        self.app.processEvents()
        for button in (page.save_btn, page.reset_btn):
            self.assertTrue(button.isVisible())
            bounds = button.rect().translated(button.mapTo(window, button.rect().topLeft()))
            self.assertTrue(window.rect().contains(bounds), bounds)

    def test_settings_always_has_one_visible_chat_return_and_keeps_reception_context(self):
        window, page = self.window, self.window.settingInterface
        reception = window.native_reception_view
        reception.current_session_id = "shop-A"
        reception.current_conversation_id = "conversation-A"
        page.llm_config_card.model_name_edit.setText("未保存的模型")
        title_chat = window.titleBar.shortcut_buttons["chat"]

        window.resize(880, 600)
        QTest.qWait(50)
        self.assertTrue(window._settings_shell_back.isVisible())
        self.assertFalse(window._compact_settings_back.isVisible())
        self.assertFalse(title_chat.isVisible())

        window._settings_shell_back.setFocus()
        window.resize(780, 600)
        QTest.qWait(50)
        self.assertFalse(window._settings_shell_back.isVisible())
        self.assertTrue(window._compact_settings_back.hasFocus())
        self.assertFalse(title_chat.isVisible())
        window.resize(880, 600)
        QTest.qWait(50)
        self.assertTrue(window._settings_shell_back.hasFocus())

        window._settings_shell_other.click()
        self.assertFalse(window._settings_shell_back.isVisible())
        self.assertFalse(window._compact_settings_selector.isVisible())
        self.assertTrue(window._compact_settings_back.isVisible())
        self.assertFalse(title_chat.isVisible())
        window._compact_settings_back.click()
        self.assertIs(window.stackedWidget.currentWidget(), reception)
        self.assertEqual(reception.current_session_id, "shop-A")
        self.assertEqual(reception.current_conversation_id, "conversation-A")
        self.assertEqual(page.llm_config_card.model_name_edit.text(), "未保存的模型")
        reception.pause_native_auto.assert_not_called()

    def test_one_visible_rail_and_section_selection_at_both_sizes(self):
        w, page = self.window, self.window.settingInterface
        draft = page.llm_config_card.model_name_edit
        draft.setText("未保存的模型")
        page.onSaveConfig.reset_mock()
        page.loadConfig.reset_mock()
        self.assertTrue(page._settings_footer.isHidden())
        for width, height in ((1480, 768), (960, 600), (880, 600)):
            w.resize(width, height)
            QTest.qWait(50)
            self.assertEqual(w.width(), width)
            self.assertTrue(w._shared_shop_sidebar.isVisible())
            self.assertFalse(w.navigationInterface.isVisible())
            self.assertTrue(w._settings_shell_navigation.isVisible())
            self.assertFalse(page._settings_navigation.isVisible())
            self.assertEqual(w._settings_shell_navigation.width(), 200)
            self.assertGreaterEqual(page._settings_scroll.viewport().width(), min(400, width - 512))
            for index, button in enumerate(w._settings_shell_buttons):
                scroll = button._section_scroll
                scroll.ensureWidgetVisible(button)
                self.app.processEvents()
                bounds = button.rect().translated(button.mapTo(scroll.viewport(), button.rect().topLeft()))
                self.assertTrue(scroll.viewport().rect().contains(bounds))
                QTest.mouseClick(button, Qt.MouseButton.LeftButton)
                self.app.processEvents()
                self.assertEqual(page._settings_stack.currentIndex(), index)
                section_name = page._settings_sections[index][0]
                self.assertEqual(page._settings_stack.accessibleName(),
                                 f"通用设置，当前分区：{section_name}")
                self.assertEqual(page._settings_nav_group.checkedId(), index)
                self.assertTrue(button.isChecked())
                diagnostics = index == page._section_index("网络诊断")
                standalone = index in (page._section_index("用户信息设置"),
                                       page._section_index("AI算力购买"), page._section_index("我的订单"))
                self.assertEqual(page._settings_footer.isHidden(), diagnostics or standalone)
                if diagnostics:
                    card = page.network_diagnostics_card
                    self.assertTrue(card._probe_btn.isVisible())
                    self.assertTrue(card.reception_status_button.isVisible())
                    self.assertTrue(card.shop_attention_button.isVisible())
                    self.assertTrue(card.receipt_ledger_button.isVisible())
                    viewport = page._settings_scroll.viewport()
                    for action in (card._probe_btn, card.reception_status_button,
                                   card.shop_attention_button, card.receipt_ledger_button):
                        left = action.mapTo(viewport, action.rect().topLeft()).x()
                        self.assertGreaterEqual(left, 0)
                        self.assertLessEqual(left + action.width(), viewport.width())
                button.click()  # Clicking the current section cannot clear it.
                self.assertTrue(button.isChecked())
                self.assertEqual(draft.text(), "未保存的模型")
        page.onSaveConfig.assert_not_called()
        page.loadConfig.assert_not_called()

    def test_message_settings_use_reception_store_list_and_keep_unsaved_mute(self):
        page = self.window.settingInterface
        registry = self.window.native_reception_view.registry
        self.assertIs(page.network_diagnostics_card._registry, registry)
        registry.list_sessions = lambda: [
            {"platform": "douyin", "shop_id": "501", "display_name": "示例店铺", "identity_verified": True}
        ]
        self.window._settings_shell_buttons[1].click()
        QTest.qWait(20)
        card = page.cross_shop_notice_card
        self.assertTrue(card.isVisible())
        card.set_saved_status({
            "notifications": {"sound_enabled": True},
            "cross_shop_notice": {"mode": "off"},
        })
        self.assertIn("开关开启", card.saved_status.text())
        self.assertIn("不提醒", card.saved_status.text())
        check = card._store_rows["501"][2]
        check.click()
        self.window._settings_shell_buttons[2].click()
        self.window._settings_shell_buttons[1].click()
        QTest.qWait(20)
        self.assertIs(check, card._store_rows["501"][2])
        self.assertTrue(check.isChecked())
        self.assertEqual(card.getConfig()["notifications"]["muted_shops"], ["501"])
        self.assertIn("不提醒", card.saved_status.text())

    def test_human_followups_shortcut_preserves_settings_section_and_draft(self):
        window, page = self.window, self.window.settingInterface
        window.resize(880, 600)
        reception = window.native_reception_view
        section = page._section_index("AI设置")
        window._settings_shell_buttons[section].click()
        card = page.handoff_notify_card
        card.voice_switch.setChecked(True)
        scroll = page._page_scrolls[section]
        scroll.ensureWidgetVisible(card.open_followups_btn)
        self.app.processEvents()
        self.assertEqual(window.width(), 880)
        button = card.open_followups_btn
        viewport = scroll.viewport()
        bounds = button.rect().translated(button.mapTo(viewport, button.rect().topLeft()))
        self.assertTrue(viewport.rect().contains(bounds))
        position = scroll.verticalScrollBar().value()
        with patch.object(window, "native_reception_view", None):
            card.open_followups_btn.click()
        self.assertIs(window.stackedWidget.currentWidget(), page)
        self.assertIn("暂不可用", card.followups_navigation_feedback.text())
        self.assertTrue(card.voice_switch.isChecked())

        with patch.object(reception, "show_human_followups", create=True, return_value=True) as open_queue:
            button.setFocus()
            QTest.keyClick(button, Qt.Key.Key_Space)
            self.assertIs(window.stackedWidget.currentWidget(), reception)
            open_queue.assert_called_once_with()
            self.assertEqual(window._page_return_button.text(), "返回通用设置")
            window._page_return_button.click()
            self.app.processEvents()
            self.assertIs(window.stackedWidget.currentWidget(), page)
            self.assertTrue(window._settings_shell_buttons[section].isChecked())
            self.assertTrue(card.voice_switch.isChecked())
            self.assertTrue(card.followups_navigation_feedback.isHidden())
            self.assertEqual(scroll.verticalScrollBar().value(), position)
            self.assertIs(page.focusWidget(), button)

    def test_order_remark_shortcut_returns_to_settings_without_losing_draft(self):
        window, page = self.window, self.window.settingInterface
        window.resize(880, 600)
        section = page._section_index("AI设置")
        window._settings_shell_buttons[section].click()
        card = page.handoff_notify_card
        card.note_switch.setChecked(True)
        scroll = page._page_scrolls[section]
        scroll.ensureWidgetVisible(card.open_remark_btn)
        self.app.processEvents()
        self.assertEqual(window.width(), 880)
        button = card.open_remark_btn
        viewport = scroll.viewport()
        bounds = button.rect().translated(button.mapTo(viewport, button.rect().topLeft()))
        self.assertTrue(viewport.rect().contains(bounds))
        workspace = window.learning_workspace_view

        with patch.object(window, "learning_workspace_view", None):
            card.open_remark_btn.click()
        self.assertIs(window.stackedWidget.currentWidget(), page)
        self.assertIn("暂不可用", card.remark_navigation_feedback.text())
        self.assertTrue(card.note_switch.isChecked())

        with patch.object(workspace, "open_remark_suggestions", create=True) as open_remark:
            button.setFocus()
            QTest.keyClick(button, Qt.Key.Key_Space)
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            open_remark.assert_called_once_with()
            self.assertEqual(window._page_return_button.text(), "返回通用设置")
            window._page_return_button.click()

        self.app.processEvents()
        self.assertIs(window.stackedWidget.currentWidget(), page)
        self.assertTrue(window._settings_shell_buttons[section].isChecked())
        self.assertTrue(card.note_switch.isChecked())
        self.assertTrue(card.remark_navigation_feedback.isHidden())
        self.assertTrue(button.hasFocus())
        bounds = button.rect().translated(button.mapTo(viewport, button.rect().topLeft()))
        self.assertTrue(viewport.rect().contains(bounds))

    def test_network_attention_returns_to_diagnostics_and_keeps_results(self):
        window, page = self.window, self.window.settingInterface
        window.resize(880, 600)
        section = page._section_index("网络诊断")
        window._settings_shell_buttons[section].click()
        self.assertTrue(page._settings_footer.isHidden())
        card = page.network_diagnostics_card
        card._result_label.setText("本次站点检测结果")
        scroll = page._page_scrolls[section]
        scroll.ensureWidgetVisible(card.shop_attention_button)
        self.app.processEvents()
        self.assertEqual(window.width(), 880)
        manager = window.reception_shop_manager_view

        with patch.object(window, "reception_shop_manager_view", None):
            card.shop_attention_button.click()
        self.assertIs(window.stackedWidget.currentWidget(), page)
        self.assertIn("暂不可用", card.shop_attention_feedback.text())
        self.assertEqual(card._result_label.text(), "本次站点检测结果")

        with patch.object(manager, "show_reception_attention", create=True) as show_attention:
            card.shop_attention_button.setFocus()
            QTest.keyClick(card.shop_attention_button, Qt.Key.Key_Space)
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            show_attention.assert_called_once_with()
            window._page_return_button.click()

        self.app.processEvents()
        self.assertIs(window.stackedWidget.currentWidget(), page)
        self.assertTrue(window._settings_shell_buttons[section].isChecked())
        button = card.shop_attention_button
        viewport = scroll.viewport()
        self.assertTrue(button.hasFocus())
        bounds = button.rect().translated(button.mapTo(viewport, button.rect().topLeft()))
        self.assertTrue(viewport.rect().contains(bounds))
        self.assertEqual(card._result_label.text(), "本次站点检测结果")
        self.assertTrue(page._settings_footer.isHidden())
        self.assertTrue(card.shop_attention_feedback.isHidden())
        window._settings_shell_buttons[page._section_index("AI设置")].click()
        self.assertFalse(page._settings_footer.isHidden())

    def test_network_login_shortcut_returns_focus_and_uses_login_scope(self):
        window, page = self.window, self.window.settingInterface
        window.resize(880, 600)
        page.open_settings_section("网络诊断")
        card = page.network_diagnostics_card
        card._result_label.setText("本次站点检测结果")
        button = card.login_attention_button
        self.assertTrue(button.isVisible())
        manager = window.reception_shop_manager_view
        with patch.object(manager, "show_reception_attention", create=True) as show:
            button.click()
            self.assertIs(window.stackedWidget.currentWidget(), manager)
            show.assert_called_once_with(login_only=True)
            window._page_return_button.click()
        self.assertIs(window.stackedWidget.currentWidget(), page)
        self.assertTrue(button.hasFocus())
        self.assertEqual(card._result_label.text(), "本次站点检测结果")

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
        w.switchTo(w.knowledge_view)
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
        model_section = page._section_index("更多功能")
        self.assertEqual(page._settings_nav_group.checkedId(), model_section)
        self.assertTrue(w._settings_shell_buttons[model_section].isChecked())
        self.assertTrue(page.llm_config_card.isVisible())
        self.assertTrue(page._settings_scroll.isAncestorOf(page.llm_config_card))
        self.assertTrue(page.llm_config_card.model_name_edit.hasFocus())
        self.assertTrue(page._settings_scroll.viewport().rect().intersects(
            page.llm_config_card.rect().translated(
                page.llm_config_card.mapTo(page._settings_scroll.viewport(),
                                           page.llm_config_card.rect().topLeft()))))

    def test_network_diagnostics_opens_only_pinduoduo_unverified_receipts(self):
        window, page = self.window, self.window.settingInterface
        window.resize(880, 600)
        workspace = window.learning_workspace_view
        page._show_settings_section(page._section_index("网络诊断"))
        button = page.network_diagnostics_card.receipt_ledger_button
        self.assertTrue(button.isVisible())
        with patch.object(workspace, "show_reconciliation_history", return_value=True, create=True) as show:
            button.click()
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            scope = show.call_args.args[0]
            self.assertEqual((scope.platform, scope.shop, scope.start, scope.end), ("pinduoduo", None, None, None))
            self.assertEqual(show.call_args.kwargs["kind"], "unverified")
            self.assertTrue(window._return_to_origin())
            self.assertIs(window.stackedWidget.currentWidget(), page)
            self.assertTrue(button.hasFocus())
        with patch.object(workspace, "show_reconciliation_history", return_value=False, create=True):
            button.click()
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            self.assertIn("无法打开", window._page_return_status.text())
            window._page_return_button.click()
            self.assertIs(window.stackedWidget.currentWidget(), page)
            self.assertTrue(button.hasFocus())

    def test_network_diagnostics_opens_only_douyin_unverified_receipts(self):
        window, page = self.window, self.window.settingInterface
        window.resize(880, 600)
        workspace = window.learning_workspace_view
        page._show_settings_section(page._section_index("网络诊断"))
        button = page.network_diagnostics_card.douyin_receipt_ledger_button
        self.assertTrue(button.isVisible())
        with patch.object(workspace, "show_reconciliation_history", return_value=True, create=True) as show:
            button.click()
            self.assertIs(window.stackedWidget.currentWidget(), workspace)
            scope = show.call_args.args[0]
            self.assertEqual((scope.platform, scope.shop, scope.start, scope.end), ("douyin", None, None, None))
            self.assertEqual(show.call_args.kwargs["kind"], "unverified")
            self.assertTrue(window._return_to_origin())
            self.assertTrue(button.hasFocus())

    def test_model_diagnostics_round_trip_retains_both_unsaved_drafts(self):
        window, page = self.window, self.window.settingInterface
        primary_key = page.llm_config_card.api_key_edit
        fallback_key = page.llm_fallback_config_card.fallback_api_key_edit
        self.assertEqual(primary_key.accessibleName(), "主模型 API Key")
        self.assertEqual(fallback_key.accessibleName(), "兜底模型 API Key")
        self.assertEqual(page.llm_config_card.saved_test_btn.accessibleName(), "查看已保存主模型测试")
        self.assertEqual(page.llm_fallback_config_card.saved_test_btn.accessibleName(), "查看已保存兜底模型测试")
        self.assertFalse(primary_key.isPasswordVisible())
        self.assertFalse(fallback_key.isPasswordVisible())
        window.resize(880, 600)
        self.app.processEvents()
        self.assertEqual(window.width(), 880)
        diagnostics = page.saved_model_diagnostics_card
        for fallback, card, name, test, settings in (
            (False, page.llm_config_card, page.llm_config_card.model_name_edit,
             diagnostics.primary_check, diagnostics.primary_settings),
            (True, page.llm_fallback_config_card, page.llm_fallback_config_card.fallback_model_name_edit,
             diagnostics.fallback_check, diagnostics.fallback_settings),
        ):
            with self.subTest(fallback=fallback), patch.object(test, "refresh_status"):
                diagnostics.settings_requested.emit(fallback)
                name.setText(f"unsaved-{fallback}")
                test.test_button.setEnabled(False)
                card.saved_test_btn.click()
                self.assertEqual(page._settings_stack.currentIndex(), page._section_index("网络诊断"))
                self.assertTrue(settings.hasFocus())
                self.assertTrue(diagnostics.return_to_quality_button.isHidden())
                settings.click()
                self.app.processEvents()
                self.assertTrue(name.hasFocus())
                viewport = page._settings_scroll.viewport()
                bounds = name.rect().translated(name.mapTo(viewport, name.rect().topLeft()))
                self.assertTrue(viewport.rect().contains(bounds))
                self.assertEqual(name.text(), f"unsaved-{fallback}")
        self.assertEqual(page.llm_config_card.model_name_edit.text(), "unsaved-False")

    def test_legacy_night_settings_locate_active_pacing_without_saving(self):
        window, page = self.window, self.window.settingInterface
        window.resize(780, 600)
        self.assertTrue(page.open_settings_section("更多功能"))
        night = page.night_mode_card
        night.start_time_picker.setTime(QTime(22, 30))
        QTest.qWait(50)
        self.assertLess(night.scope_note.mapTo(night, night.scope_note.rect().topLeft()).y(),
                        night.start_time_picker.mapTo(night, night.start_time_picker.rect().topLeft()).y())
        page._settings_scroll.ensureWidgetVisible(night.human_coop_button, 0, 0)
        QTest.mouseClick(night.human_coop_button, Qt.MouseButton.LeftButton)
        target = page.human_coop_card.shop_pacing_button
        self.assertEqual(window._compact_settings_selector.currentText(), "AI设置")
        self.assertTrue(target.hasFocus())
        viewport = page._settings_scroll.viewport()
        card = page.human_coop_card
        self.assertTrue(viewport.rect().contains(card.mapTo(viewport, card.rect().topLeft())))
        QTest.keyClick(target, Qt.Key.Key_Space)
        self.assertIs(window.stackedWidget.currentWidget(), window.reception_pacing_view)
        window._page_return_button.click()
        self.assertIs(window.stackedWidget.currentWidget(), page)
        self.assertTrue(target.hasFocus())
        self.assertTrue(viewport.rect().contains(card.mapTo(viewport, card.rect().topLeft())))
        self.assertEqual(night.start_time_picker.getTime(), QTime(22, 30))
        page.onSaveConfig.assert_not_called()

    def test_pacing_links_reveal_the_corresponding_saved_settings_field(self):
        w, page = self.window, self.window.settingInterface
        pacing = w.reception_pacing_view
        page.reply_time_card.normal_edit.setText("5")
        for button, field in ((pacing.global_pacing_button, page.reply_time_card.first_edit),
                              (pacing.global_fallback_button, page.global_fallback_card.delay_edit)):
            section = button.text()
            with self.subTest(section=section):
                w.switchTo(pacing)
                self.assertIs(w.stackedWidget.currentWidget(), pacing)
                self.app.processEvents()
                w.resize(880, 600)
                self.app.processEvents()
                self.assertEqual(w.width(), 880)
                QTest.keyClick(button, Qt.Key.Key_Space)
                self.app.processEvents()
                self.assertEqual(w.width(), 880)
                index = page._section_index(section)
                self.assertIs(w.stackedWidget.currentWidget(), page)
                self.assertEqual(w.stackedWidget.accessibleDescription(), "")
                self.assertEqual(page._settings_stack.accessibleName(), f"通用设置，当前分区：{section}")
                self.assertEqual(page._settings_nav_group.checkedId(), index)
                self.assertTrue(w._settings_shell_buttons[index].isChecked())
                self.assertTrue(field.hasFocus())
                viewport = page._settings_scroll.viewport()
                bounds = field.rect().translated(field.mapTo(viewport, field.rect().topLeft()))
                self.assertTrue(viewport.rect().contains(bounds))
                self.assertEqual(page.reply_time_card.normal_edit.text(), "5")
                self.assertEqual(w._page_return_button.text(), "返回回复节奏")
                QTest.keyClick(w._page_return_button, Qt.Key.Key_Space)
                self.assertIs(w.stackedWidget.currentWidget(), pacing)
                self.assertEqual(w.stackedWidget.accessibleDescription(), "AI 配置，当前页面：回复节奏")
                self.assertFalse(w._page_return_bar.isVisible())
                self.assertTrue(button.hasFocus())

        pacing.global_pacing_button.click()
        self.app.processEvents()
        self.assertIs(w.stackedWidget.currentWidget(), page)
        QTest.keyClick(page.human_coop_card.shop_pacing_button, Qt.Key.Key_Space)
        self.assertIs(w.stackedWidget.currentWidget(), pacing)
        self.assertEqual(w._page_return_button.text(), "返回全局回复节奏")
        QTest.keyClick(w._page_return_button, Qt.Key.Key_Space)
        self.assertIs(w.stackedWidget.currentWidget(), page)
        self.assertTrue(page.human_coop_card.shop_pacing_button.hasFocus())
        self.assertEqual(page.reply_time_card.normal_edit.text(), "5")

    def test_reply_scope_keyword_link_preserves_draft_and_focus(self):
        w, settings = self.window, self.window.settingInterface
        scope = w.auto_reply_policy_view
        self.assertTrue(w.open_tool("scope"))
        self.app.processEvents()
        w.resize(880, 600)
        self.app.processEvents()
        self.assertEqual(w.width(), 880)
        scope.goods.setChecked(False)
        QTest.keyClick(scope.keyword_settings_button, Qt.Key.Key_Space)
        self.app.processEvents()
        self.assertIs(w.stackedWidget.currentWidget(), settings)
        editor = settings.keyword_handoff_card.add_edit
        self.assertTrue(editor.hasFocus())
        viewport = settings._settings_scroll.viewport()
        bounds = editor.rect().translated(editor.mapTo(viewport, editor.rect().topLeft()))
        self.assertTrue(viewport.rect().contains(bounds))
        QTest.keyClick(w._page_return_button, Qt.Key.Key_Space)
        self.assertIs(w.stackedWidget.currentWidget(), scope)
        self.assertFalse(scope.goods.isChecked())
        self.assertTrue(scope.save_button.isEnabled())
        self.assertTrue(scope.keyword_settings_button.hasFocus())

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
        self.assertEqual(page._settings_nav_group.checkedId(), page._section_index("更多功能"))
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
        first = w._settings_shell_buttons[0]
        QTest.keyClick(target, Qt.Key.Key_Home)
        self.assertTrue(first.hasFocus())
        self.assertTrue(first.isChecked())
        self.assertEqual(w.settingInterface._settings_stack.currentIndex(), 0)
        QTest.keyClick(first, Qt.Key.Key_End)
        self.assertTrue(target.hasFocus())
        self.assertTrue(target.isChecked())
        self.assertEqual(w.settingInterface._settings_stack.currentIndex(), len(w._settings_shell_buttons) - 1)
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
