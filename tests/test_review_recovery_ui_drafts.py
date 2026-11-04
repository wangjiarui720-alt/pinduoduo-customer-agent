"""Review UI refresh behaviour with isolated, in-memory tasks."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication
from ui.review_recovery_ui import ReviewRecoveryUI


def task():
    return SimpleNamespace(task_id="test-task", shop_id="test-shop", customer_uid="test-buyer",
                           problem_type="quality", risk_level="high", status="pending_review",
                           order_id="test-order", customer_value="低", source_text="测试内容\n" * 80,
                           suggested_reply="", result_note="")


class ReviewRecoveryDraftTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.list_patch = patch("ui.review_recovery_ui.list_review_tasks", return_value=[task()])
        self.list_tasks = self.list_patch.start()
        self.addCleanup(self.list_patch.stop)
        self.page = ReviewRecoveryUI()
        self.page._task_timer.stop()
        self.page.resize(900, 600)
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_timer_keeps_all_unsaved_fields_and_resumes_after_revert(self):
        page = self.page
        self.assertIn("其他文本和订单金额不会由此按钮保存", page.save_scope_note.text())
        initial = page._editor_state()
        self.list_tasks.reset_mock()
        page.order_edit.setText("待核对订单")
        page.status_edit.setCurrentText("处理中")
        page.value_edit.setCurrentText("高")
        page.amount_edit.setValue(100)
        page.detail.append("待保存的备注")
        page.list.setFocus()
        self.app.processEvents()
        page._reload_if_idle()
        self.list_tasks.assert_not_called()
        self.assertEqual(page.order_edit.text(), "待核对订单")
        self.assertEqual(page.status_edit.currentText(), "处理中")
        self.assertEqual(page.value_edit.currentText(), "高")
        self.assertEqual(page.amount_edit.value(), 100)
        self.assertIn("待保存的备注", page.detail.toPlainText())
        self.assertIn("未保存", page.refresh_notice.text())
        page.status_edit.setCurrentText(initial[0])
        page.value_edit.setCurrentText(initial[1])
        page.order_edit.setText(initial[2])
        page.amount_edit.setValue(initial[3])
        page.detail.setPlainText(initial[4])
        page._reload_if_idle()
        self.list_tasks.assert_called_once()
        self.assertEqual(page.refresh_notice.text(), "")

    def test_idle_refresh_retains_selected_task_and_detail_scroll(self):
        page = self.page
        page.list.setFocus()
        scroll = page.detail.verticalScrollBar()
        self.assertGreater(scroll.maximum(), 0)
        scroll.setValue(scroll.maximum() // 2)
        position = scroll.value()
        page._reload_if_idle()
        self.assertEqual(page.tasks[page.list.currentRow()].task_id, "test-task")
        self.assertEqual(page.detail.verticalScrollBar().value(), position)

    def test_order_sync_result_does_not_overwrite_edits(self):
        page = self.page
        page.order_edit.setText("待保存订单")
        page.detail.append("待保存备注")
        snapshot = SimpleNamespace(order_id="test-order", business_status="待发货", aftersale_status="", latest_trace="",
                                   shipping_status="暂无")
        with patch("core.review_recovery.update_review_task") as update:
            page._on_order_status("test-task", snapshot, "")
        update.assert_called_once()
        self.assertEqual(page.order_edit.text(), "待保存订单")
        self.assertIn("待保存备注", page.detail.toPlainText())
        self.assertIn("待发货", page.order_status.text())
        self.assertIn("查询订单：test-order", page.order_status.text())
        self.assertIn("与当前填写的订单号不同", page.order_status.text())
        page.order_edit.setText("test-order")
        self.assertNotIn("与当前填写的订单号不同", page.order_status.text())
        page.order_edit.setText("待保存订单")
        self.assertIn("与当前填写的订单号不同", page.order_status.text())
        page.reload()
        self.assertEqual(page.order_edit.text(), "待保存订单")
        self.assertIn("查询订单：test-order", page.order_status.text())
        self.assertIn("与当前填写的订单号不同", page.order_status.text())

    def test_manual_reload_filter_and_switch_keep_drafts_scoped_to_task(self):
        page = self.page
        other = task()
        other.task_id = "other-task"
        other.order_id = "other-order"
        self.list_tasks.return_value = [task(), other]
        page.reload()
        page.order_edit.setText("第一个任务草稿")
        page.detail.append("第一条备注")
        page.list.setCurrentRow(1)
        self.assertEqual(page.order_edit.text(), "other-order")
        self.assertNotIn("第一条备注", page.detail.toPlainText())
        page.order_edit.setText("第二个任务草稿")
        page.list.setCurrentRow(0)
        self.assertEqual(page.order_edit.text(), "第一个任务草稿")
        self.assertIn("第一条备注", page.detail.toPlainText())
        page.reload()
        self.assertEqual(page.order_edit.text(), "第一个任务草稿")
        self.list_tasks.return_value = []
        page.filter.setCurrentText("处理中")
        self.list_tasks.return_value = [task(), other]
        page.filter.setCurrentText("全部")
        self.assertEqual(page.order_edit.text(), "第一个任务草稿")
        page.list.setCurrentRow(1)
        self.assertEqual(page.order_edit.text(), "第二个任务草稿")

    def test_failed_save_keeps_draft_and_does_not_refresh(self):
        page = self.page
        page.order_edit.setText("待保存订单")
        self.list_tasks.reset_mock()
        with patch("ui.review_recovery_ui.update_review_task", return_value=False):
            page.save_detail()
        self.list_tasks.assert_not_called()
        self.assertEqual(page.order_edit.text(), "待保存订单")
        self.assertIn("保存未成功", page.refresh_notice.text())

    def test_successful_save_clears_only_that_tasks_cached_draft(self):
        page = self.page
        first, second = task(), task()
        second.task_id = "other-task"
        self.list_tasks.return_value = [first, second]
        page.reload()
        page.order_edit.setText("已保存订单")
        page.list.setCurrentRow(1)
        page.order_edit.setText("另一个任务草稿")
        page.list.setCurrentRow(0)
        def save(task_id, **kwargs):
            self.assertEqual(task_id, "test-task")
            first.order_id = kwargs["order_id"]
            return True
        with patch("ui.review_recovery_ui.update_review_task", side_effect=save):
            page.save_detail()
        self.assertEqual(page.order_edit.text(), "已保存订单")
        self.assertNotIn("test-task", page._drafts)
        page.list.setCurrentRow(1)
        self.assertEqual(page.order_edit.text(), "另一个任务草稿")


if __name__ == "__main__":
    unittest.main()
