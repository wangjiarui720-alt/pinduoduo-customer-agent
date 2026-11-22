import unittest

from core.customer_query import (
    extract_customer_question,
    extract_goods_id,
    is_context_bound_question,
    has_goods_context,
    is_card_only_context,
    is_context_acknowledgement,
    is_learnable_answer,
    is_learnable_question,
    is_probe_message,
    is_pure_acknowledgement,
    is_system_receipt_payload,
    is_topic_matched,
    mask_buyer_identifiers,
)


class CustomerQueryTests(unittest.TestCase):
    def test_extracts_question_from_card_merge(self):
        merged = "上一条客户问题：什么材质\n商品卡片：商品：衬衫，商品ID：932751476312，价格：21.9"
        self.assertEqual(extract_customer_question(merged), "什么材质")
        self.assertTrue(has_goods_context(merged))

    def test_extracts_compact_customer_message_prefix(self):
        self.assertEqual(extract_customer_question("内容：客户消息：什么材质"), "什么材质")

    def test_card_only_is_not_classified_as_buyer_question(self):
        self.assertEqual(extract_customer_question("商品卡片：商品：衬衫，商品ID：932751476312"), "")

    def test_acknowledgement_is_detected(self):
        self.assertTrue(is_context_acknowledgement("发了已经"))
        self.assertFalse(is_context_acknowledgement("什么材质"))

    def test_extracts_official_goods_id_from_real_card_text(self):
        """真实卡片回显（2026-11 积压原文）必须能取出商品ID。"""
        chinese = ("客户消息：什么面料的\n商品卡片：商品：灰色翻领长袖衬衫女早春新款衬衣，"
                   "商品ID：958098227677，价格：2486，链接：https://mobile.yangkeduo.com/goods.html?goods_id=958098227677")
        self.assertEqual(extract_goods_id(chinese), "958098227677")
        self.assertEqual(extract_goods_id('{"goods_id": 1020165200783, "goods_name": "打底衫"}'),
                         "1020165200783")
        self.assertEqual(extract_goods_id("商品ID：958097975268"), "958097975268")

    def test_goods_id_is_empty_when_card_has_no_id_or_many_ids(self):
        self.assertEqual(extract_goods_id("客户消息：什么面料"), "")
        self.assertEqual(extract_goods_id("商品ID：958097975268 商品ID：958098227677"), "",
                         "两张不同商品的卡片不能猜一个锁定")
        self.assertEqual(extract_goods_id("商品ID：123"), "", "过短的数字不是官方商品ID")

    def test_card_only_context_is_detected(self):
        """纯卡片是上下文，不该当成买家提问去生成回复。"""
        self.assertTrue(is_card_only_context("商品卡片：商品：衬衫，商品ID：932751476312"))
        self.assertTrue(is_card_only_context('{"goods_id": 958097869164, "goods_name": "T恤"}'))
        # 卡片+买家文字是提问，必须照常回答
        self.assertFalse(is_card_only_context(
            "客户消息：什么面料的\n商品卡片：商品：衬衫，商品ID：932751476312，价格：21.9"))
        self.assertFalse(is_card_only_context("什么时候发货"))

    def test_buyer_identifiers_are_masked(self):
        """案例库按店铺共享给所有买家，历史自动学习曾把买家订单号存进案例，
        检索命中后会把上一位买家的单号复述给新买家——必须掩掉。"""
        leaked = "您有两个订单，请问是哪个订单号？待发货那单是261019-032275229073450。"
        masked = mask_buyer_identifiers(leaked)
        self.assertNotIn("261019-032275229073450", masked)
        self.assertIn("【单号已隐去】", masked)
        # 无分隔的长单号/快递单号/手机号
        self.assertNotIn("032275229073450", mask_buyer_identifiers("单号032275229073450已发出"))
        self.assertNotIn("13812345678", mask_buyer_identifiers("电话13812345678"))

    def test_garment_facts_are_not_masked(self):
        """尺码克重等业务数字必须原样保留，掩码只针对长单号。"""
        for text in ("S85-95斤、M95-105斤", "XL115-125斤", "48小时内发货",
                     "价格23.9", "付款后15天内发出", "拍L码合适"):
            self.assertEqual(mask_buyer_identifiers(text), text)

    def test_learnable_question_gate(self):
        """聊天学习的问句门禁：真实库里出现过的坏问句类型都要挡住。"""
        # 坏问句（真实存量案例的类型）
        self.assertFalse(is_learnable_question(
            '{"goods_id": 961118079624, "goods_name": "法式洋气一字领衬衫"}'))
        self.assertFalse(is_learnable_question(
            "https://chat-img.pddugc.com/chat-pic-mall-user-v1/2026-10-12"))
        self.assertFalse(is_learnable_question(
            "消费者反馈的订单问题，已为您创建为工单，请您及时跟进处理"))
        self.assertFalse(is_learnable_question("消费者要求换货，请及时跟进"))
        self.assertFalse(is_learnable_question("[玫瑰][玫瑰]"))
        self.assertFalse(is_learnable_question("👌"))
        self.assertFalse(is_learnable_question("？？"))
        self.assertFalse(is_learnable_question("吗"))
        self.assertFalse(is_learnable_question(""))
        # 指代不明短句（2026-11-04 自动学习真实形态：「這個」→ 拒收话术）
        for text in ("這個", "这个", "那个", "刚才那个", "不是給你了嗎"):
            self.assertFalse(is_learnable_question(text), text)
        self.assertTrue(is_learnable_question("这个衣长多少"))
        self.assertTrue(is_learnable_question("那个什么时候发货"))
        # 平台同步回执 / 图片元数据 JSON（真实存量里出现过的形态）
        self.assertFalse(is_learnable_question(
            '{"uid": "854014318", "result": "ok", "status": 1}'))
        self.assertFalse(is_learnable_question(
            '{"type":"image","urls":["https://chat-img.example/x.png"]}'))

    def test_system_receipt_payload(self):
        """写入侧过滤器：机器回执拦截、买家内容放行。"""
        # 真实存量里出现过的回执形态
        self.assertTrue(is_system_receipt_payload('{"uid": "854014318", "result": "ok", "status": 1}'))
        self.assertTrue(is_system_receipt_payload('{"uid": "854014318"}'))
        self.assertTrue(is_system_receipt_payload('{"user_id": 123}'))
        self.assertTrue(is_system_receipt_payload(" {\"uid\":1,\"status\":0} "))
        # 非回执：带自然语言字段的 JSON 或纯文本
        self.assertFalse(is_system_receipt_payload(
            '{"goods_id": 961118079624, "goods_name": "衬衫"}'))
        self.assertFalse(is_system_receipt_payload("什么时候发货"))
        self.assertFalse(is_system_receipt_payload("{broken json"))
        self.assertFalse(is_system_receipt_payload(""))

    def test_pure_acknowledgement(self):
        """纯确认应答不适合作问句标题（真实存量里的形态）。"""
        for text in ("好的", "好的呢", "嗯", "嗯嗯", "哦哦", "收到", "行", "OK",
                     "好的，谢谢", "谢谢亲", "太谢谢你了", "谢谢了"):
            self.assertTrue(is_pure_acknowledgement(text), text)
        for text in ("在吗", "什么面料", "还没有发货", "好的，那我现在去拍"):
            self.assertFalse(is_pure_acknowledgement(text), text)

    def test_junk_fragments_rejected_but_short_noun_questions_kept(self):
        """只有情绪/指代的残句不学；短名词提问（线头/门襟/穿多大）是有效的。"""
        for text in ("人呢", "无语", "收到这个", "第二个", "发给你了"):
            self.assertFalse(is_learnable_question(text), text)
        for text in ("线头", "门襟", "穿多大", "起球吗", "衣长", "退款"):
            self.assertTrue(is_learnable_question(text), text)
        # 礼节性收尾答案没有可复用信息，不能进案例池。
        for text in ("不客气。", "不用谢", "好的。"):
            self.assertFalse(is_learnable_answer(text), text)
        self.assertTrue(is_learnable_answer("在的亲"))

    def test_topic_mismatch_real_backlog_forms(self):
        """存量真实跑题形态：远距主题（售后↔面料、尺码↔价格、物流↔价格）必须判跑题。"""
        self.assertFalse(is_topic_matched("有运费险吗", "这款是涤纶面料，也就是聚酯纤维。"))
        self.assertFalse(is_topic_matched("体重一百一十七穿多大码？",
                                          "我看到这款卡片显示售价约¥26.9，实际优惠以下单页为准。"))
        self.assertFalse(is_topic_matched("哪里发货",
                                          "我看到这款卡片显示售价约¥24.4，实际优惠以下单页为准。"))
        self.assertFalse(is_topic_matched("面料",
                                          "您拍张实拍图发我，我核对下是不是发错款了；确实不一样可以换货补发。"))

    def test_topic_adjacent_pairs_still_pass(self):
        """相邻主题放行不回退：换码流程、发货退款、返现补偿。"""
        self.assertTrue(is_topic_matched("能换个M码吗", "可以在订单页申请售后换货，收到退货后给您换发。"))
        self.assertTrue(is_topic_matched("还没发货吗", "还没发出的订单可以直接申请售后退款。"))
        self.assertTrue(is_topic_matched("怎么还不给我返现", "补偿会在核实后按平台流程打款。"))

    def test_robot_notice_titles_and_yeshuo_ack_rejected(self):
        """机器人内部状态当标题、是的/对的纯确认（指代上文）都不入池（真实存量形态）。"""
        for text in ("消费者咨询重要售后问题，请及时跟进",
                     "机器人识别到消费者可能反馈商品质量问题，请及",
                     "订单已超承诺发货时间，机器人担心答的不好引发"):
            self.assertFalse(is_learnable_question(text), text)
        for text in ("是的", "对的", "没错", "是呀"):
            self.assertTrue(is_pure_acknowledgement(text), text)
            self.assertFalse(is_learnable_question(text), text)
        # 陈述具体信息的不受影响。
        self.assertTrue(is_learnable_answer("黑色这款有现货，拍下就行。"))

    def test_answer_menu_and_empty_helper_variants_rejected(self):
        """「您是想①②③哪个」枚举菜单、「想咨询哪方面」变体、空话帮您都不入池。"""
        for text in ("亲，您是想了解 ①这款的尺码建议 ②换大一号怎么换 ③其他问题？",
                     "亲，您是想 ①换大一码 ②换同款其他颜色 ③换另一款 中的哪个？",
                     "您好，请问具体想咨询哪方面？比如发货时间、尺码还是面料？",
                     "在的，有什么可以帮您？",
                     "您好，有什么可以帮您的吗？"):
            self.assertFalse(is_learnable_answer(text), text)
        # 带具体动作的澄清不受影响。
        self.assertTrue(is_learnable_answer("亲，是衣服上的扣子掉了或少了，需要补发扣子吗？"))
        self.assertTrue(is_learnable_answer("袖子紧的话建议换大一码，您平时穿多大码？"))

    def test_okay_and_knewthanks_polite_pairs_rejected(self):
        """好吧/知道了谢谢 类纯确认与礼节对（真实存量形态）不入池。"""
        for text in ("好吧", "好吧呢", "哦知道了谢谢亲", "知道了谢谢"):
            self.assertTrue(is_pure_acknowledgement(text) or not is_learnable_question(text), text)
        # 陈述性问句不受影响。
        self.assertTrue(is_learnable_question("知道了会延迟发货吗？"))
        """问候语当问句、「想了解X还是Y」万金油反问答案都不入池（真实存量形态）。"""
        for text in ("你好", "您好", "哈喽", "早上好", "Hello"):
            self.assertFalse(is_learnable_question(text), text)
        # 带真实业务的问候不是寒暄。
        self.assertTrue(is_learnable_question("你好，什么时候发货"))
        for text in ("您好，这款是长袖衬衫，涤纶面料。想了解尺码、发货还是面料？",
                     "您想看哪方面？尺码、面料还是发货？",
                     "你好，请问想了解哪方面呢？",
                     "亲，您是想了解 ①尺码建议 ②面料材质 ③发货时间 中的哪一项？",
                     "亲，您是想了解 ①有哪些颜色可选 ②哪个颜色显白 ③颜色和图片是否一致 中的哪一项？"):
            self.assertFalse(is_learnable_answer(text), text)
        # 陈述具体信息的不算反问兜底。
        self.assertTrue(is_learnable_answer("想了解面料成分可以看详情页第三栏"))

    def test_learnable_answer_gate(self):
        """答案门禁：内部措辞泄漏/万金油反问/纯确认挡住，正常回复放行。"""
        # 好答案（真实存量形态）
        self.assertTrue(is_learnable_answer("亲，现货48小时内发出，广州发申通。"))
        self.assertTrue(is_learnable_answer("涤纶面料，也就是聚酯纤维。"))
        self.assertTrue(is_learnable_answer("在的亲"))
        # 坏答案：内部措辞泄漏给买家（2026-11 真实存量里抓到的形态）
        self.assertFalse(is_learnable_answer(
            "客户反馈做工问题，先安抚并了解具体部位。 亲，抱歉让您不满意。"))
        # 坏答案：万金油反问兜底（第六轮已停用的退化期回复形态）
        self.assertFalse(is_learnable_answer(
            "亲，您想了解的是哪方面呢？比如 ①尺码建议 ②发货时间。"))
        # 坏答案：写成「给客服看的动作指令」而非买家话术（2026-11-04 存量抓到的形态）。
        self.assertFalse(is_learnable_answer(
            "如果商品缺货或预售，说明预计发货时间以页面显示为准，并向买家解释"))
        self.assertFalse(is_learnable_answer(
            "已发货在途订单请买家先等待或拒收，等物流退回后再处理，不直接承诺仅退款"))
        # 买家侧正常回复里「没法直接承诺」不是内部语，必须继续放行。
        self.assertTrue(is_learnable_answer(
            "运费我这边没法直接承诺，需在订单页提交售后申请，由平台审核责任后赔付。"))
        self.assertTrue(is_learnable_answer(
            "运费这块平台会按责任审核，不是店铺直接承诺包或不包的。"))
        # 坏答案：万金油反问的各种省略变体（2026-11-04 自动学习真实重现）
        self.assertFalse(is_learnable_answer("涤纶面料，薄款正常穿不透。想了解哪方面？"))
        self.assertFalse(is_learnable_answer("这款是涤纶针织面料，裙长约75cm。您想了解哪方面？"))
        self.assertFalse(is_learnable_answer("您好，这款针织连衣裙7天内发货，您想了解哪方面呢？"))
        # 主题一致性：问面料答价格 = 跑题（2026-11-04 真实入池形态）。
        self.assertFalse(is_topic_matched(
            "什么面料起球不", "这款活动价23.9元，蓝色和粉色可选。"))
        self.assertFalse(is_topic_matched(
            "什么料子", "上午10点前下单当天发出，申通快递。"))
        # 「布料」也是面料主题词（存量「什么布料 -> 没标退货包运费」跑题形态）
        self.assertFalse(is_topic_matched(
            "什么布料", "这款页面没标退货包运费服务，就是没有。"))
        self.assertTrue(is_topic_matched(
            "什么布料", "这款是涤纶面料，也就是聚酯纤维。"))
        # 「好的亲」类尾缀变体（2026-11-04 真实流量里 3 次出现未被拦）
        self.assertTrue(is_pure_acknowledgement("好的亲"))
        self.assertTrue(is_pure_acknowledgement("收到亲"))
        self.assertFalse(is_pure_acknowledgement("质量怎么样亲"))
        # 承接型问句：回复绑定前文细节，不能当独立问答（存量真实形态）
        self.assertTrue(is_context_bound_question("人工"))
        self.assertTrue(is_context_bound_question("看到了吗"))
        self.assertTrue(is_context_bound_question("好👌🏻"))
        self.assertTrue(is_context_bound_question("收到了吗"))
        self.assertFalse(is_context_bound_question("什么时候发货"))
        self.assertFalse(is_context_bound_question("袖子没有带子"))
        # 同主题 / 混合答案 / 问句无主题都放行。
        self.assertTrue(is_topic_matched("什么面料起球不", "涤纶面料，贴身穿着不扎肤，正常洗不缩水。"))
        self.assertTrue(is_topic_matched("什么料子", "涤纶面料，活动价23.9元。"))
        self.assertTrue(is_topic_matched("什么时候发货", "亲，现货48小时内发出，广州发申通。"))
        self.assertTrue(is_topic_matched("还要运费", "您问的是哪款商品的运费？"))
        self.assertTrue(is_topic_matched("在吗", "在的亲，有什么可以帮您？"))
        # 语义相邻主题放行（换码→换货流程、未发货→售后、返现→补偿）。
        self.assertTrue(is_topic_matched("码数小了换大点的", "换货需在订单页申请售后，您咨询的是哪款？"))
        self.assertTrue(is_topic_matched("退了吧，等你从新发货过来", "好的，那您在订单页点“申请售后”按平台流程提交。"))
        self.assertTrue(is_topic_matched("好评了，请现在返现", "补偿金额我这边定不了，需要售后专员确认。"))
        # 坏答案：纯确认/过短
        self.assertFalse(is_learnable_answer("好的呢"))
        self.assertFalse(is_learnable_answer("嗯嗯"))
        self.assertFalse(is_learnable_answer(""))
        # 好问句（真实存量案例的类型）
        self.assertTrue(is_learnable_question("什么面料"))
        self.assertTrue(is_learnable_question("还没有发货"))
        self.assertTrue(is_learnable_question("我已经拼单成功23小时，能尽快帮我发货吗？"))
        self.assertTrue(is_learnable_question("身高148厘米，体重100斤"))

    def test_probe_message_is_narrowly_recognized(self):
        for text in ("测试同步123", "测试消息", "测试回复_二", "测试同步 123",
                     "test", "TEST-MESSAGE", "test sync 123", "test_reply_01"):
            with self.subTest(text=text):
                self.assertTrue(is_probe_message(text))

    def test_real_customer_requests_cannot_match_a_probe_prefix(self):
        for text in ("这个商品支持测试后再下单吗", "测试同步后我要退款",
                     "testosterone", "testing", "testify", "test-message退款",
                     "测试回复这件多少钱", "测试同步123我要退货", "test价格123"):
            with self.subTest(text=text):
                self.assertFalse(is_probe_message(text))

    def test_ack_after_card_is_not_misread_as_card_price(self):
        from core.after_sales_agent import build_safe_reply

        merged = "商品卡片：商品：衬衫，商品ID：932751476312，价格：21.9\n发了已经"
        reply = build_safe_reply(merged)
        self.assertIn("已经看到", reply)
        self.assertNotIn("售价约", reply)


if __name__ == "__main__":
    unittest.main()
