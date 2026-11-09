# -*- coding: utf-8 -*-
"""Quota client guard tests: all network calls mocked via httpx stubs."""
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("VUTIDE_MEMBERSHIP_ENFORCE", "0")

from core import quota_client as qc
from core.quota_client import QuotaClient, _base_url


class _StubResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload or {}
        self.headers = headers or {"content-type": "application/json"}

    def json(self):
        return self._payload


class QuotaClientTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        cred_patch = patch.object(qc, "_CREDENTIALS",
                           Path(self.folder.name) / "cred.json")
        outbox_patch = patch.object(qc, "_OUTBOX",
                             Path(self.folder.name) / "outbox.jsonl")
        cred_patch.start(); self.addCleanup(cred_patch.stop)
        outbox_patch.start(); self.addCleanup(outbox_patch.stop)
        env = patch.dict(os.environ, {"VUTIDE_MEMBERSHIP_ENFORCE": "0"})
        env.start(); self.addCleanup(env.stop)
        self.client = QuotaClient()

    def _login(self, snapshot=None):
        snapshot = snapshot or {"plan": "基础版", "daily_limit": 300, "shop_limit": 2,
                                "used_today": 10, "exhausted": False, "expired": False,
                                "expires_at": time.time() + 86400}
        with patch("core.quota_client.httpx") as fake_httpx:
            fake_httpx.post.return_value = _StubResponse(
                200, {"token": "tok.abc", "expires_at": time.time() + 86400})
            fake_httpx.get.return_value = _StubResponse(200, snapshot)
            self.client.login("13800000001", "password123")
        return snapshot

    def test_local_mode_allows_generation_without_login(self):
        self.assertFalse(self.client.logged_in())
        self.assertTrue(self.client.can_generate())
        self.assertEqual(self.client.status_text(), "本地模式")

    def test_enforced_mode_blocks_without_login(self):
        with patch.dict(os.environ, {"VUTIDE_MEMBERSHIP_ENFORCE": "1"}):
            self.assertFalse(self.client.can_generate())

    def test_login_then_within_quota_allows(self):
        self._login()
        self.assertTrue(self.client.logged_in())
        self.assertTrue(self.client.can_generate())
        self.assertIn("剩余", self.client.status_text())

    def test_exhausted_snapshot_blocks(self):
        snapshot = {"plan": "基础版", "daily_limit": 300, "shop_limit": 2,
                    "used_today": 300, "exhausted": True, "expired": False,
                    "expires_at": time.time() + 86400}
        self._login(snapshot)
        self._resync(snapshot)
        self.assertFalse(self.client.can_generate())
        self.assertEqual(self.client.status_text(), "今日额度已用完")

    def test_expired_subscription_blocks(self):
        snapshot = {"plan": "试用版", "daily_limit": 50, "shop_limit": 1,
                    "used_today": 0, "exhausted": False, "expired": True,
                    "expires_at": time.time() - 100}
        self._login(snapshot)
        self._resync(snapshot)
        self.assertFalse(self.client.can_generate())

    def _resync(self, snapshot):
        """Re-sync through a mocked refresh; tests must never hit the network."""
        with patch("core.quota_client.httpx") as fake_httpx:
            fake_httpx.get.return_value = _StubResponse(200, snapshot)
            self.client.refresh_quota()

    def test_stale_snapshot_within_grace_uses_cache(self):
        self._login()
        with patch("core.quota_client._GRACE_SECONDS", 3600.0):
            # pretend the last sync was 30 minutes ago; refresh fails (server down)
            self.client._snapshot_at = time.time() - 1800
            with patch("core.quota_client.httpx") as fake_httpx:
                fake_httpx.get.side_effect = RuntimeError("offline")
                self.assertTrue(self.client.can_generate())

    def test_stale_snapshot_beyond_grace_fails_closed(self):
        self._login()
        self.client._snapshot_at = time.time() - 3 * 3600
        with patch("core.quota_client.httpx") as fake_httpx:
            fake_httpx.get.side_effect = RuntimeError("offline")
            self.assertFalse(self.client.can_generate())

    def test_failed_refresh_opens_fast_fail_breaker(self):
        # 服务端宕机 + 无内存快照（进程重启后的典型态）：第一次照常尝试
        # 网络，失败后 60s 内的后续调用不再付一次请求超时。
        self._login()
        self.client._snapshot = None
        with patch("core.quota_client.httpx") as fake_httpx:
            fake_httpx.get.side_effect = RuntimeError("tls down")
            self.assertFalse(self.client.can_generate())
            self.assertEqual(fake_httpx.get.call_count, 1)
            self.assertFalse(self.client.can_generate())
            self.assertEqual(fake_httpx.get.call_count, 1)
        # 快照超宽限时同样快速 fail-closed（不重试网络）
        self.client._snapshot_at = time.time() - 3 * 3600
        with patch("core.quota_client.httpx") as fake_httpx:
            fake_httpx.get.side_effect = RuntimeError("tls down")
            self.assertFalse(self.client.can_generate())
            self.assertEqual(fake_httpx.get.call_count, 0)

    def test_breaker_expires_then_success_resets_it(self):
        self._login()
        self.client._snapshot = None
        with patch("core.quota_client.httpx") as fake_httpx:
            fake_httpx.get.side_effect = RuntimeError("tls down")
            self.assertFalse(self.client.can_generate())
        # 窗口过后恢复重试，成功即复位
        with patch("core.quota_client.httpx") as fake_httpx:
            fake_httpx.get.return_value = _StubResponse(200, {
                "plan": "基础版", "daily_limit": 300, "shop_limit": 2,
                "used_today": 10, "exhausted": False, "expired": False,
                "expires_at": time.time() + 86400})
            with self.client._lock:
                self.client._refresh_failed_at = (
                    time.time() - qc._NEGATIVE_CACHE_SECONDS - 1)
            self.assertTrue(self.client.can_generate())
            self.assertEqual(fake_httpx.get.call_count, 1)
        self.assertEqual(self.client._refresh_failed_at, 0.0)
        # 复位后快照新鲜，再失败一次网络也不会立刻触发（无需刷新）
        with patch("core.quota_client.httpx") as fake_httpx:
            self.assertTrue(self.client.can_generate())
            self.assertEqual(fake_httpx.get.call_count, 0)

    def test_report_usage_and_outbox_replay_short_circuit_while_breaker_open(self):
        self._login()
        # 打开熔断（一次失败的刷新）
        with patch("core.quota_client.httpx") as fake_httpx:
            fake_httpx.get.side_effect = RuntimeError("tls down")
            self.client._snapshot = None
            self.client.can_generate()
        # 上报不再打网络，直接入队
        with patch("core.quota_client.httpx") as fake_httpx:
            self.client.report_usage("msg-key-breaker01")
            self.assertEqual(fake_httpx.post.call_count, 0)
        self.assertTrue(qc._OUTBOX.exists())
        # 重放同样跳过（否则每行各付一次请求超时）
        with patch("core.quota_client.httpx") as fake_httpx:
            self.client._flush_outbox()
            self.assertEqual(fake_httpx.post.call_count, 0)

    def test_usage_report_updates_snapshot(self):
        self._login()
        with patch("core.quota_client.httpx") as fake_httpx:
            fake_httpx.post.return_value = _StubResponse(200, {
                "plan": "基础版", "daily_limit": 300, "shop_limit": 2,
                "used_today": 11, "exhausted": False, "expired": False,
                "expires_at": time.time() + 86400, "accepted": True})
            data = self.client.report_usage("msg-key-00000001")
        self.assertTrue(data["accepted"])
        self.assertEqual(self.client.snapshot()["used_today"], 11)

    def test_usage_report_failure_queues_outbox_and_replays(self):
        self._login()
        with patch("core.quota_client.httpx") as fake_httpx:
            fake_httpx.post.side_effect = RuntimeError("offline")
            self.assertIsNone(self.client.report_usage("msg-key-00000002"))
            self.assertTrue(qc._OUTBOX.exists())
            self.assertIn("msg-key-00000002", qc._OUTBOX.read_text(encoding="utf-8"))
        # next successful refresh flushes the queue; server already saw the id
        with patch("core.quota_client.httpx") as fake_httpx:
            replayed = []

            def post(url, json=None, headers=None, timeout=None):
                replayed.append(json["client_msg_id"])
                return _StubResponse(200, {"plan": "基础版", "daily_limit": 300,
                                           "shop_limit": 2, "used_today": 12,
                                           "exhausted": False, "expired": False,
                                           "expires_at": time.time() + 86400,
                                           "accepted": True})
            fake_httpx.post.side_effect = post
            fake_httpx.get.return_value = _StubResponse(200, {
                "plan": "基础版", "daily_limit": 300, "shop_limit": 2,
                "used_today": 12, "exhausted": False, "expired": False,
                "expires_at": time.time() + 86400})
            self.client.refresh_quota()
        self.assertIn("msg-key-00000002", replayed)
        self.assertFalse(qc._OUTBOX.exists())


class ReceptionGuardTests(unittest.TestCase):
    """The reception-side hook: _quota_block_reason must mirror the client."""

    def test_blocked_when_quota_exhausted(self):
        from core.reception_auto_reply import ReceptionAutoReply
        with patch("core.quota_client.quota_client") as fake_factory:
            fake_factory.return_value.can_generate.return_value = False
            self.assertEqual(ReceptionAutoReply._quota_block_reason(), "quota_exhausted")

    def test_passes_when_within_quota(self):
        from core.reception_auto_reply import ReceptionAutoReply
        with patch("core.quota_client.quota_client") as fake_factory:
            fake_factory.return_value.can_generate.return_value = True
            self.assertIsNone(ReceptionAutoReply._quota_block_reason())

    def test_fails_open_on_membership_crash(self):
        from core.reception_auto_reply import ReceptionAutoReply
        with patch("core.quota_client.quota_client", side_effect=RuntimeError("boom")):
            self.assertIsNone(ReceptionAutoReply._quota_block_reason())


if __name__ == "__main__":
    unittest.main()
