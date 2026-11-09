"""Business-hours UI communicates its actual scope without changing settings."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication, QEvent, QTime
from PyQt6.QtWidgets import QApplication

from ui.setting_ui import BusinessHoursCard, SettingUI


class BusinessHoursScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def tearDown(self):
        if hasattr(self, "widget"):
            self.widget.close()
            self.widget.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.app.processEvents()

    def test_scope_note_wraps_and_time_values_roundtrip(self):
        self.widget = BusinessHoursCard()
        self.widget.show()
        note = self.widget.scope_note
        for width in (320, 480, 800):
            self.widget.resize(width, 250)
            self.app.processEvents()
            self.assertTrue(note.wordWrap())
            self.assertEqual(note.toolTip(), note.text())
            self.assertEqual(note.accessibleName(), note.text())
            self.assertIn("营业时间外新买家消息不自动生成与发送", note.text())
            self.assertIn("关闭时不限制时间", note.text())
            self.assertGreaterEqual(note.height(), note.heightForWidth(note.width()))
        for start, end in (("08:30", "22:15"), ("23:00", "08:00")):
            with self.subTest(start=start, end=end):
                self.widget.setConfig({"business_hours": {"start": start, "end": end, "enforce": True}})
                data = self.widget.getConfig()
                self.assertEqual(data["business_hours"], {"start": start, "end": end, "enforce": True})
                self.assertEqual(data["businessHours"], data["business_hours"])
        # enforce 缺省按关闭处理（f8556db 门禁默认 false）
        self.widget.setConfig({"business_hours": {"start": "08:00", "end": "20:00"}})
        self.assertFalse(self.widget.getConfig()["business_hours"]["enforce"])

    def test_save_roundtrip_and_cross_midnight_validation_unchanged(self):
        with patch.object(SettingUI, "loadConfig"):
            self.widget = SettingUI()
        card = self.widget.business_hours_card
        card.start_time_picker.setTime(QTime(8, 30))
        card.end_time_picker.setTime(QTime(22, 15))
        with patch.object(self.widget.llm_config_card, "getConfig", return_value={
                "api_key": "test-placeholder", "model_name": "test-model"}), \
             patch.object(self.widget.prompt_config_card, "getConfig", return_value={"instructions": []}), \
             patch.object(self.widget.shipping_policy_card, "isComplete", return_value=True), \
             patch.object(self.widget.shipping_policy_card, "getConfig", return_value={"shipping_policy": {}}), \
             patch.object(self.widget.scene_prompt_config_card, "savePrompts") as save_prompts, \
             patch("ui.setting_ui.config.get", return_value=""), \
             patch("ui.setting_ui.config.update") as update, \
             patch("ui.setting_ui.InfoBar.success"), \
             patch("ui.setting_ui.QMessageBox.warning") as warning, \
             patch("ui.setting_ui.QMessageBox.critical") as critical:
            self.widget.onSaveConfig()
            critical.assert_not_called()
            self.assertEqual(update.call_count, 1)
            saved = update.call_args.args[0]
            self.assertEqual(saved["business_hours"], {"start": "08:30", "end": "22:15", "enforce": False})
            self.assertTrue(update.call_args.kwargs["save"])
            save_prompts.assert_called_once_with()

            update.reset_mock()
            save_prompts.reset_mock()
            card.start_time_picker.setTime(QTime(23, 0))
            card.end_time_picker.setTime(QTime(8, 0))
            self.widget.onSaveConfig()
            critical.assert_not_called()
            update.assert_not_called()
            save_prompts.assert_not_called()
            self.assertEqual(warning.call_args.args[1], "时间设置错误")


if __name__ == "__main__":
    unittest.main()
