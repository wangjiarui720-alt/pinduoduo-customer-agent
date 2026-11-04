"""人工队列刷新与真实 Qt 控件交互，使用隔离数据，不发送消息。"""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QDialog, QFrame, QLabel, QPushButton, QTableWidget, QTextEdit
from sqlalchemy import create_engine

from core.manual_review import list_pending_reviews, pending_count
from ui.auto_reply.ui import AutoReplyUI


class ManualReviewReadFailureTests(unittest.TestCase):
    def test_strict_reads_raise_instead_of_returning_empty_queue(self):
        engine = create_engine("sqlite:///:memory:")  # Deliberately missing tables.
        self.addCleanup(engine.dispose)
        with patch("database.db_manager.db_manager", SimpleNamespace(engine=engine)):
            with self.assertRaisesRegex(RuntimeError, "人工复核数量读取失败"):
                pending_count(strict=True)
            with self.assertRaisesRegex(RuntimeError, "人工复核列表读取失败"):
                list_pending_reviews(strict=True)
            # Preserve the legacy best-effort API for non-UI callers.
            self.assertEqual(pending_count(), 0)
            self.assertEqual(list_pending_reviews(), [])


class ManualReviewRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        # Build real widgets without starting account/network/background timers.
        self.ui = AutoReplyUI.__new__(AutoReplyUI)
        QFrame.__init__(self.ui)
        self.ui.logger = Mock()
        self.ui.accounts_data = []
        self.ui._last_review_count = 0
        self.ui._review_alert_enabled = False
        self.ui._last_review_alert_at = 0.0
        self.ui._refresh_reference_panels = Mock()
        self.ui._refresh_shop_stats = Mock()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()

    def test_stats_refresh_updates_button_card_and_badge_together(self):
        header = self.ui.createHeaderWidget()
        header.setParent(self.ui)
        overview = self.ui.createOverviewWidget()
        overview.setParent(self.ui)
        snapshots = [{"high_risk": n, "pending": 0} for n in (2, None, 0)]
        with patch("database.inbox_service.message_inbox_service.dashboard_snapshot", side_effect=snapshots), \
             patch.object(self.ui, "_manual_review_count_snapshot", side_effect=AssertionError("second read")), \
             patch("ui.auto_reply.ui.auto_reply_manager.get_running_count", return_value=0), \
             patch("ui.auto_reply.ui.InfoBar.warning") as warning:
            self.ui.updateStats()
            self.assertEqual(self.ui.review_btn.text(), "人工队列 2")
            self.assertEqual(self.ui.metric_risk.metric_value.text(), "2")
            self.assertEqual(self.ui.metric_risk.metric_badge.text(), "需人工")

            self.ui.updateStats()
            self.assertEqual(self.ui.review_btn.text(), "人工队列 —")
            self.assertEqual(self.ui.metric_risk.metric_value.text(), "—")
            self.assertEqual(self.ui.metric_risk.metric_badge.text(), "数据不可用")
            self.assertEqual(self.ui._last_review_count, 2)

            self.ui.updateStats()
            self.assertEqual(self.ui.review_btn.text(), "人工队列")
            self.assertEqual(self.ui.metric_risk.metric_value.text(), "0")
            self.assertEqual(self.ui.metric_risk.metric_badge.text(), "正常")
            self.assertEqual(self.ui._last_review_count, 0)
            warning.assert_not_called()

    def test_queue_button_opens_review_even_when_cached_count_is_zero(self):
        with patch.object(self.ui, "_open_manual_review_dialog") as open_review, \
             patch.object(self.ui, "_goto_customer_workspace") as goto_workspace:
            header = self.ui.createHeaderWidget()
            header.setParent(self.ui)
            self.ui.review_btn.click()
            open_review.assert_called_once()
            goto_workspace.assert_not_called()

    def test_empty_review_dialog_has_explanation_and_disabled_actions(self):
        observed = []

        def inspect(dialog):
            observed.append(dialog.findChild(QTableWidget).rowCount())
            hint = dialog.findChild(QLabel, "review-hint")
            self.assertIn("没有待人工复核记录", hint.text())
            buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
            self.assertFalse(buttons["保存为案例"].isEnabled())
            self.assertFalse(buttons["保存并回复买家"].isEnabled())
            self.assertTrue(buttons["关闭"].isEnabled())
            self.assertFalse(any(edit.isEnabled() and not edit.isReadOnly()
                                 for edit in dialog.findChildren(QTextEdit)))
            return 0

        with patch("core.manual_review.list_pending_reviews", return_value=[]) as read, \
             patch.object(QDialog, "exec", inspect), \
             patch("ui.auto_reply.ui.QMessageBox.warning") as warning:
            self.ui._open_manual_review_dialog()
            read.assert_called_once_with(limit=100, strict=True)
            warning.assert_not_called()
        self.assertEqual(observed, [0])

    def test_list_read_failure_shows_error_without_empty_dialog(self):
        with patch("core.manual_review.list_pending_reviews", side_effect=RuntimeError("人工复核列表读取失败")), \
             patch.object(QDialog, "exec") as show_dialog, \
             patch("ui.auto_reply.ui.QMessageBox.warning") as warning:
            self.ui._open_manual_review_dialog()
            show_dialog.assert_not_called()
            warning.assert_called_once()
            self.assertIn("人工复核列表读取失败", warning.call_args.args[2])

    def test_skip_removes_selected_row_and_keeps_remaining_actions_on_correct_record(self):
        rows = [
            {"id": 101 + i, "shop_key": "shop-a", "buyer_uid": f"buyer-{i}", "question": f"问题 {i}"}
            for i in range(3)
        ]
        observed = []

        def inspect(dialog):
            table = dialog.findChild(QTableWidget)
            editor = next(edit for edit in dialog.findChildren(QTextEdit) if not edit.isReadOnly())
            context = next(edit for edit in dialog.findChildren(QTextEdit) if edit.isReadOnly())
            buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
            table.selectRow(1)
            editor.setPlainText("尚未发送给第二位买家的回复")
            buttons["暂不处理"].click()
            dismiss.assert_called_once_with(102)
            self.assertEqual(table.rowCount(), 2)
            self.assertEqual(table.item(1, 2).text(), "buyer-2")
            self.assertEqual(table.currentRow(), 1)
            self.assertEqual(editor.toPlainText(), "")
            self.assertNotIn("第二位买家", context.toPlainText())
            accepted.assert_not_called()
            rejected.assert_not_called()
            refresh.assert_called_once()
            editor.setPlainText("给下一位买家的回复")
            buttons["保存为案例"].click()
            resolve.assert_called_once_with(103, "给下一位买家的回复")
            send.assert_not_called()
            observed.append(True)
            return 0

        with patch("core.manual_review.list_pending_reviews", return_value=rows), \
             patch("core.manual_review.dismiss_review", return_value=True) as dismiss, \
             patch("core.manual_review.resolve_review", return_value=True) as resolve, \
             patch("core.manual_review.send_human_reply") as send, \
             patch("database.chat_record_service.ChatRecordService") as history, \
             patch.object(self.ui, "_refresh_manual_review_badge") as refresh, \
             patch.object(QDialog, "exec", inspect), \
             patch.object(QDialog, "accept") as accepted, \
             patch.object(QDialog, "reject") as rejected, \
             patch("ui.auto_reply.ui.InfoBar.success"), \
             patch("ui.auto_reply.ui.QMessageBox.warning") as warning:
            history.return_value.get_conversation.return_value = []
            self.ui._open_manual_review_dialog()
            warning.assert_not_called()
        self.assertEqual(observed, [True])

    def test_skip_last_row_shows_empty_state_and_close_button(self):
        observed = []

        def inspect(dialog):
            table = dialog.findChild(QTableWidget)
            table.selectRow(0)
            buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
            buttons["暂不处理"].click()
            self.assertEqual(table.rowCount(), 0)
            self.assertIn("当前列表已处理完", dialog.findChild(QLabel, "review-hint").text())
            self.assertFalse(buttons["保存为案例"].isEnabled())
            self.assertFalse(buttons["保存并回复买家"].isEnabled())
            self.assertEqual(buttons["暂不处理"].text(), "关闭")
            self.assertTrue(all(edit.toPlainText() == "" for edit in dialog.findChildren(QTextEdit)))
            buttons["暂不处理"].click()
            rejected.assert_called_once()
            dismiss.assert_called_once_with(101)
            observed.append(True)
            return 0

        with patch("core.manual_review.list_pending_reviews", return_value=[{"id": 101}]), \
             patch("core.manual_review.dismiss_review", return_value=True) as dismiss, \
             patch("database.chat_record_service.ChatRecordService") as history, \
             patch.object(self.ui, "_refresh_manual_review_badge"), \
             patch.object(QDialog, "exec", inspect), \
             patch.object(QDialog, "reject") as rejected, \
             patch("ui.auto_reply.ui.QMessageBox.warning") as warning:
            history.return_value.get_conversation.return_value = []
            self.ui._open_manual_review_dialog()
            warning.assert_not_called()
        self.assertEqual(observed, [True])

    def test_skip_requires_selection_and_preserves_row_and_draft_on_failure(self):
        observed = []

        def inspect(dialog):
            table = dialog.findChild(QTableWidget)
            editor = next(edit for edit in dialog.findChildren(QTextEdit) if not edit.isReadOnly())
            skip = next(button for button in dialog.findChildren(QPushButton) if button.text() == "暂不处理")
            skip.click()
            dismiss.assert_not_called()
            information.assert_called_once()
            table.selectRow(0)
            editor.setPlainText("保留这段草稿")
            skip.click()
            dismiss.assert_called_once_with(101)
            self.assertEqual(table.rowCount(), 1)
            self.assertEqual(table.currentRow(), 0)
            self.assertEqual(editor.toPlainText(), "保留这段草稿")
            refresh.assert_not_called()
            observed.append(True)
            return 0

        with patch("core.manual_review.list_pending_reviews", return_value=[{"id": 101}]), \
             patch("core.manual_review.dismiss_review", return_value=False) as dismiss, \
             patch("database.chat_record_service.ChatRecordService") as history, \
             patch.object(self.ui, "_refresh_manual_review_badge") as refresh, \
             patch.object(QDialog, "exec", inspect), \
             patch("ui.auto_reply.ui.QMessageBox.information") as information, \
             patch("ui.auto_reply.ui.QMessageBox.warning") as warning:
            history.return_value.get_conversation.return_value = []
            self.ui._open_manual_review_dialog()
            warning.assert_called_once()
            self.assertEqual(warning.call_args.args[1], "移出失败")
        self.assertEqual(observed, [True])


if __name__ == "__main__":
    unittest.main()
