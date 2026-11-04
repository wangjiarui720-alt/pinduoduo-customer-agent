import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.embedded_sessions import EmbeddedSessionRegistry, PLATFORMS
from core.platform_catalog import PlatformCatalog


class PlatformCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.path = Path(self.temporary.name) / "settings" / "platforms.json"
        self.catalog = PlatformCatalog(self.path)

    def test_missing_catalog_returns_builtins_without_creating_files(self):
        definitions = self.catalog.load()
        self.assertEqual(definitions, PLATFORMS)
        definitions["pinduoduo"]["entry_url"] = "https://example.com/"
        self.assertEqual(self.catalog.load(), PLATFORMS)
        self.assertFalse(self.path.parent.exists())

    def test_custom_platform_persists_and_is_usable_by_embedded_registry(self):
        key, definitions = self.catalog.add("官方接待平台", "https://service.example.com/workbench")
        self.assertRegex(key, r"^web_[0-9a-f]{32}$")
        self.assertEqual(definitions[key], {"name": "官方接待平台", "entry_url": "https://service.example.com/workbench",
                                            "login_url": "https://service.example.com/workbench"})
        restored = PlatformCatalog(self.path).load()
        self.assertEqual(restored, definitions)
        registry = EmbeddedSessionRegistry(path=self.path.parent / "sessions.json", platforms=restored)
        session = registry.create(key, "新店铺")
        self.assertEqual(session["entry_url"], "https://service.example.com/workbench")
        self.assertEqual(session["shop_id"], "")
        self.assertFalse(session["identity_verified"])
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(set(payload["platforms"]), {key})

    def test_duplicate_custom_name_and_normalized_url_reuses_key_without_rewrite(self):
        first, _ = self.catalog.add("测试平台", "https://SERVICE.example.com:443")
        original = self.path.read_bytes()
        second, definitions = self.catalog.add("  测试平台  ", "https://service.example.com/")
        self.assertEqual(first, second)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(len(definitions), len(PLATFORMS) + 1)

    def test_builtin_duplicate_reuses_builtin_and_never_saves_an_override(self):
        for key, definition in PLATFORMS.items():
            returned, definitions = self.catalog.add(definition["name"], definition["entry_url"])
            self.assertEqual(returned, key)
            self.assertEqual(definitions, PLATFORMS)
        self.assertFalse(self.path.exists())

    def test_distinct_official_entries_keep_separate_keys_and_builtins(self):
        first, _ = self.catalog.add("自选平台", "https://first.example.com/workbench")
        second, definitions = self.catalog.add("自选平台", "https://second.example.com/workbench")
        self.assertNotEqual(first, second)
        for key, definition in PLATFORMS.items():
            self.assertEqual(definitions[key], definition)

    def test_invalid_addresses_and_credentials_are_not_persisted(self):
        invalid = ("", "http://example.com", "javascript:alert(1)", "file:///tmp/a", "https:///workbench",
                   "https://user:password@example.com/", "https://@example.com/", "https://example.com/?token=secret",
                   "https://example.com/#cookie=secret", "https://example.com/?", "https://example.com/#",
                   "https://localhost/", "https://127.0.0.1/", "https://[::1]/", "https://example/",
                   "https://bad_host.example.com/", "https://-bad.example.com/", "https://example.invalid/",
                   "https://example.com:wrong/", "https://example.com:99999/", "https://example.com:0/", "https://example.com\\@other.com/",
                   "https://exa mple.com/", "https://example.com/a\nb", None)
        for url in invalid:
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.catalog.add("平台", url)
        self.assertFalse(self.path.exists())

    def test_invalid_names_cannot_create_platforms(self):
        for name in ("", " ", "a" * 81, "a\nb", None, 42):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.catalog.add(name, "https://example.com/")
        self.assertFalse(self.path.exists())

    def test_bad_json_or_schema_is_not_overwritten(self):
        self.path.parent.mkdir(parents=True)
        for content in ("not json", "[]", "{}", '{"schema_version":true,"platforms":{}}',
                        '{"schema_version":2,"platforms":{}}', '{"schema_version":1,"platforms":[]}',
                        '{"schema_version":1,"platforms":{},"token":"secret"}'):
            self.path.write_text(content, encoding="utf-8")
            with self.subTest(content=content), self.assertRaises(ValueError):
                self.catalog.add("新平台", "https://example.com/workbench")
            self.assertEqual(self.path.read_text(encoding="utf-8"), content)

    def test_existing_builtin_override_or_credential_fields_fail_closed(self):
        self.path.parent.mkdir(parents=True)
        for key, definition in (("pinduoduo", {"name": "替换", "entry_url": "https://example.com/"}),
                                ("web_" + "a" * 32, {"name": "平台", "entry_url": "https://example.com/", "cookies": "secret"}),
                                ("web_" + "a" * 32, {"name": "平台", "entry_url": "https://example.com/?token=secret"})):
            payload = {"schema_version": 1, "platforms": {key: definition}}
            self.path.write_text(json.dumps(payload), encoding="utf-8")
            original = self.path.read_bytes()
            with self.subTest(key=key, definition=definition), self.assertRaises(ValueError):
                self.catalog.add("另一个平台", "https://other.example.com/")
            self.assertEqual(self.path.read_bytes(), original)

    def test_atomic_replace_failure_keeps_existing_catalog_and_cleans_temporary_file(self):
        self.catalog.add("原平台", "https://first.example.com/")
        original = self.path.read_bytes()
        with patch("core.platform_catalog.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaises(OSError):
                self.catalog.add("新平台", "https://second.example.com/")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_independent_instances_preserve_other_added_platforms(self):
        other = PlatformCatalog(self.path)
        first, _ = self.catalog.add("第一个平台", "https://first.example.com/")
        second, definitions = other.add("第二个平台", "https://second.example.com/")
        self.assertIn(first, definitions)
        self.assertIn(second, self.catalog.load())


if __name__ == "__main__":
    unittest.main()
