"""Settings section navigation uses existing editors, without business writes."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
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
            self.page.prompt_config_card)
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

    def test_navigation_reuses_cards_and_preserves_drafts(self):
        page = self.page
        cards = tuple(card for _name, card in page._settings_sections)
        page.llm_config_card.api_base_edit.setText("https://example.invalid/draft")
        page.prompt_config_card.instructions_edit.setPlainText("未保存的提示词草稿")
        page._settings_nav_buttons[2].click()  # AI设置（锚定 LLM 配置卡）
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 2)
        self.assertEqual(page._settings_stack.currentIndex(), 2)
        first_card = page.llm_config_card
        self.assertTrue(first_card.rect().translated(
            first_card.mapTo(page._settings_scroll.viewport(),
                             first_card.rect().topLeft())
        ).intersects(page._settings_scroll.viewport().rect()))
        self.assertEqual(cards, tuple(card for _name, card in page._settings_sections))
        self.assertEqual(page.llm_config_card.api_base_edit.text(), "https://example.invalid/draft")
        self.assertEqual(page.prompt_config_card.instructions_edit.toPlainText(), "未保存的提示词草稿")
        self.save_mock.assert_not_called()
        self.reset_mock.assert_not_called()
        self.load_mock.assert_called_once_with()

    def test_manual_scroll_updates_highlight_without_later_reposition(self):
        # 多页面结构（2026-11-14）：分区 = 独立页面；切页即选中，页内
        # 滚动不再改变选中分区，也没有后续重定位回调。
        page = self.page
        page._settings_nav_buttons[2].click()
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 2)
        self.assertEqual(page._settings_stack.currentIndex(), 2)
        scroll = page._settings_scroll  # AI设置 独立页滚动区
        self.assertTrue(scroll.isAncestorOf(page.prompt_config_card))
        bar = scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self.app.processEvents()
        self.assertEqual(page._settings_nav_group.checkedId(), 2)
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

    def test_save_validation_focuses_fallback_field_without_writes(self):
        page = self.page
        page.llm_config_card.setConfig({"api_key": "test", "model_name": "test"})
        draft = "保留未保存草稿"
        page.prompt_config_card.instructions_edit.setPlainText(draft)
        fallback = page.llm_fallback_config_card
        fallback.setConfig({"fallback": {"enabled": False, "api_key": "", "model_name": ""}})
        fallback.fallback_enabled_combo.setCurrentIndex(1)
        page._settings_scroll.verticalScrollBar().setValue(0)
        with patch("ui.setting_ui.config.update") as update, \
                patch.object(QMessageBox, "warning"):
            REAL_SAVE(page)
        update.assert_not_called()
        field = fallback.fallback_api_key_edit
        fallback_scroll = page._settings_scroll  # 聚焦后已切到 全局兜底设置 页
        self.assertEqual(page._settings_stack.currentIndex(), 3)
        point = field.mapTo(fallback_scroll.viewport(), field.rect().topLeft())
        self.assertTrue(field.rect().translated(point).intersects(fallback_scroll.viewport().rect()))
        self.assertTrue(field.hasFocus())
        self.assertEqual(page.prompt_config_card.instructions_edit.toPlainText(), draft)

    def test_save_validation_focuses_existing_invalid_field_without_writes(self):
        page = self.page
        draft = "保留未保存草稿"
        page.prompt_config_card.instructions_edit.setPlainText(draft)
        for which in ("api_key", "model"):
            with self.subTest(which=which):
                page.llm_config_card.setConfig({"api_key": "test", "model_name": "test"})
                page.llm_fallback_config_card.setConfig({"fallback": {"enabled": False}})
                if which == "api_key":
                    field, expected = page.llm_config_card.api_key_edit, 2  # AI设置
                    field.clear()
                else:
                    field, expected = page.llm_config_card.model_name_edit, 2
                    field.clear()
                page._settings_scroll.verticalScrollBar().setValue(0)
                with patch("ui.setting_ui.config.update") as update, \
                        patch.object(QMessageBox, "warning") as warning:
                    REAL_SAVE(page)
                self.app.processEvents()
                update.assert_not_called()
                warning.assert_called_once()
                self.assertEqual(page._settings_nav_group.checkedId(), expected)
                point = field.mapTo(page._settings_scroll.viewport(), field.rect().topLeft())
                self.assertTrue(field.rect().translated(point).intersects(page._settings_scroll.viewport().rect()))
                self.assertEqual(page.prompt_config_card.instructions_edit.toPlainText(), draft)
                self.assertTrue(field.hasFocus())


if __name__ == "__main__":
    unittest.main()
