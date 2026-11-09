# -*- coding: utf-8 -*-
"""学习与对账工作台 UI：离屏实例化 + 注入临时库的功能验证。"""
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from core.reception_chat_record_bridge import ReceptionChatRecordBridge
from ui.learning_workspace import (LearningWorkspaceUI, parse_conversation,
                                   parse_order_line)


class WorkspaceHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["learning-workspace-tests"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from sqlalchemy.pool import NullPool
        from database.models import Base
        self.engine = create_engine(f"sqlite:///{Path(self.folder.name) / 'db.sqlite3'}",
                                    poolclass=NullPool)
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)
        self.addCleanup(self.engine.dispose)
        self.ledger = Path(self.folder.name) / "ledger.sqlite3"
        self._seed_chat()
        self._seed_ledger()
        from core.aftersale_actions import AddressTicketStore
        self.ticket_store = AddressTicketStore(
            Path(self.folder.name) / "tickets.sqlite3")
        from core.aftersale_executor import RefundExecutor
        # Executor must be injected: the default lives in runtime/ and would
        # leak real accumulated action history into the list assertion.
        refund_executor = RefundExecutor(
            path=Path(self.folder.name) / "refund_actions.sqlite3")
        self.ui = LearningWorkspaceUI(session_factory=self.session_factory,
                                      ledger_path=self.ledger,
                                      ticket_store=self.ticket_store,
                                      refund_executor=refund_executor)
        self.addCleanup(self.ui.deleteLater)

    def _seed_chat(self):
        from core.reception_auto_reply import ReceptionSnapshot

        def snapshot(text, mid):
            return ReceptionSnapshot(platform="pinduoduo", session_id="s-1",
                                     shop_id="854014318", operator_id="op",
                                     customer_uid="buyer-1", conversation_id="c-1",
                                     message_id=mid, source_text=text, page_epoch="1",
                                     observed_at=1000.0, identity_verified=True,
                                     direction="incoming", is_latest=True,
                                     is_unreplied=True, page_ready=True,
                                     observation_complete=True)

        bridge = ReceptionChatRecordBridge(session_factory=self.session_factory)
        key = "k" * 64
        self.assertTrue(bridge.record_buyer_message(snapshot("多久发货？", "m-1"),
                                                    message_key=key))
        self.assertTrue(bridge.record_reply(snapshot("多久发货？", "m-1"),
                                            "48小时内发货", message_key=key))
        self.key = key

    def _seed_ledger(self):
        con = sqlite3.connect(self.ledger)
        try:
            con.execute("CREATE TABLE IF NOT EXISTS reception_messages "
                        "(message_key TEXT PRIMARY KEY, status TEXT, updated_at REAL)")
            con.execute("CREATE TABLE IF NOT EXISTS reception_message_owners_v1 "
                        "(message_key TEXT PRIMARY KEY, owner TEXT)")
            con.execute("CREATE TABLE IF NOT EXISTS reception_store_unverified_v1 "
                        "(store_key TEXT PRIMARY KEY, message_key TEXT, owner TEXT)")
            # 与对话记录共用同一 message_key（真实桥语义：同轮同 key）。
            con.execute("INSERT INTO reception_messages VALUES (?,?,?)",
                        (self.key, "SENT_UNVERIFIED", time.time() - 7 * 3600))
            con.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)",
                        (self.key, "1" * 32))
            con.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?)",
                        ("f" * 64, self.key, "1" * 32))
            con.commit()
        finally:
            con.close()


class ParseHelperTests(unittest.TestCase):
    def test_parse_conversation_supports_aliases_and_fullwidth(self):
        rows = parse_conversation("买家: 地址填错了\n客服：稍等核对\n无效行\n人工: 记录一下")
        self.assertEqual(rows, [("customer", "地址填错了"),
                                ("assistant", "稍等核对"),
                                ("human", "记录一下")])

    def test_parse_order_line(self):
        self.assertEqual(parse_order_line("business_status=待发货; shipping_status=未发货"),
                         {"business_status": "待发货", "shipping_status": "未发货"})
        self.assertEqual(parse_order_line(""), {})


class AftersaleTabTests(WorkspaceHarness):
    class FakeTransport:
        """售后端点已接入的模拟：同意提交后官方状态 AGREE。"""

        def find_refund(self, *, platform, shop_id, order_id):
            return "r-1" if order_id else None

        def submit_refund_decision(self, *, refund_id, decision):
            return {"ok": True}

        def refund_status(self, *, refund_id):
            return {"status": "AGREE", "refund_id": refund_id}

    def test_refund_decision_display(self):
        self.ui.refund_amount_input.setText("3.5")
        self.ui.decide_refund_action()
        text = self.ui.refund_output.toPlainText()
        self.assertIn("自动同意", text)
        self.assertIn("正在为您办理", text)
        self.ui.refund_amount_input.setText("20")
        self.ui.decide_refund_action()
        self.assertIn("自动驳回", self.ui.refund_output.toPlainText())
        self.ui.refund_amount_input.setText("abc")
        self.ui.decide_refund_action()
        self.assertIn("数字金额", self.ui.refund_output.toPlainText())

    def test_address_ticket_roundtrip_and_copy(self):
        self.ui.ticket_tracking_input.setText("SF123")
        self.ui.ticket_old_input.setText("A市B区")
        self.ui.ticket_new_input.setText("C市D区")
        self.ui.add_address_ticket()
        self.assertEqual(self.ui.ticket_count_label.text(), "待处理 1 单")
        # 复制格式：单号-原地址-新地址
        self.ui.copy_pending_tickets()
        clipboard = QApplication.clipboard()
        self.assertIn("SF123-A市B区-C市D区", clipboard.text() if clipboard else "")
        # 已处理按钮
        self.ui.ticket_list.setCurrentRow(0)
        self.ui.mark_ticket_processed()
        self.assertEqual(self.ui.ticket_count_label.text(), "待处理 0 单")

    def test_address_ticket_requires_fields(self):
        self.ui.ticket_new_input.setText("C市D区")
        self.ui.add_address_ticket()
        self.assertIn("快递单号", self.ui.ticket_note.toPlainText())

    def test_refund_execute_confirmed_with_records(self):
        from core.aftersale_executor import RefundExecutor
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            executor = RefundExecutor(self.FakeTransport(),
                                      Path(folder) / "exec.sqlite3")
            ui2 = LearningWorkspaceUI(session_factory=self.session_factory,
                                      ledger_path=self.ledger,
                                      ticket_store=self.ticket_store,
                                      refund_executor=executor)
            self.addCleanup(ui2.deleteLater)
            ui2.refund_amount_input.setText("3.5")
            ui2.refund_order_input.setText("o-9")
            ui2.execute_refund_action()
            self.assertIn("已确认（有官方回执）", ui2.refund_output.toPlainText())
            self.assertEqual(ui2.refund_records.count(), 1)
            self.assertIn("confirmed", ui2.refund_records.item(0).text())

    def test_refund_execute_requires_order_id(self):
        self.ui.refund_amount_input.setText("3.5")
        self.ui.refund_order_input.setText("")
        self.ui.execute_refund_action()
        self.assertIn("订单号", self.ui.refund_output.toPlainText())

    def test_refund_execute_placeholder_transport_fails_gracefully(self):
        # 默认执行器=占位传输层（端点未抓包）：必须优雅失败，绝不伪造成功。
        self.ui.refund_amount_input.setText("3.5")
        self.ui.refund_order_input.setText("o-10")
        self.ui.execute_refund_action()
        self.assertIn("失败", self.ui.refund_output.toPlainText())
        self.assertIn("未接入", self.ui.refund_output.toPlainText())
        self.assertEqual(self.ui.refund_records.count(), 1)
        self.assertIn("failed", self.ui.refund_records.item(0).text())

    def test_learning_candidates_roundtrip(self):
        self.ui.refresh_candidates()
        self.assertEqual(self.ui.learn_count_label.text(), "候选 1 条")
        self.ui.candidate_list.setCurrentRow(0)
        detail = self.ui.candidate_detail.toPlainText()
        self.assertIn("多久发货？", detail)
        self.assertIn("48小时内发货", detail)

    def test_reviews_list_and_timeline(self):
        self.ui.refresh_reviews()
        self.assertIn("不确定发送 1 条 / 守卫 1 条",
                      self.ui.review_count_label.text())
        self.assertEqual(self.ui.review_list.count(), 2)  # 1 未确认 + 1 守卫
        self.ui.review_list.setCurrentRow(0)
        detail = self.ui.review_detail.toPlainText()
        self.assertIn("SENT_UNVERIFIED", detail)
        self.assertIn("买家", detail)
        self.assertIn("48小时内发货", detail)

    def test_remark_suggestions_generation(self):
        self.ui.remark_input.setPlainText(
            "买家: 你再不处理我就315投诉\n客服: 亲，给您加急处理")
        self.ui.remark_order_input.setPlainText("business_status=已发货")
        self.ui.generate_remark_suggestions()
        output = self.ui.remark_output.toPlainText()
        self.assertIn("[投诉倾向]", output)
        self.assertIn("315", output)

    def test_remark_requires_parseable_conversation(self):
        self.ui.remark_input.setPlainText("随便聊聊没有角色前缀")
        self.ui.generate_remark_suggestions()
        self.assertIn("未解析到对话", self.ui.remark_output.toPlainText())

    def test_pull_recent_conversation_from_reception_db(self):
        self.ui.remark_platform_input.setText("pinduoduo")
        self.ui.remark_shop_input.setText("854014318")
        self.ui.pull_recent_conversation()
        text = self.ui.remark_input.toPlainText()
        self.assertIn("买家: 多久发货？", text)
        self.assertIn("客服: 48小时内发货", text)
        # 旧→新：买家消息在前
        self.assertLess(text.index("买家:"), text.index("客服:"))
        self.assertIn("已拉取", self.ui.remark_output.toPlainText())

    def test_pull_requires_shop_id(self):
        self.ui.remark_shop_input.setText("")
        self.ui.pull_recent_conversation()
        self.assertIn("店铺ID", self.ui.remark_output.toPlainText())

    def test_log_tab_lazy_build(self):
        # B-39：默认不构建 LogUI（不抢注 loguru sink）；切到"运行日志"才建。
        self.assertFalse(self.ui._log_built)
        index = next(i for i in range(self.ui.tabs.count())
                     if self.ui.tabs.tabText(i) == "运行日志")
        self.ui.tabs.setCurrentIndex(index)
        self.assertTrue(self.ui._log_built)
        self.assertEqual(self.ui._log_host.count(), 1)
        self.assertIn("运行日志", self.ui.tabs.tabText(index))


if __name__ == "__main__":
    unittest.main()
