"""单店兜底回复配置与店铺卡徽标三态测试（G-1 店铺专属兜底数据模型）。"""
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.shop_fallback_config import (fallback_mode, get_fallback,
                                       set_fallback)


class ShopFallbackConfigTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()

    def test_set_get_roundtrip(self):
        set_fallback(self.root, "shop-1", True, "亲，请稍等，马上为您处理~")
        entry = get_fallback(self.root, "shop-1")
        self.assertTrue(entry["enabled"])
        self.assertIn("马上为您处理", entry["text"])

    def test_mode_shop_overrides_global(self):
        set_fallback(self.root, "shop-1", True, "专属话术")
        self.assertEqual(fallback_mode(self.root, "shop-1", True), "shop")
        self.assertEqual(fallback_mode(self.root, "shop-1", False), "shop")

    def test_mode_global_when_no_shop_config(self):
        self.assertEqual(fallback_mode(self.root, "shop-2", True), "global")
        self.assertIsNone(fallback_mode(self.root, "shop-2", False))

    def test_disabled_entry_does_not_shadow_global(self):
        set_fallback(self.root, "shop-3", False, "草稿话术")
        self.assertEqual(fallback_mode(self.root, "shop-3", True), "global")
        # 未启用专属时回复链路不取草稿
        self.assertFalse(get_fallback(self.root, "shop-3")["enabled"])

    def test_enable_requires_text(self):
        with self.assertRaises(ValueError):
            set_fallback(self.root, "shop-4", True, "  ")
        with self.assertRaises(ValueError):
            set_fallback(self.root, "shop-4", "yes", "x")

    def test_disable_clears_entry(self):
        set_fallback(self.root, "shop-5", True, "话术")
        set_fallback(self.root, "shop-5", False, "")
        self.assertIsNone(get_fallback(self.root, "shop-5"))

    def test_corrupt_file_fail_closed(self):
        from core.shop_fallback_config import _config_path
        _config_path(self.root).parent.mkdir(parents=True, exist_ok=True)
        _config_path(self.root).write_text("{broken", encoding="utf-8")
        self.assertIsNone(get_fallback(self.root, "shop-6"))
        self.assertIsNone(fallback_mode(self.root, "shop-6", None))

    def test_text_truncated_to_limit(self):
        long_text = "长" * 600
        entry = set_fallback(self.root, "shop-7", True, long_text)
        self.assertLessEqual(len(entry["text"]), 500)

    def test_invalid_sid_rejected(self):
        self.assertIsNone(get_fallback(self.root, "  "))
        with self.assertRaises(ValueError):
            set_fallback(self.root, "", True, "x")


if __name__ == "__main__":
    unittest.main()
