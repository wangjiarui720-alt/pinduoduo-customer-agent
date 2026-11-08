# -*- coding: utf-8 -*-
"""SENT_UNVERIFIED 超时自动结算测试（防门店守卫永久卡死）。"""
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.reception_auto_reply import _Ledger


class SettleStaleUnverifiedTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.path = Path(self._tmp.name) / "ledger.sqlite3"
        self.ledger = _Ledger(self.path)
        with self.ledger._connect() as con:
            con.execute("INSERT INTO reception_messages VALUES (?,?,?)",
                        ("k_old", "SENT_UNVERIFIED", time.time() - 10 * 3600))
            con.execute("INSERT INTO reception_messages VALUES (?,?,?)",
                        ("k_new", "SENT_UNVERIFIED", time.time() - 60))
            con.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)",
                        ("store_a", "k_old", "owner1", "res1"))
            con.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)",
                        ("store_b", "k_new", "owner2", "res2"))

    def test_stale_rows_settled_and_guard_lifted(self):
        """超过 TTL 的 SENT_UNVERIFIED 结算为 CANCELLED 并解除门店守卫。"""
        settled = self.ledger.settle_stale_unverified(6 * 3600)
        self.assertEqual(settled, 1)
        with self.ledger._connect() as con:
            self.assertEqual(
                con.execute("SELECT status FROM reception_messages WHERE message_key='k_old'").fetchone(),
                ("CANCELLED",))
            self.assertEqual(
                con.execute("SELECT status FROM reception_messages WHERE message_key='k_new'").fetchone(),
                ("SENT_UNVERIFIED",))
            self.assertIsNone(
                con.execute("SELECT 1 FROM reception_store_unverified_v1 WHERE store_key='store_a'").fetchone())
            self.assertIsNotNone(
                con.execute("SELECT 1 FROM reception_store_unverified_v1 WHERE store_key='store_b'").fetchone())

    def test_fresh_rows_untouched(self):
        # TTL=1h：只有 10 小时前那行过期，60 秒前的保留。
        self.assertEqual(self.ledger.settle_stale_unverified(3600), 1)
        with self.ledger._connect() as con:
            self.assertEqual(
                con.execute("SELECT status FROM reception_messages WHERE message_key='k_old'").fetchone(),
                ("CANCELLED",))
            self.assertEqual(
                con.execute("SELECT status FROM reception_messages WHERE message_key='k_new'").fetchone(),
                ("SENT_UNVERIFIED",))

    def test_invalid_ttl_disabled(self):
        self.assertEqual(self.ledger.settle_stale_unverified(0), 0)
        self.assertEqual(self.ledger.settle_stale_unverified(-5), 0)

    def test_settlement_writes_audit_and_fence_stays_intact(self):
        """TTL 结算留审计痕，但绝不写 origin——CANCELLED 不可被重新认领。

        origin 是 reclaim_cancelled_target 的重发栅栏；TTL 结算的发送
        恰是"可能已送达"的不确定场景，带 origin 就能重发，是漏洞。
        """
        self.assertEqual(self.ledger.settle_stale_unverified(6 * 3600), 1)
        with self.ledger._connect() as con:
            self.assertEqual(
                con.execute("SELECT settled_at, ttl_seconds, status_before FROM "
                            "reception_settlement_audit_v1 WHERE message_key='k_old'"
                            ).fetchone()[1:], (6 * 3600, "SENT_UNVERIFIED"))
            self.assertIsNone(
                con.execute("SELECT 1 FROM reception_unsent_origin_v1 "
                            "WHERE message_key='k_old'").fetchone())
        self.assertFalse(self.ledger.reclaim_cancelled_target("k_old"))


if __name__ == "__main__":
    unittest.main()


if __name__ == "__main__":
    unittest.main()
