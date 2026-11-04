import copy
import tempfile
import unittest
from pathlib import Path

from core.reception_service_profile import DEFAULT_PROFILE, normalize_service_profile, service_profile_context
from core.reception_shop_settings import DEFAULT_SETTINGS, ReceptionShopSettingsStore, ReceptionShopSettingsError


class ServiceProfileTests(unittest.TestCase):
    def test_verified_length_values_and_unknown_keep_distinct_context(self):
        for value in ("", "精简", "适中", "自由"):
            with self.subTest(value=value):
                profile = {**DEFAULT_PROFILE, "reply_length": value}
                self.assertEqual(normalize_service_profile(profile)["reply_length"], value)
                self.assertEqual(service_profile_context(profile), "回复长度偏好：" + value if value else "")
        with self.assertRaises(ValueError):
            normalize_service_profile({**DEFAULT_PROFILE, "reply_length": 1})

    def test_unknown_defaults_do_not_invent_promises(self):
        self.assertEqual(service_profile_context(DEFAULT_PROFILE), "")
        profile = copy.deepcopy(DEFAULT_PROFILE)
        profile.update(insurance=False, insurance_note="过期说明", insurance_overage="商家承担")
        context = service_profile_context(profile)
        self.assertIn("提供运费险：否", context)
        self.assertNotIn("过期说明", context)
        self.assertNotIn("商家承担", context)

    def test_invalid_money_and_incomplete_courier_promises_are_rejected(self):
        for value in ("NaN", "Infinity", "1e9999999", "-2", "2.123", "1,000"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_service_profile({**DEFAULT_PROFILE, "compensation_limit": value})
        for change in ({"custom_courier": True}, {"compensation": True}, {"refund": "true"}):
            with self.subTest(change=change), self.assertRaises(ValueError):
                normalize_service_profile({**DEFAULT_PROFILE, **change})

    def test_scoped_roundtrip_and_preference_copy_preserve_target_policies(self):
        with tempfile.TemporaryDirectory() as folder:
            store = ReceptionShopSettingsStore(Path(folder) / "settings.json")
            a = {**DEFAULT_PROFILE, "origins": ["广东仓"], "shipping_time": "48小时内", "insurance": False}
            b = {**DEFAULT_PROFILE, "origins": ["浙江仓"], "insurance": True}
            store.save("douyin", "same", {**DEFAULT_SETTINGS, "service_profile": a})
            store.save("pinduoduo", "same", {**DEFAULT_SETTINGS, "service_profile": b})
            store.copy_preferences("douyin", "same", "pinduoduo", "same")
            self.assertEqual(store.get("pinduoduo", "same")["service_profile"], b)
            self.assertEqual(store.get("douyin", "same")["service_profile"], a)
            before = store.path.read_bytes()
            with self.assertRaises(ReceptionShopSettingsError):
                store.save("douyin", "same", {**DEFAULT_SETTINGS, "service_profile": {"refund": True}})
            self.assertEqual(store.path.read_bytes(), before)
