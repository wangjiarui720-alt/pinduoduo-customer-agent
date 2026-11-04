"""含糊回复检测与人工复核队列回归测试。"""

import unittest
from unittest.mock import patch

from core.manual_review import (
    detect_vague_reply,
    enqueue_review,
    list_pending_reviews,
    pending_count,
    resolve_review,
    search_learned_replies,
    extract_image_urls,
    send_human_reply,
)


class VagueDetectTests(unittest.TestCase):
    def test_vague_reply_matches_strong_markers(self):
        """截图场景：页面没标 + 建议问客服 → 判定含糊。"""
        question = "腰头款式是什么样的？"
        reply = "页面没标腰头款式，您看下详情页腰头那一栏，或发截图我帮您确认。"
        is_vague, reason = detect_vague_reply(question, reply)
        self.assertTrue(is_vague)
        self.assertIn("vague", reason)

    def test_no_data_then_ask_customer_service_matches(self):
        question = "这款有腰头吗"
        reply = "详情页没写的话，这款腰头信息我这边确实没有，建议下单前问下客服确认哦。"
        is_vague, reason = detect_vague_reply(question, reply)
        self.assertTrue(is_vague)

    def test_image_not_received_matches(self):
        """买家发图 AI 收不到、反复让重发 → 判定无法直接回答。"""
        is_vague, _ = detect_vague_reply(
            "已经发了", "我这边确实没收到图片，您重新发一次试试。"
        )
        self.assertTrue(is_vague)
        is_vague2, _ = detect_vague_reply(
            "发了两遍了", "我这边还是没显示出来，可能是图片没发送成功。"
        )
        self.assertTrue(is_vague2)

    def test_cannot_verify_matches(self):
        """现金活动核实不到 → 判定含糊。"""
        is_vague, _ = detect_vague_reply(
            "那就现金吧", "现金活动我这边核实不到，您说下是在哪看到的，我帮您确认。"
        )
        self.assertTrue(is_vague)

    def test_color_not_marked_matches(self):
        """买家要正红色、AI 反复索要截图 → 三条回复都应判定含糊。"""
        is_vague, _ = detect_vague_reply(
            "我要正红色",
            "颜色这块页面没标注具体色号，标题写的是红色。您方便发下详情页颜色那栏截图吗？我帮您确认。",
        )
        self.assertTrue(is_vague)
        is_vague2, _ = detect_vague_reply(
            "我要正红色",
            "页面没标具体色号，标题只写红色，您发下详情页颜色栏截图，我帮您看。",
        )
        self.assertTrue(is_vague2)
        is_vague3, _ = detect_vague_reply(
            "我要正红色",
            "页面确实没标色号，我这边没法确认是不是正红。您看这样行吗：①发详情页颜色栏截图我帮您看 ②先拍下，不满意走七天无理由退。",
        )
        self.assertTrue(is_vague3)

    def test_normal_help_look_not_marked(self):
        """正常“帮您看一下”不误报。"""
        is_vague, _ = detect_vague_reply(
            "这个可以吗", "亲，您说的这个我帮您看一下哦～"
        )
        self.assertFalse(is_vague)

    def test_empty_promise_matches(self):
        reply = "帮您问下，有结果回复您～"
        self.assertTrue(detect_vague_reply("材质", reply)[0])

    def test_normal_reply_not_marked(self):
        """正常直接回答不得误判为含糊。"""
        reply = "亲，这款面料是涤纶（聚酯纤维）的哦，不透不闷，好打理～"
        is_vague, _ = detect_vague_reply("什么材质", reply)
        self.assertFalse(is_vague)

    def test_default_size_not_marked(self):
        """默认衣长口径带“以详情页尺码表为准”属于正常补充，不触发。"""
        reply = "亲，这款短款衣长约 52-56cm，以详情页尺码表为准哦～"
        is_vague, _ = detect_vague_reply("衣长多少", reply)
        self.assertFalse(is_vague)

    def test_fallback_always_marked(self):
        self.assertTrue(detect_vague_reply("x", "备用话术", fallback=True)[0])

    def test_empty_reply_marked(self):
        self.assertTrue(detect_vague_reply("x", "")[0])


class _MemoryDbMixin:
    """把 manual_review 的 DB 指向内存 SQLite。"""

    engine = None

    def setUp(self):
        from sqlalchemy import create_engine
        from database.models import Base
        from unittest.mock import Mock

        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        fake_db = Mock()
        fake_db.engine = self.engine
        patcher = patch("database.db_manager.get_db_manager", return_value=fake_db)
        self.addCleanup(patcher.stop)
        patcher.start()


class ReviewQueueTests(_MemoryDbMixin, unittest.TestCase):
    def test_enqueue_list_resolve_learn(self):
        rid = enqueue_review(
            shop_id="849168409",
            buyer_uid="buyer-1",
            question="腰头款式是什么样的？",
            ai_reply="页面没标腰头款式，建议下单前问下客服确认哦。",
            reason="vague:xxx",
            shop_name="纱纱衣服女装店",
        )
        self.assertIsNotNone(rid)
        self.assertEqual(pending_count(), 1)
        rows = list_pending_reviews()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["question"], "腰头款式是什么样的？")

        ok = resolve_review(rid, "亲，这款腰头是松紧带设计的哦，可以拉伸～")
        self.assertTrue(ok)
        self.assertEqual(pending_count(), 0)

        learned = search_learned_replies("849168409", "腰头款式是什么样")
        self.assertTrue(learned)
        self.assertEqual(learned[0]["human_reply"], "亲，这款腰头是松紧带设计的哦，可以拉伸～")

    def test_enqueue_dedup_same_pending_question(self):
        rid1 = enqueue_review("shop-a", "buyer-1", "这款什么材质", "含糊", "vague:x")
        rid2 = enqueue_review("shop-a", "buyer-1", "这款什么材质", "含糊", "vague:x")
        self.assertIsNotNone(rid1)
        self.assertIsNone(rid2)
        self.assertEqual(pending_count(), 1)

    def test_search_learned_ignores_pending_and_other_shops(self):
        enqueue_review("shop-a", "b1", "腰头款式", "含糊", "vague:x")
        rid2 = enqueue_review("shop-a", "b2", "有别的颜色吗", "含糊", "vague:x")
        resolve_review(rid2, "有黑色和白色的哦")
        enqueue_review("shop-b", "b3", "腰头款式", "含糊", "vague:x")

        # pending 未处理不参与学习；shop-b 案例不属于 shop-a；
        # 相似 query 命中已处理案例
        learned_a = search_learned_replies("shop-a", "别的颜色")
        self.assertEqual(len(learned_a), 1)
        self.assertEqual(learned_a[0]["human_reply"], "有黑色和白色的哦")
        # 不相似的问题不命中
        self.assertEqual(search_learned_replies("shop-a", "发货时间"), [])

    def test_search_no_match(self):
        self.assertEqual(search_learned_replies("shop-x", "完全没有相关的问题词"), [])


class ImageUrlExtractTests(unittest.TestCase):
    def test_extract_nested_urls(self):
        payload = {
            "url": ["https://p1.example.com/a.jpg", "https://p2.example.com/b.jpg"],
            "name": "商品图 https://p3.example.com/c.jpg",
        }
        urls = extract_image_urls(payload)
        self.assertEqual(len(urls), 3)
        self.assertTrue(all(u.startswith("http") for u in urls))

    def test_extract_plain_string_url(self):
        self.assertEqual(
            extract_image_urls("https://img.example.com/x.png"),
            ["https://img.example.com/x.png"],
        )

    def test_no_url_returns_empty(self):
        self.assertEqual(extract_image_urls({"content": "无链接"}), [])

    def test_malformed_payload_no_crash(self):
        self.assertEqual(extract_image_urls(None), [])
        self.assertEqual(extract_image_urls(12345), [])


class SendHumanReplyTests(_MemoryDbMixin, unittest.TestCase):
    def _mock_send(self, result):
        from unittest.mock import MagicMock
        patcher_account = patch(
            "database.db_manager.db_manager.get_all_accounts_with_details",
            return_value=[{"shop_id": "849168409", "user_id": "user-99"}],
        )
        patcher_account.start()
        self.addCleanup(patcher_account.stop)
        patcher_send = patch(
            "Channel.pinduoduo.utils.API.send_message.SendMessage"
        )
        mock_cls = patcher_send.start()
        self.addCleanup(patcher_send.stop)
        mock_sender = mock_cls.return_value
        mock_sender.send_text.return_value = result
        return mock_sender

    def test_send_success_marks_handled_and_learned(self):
        rid = enqueue_review(
            "849168409", "buyer-1", "腰头款式是什么样的？", "含糊", "vague:x", shop_name="测试店"
        )
        self._mock_send({"success": True, "msg_id": "msg-1"})
        ok, message = send_human_reply(rid, "亲，这款腰头是松紧带设计的哦～")
        self.assertTrue(ok)
        self.assertIn("已发送", message)
        self.assertEqual(pending_count(), 0)
        learned = search_learned_replies("849168409", "腰头款式")
        self.assertTrue(learned)
        self.assertEqual(learned[0]["human_reply"], "亲，这款腰头是松紧带设计的哦～")

    def test_send_failure_keeps_pending(self):
        rid = enqueue_review("849168409", "buyer-2", "有别的颜色吗", "含糊", "vague:x")
        self._mock_send({"success": False, "error": "超时"})
        ok, message = send_human_reply(rid, "有黑色和白色的哦")
        self.assertFalse(ok)
        self.assertIn("失败", message)
        self.assertEqual(pending_count(), 1)

    def test_empty_reply_rejected(self):
        rid = enqueue_review("849168409", "buyer-3", "尺码", "含糊", "vague:x")
        ok, message = send_human_reply(rid, "   ")
        self.assertFalse(ok)
        self.assertIn("为空", message)

    def test_no_account_returns_clear_error(self):
        rid = enqueue_review("849168409", "buyer-4", "衣长", "含糊", "vague:x")
        patcher = patch("database.db_manager.db_manager.get_all_accounts_with_details", return_value=[])
        patcher.start()
        self.addCleanup(patcher.stop)
        ok, message = send_human_reply(rid, "短款52-56cm")
        self.assertFalse(ok)
        self.assertIn("未找到店铺", message)


if __name__ == "__main__":
    unittest.main()
