import asyncio
import logging
import unittest
from unittest.mock import patch

from bridge.context import Context, ContextType
from Channel.pinduoduo.core.pdd_message_handler import MessageHandlerMixin


class _Handler(MessageHandlerMixin):
    def __init__(self):
        self.logger = logging.getLogger("test-pdd-message-handler")


def _context(context_type: ContextType, content: str = "") -> Context:
    return Context.create_pinduoduo_context(
        content=content,
        msg_id=f"msg-{context_type.value}",
        from_uid="buyer-1",
        shop_id="shop-1",
        user_id="seller-1",
        user_msg_type=context_type,
    )


class PddMessageHandlerCardDebounceTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.handler = _Handler()
        # Keep tasks pending during the assertions; this test exercises the
        # buffer policy without putting messages into the global queue.
        self.handler.QUEUE_DEBOUNCE_SECONDS = 60.0
        self.handler.CARD_ONLY_DEBOUNCE_SECONDS = 60.0

    async def asyncTearDown(self):
        for buffer in getattr(self.handler, "_pdd_reply_buffers", {}).values():
            task = buffer.get("task")
            if task and not task.done():
                task.cancel()
        await asyncio.sleep(0)

    async def test_card_before_text_is_merged_into_one_pending_turn(self):
        await self.handler._queue_message_with_debounce(
            "queue", _context(ContextType.GOODS_INQUIRY, '{"goods_id": 1}')
        )
        await self.handler._queue_message_with_debounce(
            "queue", _context(ContextType.TEXT, "L可以穿到多少斤")
        )
        with patch("core.inbox_status.update_context_status", return_value=1) as update_status:
            await self.handler._queue_message_with_debounce(
                "queue", _context(ContextType.GOODS_INQUIRY, '{"goods_id": 1}')
            )
            update_status.assert_called_once()

        buffers = self.handler._pdd_reply_buffers
        self.assertEqual(len(buffers), 1)
        self.assertEqual(len(next(iter(buffers.values()))["contexts"]), 2)

    async def test_trailing_card_after_text_does_not_create_second_turn(self):
        await self.handler._queue_message_with_debounce(
            "queue", _context(ContextType.TEXT, "测试同步123")
        )
        self.handler._pdd_recent_goods_context[
            self.handler._conversation_key("queue", _context(ContextType.TEXT, "测试同步123"))
        ] = ("id:1", "Synthetic product context", asyncio.get_running_loop().time())
        with patch("core.inbox_status.update_context_status", return_value=1) as update_status:
            await self.handler._queue_message_with_debounce(
                "queue", _context(ContextType.GOODS_INQUIRY, '{"goods_id": 1}')
            )
            update_status.assert_called_once()

        buffers = self.handler._pdd_reply_buffers
        self.assertEqual(len(buffers), 1)
        self.assertEqual(len(next(iter(buffers.values()))["contexts"]), 1)
        self.assertEqual(next(iter(buffers.values()))["contexts"][0].type, ContextType.TEXT)

    async def test_new_product_card_after_text_is_not_suppressed(self):
        text = _context(ContextType.TEXT, "我还想看另一款")
        await self.handler._queue_message_with_debounce("queue", text)
        await self.handler._queue_message_with_debounce(
            "queue", _context(ContextType.GOODS_INQUIRY, '{"goods_id": 2}')
        )

        buffers = self.handler._pdd_reply_buffers
        self.assertEqual(len(next(iter(buffers.values()))["contexts"]), 2)

    async def test_new_variant_of_same_goods_is_not_suppressed(self):
        text = _context(ContextType.TEXT, "换个尺码")
        await self.handler._queue_message_with_debounce("queue", text)
        key = self.handler._conversation_key("queue", text)
        self.handler._pdd_recent_goods_context[key] = ("id:1|variant:{\"spec\":\"黑色-L\"}", "Synthetic product variant", asyncio.get_running_loop().time())
        card = _context(ContextType.GOODS_INQUIRY, '{"goods_id": 1, "spec": "白色-M"}')
        await self.handler._queue_message_with_debounce("queue", card)

        buffers = self.handler._pdd_reply_buffers
        self.assertEqual(len(next(iter(buffers.values()))["contexts"]), 2)

    def test_order_card_is_not_treated_as_card_only(self):
        self.assertTrue(self.handler._is_card_only_context(_context(ContextType.GOODS_CARD)))
        self.assertFalse(self.handler._is_card_only_context(_context(ContextType.ORDER_INFO)))

    def test_text_raw_payload_can_carry_goods_identity(self):
        context = _context(ContextType.TEXT, "尺码怎么选")
        kwargs = context.kwargs.model_copy(update={
            "raw_data": {"message": {"info": {"data": {"goodsID": 123}}}}
        })
        context = context.model_copy(update={"kwargs": kwargs})
        self.assertEqual(self.handler._context_goods_key(context), "id:123")


if __name__ == "__main__":
    unittest.main()
