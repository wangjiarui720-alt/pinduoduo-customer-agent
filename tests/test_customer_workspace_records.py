import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock

from ui.customer_workspace import CustomerWorkspaceUI


class CustomerWorkspaceRecordTests(unittest.TestCase):
    def _record(self, row_id, role, content, age_seconds):
        return SimpleNamespace(
            id=row_id,
            role=role,
            content=content,
            created_at=datetime.now() - timedelta(seconds=age_seconds),
            shop_key="shop",
            customer_uid="buyer",
        )

    def test_duplicate_reconnect_event_is_hidden_but_later_repeat_is_kept(self):
        records = [
            self._record(4, "customer", "你好", 5),
            self._record(3, "customer", "你好", 5.4),
            self._record(2, "customer", "你好", 8),
        ]
        deduped = CustomerWorkspaceUI._dedupe_records(records)
        self.assertEqual([record.id for record in deduped], [4, 2])

    def test_pending_count_uses_latest_merchant_reply(self):
        records = [
            self._record(3, "customer", "第一条", 1),
            self._record(2, "assistant", "已回复", 2),
            self._record(1, "customer", "第二条", 3),
        ]
        ordered = CustomerWorkspaceUI._dedupe_records(records)
        self.assertEqual(CustomerWorkspaceUI._pending_count(ordered), 1)

    def test_structured_cards_and_images_have_readable_labels(self):
        card = '{"goods_name":"连衣裙","goods_price":"2530","goods_thumb_url":"https://img.pddpic.com/a.jpg"}'
        self.assertEqual(CustomerWorkspaceUI._display_content(card), "商品：连衣裙 · ¥25.30")
        self.assertEqual(
            CustomerWorkspaceUI._display_content('{"goods_thumb_url":"https://img.pddpic.com/a.jpg"}'),
            "[图片]",
        )
        self.assertEqual(
            CustomerWorkspaceUI._media_url('{"nested":{"goods_thumb_url":"https://img.pddpic.com/a.jpg"}}'),
            "https://img.pddpic.com/a.jpg",
        )

    def test_message_caption_distinguishes_sender_and_live_stream(self):
        customer = self._record(1, "customer", "你好", 10)
        customer.source = "websocket"
        caption, lane, live = CustomerWorkspaceUI._message_caption(customer, "测试店铺")
        self.assertIn("客户", caption)
        self.assertIn("实时", caption)
        self.assertEqual(lane, "customer")
        self.assertTrue(live)

        merchant = self._record(2, "human", "您好", 10)
        merchant.source = "chat_record"
        caption, lane, live = CustomerWorkspaceUI._message_caption(merchant, "测试店铺")
        self.assertIn("商家 · 人工客服", caption)
        self.assertIn("记录", caption)
        self.assertEqual(lane, "merchant")
        self.assertFalse(live)

    def test_stale_platform_stream_is_neutral_and_system_lane_is_distinct(self):
        stale = self._record(3, "customer", "你好", 600)
        stale.source = "websocket"
        label, state, live = CustomerWorkspaceUI._message_stream_state(stale)
        self.assertEqual(label, "已接收")
        self.assertEqual(state, "local")
        self.assertFalse(live)
        self.assertEqual(CustomerWorkspaceUI._message_role(SimpleNamespace(role="system")), "system")

    def test_message_caption_agrees_with_conversation_during_new_processing(self):
        record = self._record(11, "customer", "新咨询", 10)
        record.inbox_status = "PROCESSING"
        record.reply_status = "VERIFIED"
        caption, _, _ = CustomerWorkspaceUI._message_caption(record, "测试店铺")
        self.assertIn(CustomerWorkspaceUI._platform_sync_label([record]), caption)
        self.assertNotIn("平台已确认", caption)

    def test_message_caption_exposes_inbox_reply_state(self):
        cases = (
            ("SENT_UNVERIFIED", "发送待确认"),
            ("UNKNOWN_SEND_RESULT", "发送结果未知"),
            ("FAILED", "回复失败"),
            ("VERIFIED", "平台已确认"),
        )
        for reply_status, expected in cases:
            with self.subTest(reply_status=reply_status):
                record = self._record(10, "customer", "你好", 10)
                record.source = "websocket"
                record.reply_status = reply_status
                caption, lane, _ = CustomerWorkspaceUI._message_caption(record, "测试店铺")
                self.assertEqual(lane, "customer")
                self.assertIn(expected, caption)

        failed = self._record(11, "customer", "你好", 10)
        failed.source = "websocket"
        failed.inbox_status = "FAILED"
        caption, _, _ = CustomerWorkspaceUI._message_caption(failed, "测试店铺")
        self.assertIn("处理失败", caption)

    def test_platform_sync_label_uses_latest_confirmed_delivery_fact(self):
        verified = self._record(12, "customer", "已确认", 10)
        verified.reply_status = "VERIFIED"
        self.assertEqual(CustomerWorkspaceUI._platform_sync_label([verified]), "平台已确认")

        pending = self._record(13, "customer", "待确认", 10)
        pending.reply_status = "SENT_UNVERIFIED"
        self.assertEqual(CustomerWorkspaceUI._platform_sync_label([pending]), "待确认")

        failed = self._record(14, "customer", "失败", 10)
        failed.reply_status = "FAILED"
        self.assertEqual(CustomerWorkspaceUI._platform_sync_label([failed]), "回复失败")
        self.assertEqual(CustomerWorkspaceUI._platform_sync_label([]), "回复状态未知")

    def test_new_customer_message_does_not_inherit_older_confirmation(self):
        old = self._record(20, "customer", "旧消息", 40)
        old.reply_status = "VERIFIED"
        old.inbox_status = "REPLIED"
        new = self._record(21, "customer", "新消息", 5)
        new.reply_status = ""
        new.inbox_status = "RECEIVED"

        self.assertEqual(
            CustomerWorkspaceUI._platform_sync_label([old, new]),
            "待回复",
        )
        self.assertEqual(
            CustomerWorkspaceUI._conversation_status_label([old, new]),
            "待回复",
        )

    def test_status_signature_changes_when_only_delivery_state_changes(self):
        record = self._record(22, "customer", "同一条消息", 5)
        record.source = "websocket"
        record.inbox_status = "RECEIVED"
        record.reply_status = ""
        before = CustomerWorkspaceUI._records_signature([record])
        record.inbox_status = "REPLIED"
        record.reply_status = "SENT_UNVERIFIED"
        after = CustomerWorkspaceUI._records_signature([record])
        self.assertNotEqual(before, after)

    def test_system_notice_is_not_presented_as_unreplied_customer_message(self):
        notice = self._record(23, "system", "平台提醒：请及时跟进售后工单", 2)
        notice.inbox_status = "SKIPPED"
        self.assertEqual(
            CustomerWorkspaceUI._conversation_status_label([notice]),
            "系统通知",
        )

    def test_new_system_notice_preserves_customer_reply_outcome(self):
        notice = self._record(25, "system", "平台提醒：请及时跟进售后工单", 2)
        notice.inbox_status = "SKIPPED"
        customer = self._record(24, "customer", "请帮我查看售后进度", 10)
        cases = (
            ("RECEIVED", "", "待回复"),
            ("PROCESSING", "", "处理中"),
            ("RETRY", "", "待重试"),
            ("REPLIED", "SENT_UNVERIFIED", "待确认"),
            ("REPLIED", "UNKNOWN_SEND_RESULT", "结果未知"),
            ("REPLIED", "FAILED", "回复失败"),
            ("REPLIED", "VERIFIED", "平台已确认"),
        )
        for inbox_status, reply_status, expected in cases:
            with self.subTest(inbox_status=inbox_status, reply_status=reply_status):
                customer.inbox_status = inbox_status
                customer.reply_status = reply_status
                self.assertEqual(
                    CustomerWorkspaceUI._conversation_status_label([customer, notice]),
                    expected,
                )

    def test_conversation_header_uses_same_system_notice_status_as_list(self):
        notice = self._record(26, "system", "平台提醒：请及时跟进售后工单", 2)
        notice.inbox_status = "SKIPPED"
        target = SimpleNamespace(
            _shop_names={"shop": "测试店铺"},
            _safe_shop_name=CustomerWorkspaceUI._safe_shop_name,
            _safe_customer_name=CustomerWorkspaceUI._safe_customer_name,
            chat_title=Mock(),
            chat_info=Mock(),
            stream_status_badge=Mock(),
            avatar_label=Mock(),
        )

        CustomerWorkspaceUI._update_conversation_identity(
            target, ("shop", "buyer", "conversation-1"), [notice]
        )

        header_text = target.chat_info.setText.call_args.args[0]
        self.assertIn("回复状态：系统通知", header_text)

    def test_pending_count_is_scoped_to_platform_conversation(self):
        pending = {
            ("shop", "buyer", "conversation-a"): 2,
            ("shop", "buyer", "conversation-b"): 1,
        }
        self.assertEqual(
            CustomerWorkspaceUI._pending_count_for_conversation(
                pending, ("shop", "buyer", "conversation-a")
            ),
            2,
        )
        self.assertEqual(
            CustomerWorkspaceUI._pending_count_for_conversation(
                pending, ("shop", "buyer", "conversation-b")
            ),
            1,
        )
        self.assertIsNone(
            CustomerWorkspaceUI._pending_count_for_conversation(
                None, ("shop", "buyer", "conversation-a")
            )
        )


if __name__ == "__main__":
    unittest.main()
