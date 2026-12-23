"""Run fallback UI tests in a process whose config is confined to a temp cwd."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHILD_TESTS = r'''
import json
import unittest
from unittest.mock import patch
from PyQt6.QtWidgets import QApplication, QMessageBox
from qfluentwidgets import InfoBar
from ui.setting_ui import SettingUI, config


class FallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        config.update({
            "llm": {"api_key": "primary-test-key", "model_name": "primary-model"},
            "shipping_policy": {"origin": "test", "dispatch_hours": 24,
                                "presale_rule": "test", "carrier": "test"},
        }, save=True)
        self.widget = SettingUI()
        self.widget.llm_config_card.setConfig({"api_key": "primary-test-key", "model_name": "primary-model"})
        self.widget.shipping_policy_card.setConfig({"shipping_policy": {
            "origin": "test", "dispatch_hours": 24, "presale_rule": "test", "carrier": "test"}})
        self.card = self.widget.llm_fallback_config_card
        self.widget.resize(480, 500)
        self.widget.show()
        self.app.processEvents()

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()

    def configure(self, enabled, key, model):
        config.update({"llm": {"fallback": {"enabled": enabled, "api_key": key,
                                             "model_name": model, "api_base": ""}}}, save=True)
        self.widget.loadConfig()
        self.assertTrue(self.widget._settings_load_ok)
        self.app.processEvents()

    def save(self):
        with patch.object(config, "update", wraps=config.update) as update, \
             patch.object(self.widget.scene_prompt_config_card, "savePrompts") as scenes, \
             patch.object(QMessageBox, "warning") as warning, \
             patch.object(QMessageBox, "critical") as critical, \
             patch.object(InfoBar, "success") as success:
            self.widget.onSaveConfig()
        critical.assert_not_called()
        return update, scenes, warning, success

    def test_existing_incomplete_allows_unrelated_changes_and_warns(self):
        self.configure(True, "", "")
        self.assertFalse(self.card.fallback_warning.isHidden())
        self.widget.prompt_config_card.instructions_edit.setPlainText("unrelated")
        update, scenes, warning, success = self.save()
        update.assert_called_once()
        scenes.assert_called_once()
        warning.assert_not_called()
        saved = update.call_args.args[0]["llm"]["fallback"]
        self.assertEqual((saved["enabled"], saved["api_key"], saved["model_name"]), (True, "", ""))
        self.assertIn("兜底模型配置未完成", success.call_args.kwargs["content"])
        self.assertFalse(self.card.fallback_warning.isHidden())

    def test_missing_main_model_credentials_do_not_block_saving_other_settings(self):
        self.configure(False, "", "")
        data = json.loads(config.config_path.read_text(encoding="utf-8"))
        del data["llm"]["api_key"]
        del data["llm"]["model_name"]
        config.config_path.write_text(json.dumps(data), encoding="utf-8")
        config.reload()
        self.widget.loadConfig()
        self.assertTrue(self.widget._settings_load_ok)
        self.widget.prompt_config_card.instructions_edit.setPlainText("按商品页说明发货")

        update, _, warning, success = self.save()
        update.assert_called_once()
        warning.assert_not_called()
        self.assertIn("主模型配置未完成", success.call_args.kwargs["content"])
        saved = json.loads(config.config_path.read_text(encoding="utf-8"))
        self.assertEqual(saved["llm"], data["llm"])
        config.reload()
        self.widget.loadConfig()
        self.assertEqual(self.widget.prompt_config_card.instructions_edit.toPlainText(), "按商品页说明发货")
        self.assertEqual(self.widget.llm_config_card.api_key_edit.text(), "")
        self.assertEqual(self.widget.llm_config_card.model_name_edit.text(), "")

    def test_editing_main_model_still_requires_complete_configuration(self):
        self.configure(False, "", "")
        self.widget.llm_config_card.api_key_edit.clear()
        before = config.config_path.read_bytes()
        update, scenes, warning, success = self.save()
        update.assert_not_called()
        scenes.assert_not_called()
        success.assert_not_called()
        self.assertIn("API Key", warning.call_args.args[2])
        self.assertEqual(config.config_path.read_bytes(), before)

    def test_newly_enabled_incomplete_is_blocked_then_complete_can_save(self):
        self.configure(False, "", "")
        self.card.fallback_enabled_combo.setCurrentIndex(1)
        update, scenes, warning, success = self.save()
        update.assert_not_called()
        scenes.assert_not_called()
        success.assert_not_called()
        self.assertIn("API Key", warning.call_args.args[2])
        self.assertIn("模型名称", warning.call_args.args[2])
        self.assertTrue(self.card.fallback_api_key_edit.hasFocus())
        self.card.fallback_api_key_edit.setText("test-secret-never-display")
        update, _, warning, _ = self.save()
        update.assert_not_called()
        self.assertIn("模型名称", warning.call_args.args[2])
        self.assertNotIn("test-secret-never-display", warning.call_args.args[2])
        self.card.fallback_model_name_edit.setText("fallback-model")
        self.assertTrue(self.card.fallback_warning.isHidden())
        update, _, warning, success = self.save()
        update.assert_called_once()
        warning.assert_not_called()
        self.assertEqual(success.call_args.kwargs["content"], "配置已保存")
        self.assertEqual(update.call_args.args[0]["llm"]["fallback"]["api_base"], "")

    def test_cleared_key_requires_fix_or_disable_and_revert_restores_baseline(self):
        self.configure(True, "test-old-key", "model")
        self.card.fallback_api_key_edit.clear()
        update, _, warning, _ = self.save()
        update.assert_not_called()
        self.assertNotIn("test-old-key", warning.call_args.args[2])
        self.card.fallback_api_key_edit.setText("test-old-key")
        self.assertFalse(self.card.fallback_changed())
        self.card.fallback_api_key_edit.clear()
        self.card.fallback_enabled_combo.setCurrentIndex(0)
        update, _, warning, _ = self.save()
        update.assert_called_once()
        warning.assert_not_called()
        saved = update.call_args.args[0]["llm"]["fallback"]
        self.assertFalse(saved["enabled"])
        self.assertEqual(saved["api_key"], "")

    def test_restoring_historical_incomplete_values_is_not_a_new_change(self):
        self.configure(True, "", "")
        self.card.fallback_model_name_edit.setText("temporary")
        self.assertTrue(self.card.fallback_changed())
        self.card.fallback_model_name_edit.clear()
        self.assertFalse(self.card.fallback_changed())
        update, _, warning, _ = self.save()
        update.assert_called_once()
        warning.assert_not_called()


unittest.main(verbosity=2)
'''


class IsolatedFallbackTests(unittest.TestCase):
    def test_fallback_ui_in_isolated_working_directory(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as cwd:
            env = os.environ.copy()
            env["QT_QPA_PLATFORM"] = "offscreen"
            env["PYTHONPATH"] = str(root)
            result = subprocess.run([sys.executable, "-X", "utf8", "-c", CHILD_TESTS],
                                    cwd=cwd, env=env, capture_output=True,
                                    text=True, encoding="utf-8", timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
