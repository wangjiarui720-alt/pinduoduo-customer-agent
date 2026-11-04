"""复核沉淀规则：构造出来的规则必须能通过策略库校验。"""
import unittest

from core.reception_reply_strategies import validate_rule
from ui.reception_rule_form import build_rule, suggest_keywords


class ReviewedRuleTests(unittest.TestCase):
    def rule(self, **kwargs):
        base = {"question": "这个腰头是松紧的吗", "reply": "亲，这款腰头是松紧带设计哦，可拉伸～"}
        base.update(kwargs)
        return build_rule(**base)

    def test_unsupported_platform_falls_back_to_all(self):
        """淘宝/天猫的规则表不支持，不能让规则带着非法平台被存进去。"""
        for platform in ("taobao", "tmall", "", "unknown"):
            with self.subTest(platform=platform):
                rule = self.rule(platform=platform)
                self.assertEqual(rule["platform"], "all")
                validate_rule(rule)

    def test_local_shop_key_is_dropped_instead_of_blocking_save(self):
        """本地 shop_ 前缀 ID 不是官方店铺 ID，存进去会永远匹配不上。"""
        rule = self.rule(platform="pinduoduo", shop_id="shop_abc123", scope="shop")
        self.assertEqual(rule["shop_id"], "")
        validate_rule(rule)

    def test_official_shop_id_survives_when_scope_is_shop(self):
        rule = self.rule(platform="douyin", shop_id="3612345678901", scope="shop")
        self.assertEqual(rule["shop_id"], "3612345678901")
        validate_rule(rule)

    def test_platform_scope_clears_shop_id(self):
        rule = self.rule(platform="pinduoduo", shop_id="3612345678901", scope="platform")
        self.assertEqual(rule["shop_id"], "")
        validate_rule(rule)

    def test_keywords_fall_back_to_buyer_words(self):
        rule = self.rule()
        self.assertTrue(rule["keywords"])
        for word in rule["keywords"]:
            self.assertLessEqual(len(word), 200)
        validate_rule(rule)

    def test_explicit_keywords_are_kept(self):
        rule = self.rule(keywords=["腰头", "松紧"])
        self.assertEqual(rule["keywords"], ["腰头", "松紧"])
        validate_rule(rule)

    def test_direct_reply_defaults_to_true_and_can_be_turned_off(self):
        self.assertTrue(self.rule()["direct_reply"])
        self.assertFalse(self.rule(direct_reply=False)["direct_reply"])
        validate_rule(self.rule(direct_reply=False))

    def test_rule_defaults_are_safe(self):
        rule = self.rule()
        self.assertTrue(rule["enabled"])
        self.assertEqual(rule["match_mode"], "contains")
        self.assertEqual(rule["turn_scope"], "any")
        self.assertFalse(rule["handoff"])
        self.assertEqual(rule["priority"], 0)
        self.assertEqual(rule["goods_ids"], [])

    def test_suggest_keywords_ignores_very_short_and_long_segments(self):
        words = suggest_keywords("这个腰头是松紧的吗，我需要知道尺码表里怎么写的")
        self.assertTrue(words)
        for word in words:
            self.assertGreaterEqual(len(word), 2)
            self.assertLessEqual(len(word), 8)

    def test_suggest_keywords_never_returns_empty(self):
        self.assertTrue(suggest_keywords(""))
        self.assertTrue(suggest_keywords("嗯"))

    def test_saved_rule_matches_the_same_question_as_direct_reply(self):
        """闭环：存进去的规则要被解析器命中，且是直接回复而不是参考话术。"""
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace

        from core.reception_reply_strategies import (ReceptionReplyStrategyResolver,
                                                     ReceptionReplyStrategyStore)

        with TemporaryDirectory() as folder:
            store = ReceptionReplyStrategyStore(Path(folder) / "rules.json")
            store.save_rule(self.rule(platform="pinduoduo", keywords=["腰头", "松紧"]))
            resolver = ReceptionReplyStrategyResolver(store)

            def job(text):
                snapshot = SimpleNamespace(identity_verified=True, platform="pinduoduo",
                                           shop_id="3612345678901", source_text=text,
                                           history=[])
                return SimpleNamespace(snapshot=snapshot)

            hit = resolver.resolve(job("请问这个腰头是松紧的吗"))
            self.assertIsNotNone(hit)
            self.assertTrue(hit["matched"])
            self.assertIn("direct_reply", hit)
            self.assertNotIn("reference_reply", hit)
            self.assertEqual(hit["direct_reply"], "亲，这款腰头是松紧带设计哦，可拉伸～")

            # 无关问题不能被顺手命中
            self.assertIsNone(resolver.resolve(job("什么时候发货")))


if __name__ == "__main__":
    unittest.main()
