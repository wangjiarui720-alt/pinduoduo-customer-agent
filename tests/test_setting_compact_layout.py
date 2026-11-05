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
        self.scroll = self.widget.findChild(ScrollArea)
        self.app.processEvents()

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
        self.widget.save_btn.click()
        self.widget.reset_btn.click()
        self.save_mock.assert_called_once_with(False)
        self.reset_mock.assert_called_once_with(False)
        self.load_mock.assert_called_once_with()

    def test_each_configuration_field_can_be_reached_by_scrolling(self):
        self.widget.resize(320, 400)
        cards_and_fields = (
            ("llm_config_card", ("api_base_edit", "api_key_edit", "model_name_edit")),
            ("llm_fallback_config_card", ("timeout_edit", "fallback_enabled_combo", "fallback_api_base_edit",
                                          "fallback_api_key_edit", "fallback_model_name_edit", "fallback_timeout_edit")),
            ("prompt_config_card", ("instructions_edit",)),
            ("scene_prompt_config_card", ("presale_edit", "insale_edit", "aftersale_edit")),
            ("business_hours_card", ("start_time_picker", "end_time_picker")),
            ("night_mode_card", ("start_time_picker", "end_time_picker")),
            ("shipping_policy_card", ("origin_edit", "dispatch_hours_edit", "presale_rule_edit", "carrier_edit")),
        )
        self.app.processEvents()
        for card_name, names in cards_and_fields:
            card = getattr(self.widget, card_name)
            for name in names:
                with self.subTest(field=f"{card_name}.{name}"):
                    field = getattr(card, name)
                    self.scroll.ensureWidgetVisible(field, 0, 0)
                    self.app.processEvents()
                    point = field.mapTo(self.scroll.viewport(), field.rect().topLeft())
                    rect = field.rect().translated(point)
                    self.assertTrue(rect.intersects(self.scroll.viewport().rect()))


if __name__ == "__main__":
    unittest.main()
