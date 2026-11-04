import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
import os
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel, QLineEdit, QListWidget, QPushButton, QVBoxLayout, QWidget
from sqlalchemy import create_engine
from sqlalchemy.dialects import sqlite
from sqlalchemy.orm import sessionmaker
from database.models import MessageInbox
from ui.customer_workspace import CustomerWorkspaceUI


class _Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return list(self._rows)


class _DatabaseStub:
    def __init__(self, rows=None, error=None):
        self.rows = rows or []
        self.error = error
        self.statement = None

    @contextmanager
    def session_scope(self):
        if self.error:
            raise self.error
        owner = self

        class Session:
            def __init__(self, rows):
                self.rows = rows

            def execute(self, _statement):
                owner.statement = _statement
                return _Result(self.rows)

        yield Session(self.rows)


class _KpiDatabaseStub:
    def __init__(self, values):
        self.values = list(values)
        self.statements = []

    @contextmanager
    def session_scope(self):
        owner = self

        class Result:
            def __init__(self, value):
                self.value = value

            def scalar(self):
                return self.value

        class Session:
            def execute(self, statement):
                owner.statements.append(statement)
                return Result(owner.values.pop(0))

        yield Session()

    def get_shops_by_channel(self, _channel):
        return [{"shop_id": "shop-1"}]


class CustomerWorkspacePendingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_pending_map_is_scoped_to_platform_conversation(self):
        db = _DatabaseStub([
            ("shop-1", "buyer-1", "conversation-a", 2),
            ("shop-1", "buyer-1", "conversation-b", 1),
            ("shop-1", "buyer-1", None, 3),
        ])

        pending = CustomerWorkspaceUI._load_inbox_pending_map(db)

        self.assertEqual(pending[("shop-1", "buyer-1", "conversation-a")], 2)
        self.assertEqual(pending[("shop-1", "buyer-1", "conversation-b")], 1)
        self.assertEqual(pending[("shop-1", "buyer-1", "")], 3)

        compiled = db.statement.compile(dialect=sqlite.dialect())
        self.assertIn("channel", str(compiled))
        self.assertIn("pinduoduo", compiled.params.values())
        self.assertIn("source", str(compiled))

    def test_pending_map_failure_is_not_reported_as_empty(self):
        db = _DatabaseStub(error=RuntimeError("database unavailable"))

        with self.assertRaises(RuntimeError):
            CustomerWorkspaceUI._load_inbox_pending_map(db)

    def test_dom_preview_rows_are_excluded_from_workspace_records(self):
        db = _SQLiteDatabase()
        now = datetime.now()
        target = CustomerWorkspaceUI.__new__(CustomerWorkspaceUI)
        target._shop_names = {"shop-a": "真实店铺"}
        target.logger = Mock()
        target._display_content = CustomerWorkspaceUI._display_content
        try:
            with db.session_scope() as session:
                session.add_all([
                    MessageInbox(
                        channel="pinduoduo", shop_id="main", buyer_id="nickname",
                        conversation_id="dom-conv", platform_message_id="dom-1",
                        message_content="DOM 会话预览", source="cdp_dom", status="RECEIVED",
                        received_at=now,
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-a", buyer_id="buyer-1",
                        conversation_id="real-conv", platform_message_id="real-1",
                        message_content="真实消息", source="websocket", status="RECEIVED",
                        received_at=now,
                    ),
                ])
            rows = CustomerWorkspaceUI._load_inbox_records(
                target, db, valid_shop_ids={"shop-a"}
            )
            self.assertEqual([row.shop_key for row in rows], ["shop-a"])
        finally:
            db.close()

    def test_workspace_kpis_are_scoped_to_pinduoduo_channel(self):
        db = _KpiDatabaseStub([2, 3, 4])
        with patch("database.db_manager.db_manager", db):
            self.assertEqual(CustomerWorkspaceUI._inbox_truth_kpis(), (2, 3, 4))

        self.assertEqual(len(db.statements), 3)
        for statement in db.statements:
            compiled = statement.compile(dialect=sqlite.dialect())
            self.assertIn("channel", str(compiled))
            self.assertIn("pinduoduo", compiled.params.values())

    def test_workspace_summary_shows_inbox_and_review_queues_separately(self):
        target = SimpleNamespace(summary_label=QLabel())

        CustomerWorkspaceUI._set_workspace_summary(target, 0, 17)
        self.assertEqual(target.summary_label.text(), "待回复 0   ·   需人工处理 17")

        CustomerWorkspaceUI._set_workspace_summary(target, None, None)
        self.assertEqual(target.summary_label.text(), "待回复数据不可用   ·   需人工处理 —")

    def test_manual_review_count_read_failure_is_unknown(self):
        with patch("core.manual_review.pending_count", side_effect=RuntimeError("db unavailable")):
            self.assertIsNone(CustomerWorkspaceUI._manual_review_pending_count())

        with patch("core.manual_review.pending_count", return_value=3) as read:
            self.assertEqual(CustomerWorkspaceUI._manual_review_pending_count(), 3)
            read.assert_called_once_with(strict=True)

    def test_workspace_review_button_routes_to_shared_review_dialog(self):
        handler = Mock()
        refresh = Mock()
        target = SimpleNamespace(
            _load_recent_records=refresh,
            window=lambda: SimpleNamespace(
                monitor_view=SimpleNamespace(_open_manual_review_dialog=handler)
            )
        )

        CustomerWorkspaceUI._open_review_queue(target)

        handler.assert_called_once_with()
        refresh.assert_called_once_with()

    def test_manual_send_update_is_scoped_to_selected_conversation(self):
        key = ("shop-1", "buyer-1", "conversation-a")
        target = SimpleNamespace(
            reply_input=QLineEdit("已回复"),
            conversations_list=QListWidget(),
            current_draft=None,
            _draft_conversation_key=None,
            draft_status=QLabel(),
            send_button=QPushButton(),
            _shop_names={},
            _load_recent_records=Mock(),
            logger=Mock(),
        )
        target.conversations_list.addItem("客户")
        target.conversations_list.item(0).setData(Qt.ItemDataRole.UserRole, key)
        target.conversations_list.setCurrentRow(0)
        session = _CaptureSession()
        db = _CaptureDatabase(session)

        with patch("core.manual_review.find_shop_user_id", return_value="user-1"), \
             patch("Channel.pinduoduo.utils.API.send_message.SendMessage") as sender, \
             patch("database.db_manager.db_manager", db), \
             patch("database.chat_record_service.ChatRecordService"):
            sender.return_value.send_text.return_value = {
                "success": True,
                "result": {"message": {"msg_id": "reply-1"}},
            }
            CustomerWorkspaceUI._confirm_send(target)

        self.assertIsNotNone(session.statement)
        sql = str(session.statement.compile(dialect=sqlite.dialect()))
        self.assertIn("conversation_id", sql)
        target.reply_input.deleteLater()
        target.conversations_list.deleteLater()
        target.draft_status.deleteLater()
        target.send_button.deleteLater()

    def test_inbox_truth_kpis_use_real_sqlite_distinct_pairs(self):
        db = _SQLiteDatabase()
        now = datetime.now()
        try:
            with db.session_scope() as session:
                session.add_all([
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-a", buyer_id="buyer-1",
                        conversation_id="conv-1", platform_message_id="m-pending-1",
                        message_content="待回复 1", status="RECEIVED",
                        received_at=now - timedelta(minutes=2),
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-a", buyer_id="buyer-1",
                        conversation_id="conv-1", platform_message_id="m-replied",
                        message_content="已发送", status="REPLIED",
                        received_at=now - timedelta(minutes=1),
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-a", buyer_id="buyer-2",
                        conversation_id="conv-2", platform_message_id="m-pending-2",
                        message_content="处理中", status="PROCESSING",
                        received_at=now - timedelta(minutes=3),
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-old", buyer_id="buyer-old",
                        conversation_id="conv-old", platform_message_id="m-old",
                        message_content="旧消息", status="REPLIED",
                        received_at=now - timedelta(hours=30),
                    ),
                    MessageInbox(
                        channel="other", shop_id="shop-other", buyer_id="buyer-other",
                        conversation_id="conv-other", platform_message_id="m-other",
                        message_content="其他渠道", status="RECEIVED",
                        received_at=now - timedelta(minutes=2),
                    ),
                ])

            with patch("database.db_manager.db_manager", db):
                self.assertEqual(CustomerWorkspaceUI._inbox_truth_kpis(), (2, 2, 2))
        finally:
            db.close()

    def test_pending_view_keeps_all_pending_conversations_and_latest_merchant_row(self):
        db = _SQLiteDatabase()
        now = datetime.now()
        conversation_count = 35
        target = None
        host = None
        try:
            with db.session_scope() as session:
                for index in range(conversation_count):
                    session.add(MessageInbox(
                        channel="pinduoduo",
                        shop_id="shop-1",
                        buyer_id=f"buyer-{index}",
                        conversation_id=f"conversation-{index}",
                        platform_message_id=f"pending-{index}",
                        message_content=f"客户问题 {index}",
                        status="RECEIVED",
                        # Make conversation-0 the newest so the legacy
                        # merchant row below is assigned to that key.
                        received_at=now + timedelta(seconds=1 if index == 0 else -index),
                    ))

            target = CustomerWorkspaceUI.__new__(CustomerWorkspaceUI)
            target._shop_names = {}
            target._conversation_filter = "pending"
            target._conversation_search = ""
            target._conversation_snapshot = None
            target._selected_conversation_key = None
            target._selected_records_signature = None
            target._workspace_kpis = {}
            target.records_by_customer = {}
            target.logger = Mock()
            target.conversations_list = QListWidget()
            target.summary_label = QLabel()
            target._on_conversation_changed = lambda _row: None
            host = QWidget()
            target.message_layout = QVBoxLayout(host)

            merchant = SimpleNamespace(
                id=9001,
                role="assistant",
                content="商家已回复，但 Inbox 仍待处理",
                shop_key="shop-1",
                shop_name="测试店铺",
                customer_uid="buyer-0",
                created_at=now + timedelta(seconds=2),
            )

            with patch("database.db_manager.db_manager", db), \
                 patch("database.chat_record_service.ChatRecordService") as service, \
                 patch.object(CustomerWorkspaceUI, "_manual_review_pending_count", return_value=0):
                service.return_value.list_records.return_value = [merchant]
                CustomerWorkspaceUI._load_recent_records(target)

            keys = [
                target.conversations_list.item(index).data(Qt.ItemDataRole.UserRole)
                for index in range(target.conversations_list.count())
            ]
            self.assertEqual(len(keys), conversation_count)
            self.assertIn(("shop-1", "buyer-0", "conversation-0"), keys)
            row = keys.index(("shop-1", "buyer-0", "conversation-0"))
            self.assertIn("待回复 1 条", target.conversations_list.item(row).text())
        finally:
            if target is not None:
                target.conversations_list.deleteLater()
            if host is not None:
                host.deleteLater()
            db.close()

    def test_latest_replied_row_does_not_inherit_older_platform_confirmation(self):
        db = _SQLiteDatabase()
        now = datetime.now()
        target = None
        host = None
        try:
            with db.session_scope() as session:
                session.add_all([
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-1", buyer_id="buyer-1",
                        conversation_id="conv-1", platform_message_id="old-reply",
                        message_content="旧消息", source="websocket", status="REPLIED",
                        reply_status="VERIFIED", received_at=now - timedelta(minutes=2),
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-1", buyer_id="buyer-1",
                        conversation_id="conv-1", platform_message_id="new-reply",
                        message_content="新消息", source="websocket", status="REPLIED",
                        reply_status="", received_at=now,
                    ),
                ])

            target = CustomerWorkspaceUI.__new__(CustomerWorkspaceUI)
            target._shop_names = {}
            target._conversation_filter = "all"
            target._conversation_search = ""
            target._conversation_snapshot = None
            target._selected_conversation_key = None
            target._selected_records_signature = None
            target._workspace_kpis = {}
            target.records_by_customer = {}
            target.logger = Mock()
            target.conversations_list = QListWidget()
            target.summary_label = QLabel()
            target._on_conversation_changed = lambda _row: None
            host = QWidget()
            target.message_layout = QVBoxLayout(host)

            with patch("database.db_manager.db_manager", db), \
                 patch("database.chat_record_service.ChatRecordService") as service, \
                 patch.object(CustomerWorkspaceUI, "_manual_review_pending_count", return_value=0):
                service.return_value.list_records.return_value = []
                CustomerWorkspaceUI._load_recent_records(target)

            self.assertEqual(target.conversations_list.count(), 1)
            payload = target.conversations_list.item(0).data(Qt.ItemDataRole.UserRole + 1)
            self.assertEqual(payload["status"], "本地已处理")
            self.assertNotIn("平台已确认", target.conversations_list.item(0).text())
        finally:
            if target is not None:
                target.conversations_list.deleteLater()
            if host is not None:
                host.deleteLater()
            db.close()

    def test_kpi_read_failure_stays_unknown_instead_of_counting_loaded_tail(self):
        db = _SQLiteDatabase()
        now = datetime.now()
        target = None
        host = None
        try:
            with db.session_scope() as session:
                session.add(MessageInbox(
                    channel="pinduoduo", shop_id="shop-1", buyer_id="buyer-1",
                    conversation_id="conv-1", platform_message_id="reply-1",
                    message_content="已处理", source="websocket", status="REPLIED",
                    received_at=now,
                ))

            target = CustomerWorkspaceUI.__new__(CustomerWorkspaceUI)
            target._shop_names = {}
            target._conversation_filter = "all"
            target._conversation_search = ""
            target._conversation_snapshot = None
            target._selected_conversation_key = None
            target._selected_records_signature = None
            target._workspace_kpis = {key: QLabel() for key in ("sessions", "pending", "replied", "satisfaction")}
            target.records_by_customer = {}
            target.logger = Mock()
            target.conversations_list = QListWidget()
            target.summary_label = QLabel()
            target._on_conversation_changed = lambda _row: None
            host = QWidget()
            target.message_layout = QVBoxLayout(host)

            with patch("database.db_manager.db_manager", db), \
                 patch("database.chat_record_service.ChatRecordService") as service, \
                 patch.object(CustomerWorkspaceUI, "_inbox_truth_kpis", return_value=(None, None, None)), \
                 patch.object(CustomerWorkspaceUI, "_manual_review_pending_count", return_value=None):
                service.return_value.list_records.return_value = []
                CustomerWorkspaceUI._load_recent_records(target)

            self.assertEqual(target._workspace_kpis["sessions"].text(), "—")
            self.assertEqual(target._workspace_kpis["pending"].text(), "—")
            self.assertEqual(target._workspace_kpis["replied"].text(), "—")
            self.assertEqual(target.summary_label.text(), "待回复数据不可用   ·   需人工处理 —")
        finally:
            if target is not None:
                target.conversations_list.deleteLater()
            if host is not None:
                host.deleteLater()
            db.close()

    def test_refresh_failure_keeps_selected_chat_and_unsent_draft(self):
        db = _SQLiteDatabase()
        now = datetime.now()
        target = None
        host = None
        try:
            with db.session_scope() as session:
                session.add(MessageInbox(
                    channel="pinduoduo", shop_id="shop-1", buyer_id="buyer-1",
                    conversation_id="conv-1", platform_message_id="msg-1",
                    message_content="还没有发货", source="websocket", status="RECEIVED",
                    received_at=now,
                ))

            target = CustomerWorkspaceUI.__new__(CustomerWorkspaceUI)
            target._shop_names = {}
            target._conversation_filter = "all"
            target._conversation_search = ""
            target._conversation_snapshot = None
            target._selected_conversation_key = None
            target._selected_records_signature = None
            target._workspace_kpis = {}
            target.records_by_customer = {}
            target._draft_dirty = True
            target._draft_conversation_key = ("shop-1", "buyer-1", "conv-1")
            target._workspace_data_stale = False
            target.logger = Mock()
            target.conversations_list = QListWidget()
            target.summary_label = QLabel()
            target.reply_input = QLineEdit("我先帮您核实发货时间")
            target._on_conversation_changed = lambda _row: None
            host = QWidget()
            target.message_layout = QVBoxLayout(host)

            with patch("database.db_manager.db_manager", db), \
                 patch("database.chat_record_service.ChatRecordService") as service, \
                 patch.object(CustomerWorkspaceUI, "_manual_review_pending_count", return_value=0):
                service.return_value.list_records.return_value = []
                CustomerWorkspaceUI._load_recent_records(target)

            key = ("shop-1", "buyer-1", "conv-1")
            target._selected_conversation_key = key
            self.assertIn(key, target.records_by_customer)
            self.assertEqual(target.reply_input.text(), "我先帮您核实发货时间")

            failing_db = Mock()
            failing_db.get_shops_by_channel.side_effect = RuntimeError("数据库暂不可用")
            with patch("database.db_manager.db_manager", failing_db):
                CustomerWorkspaceUI._load_recent_records(target)

            self.assertIn(key, target.records_by_customer)
            self.assertEqual(target._selected_conversation_key, key)
            self.assertEqual(target.reply_input.text(), "我先帮您核实发货时间")
            self.assertTrue(target.summary_label.text().startswith("刷新失败"))
        finally:
            if target is not None:
                target.conversations_list.deleteLater()
                target.reply_input.deleteLater()
            if host is not None:
                host.deleteLater()
            db.close()


class _CaptureSession:
    def __init__(self):
        self.statement = None

    def execute(self, statement):
        self.statement = statement


class _CaptureDatabase:
    def __init__(self, session):
        self.session = session

    @contextmanager
    def session_scope(self):
        yield self.session


class _SQLiteDatabase:
    """Small real SQLite adapter used to exercise the production queries."""

    def __init__(self):
        self.engine = create_engine("sqlite:///:memory:")
        MessageInbox.__table__.create(self.engine)
        self._session_factory = sessionmaker(bind=self.engine)

    @contextmanager
    def session_scope(self):
        session = self._session_factory()
        try:
            yield session
            session.commit()
        finally:
            session.close()

    def get_shops_by_channel(self, _channel):
        return [
            {"shop_id": "shop-a"},
            {"shop_id": "shop-old"},
            {"shop_id": "shop-1"},
        ]

    def close(self):
        self.engine.dispose()


if __name__ == "__main__":
    unittest.main()
