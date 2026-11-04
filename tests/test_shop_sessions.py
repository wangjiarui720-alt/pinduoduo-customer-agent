import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from core.shop_sessions import ShopSessionRegistry, verified_identity
from core.shop_reply_policy import automatic_reply_allowed


class ShopSessionTests(unittest.TestCase):
    def test_unverified_login_never_becomes_temporary_shop(self):
        for value in ({}, {"success": True, "shop_id": "123"},
                      {"success": True, "shop_id": "shop_fake", "user_id": "5"}):
            with self.assertRaises(ValueError):
                verified_identity(value)

    def test_wrong_shop_or_operator_is_rejected(self):
        info = {"success": True, "shop_id": "100", "user_id": "200"}
        with self.assertRaises(ValueError):
            verified_identity(info, "101")
        with self.assertRaises(ValueError):
            verified_identity(info, "100", "201")

    def test_binding_survives_registry_restart_without_credentials(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sessions.json"
            registry = ShopSessionRegistry(path)
            first, second = registry.create(), registry.create()
            self.assertNotEqual(first["cdp_port"], second["cdp_port"])
            self.assertNotEqual(first["profile_dir"], second["profile_dir"])
            identity = verified_identity({"success": True, "shop_id": "100", "user_id": "200"})
            identity["cookies"] = "secret-cookie-placeholder"
            registry.bind(first["session_id"], identity)
            restored = ShopSessionRegistry(path).find("100", "200")
            self.assertEqual(restored["cdp_port"], first["cdp_port"])
            self.assertNotIn("secret-cookie-placeholder", path.read_text(encoding="utf-8"))

    def test_relogin_replaces_binding_without_deleting_old_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            registry = ShopSessionRegistry(Path(folder) / "sessions.json")
            first, second = registry.create(), registry.create()
            identity = {"shop_id": "100", "user_id": "200"}
            registry.bind(first["session_id"], identity)
            registry.bind(second["session_id"], identity)
            self.assertEqual(registry.find("100", "200")["session_id"], second["session_id"])
            self.assertEqual(len(json.loads(registry.path.read_text(encoding="utf-8"))), 2)

    def test_multiple_operators_require_explicit_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            registry = ShopSessionRegistry(Path(folder) / "sessions.json")
            for user in ("200", "201"):
                registry.bind(registry.create()["session_id"], {"shop_id": "100", "user_id": user})
            with self.assertRaises(ValueError):
                registry.find("100")
            self.assertEqual(registry.find("100", "201")["user_id"], "201")

    def test_corrupt_registry_is_not_silently_overwritten(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "sessions.json"
            path.write_text("broken", encoding="utf-8")
            with self.assertRaises(ValueError):
                ShopSessionRegistry(path).create()
            self.assertEqual(path.read_text(encoding="utf-8"), "broken")

    def test_each_switch_stops_automatic_reply(self):
        for auto, ai, expected in ((True, True, True), (False, True, False), (True, False, False), (False, False, False)):
            lookup = Mock(return_value={"auto_reply_enabled": auto, "ai_enabled": ai})
            self.assertEqual(automatic_reply_allowed("100", "200", lookup), expected)
            lookup.assert_called_with("pinduoduo", "100", "200")
        self.assertFalse(automatic_reply_allowed("100", "200", Mock(return_value=None)))
        self.assertFalse(automatic_reply_allowed("100", "", Mock()))

    def test_wrong_browser_identity_closes_connection(self):
        from core.shop_sessions import read_browser_identity
        reader = Mock()
        reader.evaluate_js.return_value = json.dumps({"success": True, "shop_id": "999", "user_id": "200"})
        with patch("core.cdp_dom_reader.CdpDomReader", return_value=reader):
            with self.assertRaises(ValueError):
                read_browser_identity(19222, "100", "200")
        reader.ws.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
