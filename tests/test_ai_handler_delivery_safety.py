"""Buyer-visible delivery regressions, using isolated SQLite and a fake platform."""
import asyncio
from contextlib import contextmanager
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from bridge.context import Context, ContextType
from database.models import Base
from database.inbox_service import message_inbox_service
from Decision.service import get_decision_service
from Message.handlers.ai_handler import AIReplyHandler
from core.reply_guard import reply_frequency_guard
from utils.logger_loguru import logger
from Agent.CustomerAgent.custom.jev_client import JevClient
from Agent.CustomerAgent.custom.jev_gate import JevGate, JevVerdict


class _ReplyBot:
    async def async_reply(self, query, context):
        return SimpleNamespace(content="您好，请问需要了解什么？")


class AIReplyDeliverySafetyTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
        )
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        sessions = sessionmaker(bind=engine, expire_on_commit=False)

        @contextmanager
        def session_scope():
            with sessions() as session:
                try:
                    yield session
                    session.commit()
                except Exception:
                    session.rollback()
                    raise

        test_db = SimpleNamespace(engine=engine, Session=sessions, session_scope=session_scope)
        for target in (
            "database.db_manager.db_manager",
            "database.inbox_service.db_manager",
            "database.chat_record_service.db_manager",
        ):
            db_patch = patch(target, test_db)
            db_patch.start()
            self.addCleanup(db_patch.stop)
        get_decision_service.cache_clear()
        self.addCleanup(get_decision_service.cache_clear)
        reply_frequency_guard.clear()
        self.addCleanup(reply_frequency_guard.clear)
        self.context = Context.create_pinduoduo_context(
            content="你好", user_msg_type=ContextType.TEXT,
            shop_id="delivery-test-shop", user_id="seller", from_uid="buyer",
            msg_id="inbound-1", channel_type="pinduoduo",
        )
        self.metadata = {"shop_id": "delivery-test-shop", "user_id": "seller", "from_uid": "buyer"}
        policy_patch = patch("core.shop_reply_policy.automatic_reply_allowed",
                             side_effect=lambda shop, user: (shop, user) == ("delivery-test-shop", "seller"))
        policy_patch.start()
        self.addCleanup(policy_patch.stop)
        message_inbox_service.upsert_inbound(
            channel="pinduoduo", shop_id="delivery-test-shop", buyer_id="buyer",
            platform_message_id="inbound-1", message_content="你好",
        )
        self.deliveries = []
        deliveries = self.deliveries

        class PlatformSender:
            def send_text(self, buyer, text):
                deliveries.append((buyer, text))
                return {"success": True, "result": {"message": {"msg_id": "reply-1"}}}

        platform_patch = patch(
            "Channel.pinduoduo.utils.API.send_message.SendMessage", return_value=PlatformSender()
        )
        platform_patch.start()
        self.addCleanup(platform_patch.stop)
        self.handler = AIReplyHandler(bot=_ReplyBot())

    def test_delivered_reply_is_not_sent_again_when_success_logging_fails(self):
        def broken_log_sink(message):
            raise OSError("test-only log sink unavailable")

        sink_id = logger.add(
            broken_log_sink, catch=False,
            filter=lambda record: "AI回复发送成功" in record["message"],
        )
        self.addCleanup(logger.remove, sink_id)

        handled = asyncio.run(self.handler.handle(self.context, self.metadata))

        self.assertTrue(handled)
        self.assertEqual(self.deliveries, [("buyer", "您好，请问需要了解什么？")])
        snapshot = message_inbox_service.health_snapshot("delivery-test-shop")
        self.assertEqual(snapshot["sent_unverified"], 1)

    def _assert_jev_advice_preserves_reply(self, verdict):
        gate = JevGate(client=JevClient(enabled=False))
        fake_gate = SimpleNamespace(enabled=True, evaluate=AsyncMock(return_value=verdict),
                                    may_auto_send=gate.may_auto_send)
        regenerate = AsyncMock()
        with patch("Agent.CustomerAgent.custom.jev_gate.JevGate", return_value=fake_gate), \
                patch.object(self.handler, "_regenerate_with_jev", regenerate):
            handled = asyncio.run(self.handler.handle(self.context, self.metadata))
        self.assertTrue(handled)
        self.assertEqual(self.deliveries, [("buyer", "您好，请问需要了解什么？")])
        fake_gate.evaluate.assert_awaited_once()
        regenerate.assert_not_awaited()

    def test_high_risk_jev_is_advice_in_legacy_handler(self):
        self._assert_jev_advice_preserves_reply(JevVerdict(
            available=True, intent="refund", intent_conf=.99,
            can_auto_reply=.1, anger=1.5, refund_risk=.9))

    def test_unavailable_jev_keeps_legacy_handler_reply(self):
        self._assert_jev_advice_preserves_reply(JevVerdict(available=False, error="synthetic"))


if __name__ == "__main__":
    unittest.main()
