# -*- coding: utf-8 -*-
"""学习与对账工作台 UI：离屏实例化 + 注入临时库的功能验证。"""
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QLabel, QListWidget, QListWidgetItem, QMessageBox, QScrollArea, QStackedWidget, QWidget

from core.reception_chat_record_bridge import ReceptionChatRecordBridge
from ui.learning_workspace import (LearningWorkspaceUI, parse_conversation,
                                   parse_order_line)
from ui.reply_quality_history import (CancelledReply, ConfirmedReplyScope, ReconciliationConversation,
                                      ReconciliationHistoryEntry, ReconciliationTarget)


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
        key = "b" * 64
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


    def _query_history(self):
        ready = QSignalSpy(self.ui._review_history_ready)
        self.ui._search_review_history()
        self.assertTrue(ready or ready.wait(4000))
        self.app.processEvents()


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
        self.assertIn("请重新生成建议", self.ui.refund_output.toPlainText())
        self.assertTrue(self.ui.refund_amount_hint.isHidden())
        self.ui.decide_refund_action()
        self.assertIn("建议驳回", self.ui.refund_output.toPlainText())
        self.ui.refund_amount_input.setText("abc")
        self.assertIn("最多 12 位整数、2 位小数", self.ui.refund_amount_input.accessibleDescription())
        self.assertEqual(self.ui.refund_amount_input.text(), "abc")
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
        self.assertIn("已保存本机工单", self.ui.ticket_status.text())
        # 复制格式：单号-原地址-新地址
        self.ui.copy_pending_tickets()
        clipboard = QApplication.clipboard()
        self.assertIn("SF123-A市B区-C市D区", clipboard.text() if clipboard else "")
        self.assertIn("请核对后转交快递", self.ui.ticket_status.text())
        # 已处理按钮
        self.ui.ticket_list.setCurrentRow(0)
        self.ui.mark_ticket_processed()
        self.assertEqual(self.ui.ticket_count_label.text(), "待处理 0 单")
        self.assertIn("已在本机标记为已处理", self.ui.ticket_status.text())
        self.ui.copy_pending_tickets()
        self.assertIn("没有待处理工单", self.ui.ticket_status.text())

    def test_address_ticket_requires_fields(self):
        self.ui.ticket_new_input.setText("C市D区")
        self.ui.add_address_ticket()
        self.assertIn("快递单号", self.ui.ticket_note.toPlainText())

    def test_address_ticket_write_failure_keeps_all_fields(self):
        self.ui.ticket_tracking_input.setText("SF123")
        self.ui.ticket_old_input.setText("旧地址")
        self.ui.ticket_new_input.setText("新地址")
        with patch.object(self.ticket_store, "create_ticket", side_effect=OSError):
            self.ui.add_address_ticket()
        self.assertIn("输入已保留", self.ui.ticket_status.text())
        self.assertEqual(self.ui.ticket_tracking_input.text(), "SF123")
        self.assertEqual(self.ui.ticket_old_input.text(), "旧地址")
        self.assertEqual(self.ui.ticket_new_input.text(), "新地址")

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

    def test_shop_candidates_filter_platform_before_the_read_limit(self):
        from database.models import ChatRecord

        shop_id = "854014318"
        with self.session_factory.begin() as session:
            for index in range(401):
                # Same official ID, with a different platform and earlier sort key.
                for role, content in (("customer", "请问商品什么时候发货"), ("assistant", "明天为您发货")):
                    session.add(ChatRecord(platform="douyin", shop_key=shop_id, shop_name="同名店铺",
                                           customer_uid=f"a-{index:04}", role=role, content=content))
        self.ui.refresh_candidates()
        self.assertEqual({item["platform"] for item in self.ui._candidates}, {"douyin"})

        scope = ("pinduoduo", shop_id)
        self.ui.tabs.setCurrentWidget(self.ui._review_tab)
        self.assertTrue(self.ui.show_shop_candidates(scope, request_current=lambda: True))
        self.assertIs(self.ui.tabs.currentWidget(), self.ui._candidate_tab)
        self.assertEqual(self.ui.candidate_shop_filter.currentData(), scope)
        self.assertEqual([item["answer"] for item in self.ui._candidates], ["48小时内发货"])
        self.assertEqual(self.ui.learn_count_label.text(), "本店读取到 1 条候选")
        self.ui.candidate_list.setCurrentRow(0)
        with patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Yes):
            self.ui.mark_selected_learned()
        self.assertEqual(self.ui.candidate_shop_filter.currentData(), scope)
        self.assertEqual(self.ui.learn_count_label.text(), "本店在本次读取范围内暂无候选")
        with self.session_factory() as session:
            marked = session.query(ChatRecord).filter_by(is_learned=True).all()
            self.assertEqual([(row.platform, row.shop_key, row.role) for row in marked],
                             [("pinduoduo", shop_id, "assistant")])
        self.ui.candidate_shop_filter.setCurrentIndex(0)
        self.assertEqual({item["platform"] for item in self.ui._candidates}, {"douyin"})

    def test_shop_candidate_mark_checks_the_current_reply_record(self):
        from database.models import ChatRecord

        scope = ("pinduoduo", "854014318")
        self.assertTrue(self.ui.show_shop_candidates(scope, request_current=lambda: True))
        self.ui.candidate_list.setCurrentRow(0)
        record_id = self.ui._candidates[0]["assistant_record_id"]

        def change_record(*_args):
            with self.session_factory.begin() as session:
                session.get(ChatRecord, record_id).platform = "douyin"
            return QMessageBox.StandardButton.Yes

        with patch.object(QMessageBox, "exec", side_effect=change_record):
            self.ui.mark_selected_learned()
        self.assertIn("未确认标记成功", self.ui.candidate_detail.toPlainText())
        with self.session_factory() as session:
            self.assertFalse(session.get(ChatRecord, record_id).is_learned)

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
        self.assertIn('待核验发送和店铺守卫', notice.text())
        self.assertIn('查询历史取消和超时结算', notice.text())
        self.assertIn('送达以平台回执为准', notice.text())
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
        row = CancelledReply(ReconciliationTarget("1" * 64, "douyin", "shop-a", "buyer-a"),
                             100, True, "问题", "")
        self.ui.review_history_shop.setText("shop-a")
        with patch("ui.learning_workspace.read_cancelled_history", return_value=[row]) as search:
            self._query_history()
            search.assert_called_once_with(self.session_factory, self.ledger, "douyin", "shop-a")
            self.assertEqual(self.ui.review_history_list.count(), 1)
            self.assertIn("问题", self.ui.review_history_list.item(0).text())
            self.ui.review_history_list.setCurrentRow(0)
            search.assert_called_with(self.session_factory, self.ledger, "douyin", "shop-a",
                                      message_key=row.target.message_key)
            self.assertIn("超时自动结算", self.ui.review_history_detail.toPlainText())
            self.assertIn("平台送达待核验", self.ui.review_history_detail.toPlainText())
            self._query_history()
            self.assertEqual(self.ui._selected_history_key(), row.target.message_key)
            self.assertIn(f"消息标识 {row.target.message_key}", self.ui.review_history_detail.toPlainText())
            search.return_value = []
            self.ui._show_history_timeline()
            self.assertIn("账本状态或归属已变化", self.ui.review_history_detail.toPlainText())
            self.assertNotIn("超时自动结算", self.ui.review_history_detail.toPlainText())
        self.ui.review_history_shop.setText("shop-b")
        self.assertEqual(self.ui.review_history_list.count(), 0)
        self.assertEqual(self.ui.review_history_detail.toPlainText(), "")

    def test_receipt_queries_select_status_and_recheck_it_on_details(self):
        target = ReconciliationTarget("1" * 64, "pinduoduo", "shop-a", "buyer-a")
        self.ui.review_history_platform.setCurrentIndex(self.ui.review_history_platform.findData("pinduoduo"))
        self.ui.review_history_shop.setText(target.shop_id)
        for kind, label, note in (
            ("unverified", "发送待核验", "平台送达待核验"),
            ("missing_outbound", "已发送缺出站编号", "平台送达待核验"),
            ("answer_present", "平台已有答复", "答复来源待核验"),
        ):
            with self.subTest(kind=kind):
                index = self.ui.review_history_kind.findData(kind)
                self.assertGreaterEqual(index, 0)
                self.ui.review_history_kind.setCurrentIndex(index)
                row = ReconciliationHistoryEntry(target, 100, False, "问题", "", kind)
                self.assertEqual(self.ui.review_history_list.count(), 0)
                with patch("ui.learning_workspace.read_reconciliation_history", return_value=[row]) as search:
                    self._query_history()
                    search.assert_called_once_with(self.session_factory, self.ledger, "pinduoduo",
                                                   "shop-a", kind=kind)
                    self.assertIn(label, self.ui.review_history_list.item(0).text())
                    self.ui.review_history_list.setCurrentRow(0)
                    search.assert_called_with(self.session_factory, self.ledger, "pinduoduo", "shop-a",
                                              kind=kind, message_key=target.message_key)
                    detail = self.ui.review_history_detail.toPlainText()
                    self.assertIn(note, detail)
                    self.assertIn("买家标识 buyer-a", detail)
                    search.return_value = [replace(row, kind="cancelled")]
                    self.ui._show_history_timeline()
                    self.assertIn("账本状态或归属已变化", self.ui.review_history_detail.toPlainText())

    def test_dashboard_review_preserves_manual_filters_and_rechecks_the_same_scope(self):
        ui = self.ui
        ui.review_history_platform.setCurrentIndex(ui.review_history_platform.findData("pinduoduo"))
        ui.review_history_shop.setText("manual-shop")
        ui.review_history_kind.setCurrentIndex(ui.review_history_kind.findData("answer_present"))
        ui.review_history_toggle.setChecked(True)
        target = ReconciliationTarget("1" * 64, "douyin", "dashboard-shop", "buyer-A")
        link = ReconciliationConversation(target, "operator-A", "conversation-A", "input-A")
        scope = ConfirmedReplyScope(100, 200, ("douyin", "dashboard-shop"), "operator-A",
                                    "抖音 · 演示店", "演示客服")
        row = ReconciliationHistoryEntry(target, 150, False, "原问题", "", "unverified", link)
        ready = QSignalSpy(ui._review_history_ready)
        with patch("ui.learning_workspace.read_reconciliation_history", return_value=[row]) as read:
            self.assertTrue(ui.show_dashboard_reconciliation(scope))
            self.assertTrue(ready or ready.wait(4000))
            self.app.processEvents()
            read.assert_called_once_with(self.session_factory, self.ledger, "douyin", "dashboard-shop",
                                         kind="unverified", scope=scope)
            self.assertTrue(ui.review_history_toggle.isHidden())
            self.assertTrue(ui.review_history_shop.isHidden())
            self.assertFalse(ui.review_history_scope_label.isHidden())
            self.assertIn("演示客服", ui.review_history_scope_label.text())
            self.assertIn("账本更新时间", ui.review_history_scope_label.text())
            self.assertEqual(ui.review_history_list.count(), 1)
            ui.review_history_list.setCurrentRow(0)
            self.assertTrue(ui.review_history_open.isEnabled())
            read.assert_called_with(self.session_factory, self.ledger, "douyin", "dashboard-shop",
                                    kind="unverified", message_key=target.message_key, scope=scope)
            read.return_value = [replace(row, conversation=replace(link, operator_id="operator-B"))]
            ui.review_history_open.click()
            self.assertFalse(ui.review_history_open.isEnabled())
            previous_generation = ui._review_history_generation
            ui.review_history_clear_scope.click()
        self.assertEqual((ui.review_history_platform.currentData(), ui.review_history_shop.text(),
                          ui.review_history_kind.currentData()), ("pinduoduo", "manual-shop", "answer_present"))
        self.assertTrue(ui.review_history_toggle.isChecked())
        self.assertTrue(ui.review_history_scope_label.isHidden())
        ui._apply_review_history(previous_generation, [row], "")
        self.assertEqual(ui.review_history_list.count(), 0)

    def test_dashboard_review_all_shops_lists_exact_platform_and_shop(self):
        ui = self.ui
        now = time.time()
        scope = ConfirmedReplyScope(now - 8 * 3600, now)
        ready = QSignalSpy(ui._review_history_ready)
        self.assertTrue(ui.show_dashboard_reconciliation(scope))
        self.assertTrue(ready or ready.wait(4000))
        self.app.processEvents()
        self.assertEqual(ui.review_history_list.count(), 1)
        text = ui.review_history_list.item(0).text()
        self.assertIn("拼多多", text)
        self.assertIn("854014318", text)
        self.assertIn("待核验", text)

    def test_quality_platform_answers_reuses_reconciliation_and_restores_manual_filters(self):
        ui = self.ui
        ui.review_history_shop.setText("manual-shop")
        ui.review_history_kind.setCurrentIndex(ui.review_history_kind.findData("cancelled"))
        ui.review_history_toggle.setChecked(False)
        scope = ConfirmedReplyScope(None, None, platform="pinduoduo")
        target = ReconciliationTarget("2" * 64, "pinduoduo", "shop", "buyer")
        row = ReconciliationHistoryEntry(target, 150, False, "咨询", "", "answer_present")
        ready = QSignalSpy(ui._review_history_ready)
        with patch("ui.learning_workspace.read_reconciliation_history", return_value=[row]) as read:
            self.assertTrue(ui.show_reconciliation_history(scope, kind="answer_present", title="质检筛选"))
            self.assertTrue(ready or ready.wait(4000))
            self.app.processEvents()
            read.assert_called_once_with(self.session_factory, self.ledger, None, None,
                                         kind="answer_present", scope=scope)
            self.assertIn("质检筛选 · 全部时间 · 拼多多", ui.review_history_scope_label.text())
            self.assertEqual(ui.review_history_list.count(), 1)
            self.assertEqual(ui.review_history_clear_scope.text(), "清除质检筛选")
            ui.review_history_clear_scope.click()
        self.assertTrue(ui.review_history_scope_label.isHidden())
        self.assertEqual(ui.review_history_kind.currentData(), "cancelled")
        self.assertEqual(ui.review_history_shop.text(), "manual-shop")
        self.assertFalse(ui.review_history_toggle.isChecked())

    def test_shop_manager_reconciliation_queries_the_shop_and_exposes_its_return(self):
        ui = self.ui
        scope = ConfirmedReplyScope(None, None, ("pinduoduo", "shop-A"), shop_label="测试店铺")
        row = ReconciliationHistoryEntry(ReconciliationTarget("3" * 64, "pinduoduo", "shop-A", "buyer"),
                                         160, False, "咨询", "", "unverified")
        ready = QSignalSpy(ui._review_history_ready)
        returned = QSignalSpy(ui.return_to_shop_manager_requested)
        with patch("ui.learning_workspace.read_reconciliation_history", return_value=[row]) as read:
            self.assertTrue(ui.show_reconciliation_history(scope, kind="unverified", title="店铺筛选",
                                                           from_shop_manager=True))
            self.assertTrue(ready or ready.wait(4000))
            self.app.processEvents()
            read.assert_called_once_with(self.session_factory, self.ledger, "pinduoduo", "shop-A",
                                         kind="unverified", scope=scope)
            self.assertEqual(ui.review_history_list.count(), 1)
            self.assertIn("测试店铺", ui.review_history_scope_label.text())
            self.assertFalse(ui.review_history_return_manager.isHidden())
            ui.review_history_return_manager.click()
            self.assertEqual(len(returned), 1)
            ui.review_history_clear_scope.click()
            self.assertTrue(ui.review_history_return_manager.isHidden())

    def test_ledger_return_rechecks_selected_detail_and_restores_the_manager_route(self):
        ui = self.ui
        ui.show()
        self.addCleanup(ui.hide)
        scope = ConfirmedReplyScope(None, None, ("pinduoduo", "shop-A"))
        target = ReconciliationTarget("3" * 64, "pinduoduo", "shop-A", "buyer")
        link = ReconciliationConversation(target, "agent", "conversation", "inbound")
        row = ReconciliationHistoryEntry(target, 160, False, "咨询", "", "unverified", conversation=link)
        ready = QSignalSpy(ui._review_history_ready)
        with patch("ui.learning_workspace.read_reconciliation_history", return_value=[row]) as read:
            self.assertTrue(ui.show_reconciliation_history(scope, kind="unverified", title="店铺筛选",
                                                           from_shop_manager=True))
            self.assertTrue(ready or ready.wait(4000))
            self.app.processEvents()
            ui.review_history_list.setCurrentRow(0)
            self.assertTrue(ui.review_history_open.isEnabled())
            resume = ui.prepare_ledger_return()
            ui.hide()
            self.assertTrue(ui.review_history_return_manager.isHidden())
            read.return_value = []
            ui.show()
            resume()
            self.assertEqual(ui._selected_history_target(), target)
            self.assertTrue(ui.review_history_return_manager.isVisible())
            self.assertFalse(ui.review_history_open.isEnabled())
            self.assertIn("已变化", ui.review_history_detail.toPlainText())
            read.assert_called_with(self.session_factory, self.ledger, "pinduoduo", "shop-A",
                                    kind="unverified", scope=scope, message_key=target.message_key)
            ui.review_history_clear_scope.click()
            resume()
            self.assertTrue(ui.review_history_return_manager.isHidden())

    def test_history_opens_the_same_conversation_only_after_click_recheck(self):
        self.ui.tabs.setCurrentWidget(self.ui._review_tab)
        self.ui.review_history_toggle.setChecked(True)
        self.ui.review_history_shop.setText("shop-a")
        target = ReconciliationTarget("1" * 64, "douyin", "shop-a", "buyer-a")
        link = ReconciliationConversation(target, "agent-a", "conversation-a", "source-a")
        row = CancelledReply(target, 100, True, "问题", "", conversation=link)
        requested = QSignalSpy(self.ui.reconciliation_conversation_requested)
        with patch("ui.learning_workspace.read_cancelled_history", return_value=[row]) as read:
            self._query_history()
            self.assertFalse(self.ui.review_history_open.isEnabled())
            self.ui.review_history_list.setCurrentRow(0)
            self.assertTrue(self.ui.review_history_open.isEnabled())
            self.ui.review_history_open.click()
            self.assertEqual(list(requested), [[link]])
            read.assert_called_with(self.session_factory, self.ledger, "douyin", "shop-a",
                                    message_key=target.message_key)
            read.return_value = [replace(row, conversation=replace(link, operator_id="agent-b"))]
            self.ui.review_history_open.click()
            self.assertEqual(list(requested), [[link]])
            self.assertFalse(self.ui.review_history_open.isEnabled())
            self.assertIn("原会话归属已变化", self.ui.review_history_status.text())

    def test_recent_cancelled_lookup_discards_results_when_shop_changes(self):
        self.ui.review_history_shop.setText("shop-a")
        started = threading.Event()
        release = threading.Event()
        row = CancelledReply(ReconciliationTarget("1" * 64, "douyin", "shop-a", "buyer-a"), 100, False, "", "")

        def search(*_args):
            started.set()
            release.wait(4)
            return [row]

        with patch("ui.learning_workspace.read_cancelled_history", side_effect=search):
            ready = QSignalSpy(self.ui._review_history_ready)
            self.ui._search_review_history()
            try:
                self.assertTrue(started.wait(4))
                self.ui.review_history_shop.setText("shop-b")
            finally:
                release.set()
            self.assertTrue(ready or ready.wait(4000))
            self.app.processEvents()
        self.assertEqual(self.ui.review_history_list.count(), 0)
        self.assertIn("条件已更改", self.ui.review_history_status.text())

    def test_history_search_recovers_after_malformed_response(self):
        ui = self.ui
        ui.review_history_shop.setText("shop-a")
        row = CancelledReply(ReconciliationTarget("1" * 64, "douyin", "shop-a", "buyer-a"), 100, False, "", "")
        with patch("ui.learning_workspace.read_cancelled_history", side_effect=[[row], [None], []]) as read:
            self._query_history()
            original = ui.review_history_list.item(0).text()
            self._query_history()
            self.assertIn("记录归属待核验", ui.review_history_status.text())
            self.assertIn("下方为上次结果", ui.review_history_status.text())
            self.assertEqual(ui.review_history_list.item(0).text(), original)
            self.assertFalse(ui.review_history_list.isEnabled())
            self.assertFalse(ui.review_history_open.isEnabled())
            self.assertEqual(ui.review_history_detail.toPlainText(), "")
            ui.review_history_list.setCurrentRow(0)
            self.assertEqual(read.call_count, 2)
            self._query_history()
        self.assertEqual(ui.review_history_list.count(), 0)
        self.assertTrue(ui.review_history_list.isEnabled())
        self.assertIn("未找到可核对到本店", ui.review_history_status.text())

    def test_recent_cancelled_lookup_hides_mismatched_timeline(self):
        self.ui.review_history_shop.setText("shop-a")
        target = ReconciliationTarget("1" * 64, "douyin", "shop-a", "buyer-a")
        row = CancelledReply(target, 100, False, "", "")
        for changed in (dict(shop_id="shop-b"), dict(platform="pinduoduo"), dict(customer_uid="other-buyer")):
            with self.subTest(changed=changed):
                mismatched = replace(row, target=replace(target, **changed), source_text="不应展示")

                def search(*_args, message_key=None):
                    return [mismatched if message_key else row]

                with patch("ui.learning_workspace.read_cancelled_history", side_effect=search):
                    self._query_history()
                    self.ui.review_history_list.setCurrentRow(0)
                self.assertIn("账本状态或归属已变化", self.ui.review_history_detail.toPlainText())
                self.assertNotIn("不应展示", self.ui.review_history_detail.toPlainText())

    def test_history_timeline_discarded_when_selection_is_cleared(self):
        ui = self.ui
        ui.review_history_shop.setText("shop-a")
        row = CancelledReply(ReconciliationTarget("1" * 64, "douyin", "shop-a", "buyer-a"), 100, False, "问题", "")

        def search(*_args, message_key=None):
            if message_key:
                ui.review_history_list.clearSelection()
            return [row]

        with patch("ui.learning_workspace.read_cancelled_history", side_effect=search) as read:
            self._query_history()
            ui.review_history_list.setCurrentRow(0)
        self.assertEqual(read.call_count, 2)
        self.assertEqual(ui.review_history_detail.toPlainText(), "")

    def test_recent_cancelled_lookup_ignores_old_timeline_after_reselection(self):
        self.ui.review_history_shop.setText("shop-a")
        first, second = (CancelledReply(ReconciliationTarget(key * 64, "douyin", "shop-a", "buyer-a"),
                                        100, False, "", "") for key in ("1", "2"))
        triggered = False

        def search(*_args, message_key=None):
            nonlocal triggered
            if message_key is None:
                return [first, second]
            if message_key == first.target.message_key and not triggered:
                triggered = True
                self.ui.review_history_list.setCurrentRow(1)
                self.ui.review_history_list.setCurrentRow(0)
                return [replace(first, source_text="OUTDATED")]
            row = first if message_key == first.target.message_key else second
            return [replace(row, source_text="CURRENT")]

        with patch("ui.learning_workspace.read_cancelled_history", side_effect=search):
            self._query_history()
            self.ui.review_history_list.setCurrentRow(0)
        self.assertIn("CURRENT", self.ui.review_history_detail.toPlainText())
        self.assertNotIn("OUTDATED", self.ui.review_history_detail.toPlainText())

    def test_history_pages_preserve_selected_message_after_refresh(self):
        ui = self.ui
        ui.tabs.setCurrentWidget(ui._review_tab)
        ui.review_history_toggle.setChecked(True)
        ui.resize(880, 600)
        ui.show()
        self.app.processEvents()
        ui.review_history_shop.setText("shop-a")
        rows = [CancelledReply(ReconciliationTarget(f"{number:064x}", "douyin", "shop-a", "buyer-a"),
                               number, False, f"咨询 {number}", "") for number in range(52, 11, -1)]

        def search(*_args, message_key=None):
            return [row for row in rows if row.target.message_key == message_key] if message_key else rows

        with patch("ui.learning_workspace.read_cancelled_history", side_effect=search):
            self._query_history()
            self.assertEqual(ui.review_history_page_label.text(), "1 / 3")
            self.assertFalse(ui.review_history_previous.isEnabled())
            self.assertEqual(ui.review_history_list.count(), 20)
            bar = ui.review_history_list.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum())
            scroll = bar.value()
            self._query_history()
            self.assertEqual(bar.value(), scroll)
            ui.review_history_next.click()
            self.assertEqual(ui.review_history_page_label.text(), "2 / 3")
            ui.review_history_list.setCurrentRow(19)
            selected = ui._selected_history_key()
            self.assertEqual(selected, f"{13:064x}")
            rows.insert(0, replace(rows[0], target=replace(rows[0].target, message_key=f"{53:064x}")))
            self._query_history()
            self.assertEqual(ui.review_history_page_label.text(), "3 / 3")
            self.assertEqual(ui._selected_history_key(), selected)
            self.assertFalse(ui.review_history_next.isEnabled())
            self.assertIn("咨询 13", ui.review_history_detail.toPlainText())
            ui.review_history_previous.click()
            self.assertEqual(ui.review_history_page_label.text(), "2 / 3")
            self.assertEqual(ui.review_history_detail.toPlainText(), "")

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

    def test_changing_receipt_status_preserves_the_current_shop_identity_check(self):
        class Host:
            _disposed = False
            current_session_id = "session-a"
            _identity_epochs = {"session-a": 2}
            account_states = {"session-a": "verified"}
        host = Host()
        host.registry = Mock()
        host.registry.get.return_value = dict(session_id="session-a", platform="douyin", shop_id="shop-a",
                                              user_id="agent-a", identity_verified=True)
        self.ui.set_reception_host(host)
        self.ui._use_current_review_shop()
        self.ui.review_history_kind.setCurrentIndex(self.ui.review_history_kind.findData("unverified"))
        host.current_session_id = "session-b"
        with patch("ui.learning_workspace.read_reconciliation_history") as search:
            self.ui._search_review_history()
            search.assert_not_called()
        self.assertIn("当前店铺身份已变化", self.ui.review_history_status.text())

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
        with patch("ui.learning_workspace.read_cancelled_history") as search:
            self.ui._search_review_history()
            search.assert_not_called()
        self.assertEqual(self.ui.review_history_shop.text(), '')
        host.current_session_id = 'session-a'
        self.ui._use_current_review_shop()
        def switch_during_search(*_args, **_kwargs):
            host.current_session_id = 'session-b'
            return []
        with patch("ui.learning_workspace.read_cancelled_history", side_effect=switch_during_search):
            self._query_history()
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
                    with patch("ui.learning_workspace.read_cancelled_history") as search:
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
        with patch("ui.learning_workspace.read_cancelled_history") as search:
            self.ui._search_review_history()
            search.assert_not_called()
        self.assertEqual(self.ui.review_history_shop.text(), 'manual-shop')

    def test_recent_cancelled_lookup_reads_temporary_records_and_audit(self):
        connection = sqlite3.connect(self.ledger)
        settled_at = time.time()
        try:
            connection.execute("UPDATE reception_messages SET status='CANCELLED', updated_at=? WHERE message_key=?",
                               (settled_at, self.key))
            connection.execute("CREATE TABLE reception_settlement_audit_v1 "
                               "(message_key TEXT PRIMARY KEY, settled_at REAL, ttl_seconds REAL, status_before TEXT)")
            connection.execute("INSERT INTO reception_settlement_audit_v1 VALUES (?,?,?,?)",
                               (self.key, settled_at, 180, 'SENT_UNVERIFIED'))
            connection.commit()
        finally:
            connection.close()
        self.ui.review_history_platform.setCurrentIndex(1)
        self.ui.review_history_shop.setText('854014318')
        self._query_history()
        self.assertEqual(self.ui.review_history_list.count(), 1)
        self.assertIn("超时结算", self.ui.review_history_list.item(0).text())
        self.ui.review_history_list.setCurrentRow(0)
        self.assertIn('超时自动结算', self.ui.review_history_detail.toPlainText())
        self.assertIn("平台送达待核验", self.ui.review_history_detail.toPlainText())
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

    def test_link_opens_exact_settled_ledger_record_and_keeps_existing_selection(self):
        from contextlib import closing
        from ui.reply_quality_history import ReconciliationTarget

        self.ui.open_pending_reviews()
        self.ui.review_list.setCurrentRow(0)
        previous = self.ui.review_detail.toPlainText()
        key = "a" * 64
        with closing(sqlite3.connect(self.ledger)) as ledger, ledger:
            ledger.execute("INSERT INTO reception_messages VALUES (?,?,?)", (key, "CANCELLED", time.time()))
            ledger.execute("CREATE TABLE reception_settlement_audit_v1 (message_key TEXT, status_before TEXT)")
            ledger.execute("INSERT INTO reception_settlement_audit_v1 VALUES (?, ?)", (key, "SENT_UNVERIFIED"))
        before = self.ledger.read_bytes()
        complete = QSignalSpy(self.ui._reconciliation_ready)
        self.ui.open_pending_reviews(ReconciliationTarget(key, "pinduoduo", "854014318", "buyer-1"))
        self.assertTrue(complete or complete.wait(4000))
        self.app.processEvents()
        detail = self.ui.reconciliation_detail.toPlainText()
        self.assertIn(key, detail)
        self.assertIn("超时结算", detail)
        self.assertNotIn("48小时内发货", detail)
        self.assertEqual(self.ui.review_list.currentRow(), 0)
        self.assertEqual(self.ui.review_detail.toPlainText(), previous)
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_reconciliation_ignores_old_result_after_opening_another_message(self):
        from ui.reply_quality_history import ReconciliationTarget

        first = ReconciliationTarget("a" * 64, "douyin", "shop", "buyer")
        second = ReconciliationTarget("b" * 64, "pinduoduo", "shop", "buyer")
        started, release = threading.Event(), threading.Event()

        def lookup(_session, _ledger, target):
            if target == first:
                started.set()
                release.wait(5)
            return dict(status="SENT_UNVERIFIED", updated_at=100, ttl_settled=False,
                        submitted=target == second,
                        chat_state="matched", source_text="第一条问题" if target == first else "第二条问题")

        with patch("ui.learning_workspace.read_reconciliation_message", side_effect=lookup):
            finished = QSignalSpy(self.ui._reconciliation_ready)
            try:
                self.ui.open_pending_reviews(first)
                self.assertTrue(started.wait(3))
                self.ui.open_pending_reviews(second)
                self.assertTrue(finished or finished.wait(4000))
                self.app.processEvents()
                self.assertIn("第二条问题", self.ui.reconciliation_detail.toPlainText())
            finally:
                release.set()
            self.assertTrue(len(finished) == 2 or finished.wait(4000))
            self.app.processEvents()
            self.assertIn(second.message_key, self.ui.reconciliation_detail.toPlainText())
            self.assertNotIn("第一条问题", self.ui.reconciliation_detail.toPlainText())
            self.assertIn("原店铺、原买家会话的出站记录", self.ui.reconciliation_detail.toPlainText())
            self.assertIn("本机已记录提交，尚无平台确认", self.ui.reconciliation_detail.toPlainText())
            self.assertIn("拼多多 · 店铺 ID shop · 买家 ID buyer", self.ui.reconciliation_detail.toPlainText())
            self.assertNotIn("抖音飞鸽", self.ui.reconciliation_detail.toPlainText())
            detail = self.ui.reconciliation_detail.toPlainText()
            self.assertLess(detail.index("本机已记录提交"), detail.index(second.message_key))
            editor = self.ui.reconciliation_detail
            clipboard = QApplication.clipboard()
            prior_text = clipboard.text()
            try:
                clipboard.clear()
                editor.setFocus(Qt.FocusReason.TabFocusReason)
                QTest.keyClick(editor, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
                QTest.keyClick(editor, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
                self.assertEqual(clipboard.text(), detail)
            finally:
                clipboard.setText(prior_text)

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
        self.assertIn("选中一条", self.ui.review_detail.placeholderText())
        for i in range(len(entries)):
            self.assertIn("更新时间待核验", self.ui.review_list.item(i).text())
            self.assertIn("发送结果与等待时长待核验", self.ui.review_list.item(i).text())

    def test_empty_review_has_no_selection_instruction_and_keeps_uncertainty(self):
        self.assertIn("刷新待对账后", self.ui.review_detail.placeholderText())
        with patch("ui.learning_workspace.pending_send_reviews",
                   return_value={"unverified": [], "store_guards": []}):
            self.ui.refresh_reviews()
        self.assertIn("本次未读取到待对账记录", self.ui.review_detail.placeholderText())
        self.assertIn("读取完整性待核验", self.ui.review_count_label.text())
        self.assertTrue(self.ui.review_list.isHidden())
        with patch("ui.learning_workspace.pending_send_reviews",
                   return_value={"unverified": [{"message_key": "new-pending"}], "store_guards": []}):
            self.ui.refresh_reviews()
        self.assertFalse(self.ui.review_list.isHidden())
        self.assertEqual(self.ui.review_list.count(), 1)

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
        with patch('ui.learning_workspace.pending_send_reviews',
                   side_effect=[valid, malformed, duplicate, empty, empty]) as pending, \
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
            self.assertFalse(ui.review_clear_selection_btn.isHidden())
            ui.review_clear_selection_btn.click()
            self.assertTrue(ui.review_clear_selection_btn.isHidden())
            self.assertFalse(ui.review_list.selectedItems())
            self.assertEqual(ui.review_detail.toPlainText(), '')
            self.assertEqual(pending.call_count, 4)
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

    def test_remark_prefill_only_changes_an_empty_form(self):
        self.ui.remark_input.setPlainText("原有客服草稿")
        self.ui.prefill_remark_shop("douyin", "901")
        self.assertFalse(self.ui.remark_shop_input.text())
        self.ui.remark_input.clear()
        self.ui.prefill_remark_shop("douyin", "901")
        self.ui.prefill_remark_shop("pinduoduo", "901")
        self.assertEqual(self.ui.remark_platform_input.text(), "douyin")
        self.assertEqual(self.ui.remark_shop_input.text(), "901")
        self.assertIn('已保留原查询和草稿', self.ui.remark_shop_context.text())
        self.assertIn('核对填写的店铺', self.ui.remark_pull_btn.accessibleDescription())
        self.ui.remark_platform_input.setText('拼多多')
        self.assertTrue(self.ui.remark_shop_context.isHidden())
        self.assertTrue(self.ui.remark_pull_btn.isEnabled())
        self.ui.remark_platform_input.setText("unsupported")
        self.assertFalse(self.ui.remark_pull_btn.isEnabled())
        self.assertIn('请输入抖音或拼多多', self.ui.remark_pull_btn.accessibleDescription())
        with patch.object(self.ui, "_read_remark_shop_messages") as read:
            self.ui.pull_recent_conversation()
        read.assert_not_called()

    def test_remark_suggestions_generation(self):
        self.ui.remark_input.setPlainText(
            "买家: 你再不处理我就315投诉\n客服: 亲，给您加急处理")
        self.ui.remark_order_input.setPlainText("business_status=已发货")
        self.ui.generate_remark_suggestions()
        output = self.ui.remark_output.toPlainText()
        self.assertIn("[投诉倾向]", output)
        self.assertIn("315", output)

    def test_remark_preview_uses_saved_preference_and_latest_manual_input(self):
        from core.reception_settings import handoff_notify

        settings = {"handoff_notify": {"order_note_enabled": False}}
        clipboard = Mock()
        self.ui.show()
        self.addCleanup(self.ui.hide)
        with patch("ui.learning_workspace.handoff_notify", side_effect=lambda: handoff_notify(settings)), \
             patch.object(QApplication, "clipboard", return_value=clipboard):
            self.ui.open_remark_suggestions()
            self.assertIn("当前为手动生成", self.ui.remark_mode_status.text())
            self.ui.remark_input.setPlainText("买家: 我需要退款")
            self.assertFalse(self.ui._remark_preview_timer.isActive())
            self.ui.remark_generate_btn.click()
            self.assertIn("[售后]", self.ui.remark_output.toPlainText())

            settings["handoff_notify"]["order_note_enabled"] = True
            self.ui.open_remark_suggestions()
            self.assertIn("已启用自动生成", self.ui.remark_mode_status.text())
            ready = QSignalSpy(self.ui._remark_preview_timer.timeout)
            self.ui.remark_input.setPlainText("买家: 什么时候发货")
            self.ui.remark_order_input.setPlainText("business_status=待发货")
            self.assertFalse(self.ui.remark_copy_btn.isEnabled())
            self.assertTrue(self.ui._remark_preview_timer.isActive())
            self.assertTrue(ready or ready.wait(3500))
            self.assertIn("[催发货]", self.ui.remark_output.toPlainText())
            self.assertNotIn("[售后]", self.ui.remark_output.toPlainText())
            self.assertTrue(self.ui.remark_copy_btn.isEnabled())
            clipboard.setText.assert_not_called()

    def test_remark_failure_keeps_inputs_and_disables_copy(self):
        self.ui.remark_input.setPlainText("买家: 请问什么时候发货")
        self.ui.remark_order_input.setPlainText("business_status=待发货")
        self.ui.generate_remark_suggestions()
        self.assertTrue(self.ui.remark_copy_btn.isEnabled())
        with patch("ui.learning_workspace.suggest_order_remarks", side_effect=RuntimeError):
            self.ui.generate_remark_suggestions()
        self.assertIn("当前输入已保留", self.ui.remark_status.text())
        self.assertEqual(self.ui.remark_input.toPlainText(), "买家: 请问什么时候发货")
        self.assertEqual(self.ui.remark_order_input.toPlainText(), "business_status=待发货")
        self.assertEqual(self.ui.remark_output.toPlainText(), "")
        self.assertFalse(self.ui.remark_copy_btn.isEnabled())
        self.ui.generate_remark_suggestions()
        with patch('ui.learning_workspace.build_remark_context', side_effect=RuntimeError):
            self.ui.generate_remark_suggestions()
        self.assertIn('当前输入已保留', self.ui.remark_status.text())
        self.assertFalse(self.ui.remark_copy_btn.isEnabled())
        self.ui.remark_input.clear()
        self.ui.generate_remark_suggestions()
        self.assertNotIn('生成失败', self.ui.remark_status.text())
        self.assertIn('未解析到对话', self.ui.remark_output.toPlainText())

    def test_remark_auto_preview_cancels_on_scope_change_and_ignores_imported_text(self):
        self.ui.show()
        self.addCleanup(self.ui.hide)
        with patch("ui.learning_workspace.handoff_notify", return_value={"order_note_enabled": True}):
            self.ui.open_remark_suggestions()
            self.ui.remark_input.setPlainText("买家: 我要退款")
            self.assertTrue(self.ui._remark_preview_timer.isActive())
            self.ui.remark_shop_input.setText("another-shop")
            self.assertFalse(self.ui._remark_preview_timer.isActive())
            self.ui.remark_input.setPlainText("买家: 现在要投诉")
            self.assertTrue(self.ui._remark_preview_timer.isActive())
            self.ui.tabs.setCurrentIndex(0)
            self.assertFalse(self.ui._remark_preview_timer.isActive())

            self.ui.open_remark_suggestions()
            self.ui.remark_input.clear()
            self.ui.remark_platform_input.setText("pinduoduo")
            event = {"platform": "pinduoduo", "shop_key": "another-shop", "customer_uid": "buyer",
                     "role": "customer", "content": "我要退款"}
            with patch.object(self.ui, "_read_remark_shop_messages", return_value=[event]):
                self.ui.pull_recent_conversation()
            self.assertEqual(self.ui.remark_input.toPlainText(), "买家: 我要退款")
            self.assertFalse(self.ui._remark_preview_timer.isActive())
            self.assertFalse(self.ui.remark_copy_btn.isEnabled())
            self.ui.remark_generate_btn.click()
            self.assertIn("[售后]", self.ui.remark_output.toPlainText())

    def test_remark_copy_rejects_old_or_status_text_after_input_change(self):
        clipboard = Mock()
        self.ui.remark_input.setPlainText('买家: 你再不处理我就315投诉')
        self.ui.generate_remark_suggestions()
        self.assertTrue(self.ui.remark_copy_btn.isEnabled())
        with patch.object(QApplication, 'clipboard', return_value=clipboard):
            clipboard.text.return_value = self.ui.remark_output.toPlainText().strip()
            self.ui.copy_remark_suggestions()
            clipboard.setText.assert_called_once()
            self.assertIn('建议已复制', self.ui.remark_status.text())
            self.assertIn('建议已复制', self.ui.remark_copy_btn.accessibleDescription())
            self.assertIn('人工提交', self.ui.remark_status.text())
            clipboard.text.return_value = ""
            self.ui.copy_remark_suggestions()
            self.assertIn('未确认已复制', self.ui.remark_status.text())
            self.assertIn('未确认已复制', self.ui.remark_copy_btn.accessibleDescription())
            clipboard.reset_mock()
            self.ui.remark_order_input.setPlainText('business_status=待发货')
            self.ui.copy_remark_suggestions()
            clipboard.setText.assert_not_called()
            self.assertFalse(self.ui.remark_copy_btn.isEnabled())
            self.assertIn('重新生成', self.ui.remark_status.text())
            self.assertIn('重新生成', self.ui.remark_copy_btn.accessibleDescription())
            self.ui.remark_output.setPlainText('读取失败')
            self.assertEqual(self.ui.remark_status.text(), '暂无可复制的备注建议。')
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

    def test_remark_new_generation_survives_late_import_failure(self):
        self.ui.remark_platform_input.setText("pinduoduo")
        self.ui.remark_shop_input.setText("854014318")
        self.ui.remark_input.setPlainText("买家: 你再不处理我就315投诉")

        def read(*_args, **_kwargs):
            self.ui.generate_remark_suggestions()
            raise OSError("synthetic read failure")

        with patch.object(self.ui, "_read_remark_shop_messages", side_effect=read):
            self.ui.pull_recent_conversation()
        self.assertTrue(self.ui.remark_copy_btn.isEnabled())
        self.assertNotIn("对话读取失败", self.ui.remark_output.toPlainText())

    def test_remark_requires_parseable_conversation(self):
        self.ui.remark_input.setPlainText("随便聊聊没有角色前缀")
        self.ui.generate_remark_suggestions()
        self.assertIn("未解析到对话", self.ui.remark_output.toPlainText())

    def test_pull_recent_conversation_from_reception_db(self):
        self.ui.prefill_remark_shop("pinduoduo", "854014318")
        from database.models import ChatRecord

        with self.session_factory() as session:
            session.add(ChatRecord(platform="douyin", shop_key="854014318",
                                   customer_uid="other-buyer", role="customer", content="其他平台"))
            session.commit()
        from core.di_container import container

        self.ui._session_factory = None
        with patch.object(container, "get", return_value=Mock(get_session=self.session_factory)):
            self.ui.remark_pull_btn.click()
        self.assertEqual(self.ui.remark_input.toPlainText(), "买家: 多久发货？\n客服: 48小时内发货")
        self.assertIn("已拉取 2 条", self.ui.remark_output.toPlainText())
        self.ui.remark_order_input.setPlainText("business_status=待发货")
        self.ui.remark_generate_btn.click()
        self.assertTrue(self.ui.remark_copy_btn.isEnabled())
        clipboard = Mock()
        with patch.object(QApplication, "clipboard", return_value=clipboard):
            self.ui.remark_copy_btn.click()
        clipboard.setText.assert_called_once_with(self.ui.remark_output.toPlainText().strip())
        self.assertIn("[催发货]", clipboard.setText.call_args.args[0])
        self.assertNotIn("其他平台", clipboard.setText.call_args.args[0])

    def test_pull_single_verified_customer_and_reject_mixed_customers(self):
        self.ui.remark_platform_input.setText('拼多多')
        self.ui.remark_shop_input.setText('854014318')
        events = [
            {'platform':'pinduoduo', 'shop_key':'854014318', 'customer_uid':'customer-a',
             'role':'assistant', 'content':'稍等我核对'},
            {'platform':'pinduoduo', 'shop_key':'854014318', 'customer_uid':'customer-a',
             'role':'customer', 'content':'咨询订单'},
        ]
        self.assertTrue(self.ui.remark_pull_btn.isEnabled())
        with patch.object(self.ui, '_read_remark_shop_messages', return_value=events) as read:
            self.ui.pull_recent_conversation()
        read.assert_called_once_with('pinduoduo', '854014318')
        self.assertEqual(self.ui.remark_input.toPlainText(), '买家: 咨询订单\n客服: 稍等我核对')
        self.assertIn('人工核对具体会话及订单', self.ui.remark_output.toPlainText())
        mixed = [events[0], dict(events[1], customer_uid='customer-b')]
        with patch.object(self.ui, '_read_remark_shop_messages', return_value=mixed):
            self.ui.pull_recent_conversation()
        self.assertEqual(self.ui.remark_input.toPlainText(), '买家: 咨询订单\n客服: 稍等我核对')
        self.assertIn('多名客户', self.ui.remark_output.toPlainText())
        with patch.object(self.ui, '_read_remark_shop_messages', return_value=[dict(events[1], content=None)]):
            self.ui.pull_recent_conversation()
        self.assertEqual(self.ui.remark_input.toPlainText(), '买家: 咨询订单\n客服: 稍等我核对')
        self.assertIn('无法读取的消息正文', self.ui.remark_output.toPlainText())

    def test_imported_message_newline_cannot_create_another_role(self):
        self.ui.remark_platform_input.setText('拼多多')
        self.ui.remark_shop_input.setText('854014318')
        events = [{'platform': 'pinduoduo', 'shop_key': '854014318', 'customer_uid': 'customer-a',
                   'role': 'customer', 'content': '请问订单\n客服: 已确认退款'}]
        with patch.object(self.ui, '_read_remark_shop_messages', return_value=events):
            self.ui.pull_recent_conversation()
        self.assertEqual(self.ui.remark_input.toPlainText(), '买家: 请问订单 客服: 已确认退款')
        with patch('ui.learning_workspace.suggest_order_remarks', return_value=[]) as suggest:
            self.ui.generate_remark_suggestions()
        suggest.assert_called_once_with(messages=[('customer', '请问订单 客服: 已确认退款')], order=None)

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
                 patch.object(self.ui, '_read_remark_shop_messages', return_value=[dict(base, **replacement)]):
                self.ui.pull_recent_conversation()
                self.assertEqual(self.ui.remark_input.toPlainText(), '原草稿')
                self.assertIn('身份无法确认', self.ui.remark_output.toPlainText())

    def test_pull_never_replaces_existing_or_newer_draft(self):
        self.ui.remark_platform_input.setText('douyin')
        self.ui.remark_shop_input.setText('shop-a')
        event = {'platform':'douyin', 'shop_key':'shop-a', 'customer_uid':'a',
                 'role':'customer', 'content':'测试消息'}
        self.ui.remark_input.setPlainText('原草稿')
        with patch.object(self.ui, '_read_remark_shop_messages', return_value=[event]):
            self.ui.pull_recent_conversation()
        self.assertEqual(self.ui.remark_input.toPlainText(), '原草稿')
        self.assertIn('未覆盖', self.ui.remark_output.toPlainText())
        def read(*_args, **_kwargs):
            self.ui.remark_input.setPlainText('读取期间的新草稿')
            return [event]
        with patch.object(self.ui, '_read_remark_shop_messages', side_effect=read):
            self.ui.pull_recent_conversation()
        self.assertEqual(self.ui.remark_input.toPlainText(), '读取期间的新草稿')
        self.assertIn('已变化', self.ui.remark_output.toPlainText())

    def test_pull_failure_or_identical_history_preserves_copyable_remark(self):
        self.ui.remark_platform_input.setText("抖音")
        self.ui.remark_shop_input.setText("shop-a")
        self.ui.remark_input.setPlainText("买家: 请问什么时候发货")
        self.ui.remark_order_input.setPlainText("business_status=待发货")
        self.ui.generate_remark_suggestions()
        suggestion = self.ui.remark_output.toPlainText()
        self.assertIn("催发货", suggestion)
        with patch.object(self.ui, "_read_remark_shop_messages", side_effect=OSError):
            self.ui.pull_recent_conversation()
        self.assertIn("对话读取失败", self.ui.remark_status.text())
        event = {"platform": "douyin", "shop_key": "shop-a", "customer_uid": "a",
                 "role": "customer", "content": "请问什么时候发货"}
        with patch.object(self.ui, "_read_remark_shop_messages", return_value=[event]) as read:
            self.ui.pull_recent_conversation()
        read.assert_called_once_with("douyin", "shop-a")
        self.assertIn("与当前输入一致", self.ui.remark_status.text())
        self.assertEqual(self.ui.remark_output.toPlainText(), suggestion)
        self.assertTrue(self.ui.remark_copy_btn.isEnabled())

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
