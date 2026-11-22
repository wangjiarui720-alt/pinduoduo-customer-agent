import asyncio
import unittest
from unittest.mock import AsyncMock, Mock, patch

from bridge.context import Context, ContextType
from Message.handlers.ai_handler import AIReplyHandler
from core.shop_reply_policy import automatic_reply_allowed as real_shop_reply_allowed


class AIReplyMessageIdTests(unittest.TestCase):
    def setUp(self):
        self.handler = AIReplyHandler(bot=object())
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

    def test_extracts_nested_platform_message_id_without_request_id(self):
        result = {
            "success": True,
            "request_id": "request-1",
            "result": {"message": {"msg_id": "reply-1"}},
        }
        self.assertEqual(self.handler._extract_reply_message_id(result), "reply-1")
        self.assertIsNone(
            self.handler._extract_reply_message_id({"success": True, "request_id": "request-1"})
        )

    def test_send_reply_keeps_id_from_sender_result(self):
        sender = Mock()
        sender.send_text.return_value = {
            "success": True,
            "result": {"message": {"msg_id": "reply-2"}},
        }
        with patch("Channel.pinduoduo.utils.API.send_message.SendMessage", return_value=sender):
            result = asyncio.run(self.handler._send_reply(self.context, "已为您查询", self.metadata))
        self.assertEqual(result, {"success": True, "reply_message_id": "reply-2"})

    def test_disabled_shop_does_not_send(self):
        sender = Mock()
        with patch("core.shop_reply_policy.automatic_reply_allowed", return_value=False), \
                patch("Channel.pinduoduo.utils.API.send_message.SendMessage", return_value=sender):
            result = asyncio.run(self.handler._send_reply(self.context, "测试回复", self.metadata))
        self.assertEqual(result["reason"], "shop_reply_paused")
        self.assertFalse(result["success"])
        sender.send_text.assert_not_called()

    def test_real_shop_policy_rejects_disabled_account(self):
        lookup = Mock(return_value={"auto_reply_enabled": False, "ai_enabled": True})
        self.assertFalse(real_shop_reply_allowed("shop-a", "seller-a", lookup=lookup))
        lookup.assert_called_once_with("pinduoduo", "shop-a", "seller-a")

    def test_fallback_writes_id_but_keeps_unverified_state(self):
        self.handler._send_reply = AsyncMock(
            return_value={"success": True, "reply_message_id": "reply-3"}
        )
        with patch("core.inbox_status.update_context_status") as update_status:
            result = asyncio.run(self.handler._handle_fallback(
                self.context, self.metadata, fallback_reason="empty_ai_reply"
            ))

        self.assertTrue(result)
        self.assertEqual(update_status.call_count, 1)
        self.assertEqual(update_status.call_args.kwargs["reply_status"], "SENT_UNVERIFIED")
        self.assertEqual(update_status.call_args.kwargs["reply_message_id"], "reply-3")

    def test_bool_sender_test_seam_remains_supported(self):
        self.assertEqual(self.handler._coerce_send_result(True), (True, None))
        self.assertEqual(self.handler._coerce_send_result(False), (False, None))


if __name__ == "__main__":
    unittest.main()
