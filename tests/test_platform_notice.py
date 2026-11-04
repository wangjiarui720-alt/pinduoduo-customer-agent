# -*- coding: utf-8 -*-
"""平台事件安抚 v2：共享词表 + 新类别 + 学习过滤加固。"""
import os
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.platform_event_comfort import (
    classify_platform_event,
    comfort_if_platform_event,
    record_comfort,
)
from core.platform_notice import is_platform_notice


class SharedNoticeTableTests(unittest.TestCase):
    def test_event_texts_are_not_buyer_questions(self):
        """历史 SKIPPED 审计发现的事件文本全部命中通知词表，不得流入学习。"""
        samples = (
            "请尽快解决售后问题，避免平台介入退款",
            "平台已帮您梳理售后问题，以便于您更好地解决",
            "机器人未找到对应的回复，点击添加",
            "该问题机器人没有答案，点此一键添加",
            "当前机器人回复可能不充分，请您核实并按需补充",
            "消费者咨询重要售后问题，本次会话机器人不再回复，请及时跟进",
            "消费者近期咨询过重要售后问题，机器人担心回答不好，本次会话机器人不再回复，请及时跟进",
            "您接待过此消费者，为避免插嘴、抢答，机器人已暂停接待，>>点此【立即恢复接待】<<",
            "消费者核对订单信息后，反馈收到商品与下单款式不一致，请商家核实商品是否发错",
            "识别到消费者可能反馈商品质量问题，请及时跟进。",
            "疑似发错商品，请及时跟进",
            "消费者对商品不满意，请及时跟进",
            "消费者催促您，请尽快回复！",
            "该订单为新疆中转订单，商家只需发货至中转仓",
            "对方撤回了一条消息",
            "识别到您未解决消费者的问题，平台已介入为消费者提供售后方案",
            "平台暂时介入，为消费者提供售后方案",
            "不支持的消息类型: system_push",
        )
        for text in samples:
            self.assertTrue(is_platform_notice(text), f"应命中通知词表: {text}")

    def test_buyer_questions_not_blocked(self):
        """买家正常消息不得被通知词表误伤。"""
        for text in (
            "你好，什么时候发货",
            "有紫色的吗",
            "你发错商品了吧",
            "衣服质量怎么样呀",
            "麻烦快点发货，催一下",
            "退款什么时候到账",
        ):
            self.assertFalse(is_platform_notice(text), f"误伤买家消息: {text}")

    def test_legacy_system_push_kept(self):
        """原有两类拦截口径保持。"""
        self.assertTrue(is_platform_notice("不支持的消息类型"))
        self.assertTrue(is_platform_notice('{"user_id": null}'))
        self.assertTrue(is_platform_notice("已为您创建为工单"))


class ComfortV2Tests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._comfort_log = Path(self._tmp.name) / "comfort.jsonl"
        self._observe_log = Path(self._tmp.name) / "observe.jsonl"

    def test_new_categories(self):
        self.assertEqual(
            classify_platform_event("请尽快解决售后问题，避免平台介入退款"), "after_sales_urge")
        self.assertEqual(
            classify_platform_event("平台已帮您梳理售后问题"), "after_sales_sorted")

    def test_temporary_intervention_never_comforted(self):
        """「平台暂时介入」属于平台接管，永不自动安抚。"""
        self.assertIsNone(classify_platform_event("平台暂时介入，为消费者提供售后方案"))
        self.assertIsNone(
            classify_platform_event("识别到您未解决消费者的问题，平台已介入为消费者提供售后方案"))

    def test_intervention_not_shadowed_by_urge(self):
        """「避免平台介入退款」不含「平台已介入」，正常走安抚。"""
        self.assertEqual(
            classify_platform_event("请尽快解决售后问题，避免平台介入退款"), "after_sales_urge")

    def test_dedupe_still_works_for_new_categories(self):
        today = date.today().isoformat()
        with mock.patch("core.platform_event_comfort.LOG_PATH", self._comfort_log), \
             mock.patch("core.platform_event_comfort.OBSERVE_LOG", self._observe_log):
            record_comfort("900", "901", "after_sales_urge", today=today)
            self.assertIsNone(
                comfort_if_platform_event("请尽快解决售后问题，避免平台介入退款", "900", "901"))


if __name__ == "__main__":
    unittest.main()
