"""Settings scope notes must not imply unsupported reception behavior."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QTime
from PyQt6.QtWidgets import QApplication
from qfluentwidgets import CaptionLabel

from ui.setting_ui import NightModeCard, ScenePromptConfigCard, ShippingPolicyCard


class SettingScopeNotesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_notes_wrap_and_fit_at_compact_widths(self):
        cases = (
            (ScenePromptConfigCard, "当前原生全店接待不读取这些文件"),
            (NightModeCard, "当前原生全店接待不读取此设置"),
            (ShippingPolicyCard, "商品页专门标注和实际订单物流优先"),
        )
        for card_type, expected in cases:
            card = card_type()
            try:
                label = next(label for label in card.findChildren(CaptionLabel)
                             if expected in label.text())
                self.assertTrue(label.wordWrap())
                for width in (320, 480, 800):
                    with self.subTest(card=card_type.__name__, width=width):
                        card.setFixedWidth(width)
                        card.adjustSize()
                        card.show()
                        self.app.processEvents()
                        self.assertGreaterEqual(label.width(), 1)
                        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                        self.assertTrue(card.rect().contains(label.mapTo(card, label.rect().topLeft())))
                        self.assertTrue(card.rect().contains(label.mapTo(card, label.rect().bottomRight())))
            finally:
                card.close()
                card.deleteLater()
                self.app.processEvents()

    def test_existing_time_and_shipping_configuration_round_trip(self):
        night = NightModeCard()
        night.setConfig({"night_mode": {"start": "22:30", "end": "07:15"}})
        self.assertEqual(night.start_time_picker.getTime(), QTime(22, 30))
        self.assertEqual(night.getConfig(), {"night_mode": {"start": "22:30", "end": "07:15"}})
        shipping = ShippingPolicyCard()
        self.assertEqual(
            [field.accessibleName() for field in (
                shipping.origin_edit, shipping.dispatch_hours_edit,
                shipping.presale_rule_edit, shipping.carrier_edit,
            )],
            ["默认发货地", "现货发出时限（小时）", "预售发货规则", "默认快递"],
        )
        policy = {"origin": "示例地", "dispatch_hours": 24,
                  "presale_rule": "以商品页为准", "carrier": "示例快递"}
        shipping.setConfig({"shipping_policy": policy})
        self.assertEqual(shipping.getConfig(), {"shipping_policy": policy})
        self.assertTrue(shipping.isComplete())

    def test_scene_prompt_save_targets_are_unchanged(self):
        card = ScenePromptConfigCard()
        with patch.object(card, "_read_prompt", return_value=None), \
             patch.object(card, "_write_prompt") as write:
            card.loadPrompts()
            card.presale_edit.setPlainText("售前示例")
            card.insale_edit.setPlainText("售中示例")
            card.aftersale_edit.setPlainText("售后示例")
            card.savePrompts()
        self.assertEqual(write.call_args_list[0].args, (card.PROMPT_FILES["presale"], "售前示例"))
        self.assertEqual(write.call_args_list[1].args, (card.PROMPT_FILES["insale"], "售中示例"))
        self.assertEqual(write.call_args_list[2].args, (card.PROMPT_FILES["aftersale"], "售后示例"))


if __name__ == "__main__":
    unittest.main()
