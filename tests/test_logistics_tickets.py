"""物流工单 P1 核心：意图识别、去重、状态流转。"""
import tempfile
import unittest
from pathlib import Path

from core.logistics_tickets import (LogisticsTicketStore, detect_ticket_intent)


class IntentTests(unittest.TestCase):
    def test_urge_dispatch_requires_shipped_order(self):
        matched = detect_ticket_intent("快递怎么还没派送", shipped=True)
        self.assertEqual(matched["type"], "urge_dispatch")
        # 订单未发货时催派/拦截不成立
        self.assertIsNone(detect_ticket_intent("快递怎么还没派送", shipped=False))

    def test_urging_shipment_is_not_a_ticket(self):
        for text in ("什么时候发货", "几天能发货", "发货了吗"):
            with self.subTest(text=text):
                self.assertIsNone(detect_ticket_intent(text, shipped=False))

    def test_intercept_and_change_address(self):
        self.assertEqual(detect_ticket_intent("帮我拦截这个包裹", shipped=True)["type"], "intercept")
        self.assertEqual(detect_ticket_intent("地址写错了，能改地址吗", shipped=False)["type"],
                         "change_address")

    def test_unknown_state_still_matches_by_keyword(self):
        matched = detect_ticket_intent("麻烦帮我拦截一下")
        self.assertEqual(matched["type"], "intercept")

    def test_empty_text_returns_none(self):
        self.assertIsNone(detect_ticket_intent("   "))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = LogisticsTicketStore(Path(self.folder.name) / "tickets.sqlite3")

    def test_create_and_get(self):
        ticket = self.store.create_ticket(platform="pinduoduo", shop_id="348438542",
                                          ticket_type="intercept", order_id="261019-123",
                                          reason_text="买家申请拦截")
        self.assertEqual(ticket["status"], "pending")
        self.assertEqual(self.store.get_ticket(ticket["id"])["ticket_type"], "intercept")

    def test_dedup_same_order_type_within_window(self):
        first = self.store.create_ticket(platform="pinduoduo", shop_id="s1",
                                         ticket_type="urge_dispatch", order_id="o1", now=1000.0)
        self.assertIsNotNone(first)
        self.assertIsNone(self.store.create_ticket(platform="pinduoduo", shop_id="s1",
                                                   ticket_type="urge_dispatch", order_id="o1",
                                                   now=1000.0 + 3600))
        # 不同订单/不同类型不受影响
        self.assertIsNotNone(self.store.create_ticket(platform="pinduoduo", shop_id="s1",
                                                       ticket_type="urge_dispatch",
                                                       order_id="o2", now=1000.0 + 3600))
        # 窗口外可重建
        self.assertIsNotNone(self.store.create_ticket(platform="pinduoduo", shop_id="s1",
                                                       ticket_type="urge_dispatch",
                                                       order_id="o1", now=1000.0 + 25 * 3600))

    def test_closed_ticket_does_not_block_new_one(self):
        first = self.store.create_ticket(platform="douyin", shop_id="s2",
                                         ticket_type="intercept", order_id="o3", now=1000.0)
        self.store.update_status(first["id"], "done", now=1100.0)
        self.assertIsNotNone(self.store.create_ticket(platform="douyin", shop_id="s2",
                                                       ticket_type="intercept", order_id="o3",
                                                       now=1200.0))

    def test_status_flow_records_history(self):
        ticket = self.store.create_ticket(platform="pinduoduo", shop_id="s1",
                                          ticket_type="change_address", order_id="o4")
        self.store.update_status(ticket["id"], "submitted", note="已在群内提交")
        self.store.update_status(ticket["id"], "replied", note="快递回复已改")
        flow = [entry["to_status"] for entry in self.store.history(ticket["id"])]
        self.assertEqual(flow, ["pending", "submitted", "replied"])
        self.assertEqual(self.store.get_ticket(ticket["id"])["status"], "replied")

    def test_filters_and_validation(self):
        self.store.create_ticket(platform="pinduoduo", shop_id="s1", ticket_type="intercept")
        self.store.create_ticket(platform="douyin", shop_id="s2", ticket_type="intercept")
        self.assertEqual(len(self.store.list_tickets(platform="douyin")), 1)
        self.assertEqual(len(self.store.list_tickets(shop_id="s1")), 1)
        with self.assertRaises(ValueError):
            self.store.create_ticket(platform="taobao", shop_id="s", ticket_type="intercept")
        with self.assertRaises(ValueError):
            self.store.create_ticket(platform="pinduoduo", shop_id="s", ticket_type="refund")
        with self.assertRaises(ValueError):
            self.store.list_tickets(status="unknown")


if __name__ == "__main__":
    unittest.main()
