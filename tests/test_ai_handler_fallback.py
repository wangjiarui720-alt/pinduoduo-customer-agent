import asyncio
import unittest
from unittest.mock import AsyncMock, patch

from bridge.context import Context, ContextType
from Message.handlers.ai_handler import AIReplyHandler


class AIReplyFallbackTests(unittest.TestCase):
    def setUp(self):
        self.handler = AIReplyHandler(bot=object())
        # The production guard is intentionally process-wide; isolate unit
        # cases so a successful fallback in one test cannot suppress another.
        from core.reply_guard import reply_frequency_guard
        reply_frequency_guard.clear()
        # 人工待办写入真实库是历史污染源：降级路径不落库，仅断言状态。
        review_patch = patch("core.manual_review.enqueue_review", return_value=None)
        review_patch.start()
        self.addCleanup(review_patch.stop)
        self.context = Context.create_pinduoduo_context(
            content="请帮我查一下订单",
            user_msg_type=ContextType.TEXT,
            shop_id="shop-a",
            user_id="seller-a",
            from_uid="buyer-a",
            channel_type="pinduoduo",
        )
        self.metadata = {
            "shop_id": "shop-a",
            "user_id": "seller-a",
            "from_uid": "buyer-a",
        }
        policy_patch = patch("core.shop_reply_policy.automatic_reply_allowed",
                             side_effect=lambda shop, user: (shop, user) == ("shop-a", "seller-a"))
        policy_patch.start()
        self.addCleanup(policy_patch.stop)
        self.handler._record_shadow_result = AsyncMock()
        self.handler.log_message = AsyncMock()

    def test_fallback_false_result_is_unhandled_and_attempted_once(self):
        send_reply = AsyncMock(return_value=False)
        self.handler._send_reply = send_reply

        result = asyncio.run(self.handler._handle_fallback(
            self.context, self.metadata, fallback_reason="primary_send_failed"
        ))

        self.assertFalse(result)
        self.assertEqual(send_reply.await_count, 1)
        self.handler._record_shadow_result.assert_awaited_once_with(
            None, False, fallback=True, fallback_reason="primary_send_failed"
        )
        self.handler.log_message.assert_awaited_once()

    def test_fallback_exception_is_unhandled_and_not_retried(self):
        send_reply = AsyncMock(side_effect=TimeoutError("send timeout"))
        self.handler._send_reply = send_reply

        result = asyncio.run(self.handler._handle_fallback(
            self.context, self.metadata, fallback_reason="handler_exception"
        ))

        self.assertFalse(result)
        self.assertEqual(send_reply.await_count, 1)
        self.handler._record_shadow_result.assert_awaited_once_with(
            None, False, fallback=True, fallback_reason="handler_exception"
        )

    def test_success_is_not_failed_when_success_log_raises(self):
        self.handler._send_reply = AsyncMock(return_value=True)
        self.handler.log_message = AsyncMock(side_effect=RuntimeError("log unavailable"))

        result = asyncio.run(self.handler._handle_fallback(
            self.context, self.metadata, fallback_reason="empty_ai_reply"
        ))

        self.assertTrue(result)
        self.assertEqual(self.handler._send_reply.await_count, 1)
        self.handler._record_shadow_result.assert_awaited_once_with(
            None, True, fallback=True, fallback_reason="empty_ai_reply"
        )

    def test_primary_failure_releases_frequency_reservation_before_fallback(self):
        """A failed primary attempt must not suppress its explicit retry."""
        from core.reply_guard import reply_frequency_guard

        self.handler._get_ai_reply = AsyncMock(return_value="primary reply")
        # The first call is the primary send; the second is the fallback send.
        self.handler._send_reply = AsyncMock(side_effect=[False, True])

        result = asyncio.run(self.handler.handle(self.context, self.metadata))

        self.assertTrue(result)
        self.assertEqual(self.handler._send_reply.await_count, 2)
        # The fallback may reserve its own text, but a retry of the failed
        # primary reply must be admitted immediately.
        self.assertTrue(reply_frequency_guard.allow("shop-a", "buyer-a", "primary reply"))


if __name__ == "__main__":
    unittest.main()
