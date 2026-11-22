# -*- coding: utf-8 -*-
"""B-36 售后动作核心：退款决策边界 + 改地址工单存储。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.aftersale_actions import AddressTicketStore, decide_refund


class RefundDecisionTests(unittest.TestCase):
    def test_small_amount_auto_approves_with_pending_wording(self):
        result = decide_refund(400)
        self.assertEqual(result["decision"], "auto_approve")
        self.assertEqual(result["amount_cents"], 400)
        # 验收红线：无执行证明不承诺已完成——草稿不得出现"已退款/已到账"。
        self.assertNotIn("已退款", result["draft"])
        self.assertNotIn("已到账", result["draft"])
        self.assertIn("正在为您办理", result["draft"])

    def test_boundary_inclusive_at_cap(self):
        self.assertEqual(decide_refund(400)["decision"], "auto_approve")
        self.assertEqual(decide_refund(401)["decision"], "auto_reject")

    def test_large_amount_auto_rejects_with_draft(self):
        result = decide_refund(2000)
        self.assertEqual(result["decision"], "auto_reject")
        self.assertIn("暂不符合退款条件", result["draft"])

    def test_bad_amount_transfers_to_human(self):
        for bad in (None, 0, -100, "abc", object()):
            result = decide_refund(bad)
            self.assertEqual(result["decision"], "human", repr(bad))
            self.assertEqual(result["draft"], "")

    def test_env_override(self):
        os.environ["PDD_AUTO_REFUND_MAX_YUAN"] = "2"
        try:
            self.assertEqual(decide_refund(300)["decision"], "auto_reject")
            self.assertEqual(decide_refund(200)["decision"], "auto_approve")
        finally:
            os.environ.pop("PDD_AUTO_REFUND_MAX_YUAN")
        # 显式参数优先且非法 env 不抛错
        os.environ["PDD_AUTO_REFUND_MAX_YUAN"] = "junk"
        try:
            self.assertEqual(decide_refund(400)["decision"], "auto_approve")
        finally:
            os.environ.pop("PDD_AUTO_REFUND_MAX_YUAN")
        self.assertEqual(decide_refund(500, max_auto_cents=500)["decision"],
                         "auto_approve")


class AddressTicketTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = AddressTicketStore(Path(self.folder.name) / "t.sqlite3")

    def test_create_list_and_dedupe(self):
        first = self.store.create_ticket(tracking_no="SF001", old_address="A市B区",
                                         new_address="C市D区")
        self.assertIsNotNone(first)
        dup = self.store.create_ticket(tracking_no="SF001", old_address="A市B区",
                                       new_address="C市D区")
        self.assertEqual(dup, first)  # 同单号+同新地址去重
        self.assertEqual(self.store.create_ticket(tracking_no="",
                                                  new_address="x"), None)
        tickets = self.store.list_tickets(status="pending")
        self.assertEqual(len(tickets), 1)
        self.assertEqual(tickets[0]["old_address"], "A市B区")

    def test_mark_processed_idempotent(self):
        tid = self.store.create_ticket(tracking_no="SF002", old_address="A",
                                       new_address="B")
        self.assertEqual(self.store.mark_processed([tid, tid, "x", None]), 1)
        self.assertEqual(self.store.mark_processed([tid]), 0)  # 已处理不重复计数
        self.assertEqual(self.store.list_tickets(status="pending"), [])
        self.assertEqual(self.store.list_tickets(status="processed")[0]["id"], tid)

    def test_format_for_express(self):
        self.store.create_ticket(tracking_no="SF003", old_address="A市1号",
                                 new_address="B市2号")
        self.store.create_ticket(tracking_no="SF004", old_address="C市3号",
                                 new_address="D市4号")
        tid = self.store.create_ticket(tracking_no="SF005", old_address="E市5号",
                                       new_address="F市6号")
        self.store.mark_processed([tid])
        text = AddressTicketStore.format_for_express(self.store.list_tickets())
        self.assertEqual(sorted(text.splitlines()),
                         ["SF003-A市1号-B市2号", "SF004-C市3号-D市4号"])
        # 已处理工单不进快递格式
        self.assertNotIn("SF005", text)


if __name__ == "__main__":
    unittest.main()
