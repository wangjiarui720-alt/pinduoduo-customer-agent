"""Explicit references to the original knowledge database; no live DB access."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import copy
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_shop_settings import ReceptionShopSettingsStore
from ui.reception_shop_settings import ReceptionShopSettingsUI


class SharedKnowledgeUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["shared-knowledge-ui-test"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a, self.b = self.registry.create("douyin", "target A"), self.registry.create("pinduoduo", "target B")
        for record, shop in ((self.a, "official-A"), (self.b, "official-B")):
            self.registry.bind_verified_identity(record["session_id"], {"success": True,
                "platform": record["platform"], "shop_id": shop, "user_id": "official-operator"})
        self.host = SimpleNamespace(registry=self.registry, current_session_id=self.a["session_id"],
            _disposed=False, _host_lock_failed=False, auto_controller=Mock())
        self.rows = [{"internal_id": 11, "platform": "pinduoduo", "shop_id": "source-1", "display_name": "existing source A"},
                     {"internal_id": 22, "platform": "pinduoduo", "shop_id": "source-2", "display_name": "existing source B"}]
        self.loader = Mock(side_effect=lambda: copy.deepcopy(self.rows))
        self.store = ReceptionShopSettingsStore(Path(self.folder.name) / "settings.json")
        self.ui = ReceptionShopSettingsUI(self.host, store=self.store, knowledge_source_loader=self.loader)
        self.registry_before = self.registry.path.read_bytes()

    def tearDown(self):
        self.ui.deleteLater()
        self.app.processEvents()

    @staticmethod
    def ref(index):
        return {"internal_shop_id": 11 if index == 1 else 22, "channel_name": "pinduoduo",
                "official_shop_id": f"source-{index}"}

    def select(self, platform, shop):
        self.ui.shop_combo.setCurrentIndex(self.ui._scope_index(self.ui.shop_combo, (platform, shop)))

    def test_opening_lists_original_sources_without_choosing_copying_or_arming(self):
        self.assertEqual(self.ui.knowledge_source_combo.count(), 3)
        self.assertIsNone(self.ui.knowledge_source_combo.currentData())
        self.assertFalse(self.store.path.exists())
        self.host.auto_controller.set_enabled.assert_not_called()
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)

    def test_same_named_sources_show_distinct_official_shop_ids(self):
        for row in self.rows:
            row["display_name"] = "same display name"
        self.ui.refresh_knowledge_sources()
        labels = [self.ui.knowledge_source_combo.itemText(i) for i in (1, 2)]
        self.assertNotEqual(*labels)
        for index, label in enumerate(labels, 1):
            self.assertIn(f"source-{index}", label)
        self.assertIsNone(self.ui.knowledge_source_combo.currentData())

    def test_source_selection_changed_during_refresh_is_preserved(self):
        self.ui.knowledge_source_combo.setCurrentIndex(1)
        def read():
            self.ui.knowledge_source_combo.setCurrentIndex(2)
            return copy.deepcopy(self.rows)
        self.loader.side_effect = read
        self.ui.refresh_knowledge_sources()
        self.assertEqual(self.ui.knowledge_source_combo.currentData(), self.ref(2))
        self.assertFalse(self.store.path.exists())

    def test_newer_source_refresh_is_not_overwritten_by_older_result(self):
        entered = []
        def read():
            snapshot = copy.deepcopy(self.rows)
            if not entered:
                entered.append(True)
                self.rows.append({'internal_id': 33, 'platform': 'douyin',
                                  'shop_id': 'source-3', 'display_name': 'new source'})
                self.ui.refresh_knowledge_sources()
            return snapshot
        self.loader.side_effect = read
        self.ui.refresh_knowledge_sources()
        self.assertIn({'internal_shop_id': 33, 'channel_name': 'douyin', 'official_shop_id': 'source-3'},
                      self.ui._knowledge_sources)
        self.assertFalse(self.store.path.exists())

    def test_old_source_read_error_does_not_override_newer_success(self):
        entered = []
        def read():
            if not entered:
                entered.append(True)
                self.ui.refresh_knowledge_sources()
                raise RuntimeError('older source read failed')
            return copy.deepcopy(self.rows)
        self.loader.side_effect = read
        self.ui.refresh_knowledge_sources()
        self.assertFalse(self.ui._knowledge_sources_failed)
        self.assertEqual(len(self.ui._knowledge_sources), 2)
        self.assertFalse(self.store.path.exists())

    def test_explicit_source_is_a_reference_scoped_to_target_and_survives_switching(self):
        self.ui.knowledge_source_combo.setCurrentIndex(1)
        self.ui.instructions_edit.setPlainText("A preference")
        self.assertTrue(self.ui.save_settings())
        self.assertEqual(self.store.get("douyin", "official-A")["knowledge_source"], self.ref(1))
        self.assertEqual(self.store.get("douyin", "official-A")["knowledge_context"], "")
        self.select("pinduoduo", "official-B")
        self.assertIsNone(self.ui.knowledge_source_combo.currentData())
        self.ui.knowledge_source_combo.setCurrentIndex(2)
        self.assertTrue(self.ui.save_settings())
        self.select("douyin", "official-A")
        self.assertEqual(self.ui.knowledge_source_combo.currentData(), self.ref(1))
        self.assertEqual(self.store.get("pinduoduo", "official-B")["knowledge_source"], self.ref(2))
        self.assertEqual(self.registry.path.read_bytes(), self.registry_before)
        self.host.auto_controller.set_enabled.assert_not_called()

    def test_clearing_reference_is_explicit_and_keeps_preferences(self):
        self.ui.knowledge_source_combo.setCurrentIndex(1)
        self.ui.prefix_edit.setText("您好，")
        self.assertTrue(self.ui.save_settings())
        self.ui.knowledge_source_combo.setCurrentIndex(0)
        self.assertTrue(self.ui.save_settings())
        saved = self.store.get("douyin", "official-A")
        self.assertIsNone(saved.get("knowledge_source"))
        self.assertEqual(saved["reply_prefix"], "您好，")

    def test_missing_source_keeps_saved_reference_and_cannot_silently_choose_another(self):
        self.ui.knowledge_source_combo.setCurrentIndex(1)
        self.assertTrue(self.ui.save_settings())
        before = self.store.path.read_bytes()
        self.rows = self.rows[1:]
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.knowledge_source_combo.currentData(), self.ref(1))
        self.assertFalse(self.ui.save_settings())
        self.assertEqual(self.store.path.read_bytes(), before)
        self.ui.knowledge_source_combo.setCurrentIndex(0)
        self.assertTrue(self.ui.save_settings())

    def test_failed_database_read_preserves_reference_and_draft_without_leaking_error(self):
        self.ui.knowledge_source_combo.setCurrentIndex(1)
        self.assertTrue(self.ui.save_settings())
        before = self.store.path.read_bytes()
        self.ui.instructions_edit.setPlainText("unsaved local draft")
        self.loader.side_effect = RuntimeError("PRIVATE_BODY_TOKEN")
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.instructions_edit.toPlainText(), "unsaved local draft")
        self.assertEqual(self.ui.knowledge_source_combo.currentData(), self.ref(1))
        self.assertFalse(self.ui.save_settings())
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertNotIn("PRIVATE_BODY_TOKEN", self.ui.knowledge_source_note.text())
        self.ui.knowledge_source_combo.setCurrentIndex(0)
        self.assertTrue(self.ui.save_settings())

    def test_copying_preferences_does_not_copy_source_binding(self):
        self.select("pinduoduo", "official-B")
        self.ui.knowledge_source_combo.setCurrentIndex(2)
        self.assertTrue(self.ui.save_settings())
        self.select("douyin", "official-A")
        self.ui.knowledge_source_combo.setCurrentIndex(1)
        self.ui.instructions_edit.setPlainText("A preference")
        self.assertTrue(self.ui.save_settings())
        self.ui.target_combo.setCurrentIndex(self.ui._scope_index(self.ui.target_combo, ("pinduoduo", "official-B")))
        self.assertTrue(self.ui.copy_preferences())
        saved = self.store.get("pinduoduo", "official-B")
        self.assertEqual(saved["instructions"], "A preference")
        self.assertEqual(saved["knowledge_source"], self.ref(2))


if __name__ == "__main__":
    unittest.main()
