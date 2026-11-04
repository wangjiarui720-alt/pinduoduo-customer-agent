import asyncio
import unittest

from bridge.context import Context, ContextType
from Message.core.queue import SimpleMessageQueue
from Message.models.queue_models import QueueConfig


class _QueueFullRace:
    def full(self):
        return False

    async def put(self, _wrapper):
        raise asyncio.QueueFull


class MessageQueueReliabilityTests(unittest.IsolatedAsyncioTestCase):
    @staticmethod
    def _context():
        return Context.create_pinduoduo_context(
            content="有没有运费险",
            msg_id="platform-msg-1",
            from_uid="buyer-1",
            shop_id="shop-1",
            user_id="seller-1",
            user_msg_type=ContextType.TEXT,
        )

    async def test_queue_full_race_does_not_poison_dedup_cache(self):
        queue = SimpleMessageQueue("test", QueueConfig(max_size=1))
        queue._queue = _QueueFullRace()

        with self.assertRaises(RuntimeError):
            await queue.put(self._context())
        self.assertEqual(queue._deduplication_cache, set())

        queue._queue = asyncio.Queue(maxsize=1)
        message_id = await queue.put(self._context())
        self.assertTrue(message_id)
        self.assertEqual(queue.size(), 1)


if __name__ == "__main__":
    unittest.main()
