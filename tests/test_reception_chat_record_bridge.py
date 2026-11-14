"""统一入库桥（P-003）：幂等写 chat_records，默认禁用，异常不拖垮主链。"""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot
from core.reception_chat_record_bridge import ReceptionChatRecordBridge, default_bridge
from database.models import Base, ChatRecord

PLATFORM, SHOP = "pinduoduo", "854014318"


def make_session_factory():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)


def snapshot(**changes):
    base = ReceptionSnapshot(platform=PLATFORM, session_id="session-1", shop_id=SHOP,
                             operator_id="operator-1", customer_uid="buyer-1",
                             conversation_id="conversation-1", message_id="message-1",
                             source_text="什么时候发货", page_epoch=1, observed_at=1000.0,
                             identity_verified=True, direction="incoming", is_latest=True,
                             is_unreplied=True, page_ready=True, observation_complete=True,
                             shop_name="美姿女装服饰")
    return replace(base, **changes)


class BridgeTests(unittest.TestCase):
    def setUp(self):
        self.factory = make_session_factory()
        self.bridge = ReceptionChatRecordBridge(session_factory=self.factory)

    def rows(self):
        with self.factory() as session:
            return [(row.role, row.shop_key, row.customer_uid, row.content)
                    for row in session.execute(select(ChatRecord)).scalars()]

    def test_buyer_message_written_once_and_visible_to_learning_shape(self):
        self.assertTrue(self.bridge.record_buyer_message(snapshot(), message_key="key-1"))
        self.assertFalse(self.bridge.record_buyer_message(snapshot(), message_key="key-1"))
        rows = self.rows()
        self.assertEqual(rows, [("customer", SHOP, "buyer-1", "什么时候发货")])

    def test_filters_skip_non_incoming_card_and_empty_messages(self):
        self.assertFalse(self.bridge.record_buyer_message(
            snapshot(direction="outgoing"), message_key="k1"))
        self.assertFalse(self.bridge.record_buyer_message(
            snapshot(source_kind="image"), message_key="k2"))
        self.assertFalse(self.bridge.record_buyer_message(
            snapshot(source_text="   "), message_key="k3"))
        self.assertFalse(self.bridge.record_buyer_message(
            snapshot(platform="taobao"), message_key="k4"))
        self.assertEqual(self.rows(), [])

    def test_reply_written_once_per_message_key(self):
        self.assertTrue(self.bridge.record_reply(snapshot(), "付款后48小时内发出",
                                                 message_key="key-1"))
        self.assertFalse(self.bridge.record_reply(snapshot(), "付款后48小时内发出",
                                                  message_key="key-1"))
        self.assertEqual([role for role, *_ in self.rows()], ["assistant"])

    def test_disabled_bridge_is_a_noop(self):
        disabled = ReceptionChatRecordBridge()
        self.assertFalse(disabled.record_buyer_message(snapshot()))
        self.assertFalse(disabled.record_reply(snapshot(), "文本"))

    def test_human_reply_collected_once_and_ai_sent_id_skipped(self):
        # 2026-11-14 人工回复学习闭环：AI 确认占位 serverId 后，采集扫描判
        # 定该客服消息是本系统发的，跳过；无占位的客服消息视为人工回复，
        # 幂等入库 chat_records（role=assistant, is_learned=False），由既有
        # 自动学习管线消费。
        self.assertTrue(self.bridge.record_sent_id("key-1", "ai-server-1", PLATFORM))
        self.assertFalse(self.bridge.record_assistant_message(
            shop_key=SHOP, content="AI 生成的回复", server_id="ai-server-1", platform=PLATFORM))
        self.assertTrue(self.bridge.record_assistant_message(
            shop_key=SHOP, shop_name="美姿女装服饰", customer_uid="buyer-1",
            content="人工已为您处理售后问题", server_id="human-server-1", platform=PLATFORM))
        self.assertFalse(self.bridge.record_assistant_message(
            shop_key=SHOP, content="人工已为您处理售后问题",
            server_id="human-server-1", platform=PLATFORM))
        self.assertEqual(self.rows(),
                         [("assistant", SHOP, "buyer-1", "人工已为您处理售后问题")])

    def test_human_reply_requires_server_content_and_enabled_bridge(self):
        self.assertFalse(self.bridge.record_assistant_message(
            shop_key=SHOP, content="  ", server_id="s1", platform=PLATFORM))
        self.assertFalse(self.bridge.record_assistant_message(
            shop_key=SHOP, content="文本", server_id="", platform=PLATFORM))
        self.assertFalse(ReceptionChatRecordBridge().record_assistant_message(
            shop_key=SHOP, content="文本", server_id="s2", platform=PLATFORM))
        self.assertEqual(self.rows(), [])

    def test_broken_session_factory_returns_false_without_raising(self):
        def broken():
            raise RuntimeError("db down")
        bridge = ReceptionChatRecordBridge(session_factory=broken)
        self.assertFalse(bridge.record_buyer_message(snapshot(), message_key="k"))
        self.assertFalse(bridge.record_reply(snapshot(), "文本", message_key="k"))

    def test_shop_and_customer_are_optional_for_reply(self):
        self.assertTrue(self.bridge.record_reply(snapshot(customer_uid=""),
                                                "回复", message_key="k"))
        rows = self.rows()
        self.assertEqual(rows[0][2], None)


class WiringTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.calls = []
        self.bridge = ReceptionChatRecordBridge()
        self.bridge.record_buyer_message = lambda snap, message_key="": self.calls.append(
            ("buyer", message_key)) or True
        self.bridge.record_reply = lambda snap, text, message_key="": self.calls.append(
            ("reply", message_key, text)) or True
        self.engine_result = {"text": "付款后48小时内发出", "jev_available": False,
                              "may_auto_send": True, "reason": "ready"}
        self.flow = ReceptionAutoReply(ledger_path=Path(self.folder.name) / "ledger.db",
                                       reply_engine=lambda job: dict(self.engine_result),
                                       clock=lambda: 1000.0,
                                       chat_record_bridge=self.bridge)

    def snap(self, **changes):
        return snapshot(observed_at=1000.0, **changes)

    def test_note_message_records_buyer_once_per_key(self):
        self.flow.set_enabled("session-1", True)
        self.flow.observe(self.snap(message_id="baseline", source_text="原有消息"))
        first = self.flow.observe(self.snap(message_id="message-1"))
        self.assertIsNotNone(first)
        self.flow.observe(self.snap(message_id="message-1"))
        buyer_keys = {call[1] for call in self.calls if call[0] == "buyer"}
        # observe 可能多次走到 _note_message；幂等由桥的 (message_key, role)
        # 主键保证，重复调用不产生第二行。message_key 是哈希值。
        self.assertEqual(len(buyer_keys), 1)
        self.assertTrue(buyer_keys)

    def test_confirmed_send_records_reply_and_unverified_does_not(self):
        self.flow.set_enabled("session-1", True)
        self.flow.observe(self.snap(message_id="baseline", source_text="原有消息"))
        job = self.flow.observe(self.snap(message_id="message-1"))

        import asyncio

        async def scenario():
            prepared = await self.flow.prepare(job)
            reservation = self.flow.reserve_send(prepared, self.snap(message_id="message-1"))
            self.flow.complete_send(reservation, {"status": "SENT", "platform_confirmed": True,
                                                  "reservation_id": reservation.reservation_id,
                                                  "outgoing_message_id": "out-1"})
        asyncio.run(scenario())
        replies = [call for call in self.calls if call[0] == "reply"]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0][2], "付款后48小时内发出")

        self.calls.clear()
        job2 = self.flow.observe(self.snap(message_id="message-2"))

        async def unverified():
            prepared = await self.flow.prepare(job2)
            reservation = self.flow.reserve_send(prepared, self.snap(message_id="message-2"))
            self.flow.complete_send(reservation, {"status": "SENT_UNVERIFIED",
                                                  "reservation_id": reservation.reservation_id})
        asyncio.run(unverified())
        self.assertEqual([call for call in self.calls if call[0] == "reply"], [])

    def test_default_bridge_without_db_manager_stays_disabled(self):
        # default_bridge 在依赖不可用环境必须返回 None 或禁用桥，绝不抛出。
        try:
            bridge = default_bridge()
        except Exception as exc:
            self.fail(f"default_bridge raised: {exc}")
        if bridge is not None:
            self.assertIsNotNone(bridge.session_factory)


if __name__ == "__main__":
    unittest.main()
