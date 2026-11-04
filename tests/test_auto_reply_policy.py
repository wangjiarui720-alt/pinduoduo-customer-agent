import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config import Config
from core.auto_reply_policy import (AutoReplyPolicyError, check_configured_reply_scope, decide_auto_reply,
                                    load_auto_reply_policy, save_auto_reply_policy)

class AutoReplyPolicyTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "config.json"
        self.original = {"llm": {"model_name": "test-model"}, "native_shops": {"test-shop": {"armed": False}}}
        self.path.write_text(json.dumps(self.original), encoding="utf-8")
        self.store = Config(self.path, auto_create=False)

    def decide(self, text):
        return decide_auto_reply(text, config_store=self.store)

    def scope(self, text):
        return check_configured_reply_scope(text, config_store=self.store)

    def save(self, **changes):
        return save_auto_reply_policy(**{"logistics": True, "presale": True, "goods": True, **changes}, config_store=self.store)

    def test_low_risk(self):
        self.assertEqual(self.decide("物流到哪了").category, "logistics")
        self.assertTrue(self.decide("物流到哪了").allowed)
        self.assertEqual(self.decide("有黑色吗").category, "goods")
        self.assertTrue(self.decide("有黑色吗").allowed)
        self.assertEqual(self.decide("这个多少钱").category, "presale")

    def test_high_risk(self):
        decision = self.decide("我要退款并投诉")
        self.assertFalse(decision.allowed)
        self.assertEqual(decision.category, "high_risk")

    def test_unconfigured_scope_accepts_unknown_without_writing_or_arming(self):
        before = self.path.read_bytes()
        self.assertFalse(load_auto_reply_policy(config_store=self.store)["configured"])
        self.assertTrue(self.scope("在吗").allowed)
        self.assertEqual(self.scope("在吗").category, "unknown")
        self.assertFalse(self.decide("在吗").allowed)
        self.assertEqual(self.path.read_bytes(), before)

    def test_three_independent_switches_persist_and_keep_unrelated_config_and_shop_state(self):
        saved = self.save(logistics=False, presale=True, goods=False)
        restored = Config(self.path, auto_create=False)
        self.assertEqual(load_auto_reply_policy(config_store=restored), saved)
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(payload["llm"], self.original["llm"])
        self.assertEqual(payload["native_shops"], self.original["native_shops"])
        self.assertFalse(decide_auto_reply("快递到哪", config_store=restored).allowed)
        self.assertFalse(decide_auto_reply("什么材质有黑色吗", config_store=restored).allowed)
        self.assertTrue(decide_auto_reply("多少钱", config_store=restored).allowed)
        self.save(logistics=True, presale=False, goods=True)
        self.assertTrue(self.decide("什么时候发货").allowed)
        self.assertFalse(self.decide("多少钱").allowed)
        self.assertTrue(self.decide("尺寸").allowed)

    def test_configured_scope_restricts_known_disabled_categories_but_unknown_is_allowed(self):
        self.save(logistics=False, presale=False, goods=False)
        for text, category in (("发货了吗", "logistics"), ("这个多少钱", "presale"), ("尺码和库存", "goods")):
            with self.subTest(text=text):
                self.assertFalse(self.scope(text).allowed)
                self.assertEqual(self.scope(text).category, category)
        self.assertTrue(self.scope("在吗").allowed)
        self.assertFalse(self.decide("在吗").allowed)

    def test_mixed_category_cannot_bypass_a_disabled_scope_via_an_enabled_keyword(self):
        self.save(goods=False)
        for fn in (self.scope, self.decide):
            result = fn("这个黑色什么时候发货")
            self.assertFalse(result.allowed)
            self.assertEqual(result.category, "goods")

    def test_native_scope_allows_aftersales_advice_while_legacy_allowlist_is_unchanged(self):
        self.save()
        for text in ("物流没到我要退款", "这个尺码要退货", "多少钱赔付", "投诉", "过敏了", "收到假货"):
            with self.subTest(text=text):
                self.assertTrue(self.scope(text).allowed)
                self.assertFalse(self.decide(text).allowed)
                self.assertEqual(self.decide(text).category, "high_risk")

    def test_native_aftersales_scope_does_not_require_new_preferences_or_write_config(self):
        before = self.path.read_bytes()
        self.assertTrue(self.scope("收到衣服破损怎么办，可以退货吗").allowed)
        self.assertEqual(self.path.read_bytes(), before)

    def test_aftersales_keywords_do_not_bypass_explicitly_disabled_categories(self):
        self.save(goods=False, logistics=False)
        self.assertFalse(self.scope("尺码不合适可以退货吗").allowed)
        self.assertFalse(self.scope("快递没到可以退款吗").allowed)
        self.path.write_text("{broken", encoding="utf-8")
        self.assertEqual(self.scope("我要退货").category, "config_error")

    def test_invalid_or_unreadable_saved_configuration_is_not_treated_as_unconfigured(self):
        valid = self.save()
        cases = ["{broken", "[]", json.dumps({"auto_reply_policy": None})]
        for change in ({"schema_version": True}, {"configured": False}, {"goods": "false"},
                       {"logistics": 1}, {"high_risk": False}):
            cases.append(json.dumps({"auto_reply_policy": {**valid, **change}}))
        incomplete = copy.deepcopy(valid)
        incomplete.pop("presale")
        cases.append(json.dumps({"auto_reply_policy": incomplete}))
        for value in cases:
            with self.subTest(value=value):
                self.path.write_text(value, encoding="utf-8")
                for fn in (self.scope, self.decide):
                    result = fn("在吗")
                    self.assertFalse(result.allowed)
                    self.assertEqual(result.category, "config_error")
        self.path.unlink()
        self.assertEqual(self.scope("快递").category, "config_error")
        self.assertFalse(self.scope("快递").allowed)

    def test_save_failure_is_reported_and_decision_uses_the_last_saved_values(self):
        self.save(goods=False)
        before = self.path.read_bytes()
        with patch("config.Config.save", return_value=False):
            with self.assertRaises(AutoReplyPolicyError):
                self.save(goods=True)
        self.assertEqual(self.path.read_bytes(), before)
        self.assertFalse(self.scope("颜色").allowed)

    def test_failed_first_save_never_leaks_a_policy_into_a_later_unrelated_save(self):
        with patch("config.Config.save", return_value=False):
            with self.assertRaises(AutoReplyPolicyError):
                self.save(goods=False)
        self.assertIsNone(self.store.get("auto_reply_policy"))
        self.store.set("unrelated_new_setting", "later-change", save=True)
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertNotIn("auto_reply_policy", payload)
        self.assertEqual(payload["unrelated_new_setting"], "later-change")

    def test_fresh_writer_preserves_fields_added_to_disk_since_shared_store_loaded(self):
        disk = json.loads(self.path.read_text(encoding="utf-8"))
        disk["added_after_load"] = {"keep": True}
        disk["llm"]["model_name"] = "newer-saved-model"
        self.path.write_text(json.dumps(disk), encoding="utf-8")
        self.save(goods=False)
        payload = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(payload["added_after_load"], {"keep": True})
        self.assertEqual(payload["llm"]["model_name"], "newer-saved-model")
        self.assertEqual(self.store.get("added_after_load"), {"keep": True})

    def test_json_valid_but_config_invalid_cannot_be_overwritten_from_defaults(self):
        self.path.write_text(json.dumps({"llm": {"max_tokens": "invalid-number"}}), encoding="utf-8")
        before = self.path.read_bytes()
        self.assertEqual(self.scope("在吗").category, "config_error")
        with self.assertRaises(AutoReplyPolicyError):
            self.save()
        self.assertEqual(self.path.read_bytes(), before)

    def test_bad_file_cannot_be_overwritten_with_configs_silent_default_fallback(self):
        self.path.write_text("{broken", encoding="utf-8")
        self.store.reload()  # Existing Config swallows this error; our reader must not.
        with self.assertRaises(AutoReplyPolicyError):
            self.save()
        self.assertEqual(self.path.read_text(encoding="utf-8"), "{broken")

    def test_only_strict_boolean_flags_can_be_saved(self):
        before = self.path.read_bytes()
        for value in (1, 0, None, "false"):
            with self.subTest(value=value):
                with self.assertRaises(AutoReplyPolicyError):
                    self.save(goods=value)
        self.assertEqual(self.path.read_bytes(), before)

if __name__ == "__main__":
    unittest.main()
