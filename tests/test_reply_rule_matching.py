"""Keyword rule matching: contains / whole / regex, turn scope and handoff.

Saved rules without the newer fields must keep reading and matching exactly as
they did before, so shops do not silently lose rules on upgrade.
"""
import tempfile
import unittest
import uuid
from pathlib import Path
from types import SimpleNamespace

from core.reception_reply_strategies import (ReceptionReplyStrategyError,
                                             ReceptionReplyStrategyResolver,
                                             ReceptionReplyStrategyStore,
                                             buyer_turn_count, keyword_hits,
                                             validate_rule)

LEGACY_FIELDS = ("id", "name", "enabled", "platform", "shop_id", "keywords",
                 "excluded_keywords", "priority", "reply", "direct_reply", "goods_ids")


def rule(**overrides):
    base = {"id": uuid.uuid4().hex, "name": "规则", "enabled": True, "platform": "all",
            "shop_id": "", "keywords": ["发货"], "excluded_keywords": [], "priority": 0,
            "reply": "固定回复", "direct_reply": True, "goods_ids": []}
    base.update(overrides)
    return base


class RuleMatchingTests(unittest.TestCase):
    def test_legacy_rule_still_validates_with_historical_defaults(self):
        stored = validate_rule(rule(), stored=True)
        self.assertEqual(stored["match_mode"], "contains")
        self.assertEqual(stored["turn_scope"], "any")
        self.assertIs(stored["handoff"], False)

    def test_new_fields_are_validated(self):
        stored = validate_rule(rule(match_mode="whole", turn_scope="first", handoff=True), stored=True)
        self.assertEqual(stored["match_mode"], "whole")
        self.assertEqual(stored["turn_scope"], "first")
        self.assertIs(stored["handoff"], True)
        for bad in ({"match_mode": "wildcard"}, {"turn_scope": "sometimes"}, {"handoff": "yes"}):
            with self.subTest(bad=bad):
                with self.assertRaises(ReceptionReplyStrategyError):
                    validate_rule(rule(**bad), stored=True)

    def test_invalid_regex_is_rejected_and_never_matches(self):
        with self.assertRaises(ReceptionReplyStrategyError):
            validate_rule(rule(match_mode="regex", keywords=["(["]))
        self.assertFalse(keyword_hits("abc", "([", "regex"))

    def test_match_modes(self):
        self.assertTrue(keyword_hits("请尽快发货", "发货", "contains"))
        self.assertTrue(keyword_hits("你好，什么时候发货？", "什么时候发货", "whole"))
        self.assertFalse(keyword_hits("什么时候发货啊我要退款", "什么时候发货", "whole"))
        self.assertTrue(keyword_hits("订单 12345 未发货", r"订单\s*\d{4,}", "regex"))

    def test_buyer_turn_count_ignores_assistant_and_blank_turns(self):
        history = [{"role": "user", "content": "你好"}, {"role": "assistant", "content": "在"},
                   {"role": "user", "content": "   "}]
        self.assertEqual(buyer_turn_count(SimpleNamespace(history=history)), 1)
        self.assertEqual(buyer_turn_count(SimpleNamespace(history=None)), 0)

    def test_resolver_returns_traceable_match_with_handoff(self):
        store = SimpleNamespace(list_rules=lambda: [
            validate_rule(rule(keywords=["投诉"], priority=10, handoff=True, reply="转人工")),
            validate_rule(rule(keywords=["发货"], reply="固定回复")),
        ])
        resolver = ReceptionReplyStrategyResolver(store)
        hit = resolver.resolve(SimpleNamespace(snapshot=self.snapshot("我要投诉你们")))
        self.assertTrue(hit["matched"])
        self.assertIs(hit["handoff"], True)
        self.assertEqual(hit["reply" if "reply" in hit else "direct_reply"], "转人工")
        self.assertIn("rule_id", hit)
        self.assertEqual(hit["match_mode"], "contains")

    def test_turn_scope_limits_which_rules_fire(self):
        store = SimpleNamespace(list_rules=lambda: [
            validate_rule(rule(keywords=["追问"], turn_scope="followup", reply="追问回复")),
            validate_rule(rule(keywords=["首问"], turn_scope="first", reply="首问回复")),
        ])
        resolver = ReceptionReplyStrategyResolver(store)
        first = self.snapshot("我想问首问的事")
        self.assertEqual(resolver.resolve(SimpleNamespace(snapshot=first))["direct_reply"], "首问回复")
        # "followup" needs a visible earlier buyer message; an unknown turn is
        # not treated as a proven later turn.
        self.assertIsNone(resolver.resolve(SimpleNamespace(snapshot=self.snapshot("那追问呢"))))
        asked = self.snapshot("那追问呢", history=[{"role": "user", "content": "你好"}])
        self.assertEqual(resolver.resolve(SimpleNamespace(snapshot=asked))["direct_reply"], "追问回复")
        # Once an earlier buyer turn exists, "first" must no longer fire.
        self.assertIsNone(resolver.resolve(
            SimpleNamespace(snapshot=self.snapshot("我想问首问的事",
                                                   history=[{"role": "user", "content": "你好"}]))))

    def test_unusable_regex_rule_is_skipped_not_silently_disabled(self):
        bad = validate_rule(rule(keywords=["发货"], match_mode="regex"))
        bad["keywords"] = ["(["]
        store = SimpleNamespace(list_rules=lambda: [bad])
        resolver = ReceptionReplyStrategyResolver(store)
        self.assertIsNone(resolver.resolve(SimpleNamespace(snapshot=self.snapshot("请发货"))))

    def test_store_round_trip_keeps_new_fields(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ReceptionReplyStrategyStore(Path(folder) / "rules.json")
            saved = store.save_rule(rule(match_mode="regex", turn_scope="followup", handoff=True,
                                         keywords=[r"订单\s*\d+"]))
            loaded = store.list_rules()[0]
            self.assertEqual(loaded["match_mode"], "regex")
            self.assertEqual(loaded["turn_scope"], "followup")
            self.assertIs(loaded["handoff"], True)
            self.assertEqual(loaded["id"], saved["id"])

    def test_store_reads_a_file_written_before_the_new_fields(self):
        import json
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "rules.json"
            legacy = {key: rule()[key] for key in LEGACY_FIELDS}
            path.write_text(json.dumps({"schema_version": 1, "rules": [legacy]},
                                       ensure_ascii=False), encoding="utf-8")
            loaded = ReceptionReplyStrategyStore(path).list_rules()
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0]["match_mode"], "contains")
            self.assertIs(loaded[0]["handoff"], False)

    @staticmethod
    def snapshot(text, history=()):
        return SimpleNamespace(source_text=text, history=history, platform="pinduoduo",
                               shop_id="90001", identity_verified=True, goods_id="")


if __name__ == "__main__":
    unittest.main()
