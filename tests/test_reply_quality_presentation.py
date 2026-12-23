import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import sqlite3
import threading
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QTextDocument
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import (QApplication, QCheckBox, QDialog, QFrame, QLabel,
                             QPlainTextEdit, QPushButton, QScrollArea, QTabWidget, QTextEdit)
from tests import test_reception_record_lookup as lookup_fixture
from ui.reply_quality_history import ConfirmedReplyScope
from ui.reply_quality_ui import ReplyQualityUI, _read_original_reply


class ReplyQualityPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.records = [dict(key=f'key-{i}', platform='douyin', shop_id='shop',
                             customer_uid=f'buyer-{i}', source_text='咨询', reply_text='您好',
                             sent_at=i, send_status='SENT_UNVERIFIED', status='pending')
                        for i in range(25)]
        class Store:
            def list_items(inner):
                return list(self.records)

            def update_reply(inner, key, text, *, mark_done=False):
                for index, item in enumerate(self.records):
                    if item["key"] == key:
                        self.records[index] = dict(item, reply_text=text, edited_reply=True,
                                                   status="done" if mark_done else item["status"])
                        return True
                return False

            def mark_done(inner, key):
                for index, item in enumerate(self.records):
                    if item["key"] == key and item["status"] != "done":
                        self.records[index] = dict(item, status="done")
                        return True
                return False
        with patch.object(ReplyQualityUI, '_try_bind_store', lambda ui: setattr(ui, '_store', Store())), \
             patch.object(ReplyQualityUI, '_try_bind_registry', lambda ui: None):
            self.ui = ReplyQualityUI()
        self.ui._timer.stop()
        self.addCleanup(self.ui.deleteLater)

    def test_enter_opens_the_selected_record_from_any_table_column(self):
        self.ui.show()
        table = self.ui.table
        table.setCurrentCell(0, 1)
        table.setFocus()
        QApplication.processEvents()
        with patch.object(self.ui, "_dispatch_displayed_action") as dispatch:
            QTest.keyClick(table, Qt.Key.Key_Return)
            dispatch.assert_called_once()
            self.assertEqual(dispatch.call_args.args[2], table.item(0, 0).data(Qt.ItemDataRole.UserRole + 1)["key"])
            dispatch.reset_mock()
            table.clearSelection()
            self.assertIsNotNone(table.currentItem())
            QTest.keyClick(table, Qt.Key.Key_Return)
            dispatch.assert_not_called()

    def test_corrected_reply_identifies_text_and_original_send_status(self):
        self.records[-1].update(edited_reply=True, status="done", reply_text="人工复核内容")
        self.ui.reload()
        self.ui.status_filter.setCurrentText("已处理")
        self.ui.buyer_edit.setText("buyer-24")
        self.ui.search_button.click()
        reply = self.ui.table.item(0, 4)
        self.assertIn("人工修正：人工复核内容", reply.text())
        self.assertIn("状态对应原回复记录", reply.toolTip())
        self.assertEqual(self.ui.table.cellWidget(0, 5).text(), "已修正")

        def inspect_dialog(dialog):
            self.assertEqual(dialog.windowTitle(), "查看质检记录")
            source = dialog.findChild(QTextEdit, "qualityEditSource")
            corrected = dialog.findChild(QTextEdit, "qualityEditCurrentReply")
            self.assertEqual(source.toPlainText(), "咨询")
            self.assertEqual(corrected.toPlainText(), "人工复核内容")
            self.assertTrue(source.isReadOnly())
            self.assertTrue(corrected.isReadOnly())
            self.assertIsNone(dialog.findChild(QPlainTextEdit))
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, "exec", inspect_dialog):
            self.records[-1]["reply_text"] = "刷新前尚未展示的内容"
            self.ui.table.cellDoubleClicked.emit(0, 4)

    def test_confirmed_history_reuses_search_and_paging_with_read_only_details(self):
        history = [dict(key=f'history-{index}', platform='douyin' if index < 22 else 'pinduoduo',
                        shop_id='history-shop', customer_uid=f'history-buyer-{index}',
                        source_text='几天发货', reply_text='平台已确认的文本',
                        sent_at=index + 100, send_status='SENT') for index in range(25)]
        with patch("ui.reply_quality_ui._load_confirmed_reply_history", return_value=list(reversed(history))):
            completed = QSignalSpy(self.ui._history_ready)
            self.ui.status_filter.setCurrentText("已确认发送")
            self.assertTrue(bool(completed) or completed.wait(3000))
            self.app.processEvents()
        self.assertTrue(self.ui.table.isEnabled())
        self.assertEqual(self.ui.table.rowCount(), 20)
        self.ui.next_button.click()
        self.assertEqual(self.ui.table.rowCount(), 5)
        self.ui.buyer_edit.setText('history-buyer-24')
        self.ui.search_button.click()
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 2).text(), 'history-buyer-24')
        receipt_context = self.ui.table.item(0, 4).data(Qt.ItemDataRole.AccessibleDescriptionRole)
        self.assertIn("平台已确认这条回复出站", receipt_context)
        self.assertIn("买家收件和阅读状态需另行核对", receipt_context)
        action = self.ui.table.cellWidget(0, 5)
        self.assertEqual(action.text(), "查看")
        self.assertGreaterEqual(action.minimumWidth(), 52)

        opened = []

        def inspect_dialog(dialog):
            opened.append(dialog.windowTitle())
            self.assertEqual(dialog.windowTitle(), "查看已确认回复")
            original = dialog.findChild(QTextEdit, "qualityEditCurrentReply")
            self.assertEqual(original.toPlainText(), "平台已确认的文本")
            self.assertTrue(any("买家收件和阅读状态需另行核对" in label.text()
                                for label in dialog.findChildren(QLabel)))
            self.assertTrue(original.isReadOnly())
            self.assertIsNone(dialog.findChild(QPlainTextEdit))
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, "exec", inspect_dialog):
            self.ui.table.cellWidget(0, 5).click()
        self.assertEqual(opened, ["查看已确认回复"])

        self.ui.reset_button.click()
        self.assertEqual(self.ui.status_filter.currentText(), "待复核")
        self.assertEqual(self.ui.table.item(0, 2).text(), "buyer-24")
        self.assertTrue(any(button.text() == "修改" for button in
                            self.ui.table.cellWidget(0, 5).findChildren(QPushButton)))

    def test_dashboard_scope_uses_proven_account_and_half_open_confirmation_time(self):
        base = dict(platform="douyin", shop_id="same-shop", operator_id="agent-A", sent_at=100,
                    customer_uid="buyer-A", source_text="发货", reply_text="明天发", send_status="SENT")
        history = [
            dict(base, key="within"),
            dict(base, key="at-end", sent_at=200),
            dict(base, key="other-platform", platform="pinduoduo"),
            dict(base, key="other-account", operator_id="agent-B"),
            dict(base, key="unknown-account", operator_id=None),
        ]
        scope = ConfirmedReplyScope(100, 200, ("douyin", "same-shop"), "agent-A", "示例店铺", "客服甲")
        self.ui.buyer_edit.setText("此前的其他买家")
        self.ui.search_button.click()
        completed = QSignalSpy(self.ui._history_ready)
        with patch("ui.reply_quality_ui._load_confirmed_reply_history", return_value=history):
            self.assertTrue(self.ui.show_dashboard_history(scope))
            self.assertTrue(bool(completed) or completed.wait(3000))
            self.app.processEvents()
        self.assertIn("客服甲", self.ui.dashboard_scope_label.text())
        self.assertFalse(self.ui._dashboard_scope_bar.isHidden())
        self.assertTrue(self.ui.shop_filter.isHidden())
        self.assertEqual([item["key"] for item in self.ui._filtered], ["within"])
        self.assertEqual(self.ui.table.rowCount(), 1)

        self.ui.search_edit.setText("不存在")
        self.ui.search_button.click()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertFalse(self.ui._history_record_is_current(history[0]))
        self.assertIn("暂无可核对的自动回复", self.ui.page_label.text())
        self.ui.search_edit.clear()
        self.ui.search_button.click()
        self.ui.clear_dashboard_scope_button.click()
        self.assertEqual(self.ui.table.rowCount(), len(history))
        self.assertTrue(self.ui._dashboard_scope_bar.isHidden())
        self.assertFalse(self.ui.shop_filter.isHidden())

    def test_confirmed_history_sent_followup_opens_only_current_pending_case(self):
        from dataclasses import replace
        from hashlib import sha256

        from ui.reply_quality_history import ConfirmedFollowup

        reply = "好的，收到～"
        pending = ConfirmedFollowup(
            case_key="a" * 64, platform="douyin", shop_id="shop", operator_id="operator",
            buyer_id="buyer", conversation_id="conversation", source_id="source", outgoing_id="outbound",
            reply_digest=sha256(reply.encode("utf-8")).hexdigest(), reason="generation_unavailable", handled=False,
        )
        handled = replace(pending, case_key="b" * 64, outgoing_id="handled-outbound",
                          reason="buyer_video", handled=True)
        rows = [dict(key=case.case_key, platform=case.platform, shop_id=case.shop_id,
                     customer_uid=case.buyer_id, source_text="什么时候发货？", reply_text=reply,
                     sent_at=120 - i, send_status="SENT", followup=case)
                for i, case in enumerate((pending, handled))]
        self.ui.resize(460, 525)
        self.ui.show()
        with patch("ui.reply_quality_ui._load_confirmed_reply_history", return_value=rows):
            complete = QSignalSpy(self.ui._history_ready)
            self.ui.status_filter.setCurrentText("已确认发送")
            self.assertTrue(bool(complete) or complete.wait(3000))
            self.app.processEvents()

        action = self.ui.table.cellWidget(0, 5)
        self.assertEqual(action.text(), "待跟进")
        self.app.processEvents()
        self.assertEqual(self.ui.height(), 525)
        self.assertLess(self.ui.buyer_edit.geometry().bottom(), self.ui.search_edit.geometry().top())
        self.assertLess(self.ui.search_edit.geometry().bottom(), self.ui.reset_button.geometry().top())
        self.assertTrue(self.ui.table.viewport().rect().contains(action.geometry()))
        self.ui.resize(460, 460)
        self.app.processEvents()
        scrollbar = self.ui._page_scroll.verticalScrollBar()
        self.assertGreater(scrollbar.maximum(), 0)
        page_position = self.ui.page_label.y()
        scrollbar.setValue(scrollbar.maximum())
        self.app.processEvents()
        self.assertEqual(self.ui.page_label.y(), page_position)
        self.assertTrue(self.ui.rect().contains(self.ui.page_label.geometry()))
        self.ui.resize(460, 525)
        scrollbar.setValue(0)
        self.app.processEvents()
        action = self.ui.table.cellWidget(0, 5)
        self.assertTrue(self.ui.table.item(0, 4).text().startswith("兜底回复："))
        self.assertIn("AI 未能生成有效答复", self.ui.table.item(0, 4).data(Qt.ItemDataRole.AccessibleDescriptionRole))
        self.assertIn("待人工跟进", self.ui.table.item(0, 4).toolTip())
        request = QSignalSpy(self.ui.followup_requested)
        diagnostics = QSignalSpy(self.ui.model_diagnostics_requested)

        def open_case(dialog):
            notice = dialog.findChild(QLabel, "qualityFollowupStatus")
            self.assertIn("兜底回复", notice.text())
            self.assertIn("AI 未能生成有效答复", notice.text())
            dialog.findChild(QPushButton, "qualityOpenFollowup").click()
            return dialog.result()

        def inspect_finished(dialog):
            self.assertIn("跟进已处理", dialog.findChild(QLabel, "qualityFollowupStatus").text())
            self.assertIsNone(dialog.findChild(QPushButton, "qualityOpenFollowup"))
            self.assertIsNone(dialog.findChild(QPushButton, "qualityModelDiagnostics"))
            return QDialog.DialogCode.Rejected

        def open_diagnostics(dialog):
            dialog.findChild(QPushButton, "qualityModelDiagnostics").click()
            return dialog.result()

        with patch.object(QDialog, "exec", new=open_case):
            action.click()
        self.assertEqual(list(request), [[pending]])
        with patch.object(QDialog, "exec", new=inspect_finished):
            self.ui.table.cellWidget(1, 5).click()
        with patch.object(QDialog, "exec", new=open_diagnostics):
            action.click()
        self.assertEqual(len(diagnostics), 1)

        def retire_case(dialog):
            self.ui._records = [rows[1]]
            return open_case(dialog)

        with patch.object(QDialog, "exec", new=retire_case):
            action.click()
        self.assertEqual(list(request), [[pending]])
        self.assertIn("已变化", self.ui.status_note.text())

        def retire_diagnostics(dialog):
            self.ui._records = [rows[1]]
            return open_diagnostics(dialog)

        self.ui._records = rows
        with patch.object(QDialog, "exec", new=retire_diagnostics):
            action.click()
        self.assertEqual(len(diagnostics), 1)
        self.assertIn("已变化", self.ui.status_note.text())

    def test_platform_answers_route_preserves_the_verified_receipt_scope(self):
        self.ui._shop_names = {("douyin", "shop"): "示例店", ("pinduoduo", "shop"): "示例店"}
        history = [dict(key="confirmed", platform="douyin", shop_id="shop", customer_uid="buyer",
                        source_text="咨询", reply_text="您好", sent_at=120, operator_id="agent")]
        requested = QSignalSpy(self.ui.platform_answers_requested)

        def wait_for_history(call):
            ready = QSignalSpy(self.ui._history_ready)
            call()
            self.assertTrue(ready or ready.wait(3000))
            self.app.processEvents()

        with patch("ui.reply_quality_ui._load_confirmed_reply_history", return_value=history), \
             patch.object(self.ui, "_refresh_shop_names", side_effect=lambda: self.ui._shop_names):
            self.ui.platform_answers_button.click()
            self.assertEqual(len(requested), 0)
            wait_for_history(lambda: self.ui.status_filter.setCurrentText("已确认发送"))
            self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData("pinduoduo"))
            self.ui.search_edit.setText("未提交的搜索草稿")
            self.ui.platform_answers_button.click()
            self.assertEqual(requested[-1][0], ConfirmedReplyScope(None, None, platform="pinduoduo"))
            self.assertEqual(self.ui.search_edit.text(), "未提交的搜索草稿")
            self.assertEqual(self.ui.table.rowCount(), 0)

            period = ConfirmedReplyScope(100, 200)
            wait_for_history(lambda: self.ui.show_dashboard_history(period))
            self.ui.shop_filter.setCurrentIndex(self.ui.shop_filter.findData(("pinduoduo", "shop")))
            self.ui.platform_answers_button.click()
            route = requested[-1][0]
            self.assertEqual((route.start, route.end, route.shop), (100, 200, ("pinduoduo", "shop")))

            own_shop = ConfirmedReplyScope(100, 200, ("douyin", "shop"), "agent")
            wait_for_history(lambda: self.ui.show_dashboard_history(own_shop))
            self.ui.platform_answers_button.click()
            self.assertIs(requested[-1][0], own_shop)

    def test_confirmed_history_filters_verified_followups_with_account_and_date_scope(self):
        from dataclasses import replace
        from hashlib import sha256

        from ui.reply_quality_history import ConfirmedFollowup

        reply = "我先为您记录，稍后由客服跟进。"
        generation = ConfirmedFollowup(
            case_key="a" * 64, platform="douyin", shop_id="shop", operator_id="agent",
            buyer_id="buyer", conversation_id="conversation", source_id="source", outgoing_id="outbound",
            reply_digest=sha256(reply.encode("utf-8")).hexdigest(), reason="generation_unavailable", handled=False,
        )
        media = replace(generation, case_key="b" * 64, reason="buyer_video")
        handled = replace(generation, case_key="c" * 64, handled=True)
        pdd = replace(generation, case_key="d" * 64, platform="pinduoduo")
        other_agent = replace(generation, case_key="e" * 64, operator_id="other")
        old = replace(generation, case_key="f" * 64)

        def row(case, stamp=120):
            return dict(key=case.case_key, platform=case.platform, shop_id=case.shop_id,
                        operator_id=case.operator_id, customer_uid=case.buyer_id, sent_at=stamp,
                        source_text="发货咨询", reply_text=reply, send_status="SENT", followup=case)

        uncoupled = dict(row(generation), key="ordinary", followup=None)
        history = [row(generation, 122), row(media, 121), row(handled), uncoupled,
                   row(pdd), row(other_agent), row(old, 99)]
        scope = ConfirmedReplyScope(100, 200, ("douyin", "shop"), "agent", "示例店铺", "客服甲")

        def keys():
            return [item["key"] for item in self.ui._filtered]

        def wait_for_history(call):
            completed = QSignalSpy(self.ui._history_ready)
            call()
            self.assertTrue(bool(completed) or completed.wait(3000))
            self.app.processEvents()

        self.assertTrue(self.ui._followup_bar.isHidden())
        with patch("ui.reply_quality_ui._load_confirmed_reply_history", side_effect=lambda: list(history)) as load:
            wait_for_history(lambda: self.assertTrue(self.ui.show_dashboard_history(scope)))
            self.assertFalse(self.ui._followup_bar.isHidden())
            self.assertEqual(keys(), [generation.case_key, media.case_key, handled.case_key, "ordinary"])

            self.ui.followup_filter.setCurrentText("已确认兜底")
            self.assertEqual(keys(), [generation.case_key, media.case_key, handled.case_key])
            self.ui.search_edit.setText("没有匹配的样本词")
            self.ui.search_button.click()
            self.assertEqual(keys(), [])
            self.assertIn("没有符合当前筛选条件的兜底回复", self.ui.page_label.text())
            self.ui.search_edit.clear()
            self.ui.search_button.click()

            self.ui.followup_filter.setCurrentText("待人工跟进")
            self.assertEqual(keys(), [generation.case_key, media.case_key])
            self.ui.followup_filter.setCurrentText("生成失败待跟进")
            self.assertEqual(keys(), [generation.case_key])
            self.assertEqual(load.call_count, 1)
            self.assertEqual(self.ui.table.cellWidget(0, 5).text(), "待跟进")

            history[0] = row(replace(generation, handled=True), 122)
            wait_for_history(self.ui.reload)
            self.assertEqual(self.ui.followup_filter.currentText(), "生成失败待跟进")
            self.assertEqual(keys(), [])
            self.assertIn("跟进记录", self.ui.page_label.text())
            self.ui.followup_filter.setCurrentText("跟进已处理")
            self.assertEqual(keys(), [generation.case_key, handled.case_key])

            wait_for_history(lambda: self.ui.show_dashboard_history(scope))
            self.assertIsNone(self.ui.followup_filter.currentData())
            self.assertEqual(len(keys()), 4)
            self.ui.followup_filter.setCurrentText("待人工跟进")
            self.ui.reset_button.click()
            self.assertTrue(self.ui._followup_bar.isHidden())
            self.assertIsNone(self.ui.followup_filter.currentData())
            self.assertEqual(self.ui.status_filter.currentText(), "待复核")
            self.assertGreater(self.ui.table.rowCount(), 0)

    def test_confirmed_history_opens_original_only_after_current_receipt_check(self):
        from hashlib import sha256

        from ui.reply_quality_history import (
            ConfirmedReplyConversation, ReconciliationConversation, ReconciliationTarget,
        )

        key = "a" * 64
        conversation = ReconciliationConversation(
            ReconciliationTarget(key, "douyin", "shop", "buyer"), "operator", "chat", "source",
        )
        reply = "您好"
        reference = ConfirmedReplyConversation(conversation, "outgoing", sha256(reply.encode()).hexdigest())
        record = dict(key=key, platform="douyin", shop_id="shop", customer_uid="buyer", source_text="咨询",
                      reply_text=reply, sent_at=120, send_status="SENT", confirmed_conversation=reference)
        self.ui.resize(460, 600)
        self.ui.show()
        self.app.processEvents()
        horizontal = self.ui.table.horizontalScrollBar()
        horizontal.setValue(horizontal.maximum())
        self.assertGreater(horizontal.value(), 0)
        with patch("ui.reply_quality_ui._load_confirmed_reply_history", return_value=[record]):
            self.ui.status_filter.setCurrentText("已确认发送")
            for _ in range(150):
                first = self.ui.table.item(0, 0)
                if first is not None and first.data(Qt.ItemDataRole.UserRole) == key:
                    break
                QTest.qWait(20)
            else:
                self.fail("Expected the confirmed receipt to be rendered")
            self.assertEqual(horizontal.value(), 0)

        def accept(dialog):
            dialog.findChild(QPushButton, "qualityOpenConfirmedConversation").click()
            return dialog.result()

        def click_original():
            with patch.object(QDialog, "exec", new=accept):
                self.ui.table.cellWidget(0, 5).click()

        opened = QSignalSpy(self.ui.confirmed_conversation_requested)
        checked = QSignalSpy(self.ui._confirmed_conversation_ready)
        with patch("ui.reply_quality_ui._load_current_confirmed_conversation", return_value=conversation) as read:
            click_original()
            for _ in range(150):
                if checked:
                    break
                QTest.qWait(20)
            self.assertTrue(checked)
            self.app.processEvents()
            read.assert_called_once_with(reference)
        self.assertEqual(list(opened), [[conversation]])

        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def delayed_check(_reference):
            started.set()
            return conversation if release.wait(3) else None

        with patch("ui.reply_quality_ui._load_current_confirmed_conversation", side_effect=delayed_check):
            late = QSignalSpy(self.ui._confirmed_conversation_ready)
            click_original()
            self.assertTrue(started.wait(2))
            self.ui.status_filter.setCurrentText("待复核")
            release.set()
            for _ in range(150):
                if late:
                    break
                QTest.qWait(20)
            self.assertTrue(late)
            self.app.processEvents()
        self.assertEqual(list(opened), [[conversation]])

    def test_late_history_result_cannot_replace_risk_review_or_reset_search_draft(self):
        started, finish = threading.Event(), threading.Event()
        emitted = threading.Event()
        self.ui._history_ready.connect(lambda *_: emitted.set(), Qt.ConnectionType.DirectConnection)

        def delayed_history():
            started.set()
            finish.wait(3)
            return [dict(key="late", platform="douyin", shop_id="shop",
                         customer_uid="another-buyer", source_text="晚到",
                         reply_text="晚到的内容", sent_at=100, send_status='SENT')]

        with patch("ui.reply_quality_ui._load_confirmed_reply_history", side_effect=delayed_history):
            self.ui.status_filter.setCurrentText("已确认发送")
            try:
                self.assertTrue(started.wait(2))
                self.ui.buyer_edit.setText("尚未提交")
                self.ui.status_filter.setCurrentText("待复核")
            finally:
                finish.set()
            self.assertTrue(emitted.wait(3))
            self.app.processEvents()

        self.assertEqual(self.ui.table.rowCount(), 20)
        self.assertEqual(self.ui.table.item(0, 2).text(), "buyer-24")
        self.assertEqual(self.ui.buyer_edit.text(), "尚未提交")

    def test_confirmed_history_keeps_empty_platform_and_recovers_after_read_failure(self):
        rows = [dict(key=f"confirmed-{index}", platform="douyin", shop_id="shop", customer_uid="buyer",
                     source_text="", reply_text="已确认", sent_at=100, send_status="SENT") for index in range(21)]

        def observe(action):
            completed = QSignalSpy(self.ui._history_ready)
            action()
            self.assertTrue(bool(completed) or completed.wait(3000))
            self.app.processEvents()

        with patch("ui.reply_quality_ui._load_confirmed_reply_history", side_effect=[rows, OSError(), []]):
            observe(lambda: self.ui.status_filter.setCurrentText("已确认发送"))
            self.assertEqual(self.ui.table.item(0, 3).text(), "未记录买家原文")
            index = self.ui.platform_filter.findData("pinduoduo")
            self.assertGreater(index, 0)
            self.ui.platform_filter.setCurrentIndex(index)
            self.assertIn("没有符合", self.ui.page_label.text())
            self.ui.platform_filter.setCurrentIndex(0)
            self.ui.next_button.click()
            self.assertEqual(self.ui._page, 1)
            observe(self.ui.reload)
            self.assertFalse(self.ui.table.isEnabled())
            self.assertIn("读取失败", self.ui.status_note.text())
            self.assertEqual(self.ui.table.rowCount(), 1)
            def retry():
                self.ui.retry_button.click()
                self.assertEqual(self.ui._page, 1)

            observe(retry)
            self.assertTrue(self.ui.table.isEnabled())
            self.assertEqual(self.ui.table.rowCount(), 0)
            self.assertIn("暂无可关联", self.ui.status_note.text())

    def test_confirmed_review_link_rejects_other_buyers_and_changes_after_opening(self):
        review = self.records[-1]
        history = dict(review, send_status="SENT")
        with patch("ui.reply_quality_ui._load_confirmed_reply_history", return_value=[history]):
            complete = QSignalSpy(self.ui._history_ready)
            self.ui.status_filter.setCurrentText("已确认发送")
            self.assertTrue(bool(complete) or complete.wait(3000))
            self.app.processEvents()

        step = []

        def inspect_dialog(dialog):
            button = dialog.findChild(QPushButton, "qualityLinkedReview")
            step.append((dialog.windowTitle(), button is not None))
            if button is not None:
                self.records[-1] = dict(review, customer_uid="changed-account")
                button.click()
                step.append((button.isEnabled(), dialog.result()))
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, "exec", new=inspect_dialog):
            self.records[-1] = dict(review, shop_id="wrong-shop")
            self.ui.table.cellWidget(0, 5).click()
            self.records[-1] = review
            self.ui.table.cellWidget(0, 5).click()
        self.assertEqual(step, [("查看已确认回复", False), ("查看已确认回复", True),
                                (False, QDialog.DialogCode.Rejected)])

    def test_open_reconciliation_carries_exact_message_and_rejects_changed_review(self):
        from ui.reply_quality_history import ReconciliationTarget

        self.records[-1] = dict(self.records[-1], key="a" * 64)
        self.ui.reload()
        request = QSignalSpy(self.ui.reconciliation_requested)

        def click_target(dialog):
            button = dialog.findChild(QPushButton, "qualityOpenReconciliation")
            self.assertIsNotNone(button)
            button.click()
            return dialog.result()

        with patch.object(QDialog, "exec", new=click_target):
            self.ui.table.cellDoubleClicked.emit(0, 4)
        expected = ReconciliationTarget("a" * 64, "douyin", "shop", "buyer-24")
        self.assertEqual(list(request), [[expected]])

        def change_target(dialog):
            self.records[-1] = dict(self.records[-1], customer_uid="changed")
            result = click_target(dialog)
            self.assertFalse(dialog.findChild(QPushButton, "qualityOpenReconciliation").isEnabled())
            return result

        with patch.object(QDialog, "exec", new=change_target):
            self.ui.table.cellDoubleClicked.emit(0, 4)
        self.assertEqual(len(request), 1)

    def test_pending_detail_discards_original_from_replaced_store(self):
        started = threading.Event()
        finish = threading.Event()

        def slow_lookup(record):
            self.assertEqual(record["key"], "key-24")
            started.set()
            finish.wait(3)
            return "本机已发送记录", "上一来源的内容"

        def inspect_dialog(dialog):
            tabs = dialog.findChild(QTabWidget, "qualityReplyTabs")
            original_tab = tabs.widget(1)
            loaded = QSignalSpy(original_tab._result_ready)
            self.assertEqual(tabs.tabText(0), "质检回复")
            tabs.setCurrentIndex(1)
            try:
                self.assertTrue(started.wait(2))
                self.ui._store = SimpleNamespace(list_items=lambda: [])
            finally:
                finish.set()
            self.assertTrue(bool(loaded) or loaded.wait(3000))
            self.app.processEvents()
            self.assertIn("数据源已变化", original_tab._status.text())
            self.assertEqual(original_tab._reply.toPlainText(), "")
            return QDialog.DialogCode.Rejected

        with patch("ui.reply_quality_ui._read_original_reply", side_effect=slow_lookup), \
             patch.object(QDialog, "exec", new=inspect_dialog):
            self.ui.table.cellDoubleClicked.emit(0, 3)

    def test_hidden_quality_page_stops_refresh_and_reopens_with_filters(self):
        self.ui.show()
        self.assertTrue(self.ui._timer.isActive())
        self.ui.buyer_edit.setText("buyer-24")
        self.ui.search_button.click()
        self.ui.hide()
        self.assertFalse(self.ui._timer.isActive())
        self.records[-1]["reply_text"] = "Updated reply"
        self.ui.show()
        self.assertTrue(self.ui._timer.isActive())
        self.assertEqual(self.ui.buyer_edit.text(), "buyer-24")
        self.assertEqual([row["key"] for row in self.ui._filtered], ["key-24"])
        self.assertEqual(self.ui.table.item(0, 4).text(), "Updated reply")

    def test_record_time_column_does_not_claim_platform_message_time(self):
        header = self.ui.table.horizontalHeader()
        self.assertEqual(header.visualIndex(6), 3)
        self.assertEqual(self.ui.table.horizontalHeaderItem(6).text(), '记录时间')
        self.assertIn("本地记录时间", self.ui.table.horizontalHeaderItem(6).toolTip())
        first = self.ui.table.item(0, 6)
        self.assertEqual(first.toolTip(), self.ui.table.horizontalHeaderItem(6).toolTip())
        from ui.reply_quality_ui import _record_time
        for value in (None, 0, -1, True, float('nan'), float('inf')):
            self.assertEqual(_record_time(value), '未记录')

    def test_invalid_legacy_timestamps_do_not_hide_other_records(self):
        values = ('invalid', None, float('nan'), float('inf'), True)
        for record, value in zip(self.records, values):
            record['sent_at'] = value
        self.ui.reload()
        self.assertTrue(self.ui.table.isEnabled())
        self.assertEqual(len(self.ui._records), 25)
        self.assertEqual(self.ui._records[0]['sent_at'], 24)
        self.assertEqual({r['key'] for r in self.ui._records[-5:]},
                         {f'key-{i}' for i in range(5)})
        self.ui._turn_page(1)
        for row in range(5):
            self.assertEqual(self.ui.table.item(row, 6).text(), '未记录')

    def test_refresh_keeps_page_selection_and_exposes_actual_status(self):
        self.ui._turn_page(1)
        self.ui.table.selectRow(2)
        selected = self.ui.table.item(2, 0).data(Qt.ItemDataRole.UserRole)
        self.ui.reload()
        self.assertEqual(self.ui._page, 1)
        self.assertEqual(self.ui.table.item(self.ui.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), selected)
        self.assertEqual(self.ui.table.horizontalHeaderItem(2).text(), '买家')
        self.assertIn('SENT_UNVERIFIED', self.ui.table.item(2, 4).toolTip())
        self.assertIn('发送结果待核验', self.ui.table.item(2, 4).toolTip())
        self.assertIn('本地发送记录', self.ui.table.item(2, 4).toolTip())
        self.ui.search_edit.setText('buyer-0')
        self.ui.search_button.click()
        self.assertEqual(self.ui._page, 0)
        self.assertEqual(self.ui.table.rowCount(), 1)

    def test_refresh_follows_selected_record_across_page_boundary(self):
        self.ui.table.selectRow(19)
        selected = self.ui.table.item(19, 0).data(Qt.ItemDataRole.UserRole)
        self.records.append(dict(self.records[0], key="newer", sent_at=100))
        self.ui.reload()

        self.assertEqual(self.ui._page, 1)
        current = self.ui.table.item(self.ui.table.currentRow(), 0)
        self.assertEqual(current.data(Qt.ItemDataRole.UserRole), selected)

    def test_refresh_keeps_selected_record_visible_when_row_moves_within_page(self):
        self.ui.table.setCurrentCell(5, 4)
        key = self.ui.table.item(5, 0).data(Qt.ItemDataRole.UserRole)
        self.records.append(dict(self.records[0], key="newer", sent_at=100))
        with patch.object(self.ui.table, "scrollToItem", wraps=self.ui.table.scrollToItem) as scroll:
            self.ui.reload()
            self.assertEqual(self.ui.table.currentColumn(), 4)
            self.assertEqual(self.ui._page, 0)
            self.assertEqual(self.ui.table.currentRow(), 6)
            scroll.assert_called_once()
            self.assertEqual(scroll.call_args.args[0].data(Qt.ItemDataRole.UserRole), key)

    def test_refresh_does_not_follow_a_cleared_selection(self):
        self.ui.table.selectRow(19)
        self.ui.table.clearSelection()
        self.assertEqual(self.ui.table.currentRow(), 19)
        self.records.append(dict(self.records[0], key="newer", sent_at=100))
        self.ui.reload()

        self.assertEqual(self.ui._page, 0)
        self.assertFalse(self.ui.table.selectedItems())

    def test_customer_text_and_flagged_reply_tooltips_are_literal(self):
        self.records[-1].update(customer_uid='<b>买家</b>',
                                source_text='<b>买家问题</b> &amp;\n第二行',
                                reply_text='<a href="https://example.invalid">回复</a>')
        issue = {'kind_label': '<b>提示</b>', 'term': '<img src="bad">'}
        with patch('core.reply_quality_check.check_reply', return_value=[issue]), \
             patch('core.reply_quality_check.dedupe_terms', return_value=[issue]):
            self.ui.reload()
        document = QTextDocument()
        for column, expected in ((2, self.records[-1]['customer_uid']),
                                 (3, self.records[-1]['source_text'])):
            document.setHtml(self.ui.table.item(0, column).toolTip())
            self.assertEqual(document.toPlainText(), expected)
        document.setHtml(self.ui.table.item(0, 4).toolTip())
        self.assertIn(self.records[-1]['reply_text'], document.toPlainText())
        self.assertIn('质检问题：<b>提示</b>「<img src="bad">」', document.toPlainText())
        self.assertIn('SENT_UNVERIFIED', document.toPlainText())
        self.assertIn('买家 <b>买家</b>', document.toPlainText())
        description = self.ui.table.item(0, 4).data(Qt.ItemDataRole.AccessibleDescriptionRole)
        self.assertIn('发送结果待核验', description)
        self.assertIn('质检问题：<b>提示</b>「<img src="bad">」', description)

    def test_edit_quality_issue_details_use_plain_text(self):
        item = self.records[0]
        issue = {'kind_label': '<b>提示</b>', 'term': '<img src="bad">',
                 'advice': '<a href="https://example.invalid">建议</a>'}
        captured = {}
        def inspect_dialog(dialog):
            label = dialog.findChild(QLabel, 'qualityEditIssues')
            captured['format'] = label.textFormat()
            captured['text'] = label.text()
            return QDialog.DialogCode.Rejected
        with patch('core.reply_quality_check.check_reply', return_value=[issue]), \
             patch('core.reply_quality_check.dedupe_terms', return_value=[issue]), \
             patch.object(QDialog, 'exec', new=inspect_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['format'], Qt.TextFormat.PlainText)
        self.assertIn(issue['term'], captured['text'])

    def test_long_quality_details_scroll_without_hiding_editor(self):
        item = self.records[0]
        issue = {'kind_label': '提示', 'term': '示例', 'advice': '较长的质检说明' * 300}
        captured = {}
        def inspect_dialog(dialog):
            dialog.resize(560, 520)
            dialog.show()
            self.app.processEvents()
            area = dialog.findChild(QScrollArea, 'qualityEditIssuesArea')
            editor = dialog.findChild(QPlainTextEdit)
            save = next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存')
            captured['scroll_max'] = area.verticalScrollBar().maximum()
            captured['full_text'] = area.widget().text()
            captured['editor_height'] = editor.height()
            captured['save_visible'] = save.mapTo(dialog, save.rect().bottomRight()).y() < dialog.height()
            dialog.hide()
            return QDialog.DialogCode.Rejected
        with patch('core.reply_quality_check.check_reply', return_value=[issue]), \
             patch('core.reply_quality_check.dedupe_terms', return_value=[issue]), \
             patch.object(QDialog, 'exec', new=inspect_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertGreater(captured['scroll_max'], 0)
        self.assertIn(issue['advice'], captured['full_text'])
        self.assertGreaterEqual(captured['editor_height'], 50)
        self.assertTrue(captured['save_visible'])

    def test_long_shop_and_platform_names_keep_columns_usable(self):
        long_platform = '<b>' + '平台' * 100 + '</b>'
        long_shop = '<b>' + '店铺' * 100 + '</b>'
        self.records[-1].update(platform=long_platform, shop_id=long_shop)
        self.ui.resize(960, 600)
        self.ui.show()
        self.app.processEvents()
        self.ui.reload()
        self.app.processEvents()
        self.assertLessEqual(self.ui.table.columnWidth(0), 110)
        self.assertLessEqual(self.ui.table.columnWidth(1), 170)
        document = QTextDocument()
        for column, expected in ((0, long_platform), (1, long_shop)):
            document.setHtml(self.ui.table.item(0, column).toolTip())
            self.assertEqual(document.toPlainText(), expected)
        self.ui.table.setColumnWidth(1, 180)
        self.ui.reload()
        self.assertEqual(self.ui.table.columnWidth(1), 180)
        self.ui.close()

    def test_refresh_keeps_visible_row_widgets_and_scroll_when_unchanged(self):
        self.ui.resize(700, 400)
        self.ui.show()
        self.app.processEvents()
        bar = self.ui.table.verticalScrollBar()
        bar.setValue(min(5, bar.maximum()))
        self.assertGreater(bar.value(), 0)
        value = bar.value()
        cell = self.ui.table.cellWidget(5, 5)
        self.ui.reload()
        self.assertIs(self.ui.table.cellWidget(5, 5), cell)
        self.assertEqual(bar.value(), value)
        self.records[10]['reply_text'] = '更新后的回复'
        self.ui.reload()
        self.assertIsNot(self.ui.table.cellWidget(5, 5), cell)
        self.assertEqual(bar.value(), value)
        self.ui.close()

    def test_narrow_table_preserves_horizontal_position_after_rows_change(self):
        self.ui.resize(400, 620)
        self.ui.show()
        self.app.processEvents()
        bar = self.ui.table.horizontalScrollBar()
        bar.setValue(220)
        self.assertEqual(bar.value(), 220)
        self.records[-1]["reply_text"] = "Updated reply"
        self.ui.reload()
        self.app.processEvents()
        self.assertEqual(bar.value(), 220)
        self.assertEqual(self.ui.table.item(0, 4).text(), "Updated reply")
        self.ui.next_button.click()
        self.assertEqual(bar.value(), 220)

    def test_filter_change_during_table_rebuild_displays_latest_filter(self):
        self.records[-1]['reply_text'] = '需要刷新'
        invoked = []
        def filter_during_insert(*_args):
            if invoked:
                return
            invoked.append(True)
            self.ui.search_edit.setText('buyer-0')
            self.ui._search_clicked()
        self.ui.table.model().rowsInserted.connect(filter_during_insert)
        self.ui.reload()
        self.app.processEvents()
        self.assertEqual(len(invoked), 1)
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 2).text(), 'buyer-0')
        self.assertIn('共 1 条', self.ui.page_label.text())

    def test_older_refresh_result_cannot_replace_nested_newer_refresh(self):
        old = [dict(self.records[0], reply_text='旧记录')]
        new = [dict(self.records[1], reply_text='新记录')]
        calls = []
        def read():
            calls.append(True)
            if len(calls) == 1:
                self.ui.reload()
                return old
            return new
        with patch.object(self.ui._store, 'list_items', side_effect=read):
            self.ui.reload()
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 2).text(), 'buyer-1')
        self.assertIn('新记录', self.ui.table.item(0, 4).text())

    def test_older_refresh_error_cannot_disable_newer_success(self):
        new = [dict(self.records[1], reply_text='新记录')]
        calls = []
        def read():
            calls.append(True)
            if len(calls) == 1:
                self.ui.reload()
                raise RuntimeError('旧请求失败')
            return new
        with patch.object(self.ui._store, 'list_items', side_effect=read):
            self.ui.reload()
        self.assertTrue(self.ui.table.isEnabled())
        self.assertEqual(self.ui.table.item(0, 2).text(), 'buyer-1')
        self.assertNotIn('读取失败', self.ui.status_note.text())

    def test_refresh_defers_open_platform_menu_and_keeps_selection(self):
        combo = self.ui.platform_filter
        combo.setCurrentIndex(combo.findData('douyin'))
        self.records.append(dict(key='pdd', platform='pinduoduo', shop_id='shop',
                                 customer_uid='buyer', source_text='咨询', reply_text='您好',
                                 sent_at=30, send_status='SENT', status='pending'))
        with patch.object(combo, 'dropMenu', SimpleNamespace(isVisible=lambda: True)), \
             patch.object(combo, 'clear', wraps=combo.clear) as clear:
            self.ui.reload()
            clear.assert_not_called()
            self.assertEqual(combo.currentData(), 'douyin')
        self.ui.reload()
        self.assertEqual(combo.currentData(), 'douyin')
        self.assertGreater(combo.findData('pinduoduo'), 0)

    def test_refresh_clamps_page_if_records_disappear(self):
        self.ui._turn_page(1)
        self.records[:] = self.records[:3]
        self.ui.reload()
        self.assertEqual(self.ui._page, 0)
        self.assertEqual(self.ui.table.rowCount(), 3)

    def test_empty_source_reports_uncertainty_but_empty_filter_does_not(self):
        self.ui.search_edit.setText('没有匹配的买家')
        self.ui._search_clicked()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertEqual(self.ui.page_label.text(), "没有符合筛选条件的记录")
        self.assertNotIn('读取异常', self.ui.status_note.text())
        self.records.clear()
        self.ui.reload()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertIn('可能为空或读取异常', self.ui.status_note.text())
        self.assertFalse(self.ui.table.isEnabled())
        self.records.append(dict(key='new', platform='douyin', shop_id='shop',
                                 customer_uid='buyer', source_text='咨询', reply_text='您好',
                                 sent_at=30, send_status='SENT', status='pending'))
        self.ui.reload()
        self.assertNotIn('读取异常', self.ui.status_note.text())
        self.assertTrue(self.ui.table.isEnabled())

    def test_empty_source_preserves_stale_selection_but_disables_actions(self):
        self.ui.table.selectRow(2)
        key = self.ui.table.item(2, 0).data(Qt.ItemDataRole.UserRole)
        self.records.clear()
        self.ui.reload()
        self.assertFalse(self.ui.table.isEnabled())
        self.assertEqual(self.ui.table.rowCount(), 20)
        self.assertEqual(self.ui.table.item(self.ui.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), key)
        self.assertIn('保留上次显示', self.ui.status_note.text())
        self.assertIn('操作已暂停', self.ui.status_note.text())

    def test_queued_row_click_rejects_replacement_source_with_equal_record(self):
        buttons = self.ui.table.cellWidget(0, 5).findChildren(QPushButton)
        replacement = SimpleNamespace(list_items=lambda: list(self.records), mark_done=Mock())
        self.ui._store = replacement
        with patch.object(self.ui, "_edit_reply") as edit:
            for button in buttons:
                button.click()
        edit.assert_not_called()
        replacement.mark_done.assert_not_called()
        self.assertIn("质检数据源已变化", self.ui.status_note.text())

    def test_replacement_store_does_not_inherit_selection_for_an_equal_key(self):
        self.ui._turn_page(1)
        self.ui.table.selectRow(2)
        self.ui._store = SimpleNamespace(list_items=lambda: list(self.records))
        self.ui.reload()

        self.assertEqual(self.ui._page, 0)
        self.assertFalse(self.ui.table.selectedItems())

    def test_empty_replacement_store_does_not_show_previous_store_rows(self):
        self.ui._store = SimpleNamespace(list_items=lambda: [])
        self.ui.reload()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertEqual(self.ui.page_label.text(), "暂无可显示记录")
        self.assertTrue(self.ui.table.isEnabled())
        self.assertIn('可能为空或读取异常', self.ui.status_note.text())

    def test_refresh_and_status_filter_keep_unsubmitted_search_as_draft(self):
        self.ui._turn_page(1)
        self.ui.search_edit.setText('buyer-0')
        self.ui.reload()
        self.assertEqual(self.ui._page, 1)
        self.assertEqual(len(self.ui._filtered), 25)
        self.assertEqual(self.ui.search_edit.text(), 'buyer-0')
        self.ui.status_filter.setCurrentIndex(2)
        self.assertEqual(len(self.ui._filtered), 25)
        self.ui.search_button.click()
        self.assertEqual(len(self.ui._filtered), 1)
        self.ui.search_edit.setText('未提交')
        self.ui.reload()
        self.assertEqual(len(self.ui._filtered), 1)
        self.assertEqual(self.ui.search_edit.text(), '未提交')
        self.ui.reset_button.click()
        self.assertEqual(len(self.ui._filtered), 25)
        self.assertEqual(self.ui.search_edit.text(), '')
        self.ui.search_edit.setText('buyer-1')
        QTest.keyClick(self.ui.search_edit, Qt.Key.Key_Return)
        self.assertEqual(len(self.ui._filtered), 11)

    def test_periodic_reload_recovers_an_initially_unavailable_store(self):
        store = self.ui._store
        self.ui._store = None
        with patch.object(self.ui, "_try_bind_store") as bind:
            self.ui._timer.timeout.emit()
            bind.assert_called_once()
            self.assertFalse(self.ui.table.isEnabled())
            self.assertIn("自动重试", self.ui.status_note.text())
        with patch.object(self.ui, "_try_bind_store", side_effect=lambda: setattr(self.ui, "_store", store)):
            self.ui._timer.timeout.emit()
        self.assertTrue(self.ui.table.isEnabled())
        self.assertGreater(self.ui.table.rowCount(), 0)
        self.assertTrue(self.ui.retry_button.isHidden())

    def test_read_failure_preserves_page_and_disables_stale_actions_until_recovery(self):
        self.ui._turn_page(1)
        self.ui.table.selectRow(1)
        selected = self.ui.table.item(1, 0).data(Qt.ItemDataRole.UserRole)
        actions = self.ui.table.cellWidget(1, 5).findChildren(QPushButton)
        self.assertEqual({button.text() for button in actions}, {'修改', '标记已处理'})
        self.assertTrue(all(button.isEnabled() for button in actions))
        mark_done = next(button for button in actions if button.text() == '标记已处理')
        self.assertGreaterEqual(mark_done.minimumWidth(), mark_done.fontMetrics().horizontalAdvance('标记已处理') + 14)
        with patch.object(self.ui._store, 'list_items', side_effect=RuntimeError('unavailable')):
            self.ui.reload()
        self.assertEqual(self.ui._page, 1)
        self.assertEqual(self.ui.table.item(self.ui.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), selected)
        self.assertFalse(self.ui.table.isEnabled())
        self.assertTrue(all(not button.isEnabled() for button in actions))
        self.assertIn('读取失败', self.ui.status_note.text())
        self.assertFalse(self.ui.retry_button.isHidden())
        self.ui.retry_button.click()
        self.assertTrue(self.ui.retry_button.isHidden())
        self.assertTrue(self.ui.table.isEnabled())
        self.assertEqual(self.ui._page, 1)
        self.assertEqual(self.ui.table.item(self.ui.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), selected)
        restored_actions = self.ui.table.cellWidget(self.ui.table.currentRow(), 5).findChildren(QPushButton)
        self.assertEqual({button.text() for button in restored_actions}, {'修改', '标记已处理'})
        self.assertTrue(all(button.isEnabled() for button in restored_actions))

    def test_visible_quality_page_recovers_stale_rows_on_refresh_timer(self):
        self.ui.show()
        self.assertTrue(self.ui._timer.isActive())
        self.ui.table.selectRow(0)
        selected = self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole)
        with patch.object(self.ui._store, 'list_items', side_effect=RuntimeError('unavailable')):
            self.ui._timer.timeout.emit()
        self.assertFalse(self.ui.table.isEnabled())
        self.assertIn('保留上次显示', self.ui.status_note.text())
        self.assertIn('上次读取', self.ui.page_label.text())
        self.ui._timer.timeout.emit()
        self.assertTrue(self.ui.table.isEnabled())
        self.assertTrue(self.ui.retry_button.isHidden())
        self.assertNotIn('上次读取', self.ui.page_label.text())
        self.assertEqual(self.ui.table.item(self.ui.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), selected)
        self.ui.hide()
        self.assertFalse(self.ui._timer.isActive())

    def test_reload_disables_actions_when_record_keys_are_missing_or_duplicate(self):
        store = self.ui._store
        first = self.records[0]
        original_count = self.ui.table.rowCount()
        for invalid in ([first, {}], [first, dict(first)]):
            with self.subTest(invalid=invalid), patch.object(store, "list_items", return_value=invalid):
                self.ui.reload()
                self.assertFalse(self.ui.table.isEnabled())
                self.assertEqual(self.ui.table.rowCount(), original_count)
                self.assertIn("读取失败", self.ui.status_note.text())
        self.ui.reload()
        self.assertTrue(self.ui.table.isEnabled())

    def test_replacement_source_read_failure_hides_previous_records(self):
        original_store = self.ui._store
        self.assertGreater(self.ui.table.rowCount(), 0)
        replacement = Mock()
        replacement.list_items.side_effect = RuntimeError("unavailable")
        self.ui._store = replacement
        self.ui.reload()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertFalse(self.ui.table.isEnabled())
        self.assertIn("读取失败", self.ui.status_note.text())
        self.ui._store = original_store
        self.ui.reload()
        self.assertGreater(self.ui.table.rowCount(), 0)
        self.assertTrue(self.ui.table.isEnabled())

    def test_edit_keeps_draft_when_record_changes_during_dialog(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        captured = {}
        def exec_dialog(dialog):
            edit = dialog.findChild(QPlainTextEdit)
            edit.setPlainText('人工草稿')
            item['source_text'] = '更新后的问题'
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            captured['draft'] = edit.toPlainText()
            captured['warning'] = dialog.findChild(QLabel, 'qualityEditValidation').text()
            return dialog.result()
        with patch.object(QDialog, 'exec', new=exec_dialog), \
             patch.object(self.ui, '_add_reply_to_strategy') as add:
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['draft'], '人工草稿')
        self.assertIn('记录已变化', captured['warning'])
        self.ui._store.update_reply.assert_not_called()
        add.assert_not_called()

    def test_edit_keeps_draft_if_record_changes_after_accept(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        captured = {}
        def exec_dialog(dialog):
            edit = dialog.findChild(QPlainTextEdit)
            if 'first' not in captured:
                captured['first'] = True
                edit.setPlainText('需要保留的人工草稿')
                next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                item['source_text'] = '关闭弹窗时变化的消息'
                return QDialog.DialogCode.Accepted
            captured['draft'] = edit.toPlainText()
            captured['warning'] = dialog.findChild(QLabel, 'qualityEditValidation').text()
            return QDialog.DialogCode.Rejected
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['draft'], '需要保留的人工草稿')
        self.assertIn('记录已变化', captured['warning'])
        self.ui._store.update_reply.assert_not_called()

    def test_real_dialog_preserves_draft_if_record_changes_on_close(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        original_exec = QDialog.exec
        captured = {}
        def exec_dialog(dialog):
            edit = dialog.findChild(QPlainTextEdit)
            if 'opened' not in captured:
                captured['opened'] = True
                edit.setPlainText('真实弹窗中的草稿')
                dialog.finished.connect(lambda _result: item.update(source_text='关闭期间的新内容'))
                button = next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存')
                QTimer.singleShot(0, button.click)
            else:
                def inspect_and_close():
                    captured['draft'] = edit.toPlainText()
                    captured['warning'] = dialog.findChild(QLabel, 'qualityEditValidation').text()
                    available = dialog.screen().availableGeometry()
                    captured['fits_screen'] = (dialog.width() <= available.width()
                                               and dialog.height() <= available.height())
                    dialog.reject()
                QTimer.singleShot(0, inspect_and_close)
            return original_exec(dialog)
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['draft'], '真实弹窗中的草稿')
        self.assertIn('记录已变化', captured['warning'])
        self.assertTrue(captured['fits_screen'])
        self.ui._store.update_reply.assert_not_called()

    def test_edit_requires_new_confirmation_if_draft_or_knowledge_choice_changes_on_close(self):
        item = self.records[0]
        for change_reply in (True, False):
            with self.subTest(change_reply=change_reply):
                self.ui._store.update_reply = Mock(return_value=True)
                captured = {}

                def exec_dialog(dialog):
                    edit = dialog.findChild(QPlainTextEdit)
                    knowledge = dialog.findChild(QCheckBox)
                    save = next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存')
                    if 'opened' not in captured:
                        captured['opened'] = True
                        edit.setPlainText('首次确认的回复')
                        save.click()
                        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                        if change_reply:
                            edit.setPlainText('关闭时收到的新草稿')
                        else:
                            knowledge.setChecked(True)
                        return QDialog.DialogCode.Accepted
                    captured['warning'] = dialog.findChild(QLabel, 'qualityEditValidation').text()
                    self.assertEqual(edit.toPlainText(), '关闭时收到的新草稿' if change_reply else '首次确认的回复')
                    self.assertEqual(knowledge.isChecked(), not change_reply)
                    self.assertTrue(save.isEnabled())
                    return QDialog.DialogCode.Rejected

                with patch.object(QDialog, 'exec', new=exec_dialog), \
                        patch.object(self.ui, '_add_reply_to_strategy') as add:
                    self.ui._edit_reply(item['key'], item)
                self.ui._store.update_reply.assert_not_called()
                add.assert_not_called()
                self.assertIn('重新确认', captured['warning'])

    def test_edit_uses_confirmed_knowledge_choice_when_checkbox_changes_during_write(self):
        item = self.records[0]
        persist = self.ui._store.update_reply
        captured = {}

        def exec_dialog(dialog):
            captured['knowledge'] = dialog.findChild(QCheckBox)
            dialog.findChild(QPlainTextEdit).setPlainText('只用于本条质检的回复')
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            return dialog.result()

        def write(*args, **kwargs):
            captured['knowledge'].setChecked(True)
            return persist(*args, **kwargs)

        self.ui._store.update_reply = Mock(side_effect=write)
        with patch.object(QDialog, 'exec', new=exec_dialog), \
                patch.object(self.ui, '_add_reply_to_strategy', return_value='已加入策略知识库') as add:
            self.ui._edit_reply(item['key'], item)
        self.ui._store.update_reply.assert_called_once_with(item['key'], '只用于本条质检的回复', mark_done=True)
        add.assert_not_called()
        self.assertIn('修正已保存', self.ui.status_note.text())

    def test_mark_done_rechecks_the_record_displayed_on_the_row(self):
        self.ui._store.mark_done = Mock(wraps=self.ui._store.mark_done)
        cell = self.ui.table.cellWidget(0, 5)
        button = next(b for b in cell.findChildren(QPushButton) if b.text() == '标记已处理')
        self.records[-1]['source_text'] = '新问题'
        button.click()
        self.ui._store.mark_done.assert_not_called()
        self.assertIn('记录已变化', self.ui.status_note.text())
        self.ui.reload()
        cell = self.ui.table.cellWidget(0, 5)
        next(b for b in cell.findChildren(QPushButton) if b.text() == '标记已处理').click()
        self.ui._store.mark_done.assert_called_once_with(self.records[-1]['key'])

    def test_mark_done_rejects_incomplete_source_data(self):
        item = self.records[0]
        store = self.ui._store
        store.list_items = Mock(return_value=[item, {}])
        store.mark_done = Mock(return_value=True)

        self.ui._mark_done(item["key"], item)

        store.mark_done.assert_not_called()
        self.assertIn("记录已变化", self.ui.status_note.text())

    def test_mark_done_distinguishes_write_and_refresh_results(self):
        item = self.records[0]
        persist = self.ui._store.mark_done
        self.ui._store.mark_done = Mock(side_effect=RuntimeError('uncertain write'))
        self.ui._mark_done(item['key'], item)
        self.assertIn('结果待核验', self.ui.status_note.text())
        self.ui.reload()
        self.ui._store.mark_done = Mock(return_value=False)
        self.ui._mark_done(item['key'], item)
        self.assertIn('未生效', self.ui.status_note.text())
        self.ui._store.mark_done = Mock(wraps=persist)
        with patch.object(self.ui, 'reload', side_effect=RuntimeError('refresh failed')):
            self.ui._mark_done(item['key'], item)
        self.assertIn('已标记为已处理', self.ui.status_note.text())
        self.assertIn('列表刷新失败', self.ui.status_note.text())

    def test_edit_reports_success_when_record_reload_handles_a_read_error(self):
        item = self.records[0]
        persist = self.ui._store.update_reply

        def save(*args, **kwargs):
            result = persist(*args, **kwargs)
            self.ui._store.list_items = Mock(side_effect=[list(self.records), RuntimeError("unavailable")])
            return result

        def exec_dialog(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText("人工草稿")
            next(button for button in dialog.findChildren(QPushButton) if button.text() == "保存").click()
            return dialog.result()

        self.ui._store.update_reply = Mock(side_effect=save)
        with patch.object(QDialog, "exec", new=exec_dialog):
            self.ui._edit_reply(item["key"], item)

        self.assertIn("修正已保存", self.ui.status_note.text())
        self.assertIn("读取失败", self.ui.status_note.text())
        self.assertFalse(self.ui.table.isEnabled())

    def test_edit_saves_when_same_record_is_still_current(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(wraps=self.ui._store.update_reply)
        def exec_dialog(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText('人工草稿')
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            return dialog.result()
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.ui._store.update_reply.assert_called_once_with(item['key'], '人工草稿', mark_done=True)

    def test_edit_rejects_oversized_reply_without_truncating_draft(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        captured = {}
        def exec_dialog(dialog):
            edit = dialog.findChild(QPlainTextEdit)
            edit.setPlainText('衣' * 4001)
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            captured['draft'] = edit.toPlainText()
            captured['warning'] = dialog.findChild(QLabel, 'qualityEditValidation').text()
            return dialog.result()
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['draft'], '衣' * 4001)
        self.assertIn('4000', captured['warning'])
        self.ui._store.update_reply.assert_not_called()

    def test_edit_accepts_reply_at_service_limit(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(wraps=self.ui._store.update_reply)
        def exec_dialog(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText('衣' * 4000)
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            return dialog.result()
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.ui._store.update_reply.assert_called_once_with(item['key'], '衣' * 4000, mark_done=True)

    def test_edit_reports_write_and_refresh_outcomes_separately(self):
        item = self.records[0]
        captured = {}
        persist = self.ui._store.update_reply

        def exec_dialog(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText('人工草稿')
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            return dialog.result()

        self.ui._store.update_reply = Mock(side_effect=RuntimeError('synthetic write uncertainty'))

        def inspect_uncertain_write(dialog):
            if not self.ui._store.update_reply.called:
                return exec_dialog(dialog)
            save_button = next(button for button in dialog.findChildren(QPushButton)
                               if button.text() == '保存')
            captured.update(draft=dialog.findChild(QPlainTextEdit).toPlainText(),
                            warning=dialog.findChild(QLabel, 'qualityEditValidation').text(),
                            save_enabled=save_button.isEnabled())
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, 'exec', new=inspect_uncertain_write), \
             patch.object(self.ui, '_add_reply_to_strategy') as add:
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['draft'], '人工草稿')
        self.assertIn('保存结果待核验', captured['warning'])
        self.assertFalse(captured['save_enabled'])
        self.assertIn('保存结果待核验', self.ui.status_note.text())
        self.ui._store.update_reply.assert_called_once()
        add.assert_not_called()
        self.ui._store.update_reply = Mock(wraps=persist)
        with patch.object(QDialog, 'exec', new=exec_dialog), \
             patch.object(self.ui, 'reload', side_effect=RuntimeError('synthetic refresh failure')):
            self.ui._edit_reply(item['key'], item)
        self.assertIn('修正已保存', self.ui.status_note.text())
        self.assertIn('列表刷新失败', self.ui.status_note.text())

    def test_edit_dialog_shows_source_and_reply_as_literal_text(self):
        item = dict(self.records[0], source_text='<b>买家原文</b>', reply_text='<i>原回复</i>')
        captured = {}
        def exec_dialog(dialog):
            captured['source'] = dialog.findChild(QTextEdit, 'qualityEditSource').toPlainText()
            captured['reply'] = dialog.findChild(QTextEdit, 'qualityEditCurrentReply').toPlainText()
            captured['hint'] = dialog.findChild(QCheckBox).toolTip()
            return QDialog.DialogCode.Rejected
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['source'], '<b>买家原文</b>')
        self.assertEqual(captured['reply'], '<i>原回复</i>')
        self.assertIn('取决于', captured['hint'])

    def test_strategy_import_occurs_only_after_record_save_and_reports_result(self):
        item = self.records[0]
        persist = self.ui._store.update_reply

        def exec_dialog(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText('人工草稿')
            dialog.findChild(QCheckBox).setChecked(True)
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            return dialog.result()

        captured = {}

        def inspect_rejected_write(dialog):
            if not self.ui._store.update_reply.called:
                return exec_dialog(dialog)
            captured.update(draft=dialog.findChild(QPlainTextEdit).toPlainText(),
                            warning=dialog.findChild(QLabel, 'qualityEditValidation').text(),
                            checked=dialog.findChild(QCheckBox).isChecked())
            return QDialog.DialogCode.Rejected

        self.ui._store.update_reply = Mock(return_value=False)
        with patch.object(QDialog, 'exec', new=inspect_rejected_write), \
             patch.object(self.ui, '_add_reply_to_strategy') as add:
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['draft'], '人工草稿')
        self.assertIn('保存未生效', captured['warning'])
        self.assertTrue(captured['checked'])
        add.assert_not_called()
        self.ui._store.update_reply = Mock(wraps=persist)
        with patch.object(QDialog, 'exec', new=exec_dialog), \
             patch.object(self.ui, '_add_reply_to_strategy', return_value='未加入知识库：店铺映射无法确认') as add:
            self.ui._edit_reply(item['key'], item)
        add.assert_called_once()
        self.assertIn('未加入知识库', self.ui.status_note.text())
        self.assertIn('修正已保存', self.ui.status_note.text())

    def test_correction_ack_without_persisted_result_keeps_draft_and_skips_knowledge(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        retry_state = {}

        def exec_dialog(dialog):
            edit = dialog.findChild(QPlainTextEdit)
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == "保存")
            if self.ui._store.update_reply.called:
                retry_state.update(draft=edit.toPlainText(), enabled=button.isEnabled(),
                                   warning=dialog.findChild(QLabel, "qualityEditValidation").text())
                return QDialog.DialogCode.Rejected
            edit.setPlainText("待保存稿")
            dialog.findChild(QCheckBox).setChecked(True)
            button.click()
            return dialog.result()

        with patch.object(QDialog, "exec", new=exec_dialog), \
             patch.object(self.ui, "_add_reply_to_strategy", return_value="已加入策略知识库") as add:
            self.ui._edit_reply(item["key"], item)
        self.ui._store.update_reply.assert_called_once()
        add.assert_not_called()
        self.assertEqual(retry_state["draft"], "待保存稿")
        self.assertFalse(retry_state["enabled"])
        self.assertIn("待核验", retry_state["warning"])

    def test_mark_done_does_not_announce_success_without_persisted_state(self):
        item = self.records[0]
        self.ui._store.mark_done = Mock(return_value=True)
        self.ui._mark_done(item["key"], item)
        self.assertIn("待核验", self.ui.status_note.text())
        self.assertNotIn("已标记为已处理", self.ui.status_note.text())

    def test_unverified_mark_pauses_only_that_row_until_a_fresh_read(self):
        ui = self.ui
        store = ui._store
        item = self.records[-1]
        store.mark_done = Mock(return_value=True)

        def buttons(row):
            return {button.text(): button for button in ui.table.cellWidget(row, 5).findChildren(QPushButton)}

        ui.resize(460, 565)
        ui.show()
        ui._timer.stop()
        self.app.processEvents()
        ui.table.selectRow(0)
        buttons(0)['标记已处理'].click()
        self.app.processEvents()
        self.assertIn('结果待核验', ui.status_note.text())
        self.assertFalse(ui.retry_button.isHidden())
        pending_button = buttons(0)['标记待核验']
        self.assertFalse(pending_button.isEnabled())
        self.assertTrue(pending_button.parentWidget().rect().contains(pending_button.geometry()))
        self.assertFalse(buttons(0)['修改'].isEnabled())
        self.assertTrue(buttons(1)['标记已处理'].isEnabled())
        self.assertTrue(buttons(1)['修改'].isEnabled())
        self.assertEqual(ui.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), item['key'])

        ui._mark_done(item['key'], item)
        store.mark_done.assert_called_once_with(item['key'])
        with patch.object(QDialog, 'exec') as edit_dialog:
            ui._edit_reply(item['key'], item)
        edit_dialog.assert_not_called()
        with patch.object(store, 'list_items', return_value=[]):
            ui.retry_button.click()
            self.assertFalse(ui.table.isEnabled())
            self.assertFalse(buttons(0)['标记待核验'].isEnabled())

        ui.retry_button.click()
        self.assertTrue(buttons(0)['标记已处理'].isEnabled())
        self.assertTrue(buttons(0)['修改'].isEnabled())
        self.assertIn('已重新读取', ui.status_note.text())
        self.assertEqual(ui.table.selectedItems()[0].data(Qt.ItemDataRole.UserRole), item['key'])
        store.mark_done.assert_called_once_with(item['key'])

    def test_case_creation_ack_requires_matching_shop_and_content_on_readback(self):
        from core.di_container import container
        scope = dict(platform="douyin", shop_id="123", internal_id=8)
        item = dict(platform="douyin", shop_id="123", source_text="什么时候发货？")
        service = Mock()
        service.add_customer_service.return_value = SimpleNamespace(id=77)
        for persisted in (None, SimpleNamespace(id=77, shop_id=9, title=item["source_text"],
                                                 content="以订单为准。", enabled=True)):
            with self.subTest(persisted=persisted), patch.object(container, "get", return_value=service), \
                 patch("core.reception_reply_engine.list_shared_knowledge_sources", return_value=[scope]):
                service.get_customer_service_by_id.reset_mock()
                service.get_customer_service_by_id.return_value = persisted
                result = self.ui._add_reply_to_strategy(item, "以订单为准。")
                service.get_customer_service_by_id.assert_called_once_with(77)
                self.assertIn("结果待核验", result)

    def test_strategy_service_is_obtained_from_container(self):
        from core.di_container import container
        from database.knowledge_service import KnowledgeService
        service = Mock()
        case = SimpleNamespace(id=17, shop_id=8, title='咨询', content='人工回复', enabled=True)
        service.add_customer_service.return_value = case
        service.get_customer_service_by_id.return_value = case
        sources = [{'platform': 'douyin', 'shop_id': '123', 'internal_id': 8}]
        with patch.object(container, 'get', return_value=service) as get, \
             patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=sources):
            result = self.ui._add_reply_to_strategy(
                {'platform': 'douyin', 'shop_id': '123', 'source_text': '咨询'}, '人工回复')
        get.assert_called_once_with(KnowledgeService)
        service.add_customer_service.assert_called_once_with(
            shop_id=8, title='咨询', content='人工回复')
        service.get_customer_service_by_id.assert_called_once_with(17)
        self.assertEqual(result, '已加入策略知识库')

    def test_strategy_write_exception_or_unconfirmed_return_is_not_reported_as_absent(self):
        from core.di_container import container
        sources = [{'platform': 'douyin', 'shop_id': '123', 'internal_id': 8}]
        item = {'platform': 'douyin', 'shop_id': '123', 'source_text': '咨询'}
        for outcome in (None, RuntimeError('synthetic failure after commit')):
            service = Mock()
            if isinstance(outcome, Exception):
                service.add_customer_service.side_effect = outcome
            else:
                service.add_customer_service.return_value = outcome
            with self.subTest(outcome=outcome), patch.object(container, 'get', return_value=service), \
                 patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=sources):
                result = self.ui._add_reply_to_strategy(item, '人工回复')
            self.assertIn('结果待核验', result)
            self.assertIn('先检查知识库', result)
            self.assertNotIn('未加入', result)
            service.add_customer_service.assert_called_once()

    def test_ambiguous_or_other_platform_never_writes_strategy(self):
        from core.di_container import container
        source = {'platform': 'douyin', 'shop_id': '123', 'internal_id': 8}
        for sources in ([source, dict(source, internal_id=9)],
                        [dict(source, platform='pinduoduo')], []):
            with self.subTest(sources=sources), \
                 patch.object(container, 'get') as get, \
                 patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=sources):
                result = self.ui._add_reply_to_strategy(
                    {'platform': 'douyin', 'shop_id': '123', 'source_text': '咨询'}, '人工回复')
                self.assertIn('未加入知识库', result)
                get.assert_not_called()

    def test_shop_names_are_scoped_by_platform_and_ambiguous_names_fall_back(self):
        class Registry:
            def list_sessions(inner):
                return [dict(platform='douyin', shop_id='shop', display_name='抖音店'),
                        dict(platform='pinduoduo', shop_id='shop', display_name='拼多多店')]
        self.ui._registry = Registry()
        self.ui.reload()
        self.assertEqual(self.ui.table.item(0, 1).text(), '抖音店')
        self.assertEqual(self.ui._shop_name('pinduoduo', 'shop'), '拼多多店')
        with patch.object(self.ui._registry, 'list_sessions', return_value=[
            dict(platform='douyin', shop_id='shop', display_name='店 A'),
            dict(platform='douyin', shop_id='shop', display_name='店 B')]):
            self.ui.reload()
        self.assertEqual(self.ui.table.item(0, 1).text(), 'shop')

    def test_shop_name_cache_recovers_without_crossing_registry_boundary(self):
        first = Mock()
        first.list_sessions.return_value = [
            dict(platform="douyin", shop_id="shop", display_name="原店名")
        ]
        self.ui._registry = first
        self.ui.reload()
        self.ui.shop_filter.setCurrentIndex(self.ui.shop_filter.findData(("douyin", "shop")))

        first.list_sessions.side_effect = RuntimeError("unavailable")
        self.ui.reload()
        self.assertEqual(self.ui.table.item(0, 1).text(), "原店名")

        replacement = Mock()
        replacement.list_sessions.side_effect = RuntimeError("unavailable")
        self.ui._registry = replacement
        self.ui.reload()
        self.assertEqual(self.ui.table.item(0, 1).text(), "shop")

        replacement.list_sessions.side_effect = None
        replacement.list_sessions.return_value = [
            dict(platform="douyin", shop_id="shop", display_name="新店名")
        ]
        self.ui.reload()
        self.assertEqual(self.ui.table.item(0, 1).text(), "新店名")
        self.assertEqual(self.ui.shop_filter.currentData(), ("douyin", "shop"))

    def test_narrow_table_prioritizes_buyer_question_and_reply(self):
        self.ui.resize(400, 620)
        self.ui.show()
        self.app.processEvents()
        header = self.ui.table.horizontalHeader()
        self.assertEqual([header.logicalIndex(i) for i in range(3)], [3, 4, 5])
        self.assertLessEqual(
            header.sectionViewportPosition(4) + header.sectionSize(4),
            self.ui.table.viewport().width(),
        )
        self.ui.resize(720, 620)
        self.app.processEvents()
        self.assertEqual([header.logicalIndex(i) for i in range(3)], [3, 4, 5])
        self.assertLessEqual(
            header.sectionViewportPosition(5) + header.sectionSize(5),
            self.ui.table.viewport().width(),
        )
        self.ui.resize(1024, 620)
        self.app.processEvents()
        self.assertEqual([header.logicalIndex(i) for i in range(7)], [0, 1, 2, 6, 3, 4, 5])

    def test_filter_controls_fit_a_narrow_workspace(self):
        self.ui.resize(1600, 600)
        self.ui.show()
        self.app.processEvents()
        self.assertFalse(self.ui._filter_compact)
        self.ui.search_edit.setText('未提交搜索')
        self.ui.resize(640, 600)
        self.app.processEvents()
        self.assertLessEqual(self.ui.width(), 640)
        self.assertTrue(self.ui._filter_compact)
        self.assertEqual(self.ui.search_edit.text(), '未提交搜索')
        self.assertLessEqual(self.ui.minimumSizeHint().width(), 640)
        self.ui.resize(540, 600)
        self.app.processEvents()
        self.assertEqual(self.ui.width(), 540)
        self.assertEqual(self.ui._filter_layout_mode, 'compact')
        for field, label in ((self.ui.platform_filter, self.ui._shop_label),
                             (self.ui.shop_filter, self.ui._status_label)):
            self.assertLess(field.geometry().right(), label.geometry().left())
        bar = self.ui.findChild(QFrame, 'qualityFilterBar')
        for control in (self.ui.platform_filter, self.ui.shop_filter, self.ui.status_filter, self.ui.buyer_edit, self.ui.search_edit,
                        self.ui.search_button, self.ui.reset_button):
            pos = control.mapTo(bar, control.rect().topLeft())
            self.assertTrue(bar.rect().contains(pos))
            self.assertTrue(bar.rect().contains(pos + control.rect().bottomRight()))
        self.ui.resize(400, 800)
        self.app.processEvents()
        self.assertEqual(self.ui.width(), 400)
        self.assertEqual(self.ui._filter_layout_mode, 'narrow')
        self.assertEqual(self.ui.search_edit.text(), '未提交搜索')
        self.assertEqual(self.ui.search_button.y(), self.ui.reset_button.y())
        self.assertLessEqual(self.ui.reset_button.width(), self.ui.reset_button.sizeHint().width())
        self.assertLess(self.ui.search_button.geometry().right(), self.ui.reset_button.x())
        narrow_controls = (self.ui.platform_filter, self.ui.shop_filter, self.ui.status_filter,
                           self.ui.buyer_edit, self.ui.search_edit, self.ui.search_button, self.ui.reset_button)
        for control in narrow_controls:
            pos = control.mapTo(bar, control.rect().topLeft())
            self.assertTrue(bar.rect().contains(pos + control.rect().bottomRight()))
            self.assertGreater(control.width(), 0)
        for index, first in enumerate(narrow_controls):
            for second in narrow_controls[index + 1:]:
                self.assertFalse(first.geometry().intersects(second.geometry()),
                                 f'{first.objectName()} {first.geometry()} overlaps {second.objectName()} {second.geometry()}')
        for control in (self.ui.prev_button, self.ui.page_label, self.ui.next_button):
            self.assertTrue(self.ui.rect().contains(control.geometry()))
        self.ui.resize(1600, 600)
        self.app.processEvents()
        self.assertFalse(self.ui._filter_compact)
        self.assertEqual(self.ui.search_edit.text(), '未提交搜索')

    def test_filter_reflow_preserves_selection_and_does_not_reload(self):
        self.ui.show()
        self.ui.buyer_edit.setText('buyer-draft')
        self.ui.search_edit.setText('keyword-draft')
        self.ui.status_filter.setCurrentText('已处理')
        before = (self.ui.platform_filter.currentData(), self.ui.shop_filter.currentData(),
                  self.ui.status_filter.currentText(), self.ui.buyer_edit.text(), self.ui.search_edit.text())
        with patch.object(self.ui, 'reload', wraps=self.ui.reload) as reload_mock:
            for width in (1600, 640, 400, 640, 1600):
                self.ui.resize(width, 800)
                self.app.processEvents()
            reload_mock.assert_not_called()
        after = (self.ui.platform_filter.currentData(), self.ui.shop_filter.currentData(),
                 self.ui.status_filter.currentText(), self.ui.buyer_edit.text(), self.ui.search_edit.text())
        self.assertEqual(after, before)

    def test_buyer_and_keyword_filters_combine_only_after_submission(self):
        self.ui.buyer_edit.setText('BUYER-1')
        self.ui.search_edit.setText('咨询')
        self.ui.reload()
        self.assertEqual(len(self.ui._filtered), 25)
        QTest.keyClick(self.ui.buyer_edit, Qt.Key.Key_Return)
        self.assertEqual(len(self.ui._filtered), 11)
        self.ui.search_edit.setText('无关文本')
        self.ui.reload()
        self.assertEqual(len(self.ui._filtered), 11)
        self.ui.reset_button.click()
        self.assertEqual(self.ui.buyer_edit.text(), '')
        self.assertEqual(len(self.ui._filtered), 25)

    def test_buyer_nickname_and_legacy_identifier_remain_searchable(self):
        self.records[-1]["buyer_nickname"] = "尺码咨询"
        self.ui.reload()
        for query in ("码咨询", "buyer-24"):
            self.ui.buyer_edit.setText(query)
            self.ui.search_button.click()
            self.assertEqual([row["key"] for row in self.ui._filtered], ["key-24"])
            self.assertEqual(self.ui.table.item(0, 2).text(), "尺码咨询")
        self.ui.buyer_edit.setText("buyer-23")
        self.ui.search_button.click()
        self.assertEqual(self.ui.table.item(0, 2).text(), "buyer-23")

    def test_nickname_search_keeps_distinct_buyers_and_honors_shop_scope(self):
        self.records[-2]["buyer_nickname"] = "同名买家"
        self.records[-1]["buyer_nickname"] = "同名买家"
        self.records.append(dict(self.records[-1], key="other-shop", shop_id="other"))
        self.ui.reload()
        self.ui.buyer_edit.setText("同名买家")
        self.ui.search_button.click()
        self.assertCountEqual(
            [row["key"] for row in self.ui._filtered],
            ["key-23", "key-24", "other-shop"],
        )
        for shop_id, expected in (("shop", ["key-23", "key-24"]), ("other", ["other-shop"])):
            index = self.ui.shop_filter.findData(("douyin", shop_id))
            self.assertGreater(index, 0)
            self.ui.shop_filter.setCurrentIndex(index)
            self.assertCountEqual([row["key"] for row in self.ui._filtered], expected)
        self.ui.reset_button.click()
        self.assertEqual(len(self.ui._filtered), 26)

    def test_conversation_search_matches_a_phrase_within_one_field(self):
        self.records[-1].update(source_text='询问 尺码', reply_text='查看 尺码表',
                                status='done', edited_reply=True)
        self.ui.status_filter.setCurrentText('全部')
        self.assertIn('含人工修正', self.ui.search_edit.accessibleDescription())
        self.ui.reload()
        for query in ('询问 尺码', '查看 尺码表'):
            self.ui.search_edit.setText(query)
            self.ui.search_button.click()
            self.assertEqual([row['key'] for row in self.ui._filtered], ['key-24'])
        self.ui.search_edit.setText('尺码 查看')
        self.ui.search_button.click()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.ui.reset_button.click()
        self.assertEqual(len(self.ui._filtered), 24)
        self.assertEqual(self.ui.status_filter.currentText(), "待复核")
        self.assertEqual(self.ui._page, 0)

    def test_shop_filter_distinguishes_platforms_and_keeps_selection_during_refresh(self):
        self.records.append(dict(key='pdd', platform='pinduoduo', shop_id='shop',
                                 customer_uid='pdd-buyer', source_text='咨询', reply_text='您好',
                                 sent_at=30, send_status='SENT', status='pending'))
        self.ui.reload()
        index = self.ui.shop_filter.findData(('pinduoduo', 'shop'))
        self.assertGreater(index, 0)
        self.ui.shop_filter.setCurrentIndex(index)
        self.assertEqual([row['key'] for row in self.ui._filtered], ['pdd'])
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('douyin'))
        self.assertIsNone(self.ui.shop_filter.currentData())
        self.assertEqual(len(self.ui._filtered), 25)
        self.ui.platform_filter.setCurrentIndex(0)
        self.ui.shop_filter.setCurrentIndex(self.ui.shop_filter.findData(('pinduoduo', 'shop')))
        self.records.pop()
        self.ui.reload()
        self.assertEqual(self.ui.shop_filter.currentData(), ('pinduoduo', 'shop'))
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.ui.reset_button.click()
        self.assertIsNone(self.ui.shop_filter.currentData())
        self.assertEqual(len(self.ui._filtered), 25)

    def test_shop_filter_distinguishes_same_named_shops_on_one_platform(self):
        self.records.append(dict(self.records[0], key="other-record", shop_id="other"))
        with patch.object(self.ui, "_shop_name", return_value="同名店铺"):
            self.ui.reload()
        combo = self.ui.shop_filter
        first = combo.findData(("douyin", "shop"))
        second = combo.findData(("douyin", "other"))
        self.assertGreater(first, 0)
        self.assertGreater(second, 0)
        self.assertNotEqual(combo.itemText(first), combo.itemText(second))
        combo.setCurrentIndex(second)
        self.assertEqual([row["key"] for row in self.ui._filtered], ["other-record"])

    def test_platform_change_defers_open_shop_menu_reset_without_losing_intent(self):
        self.records.append(dict(key='pdd', platform='pinduoduo', shop_id='shop',
                                 customer_uid='buyer', source_text='咨询', reply_text='您好',
                                 sent_at=30, send_status='SENT', status='pending'))
        self.ui.reload()
        self.ui.shop_filter.setCurrentIndex(self.ui.shop_filter.findData(('pinduoduo', 'shop')))
        with patch.object(self.ui.shop_filter, 'dropMenu', SimpleNamespace(isVisible=lambda: True)):
            self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('douyin'))
            self.assertTrue(self.ui._pending_shop_reset)
        self.ui.reload()
        self.assertIsNone(self.ui.shop_filter.currentData())
        self.assertFalse(self.ui._pending_shop_reset)


class ReplyQualityOriginalRecordTests(lookup_fixture.LookupHarness):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        super().setUp()
        from core.reception_auto_reply import _message_key
        snapshot = self.snapshot()
        self.record = {
            "key": _message_key(snapshot), "platform": snapshot.platform,
            "shop_id": snapshot.shop_id, "customer_uid": snapshot.customer_uid,
            "send_status": "SENT", "source_text": "多久发货？", "reply_text": "48小时内发货",
        }
        self.seed_send(message_key=self.record["key"], reply=self.record["reply_text"])
        self.database = SimpleNamespace(get_session=self.session_factory)

    def test_confirmed_detail_opens_matching_review_and_persists_correction_and_case(self):
        from core.di_container import container
        from core.reception_reply_engine import list_shared_knowledge_sources
        from core.reception_risk_review import RiskReviewStore
        from database.knowledge_service import KnowledgeService
        from database.models import Channel, Shop

        store = RiskReviewStore(Path(self.folder.name) / "reviews.json")
        self.assertTrue(store.append(self.record))
        with self.session_factory() as session:
            shop = Shop(channel=Channel(channel_name=self.record["platform"]),
                        shop_id=self.record["shop_id"], shop_name="虚构店铺")
            session.add(shop)
            session.flush()
            shop_id = shop.id
            session.commit()
        knowledge = object.__new__(KnowledgeService)
        knowledge.get_session = self.session_factory
        confirmed = dict(self.record, sent_at=10000)
        with patch.object(ReplyQualityUI, "_try_bind_store", lambda ui: setattr(ui, "_store", store)), \
             patch.object(ReplyQualityUI, "_try_bind_registry", lambda ui: None), \
             patch("ui.reply_quality_ui._load_confirmed_reply_history", return_value=[confirmed]):
            ui = ReplyQualityUI()
            self.addCleanup(ui.deleteLater)
            signal = QSignalSpy(ui._history_ready)
            ui.status_filter.setCurrentText("已确认发送")
            self.assertTrue(bool(signal) or signal.wait(3000))
            self.app.processEvents()
        ui._timer.stop()
        reviewed_text = "以订单 12345678901 页显示的发货时间为准。"
        opened = []

        def exercise(dialog):
            opened.append(dialog.windowTitle())
            if dialog.windowTitle() == "查看已确认回复":
                button = dialog.findChild(QPushButton, "qualityLinkedReview")
                if button is None:
                    return QDialog.DialogCode.Rejected
                button.click()
            else:
                editor = dialog.findChild(QPlainTextEdit)
                self.assertIsNotNone(editor)
                editor.setPlainText(reviewed_text)
                dialog.findChild(QCheckBox).setChecked(True)
                next(button for button in dialog.findChildren(QPushButton) if button.text() == "保存").click()
            return dialog.result()

        def known_sources():
            return list_shared_knowledge_sources(session_factory=self.session_factory)

        ledger_before = self.ledger.read_bytes()
        with patch.object(container, "get", return_value=knowledge) as get, \
             patch("core.reception_reply_engine.list_shared_knowledge_sources", side_effect=known_sources), \
             patch.object(QDialog, "exec", new=exercise):
            ui.table.cellWidget(0, 5).click()
        self.assertEqual(opened, ["查看已确认回复", "修改回复内容"])
        get.assert_called_once_with(KnowledgeService)
        persisted = store.list_items()[0]
        self.assertEqual((persisted["reply_text"], persisted["status"], persisted["send_status"]),
                         (reviewed_text, "done", "SENT"))
        case, = knowledge.list_customer_service_by_shop(shop_id)
        self.assertEqual(case.title, self.record["source_text"])
        self.assertEqual(case.content, "以订单 【单号已隐去】 页显示的发货时间为准。")
        self.assertEqual(ui.table.item(0, 4).text(), self.record["reply_text"])
        self.assertEqual(self.ledger.read_bytes(), ledger_before)
        self.assertIn("修正已保存", ui.status_note.text())
        self.assertIn("已加入策略知识库", ui.status_note.text())

    def test_processed_details_show_original_after_correction_using_actual_ledger(self):
        from core.reception_risk_review import RiskReviewStore

        store = RiskReviewStore(Path(self.folder.name) / "reviews.json")
        self.assertTrue(store.append(self.record))
        self.assertTrue(store.update_reply(self.record["key"], "以订单页显示的发货时间为准。", mark_done=True))
        with patch.object(ReplyQualityUI, "_try_bind_store", lambda ui: setattr(ui, "_store", store)), \
             patch.object(ReplyQualityUI, "_try_bind_registry", lambda ui: None):
            ui = ReplyQualityUI()
        self.addCleanup(ui.deleteLater)
        ui._timer.stop()
        ui.status_filter.setCurrentText("已处理")

        def inspect_dialog(dialog):
            tabs = dialog.findChild(QTabWidget, "qualityReplyTabs")
            original_tab = tabs.widget(1)
            loaded = QSignalSpy(original_tab._result_ready)
            manager_get.assert_not_called()
            self.assertEqual(tabs.tabText(0), "人工修正")
            current = dialog.findChild(QTextEdit, "qualityEditCurrentReply")
            self.assertEqual(current.toPlainText(), "以订单页显示的发货时间为准。")
            tabs.setCurrentIndex(1)
            self.assertTrue(bool(loaded) or loaded.wait(4000))
            self.app.processEvents()
            self.assertTrue(original_tab._reply.isReadOnly())
            self.assertIn("本机已发送记录", original_tab._status.text())
            self.assertEqual(original_tab._reply.toPlainText(), "48小时内发货")
            tabs.setCurrentIndex(0)
            self.assertEqual(current.toPlainText(), "以订单页显示的发货时间为准。")
            return QDialog.DialogCode.Rejected

        with patch("core.di_container.container.get", return_value=self.database) as manager_get, \
             patch("core.reception_auto_reply.DEFAULT_LEDGER_PATH", self.ledger), \
             patch.object(QDialog, "exec", new=inspect_dialog):
            ui.table.cellWidget(0, 5).click()
        manager_get.assert_called_once()
        self.assertTrue(store.list_items()[0]["edited_reply"])
        self.assertEqual(store.list_items()[0]["reply_text"], "以订单页显示的发货时间为准。")

    def test_original_lookup_requires_sent_ledger_and_matching_source(self):
        with patch("core.di_container.container.get", return_value=self.database) as manager_get, \
             patch("core.reception_auto_reply.DEFAULT_LEDGER_PATH", self.ledger):
            self.assertEqual(_read_original_reply(dict(self.record, key="legacy-key"))[1], "")
            manager_get.assert_not_called()
            for field in ("shop_id", "customer_uid"):
                with self.subTest(field=field):
                    note, original = _read_original_reply(dict(self.record, **{field: "other"}))
                    self.assertIn("归属待核验", note)
                    self.assertEqual(original, "")
            note, original = _read_original_reply(dict(self.record, key="f" * 64))
            self.assertIn("暂无可关联", note)
            self.assertEqual(original, "")
            for status, label in (("SENT_UNVERIFIED", "发送结果待核验"), ("ANSWER_PRESENT", "来源待核验")):
                with self.subTest(status=status):
                    with closing(sqlite3.connect(self.ledger)) as connection, connection:
                        connection.execute("UPDATE reception_messages SET status=?", (status,))
                    note, original = _read_original_reply(self.record)
                    self.assertIn(label, note)
                    self.assertEqual(original, "")
                    note, original = _read_original_reply(dict(self.record, key="f" * 64, send_status=status))
                    self.assertIn(label, note)
                    self.assertEqual(original, "")

