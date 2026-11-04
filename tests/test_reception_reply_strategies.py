import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from core.reception_reply_strategies import (ReceptionReplyStrategyStore,
    ReceptionReplyStrategyResolver, ReceptionReplyStrategyError, EXCHANGE_FORMAT)


def rule(**changes):
    value = {"name": "发货说明", "keywords": ["发货"], "reply": "请以订单页面显示的发货时间为准。"}
    value.update(changes)
    return value


def job(**changes):
    value = {"platform": "douyin", "shop_id": "official-123", "identity_verified": True,
             "source_text": "请问什么时候发货", "goods_id": ""}
    value.update(changes)
    return SimpleNamespace(snapshot=SimpleNamespace(**value))


class ReceptionReplyStrategyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / "rules.json"
        self.store = ReceptionReplyStrategyStore(self.path)
        self.resolve = ReceptionReplyStrategyResolver(self.store)

    def test_missing_file_empty_and_disabled_defaults_never_create_on_read(self):
        self.assertEqual(self.store.list_rules(), [])
        self.assertIsNone(self.resolve(job()))
        self.assertFalse(self.path.exists())
        saved = self.store.save_rule(rule())
        self.assertFalse(saved["enabled"])
        self.assertFalse(saved["direct_reply"])
        self.assertIsNone(self.resolve(job()))
        self.assertEqual(self.store.list_rules(), [saved])

    def test_corruption_blocks_read_and_every_mutation_without_overwrite(self):
        self.path.write_text('{"broken": true}', encoding="utf-8")
        before = self.path.read_bytes()
        for action in (self.store.list_rules, lambda: self.store.save_rule(rule()),
                       lambda: self.store.delete_rule("missing"), lambda: self.store.set_enabled("missing", True),
                       lambda: self.resolve(job())):
            with self.assertRaises(ReceptionReplyStrategyError):
                action()
            self.assertEqual(self.path.read_bytes(), before)

    def test_failed_atomic_replace_preserves_existing_rules_and_cleans_temporary(self):
        saved = self.store.save_rule(rule())
        before = self.path.read_bytes()
        with patch("core.reception_reply_strategies.os.replace", side_effect=OSError("disk unavailable")):
            with self.assertRaises(ReceptionReplyStrategyError):
                self.store.save_rule({**saved, "reply": "替换文本"})
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_identity_platform_and_exact_official_shop_are_required(self):
        self.store.save_rule(rule(enabled=True, platform="douyin", shop_id="official-123"))
        self.assertIsNotNone(self.resolve(job()))
        for changes in ({"identity_verified": False}, {"identity_verified": 1}, {"platform": "pinduoduo"},
                        {"platform": "other"}, {"shop_id": "official-12"}, {"shop_id": "shop_123"},
                        {"shop_id": "unknown"}, {"shop_id": True}, {"shop_id": ""}):
            self.assertIsNone(self.resolve(job(**changes)), changes)
        with self.assertRaises(ReceptionReplyStrategyError):
            self.store.save_rule(rule(platform="all", shop_id="official-123"))

    def test_priority_exclusions_direct_and_reference_are_distinct(self):
        low = self.store.save_rule(rule(enabled=True, priority=1, reply="低优先参考"))
        high = self.store.save_rule(rule(enabled=True, priority=9, reply="高优先直接", direct_reply=True,
                                         excluded_keywords=["退款"]))
        # The match now carries the rule name, mode and handoff flag so a held
        # reply can be traced back to the rule that caused it.
        self.assertEqual(self.resolve(job()), {"matched": True, "rule_id": high["id"],
                                               "rule_name": high["name"], "match_mode": "contains",
                                               "handoff": False, "direct_reply": "高优先直接"})
        self.assertEqual(self.resolve(job(source_text="发货和退款")),
                         {"matched": True, "rule_id": low["id"], "rule_name": low["name"],
                          "match_mode": "contains", "handoff": False, "reference_reply": "低优先参考"})
        self.assertIsNone(self.resolve(job(source_text="其他问题")))

    def test_goods_scope_requires_actual_exact_goods_and_does_not_use_message_text(self):
        self.store.save_rule(rule(enabled=True, goods_ids=["goods-1"]))
        self.assertIsNone(self.resolve(job(source_text="goods-1什么时候发货")))
        self.assertIsNone(self.resolve(job(goods_id="goods-10")))
        self.assertIsNotNone(self.resolve(job(goods_id="goods-1")))

    def test_keywords_are_literal_casefold_any_match_and_exclusions_win(self):
        self.store.save_rule(rule(enabled=True, keywords=["SKU-AB", "发货"], excluded_keywords=["REFUND"]))
        self.assertIsNotNone(self.resolve(job(source_text="sku-ab怎样")))
        self.assertIsNone(self.resolve(job(source_text="SKU-AB refund")))
        self.assertIsNone(self.resolve(job(source_text="")))

    def test_validation_update_toggle_delete_and_external_file_change(self):
        for changes in ({"enabled": "true"}, {"direct_reply": 1}, {"priority": True}, {"keywords": []},
                        {"reply": " "}, {"goods_ids": ["unknown"]}, {"id": "nickname"}):
            with self.assertRaises(ReceptionReplyStrategyError):
                self.store.save_rule(rule(**changes))
        saved = self.store.save_rule(rule(enabled=True))
        second_store = ReceptionReplyStrategyStore(self.path)
        second_store.set_enabled(saved["id"], False)
        self.assertIsNone(self.resolve(job()))
        changed = self.store.save_rule({**saved, "name": "新名称"})
        self.assertEqual(len(self.store.list_rules()), 1)
        self.assertEqual(changed["name"], "新名称")
        self.store.delete_rule(saved["id"])
        self.assertEqual(self.store.list_rules(), [])

    def test_duplicate_ids_or_schema_bool_are_rejected(self):
        saved = self.store.save_rule(rule())
        for payload in ({"schema_version": True, "rules": [saved]},
                        {"schema_version": 1, "rules": [saved, saved]}):
            self.path.write_text(json.dumps(payload), encoding="utf-8")
            with self.assertRaises(ReceptionReplyStrategyError):
                self.store.list_rules()
        self.path.write_text('{"schema_version":1,"schema_version":1,"rules":[]}', encoding="utf-8")
        with self.assertRaises(ReceptionReplyStrategyError):
            self.store.list_rules()

    def test_exchange_roundtrip_preserves_scopes_but_never_exports_or_imports_activation(self):
        original = self.store.save_rule(rule(enabled=True, direct_reply=True, platform="douyin",
                                               shop_id="official-123", goods_ids=["goods-1"], priority=9))
        before = self.path.read_bytes()
        exported = Path(self.temp.name) / "exchange.json"
        self.assertEqual(self.store.export_rules(exported), 1)
        payload = json.loads(exported.read_text(encoding="utf-8"))
        self.assertEqual(set(payload), {"format", "schema_version", "rules"})
        self.assertEqual(payload["format"], EXCHANGE_FORMAT)
        self.assertEqual(set(payload["rules"][0]), set(original) - {"enabled"})
        self.assertEqual(self.path.read_bytes(), before)
        other = ReceptionReplyStrategyStore(Path(self.temp.name) / "other.json")
        imported = other.import_rules(exported)
        self.assertEqual(imported, [{**original, "enabled": False}])
        self.assertIsNone(ReceptionReplyStrategyResolver(other)(job(goods_id="goods-1")))
        imported[0]["reply"] = "external mutation"
        self.assertEqual(other.list_rules(), [{**original, "enabled": False}])

    def test_exchange_validates_entire_batch_before_adding_any_rule(self):
        self.store.save_rule(rule(name="keep original"))
        before = self.path.read_bytes()
        source = ReceptionReplyStrategyStore(Path(self.temp.name) / "source.json")
        source.save_rule(rule(name="valid incoming"))
        exported = Path(self.temp.name) / "exchange.json"
        source.export_rules(exported)
        base = json.loads(exported.read_text(encoding="utf-8"))
        valid = base["rules"][0]
        for invalid in ({**valid, "platform": "unknown"}, {**valid, "enabled": True},
                        {**valid, "cookie": "not accepted"}, {**valid, "reply": ""},
                        {**valid, "reply": "\ud800"},
                        {key: value for key, value in valid.items() if key != "id"}):
            with self.subTest(invalid=invalid):
                exported.write_text(json.dumps({**base, "rules": [valid, invalid]}), encoding="utf-8")
                with self.assertRaises(ReceptionReplyStrategyError):
                    self.store.import_rules(exported)
                self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_exchange_uuid_conflict_with_existing_or_batch_is_an_explicit_atomic_rejection(self):
        saved = self.store.save_rule(rule(enabled=True))
        before = self.path.read_bytes()
        exported = Path(self.temp.name) / "exchange.json"
        self.store.export_rules(exported)
        payload = json.loads(exported.read_text(encoding="utf-8"))
        with self.assertRaisesRegex(ReceptionReplyStrategyError, "UUID与现有规则冲突"):
            self.store.import_rules(exported)
        other = ReceptionReplyStrategyStore(Path(self.temp.name) / "other.json")
        exported.write_text(json.dumps({**payload, "rules": payload["rules"] * 2}), encoding="utf-8")
        with self.assertRaisesRegex(ReceptionReplyStrategyError, "文件内UUID重复"):
            other.import_rules(exported)
        self.assertFalse(other.path.exists())
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.store.list_rules(), [saved])

    def test_exchange_malformed_version_duplicate_json_and_oversize_leave_storage_untouched(self):
        exported = Path(self.temp.name) / "exchange.json"
        texts = ["not json", "[]", "[" * 1100 + "]" * 1100, "9" * 5000,
                 '{"format":"x","schema_version":1,"rules":[]}',
                 json.dumps({"format": EXCHANGE_FORMAT, "schema_version": True, "rules": []}),
                 '{"format":"x","format":"x","schema_version":1,"rules":[]}']
        for text in texts:
            exported.write_text(text, encoding="utf-8")
            with self.subTest(text=text), self.assertRaises(ReceptionReplyStrategyError):
                self.store.import_rules(exported)
            self.assertFalse(self.path.exists())
        exported.write_text("x" * 65, encoding="utf-8")
        with patch("core.reception_reply_strategies.MAX_EXCHANGE_BYTES", 64):
            with self.assertRaisesRegex(ReceptionReplyStrategyError, "超过64MB"):
                self.store.import_rules(exported)
        self.assertFalse(self.path.exists())

    def test_exchange_atomic_failure_preserves_export_destination_and_import_store(self):
        self.store.save_rule(rule(name="source"))
        exported = Path(self.temp.name) / "exchange.json"
        exported.write_text("previous export", encoding="utf-8")
        with patch("core.reception_reply_strategies.os.replace", side_effect=OSError("synthetic")):
            with self.assertRaises(ReceptionReplyStrategyError):
                self.store.export_rules(exported)
        self.assertEqual(exported.read_text(encoding="utf-8"), "previous export")
        self.store.export_rules(exported)
        other = ReceptionReplyStrategyStore(Path(self.temp.name) / "other.json")
        other.save_rule(rule(name="keep target"))
        before = other.path.read_bytes()
        with patch("core.reception_reply_strategies.os.replace", side_effect=OSError("synthetic")):
            with self.assertRaises(ReceptionReplyStrategyError):
                other.import_rules(exported)
        self.assertEqual(other.path.read_bytes(), before)
        self.assertEqual(list(self.path.parent.glob("*.tmp")), [])

    def test_exchange_export_cannot_replace_active_store_and_corruption_blocks_transfer(self):
        self.store.save_rule(rule())
        before = self.path.read_bytes()
        with self.assertRaisesRegex(ReceptionReplyStrategyError, "不能覆盖"):
            self.store.export_rules(self.path)
        self.assertEqual(self.path.read_bytes(), before)
        exported = Path(self.temp.name) / "exchange.json"
        self.store.export_rules(exported)
        export_before = exported.read_bytes()
        self.path.write_text("broken storage", encoding="utf-8")
        for action in (lambda: self.store.export_rules(exported), lambda: self.store.import_rules(exported)):
            with self.assertRaises(ReceptionReplyStrategyError):
                action()
            self.assertEqual(self.path.read_text(encoding="utf-8"), "broken storage")
            self.assertEqual(exported.read_bytes(), export_before)


if __name__ == "__main__":
    unittest.main()
