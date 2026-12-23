"""Exercise settings layout with mocked configuration and no secret data."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication
from qfluentwidgets import ScrollArea

from ui.setting_ui import SettingUI


class SettingCompactLayoutTests(unittest.TestCase):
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
        self.widget = SettingUI()
        self.widget.show()
        # 用户信息页独立保存。模型设置所在的「更多功能」页才显示全局保存栏。
        self.widget.open_settings_section("更多功能")
        self.scroll = self._page_scroll(self.widget.llm_config_card)
        self.app.processEvents()

    @staticmethod
    def _page_scroll(card):
        current = card
        while current is not None and not isinstance(current, ScrollArea):
            current = current.parentWidget()
        return current

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()
        self.reset.stop()
        self.save.stop()
        self.load.stop()

    def test_compact_sizes_keep_buttons_visible_and_wide_fields_reachable(self):
        field = self.widget.llm_config_card.api_base_edit
        field.setText("example draft")
        for width in (320, 480, 800):
            with self.subTest(width=width):
                self.widget.resize(width, 400)
                self.app.processEvents()
                self.assertEqual(self.widget.width(), width)
                self.assertEqual(field.text(), "example draft")
                for button in (self.widget.save_btn, self.widget.reset_btn):
                    self.assertTrue(button.isVisible())
                    point = button.mapTo(self.widget, button.rect().topLeft())
                    self.assertTrue(self.widget.rect().contains(point))
                    self.assertTrue(self.widget.rect().contains(point + button.rect().bottomRight()))

                self.scroll.verticalScrollBar().setValue(0)
                bar = self.scroll.horizontalScrollBar()
                bar.setValue(0)
                self.app.processEvents()
                left = field.mapTo(self.scroll.viewport(), field.rect().topLeft())
                self.assertGreaterEqual(left.x(), 0)
                self.assertLess(left.x(), self.scroll.viewport().width())
                bar.setValue(bar.maximum())
                self.app.processEvents()
                right = field.mapTo(self.scroll.viewport(), field.rect().topRight())
                self.assertLess(right.x(), self.scroll.viewport().width())
                self.assertGreaterEqual(right.x(), 0)

    def test_save_and_reset_buttons_still_dispatch(self):
        # 底部固定按钮条（OneDesk 1:1，2026-11-14）：保存并生效 →
        # onSaveConfig；取消 → 直接 loadConfig 放弃未保存修改（无
        # 确认框，非破坏性）——onResetConfig 保留但不再有按钮引用。
        self.widget.save_btn.click()
        self.widget.reset_btn.click()
        self.save_mock.assert_called_once_with(False)
        # loadConfig：__init__ 1 次 + 取消按钮 1 次
        self.assertEqual(self.load_mock.call_count, 2)

    def test_each_configuration_field_can_be_reached_by_scrolling(self):
        self.widget.resize(320, 400)
        cards_and_fields = (
            ("llm_config_card", ("api_base_edit", "api_key_edit", "model_name_edit", "timeout_edit", "save_btn")),
            ("llm_fallback_config_card", ("fallback_enabled_combo", "fallback_api_base_edit",
                                          "fallback_api_key_edit", "fallback_model_name_edit",
                                          "fallback_timeout_edit", "save_btn")),
            ("prompt_config_card", ("instructions_edit",)),
            ("scene_prompt_config_card", ("presale_edit", "insale_edit", "aftersale_edit")),
            ("business_hours_card", ("start_time_picker", "end_time_picker")),
            ("night_mode_card", ("start_time_picker", "end_time_picker")),
            ("shipping_policy_card", ("origin_edit", "dispatch_hours_edit", "presale_rule_edit", "carrier_edit")),
        )
        self.app.processEvents()
        for card_name, names in cards_and_fields:
            card = getattr(self.widget, card_name)
            scroll = self._page_scroll(card)  # 字段所属分页的独立滚动区
            index = self.widget._settings_stack.indexOf(scroll)
            self.widget.show_settings_section(index)
            self.app.processEvents()
            for name in names:
                with self.subTest(field=f"{card_name}.{name}"):
                    field = getattr(card, name)
                    self.assertTrue(field.isVisible())
                    self.widget._focus_settings_field(index, field)
                    self.app.processEvents()
                    point = field.mapTo(scroll.viewport(), field.rect().topLeft())
                    rect = field.rect().translated(point)
                    self.assertTrue(rect.intersects(scroll.viewport().rect()))


if __name__ == "__main__":
    unittest.main()
