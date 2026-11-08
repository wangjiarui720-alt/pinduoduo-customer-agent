# -*- coding: utf-8 -*-
"""store_guarded 读取路径机会式结算：守卫不再必须重启才能解除。

仅由超时 SENT_UNVERIFIED 持有的门店守卫，在准入/恢复 tick 查询守卫时
按同一 TTL 结算（CANCELLED + 删守卫行），新鲜守卫保持拦截。
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.reception_auto_reply import ReceptionAutoReply, _store_key


def _key(tag):
    return (str(tag) * 64)[:64]


class StoreGuardSelfSettleTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "ledger.sqlite3"
        self.core = None
        # TTL=0 构造：跳过启动结算，单独验证读取路径行为。
        with mock.patch.dict(os.environ, {"PDD_SENT_UNVERIFIED_TTL_HOURS": "0"}):
            self.core = ReceptionAutoReply(ledger_path=self.path, generator=lambda job: "回复")
        self.store_a = _store_key("pinduoduo", "111111111")
        self.store_b = _store_key("pinduoduo", "222222222")
        with self.core._ledger._connect() as con:
            # 店A：10 小时前的陈旧不确定发送（守卫合法：消息+owner+守卫齐备）。
            con.execute("INSERT INTO reception_messages VALUES (?,?,?)",
                        (_key("a"), "SENT_UNVERIFIED", time.time() - 10 * 3600))
            con.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)",
                        (_key("a"), "1" * 32))
            con.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)",
                        (self.store_a, _key("a"), "1" * 32, "2" * 32))
            # 店B：60 秒前的新鲜不确定发送。
            con.execute("INSERT INTO reception_messages VALUES (?,?,?)",
                        (_key("b"), "SENT_UNVERIFIED", time.time() - 60))
            con.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)",
                        (_key("b"), "3" * 32))
            con.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)",
                        (self.store_b, _key("b"), "3" * 32, "4" * 32))

    def test_stale_guard_settled_on_read_path(self):
        with mock.patch.dict(os.environ, {"PDD_SENT_UNVERIFIED_TTL_HOURS": "6"}):
            self.assertFalse(self.core.store_guarded("pinduoduo", "111111111"))
            self.assertTrue(self.core.store_guarded("pinduoduo", "222222222"))
        with self.core._ledger._connect() as con:
            self.assertEqual(
                con.execute("SELECT status FROM reception_messages WHERE message_key=?",
                            (_key("a"),)).fetchone(), ("CANCELLED",))
            self.assertIsNone(
                con.execute("SELECT 1 FROM reception_store_unverified_v1 WHERE store_key=?",
                            (self.store_a,)).fetchone())
            self.assertIsNotNone(
                con.execute("SELECT 1 FROM reception_store_unverified_v1 WHERE store_key=?",
                            (self.store_b,)).fetchone())

    def test_disabled_ttl_keeps_guard(self):
        with mock.patch.dict(os.environ, {"PDD_SENT_UNVERIFIED_TTL_HOURS": "0"}):
            self.assertTrue(self.core.store_guarded("pinduoduo", "111111111"))
        with self.core._ledger._connect() as con:
            self.assertEqual(
                con.execute("SELECT status FROM reception_messages WHERE message_key=?",
                            (_key("a"),)).fetchone(), ("SENT_UNVERIFIED",))

    def test_invalid_env_falls_back_to_default(self):
        with mock.patch.dict(os.environ, {"PDD_SENT_UNVERIFIED_TTL_HOURS": "abc"}):
            self.assertFalse(self.core.store_guarded("pinduoduo", "111111111"))

    def test_unguarded_store_takes_fast_path(self):
        with mock.patch.dict(os.environ, {"PDD_SENT_UNVERIFIED_TTL_HOURS": "6"}):
            self.assertFalse(self.core.store_guarded("pinduoduo", "999999999"))


if __name__ == "__main__":
    unittest.main()
