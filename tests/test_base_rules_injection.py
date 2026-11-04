"""全平台通用基础规则（knowledge_meta_entries.shop_id=0）的匹配与注入。"""
import unittest
from types import SimpleNamespace

from database.knowledge_service import KnowledgeService


def _rule(meta_id=1, aliases="", title="规则", answer="答案", scenario="", tags=""):
    return SimpleNamespace(
        id=meta_id, aliases=aliases, section_title=title, answer=answer,
        scenario=scenario, tags=tags, sub_intent="", priority=10, enabled=True,
    )


SIZE_RULE = _rule(1, "身高体重如何选码|穿多大|尺码|码数|多大合适|卡码|斤穿", "售前-尺码咨询",
                  "尺码只按当前商品页标注推荐。")
QUALITY_RULE = _rule(8, "掉色|破损|破洞|脱线|开线|起球|瑕疵", "售后-质量问题",
                     "先致歉，引导订单页申请退货退款并拍下瑕疵照片。")
RETURN_RULE = _rule(4, "不合适能退吗|可以退吗|退货|换货|七天无理由", "售前-退换货",
                    "支持7天无理由退换，引导买家在订单页申请售后。")


class BaseRuleMatchTests(unittest.TestCase):
    def test_exact_alias_wins(self):
        score = KnowledgeService._base_rule_match_score("不合适能退吗", RETURN_RULE)
        self.assertEqual(score, 1000)

    def test_alias_substring_hits(self):
        # 真实形态：买家说「掉色了怎么办」，规则别名是「掉色」
        score = KnowledgeService._base_rule_match_score("掉色了怎么办", QUALITY_RULE)
        self.assertGreater(score, 0)

    def test_wrong_topic_does_not_match(self):
        # 「不合适能退吗」里没有尺码相关的别名，不能被尺码规则命中
        self.assertEqual(
            KnowledgeService._base_rule_match_score("不合适能退吗", SIZE_RULE), 0)

    def test_size_question_matches_size_rule(self):
        self.assertGreater(
            KnowledgeService._base_rule_match_score("我120斤穿多大码", SIZE_RULE), 0)

    def test_empty_query_matches_nothing(self):
        self.assertEqual(KnowledgeService._base_rule_match_score("", SIZE_RULE), 0)


class BaseRuleRenderTests(unittest.TestCase):
    def setUp(self):
        self.service = KnowledgeService.__new__(KnowledgeService)  # 只用格式化

    def test_base_rules_rendered_as_own_section(self):
        result = {"base_rules": [{"title": "售前-退换货", "answer": "支持7天无理由退换。"}]}
        text = self.service.format_search_result(result, query="不合适能退吗")
        self.assertIn("【客服基础规则】", text)
        self.assertIn("支持7天无理由退换", text)

    def test_base_rules_only_is_not_empty_result(self):
        # 没有商品/案例、只有基础规则时也不能被调用方当成「无知识」
        result = {"base_rules": [{"title": "售后-质量问题", "answer": "引导申请售后。"}]}
        self.assertNotEqual(self.service.format_search_result(result, query="掉色了"), "")

    def test_no_base_rules_no_section(self):
        result = {"customer_service_knowledge": [SimpleNamespace(title="A", content="B")]}
        text = self.service.format_search_result(result, query="什么时候发货")
        self.assertNotIn("【客服基础规则】", text)
        self.assertIn("【客服知识】", text)

    def test_base_rules_render_before_customer_service(self):
        result = {
            "base_rules": [{"title": "售前-发货时间", "answer": "48小时内发出。"}],
            "customer_service_knowledge": [SimpleNamespace(title="发货案例", content="现货48小时")],
        }
        text = self.service.format_search_result(result, query="什么时候发货")
        self.assertLess(text.index("【客服基础规则】"), text.index("【客服知识】"))


if __name__ == "__main__":
    unittest.main()
