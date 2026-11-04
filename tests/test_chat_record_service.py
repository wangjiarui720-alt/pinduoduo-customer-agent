# -*- coding: utf-8 -*-
"""第一阶段新增 ChatRecordService 的针对性测试。

使用一次性临时数据库，不触碰生产数据；不依赖网络与 GUI。
"""
import os
import sys
import tempfile
import unittest

PROJECT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


class ChatRecordServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp(prefix="pdd_chat_record_test_")
        cls._old_cwd = os.getcwd()
        os.chdir(cls._tmp)
        sys.path.insert(0, PROJECT)
        os.environ.setdefault("PYTHONPYCACHEPREFIX", cls._tmp)

        from core.di_container import configure_standard_services
        configure_standard_services(None)

        from database.chat_record_service import ChatRecordService
        cls.service = ChatRecordService()

    @classmethod
    def tearDownClass(cls):
        os.chdir(cls._old_cwd)

    def tearDown(self):
        self.service.clear_records("shop_test")

    def test_event_between_question_and_human_reply(self):
        """平台事件夹在真问题与人工回复之间，人工答案仍被学到。

        「退款成功通知」是平台通知不是买家提问；它插在 customer(问题)
        与 assistant(人工兜底回复) 之间时应被透明移除，前后真实消息
        正常配对——人工兜底回复必须进案例库（降人工介入率的学习闭环）。
        """
        add = self.service.add_record
        self.assertTrue(add("shop_test", "测试店铺", "uid_ev", "customer", "这件衣服有货吗"))
        self.assertTrue(add("shop_test", "测试店铺", "uid_ev", "customer", "退款成功通知"))
        self.assertTrue(add("shop_test", "测试店铺", "uid_ev", "assistant",
                            "有货的，现在下单当天就能给您发货"))
        pairs, processed = self.service.consume_learnable_pairs("shop_test")
        self.assertEqual(len(pairs), 1)
        self.assertIn("有货", pairs[0]["question"])
        self.assertIn("有货", pairs[0]["answer"])
        # 成功配对的问答对带 record_ids 由调用方标记；事件记录随同轮出窗。
        self.assertEqual(len(pairs[0]["record_ids"]), 2)
        self.assertEqual(len(processed), 1)

    def test_add_and_list_records(self):
        self.assertTrue(
            self.service.add_record("shop_test", "测试店铺", "uid_1", "customer", "这件有货吗")
        )
        self.assertTrue(
            self.service.add_record("shop_test", "测试店铺", "uid_1", "assistant", "亲，有货的哈")
        )
        records = self.service.list_records(shop_key="shop_test")
        self.assertEqual(len(records), 2)

    def test_empty_content_is_ignored(self):
        self.assertFalse(
            self.service.add_record("shop_test", "测试店铺", "uid_1", "customer", "   ")
        )

    def test_learnable_pairs(self):
        self.service.add_record("shop_test", "测试店铺", "uid_a", "customer", "能便宜点吗")
        self.service.add_record("shop_test", "测试店铺", "uid_a", "assistant", "亲，已经是活动价了哈")
        # 中间插入不同买家，不应被错误配对
        self.service.add_record("shop_test", "测试店铺", "uid_b", "customer", "什么时候发货")
        self.service.add_record("shop_test", "测试店铺", "uid_a", "assistant", "嗯好的")

        pairs = self.service.get_learnable_pairs("shop_test")
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["question"], "能便宜点吗")
        self.assertEqual(pairs[0]["answer"], "亲，已经是活动价了哈")

    def test_mark_learned_and_clear(self):
        self.service.add_record("shop_test", "测试店铺", "uid_a", "customer", "在吗")
        self.service.add_record("shop_test", "测试店铺", "uid_a", "assistant", "在的亲")
        pairs = self.service.get_learnable_pairs("shop_test")
        self.assertEqual(self.service.mark_learned(pairs[0]["record_ids"]), 2)
        self.assertEqual(len(self.service.get_learnable_pairs("shop_test")), 0)
        self.assertEqual(self.service.clear_records("shop_test"), 2)

    def test_consume_rejects_json_and_keeps_window_moving(self):
        """回执/图片 JSON 不是买家提问，且被拒后必须出窗，否则学习饥饿。"""
        self.service.add_record(
            "shop_test", "测试店铺", "uid_a", "customer",
            '{"uid": "854014318", "result": "ok", "status": 1}')
        self.service.add_record("shop_test", "测试店铺", "uid_a", "customer", "有货吗")
        self.service.add_record("shop_test", "测试店铺", "uid_a", "assistant", "有货的亲")

        pairs, processed = self.service.consume_learnable_pairs("shop_test")
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["question"], "有货吗")
        self.assertEqual(len(processed), 1)  # 只有回执被判定为已处理

        self.service.mark_learned(processed)
        # 窗口已推进：再扫仍能看到同一问答（未标记 learned），不再重复报回执
        pairs2, processed2 = self.service.consume_learnable_pairs("shop_test")
        self.assertEqual(len(pairs2), 1)
        self.assertEqual(processed2, [])

    def test_consume_marks_all_unpairable_records(self):
        """落单 customer / human / 尾部记录都要出窗，窗口才能永远前进。"""
        self.service.add_record("shop_test", "测试店铺", "uid_a", "customer", "你好")
        self.service.add_record("shop_test", "测试店铺", "uid_b", "customer", "在吗")
        self.service.add_record("shop_test", "测试店铺", "uid_b", "human", "您好，人工客服")
        self.service.add_record("shop_test", "测试店铺", "uid_b", "customer", "有运费险吗")

        pairs, processed = self.service.consume_learnable_pairs("shop_test")
        self.assertEqual(pairs, [])
        self.assertEqual(len(processed), 4)

    def test_consume_rejects_ack_question_and_meta_leak_answer(self):
        """纯确认问句、内部措辞泄漏的答案都要整对出窗。"""
        self.service.add_record("shop_test", "测试店铺", "uid_a", "customer", "好的")
        self.service.add_record("shop_test", "测试店铺", "uid_a", "assistant", "亲，白色S码拍下就行")
        self.service.add_record("shop_test", "测试店铺", "uid_b", "customer", "袖口这里没做好")
        self.service.add_record(
            "shop_test", "测试店铺", "uid_b", "assistant",
            "客户反馈做工问题，先安抚并了解具体部位。 亲，抱歉让您不满意。")
        self.service.add_record("shop_test", "测试店铺", "uid_c", "customer", "什么面料")
        self.service.add_record("shop_test", "测试店铺", "uid_c", "assistant", "涤纶面料，也就是聚酯纤维。")

        pairs, processed = self.service.consume_learnable_pairs("shop_test")
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["question"], "什么面料")
        self.assertEqual(len(processed), 4)

    def test_consume_rejects_system_push(self):
        """平台系统推送被记成买家消息（2026-11-04 真实流量），不能进学习。"""
        self.service.add_record(
            "shop_test", "测试店铺", "uid_a", "customer",
            "不支持的消息类型: system_push")
        self.service.add_record("shop_test", "测试店铺", "uid_a", "assistant", "现货48小时内发出")
        self.service.add_record("shop_test", "测试店铺", "uid_b", "customer", "衣长多少")
        # system_push 出窗；「衣长多少」落单（无 assistant 配对）也出窗
        pairs, processed = self.service.consume_learnable_pairs("shop_test")
        self.assertEqual(pairs, [])
        self.assertEqual(len(processed), 3)
        self.assertTrue(
            self.service._is_system_push_message("不支持的消息类型: system_push"))
        self.assertFalse(self.service._is_system_push_message("有货吗"))

    def test_consume_rejects_payload_and_gongdan(self):
        """JSON 技术载荷与平台工单通知（2026-11-04 第二轮审计），不能进学习。"""
        self.service.add_record(
            "shop_test", "测试店铺", "uid_c", "customer", '{"user_id": null}')
        self.service.add_record("shop_test", "测试店铺", "uid_c", "assistant", "现货48小时内发出")
        self.service.add_record("shop_test", "测试店铺", "uid_d", "customer", "布料是什么")
        self.service.add_record(
            "shop_test", "测试店铺", "uid_e", "customer",
            "消费者反馈的订单问题，已为您创建为工单，请您及时跟进处理")
        self.service.add_record("shop_test", "测试店铺", "uid_e", "assistant", "会尽快跟进")
        # JSON pair（2 条）+ 「布料是什么」落单（1 条）+ 工单 pair（2 条）全出窗
        pairs, processed = self.service.consume_learnable_pairs("shop_test")
        self.assertEqual(pairs, [])
        self.assertEqual(len(processed), 5)
        self.assertTrue(self.service._is_system_push_message('{"user_id": null}'))
        self.assertTrue(self.service._is_system_push_message(
            "消费者反馈的订单问题，已为您创建为工单，请您及时跟进处理"))
        self.assertFalse(self.service._is_system_push_message("布料是什么"))


if __name__ == "__main__":
    unittest.main()
