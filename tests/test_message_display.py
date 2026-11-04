# -*- coding: utf-8 -*-
"""Chat payload presentation tests; no Qt or network required."""
import json
import unittest

from ui.message_display import display_content, media_urls


class MessageDisplayTests(unittest.TestCase):
    def test_json_array_image_is_not_rendered_as_raw_json(self):
        payload = json.dumps([{"type": "image", "url": "https://img.example/a.jpg"}], ensure_ascii=False)
        self.assertEqual(display_content(payload), "[图片]")
        self.assertEqual(media_urls(payload), ["https://img.example/a.jpg"])

    def test_direct_image_url_is_a_media_label(self):
        url = "https://img.example/direct.png"
        self.assertEqual(display_content(url), "[图片]")
        self.assertEqual(media_urls(url), [url])

    def test_text_and_image_card_keep_both_parts(self):
        payload = [{"type": "text", "text": "请看这张图"},
                   {"type": "image", "image_url": "https://img.example/b.webp"}]
        self.assertEqual(display_content(payload), "请看这张图；[图片]")
        self.assertEqual(media_urls(payload), ["https://img.example/b.webp"])

    def test_nested_goods_card_is_compact(self):
        payload = {"type": "goods_card", "goods_name": "春季外套", "goods_price": 2690,
                   "goods_thumb_url": "https://img.example/g.png"}
        self.assertEqual(display_content(payload), "商品：春季外套 · ¥26.90")
        self.assertEqual(media_urls(payload), ["https://img.example/g.png"])

    def test_nested_goods_card_under_data_is_compact(self):
        payload = {"type": "goods_card", "data": {
            "goods_name": "春季外套", "goods_price": 2690,
            "goods_thumb_url": "https://img.example/g.png",
        }}
        self.assertEqual(display_content(payload), "商品：春季外套 · ¥26.90")
        self.assertEqual(media_urls(payload), ["https://img.example/g.png"])

    def test_detail_link_is_not_downloaded_as_image(self):
        payload = {"type": "goods_card", "url": "https://mobile.yangkeduo.com/goods.html?id=1"}
        self.assertEqual(media_urls(payload), [])

    def test_typed_image_url_without_extension_is_media(self):
        payload = {"type": "image", "url": "https://cdn.example/image?id=1"}
        self.assertEqual(media_urls(payload), ["https://cdn.example/image?id=1"])

    def test_nested_typed_image_url_without_extension_is_media(self):
        payload = {"type": "image", "data": {"url": "https://cdn.example/image?id=1"}}
        self.assertEqual(media_urls(payload), ["https://cdn.example/image?id=1"])

    def test_unsupported_content_stays_visible(self):
        self.assertEqual(display_content("UNSUPPORTED_CONTENT"), "[暂不支持的消息]")

    def test_legacy_unicode_escape_is_decoded(self):
        self.assertEqual(display_content(r"\u4f60\u597d"), "你好")


if __name__ == "__main__":
    unittest.main()
