# -*- coding: utf-8 -*-
"""Registration flow: quota_client.request_code/register (network mocked)."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("VUTIDE_MEMBERSHIP_ENFORCE", "0")

from core import quota_client as qc


class _StubResponse:
    def __init__(self, status_code=200, payload=None, json_ct=True):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = {"content-type": "application/json"} if json_ct else {"content-type": "text/plain"}

    def json(self):
        return self._payload


class RequestCodeTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        cred = patch.object(qc, "_CREDENTIALS", Path(self.folder.name) / "cred.json")
        cred.start(); self.addCleanup(cred.stop)
        self.client = qc.QuotaClient()

    def test_request_code_ok(self):
        with patch.object(qc, "httpx") as fake:
            fake.post.return_value = _StubResponse(200, {"ok": True})
            self.assertTrue(self.client.request_code("13800001234"))

    def test_request_code_422_raises_detail_list(self):
        with patch.object(qc, "httpx") as fake:
            fake.post.return_value = _StubResponse(422, {"detail": [{"msg": "String should match pattern"}]})
            with self.assertRaises(ValueError):
                self.client.request_code("bad")

    def test_request_code_500_raises_chinese_copy(self):
        with patch.object(qc, "httpx") as fake:
            fake.post.return_value = _StubResponse(500, {"detail": "Internal Server Error"})
            with self.assertRaises(ValueError) as ctx:
                self.client.request_code("13800001234")
            self.assertIn("发送过于频繁", str(ctx.exception))


class RegisterTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.cred_path = Path(self.folder.name) / "cred.json"
        cred = patch.object(qc, "_CREDENTIALS", self.cred_path)
        cred.start(); self.addCleanup(cred.stop)
        self.client = qc.QuotaClient()

    def _fake_http(self, status, payload):
        fake = patch.object(qc, "httpx")
        mocked = fake.start(); self.addCleanup(fake.stop)
        mocked.post.return_value = _StubResponse(status, payload)
        if status == 200:
            mocked.post.return_value = _StubResponse(status, {"token": "tok.abc", "expires_at": time.time() + 86400})
            mocked.get.return_value = _StubResponse(200, {"plan": "试用版", "daily_limit": 50,
                                                          "shop_limit": 1, "used_today": 0,
                                                          "exhausted": False, "expired": False,
                                                          "expires_at": time.time() + 86400})
        return mocked

    def test_register_success_persists_credentials(self):
        self._fake_http(200, {})
        self.assertTrue(self.client.register("13800001234", "362158", "password123"))
        self.assertTrue(self.client.logged_in())
        self.assertEqual(self.client.phone(), "13800001234")
        self.assertTrue(self.cred_path.exists())

    def test_register_409_phone_registered_no_credentials(self):
        self._fake_http(409, {"detail": "phone_registered"})
        with self.assertRaises(ValueError) as ctx:
            self.client.register("13800001234", "362158", "password123")
        self.assertEqual(str(ctx.exception), "phone_registered")
        self.assertFalse(self.cred_path.exists())
        self.assertFalse(self.client.logged_in())

    def test_register_400_code_unverified(self):
        self._fake_http(400, {"detail": "code_unverified"})
        with self.assertRaises(ValueError) as ctx:
            self.client.register("13800001234", "000000", "password123")
        self.assertEqual(str(ctx.exception), "code_unverified")
        self.assertFalse(self.cred_path.exists())


if __name__ == "__main__":
    unittest.main()
