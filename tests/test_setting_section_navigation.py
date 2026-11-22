"""Settings section navigation uses existing editors, without business writes."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt, QTime
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

from ui.setting_ui import SettingUI, _other_widget_fingerprints
REAL_SAVE = SettingUI.onSaveConfig


class SettingSectionNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.load = patch.object(SettingUI, "loadConfig")
        self.save = patch.object(SettingUI, "onSaveConfig")
        self.reset = patch.object(SettingUI, "onResetConfig")
        self.load_mock = self.load.start()
        self.save_mock = self.save.start()
        self.reset_mock = self.reset.start()
        self.page = SettingUI()
        snapshot = patch("ui.setting_ui._read_verified_config_file", return_value=("fixture", {}))
        snapshot.start()
        self.addCleanup(snapshot.stop)
        # These tests exercise field-level validation after a verified load.
        self.page._settings_load_ok = True
        self.page._settings_disk_digest = "fixture"
        self.page._settings_other_fingerprints = _other_widget_fingerprints(
            self.page.prompt_config_card, self.page.shipping_policy_card,
            self.page.business_hours_card, self.page.night_mode_card)
        self.page.resize(1050, 700)
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        self.reset.stop()
        self.save.stop()
        self.load.stop()

    def test_navigation_reuses_cards_and_preserves_drafts_and_read_warning(self):
        page = self.page
        cards = tuple(card for _name, card in page._settings_sections)
        page.llm_config_card.api_base_edit.setText("https://example.invalid/draft")
        page.scene_prompt_config_card.presale_edit.setPlainText("未保存的场景草稿")
        page.scene_prompt_config_card.read_warning.setText("模拟读取失败")
        page.scene_prompt_config_card.read_warning.show()
        page._settings_nav_buttons[4].click()  # AI设置（锚定自动回复标识卡）
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 4)
        first_card = page.auto_reply_mark_card
        self.assertTrue(first_card.rect().translated(
            first_card.mapTo(page._settings_scroll.viewport(),
                             first_card.rect().topLeft())
        ).intersects(page._settings_scroll.viewport().rect()))
        self.assertEqual(cards, tuple(card for _name, card in page._settings_sections))
        self.assertEqual(page.llm_config_card.api_base_edit.text(), "https://example.invalid/draft")
        self.assertEqual(page.scene_prompt_config_card.presale_edit.toPlainText(), "未保存的场景草稿")
        self.assertEqual(page.scene_prompt_config_card.read_warning.text(), "模拟读取失败")
        self.save_mock.assert_not_called()
        self.reset_mock.assert_not_called()
        self.load_mock.assert_called_once_with()

    def test_manual_scroll_updates_highlight_without_later_reposition(self):
        # 多页面结构（2026-11-14）：分区 = 独立页面；切页即选中，页内
        # 滚动不再改变选中分区，也没有后续重定位回调。
        page = self.page
        page._settings_nav_buttons[4].click()
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 4)
        self.assertEqual(page._settings_stack.currentIndex(), 4)
        scroll = page._settings_scroll  # AI设置 独立页滚动区
        self.assertTrue(scroll.isAncestorOf(page.scene_prompt_config_card))
        bar = scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 4)
        value = bar.value()
        QTest.qWait(150)
        self.assertEqual(bar.value(), value)

    def test_manual_scroll_to_bottom_selects_last_section(self):
        # 原滚动到底自动选中末分区语义已由「点击末分区切换整页」替代；
        # 保留窗口尺寸循环与窄布局下导航按钮完整可见的契约。
        page = self.page
        for height in (400, 1000):
            page.resize(1050, height)
            self.app.processEvents()
            page._settings_nav_buttons[-1].click()
            self.app.processEvents()
            self.assertEqual(page._settings_nav_group.checkedId(),
                             len(page._settings_sections) - 1)
            self.assertEqual(page._settings_stack.currentIndex(),
                             len(page._settings_sections) - 1)

        page.resize(320, 700)
        page.llm_config_card.model_name_edit.setFocus()
        self.app.processEvents()
        page._settings_nav_buttons[-1].click()
        self.app.processEvents()
        selected = page._settings_nav_buttons[-1]
        top_left = selected.mapTo(page._settings_navigation.viewport(), selected.rect().topLeft())
        self.assertTrue(page._settings_navigation.viewport().rect().contains(top_left))
        self.assertTrue(page._settings_navigation.viewport().rect().contains(top_left + selected.rect().bottomRight()))

    def test_narrow_keyboard_navigation_and_wide_restoration(self):
        page = self.page
        card = page.my_orders_card
        page.llm_config_card.model_name_edit.setText("draft model")
        for width in (320, 480, 1050, 320):
            page.resize(width, 500)
            self.app.processEvents()
            button = page._settings_nav_buttons[-1]
            button.setFocus()
            self.app.processEvents()
            self.assertTrue(button.hasFocus())
            top_left = button.mapTo(page._settings_navigation.viewport(), button.rect().topLeft())
            self.assertTrue(page._settings_navigation.viewport().rect().contains(top_left))
            self.assertTrue(page._settings_navigation.viewport().rect().contains(top_left + button.rect().bottomRight()))
            QTest.keyClick(button, Qt.Key.Key_Space)
            self.app.processEvents()
            self.assertEqual(page._settings_nav_group.checkedId(),
                             len(page._settings_sections) - 1)
            # 多页面结构：Space 激活 = 切到末分区整页（滚动值断言随锚点
            # 语义移除，改为当前页索引）。
            self.assertEqual(page._settings_stack.currentIndex(),
                             len(page._settings_sections) - 1)
            self.assertIs(page._settings_sections[-1][1], card)
            self.assertEqual(page.llm_config_card.model_name_edit.text(), "draft model")

    def test_save_validation_scrolls_to_scene_and_fallback_without_writes(self):
        page = self.page
        scroll = page._settings_scroll
        page.llm_config_card.setConfig({"api_key": "test", "model_name": "test"})
        page.scene_prompt_config_card._failed_scenes.add("insale")
        page.scene_prompt_config_card._refresh_read_warning()
        scene = page.scene_prompt_config_card
        for width in (1050, 320):
            page.resize(width, 700)
            self.app.processEvents()
            scroll.verticalScrollBar().setValue(0)
            with patch.object(scene, "validatePrompts", return_value=False), \
                    patch.object(scene, "savePrompts") as save_prompts, \
                    patch("ui.setting_ui.config.update") as update, \
                    patch.object(QMessageBox, "warning"):
                REAL_SAVE(page)
            update.assert_not_called()
            save_prompts.assert_not_called()
            # 多页面结构：校验聚焦 = 切到 AI设置 独立页 + 页内定位字段。
            self.assertEqual(page._settings_stack.currentIndex(), 4)
            page_scroll = page._settings_scroll  # 当前页（AI设置）
            retry = scene.retry_read_btn
            self.app.processEvents()
            retry_rect = retry.rect().translated(retry.mapTo(page_scroll.viewport(), retry.rect().topLeft()))
            self.assertTrue(page_scroll.viewport().rect().contains(retry_rect))
            self.assertTrue(retry.hasFocus())
            self.assertEqual(page._settings_nav_group.checkedId(), 4)  # AI设置

        fallback = page.llm_fallback_config_card
        fallback.setConfig({"fallback": {"enabled": False, "api_key": "", "model_name": ""}})
        fallback.fallback_enabled_combo.setCurrentIndex(1)
        with patch.object(page.scene_prompt_config_card, "validatePrompts", return_value=True), \
                patch.object(page.scene_prompt_config_card, "savePrompts") as save_prompts, \
                patch("ui.setting_ui.config.update") as update, \
                patch.object(QMessageBox, "warning"):
            REAL_SAVE(page)
        update.assert_not_called()
        save_prompts.assert_not_called()
        field = fallback.fallback_api_key_edit
        fallback_scroll = page._settings_scroll  # 聚焦后已切到 全局兜底设置 页
        self.assertEqual(page._settings_stack.currentIndex(), 5)
        point = field.mapTo(fallback_scroll.viewport(), field.rect().topLeft())
        self.assertTrue(field.rect().translated(point).intersects(fallback_scroll.viewport().rect()))
        self.assertTrue(field.hasFocus())

    def test_save_validation_focuses_existing_invalid_field_without_writes(self):
        page = self.page
        scene = page.scene_prompt_config_card
        draft = "保留未保存草稿"
        page.prompt_config_card.instructions_edit.setPlainText(draft)
        for which in ("api_key", "model", "origin", "hours", "presale", "carrier", "business", "night"):
            with self.subTest(which=which):
                page.llm_config_card.setConfig({"api_key": "test", "model_name": "test"})
                page.llm_fallback_config_card.setConfig({"fallback": {"enabled": False}})
                page.shipping_policy_card.setConfig({"shipping_policy": {"origin": "test", "dispatch_hours": 24,
                                                                                "presale_rule": "test", "carrier": "test"}})
                page.business_hours_card.start_time_picker.setTime(QTime(8, 0))
                page.business_hours_card.end_time_picker.setTime(QTime(23, 0))
                page.night_mode_card.start_time_picker.setTime(QTime(23, 0))
                page.night_mode_card.end_time_picker.setTime(QTime(8, 0))
                if which == "api_key":
                    field, expected = page.llm_config_card.api_key_edit, 4  # AI设置
                    field.clear()
                elif which == "model":
                    field, expected = page.llm_config_card.model_name_edit, 4
                    field.clear()
                elif which in ("origin", "hours", "presale", "carrier"):
                    field = getattr(page.shipping_policy_card, {"origin": "origin_edit", "hours": "dispatch_hours_edit",
                                    "presale": "presale_rule_edit", "carrier": "carrier_edit"}[which])
                    expected = 3  # 通用设置
                    field.clear()
                elif which == "business":
                    field, expected = page.business_hours_card.start_time_picker, 3
                    page.business_hours_card.end_time_picker.setTime(QTime(8, 0))
                else:
                    field, expected = page.night_mode_card.start_time_picker, 1  # 消息提醒
                    page.night_mode_card.end_time_picker.setTime(QTime(23, 0))
                page._settings_scroll.verticalScrollBar().setValue(0)
                with patch.object(scene, "validatePrompts", return_value=True), \
                        patch.object(scene, "savePrompts") as save_prompts, \
                        patch("ui.setting_ui.config.update") as update, \
                        patch.object(QMessageBox, "warning") as warning:
                    REAL_SAVE(page)
                self.app.processEvents()
                update.assert_not_called()
                save_prompts.assert_not_called()
                warning.assert_called_once()
                self.assertEqual(page._settings_nav_group.checkedId(), expected)
                point = field.mapTo(page._settings_scroll.viewport(), field.rect().topLeft())
                self.assertTrue(field.rect().translated(point).intersects(page._settings_scroll.viewport().rect()))
                self.assertEqual(page.prompt_config_card.instructions_edit.toPlainText(), draft)
                if which not in ("business", "night"):
                    self.assertTrue(field.hasFocus())


if __name__ == "__main__":
    unittest.main()
