import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication
from PyQt6.QtCore import QPoint

from config import Config
from core.auto_reply_policy import check_configured_reply_scope
from ui.auto_reply_policy_ui import AutoReplyPolicyUI


class AutoReplyPolicyUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["reply-policy-tests"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "config.json"
        self.path.write_text(json.dumps({"native_shops": {"test-shop": {"armed": False}}}), encoding="utf-8")
        self.store = Config(self.path, auto_create=False)
        self.pages = []

    def tearDown(self):
        for page in self.pages:
            page.deleteLater()
        self.app.processEvents()

    def page(self):
        page = AutoReplyPolicyUI(config_store=self.store)
        self.pages.append(page)
        return page

    def test_ui_round_trip_saves_real_independent_switches_without_arming_a_shop(self):
        page = self.page()
        self.assertIn("尚未保存", page.status.text())
        page.logistics.setChecked(False)
        page.presale.setChecked(True)
        page.goods.setChecked(False)
        with patch("ui.auto_reply_policy_ui.InfoBar.success") as success:
            self.assertTrue(page.save())
            success.assert_called_once()
        restored = self.page()
        self.assertFalse(restored.logistics.isChecked())
        self.assertTrue(restored.presale.isChecked())
        self.assertFalse(restored.goods.isChecked())
        self.assertTrue(restored.high.isChecked())
        self.assertFalse(restored.high.isEnabled())
        self.assertFalse(check_configured_reply_scope("黑色有货吗", config_store=self.store).allowed)
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertFalse(payload["native_shops"]["test-shop"]["armed"])
        self.assertIn("不会自动启用", page.status.text())

    def test_failed_writer_shows_failure_and_never_success(self):
        page = self.page()
        before = self.path.read_bytes()
        with patch("config.Config.save", return_value=False), \
                patch("ui.auto_reply_policy_ui.InfoBar.error") as error, \
                patch("ui.auto_reply_policy_ui.InfoBar.success") as success:
            self.assertFalse(page.save())
            error.assert_called_once()
            success.assert_not_called()
        self.assertIn("保存失败", page.status.text())
        self.assertEqual(self.path.read_bytes(), before)

    def test_risk_notice_explains_native_reception_without_changing_shop_state(self):
        page = self.page()
        self.assertIn("可能先回复", page.risk_note.text())
        self.assertIn("尝试生成待复核记录", page.risk_note.text())
        self.assertIn("与转人工规则同时命中", page.risk_note.text())
        self.assertTrue(page.high.isHidden())
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertFalse(payload["native_shops"]["test-shop"]["armed"])

    def test_compact_resize_scroll_preserves_unsaved_choices_and_footer(self):
        page = self.page()
        before = self.path.read_bytes()
        page.resize(320, 250)
        page.show()
        page.logistics.setChecked(False)
        self.app.processEvents()
        self.assertGreater(page.settings_scroll.verticalScrollBar().maximum(), 0)
        page.settings_scroll.ensureWidgetVisible(page.risk_note)
        self.app.processEvents()
        self.assertTrue(page.save_button.isVisible())
        self.assertLessEqual(page.save_button.mapTo(page, QPoint()).y() + page.save_button.height(), page.height())
        page.resize(800, 600)
        self.app.processEvents()
        self.assertFalse(page.logistics.isChecked())
        self.assertEqual(self.path.read_bytes(), before)

    def test_bad_json_blocks_initial_ui_and_cannot_be_overwritten_by_save(self):
        self.path.write_text("{broken", encoding="utf-8")
        page = self.page()
        self.assertFalse(page.save_button.isEnabled())
        self.assertFalse(page.logistics.isChecked())
        self.assertFalse(page.goods.isChecked())
        self.assertIn("读取失败", page.status.text())
        with patch("ui.auto_reply_policy_ui.InfoBar.error"), patch("ui.auto_reply_policy_ui.InfoBar.success") as success:
            self.assertFalse(page.save())
            success.assert_not_called()
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")
