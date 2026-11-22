import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import copy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
from core.reception_service_profile import DEFAULT_PROFILE
from core.reception_shop_settings import DEFAULT_SETTINGS, ReceptionShopSettingsStore, ReceptionShopSettingsError
from ui.reception_shop_copy import ReceptionShopCopyDialog


class BasicCopyStoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = ReceptionShopSettingsStore(Path(self.folder.name) / "settings.json")
        self.source = ("douyin", "same-id")
        self.targets = [("pinduoduo", "same-id"), ("douyin", "other-id")]
        self.profile = {**copy.deepcopy(DEFAULT_PROFILE), "origins": ["广东仓"], "insurance": False}
        self.source_settings = self.store.save(*self.source, {**DEFAULT_SETTINGS, "reply_style": "耐心说明", "service_profile": self.profile})
        self.original = {}
        for scope in self.targets:
            self.original[scope] = self.store.save(*scope, {
                **DEFAULT_SETTINGS, "instructions": "本店指令", "knowledge_context": "本店商品知识",
                "reply_prefix": "您好，", "knowledge_source": {"internal_shop_id": 5, "channel_name": scope[0], "official_shop_id": scope[1]},
                "service_profile": {**DEFAULT_PROFILE, "origins": ["浙江仓"], "insurance": True},
            })

    def test_atomic_batch_copies_only_six_step_configuration(self):
        with patch.object(self.store, "_write", wraps=self.store._write) as write:
            result = self.store.copy_basic_configuration(*self.source, self.targets,
                expected_source=self.source_settings, expected_targets=self.original)
        self.assertEqual(write.call_count, 1)
        for target in self.targets:
            self.assertEqual(result[target]["service_profile"], self.profile)
            self.assertEqual(result[target]["reply_style"], "耐心说明")
            for key in ("instructions", "knowledge_context", "reply_prefix", "knowledge_source"):
                self.assertEqual(result[target][key], self.original[target][key])
        self.assertEqual(self.store.get(*self.source), self.source_settings)

    def test_stale_target_or_source_prevents_entire_batch(self):
        original_bytes = self.store.path.read_bytes()
        wrong = dict(self.original)
        wrong[self.targets[-1]] = {}
        with self.assertRaises(ReceptionShopSettingsError):
            self.store.copy_basic_configuration(*self.source, self.targets, expected_targets=wrong)
        with self.assertRaises(ReceptionShopSettingsError):
            self.store.copy_basic_configuration(*self.source, self.targets, expected_source={})
        self.assertEqual(self.store.path.read_bytes(), original_bytes)

    def test_invalid_targets_and_disk_failure_never_leave_partial_copy(self):
        original_bytes = self.store.path.read_bytes()
        for targets in ([], [self.source], self.targets + [self.targets[0]], [self.targets[0], ("douyin", "")]):
            with self.subTest(targets=targets), self.assertRaises(ReceptionShopSettingsError):
                self.store.copy_basic_configuration(*self.source, targets)
        with patch.object(self.store, "_write", side_effect=ReceptionShopSettingsError("disk")):
            with self.assertRaises(ReceptionShopSettingsError):
                self.store.copy_basic_configuration(*self.source, self.targets)
        self.assertEqual(self.store.path.read_bytes(), original_bytes)


class BasicCopyDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.commit = Mock(return_value=True)
        self.dialog = ReceptionShopCopyDialog("来源店", [
            {"scope": ("douyin", "a"), "label": "抖音 · 同名店"},
            {"scope": ("pinduoduo", "a"), "label": "拼多多 · 同名店", "blocked": True},
            {"scope": ("douyin", "b"), "label": "抖音 · 第二店"},
        ], self.commit)
        self.addCleanup(self.dialog.deleteLater)

    def test_default_empty_and_cancel_do_not_call_copy(self):
        self.assertFalse(self.dialog.confirm.isEnabled())
        self.assertFalse(self.dialog.copy())
        self.dialog._select_all(True)
        self.dialog.reject()
        self.commit.assert_not_called()

    def test_select_all_skips_drafts_and_only_copies_selected_scopes_once(self):
        self.assertIn("0 / 2", self.dialog.status.text())
        self.dialog.select_all.click()
        self.assertEqual(self.dialog.selected_scopes(), [("douyin", "a"), ("douyin", "b")])
        self.assertIn("2 / 2", self.dialog.status.text())
        self.assertIn("1 家暂不可选", self.dialog.status.text())
        self.dialog.targets.item(2).setCheckState(Qt.CheckState.Unchecked)
        self.assertIn("1 / 2", self.dialog.status.text())
        self.assertTrue(self.dialog.copy())
        self.commit.assert_called_once_with([("douyin", "a")])
        self.assertFalse(self.dialog.copy())

    def test_failed_copy_keeps_selection_and_can_retry(self):
        self.commit.return_value = False
        self.dialog._select_all(True)
        self.assertFalse(self.dialog.copy())
        self.assertEqual(len(self.dialog.selected_scopes()), 2)
        self.assertTrue(self.dialog.confirm.isEnabled())
        self.assertIn("未完成复制", self.dialog.status.text())
