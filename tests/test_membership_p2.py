# -*- coding: utf-8 -*-
"""P2 tests: shop binding hook + quota_client bind/list (network mocked)."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("VUTIDE_MEMBERSHIP_ENFORCE", "0")

from core import embedded_sessions, quota_client as qc


class _StubResponse:
    def __init__(self, status_code=200, payload=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = {"content-type": "application/json"}

    def json(self):
        return self._payload


class ShopBindingHookTests(unittest.TestCase):
    """bind_verified_identity reports to the server only when logged in."""

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.registry_path = Path(self.folder.name) / "embedded_sessions.json"
        # Isolate credentials AND the process-wide singleton so tests never
        # see the developer machine's real runtime credentials.
        cred = patch.object(qc, "_CREDENTIALS", Path(self.folder.name) / "cred.json")
        cred.start(); self.addCleanup(cred.stop)
        singleton = patch.object(qc, "_client", None)
        singleton.start(); self.addCleanup(singleton.stop)

    def test_hook_skips_when_not_logged_in(self):
        with patch.object(qc, "httpx") as fake_httpx:
            registry = embedded_sessions.EmbeddedSessionRegistry(path=self.registry_path)
            session = registry.create("pinduoduo", "测试店")
            registry.bind_verified_identity(session["session_id"],
                                            {"success": True, "platform": "pinduoduo",
                                             "shop_id": "shop-1", "user_id": "u-1"})
            time.sleep(0.3)  # daemon worker had its chance to misbehave
            fake_httpx.post.assert_not_called()
            record = registry.get(session["session_id"])
            self.assertTrue(record["identity_verified"])
            self.assertEqual(record["shop_id"], "shop-1")

    def test_hook_reports_when_logged_in(self):
        calls = []

        def fake_bind(self, platform, shop_id):
            calls.append((platform, shop_id))
            return True, "bound"

        with patch.object(qc, "httpx") as fake_httpx:
            fake_httpx.post.return_value = _StubResponse(200, {"token": "tok", "expires_at": time.time() + 86400})
            fake_httpx.get.return_value = _StubResponse(200, {"plan": "试用版", "daily_limit": 50,
                                                              "shop_limit": 1, "used_today": 0,
                                                              "exhausted": False, "expired": False,
                                                              "expires_at": time.time() + 86400})
            class _SyncThread:
                def __init__(self, target=None, daemon=None):
                    self._target = target
                def start(self):
                    self._target()

            with patch.object(qc.QuotaClient, "logged_in", lambda self: True), \
                 patch.object(qc.QuotaClient, "bind_shop", fake_bind), \
                 patch.object(embedded_sessions.threading, "Thread", _SyncThread):
                registry = embedded_sessions.EmbeddedSessionRegistry(path=self.registry_path)
                session = registry.create("douyin", "测试店")
                registry.bind_verified_identity(session["session_id"],
                                                {"success": True, "platform": "douyin",
                                                 "shop_id": "shop-9", "user_id": "u-9"})
        self.assertEqual(calls, [("douyin", "shop-9")])


class QuotaClientBindTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        cred = patch.object(qc, "_CREDENTIALS", Path(self.folder.name) / "cred.json")
        cred.start(); self.addCleanup(cred.stop)
        self.client = qc.QuotaClient()
        self.client._token = "tok.abc"
        self.client._token_expires_at = time.time() + 86400

    def test_bind_ok(self):
        with patch.object(qc, "httpx") as fake_httpx:
            fake_httpx.post.return_value = _StubResponse(200, {"ok": True, "bound": 1, "limit": 2})
            ok, detail = self.client.bind_shop("pinduoduo", "shop-1")
        self.assertTrue(ok)
        self.assertEqual(detail, "bound")

    def test_bind_limit_reached(self):
        with patch.object(qc, "httpx") as fake_httpx:
            fake_httpx.post.return_value = _StubResponse(402, {"detail": "shop_limit_reached"})
            ok, detail = self.client.bind_shop("pinduoduo", "shop-2")
        self.assertFalse(ok)
        self.assertEqual(detail, "shop_limit_reached")

    def test_bind_offline_never_raises(self):
        with patch.object(qc, "httpx") as fake_httpx:
            fake_httpx.post.side_effect = RuntimeError("offline")
            ok, detail = self.client.bind_shop("pinduoduo", "shop-3")
        self.assertFalse(ok)
        self.assertTrue(detail.startswith("offline:"))


if __name__ == "__main__":
    unittest.main()
