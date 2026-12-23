import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.embedded_sessions import EmbeddedSessionRegistry, PLATFORMS, verified_embedded_identity


class EmbeddedSessionTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.folder = Path(self.temporary.name)
        self.path = self.folder / "state" / "sessions.json"
        self.profiles = self.folder / "qt_profiles"
        self.registry = EmbeddedSessionRegistry(self.path, self.profiles)

    def persisted(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def replace_payload(self, payload):
        self.path.write_text(json.dumps(payload), encoding="utf-8")

    def test_supported_urls_are_explicit_and_https(self):
        self.assertEqual(PLATFORMS["pinduoduo"]["entry_url"], "https://mms.pinduoduo.com/chat-merchant/index.html")
        self.assertEqual(PLATFORMS["douyin"]["entry_url"], "https://im.jinritemai.com/pc_seller_v2/main/workspace")
        self.assertEqual(PLATFORMS["douyin"]["login_url"], "https://fxg.jinritemai.com/login/common")
        with self.assertRaises(ValueError):
            self.registry.create("unconfigured")

    def test_new_platform_requires_explicit_configuration(self):
        registry = EmbeddedSessionRegistry(self.path, self.profiles, platforms={"example": {
            "name": "测试平台", "entry_url": "https://example.com/customer-service"}})
        session = registry.create("example")
        self.assertEqual(session["entry_url"], "https://example.com/customer-service")
        for entry in ({"name": "测试"}, {"name": "测试", "entry_url": "http://example.com"},
                      {"name": "测试", "entry_url": "https://user:secret@example.com"}):
            with self.subTest(entry=entry), self.assertRaises(ValueError):
                EmbeddedSessionRegistry(self.path, platforms={"example": entry})

    def test_profiles_are_independent_across_shops_and_platforms(self):
        sessions = [self.registry.create("pinduoduo", "同名店"), self.registry.create("pinduoduo", "同名店"),
                    self.registry.create("douyin", "同名店")]
        self.assertEqual(len({item["session_id"] for item in sessions}), 3)
        self.assertEqual(len({item["profile_dir"] for item in sessions}), 3)
        self.assertEqual(len({item["cache_dir"] for item in sessions}), 3)
        for item in sessions:
            self.assertEqual(len(item["session_id"]), 32)
            base = self.profiles.resolve() / item["platform"] / item["session_id"]
            self.assertEqual(Path(item["profile_dir"]), base / "storage")
            self.assertEqual(Path(item["cache_dir"]), base / "cache")
            self.assertEqual(item["browser_engine"], "qt_webengine")
            self.assertNotIn("cdp_port", item)

    def test_restart_reuses_paths_and_display_names_without_login_claim(self):
        session = self.registry.create("douyin", "人工输入的店名")
        restored = EmbeddedSessionRegistry(self.path, self.profiles).get(session["session_id"])
        self.assertEqual(restored, session)
        self.assertEqual(restored["shop_id"], "")
        self.assertEqual(restored["user_id"], "")
        self.assertFalse(restored["identity_verified"])
        self.assertNotIn("logged_in", restored)
        self.assertFalse(self.profiles.exists())  # Registry does not launch browser/business.

    def test_rename_touch_query_and_list_preserve_session_ownership(self):
        first = self.registry.create("pinduoduo", "Alpha 店")
        second = self.registry.create("douyin", "Beta 店")
        renamed = self.registry.rename(first["session_id"], "  Alpha 新店  ")
        self.assertEqual(renamed["display_name"], "Alpha 新店")
        self.assertEqual(renamed["profile_dir"], first["profile_dir"])
        with patch("core.embedded_sessions.time.time", return_value=12345.0):
            opened = self.registry.touch(first["session_id"])
        self.assertEqual(opened["last_opened_at"], 12345.0)
        self.assertFalse(opened["identity_verified"])
        self.assertEqual([item["session_id"] for item in self.registry.list_sessions(query="ALPHA")], [first["session_id"]])
        self.assertEqual(self.registry.list_sessions(platform="douyin"), [second])
        self.assertEqual(self.registry.list_sessions()[0]["session_id"], first["session_id"])

    def test_return_values_do_not_mutate_registry_or_platform_configuration(self):
        session = self.registry.create("pinduoduo", legacy_account={"shop_id": "10", "user_id": "20"})
        session["display_name"] = "mutated"
        session["legacy_account"]["shop_id"] = "changed"
        definitions = self.registry.platforms()
        definitions["pinduoduo"]["entry_url"] = "https://example.com"
        restored = self.registry.get(session["session_id"])
        self.assertNotEqual(restored["display_name"], "mutated")
        self.assertEqual(restored["legacy_account"]["shop_id"], "10")
        self.assertEqual(restored["entry_url"], PLATFORMS["pinduoduo"]["entry_url"])

    def test_legacy_reference_never_supplies_identity_or_chrome_paths(self):
        session = self.registry.create("pinduoduo", legacy_account={
            "channel_name": "pinduoduo", "shop_id": "10", "user_id": "20", "username": "原客服"})
        self.assertEqual(session["shop_id"], "")
        self.assertEqual(session["user_id"], "")
        for legacy in ({"cookies": "secret"}, {"password": "secret"}, {"token": "secret"},
                       {"profile_dir": str(self.folder / "old_chrome")}, {"channel_name": "douyin"}):
            with self.subTest(legacy=legacy), self.assertRaises(ValueError):
                self.registry.create("pinduoduo", legacy_account=legacy)
        self.assertNotIn("secret", self.path.read_text(encoding="utf-8"))

    def test_explicit_verified_identity_is_the_only_identity_binding_path(self):
        session = self.registry.create("pinduoduo", "店铺 123")
        verified = self.registry.bind_verified_identity(session["session_id"], {
            "success": True, "platform": "pinduoduo", "shop_id": 123, "user_id": 456,
            "cookies": "must-not-save", "token": "must-not-save", "password": "must-not-save"})
        self.assertEqual((verified["shop_id"], verified["user_id"]), ("123", "456"))
        self.assertTrue(verified["identity_verified"])
        self.assertGreater(verified["verified_at"], 0)
        self.assertEqual(verified["profile_dir"], session["profile_dir"])
        self.assertNotIn("must-not-save", self.path.read_text(encoding="utf-8"))
        self.assertEqual(self.registry.list_sessions(query="123"), [verified])

    def test_invalid_identity_never_changes_persistent_state(self):
        session = self.registry.create("pinduoduo")
        original = self.path.read_bytes()
        for identity in ({}, {"success": 1, "platform": "pinduoduo", "shop_id": "1", "user_id": "2"},
                         {"success": True, "platform": "douyin", "shop_id": "1", "user_id": "2"},
                         {"success": True, "platform": "pinduoduo", "shop_id": "1"},
                         {"success": True, "platform": "pinduoduo", "shop_id": "shop_fake", "user_id": "2"},
                         {"success": True, "platform": "pinduoduo", "shop_id": "1", "user_id": False}):
            with self.subTest(identity=identity), self.assertRaises(ValueError):
                self.registry.bind_verified_identity(session["session_id"], identity)
            self.assertEqual(self.path.read_bytes(), original)

    def test_verified_session_rejects_different_shop_or_operator(self):
        session = self.registry.create("douyin")
        identity = {"success": True, "channel_name": "douyin", "shop_id": "10", "user_id": "20"}
        self.registry.bind_verified_identity(session["session_id"], identity)
        original = self.path.read_bytes()
        for change in ({"shop_id": "11"}, {"user_id": "21"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                self.registry.bind_verified_identity(session["session_id"], {**identity, **change})
            self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(verified_embedded_identity(identity, "douyin"), {"shop_id": "10", "user_id": "20"})

    def test_rebind_identity_rebinds_to_scanned_account(self):
        # 以扫码为准：rebind_identity 允许换号重登（bind_verified_identity 拒绝）。
        session = self.registry.create("douyin")
        self.registry.bind_verified_identity(session["session_id"],
            {"success": True, "platform": "douyin", "shop_id": "10", "user_id": "20"})
        rebind = self.registry.rebind_identity(session["session_id"],
            shop_id="999", user_id="888")
        self.assertEqual((rebind["shop_id"], rebind["user_id"]), ("999", "888"))
        self.assertTrue(rebind["identity_verified"])
        self.assertGreater(rebind["verified_at"], 0)

    def test_rebind_identity_rejects_invalid_ids(self):
        session = self.registry.create("douyin")
        self.registry.bind_verified_identity(session["session_id"],
            {"success": True, "platform": "douyin", "shop_id": "10", "user_id": "20"})
        original = self.path.read_bytes()
        for bad in ({"shop_id": "shop_fake", "user_id": "888"},
                    {"shop_id": "999", "user_id": "0"},
                    {"shop_id": "unknown", "user_id": "888"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.registry.rebind_identity(session["session_id"], **bad)
            self.assertEqual(self.path.read_bytes(), original)

    def test_verified_identity_restores_as_text_and_rejects_malformed_numeric_storage(self):
        session = self.registry.create("pinduoduo")
        self.registry.bind_verified_identity(session["session_id"], {
            "success": True, "platform": "pinduoduo", "shop_id": 100, "user_id": 200})
        restored = EmbeddedSessionRegistry(self.path, self.profiles).get(session["session_id"])
        self.assertEqual((restored["shop_id"], restored["user_id"]), ("100", "200"))
        payload = self.persisted()
        payload["sessions"][session["session_id"]]["shop_id"] = 100
        self.replace_payload(payload)
        with self.assertRaises(ValueError):
            self.registry.list_sessions(query="100")

    def test_corrupt_or_unsupported_registry_is_preserved(self):
        self.path.parent.mkdir(parents=True)
        for content in ("not json", "[]", '{}', '{"schema_version":true,"sessions":{}}',
                        '{"schema_version":2,"sessions":{}}', '{"schema_version":1,"sessions":[]}'):
            self.path.write_text(content, encoding="utf-8")
            with self.subTest(content=content), self.assertRaises(ValueError):
                self.registry.create("pinduoduo")
            self.assertEqual(self.path.read_text(encoding="utf-8"), content)

    def test_malformed_rows_paths_credentials_and_unverified_ids_fail_closed(self):
        session = self.registry.create("pinduoduo")
        original = self.persisted()
        mutations = ({"profile_dir": str(self.folder / "chrome")}, {"cache_dir": str(self.folder / "elsewhere")},
                     {"platform": "unknown"}, {"browser_engine": "chrome"}, {"password": "secret"},
                     {"shop_id": "123"}, {"user_id": "456"}, {"identity_verified": "true"},
                     {"last_opened_at": float("nan")}, {"last_opened_at": -1}, {"session_id": "other"})
        for mutation in mutations:
            payload = json.loads(json.dumps(original))
            payload["sessions"][session["session_id"]].update(mutation)
            self.replace_payload(payload)
            before = self.path.read_bytes()
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self.registry.touch(session["session_id"])
            self.assertEqual(self.path.read_bytes(), before)

    def test_failed_atomic_replace_keeps_old_registry_and_removes_temporary_file(self):
        session = self.registry.create("pinduoduo", "原显示名")
        original = self.path.read_bytes()
        with patch("core.embedded_sessions.os.replace", side_effect=OSError("replace failed")):
            with self.assertRaises(OSError):
                self.registry.rename(session["session_id"], "新显示名")
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_missing_session_and_invalid_names_are_explicit(self):
        self.assertIsNone(self.registry.get("missing"))
        with self.assertRaises(KeyError):
            self.registry.touch("missing")
        session = self.registry.create("pinduoduo")
        for name in ("", " ", "a" * 81, "bad\nname", None):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.registry.rename(session["session_id"], name)

    def test_multiple_registry_instances_do_not_drop_other_sessions(self):
        second = EmbeddedSessionRegistry(self.path, self.profiles)
        first_session = self.registry.create("pinduoduo")
        second_session = second.create("douyin")
        self.registry.rename(first_session["session_id"], "保留原店")
        self.assertEqual({row["session_id"] for row in second.list_sessions()},
                         {first_session["session_id"], second_session["session_id"]})

    def test_native_reply_preferences_default_on_and_update_independently(self):
        session = self.registry.create("pinduoduo", legacy_account={"shop_id": "old", "user_id": "operator"})
        # A freshly logged-in shop is wanted online by default (operator
        # decision 2026-11-10): only an explicit switch stores False.
        self.assertTrue(session["auto_reply_enabled"])
        self.assertTrue(session["ai_enabled"])
        self.registry.bind_verified_identity(session["session_id"], {
            "success": True, "platform": "pinduoduo", "shop_id": "100", "user_id": "200"})
        original = self.registry.get(session["session_id"])
        for automatic, ai in ((True, False), (True, True), (False, True), (False, False)):
            changed = self.registry.set_reply_policy(session["session_id"], auto_reply_enabled=automatic, ai_enabled=ai)
            restored = EmbeddedSessionRegistry(self.path, self.profiles).get(session["session_id"])
            self.assertEqual((restored["auto_reply_enabled"], restored["ai_enabled"]), (automatic, ai))
            for field in ("shop_id", "user_id", "identity_verified", "verified_at", "profile_dir", "cache_dir", "legacy_account"):
                self.assertEqual(changed[field], original[field])
        changed = self.registry.set_reply_policy(session["session_id"], ai_enabled=True)
        self.assertFalse(changed["auto_reply_enabled"])
        self.assertTrue(changed["ai_enabled"])

    def test_legacy_registry_missing_reply_preferences_reads_as_off_without_rewrite(self):
        session = self.registry.create("douyin")
        payload = self.persisted()
        row = payload["sessions"][session["session_id"]]
        row.pop("auto_reply_enabled")
        row.pop("ai_enabled")
        self.replace_payload(payload)
        original = self.path.read_bytes()
        restored = self.registry.get(session["session_id"])
        self.assertFalse(restored["auto_reply_enabled"])
        self.assertFalse(restored["ai_enabled"])
        self.assertEqual(self.path.read_bytes(), original)
        self.registry.set_reply_policy(session["session_id"], auto_reply_enabled=True)
        restored = self.registry.get(session["session_id"])
        self.assertTrue(restored["auto_reply_enabled"])
        self.assertFalse(restored["ai_enabled"])

    def test_reply_preference_setter_rejects_non_boolean_without_write(self):
        session = self.registry.create("pinduoduo")
        original = self.path.read_bytes()
        for value in (0, 1, "true", "false", [], {}):
            for field in ("auto_reply_enabled", "ai_enabled"):
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.registry.set_reply_policy(session["session_id"], **{field: value})
                self.assertEqual(self.path.read_bytes(), original)
        self.registry.set_reply_policy(session["session_id"])
        self.assertEqual(self.path.read_bytes(), original)
        with self.assertRaises(KeyError):
            self.registry.set_reply_policy("missing", ai_enabled=True)

    def test_malformed_persisted_reply_preferences_fail_closed(self):
        session = self.registry.create("pinduoduo")
        original = self.persisted()
        for field in ("auto_reply_enabled", "ai_enabled"):
            for value in (0, 1, "true", None):
                payload = json.loads(json.dumps(original))
                payload["sessions"][session["session_id"]][field] = value
                self.replace_payload(payload)
                before = self.path.read_bytes()
                with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                    self.registry.set_reply_policy(session["session_id"], ai_enabled=False)
                self.assertEqual(self.path.read_bytes(), before)

    def test_backend_reference_binding_preserves_remark_identity_paths_and_reply_preferences(self):
        session = self.registry.create("pinduoduo", "用户自定义备注")
        sid = session["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "100", "user_id": "200"})
        self.registry.set_reply_policy(sid, ai_enabled=True)
        before = self.registry.get(sid)
        reference = {"channel_name": "pinduoduo", "shop_id": "100", "user_id": "200",
                     "username": "当前客服", "account_id": "original-account-id"}
        value = self.registry.bind_backend_account(sid, reference,
            expected_shop_id="100", expected_user_id="200")
        self.assertEqual(value["legacy_account"], reference)
        self.assertEqual(value["display_name"], "用户自定义备注")
        for key in set(before) - {"legacy_account", "updated_at"}:
            self.assertEqual(value[key], before[key], key)
        # Binding preserves the reply preferences untouched (create() now
        # defaults auto_reply_enabled to True).
        self.assertTrue(value["auto_reply_enabled"])
        self.assertTrue(value["ai_enabled"])
        reference["shop_id"] = "caller-mutation"
        self.assertEqual(self.registry.get(sid)["legacy_account"]["shop_id"], "100")

    def test_backend_binding_requires_verified_pdd_session_and_exact_current_identity(self):
        reference = {"channel_name": "pinduoduo", "shop_id": "100", "user_id": "200"}
        unverified = self.registry.create("pinduoduo")
        douyin = self.registry.create("douyin")
        self.registry.bind_verified_identity(douyin["session_id"], {"success": True, "platform": "douyin",
            "shop_id": "100", "user_id": "200"})
        pdd = self.registry.create("pinduoduo")
        self.registry.bind_verified_identity(pdd["session_id"], {"success": True, "platform": "pinduoduo",
            "shop_id": "101", "user_id": "201"})
        for item in (unverified, douyin, pdd):
            before = self.path.read_bytes()
            with self.subTest(session=item["session_id"]), self.assertRaises(ValueError):
                self.registry.bind_backend_account(item["session_id"], reference,
                    expected_shop_id="100", expected_user_id="200")
            self.assertEqual(self.path.read_bytes(), before)

    def test_backend_binding_rejects_credentials_unknown_aliases_mismatches_and_missing_identity_fields(self):
        session = self.registry.create("pinduoduo")
        sid = session["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "100", "user_id": "200"})
        valid = {"channel_name": "pinduoduo", "shop_id": "100", "user_id": "200"}
        invalid = [None, "account-reference", {}, {"shop_id": "100", "user_id": "200"},
                   {"channel_name": "pinduoduo", "shop_id": "100"},
                   {**valid, "channel_name": "douyin"}, {**valid, "shop_id": "other-shop"},
                   {**valid, "user_id": "other-user"}, {**valid, "shop_id": True}]
        for key in ("cookie", "cookies", "token", "password", "credential", "profile_dir", "platform", "external_id"):
            invalid.append({**valid, key: "must-not-be-persisted"})
        before = self.path.read_bytes()
        for reference in invalid:
            with self.subTest(reference=reference), self.assertRaises(ValueError):
                self.registry.bind_backend_account(sid, reference,
                    expected_shop_id="100", expected_user_id="200")
            self.assertEqual(self.path.read_bytes(), before)

    def test_backend_binding_normalizes_numeric_identifiers_without_changing_official_browser_binding(self):
        session = self.registry.create("pinduoduo")
        sid = session["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "pinduoduo",
            "shop_id": 100, "user_id": 200})
        value = self.registry.bind_backend_account(sid,
            {"channel_name": "pinduoduo", "shop_id": 100, "user_id": 200},
            expected_shop_id=100, expected_user_id=200)
        self.assertEqual(value["legacy_account"], {"channel_name": "pinduoduo", "shop_id": "100", "user_id": "200"})
        self.assertEqual((value["shop_id"], value["user_id"]), ("100", "200"))

    def test_backend_binding_invalid_expected_identifiers_never_write(self):
        session = self.registry.create("pinduoduo")
        sid = session["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "100", "user_id": "200"})
        reference = {"channel_name": "pinduoduo", "shop_id": "100", "user_id": "200"}
        before = self.path.read_bytes()
        for value in (True, "", "0", "unknown", "shop_placeholder", None, []):
            with self.subTest(value=value), self.assertRaises(ValueError):
                self.registry.bind_backend_account(sid, reference, expected_shop_id=value, expected_user_id="200")
            self.assertEqual(self.path.read_bytes(), before)

    def test_backend_binding_checks_latest_identity_in_same_atomic_update(self):
        session = self.registry.create("pinduoduo")
        sid = session["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "100", "user_id": "200"})
        actual_update = self.registry._update
        def concurrent_change(session_id, update):
            payload = self.persisted()
            payload["sessions"][sid]["user_id"] = "201"
            self.replace_payload(payload)
            return actual_update(session_id, update)
        with patch.object(self.registry, "_update", side_effect=concurrent_change), self.assertRaises(ValueError):
            self.registry.bind_backend_account(sid,
                {"channel_name": "pinduoduo", "shop_id": "100", "user_id": "200"},
                expected_shop_id="100", expected_user_id="200")
        current = self.registry.get(sid)
        self.assertEqual(current["user_id"], "201")
        self.assertIsNone(current["legacy_account"])

    def test_backend_binding_failed_write_preserves_old_reference_and_remark(self):
        session = self.registry.create("pinduoduo", "保留备注", legacy_account={"shop_id": "old-reference"})
        sid = session["session_id"]
        self.registry.bind_verified_identity(sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "100", "user_id": "200"})
        before = self.path.read_bytes()
        with patch.object(self.registry, "_write", side_effect=OSError("synthetic write failed")), self.assertRaises(OSError):
            self.registry.bind_backend_account(sid,
                {"channel_name": "pinduoduo", "shop_id": "100", "user_id": "200"},
                expected_shop_id="100", expected_user_id="200")
        self.assertEqual(self.path.read_bytes(), before)

    def test_backend_binding_invalid_or_missing_session_never_creates_a_record(self):
        reference = {"channel_name": "pinduoduo", "shop_id": "100", "user_id": "200"}
        for sid in ("../", True, "", "A" * 32):
            with self.subTest(sid=sid), self.assertRaises(ValueError):
                self.registry.bind_backend_account(sid, reference, expected_shop_id="100", expected_user_id="200")
        with self.assertRaises(KeyError):
            self.registry.bind_backend_account("f" * 32, reference, expected_shop_id="100", expected_user_id="200")
        self.assertEqual(self.registry.list_sessions(), [])


if __name__ == "__main__":
    unittest.main()
