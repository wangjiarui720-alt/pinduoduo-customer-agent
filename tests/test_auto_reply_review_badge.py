import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sqlalchemy.dialects import sqlite

from database.db_manager import DatabaseManager
from database.models import ChatRecord, ManualReviewRecord, MessageInbox
from ui.auto_reply.ui import AutoReplyUI
from ui.auto_reply.card import AutoReplyCard


class AutoReplyReviewBadgeTests(unittest.TestCase):
    def test_titan_auth_timeout_downgrades_card_platform_health(self):
        account = {"shop_id": "shop-1", "user_id": "user-1", "status": 1}
        statuses = {
            "shop-1_user-1": {
                "connection_state": "connected",
                "titan_enabled": True,
                "titan_state": "AUTH_TIMEOUT",
            }
        }

        self.assertEqual(
            AutoReplyUI._platform_health_state(account, statuses),
            "AUTH_EXPIRED",
        )

    def test_critical_health_snapshot_downgrades_card_without_stopping_worker(self):
        account = {"shop_id": "shop-1", "user_id": "user-1", "status": 1}
        self.assertEqual(
            AutoReplyUI._platform_health_state(
                account,
                {"shop-1_user-1": {"status": "CRITICAL"}},
            ),
            "CRITICAL",
        )

    def test_running_worker_label_stays_honest_when_platform_auth_is_unavailable(self):
        class Button:
            def __init__(self):
                self.text = ""

            def setText(self, text):
                self.text = text

        class Label:
            def __init__(self):
                self.text = ""
                self.tooltip = ""

            def setText(self, text):
                self.text = text

            def setStyleSheet(self, style):
                self.style = style

            def setToolTip(self, text):
                self.tooltip = text

        target = SimpleNamespace(
            auto_reply_status=True,
            platform_health_state="AUTH_EXPIRED",
            auto_reply_btn=Button(),
            auto_reply_label=Label(),
            _apply_auto_reply_button_style=Mock(),
        )

        AutoReplyCard._render_auto_reply_label(target)

        self.assertTrue(target.auto_reply_status)
        self.assertIn("受限", target.auto_reply_label.text)
        self.assertIn("Titan", target.auto_reply_label.tooltip)

    def test_unavailable_count_is_not_presented_as_zero(self):
        display = AutoReplyUI._manual_review_display(None)

        self.assertEqual(display["button_text"], "人工队列 —")
        self.assertEqual(display["metric_value"], "—")
        self.assertEqual(display["badge_state"], "PLATFORM_SYNC_UNKNOWN")
        self.assertEqual(display["badge_text"], "数据不可用")
        self.assertFalse(display["pending"])

    def test_confirmed_zero_count_keeps_normal_state(self):
        display = AutoReplyUI._manual_review_display(0)

        self.assertEqual(display["button_text"], "人工队列")
        self.assertEqual(display["metric_value"], "0")
        self.assertEqual(display["badge_state"], "ONLINE")
        self.assertEqual(display["badge_text"], "正常")

    def test_manual_review_badge_reads_review_queue_instead_of_inbox_pending(self):
        with tempfile.TemporaryDirectory(prefix="pdd_manual_review_badge_") as tmp:
            database = DatabaseManager(f"{tmp}/review.db")
            with database.session_scope() as session:
                session.add_all([
                    ManualReviewRecord(
                        shop_key="shop-1", buyer_uid="buyer-1", question_key="q1",
                        question="颜色是什么", ai_reply="请联系客服", status="pending",
                    ),
                    ManualReviewRecord(
                        shop_key="shop-1", buyer_uid="buyer-2", question_key="q2",
                        question="尺码怎么选", ai_reply="看详情页", status="handled",
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-1", buyer_id="buyer-3",
                        platform_message_id="msg-pending", message_content="还有货吗",
                        status="RECEIVED",
                    ),
                ])

            with patch("database.db_manager.db_manager", database):
                self.assertEqual(AutoReplyUI._manual_review_count_snapshot(), 1)
            database.engine.dispose()

    def test_manual_review_count_unavailable_is_unknown(self):
        broken_database = SimpleNamespace(session_scope=Mock(side_effect=RuntimeError("db offline")))
        with patch("database.db_manager.db_manager", broken_database):
            self.assertIsNone(AutoReplyUI._manual_review_count_snapshot())

    def test_shop_ai_rate_query_does_not_multiply_by_inbox_rows(self):
        class Result:
            def __init__(self, value):
                self.value = value

            def scalar(self):
                return self.value

        class Session:
            def __init__(self):
                self.statements = []
                self.values = iter((4, 2, 1))

            def execute(self, statement):
                self.statements.append(statement)
                return Result(next(self.values))

        session = Session()

        class Database:
            @contextmanager
            def session_scope(self):
                yield session

        target = SimpleNamespace(logger=Mock())
        target.shop_stats_label = Mock()
        with patch("database.db_manager.db_manager", Database()):
            AutoReplyUI._update_shop_stats(target, target, "shop-1")

        self.assertEqual(len(session.statements), 3)
        ai_sql = str(session.statements[2].compile(dialect=sqlite.dialect()))
        self.assertNotIn("JOIN MESSAGE_INBOX", ai_sql.upper())
        self.assertIn("shop_key", ai_sql)

    def test_shop_stats_use_real_sqlite_rows_and_exclude_human_reply_from_ai_rate(self):
        """The card query must use the platform inbox denominator and AI records."""
        with tempfile.TemporaryDirectory(prefix="pdd_auto_reply_stats_") as tmp:
            database = DatabaseManager(f"{tmp}/stats.db")
            now = datetime.now()
            with database.session_scope() as session:
                # One pending and one already replied Pinduoduo message.
                session.add_all([
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-1", buyer_id="buyer-1",
                        platform_message_id="msg-pending", message_content="在吗",
                        received_at=now - timedelta(minutes=3), status="RECEIVED",
                    ),
                    MessageInbox(
                        channel="pinduoduo", shop_id="shop-1", buyer_id="buyer-2",
                        platform_message_id="msg-replied", message_content="好的",
                        received_at=now - timedelta(minutes=5), status="REPLIED",
                    ),
                    # A different channel must not inflate today's denominator.
                    MessageInbox(
                        channel="other", shop_id="shop-1", buyer_id="buyer-3",
                        platform_message_id="msg-other", message_content="跨渠道",
                        received_at=now - timedelta(minutes=2), status="REPLIED",
                    ),
                ])
                session.add_all([
                    ChatRecord(
                        shop_key="shop-1", customer_uid="buyer-2", role="assistant",
                        content="好的，亲。", created_at=now - timedelta(minutes=4),
                    ),
                    # Human replies are merchant activity, not AI replies.
                    ChatRecord(
                        shop_key="shop-1", customer_uid="buyer-1", role="human",
                        content="我来帮您处理。", created_at=now - timedelta(minutes=1),
                    ),
                ])

            label = Mock()
            card = SimpleNamespace(shop_stats_label=label)
            target = SimpleNamespace(logger=Mock(), _format_ai_rate=AutoReplyUI._format_ai_rate)
            with patch("database.db_manager.db_manager", database):
                AutoReplyUI._update_shop_stats(target, card, "shop-1")

            label.setText.assert_called_once_with("今日 2 · 待回 1 · AI率 50%")
            database.engine.dispose()

    def test_zero_message_day_shows_unknown_ai_rate(self):
        with tempfile.TemporaryDirectory(prefix="pdd_auto_reply_stats_empty_") as tmp:
            database = DatabaseManager(f"{tmp}/stats.db")
            label = Mock()
            card = SimpleNamespace(shop_stats_label=label)
            target = SimpleNamespace(logger=Mock(), _format_ai_rate=AutoReplyUI._format_ai_rate)
            with patch("database.db_manager.db_manager", database):
                AutoReplyUI._update_shop_stats(target, card, "shop-empty")

            label.setText.assert_called_once_with("今日 0 · 待回 0 · AI率 —")
            database.engine.dispose()

    def test_shop_stats_read_failure_preserves_previous_label(self):
        label = Mock()
        label.text = "今日 4 · 待回 1 · AI率 50%"
        card = SimpleNamespace(shop_stats_label=label)
        target = SimpleNamespace(logger=Mock(), _format_ai_rate=AutoReplyUI._format_ai_rate)
        broken_database = SimpleNamespace(session_scope=Mock(side_effect=RuntimeError("db offline")))
        with patch("database.db_manager.db_manager", broken_database):
            AutoReplyUI._update_shop_stats(target, card, "shop-1")

        label.setText.assert_not_called()

    def test_refresh_shop_stats_updates_rendered_cards(self):
        class FakeCard:
            def __init__(self, shop_id):
                self.shop_id = shop_id

        class FakeItem:
            def __init__(self, widget):
                self._widget = widget

            def widget(self):
                return self._widget

        class FakeLayout:
            def __init__(self, widgets):
                self.widgets = widgets

            def count(self):
                return len(self.widgets)

            def itemAt(self, index):
                return FakeItem(self.widgets[index])

        first = FakeCard("shop-1")
        second = FakeCard("shop-2")
        target = SimpleNamespace(accounts_layout=FakeLayout([first, second, object()]))
        target._update_shop_stats = Mock()
        with patch("ui.auto_reply.ui.AutoReplyCard", FakeCard):
            AutoReplyUI._refresh_shop_stats(target)

        self.assertEqual(
            target._update_shop_stats.call_args_list,
            [((first, "shop-1"),), ((second, "shop-2"),)],
        )


if __name__ == "__main__":
    unittest.main()
