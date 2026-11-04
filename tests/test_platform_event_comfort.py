# -*- coding: utf-8 -*-
"""平台事件自动安抚模块测试。"""
import os
import sys
import unittest
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from core.platform_event_comfort import (
    already_comforted_today,
    classify_platform_event,
    comfort_if_platform_event,
    comfort_text,
    record_comfort,
)


class PlatformEventComfortTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)

    def test_classify_events(self):
        self.assertEqual(classify_platform_event("退款成功通知"), "refund_done")
        self.assertEqual(classify_platform_event("退货商品已签收，请您尽快处理售后"), "return_signed")
        self.assertEqual(
            classify_platform_event("消费者反馈的订单问题，已为您创建为工单，请您及时跟进处理"),
            "ticket_created")
        self.assertEqual(classify_platform_event("[纠纷预警，请立即跟进]"), "dispute_warning")
        self.assertEqual(
            classify_platform_event("请尽快解决售后问题，避免平台介入退款"),
            "after_sales_urge")
        self.assertEqual(
            classify_platform_event("平台已帮您梳理售后问题，以便于您更好地解决"),
            "after_sales_sorted")
        self.assertIsNone(classify_platform_event("你好，什么时候发货"))
        self.assertIsNone(classify_platform_event(""))

    def test_platform_intervention_never_comforted(self):
        """平台接管类通知永不自动回复。"""
        self.assertIsNone(classify_platform_event("[平台主动介入]"))
        self.assertIsNone(classify_platform_event("平台暂时介入，为消费者提供售后方案"))
        self.assertIsNone(classify_platform_event("识别到您未解决消费者的问题，平台已介入为消费者提供售后方案"))
        self.assertIsNone(classify_platform_event("责任澄清单待处理"))
        self.assertIsNone(classify_platform_event("机器人已暂停接待"))

    def test_comfort_text_neutral_default(self):
        for category in ("refund_done", "return_signed", "ticket_created", "dispute_warning",
                         "after_sales_urge", "after_sales_sorted"):
            text = comfort_text(category)
            self.assertTrue(text)
            for banned in ("微信", "qq", "电话", "保证", "赔偿"):
                self.assertNotIn(banned, text.lower())

    def test_override_wins(self):
        with mock.patch("core.platform_event_comfort._load_overrides",
                        return_value={"refund_done": "自定义退款安抚"}):
            self.assertEqual(comfort_text("refund_done"), "自定义退款安抚")
        self.assertNotEqual(comfort_text("refund_done"), "自定义退款安抚")

    def test_invalid_buyer_uid_skipped(self):
        """广播类通知（uid=shop_id 或非数字）不发。"""
        with mock.patch("core.platform_event_comfort.LOG_PATH",
                        Path(self._tmp.name) / "comfort.jsonl"), \
             mock.patch("core.platform_event_comfort.OBSERVE_LOG",
                        Path(self._tmp.name) / "observe.jsonl"):
            self.assertIsNone(comfort_if_platform_event("退款成功通知", "348438542", "348438542"))
            self.assertIsNone(comfort_if_platform_event("退款成功通知", "348438542", ""))
            self.assertIsNone(comfort_if_platform_event("退款成功通知", "348438542", "system-1"))

    def test_daily_dedupe(self):
        """同买家同类别当天只发一次；不同类别互不影响。"""
        today = date.today().isoformat()
        with mock.patch("core.platform_event_comfort.LOG_PATH",
                        Path(self._tmp.name) / "comfort.jsonl"), \
             mock.patch("core.platform_event_comfort.OBSERVE_LOG",
                        Path(self._tmp.name) / "observe.jsonl"):
            record_comfort("111", "222", "refund_done", today=today)
            self.assertTrue(already_comforted_today("111", "222", "refund_done", today=today))
            self.assertFalse(already_comforted_today("111", "222", "return_signed", today=today))
            self.assertFalse(already_comforted_today("111", "333", "refund_done", today=today))
            self.assertIsNone(comfort_if_platform_event("退款成功通知", "111", "222"))
            self.assertTrue(comfort_if_platform_event("退款成功通知", "111", "444"))


if __name__ == "__main__":
    unittest.main()
