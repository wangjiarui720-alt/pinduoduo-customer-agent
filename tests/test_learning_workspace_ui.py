# -*- coding: utf-8 -*-
"""学习与对账工作台 UI：离屏实例化 + 注入临时库的功能验证。"""
import os
import sqlite3
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QListWidget, QListWidgetItem, QMessageBox, QScrollArea, QStackedWidget, QWidget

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
        self.assertIn("建议同意", text)
        self.assertIn("尚未执行平台动作", text)
        self.assertIn("正在为您办理", text)
        self.ui.refund_amount_input.setText("20")
        self.ui.decide_refund_action()
        self.assertIn("建议驳回", self.ui.refund_output.toPlainText())
        self.ui.refund_amount_input.setText("abc")
        self.ui.decide_refund_action()
        self.assertIn("数字金额", self.ui.refund_output.toPlainText())

    def test_nonfinite_refund_amount_never_calls_decision_or_executor(self):
        self.ui.refund_order_input.setText('synthetic-order')
        for raw in ('nan', 'inf', '-inf', '1e308', '4.001', '2.675'):
            with self.subTest(raw=raw), patch('ui.learning_workspace.decide_refund') as decision, \
                 patch.object(self.ui._refund_executor, 'execute') as execute:
                self.ui.refund_amount_input.setText(raw)
                self.ui.decide_refund_action()
                self.assertIn('有限', self.ui.refund_output.toPlainText())
                self.ui.execute_refund_action()
                self.assertIn('有限', self.ui.refund_output.toPlainText())
                decision.assert_not_called()
                execute.assert_not_called()

    def test_refund_amount_is_passed_as_exact_cents(self):
        for raw, expected in (('4.00', 400), ('4.01', 401), ('.5', 50), ('-0.01', -1)):
            with self.subTest(raw=raw), patch('ui.learning_workspace.decide_refund',
                                               return_value={'decision':'human','reason':'test','draft':''}) as decide:
                self.ui.refund_amount_input.setText(raw)
                self.ui.decide_refund_action()
                decide.assert_called_once_with(expected)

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
        self.assertEqual(self.ui.learn_count_label.text(), "本次读取到 1 条候选")
        self.ui.candidate_list.setCurrentRow(0)
        detail = self.ui.candidate_detail.toPlainText()
        self.assertIn("多久发货？", detail)
        self.assertIn("48小时内发货", detail)

    def test_mark_record_reports_limitations_after_refresh(self):
        self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(0)
        with patch.object(QMessageBox, 'exec', return_value=QMessageBox.StandardButton.Yes):
            self.ui.mark_selected_learned()
        text = self.ui.candidate_detail.toPlainText()
        self.assertIn('已标记回复记录', text)
        self.assertIn('未导入知识库', text)
        self.assertIn('未训练模型', text)
        self.assertEqual(self.ui.candidate_list.count(), 0)
        self.assertIn('可能为空或读取异常', self.ui.learn_count_label.text())

    def test_mark_failure_preserves_candidate_for_review(self):
        self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(0)
        with patch.object(self.ui, '_mark_learned_confirmed', return_value=0):
            self.ui.mark_selected_learned()
        self.assertEqual(self.ui.candidate_list.count(), 1)
        self.assertEqual(self.ui.candidate_list.currentRow(), 0)
        self.assertIn('未确认标记成功', self.ui.candidate_detail.toPlainText())

    def test_candidate_refresh_preserves_selection_by_record_and_read_error(self):
        self.ui.refresh_candidates()
        original = dict(self.ui._candidates[0])
        other = dict(original, assistant_record_id=98765, customer_record_id=98764,
                     question='另一位买家的咨询')
        with patch('ui.learning_workspace.harvest_pairs', return_value=[original, other]):
            self.ui.refresh_candidates()
            self.ui.candidate_list.setCurrentRow(0)
        with patch('ui.learning_workspace.harvest_pairs', return_value=[other, original]):
            self.ui.refresh_candidates()
        self.assertEqual(self.ui.candidate_list.currentRow(), 1)
        self.assertIn(original['question'], self.ui.candidate_detail.toPlainText())
        with patch('ui.learning_workspace.harvest_pairs', side_effect=RuntimeError('synthetic')):
            self.ui.refresh_candidates()
        self.assertEqual(self.ui.candidate_list.currentRow(), 1)
        self.assertIn(original['question'], self.ui.candidate_detail.toPlainText())
        self.assertFalse(self.ui.learn_mark_btn.isEnabled())
        self.assertIn('读取失败', self.ui.learn_count_label.text())
        with patch('ui.learning_workspace.mark_learned') as mark:
            self.ui.mark_selected_learned()
        mark.assert_not_called()

    def test_malformed_candidate_refresh_keeps_last_readable_selection(self):
        self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(0)
        detail = self.ui.candidate_detail.toPlainText()
        candidate = dict(self.ui._candidates[0])
        for bad_rows in ([{"question": 42}], [dict(candidate, assistant_record_id=True)],
                         [candidate, dict(candidate, question="另一条问题")]):
            with patch("ui.learning_workspace.harvest_pairs", return_value=bad_rows):
                self.ui.refresh_candidates()
            self.assertFalse(self.ui._candidate_read_valid)
            self.assertFalse(self.ui.learn_mark_btn.isEnabled())
        self.assertEqual(self.ui.candidate_list.currentRow(), 0)
        self.assertEqual(self.ui.candidate_detail.toPlainText(), detail)
        self.assertFalse(self.ui.learn_mark_btn.isEnabled())
        self.assertIn("读取失败", self.ui.learn_count_label.text())

    def test_confirmation_cannot_mark_a_stale_selection_after_refresh(self):
        self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(0)
        def change_during_confirmation(*_args):
            self.ui.refresh_candidates()
            return QMessageBox.StandardButton.Yes
        with patch.object(QMessageBox, 'exec', autospec=True, side_effect=change_during_confirmation), \
             patch('ui.learning_workspace.mark_learned') as mark:
            self.ui.mark_selected_learned()
        mark.assert_not_called()
        self.assertIn('候选或选择已变化', self.ui.learn_count_label.text())

    def test_mark_return_does_not_overwrite_new_selection(self):
        self.ui.refresh_candidates()
        original = dict(self.ui._candidates[0])
        other = dict(original, assistant_record_id=98765, customer_record_id=98764,
                     question='另一条问题')
        with patch('ui.learning_workspace.harvest_pairs', return_value=[original, other]):
            self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(0)
        def write(*_args, **_kwargs):
            self.ui.candidate_list.setCurrentRow(1)
            return 1
        with patch.object(QMessageBox, 'exec', return_value=QMessageBox.StandardButton.Yes), \
             patch('ui.learning_workspace.mark_learned', side_effect=write):
            self.ui.mark_selected_learned()
        self.assertEqual(self.ui.candidate_list.currentRow(), 1)
        self.assertIn('另一条问题', self.ui.candidate_detail.toPlainText())
        self.assertIn('当前选择已变化', self.ui.learn_count_label.text())

    def test_candidates_without_shop_identity_do_not_use_historical_name_as_scope(self):
        self.ui.refresh_candidates()
        row = dict(self.ui._candidates[0], platform="", shop_key="", shop_name="历史店名")
        with patch("ui.learning_workspace.harvest_pairs", return_value=[row]):
            self.ui.refresh_candidates()
        combo = self.ui.candidate_shop_filter
        self.assertEqual(combo.itemData(1), ("", ""))
        self.assertEqual(combo.itemText(1), "旧数据 / 未记录店铺")
        self.assertIn("历史店名", self.ui.candidate_list.item(0).text())

    def test_long_candidate_shop_name_does_not_expand_filter_minimum_width(self):
        self.ui.refresh_candidates()
        combo = self.ui.candidate_shop_filter
        original_width = combo.minimumSizeHint().width()
        name = "示例店铺" * 50
        candidate = dict(self.ui._candidates[0], shop_name=name)
        with patch("ui.learning_workspace.harvest_pairs", return_value=[candidate]):
            self.ui.refresh_candidates()
        self.assertIn(name, combo.itemText(1))
        self.assertEqual(combo.minimumSizeHint().width(), original_width)

    def test_candidate_confirmation_expires_when_shop_filter_changes(self):
        self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(0)

        def change_shop_during_confirmation(*_args):
            self.ui.candidate_shop_filter.setCurrentIndex(1)
            self.assertTrue(self.ui.candidate_list.item(0).isSelected())
            return QMessageBox.StandardButton.Yes

        with patch.object(QMessageBox, "exec", autospec=True, side_effect=change_shop_during_confirmation), \
             patch("ui.learning_workspace.mark_learned") as mark:
            self.ui.mark_selected_learned()
        mark.assert_not_called()
        self.assertIn("已变化", self.ui.learn_count_label.text())

    def test_candidate_shop_filter_uses_platform_and_keeps_missing_scope(self):
        self.ui.refresh_candidates()
        original = dict(self.ui._candidates[0], platform="douyin", shop_key="same", shop_name="示例女装")
        other = dict(original, platform="pinduoduo", assistant_record_id=98765)
        with patch("ui.learning_workspace.harvest_pairs", return_value=[original, other]):
            self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(1)
        combo = self.ui.candidate_shop_filter
        self.assertEqual(combo.itemText(1), "douyin / 示例女装（same）")
        combo.setCurrentIndex(1)
        self.assertTrue(self.ui.candidate_list.item(1).isHidden())
        self.assertFalse(self.ui.learn_mark_btn.isEnabled())
        self.assertIn("当前店铺显示 1 条", self.ui.learn_count_label.text())
        with patch("ui.learning_workspace.harvest_pairs", return_value=[other]):
            self.ui.refresh_candidates()
        self.assertEqual(combo.currentData(), ("douyin", "same"))
        self.assertTrue(self.ui.candidate_list.item(0).isHidden())
        self.assertIn("当前店铺显示 0 条", self.ui.learn_count_label.text())

    def test_candidate_refresh_preserves_scrolled_list_position(self):
        self.ui.refresh_candidates()
        original = self.ui._candidates[0]
        rows = [dict(original, assistant_record_id=2000 + i) for i in range(80)]
        with patch("ui.learning_workspace.harvest_pairs", return_value=rows):
            self.ui.refresh_candidates()
            self.ui.candidate_list.doItemsLayout()
            bar = self.ui.candidate_list.verticalScrollBar()
            bar.setValue(10)
            self.assertEqual(bar.value(), 10)
            self.ui.refresh_candidates()
            self.assertEqual(bar.value(), 10)

    def test_refresh_does_not_restore_deselected_candidate(self):
        self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(0)
        self.ui.candidate_list.clearSelection()
        self.assertEqual(self.ui.candidate_list.currentRow(), 0)
        self.assertEqual(self.ui.candidate_detail.toPlainText(), '')
        self.ui.refresh_candidates()
        self.assertFalse(self.ui.candidate_list.selectedItems())
        self.assertFalse(self.ui.learn_mark_btn.isEnabled())
        self.assertEqual(self.ui.candidate_detail.toPlainText(), '')

    def test_deselecting_candidate_during_confirmation_prevents_write(self):
        self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(0)

        def confirm(box):
            self.assertEqual(box.defaultButton(), box.button(QMessageBox.StandardButton.Cancel))
            self.ui.candidate_list.clearSelection()
            self.assertEqual(self.ui.candidate_list.currentRow(), 0)
            return QMessageBox.StandardButton.Yes

        with patch.object(QMessageBox, 'exec', new=confirm), \
             patch('ui.learning_workspace.mark_learned') as mark:
            self.ui.mark_selected_learned()
        mark.assert_not_called()
        self.assertFalse(self.ui.learn_mark_btn.isEnabled())
        self.assertIn('选择已变化', self.ui.learn_count_label.text())

    def test_reentrant_mark_during_confirmation_submits_only_once(self):
        self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(0)
        def confirm(*_args):
            self.assertFalse(self.ui.learn_mark_btn.isEnabled())
            self.ui.mark_selected_learned()
            return QMessageBox.StandardButton.Yes
        with patch.object(QMessageBox, 'exec', side_effect=confirm) as dialog, \
             patch('ui.learning_workspace.mark_learned', return_value=1) as mark:
            self.ui.mark_selected_learned()
        dialog.assert_called_once()
        mark.assert_called_once()
        self.assertFalse(self.ui._candidate_mark_busy)
        self.assertTrue(self.ui.learn_mark_btn.isEnabled())

    def test_selection_change_during_refresh_does_not_restore_old_row(self):
        self.ui.refresh_candidates()
        first = dict(self.ui._candidates[0])
        second = dict(first, assistant_record_id=98765, customer_record_id=98764,
                      question='另一条问题')
        with patch('ui.learning_workspace.harvest_pairs', return_value=[first, second]):
            self.ui.refresh_candidates()
        self.ui.candidate_list.setCurrentRow(0)
        def read(*_args, **_kwargs):
            self.ui.candidate_list.setCurrentRow(1)
            return [first, second]
        with patch('ui.learning_workspace.harvest_pairs', side_effect=read):
            self.ui.refresh_candidates()
        self.assertEqual(self.ui.candidate_list.currentRow(), 1)
        self.assertIn('另一条问题', self.ui.candidate_detail.toPlainText())
        self.assertFalse(self.ui.learn_mark_btn.isEnabled())
        self.assertIn('选择在刷新期间发生变化', self.ui.learn_count_label.text())

    def test_reviews_list_and_timeline(self):
        self.ui.refresh_reviews()
        notice = self.ui.findChild(QLabel, 'reviewScopeNotice')
        self.assertIsNotNone(notice)
        self.assertIn('不包含已超时结算', notice.text())
        self.assertIn('不代表平台送达', notice.text())
        self.assertIn("不确定发送 1 条 / 守卫 1 条",
                      self.ui.review_count_label.text())
        self.assertEqual(self.ui.review_list.count(), 2)  # 1 未确认 + 1 守卫
        self.ui.review_list.setCurrentRow(0)
        detail = self.ui.review_detail.toPlainText()
        self.assertIn("SENT_UNVERIFIED", detail)
        self.assertRegex(detail, r"账本状态更新时间（本地）：\d{4}-\d{2}-\d{2}")
        self.assertIn("缺少平台或店铺标识", detail)
        self.assertIn("买家", detail)
        self.assertIn("48小时内发货", detail)
        with patch("ui.learning_workspace.record_timeline", return_value={
            "message_key": "another-message",
            "send_status": "SENT",
            "events": [{"content": "其他会话内容"}],
        }):
            self.ui._show_review_timeline(0)
        detail = self.ui.review_detail.toPlainText()
        self.assertIn("时间线与选中消息不一致", detail)
        self.assertNotIn("其他会话内容", detail)
        with patch("ui.learning_workspace.record_timeline", return_value={
            "message_key": self.key, "send_status": "SENT", "events": [],
        }):
            self.ui._show_review_timeline(0)
        self.assertIn("平台消息回执或买家收件", self.ui.review_detail.toPlainText())

    def test_recent_cancelled_lookup_is_scoped_and_reports_settlement(self):
        self.ui.review_history_shop.setText('shop-a')
        events = [
            {'message_key': 'key-1', 'send_status': 'CANCELLED', 'content': '回复预览', 'recorded_at': '12:00', 'platform': '', 'role': 'assistant', 'shop_key': 'shop-a'},
            {'message_key': 'key-1', 'send_status': 'CANCELLED', 'content': '问题', 'recorded_at': '12:00', 'platform': 'douyin', 'role': 'customer', 'shop_key': 'shop-a'},
            {'message_key': 'key-2', 'send_status': 'SENT', 'content': '其他'},
            {'message_key': 'key-3', 'send_status': 'CANCELLED', 'content': '其他店', 'platform': 'douyin', 'shop_key': 'shop-b'},
            {'message_key': 'key-4', 'send_status': 'CANCELLED', 'content': '其他平台', 'platform': 'pinduoduo', 'shop_key': 'shop-a'},
        ]
        timeline = {'send_status': 'CANCELLED', 'settlement': {'kind': 'ttl_auto'}}
        with patch('ui.learning_workspace.shop_events', return_value=events) as search, \
             patch('ui.learning_workspace.record_timeline', return_value=timeline):
            self.ui._search_review_history()
            self.assertEqual(search.call_args.kwargs['shop_id'], 'shop-a')
            self.assertEqual(search.call_args.kwargs['platform'], 'douyin')
            self.assertEqual(search.call_args.kwargs['limit'], 50)
            self.assertEqual(self.ui.review_history_list.count(), 1)
            self.assertIn("问题", self.ui.review_history_list.item(0).text())
            self.ui.review_history_list.setCurrentRow(0)
            self.assertIn('超时自动结算', self.ui.review_history_detail.toPlainText())
            self.assertIn('不代表平台送达', self.ui.review_history_detail.toPlainText())
            self.assertIn("消息标识：key-1", self.ui.review_history_detail.toPlainText())
            self.assertIn("无法核对平台与店铺归属", self.ui.review_history_detail.toPlainText())
            self.ui._search_review_history()
            self.assertEqual(self.ui._selected_history_key(), "key-1")
            self.assertIn("消息标识：key-1", self.ui.review_history_detail.toPlainText())
            timeline["send_status"] = "SENT"
            self.ui._show_history_timeline()
            self.assertIn("请重新查询", self.ui.review_history_detail.toPlainText())
            self.assertNotIn("超时自动结算", self.ui.review_history_detail.toPlainText())
        self.ui.review_history_shop.setText('shop-b')
        self.assertEqual(self.ui.review_history_list.count(), 0)
        self.assertEqual(self.ui.review_history_detail.toPlainText(), '')

    def test_recent_cancelled_lookup_discards_results_when_shop_changes(self):
        self.ui.review_history_shop.setText('shop-a')
        def search(*_args, **_kwargs):
            self.ui.review_history_shop.setText('shop-b')
            return [{'message_key': 'key-a', 'send_status': 'CANCELLED'}]
        with patch('ui.learning_workspace.shop_events', side_effect=search):
            self.ui._search_review_history()
        self.assertEqual(self.ui.review_history_list.count(), 0)
        self.assertIn('条件已更改', self.ui.review_history_status.text())

    def test_history_search_recovers_after_malformed_response(self):
        ui = self.ui
        ui.review_history_shop.setText('shop-a')
        row = {'message_key': 'key-1', 'send_status': 'CANCELLED',
               'platform': 'douyin', 'shop_key': 'shop-a'}
        with patch('ui.learning_workspace.shop_events', side_effect=[[row], [None], []]):
            ui._search_review_history()
            original = ui.review_history_list.item(0).text()
            ui._search_review_history()
            self.assertIn('返回格式异常', ui.review_history_status.text())
            self.assertEqual(ui.review_history_list.item(0).text(), original)
            self.assertFalse(ui.review_history_list.isEnabled())
            with patch('ui.learning_workspace.record_timeline') as read:
                ui.review_history_list.setCurrentRow(0)
                read.assert_not_called()
            ui._search_review_history()
        self.assertEqual(ui.review_history_list.count(), 0)
        self.assertTrue(ui.review_history_list.isEnabled())
        self.assertIn('最近 50 条聊天记录中未找到', ui.review_history_status.text())

    def test_recent_cancelled_lookup_hides_mismatched_timeline(self):
        self.ui.review_history_shop.setText('shop-a')
        events = [{'message_key': 'key-1', 'send_status': 'CANCELLED',
                   'platform': 'douyin', 'shop_key': 'shop-a'}]
        for shop, platform in (('shop-b', 'douyin'), ('shop-a', 'pinduoduo')):
            with self.subTest(shop=shop, platform=platform):
                timeline = {'send_status': 'CANCELLED', 'events': [
                    {'role': 'customer', 'shop_key': shop, 'platform': platform, 'content': '不应展示'},
                ]}
                with patch('ui.learning_workspace.shop_events', return_value=events), \
                     patch('ui.learning_workspace.record_timeline', return_value=timeline):
                    self.ui._search_review_history()
                    self.ui.review_history_list.setCurrentRow(0)
                self.assertIn('店铺归属待核验', self.ui.review_history_detail.toPlainText())
                self.assertNotIn('不应展示', self.ui.review_history_detail.toPlainText())

    def test_history_timeline_discarded_when_selection_is_cleared(self):
        ui = self.ui
        ui.review_history_shop.setText('shop-a')
        events = [{'message_key': 'key-1', 'send_status': 'CANCELLED',
                   'platform': 'douyin', 'shop_key': 'shop-a'}]

        def read_timeline(*args, **kwargs):
            ui.review_history_list.clearSelection()
            return {'send_status': 'CANCELLED', 'events': []}

        with patch('ui.learning_workspace.shop_events', return_value=events), \
             patch('ui.learning_workspace.record_timeline', side_effect=read_timeline) as read:
            ui._search_review_history()
            ui.review_history_list.setCurrentRow(0)
        read.assert_called_once()
        self.assertEqual(ui.review_history_detail.toPlainText(), '')

    def test_recent_cancelled_lookup_ignores_old_timeline_after_reselection(self):
        self.ui.review_history_shop.setText('shop-a')
        events = [{'message_key': key, 'send_status': 'CANCELLED', 'platform': 'douyin', 'shop_key': 'shop-a'}
                  for key in ('key-1', 'key-2')]
        triggered = False
        def timeline(*_args, **kwargs):
            nonlocal triggered
            if kwargs['message_key'] == 'key-1' and not triggered:
                triggered = True
                self.ui.review_history_list.setCurrentRow(1)
                self.ui.review_history_list.setCurrentRow(0)
                return {'send_status': 'OUTDATED'}
            return {'send_status': 'CURRENT'}
        with patch('ui.learning_workspace.shop_events', return_value=events), \
             patch('ui.learning_workspace.record_timeline', side_effect=timeline):
            self.ui._search_review_history()
            self.ui.review_history_list.setCurrentRow(0)
        self.assertIn('CURRENT', self.ui.review_history_detail.toPlainText())
        self.assertNotIn('OUTDATED', self.ui.review_history_detail.toPlainText())

    def test_review_uses_current_verified_store_without_new_registry(self):
        class Host:
            _disposed = False
            current_session_id = 'session-a'
            _identity_epochs = {'session-a': 4}
            account_states = {'session-a': 'verified'}
        host = Host()
        record = {'session_id': 'session-a', 'platform': 'douyin', 'shop_id': 'official-a',
                  'user_id': 'operator-a', 'identity_verified': True}
        host.registry = Mock()
        host.registry.get.return_value = record
        self.ui.set_reception_host(host)
        self.ui._use_current_review_shop()
        self.assertEqual(self.ui.review_history_platform.currentData(), 'douyin')
        self.assertEqual(self.ui.review_history_shop.text(), 'official-a')
        self.assertEqual(host.registry.get.call_count, 2)
        self.assertIn('已核验', self.ui.review_history_status.text())

    def test_review_does_not_reuse_previous_store_after_switch_during_lookup(self):
        class Host:
            _disposed = False
            current_session_id = 'session-a'
            _identity_epochs = {'session-a': 4}
            account_states = {'session-a': 'verified'}
        host = Host()
        record = {'session_id': 'session-a', 'platform': 'douyin', 'shop_id': 'official-a',
                  'user_id': 'operator-a', 'identity_verified': True}
        def read(_sid):
            host.current_session_id = 'session-b'
            return record
        host.registry = Mock()
        host.registry.get.side_effect = read
        self.ui.set_reception_host(host)
        self.ui.review_history_shop.setText('previous-shop')
        self.ui._use_current_review_shop()
        self.assertEqual(self.ui.review_history_shop.text(), '')
        self.assertIn('未核验或已变化', self.ui.review_history_status.text())

    def test_review_rechecks_current_store_before_and_after_search(self):
        class Host:
            _disposed = False
            current_session_id = 'session-a'
            _identity_epochs = {'session-a': 4}
            account_states = {'session-a': 'verified'}
        host = Host()
        record = {'session_id': 'session-a', 'platform': 'douyin', 'shop_id': 'official-a',
                  'user_id': 'operator-a', 'identity_verified': True}
        host.registry = Mock()
        host.registry.get.return_value = record
        self.ui.set_reception_host(host)
        self.ui._use_current_review_shop()
        host.current_session_id = 'session-b'
        with patch('ui.learning_workspace.shop_events') as search:
            self.ui._search_review_history()
            search.assert_not_called()
        self.assertEqual(self.ui.review_history_shop.text(), '')
        host.current_session_id = 'session-a'
        self.ui._use_current_review_shop()
        def switch_during_search(*_args, **_kwargs):
            host.current_session_id = 'session-b'
            return [{'message_key': 'key', 'send_status': 'CANCELLED',
                     'platform': 'douyin', 'shop_key': 'official-a'}]
        with patch('ui.learning_workspace.shop_events', side_effect=switch_during_search):
            self.ui._search_review_history()
        self.assertEqual(self.ui.review_history_list.count(), 0)
        self.assertEqual(self.ui.review_history_shop.text(), '')
        self.assertIn('店铺身份已变化', self.ui.review_history_status.text())

    def test_review_clears_auto_selected_store_when_sidebar_selection_changes(self):
        class Host:
            _disposed = False
            current_session_id = 'session-a'
            _identity_epochs = {'session-a': 4}
            account_states = {'session-a': 'verified'}
        host = Host()
        host.registry = Mock()
        host.registry.get.return_value = {
            'session_id': 'session-a', 'platform': 'douyin', 'shop_id': 'official-a',
            'user_id': 'operator-a', 'identity_verified': True}
        self.ui.set_reception_host(host)
        self.ui._use_current_review_shop()
        item = QListWidgetItem('另一家')
        item.setData(Qt.ItemDataRole.UserRole, 'session-b')
        self.ui._on_review_shop_selection_changed(item)
        self.assertEqual(self.ui.review_history_shop.text(), '')
        self.assertIn('店铺身份已变化', self.ui.review_history_status.text())

    def test_review_host_real_qt_selection_signal_invalidates_auto_scope(self):
        class Host(QWidget):
            def __init__(self):
                super().__init__()
                self._disposed = False
                self.current_session_id = 'session-a'
                self._identity_epochs = {'session-a': 4}
                self.account_states = {'session-a': 'verified'}
                self.registry = Mock()
                self.registry.get.return_value = {
                    'session_id': 'session-a', 'platform': 'douyin', 'shop_id': 'official-a',
                    'user_id': 'operator-a', 'identity_verified': True}
                self.shop_list = QListWidget(self)
        host = Host()
        self.addCleanup(host.close)
        first = QListWidgetItem('店 A', host.shop_list)
        first.setData(Qt.ItemDataRole.UserRole, 'session-a')
        second = QListWidgetItem('店 B', host.shop_list)
        second.setData(Qt.ItemDataRole.UserRole, 'session-b')
        host.shop_list.setCurrentItem(first)
        self.ui.set_reception_host(host)
        self.ui._use_current_review_shop()
        self.assertEqual(self.ui.review_history_shop.text(), 'official-a')
        host.shop_list.setCurrentItem(second)
        self.app.processEvents()
        self.assertEqual(self.ui.review_history_shop.text(), '')
        self.assertIn('店铺身份已变化', self.ui.review_history_status.text())
        # The sidebar can switch before the host updates current_session_id.
        self.ui._use_current_review_shop()
        self.assertEqual(self.ui.review_history_shop.text(), '')
        self.assertIn('未核验或已变化', self.ui.review_history_status.text())

    def test_review_scope_with_real_reception_widget_and_temporary_registry(self):
        from core.embedded_sessions import EmbeddedSessionRegistry
        from tests.test_native_reception import FakeBrowser
        from ui.native_reception import NativeReceptionUI
        for platform in ('douyin', 'pinduoduo'):
            with self.subTest(platform=platform):
                registry = EmbeddedSessionRegistry(Path(self.folder.name) / f'{platform}-sessions.json')
                session = registry.create(platform, '模拟店铺')
                sid = session['session_id']
                registry.bind_verified_identity(sid, {
                    'success': True, 'platform': platform, 'shop_id': 'official-test', 'user_id': 'operator-test'})
                host = NativeReceptionUI(registry=registry, browser_factory=FakeBrowser,
                                         import_legacy=False, enable_auto_reply=False, enable_identity_probe=False)
                try:
                    host.open_session(sid)
                    host.account_states[sid] = 'verified'
                    self.ui.set_reception_host(host)
                    self.ui._use_current_review_shop()
                    self.assertEqual(self.ui.review_history_shop.text(), 'official-test')
                    self.assertEqual(self.ui.review_history_platform.currentData(), platform)
                    host.account_states[sid] = 'unverified'
                    with patch('ui.learning_workspace.shop_events') as search:
                        self.ui._search_review_history()
                        search.assert_not_called()
                    self.assertEqual(self.ui.review_history_shop.text(), '')
                finally:
                    host.close()
                    host.deleteLater()
                    self.app.processEvents()

    def test_review_scope_tracks_page_changes_even_when_list_signals_are_blocked(self):
        class Host(QWidget):
            def __init__(self):
                super().__init__()
                self._disposed = False
                self.current_session_id = 'session-a'
                self._identity_epochs = {'session-a': 4}
                self.account_states = {'session-a': 'verified'}
                self.registry = Mock()
                self.registry.get.return_value = {
                    'session_id': 'session-a', 'platform': 'douyin', 'shop_id': 'official-a',
                    'user_id': 'operator-a', 'identity_verified': True}
                self.pages = QStackedWidget(self)
                self.pages.addWidget(QWidget())
                self.pages.addWidget(QWidget())
        host = Host()
        self.addCleanup(host.close)
        self.ui.set_reception_host(host)
        self.ui._use_current_review_shop()
        host.pages.setCurrentIndex(1)
        self.app.processEvents()
        self.assertEqual(self.ui.review_history_shop.text(), 'official-a')
        host.pages.setCurrentIndex(0)
        host.current_session_id = 'session-b'
        self.app.processEvents()
        self.assertEqual(self.ui.review_history_shop.text(), '')
        self.assertIn('店铺身份已变化', self.ui.review_history_status.text())

    def test_review_keeps_manual_input_changed_during_identity_read(self):
        class Host:
            _disposed = False
            current_session_id = 'session-a'
            _identity_epochs = {'session-a': 4}
            account_states = {'session-a': 'verified'}
        host = Host()
        record = {'session_id': 'session-a', 'platform': 'douyin', 'shop_id': 'official-a',
                  'user_id': 'operator-a', 'identity_verified': True}
        host.registry = Mock()
        host.registry.get.side_effect = lambda _sid: (self.ui.review_history_shop.setText('manual-shop'), record)[1]
        self.ui.set_reception_host(host)
        self.ui._use_current_review_shop()
        self.assertEqual(self.ui.review_history_shop.text(), 'manual-shop')

    def test_review_keeps_new_manual_input_when_bound_check_reenters(self):
        class Host:
            _disposed = False
            current_session_id = 'session-a'
            _identity_epochs = {'session-a': 4}
            account_states = {'session-a': 'verified'}
        host = Host()
        record = {'session_id': 'session-a', 'platform': 'douyin', 'shop_id': 'official-a',
                  'user_id': 'operator-a', 'identity_verified': True}
        host.registry = Mock()
        host.registry.get.return_value = record
        self.ui.set_reception_host(host)
        self.ui._use_current_review_shop()
        host.registry.get.side_effect = lambda _sid: (self.ui.review_history_shop.setText('manual-shop'), record)[1]
        with patch('ui.learning_workspace.shop_events') as search:
            self.ui._search_review_history()
            search.assert_not_called()
        self.assertEqual(self.ui.review_history_shop.text(), 'manual-shop')

    def test_recent_cancelled_lookup_reads_temporary_records_and_audit(self):
        connection = sqlite3.connect(self.ledger)
        try:
            connection.execute("UPDATE reception_messages SET status='CANCELLED' WHERE message_key=?", (self.key,))
            connection.execute("CREATE TABLE reception_settlement_audit_v1 "
                               "(message_key TEXT PRIMARY KEY, settled_at REAL, ttl_seconds REAL, status_before TEXT)")
            connection.execute("INSERT INTO reception_settlement_audit_v1 VALUES (?,?,?,?)",
                               (self.key, time.time(), 180, 'SENT_UNVERIFIED'))
            connection.commit()
        finally:
            connection.close()
        self.ui.review_history_platform.setCurrentIndex(1)
        self.ui.review_history_shop.setText('854014318')
        self.ui._search_review_history()
        self.assertEqual(self.ui.review_history_list.count(), 1)
        self.assertIn('平台待核验', self.ui.review_history_list.item(0).text())
        self.ui.review_history_list.setCurrentRow(0)
        self.assertIn('超时自动结算', self.ui.review_history_detail.toPlainText())
        self.assertIn('不代表平台送达', self.ui.review_history_detail.toPlainText())
        self.assertIn('多久发货', self.ui.review_history_detail.toPlainText())

    def test_review_panel_fits_short_window_and_scrolls_to_results(self):
        self.ui.resize(600, 460)
        self.ui.tabs.setCurrentIndex(1)
        self.ui.review_history_toggle.setChecked(True)
        self.ui.show()
        self.app.processEvents()
        self.assertLessEqual(self.ui.height(), 460)
        scroll = self.ui.tabs.currentWidget()
        self.assertIsInstance(scroll, QScrollArea)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum())
        self.app.processEvents()
        self.assertGreater(scroll.verticalScrollBar().value(), 0)
        detail = self.ui.review_detail
        bounds = QRect(detail.mapTo(scroll.viewport(), QPoint(0, 0)), detail.size())
        self.assertTrue(scroll.viewport().rect().intersects(bounds))
        scroll.verticalScrollBar().setValue(0)
        self.ui.activateWindow()
        detail.setFocus()
        self.app.processEvents()
        bounds = QRect(detail.mapTo(scroll.viewport(), QPoint(0, 0)), detail.size())
        self.assertTrue(scroll.viewport().rect().intersects(bounds))
        self.ui.review_history_shop.setFocus()
        self.app.processEvents()
        detail.setFocus()
        manual_position = min(20, scroll.verticalScrollBar().maximum())
        scroll.verticalScrollBar().setValue(manual_position)
        self.app.processEvents()
        self.assertEqual(scroll.verticalScrollBar().value(), manual_position)

    def test_each_workspace_tab_reaches_bottom_in_short_window(self):
        self.ui.resize(600, 460)
        self.ui.show()
        with patch('ui.log_ui.LogUI', side_effect=lambda: QWidget()):
            for index in range(self.ui.tabs.count()):
                with self.subTest(index=index):
                    self.ui.tabs.setCurrentIndex(index)
                    self.app.processEvents()
                    scroll = self.ui.tabs.currentWidget()
                    self.assertIsInstance(scroll, QScrollArea)
                    bar = scroll.verticalScrollBar()
                    bar.setValue(bar.maximum())
                    self.app.processEvents()
                    bottom = scroll.widget().mapTo(scroll.viewport(), QPoint(0, scroll.widget().height())).y()
                    self.assertLessEqual(bottom, scroll.viewport().height() + 1)

    def test_keyboard_focus_reveals_controls_on_other_tabs(self):
        self.ui.resize(600, 460)
        self.ui.show()
        self.ui.activateWindow()
        for index, target in ((0, self.ui.candidate_detail), (2, self.ui.remark_output),
                              (3, self.ui.ticket_note)):
            with self.subTest(index=index):
                self.ui.tabs.setCurrentIndex(index)
                scroll = self.ui.tabs.currentWidget()
                self.app.processEvents()
                scroll.verticalScrollBar().setValue(0)
                target.setFocus()
                self.app.processEvents()
                self.app.processEvents()
                self.assertTrue(target.hasFocus())
                bounds = QRect(target.mapTo(scroll.viewport(), QPoint(0, 0)), target.size())
                self.assertTrue(scroll.viewport().rect().intersects(bounds))

    def test_open_pending_reviews_selects_tab_and_refreshes(self):
        with patch.object(self.ui, "refresh_reviews") as refresh:
            self.ui.open_pending_reviews()
        self.assertEqual(self.ui.tabs.tabText(self.ui.tabs.currentIndex()), "待对账")
        refresh.assert_called_once_with()

    def test_open_pending_reviews_does_not_read_after_redirect(self):
        tabs = self.ui.tabs
        original = tabs.widget(0)
        tabs.setCurrentWidget(original)

        def redirect(_index):
            if tabs.currentWidget() is self.ui._review_tab:
                tabs.setCurrentWidget(original)

        tabs.currentChanged.connect(redirect)
        try:
            with patch.object(self.ui, "refresh_reviews") as refresh:
                self.ui.open_pending_reviews()
            refresh.assert_not_called()
            self.assertIs(tabs.currentWidget(), original)
        finally:
            tabs.currentChanged.disconnect(redirect)

    def test_guard_row_does_not_show_previous_message_timeline(self):
        self.ui.refresh_reviews()
        self.ui.review_list.setCurrentRow(0)
        self.assertIn('SENT_UNVERIFIED', self.ui.review_detail.toPlainText())
        self.ui.review_list.setCurrentRow(1)
        text = self.ui.review_detail.toPlainText()
        self.assertIn('店铺守卫记录', text)
        self.assertIn('不代表发送成功或失败', text)
        _, store_key, message_key, _ = self.ui.review_list.item(1).data(Qt.ItemDataRole.UserRole)
        self.assertIn(f"店铺守卫标识：{store_key}", text)
        self.assertIn(f"关联消息标识：{message_key}", text)
        self.assertNotIn('48小时内发货', text)
        self.assertIn("双击守卫记录", text)
        guard = self.ui.review_list.item(1)
        self.assertIn(message_key, guard.data(Qt.ItemDataRole.AccessibleDescriptionRole))
        self.assertIn(store_key, guard.data(Qt.ItemDataRole.AccessibleDescriptionRole))
        self.assertIn(store_key, guard.toolTip())
        self.assertIn(message_key, guard.toolTip())
        self.ui.review_list.setCurrentRow(0)
        self.ui.review_list.itemActivated.emit(guard)
        self.assertEqual(self.ui.review_list.currentRow(), 0)
        self.ui.tabs.setCurrentWidget(self.ui._review_tab)
        self.ui.show()
        self.ui.review_list.setCurrentRow(1)
        self.ui.review_list.setFocus()
        self.app.processEvents()
        QTest.keyClick(self.ui.review_list, Qt.Key.Key_Return)
        self.assertEqual(self.ui.review_list.currentRow(), 0)
        self.assertIn("SENT_UNVERIFIED", self.ui.review_detail.toPlainText())

    def test_guard_link_waits_for_successful_refresh_after_read_failure(self):
        self.ui.refresh_reviews()
        self.ui.review_list.setCurrentRow(1)
        with patch("ui.learning_workspace.pending_send_reviews", side_effect=RuntimeError):
            self.ui.refresh_reviews()
        self.ui.review_list.itemActivated.emit(self.ui.review_list.item(1))
        self.assertEqual(self.ui.review_list.currentRow(), 1)
        self.assertIn("请先刷新", self.ui.review_count_label.text())
        with patch("ui.learning_workspace.record_timeline") as timeline:
            self.ui.review_list.setCurrentRow(0)
        timeline.assert_not_called()
        self.assertIn("需要刷新", self.ui.review_detail.toPlainText())
        self.ui.review_list.setCurrentRow(1)
        self.ui.refresh_reviews()
        self.ui.review_list.itemActivated.emit(self.ui.review_list.item(1))
        self.assertEqual(self.ui.review_list.currentRow(), 0)

    def test_invalid_review_timestamps_are_marked_unknown(self):
        entries = [{"message_key": f"synthetic-{i}", "updated_at": value}
                   for i, value in enumerate((None, True, 0, float("inf")))]
        with patch("ui.learning_workspace.pending_send_reviews",
                   return_value={"unverified": entries, "store_guards": []}):
            self.ui.refresh_reviews()
        self.assertEqual(self.ui.review_list.count(), len(entries))
        for i in range(len(entries)):
            self.assertIn("更新时间待核验", self.ui.review_list.item(i).text())
            self.assertIn("发送结果与等待时长待核验", self.ui.review_list.item(i).text())

    def test_old_unverified_is_not_displayed_as_settled_or_delivered(self):
        result = {'unverified': [{'message_key': 'synthetic-key', 'updated_at': 1, 'stale': True}],
                  'store_guards': []}
        with patch('ui.learning_workspace.pending_send_reviews', return_value=result), \
             patch('ui.learning_workspace.record_timeline', return_value={'send_status': None, 'events': []}):
            self.ui.refresh_reviews()
            self.assertIn('结果仍待核验', self.ui.review_list.item(0).text())
            self.assertNotIn('可自动结算', self.ui.review_list.item(0).text())
            self.assertIn('读取完整性待核验', self.ui.review_count_label.text())
            self.ui.review_list.setCurrentRow(0)
            self.assertIn('发送状态不可读取', self.ui.review_detail.toPlainText())

    def test_ttl_settlement_is_not_presented_as_delivery(self):
        result = {'unverified': [{'message_key': 'synthetic-key', 'updated_at': 1, 'stale': True}],
                  'store_guards': []}
        timeline = {'send_status': 'CANCELLED', 'events': [],
                    'settlement': {'kind': 'ttl_auto', 'ttl_seconds': 21600}}
        with patch('ui.learning_workspace.pending_send_reviews', return_value=result), \
             patch('ui.learning_workspace.record_timeline', return_value=timeline):
            self.ui.refresh_reviews()
            self.ui.review_list.setCurrentRow(0)
        self.assertIn('不代表平台送达', self.ui.review_detail.toPlainText())

    def test_missing_timeline_does_not_claim_record_never_existed(self):
        view = {'unverified': [{'message_key': 'synthetic-key', 'updated_at': 1}], 'store_guards': []}
        with patch('ui.learning_workspace.pending_send_reviews', return_value=view), \
             patch('ui.learning_workspace.record_timeline', return_value=None):
            self.ui.refresh_reviews()
            self.ui.review_list.setCurrentRow(0)
        text = self.ui.review_detail.toPlainText()
        self.assertIn('未找到或暂不可读取', text)
        self.assertNotIn('无入库记录', text)

    def test_timeline_shows_long_message_and_discloses_display_limit(self):
        view = {'unverified': [{'message_key': 'synthetic-key', 'updated_at': 1}], 'store_guards': []}
        content = '测试内容' * 1100
        timeline = {'send_status': 'SENT_UNVERIFIED', 'events': [
            {'role': 'customer', 'content': content, 'recorded_at': 'synthetic'}]}
        with patch('ui.learning_workspace.pending_send_reviews', return_value=view), \
             patch('ui.learning_workspace.record_timeline', return_value=timeline):
            self.ui.refresh_reviews()
            self.ui.review_list.setCurrentRow(0)
        text = self.ui.review_detail.toPlainText()
        self.assertIn(content[:4000], text)
        self.assertIn('显示前 4000 字', text)
        self.assertIn('账本发送状态', text)
        self.assertIn('发送结果待核验', text)

    def test_review_distinguishes_records_with_identical_display_prefixes(self):
        keys = ('same-prefix-key-a', 'same-prefix-key-<b>&b')
        view = {'unverified': [{'message_key': key, 'updated_at': 86401} for key in keys],
                'store_guards': []}

        def timeline(*args, message_key, **kwargs):
            return {'send_status': 'SENT_UNVERIFIED', 'events': [
                {'role': 'assistant', 'shop_key': 'shop-' + message_key[-1], 'content': '测试回复'},
            ]}

        with patch('ui.learning_workspace.pending_send_reviews', return_value=view), \
             patch('ui.learning_workspace.record_timeline', side_effect=timeline) as read:
            self.ui.refresh_reviews()
            self.assertEqual(self.ui.review_list.item(0).text(), self.ui.review_list.item(1).text())
            self.ui.review_list.setCurrentRow(1)
        self.assertEqual(read.call_args.kwargs['message_key'], keys[1])
        from PyQt6.QtGui import QTextDocument
        tooltip = QTextDocument()
        tooltip.setHtml(self.ui.review_list.item(1).toolTip())
        self.assertEqual(tooltip.toPlainText().splitlines()[0], keys[1])
        self.assertIn("本地更新时间 1970-", tooltip.toPlainText())
        detail = self.ui.review_detail.toPlainText()
        self.assertIn(keys[1], detail)
        self.assertIn('shop-b', detail)
        self.assertNotIn('shop-a', detail)

    def test_review_refresh_preserves_exact_selection_and_failure_keeps_detail(self):
        first = {'message_key': 'first-unique-key', 'updated_at': 1, 'stale': True}
        second = {'message_key': 'second-unique-key', 'updated_at': 2, 'stale': False}
        view = {'unverified': [first, second], 'store_guards': []}
        timeline = {'send_status': 'SENT_UNVERIFIED', 'events': []}
        with patch('ui.learning_workspace.pending_send_reviews', return_value=view), \
             patch('ui.learning_workspace.record_timeline', return_value=timeline):
            self.ui.refresh_reviews()
            self.ui.review_list.setCurrentRow(0)
            cursor = self.ui.review_detail.textCursor()
            cursor.setPosition(5)
            self.ui.review_detail.setTextCursor(cursor)
            view['unverified'] = [second, first]
            self.ui.refresh_reviews()
        self.assertEqual(self.ui.review_list.currentRow(), 1)
        self.assertEqual(self.ui.review_detail.textCursor().position(), 5)
        self.assertIn('SENT_UNVERIFIED', self.ui.review_detail.toPlainText())
        with patch('ui.learning_workspace.pending_send_reviews', side_effect=RuntimeError('synthetic')):
            self.ui.refresh_reviews()
        self.assertEqual(self.ui.review_list.currentRow(), 1)
        self.assertIn('SENT_UNVERIFIED', self.ui.review_detail.toPlainText())
        self.assertIn('读取失败', self.ui.review_count_label.text())

    def test_review_malformed_refresh_preserves_selection_until_valid_result(self):
        ui = self.ui
        record = {'message_key': 'first-key', 'updated_at': 1}
        valid = {'unverified': [record], 'store_guards': []}
        malformed = {'unverified': [{'updated_at': 2}], 'store_guards': []}
        empty = {'unverified': [], 'store_guards': []}
        duplicate = {'unverified': [record, dict(record)], 'store_guards': []}
        with patch('ui.learning_workspace.pending_send_reviews', side_effect=[valid, malformed, duplicate, empty, empty]), \
             patch('ui.learning_workspace.record_timeline',
                   return_value={'send_status': 'SENT_UNVERIFIED', 'events': []}):
            ui.refresh_reviews()
            ui.review_list.setCurrentRow(0)
            original = ui.review_detail.toPlainText()
            self.assertIn('SENT_UNVERIFIED', original)
            ui.refresh_reviews()
            self.assertIn('返回格式异常', ui.review_count_label.text())
            self.assertEqual(ui.review_list.currentRow(), 0)
            self.assertEqual(ui.review_detail.toPlainText(), original)
            ui.refresh_reviews()
            self.assertIn('标识重复', ui.review_count_label.text())
            self.assertEqual(ui.review_detail.toPlainText(), original)
            ui.refresh_reviews()
            self.assertIn('已保留当前详情', ui.review_count_label.text())
            self.assertEqual(ui.review_detail.toPlainText(), original)
            ui.review_list.clearSelection()
            ui.refresh_reviews()
        self.assertIn('不确定发送 0 条', ui.review_count_label.text())
        self.assertEqual(ui.review_list.count(), 0)
        self.assertEqual(ui.review_detail.toPlainText(), '')

    def test_review_refresh_does_not_restore_cleared_selection(self):
        ui = self.ui
        view = {'unverified': [{'message_key': 'first-key', 'updated_at': 1}], 'store_guards': []}
        with patch('ui.learning_workspace.pending_send_reviews', return_value=view), \
             patch('ui.learning_workspace.record_timeline', return_value=None) as read:
            ui.refresh_reviews()
            ui.review_list.setCurrentRow(0)
            ui.review_list.clearSelection()
            ui.refresh_reviews()
        read.assert_called_once()
        self.assertFalse(ui.review_list.selectedItems())
        self.assertEqual(ui.review_detail.toPlainText(), '')

    def test_late_timeline_does_not_replace_new_guard_detail(self):
        view = {'unverified': [{'message_key': 'first-key', 'updated_at': 1}],
                'store_guards': [{'store_key': 'shop-a', 'message_key': 'guard-key', 'owner': 'owner'}]}
        def slow_timeline(*_args, **_kwargs):
            self.ui.review_list.setCurrentRow(1)
            return {'send_status': 'SENT', 'events': []}
        with patch('ui.learning_workspace.pending_send_reviews', return_value=view), \
             patch('ui.learning_workspace.record_timeline', side_effect=slow_timeline):
            self.ui.refresh_reviews()
            self.ui.review_list.setCurrentRow(0)
        self.assertEqual(self.ui.review_list.currentRow(), 1)
        self.assertIn('店铺守卫记录', self.ui.review_detail.toPlainText())
        self.assertNotIn('发送状态：SENT', self.ui.review_detail.toPlainText())

    def test_old_timeline_cannot_replace_new_read_after_switching_back(self):
        view = {'unverified': [{'message_key': 'first-key', 'updated_at': 1}],
                'store_guards': [{'store_key': 'shop-a', 'message_key': 'guard-key', 'owner': 'owner'}]}
        calls = []
        def timeline(*_args, **_kwargs):
            calls.append(True)
            if len(calls) == 1:
                self.ui.review_list.setCurrentRow(1)
                self.ui.review_list.setCurrentRow(0)
                return {'send_status': 'SENT', 'events': []}
            return {'send_status': 'SENT_UNVERIFIED', 'events': []}
        with patch('ui.learning_workspace.pending_send_reviews', return_value=view), \
             patch('ui.learning_workspace.record_timeline', side_effect=timeline):
            self.ui.refresh_reviews()
            self.ui.review_list.setCurrentRow(0)
        self.assertEqual(len(calls), 2)
        self.assertIn('SENT_UNVERIFIED', self.ui.review_detail.toPlainText())
        self.assertNotIn('发送状态：SENT\n', self.ui.review_detail.toPlainText())

    def test_remark_suggestions_generation(self):
        self.ui.remark_input.setPlainText(
            "买家: 你再不处理我就315投诉\n客服: 亲，给您加急处理")
        self.ui.remark_order_input.setPlainText("business_status=已发货")
        self.ui.generate_remark_suggestions()
        output = self.ui.remark_output.toPlainText()
        self.assertIn("[投诉倾向]", output)
        self.assertIn("315", output)

    def test_remark_copy_rejects_old_or_status_text_after_input_change(self):
        clipboard = Mock()
        self.ui.remark_input.setPlainText('买家: 你再不处理我就315投诉')
        self.ui.generate_remark_suggestions()
        self.assertTrue(self.ui.remark_copy_btn.isEnabled())
        with patch.object(QApplication, 'clipboard', return_value=clipboard):
            self.ui.copy_remark_suggestions()
            clipboard.setText.assert_called_once()
            clipboard.reset_mock()
            self.ui.remark_order_input.setPlainText('business_status=待发货')
            self.ui.copy_remark_suggestions()
            clipboard.setText.assert_not_called()
            self.assertFalse(self.ui.remark_copy_btn.isEnabled())
            self.assertIn('重新生成', self.ui.remark_status.text())
            self.ui.remark_output.setPlainText('读取失败')
            self.ui.copy_remark_suggestions()
            clipboard.setText.assert_not_called()

    def test_late_remark_result_cannot_overwrite_new_input(self):
        self.ui.remark_input.setPlainText('买家: 旧咨询')
        def generate(*_args, **_kwargs):
            self.ui.remark_input.setPlainText('买家: 新咨询')
            return [{'type':'synthetic'}]
        with patch('ui.learning_workspace.suggest_order_remarks', side_effect=generate), \
             patch('ui.learning_workspace.build_remark_context') as render:
            self.ui.generate_remark_suggestions()
        render.assert_not_called()
        self.assertEqual(self.ui.remark_input.toPlainText(), '买家: 新咨询')
        self.assertFalse(self.ui.remark_copy_btn.isEnabled())

    def test_remark_requires_parseable_conversation(self):
        self.ui.remark_input.setPlainText("随便聊聊没有角色前缀")
        self.ui.generate_remark_suggestions()
        self.assertIn("未解析到对话", self.ui.remark_output.toPlainText())

    def test_pull_recent_conversation_from_reception_db(self):
        self.ui.remark_platform_input.setText("pinduoduo")
        self.ui.remark_shop_input.setText("854014318")
        self.ui.remark_input.setPlainText('原有人工草稿')
        self.ui.pull_recent_conversation()
        # The current service omits platform from its selected fields; the UI
        # must not turn that missing identity evidence into a verified chat.
        self.assertEqual(self.ui.remark_input.toPlainText(), '原有人工草稿')
        self.assertIn('平台、店铺或客户身份无法确认', self.ui.remark_output.toPlainText())

    def test_pull_single_verified_customer_and_reject_mixed_customers(self):
        self.ui.remark_platform_input.setText('pinduoduo')
        self.ui.remark_shop_input.setText('854014318')
        events = [
            {'platform':'pinduoduo', 'shop_key':'854014318', 'customer_uid':'customer-a',
             'role':'assistant', 'content':'稍等我核对'},
            {'platform':'pinduoduo', 'shop_key':'854014318', 'customer_uid':'customer-a',
             'role':'customer', 'content':'咨询订单'},
        ]
        with patch('ui.learning_workspace.shop_events', return_value=events):
            self.ui.pull_recent_conversation()
        self.assertEqual(self.ui.remark_input.toPlainText(), '买家: 咨询订单\n客服: 稍等我核对')
        self.assertIn('人工核对具体会话及订单', self.ui.remark_output.toPlainText())
        mixed = [events[0], dict(events[1], customer_uid='customer-b')]
        with patch('ui.learning_workspace.shop_events', return_value=mixed):
            self.ui.pull_recent_conversation()
        self.assertEqual(self.ui.remark_input.toPlainText(), '买家: 咨询订单\n客服: 稍等我核对')
        self.assertIn('多名客户', self.ui.remark_output.toPlainText())

    def test_pull_requires_shop_id(self):
        self.ui.remark_shop_input.setText("")
        self.ui.pull_recent_conversation()
        self.assertIn("店铺ID", self.ui.remark_output.toPlainText())

    def test_pull_rejects_missing_or_mismatched_identity_and_keeps_draft(self):
        self.ui.remark_platform_input.setText('douyin')
        self.ui.remark_shop_input.setText('shop-a')
        self.ui.remark_input.setPlainText('原草稿')
        base = {'platform':'douyin', 'shop_key':'shop-a', 'customer_uid':'a',
                'role':'customer', 'content':'测试消息'}
        for replacement in ({'platform':''}, {'platform':'pinduoduo'},
                            {'shop_key':'other'}, {'customer_uid':''}):
            with self.subTest(replacement=replacement), \
                 patch('ui.learning_workspace.shop_events', return_value=[dict(base, **replacement)]):
                self.ui.pull_recent_conversation()
                self.assertEqual(self.ui.remark_input.toPlainText(), '原草稿')
                self.assertIn('身份无法确认', self.ui.remark_output.toPlainText())

    def test_pull_never_replaces_existing_or_newer_draft(self):
        self.ui.remark_platform_input.setText('douyin')
        self.ui.remark_shop_input.setText('shop-a')
        event = {'platform':'douyin', 'shop_key':'shop-a', 'customer_uid':'a',
                 'role':'customer', 'content':'测试消息'}
        self.ui.remark_input.setPlainText('原草稿')
        with patch('ui.learning_workspace.shop_events', return_value=[event]):
            self.ui.pull_recent_conversation()
        self.assertEqual(self.ui.remark_input.toPlainText(), '原草稿')
        self.assertIn('未覆盖', self.ui.remark_output.toPlainText())
        def read(*_args, **_kwargs):
            self.ui.remark_input.setPlainText('读取期间的新草稿')
            return [event]
        with patch('ui.learning_workspace.shop_events', side_effect=read):
            self.ui.pull_recent_conversation()
        self.assertEqual(self.ui.remark_input.toPlainText(), '读取期间的新草稿')
        self.assertIn('已变化', self.ui.remark_output.toPlainText())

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
