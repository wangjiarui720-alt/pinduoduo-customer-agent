import copy
import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from core.reception_shop_settings import (DEFAULT_SETTINGS, ReceptionShopSettingsError,
                                          ReceptionShopSettingsStore)


def settings(**changes):
    return {**DEFAULT_SETTINGS, **changes}


class ReceptionShopSettingsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "not-created" / "shop-settings.json"
        self.store = ReceptionShopSettingsStore(self.path)

    def test_missing_scope_returns_empty_without_creating_any_file_or_example_facts(self):
        self.assertEqual(self.store.get("douyin", "official-A"), {})
        self.assertFalse(self.path.parent.exists())
        self.assertEqual(DEFAULT_SETTINGS["knowledge_context"], "")

    def test_exact_platform_and_shop_scopes_persist_and_return_detached_values(self):
        a = settings(instructions="A requirement", knowledge_context="A verified fact", reply_prefix="您好，")
        b = settings(instructions="B requirement", reply_style="耐心说明")
        self.store.save("douyin", "shared-raw-id", a)
        self.store.save("pinduoduo", "shared-raw-id", b)
        self.store.save("douyin", "different-shop", settings(knowledge_context="other fact"))
        restored = ReceptionShopSettingsStore(self.path)
        self.assertEqual(restored.get("douyin", "shared-raw-id"), a)
        self.assertEqual(restored.get("pinduoduo", "shared-raw-id"), b)
        detached = restored.get("douyin", "shared-raw-id")
        detached["knowledge_context"] = "changed outside store"
        self.assertEqual(restored.get("douyin", "shared-raw-id"), a)
        # A browser UUID or manual label is never resolved to another scope.
        self.assertEqual(restored.get("douyin", "12345678123442348234123456789abc"), {})
        self.assertEqual(restored.get("douyin", "manual-name"), {})

    def test_invalid_or_placeholder_ids_and_credential_fields_never_persist(self):
        for platform, shop in (("", "official-A"), ("Dy", "official-A"), ("douyin", "0"),
                               ("douyin", "unknown"), ("douyin", True), ("douyin", 123),
                               ("douyin", " Shop A "), ("douyin", "")):
            with self.subTest(platform=platform, shop=shop):
                with self.assertRaises(ReceptionShopSettingsError):
                    self.store.save(platform, shop, settings())
        for key in ("cookie", "token", "password", "session_id", "auto_reply_enabled"):
            with self.subTest(key=key):
                with self.assertRaises(ReceptionShopSettingsError):
                    self.store.save("douyin", "official-A", {**settings(), key: "not accepted"})
        self.assertFalse(self.path.exists())

    def test_styles_lengths_and_controls_are_validated(self):
        for change in ({"reply_style": "arbitrary style"}, {"reply_style": []},
                       {"instructions": "x" * 6001}, {"knowledge_context": "x" * 6001},
                       {"reply_prefix": "x" * 81}, {"reply_prefix": "prefix\n"},
                       {"knowledge_context": "fact\x00"}, {"instructions": False}):
            with self.subTest(change=change):
                with self.assertRaises(ReceptionShopSettingsError):
                    self.store.save("douyin", "official-A", settings(**change))
        self.assertFalse(self.path.exists())
        self.store.save("douyin", "official-A", settings(instructions="\nverified\nrequirements\n"))
        self.assertEqual(self.store.get("douyin", "official-A")["instructions"], "verified\nrequirements")

    def test_original_catalogue_and_all_legacy_values_roundtrip_without_migration(self):
        from core.reception_shop_settings import REPLY_STYLES, LEGACY_REPLY_STYLES
        self.assertEqual(len(REPLY_STYLES), 13)
        self.assertIn("实用性", REPLY_STYLES)
        self.assertEqual(DEFAULT_SETTINGS["reply_style"], "简短自然")
        for style in (*REPLY_STYLES, *LEGACY_REPLY_STYLES):
            with self.subTest(style=style):
                self.store.save("douyin", "official-A", settings(reply_style=style))
                before = self.path.read_bytes()
                self.assertEqual(ReceptionShopSettingsStore(self.path).get("douyin", "official-A")["reply_style"], style)
                self.assertEqual(self.path.read_bytes(), before)

    def test_copy_preferences_keeps_target_facts_and_platform_identity_separate(self):
        source = settings(instructions="source instruction", knowledge_context="source-only fact",
                          reply_style="专业简洁", reply_prefix="您好，")
        target = settings(instructions="old target", knowledge_context="target-only fact")
        self.store.save("douyin", "same-raw-id", source)
        self.store.save("pinduoduo", "same-raw-id", target)
        copied = self.store.copy_preferences("douyin", "same-raw-id", "pinduoduo", "same-raw-id")
        self.assertEqual(copied["knowledge_context"], "target-only fact")
        for field in ("instructions", "reply_style", "reply_prefix"):
            self.assertEqual(copied[field], source[field])
        self.assertEqual(self.store.get("douyin", "same-raw-id"), source)
        new_target = self.store.copy_preferences("douyin", "same-raw-id", "douyin", "new-target")
        self.assertEqual(new_target["knowledge_context"], "")
        with self.assertRaises(ReceptionShopSettingsError):
            self.store.copy_preferences("douyin", "missing-source", "douyin", "other-target")

    def test_corrupt_or_unsupported_file_is_preserved_and_refuses_all_writes(self):
        self.path.parent.mkdir()
        cases = ["{broken", "[]", '{"schema_version":1,"schema_version":1,"shops":{}}',
                 json.dumps({"schema_version": True, "shops": {}}),
                 json.dumps({"schema_version": 1, "shops": {"douyin": {"official-A": {**settings(), "token": "x"}}}})]
        for text in cases:
            with self.subTest(text=text):
                self.path.write_text(text, encoding="utf-8")
                with self.assertRaises(ReceptionShopSettingsError):
                    self.store.get("douyin", "official-A")
                with self.assertRaises(ReceptionShopSettingsError):
                    self.store.save("douyin", "official-B", settings())
                self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_atomic_replace_failure_keeps_existing_config_and_removes_only_own_temporary(self):
        self.store.save("douyin", "official-A", settings(instructions="saved"))
        before = self.path.read_bytes()
        with patch("core.reception_shop_settings.os.replace", side_effect=PermissionError("synthetic")):
            with self.assertRaises(ReceptionShopSettingsError):
                self.store.save("douyin", "official-A", settings(instructions="unsaved"))
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_two_store_instances_share_atomic_update_lock_without_losing_scopes(self):
        other = ReceptionShopSettingsStore(self.path)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = [pool.submit(store.save, "douyin", name, settings(instructions=name))
                       for store, name in ((self.store, "official-A"), (other, "official-B"))]
            for result in results:
                result.result()
        self.assertEqual(self.store.get("douyin", "official-A")["instructions"], "official-A")
        self.assertEqual(self.store.get("douyin", "official-B")["instructions"], "official-B")
