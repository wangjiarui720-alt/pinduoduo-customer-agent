import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ui.customer_workspace import CustomerWorkspaceUI


class CustomerWorkspaceRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = QWidget()
        self.message_layout = QVBoxLayout(self.root)
        self.target = SimpleNamespace(
            message_layout=self.message_layout,
            _display_content=CustomerWorkspaceUI._display_content,
            _shop_names={},
            _clear_message_layout=lambda: CustomerWorkspaceUI._dispose_layout_items(self.message_layout),
        )

    def tearDown(self):
        self.root.close()
        self.root.deleteLater()
        self.app.processEvents()

    def test_history_sync_reports_partial_when_some_items_failed(self):
        target = SimpleNamespace(btn_sync=Mock(), _conversation_snapshot=object(),
                                 _load_recent_records=Mock(), _history_sync_worker=object())
        with patch("ui.customer_workspace.QTimer.singleShot"):
            CustomerWorkspaceUI._on_history_sync_completed(target, [
                SimpleNamespace(recovered=2, failed=1, platform_state="YES")])
        target.btn_sync.setText.assert_called_once_with("同步部分完成，新增 2 条，失败 1 条")
        target.btn_sync.setEnabled.assert_called_once_with(True)
        target._load_recent_records.assert_called_once_with()
        self.assertIsNone(target._history_sync_worker)

    def test_history_sync_reports_partial_when_another_shop_is_unknown(self):
        target = SimpleNamespace(btn_sync=Mock(), _conversation_snapshot=object(),
                                 _load_recent_records=Mock(), _history_sync_worker=object())
        with patch("ui.customer_workspace.QTimer.singleShot"):
            CustomerWorkspaceUI._on_history_sync_completed(target, [
                SimpleNamespace(recovered=2, failed=0, platform_state="YES"),
                SimpleNamespace(recovered=0, failed=0, platform_state="UNKNOWN")])
        target.btn_sync.setText.assert_called_once_with("同步部分完成，新增 2 条，1 店状态未知")

    def test_history_sync_reports_failures_and_unknown_together(self):
        target = SimpleNamespace(btn_sync=Mock(), _conversation_snapshot=object(),
                                 _load_recent_records=Mock(), _history_sync_worker=object())
        with patch("ui.customer_workspace.QTimer.singleShot"):
            CustomerWorkspaceUI._on_history_sync_completed(target, [
                SimpleNamespace(recovered=2, failed=1, platform_state="YES"),
                SimpleNamespace(recovered=0, failed=0, platform_state="UNKNOWN")])
        target.btn_sync.setText.assert_called_once_with("同步部分完成，新增 2 条，失败 1 条，1 店状态未知")

    def test_repeated_render_does_not_accumulate_orphan_message_widgets(self):
        record = SimpleNamespace(
            role="customer",
            content="你好",
            shop_key="shop",
            shop_name="店铺",
            customer_uid="buyer",
        )

        widget_counts = []
        for _ in range(3):
            CustomerWorkspaceUI._render_records(self.target, [record])
            self.app.processEvents()
            widget_counts.append(len(self.root.findChildren(QWidget)))

        self.assertGreater(widget_counts[0], 0)
        self.assertEqual(widget_counts, [widget_counts[0]] * 3)

    def test_conversation_filter_matches_pending_and_search_fields(self):
        customer = SimpleNamespace(
            role="customer",
            content="请问这件衣服什么时候发货",
            shop_key="shop-1",
            shop_name="姿兰服饰女装店",
            customer_uid="buyer-123",
            created_at="2026-10-09T12:00:00",
            id=1,
        )
        assistant = SimpleNamespace(
            role="assistant",
            content="您好，正常48小时内发出",
            shop_key="shop-1",
            shop_name="姿兰服饰女装店",
            customer_uid="buyer-123",
            created_at="2026-10-09T12:01:00",
            id=2,
        )
        key = ("shop-1", "buyer-123", "conversation-9")

        self.assertTrue(CustomerWorkspaceUI._conversation_matches(
            key, customer, [customer], filter_key="pending", shop_name="姿兰服饰女装店"
        ))
        # Pending visibility is decided by the Inbox status map.  A local
        # merchant row can be newer than an unresolved customer Inbox row,
        # so the tail role alone must not hide the conversation.
        self.assertTrue(CustomerWorkspaceUI._conversation_matches(
            key, assistant, [assistant], filter_key="pending", shop_name="姿兰服饰女装店"
        ))
        self.assertTrue(CustomerWorkspaceUI._conversation_matches(
            key, customer, [customer], search="conversation-9", shop_name="姿兰服饰女装店"
        ))
        self.assertTrue(CustomerWorkspaceUI._conversation_matches(
            key, customer, [customer], search="姿兰服饰", shop_name="姿兰服饰女装店"
        ))
        self.assertFalse(CustomerWorkspaceUI._conversation_matches(
            key, customer, [customer], search="不存在", shop_name="姿兰服饰女装店"
        ))

    def test_late_ai_result_cannot_overwrite_a_newly_selected_conversation(self):
        key_a = ("shop-1", "buyer-a", "conv-a")
        key_b = ("shop-1", "buyer-b", "conv-b")
        target = SimpleNamespace(
            _draft_request=(key_a, 4, ""),
            _selected_conversation_key=key_b,
            reply_input=QLineEdit("买家 B 正在编辑"),
            send_button=QPushButton(),
            draft_status=QLineEdit(),
            current_draft=None,
            logger=Mock(),
        )
        draft = SimpleNamespace(text="发给买家 A 的草稿", user_id="user-a", message_id="msg-a")

        CustomerWorkspaceUI._on_ai_draft_ready(target, draft, target._draft_request)

        self.assertEqual(target.reply_input.text(), "买家 B 正在编辑")
        self.assertIsNone(target.current_draft)
        target.reply_input.deleteLater()
        target.send_button.deleteLater()
        target.draft_status.deleteLater()

    def test_current_ai_result_applies_only_when_input_and_conversation_match(self):
        key = ("shop-1", "buyer-a", "conv-a")
        target = SimpleNamespace(
            _draft_request=(key, 5, ""),
            _selected_conversation_key=key,
            reply_input=QLineEdit(),
            send_button=QPushButton(),
            draft_status=QLineEdit(),
            current_draft=None,
            _draft_dirty=False,
            logger=Mock(),
        )
        draft = SimpleNamespace(text="可以为您核实物流状态", user_id="user-a", message_id="msg-a")

        CustomerWorkspaceUI._on_ai_draft_ready(target, draft, target._draft_request)

        self.assertEqual(target.reply_input.text(), draft.text)
        self.assertIs(target.current_draft, draft)
        self.assertTrue(target._draft_dirty)
        target.reply_input.deleteLater()
        target.send_button.deleteLater()
        target.draft_status.deleteLater()

    def test_old_ai_worker_cannot_reenable_button_during_new_request(self):
        old_request = (("shop-1", "buyer-a", "conv-a"), 6, "")
        new_request = (("shop-1", "buyer-a", "conv-a"), 7, "")
        target = SimpleNamespace(
            _draft_request=new_request,
            draft_button=QPushButton(),
            logger=Mock(),
        )
        target.draft_button.setEnabled(False)

        CustomerWorkspaceUI._on_draft_worker_finished(target, old_request)

        self.assertFalse(target.draft_button.isEnabled())
        CustomerWorkspaceUI._on_draft_worker_finished(target, new_request)
        self.assertTrue(target.draft_button.isEnabled())
        target.draft_button.deleteLater()


if __name__ == "__main__":
    unittest.main()
