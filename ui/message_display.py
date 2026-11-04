# -*- coding: utf-8 -*-
"""Pure helpers for rendering Pinduoduo chat payloads.

The platform uses more than one representation for a single message.  Text
is usually a string, while images/cards may arrive as a JSON object, a JSON
array, or a JSON string nested inside another field.  Keeping this logic out
of the Qt widget makes it deterministic and, more importantly, means that a
payload can be rendered without discarding its original value.
"""

from __future__ import annotations

import json
import re
from typing import Any, Iterable, Mapping


_IMAGE_KEYS = {
    "image_url", "img_url", "imageurl", "pic_url", "picurl",
    "thumb_url", "thumbnail", "cover", "goods_thumb_url",
}
_IMAGE_TYPES = {"image", "img", "picture", "pic", "photo"}
_VIDEO_TYPES = {"video", "short_video"}
_EMOTION_TYPES = {"emotion", "emoji", "sticker", "face"}


def parse_payload(value: Any, *, max_depth: int = 3) -> Any:
    """Decode JSON containers while leaving ordinary text untouched."""
    current = value
    for _ in range(max(0, max_depth)):
        if not isinstance(current, str):
            return current
        text = current.strip()
        if not text or text[0] not in "[{":
            return current
        try:
            decoded = json.loads(text)
        except (TypeError, ValueError, json.JSONDecodeError):
            return current
        if decoded == current:
            return current
        current = decoded
    return current


def _text(value: Any) -> str:
    return str(value).strip() if value is not None else ""


def _type_name(data: Mapping[str, Any]) -> str:
    raw = data.get("type") or data.get("msg_type") or data.get("message_type") or ""
    return _text(raw).lower().replace("-", "_")


def _is_image_url(value: Any, key: str = "") -> bool:
    text = _text(value)
    if not text.startswith(("http://", "https://")):
        return False
    key = key.lower()
    if key in _IMAGE_KEYS or any(token in key for token in ("image", "img", "pic", "thumb", "cover")):
        return True
    path = text.split("?", 1)[0].lower()
    return bool(re.search(r"\.(?:jpe?g|png|gif|webp|bmp)(?:$|/)", path)) or "/image" in path or "/pic" in path


def media_urls(value: Any) -> list[str]:
    """Return image URLs nested in a message, preserving first-seen order."""
    found: list[str] = []
    seen: set[str] = set()

    def visit(node: Any, key: str = "", image_context: bool = False) -> None:
        node = parse_payload(node)
        if isinstance(node, Mapping):
            node_type = _type_name(node)
            image_context = image_context or node_type in _IMAGE_TYPES
            for child_key, child in node.items():
                child_key = str(child_key)
                # Bare ``url`` is commonly a product/detail link.  Treat it
                # as an image only when the containing message explicitly
                # declares an image type; image-specific keys/extensions keep
                # working for cards that omit ``type``.
                is_typed_image_url = (
                    child_key.lower() == "url"
                    and image_context
                    and _text(child).startswith(("http://", "https://"))
                )
                if _is_image_url(child, child_key) or is_typed_image_url:
                    url = _text(child)
                    if url not in seen:
                        seen.add(url)
                        found.append(url)
                elif isinstance(child, (Mapping, list, tuple)) or isinstance(child, str):
                    visit(child, child_key, image_context)
        elif isinstance(node, (list, tuple)):
            for child in node:
                visit(child, key, image_context)
        elif _is_image_url(node, key) or (
            image_context
            and str(key).lower() == "url"
            and _text(node).startswith(("http://", "https://"))
        ):
            url = _text(node)
            if url not in seen:
                seen.add(url)
                found.append(url)

    visit(value)
    return found


def _structured_item_text(data: Mapping[str, Any]) -> str:
    """Convert one card/item to a short operator-facing summary."""
    kind = _type_name(data)
    if kind in _IMAGE_TYPES or any(token in kind for token in ("image", "picture", "pic")):
        return "[图片]"
    if kind in _VIDEO_TYPES or "video" in kind:
        return "[视频]"
    if kind in _EMOTION_TYPES or "emoji" in kind or "emotion" in kind:
        description = _text(data.get("description") or data.get("name") or data.get("text"))
        return f"[表情] {description}".strip() if description else "[表情]"

    goods_name = _text(data.get("goods_name") or data.get("goodsName") or data.get("name"))
    goods_id = _text(data.get("goods_id") or data.get("goodsId") or data.get("goodsID"))
    if goods_name or goods_id:
        price = data.get("goods_price") if data.get("goods_price") is not None else data.get("price")
        price_text = ""
        # PDD sends amounts as either numbers or numeric strings.  Normalize
        # both forms here so list previews never fall back to raw JSON just
        # because the transport chose a string representation.
        numeric_price = None
        if isinstance(price, (int, float)) and not isinstance(price, bool):
            numeric_price = float(price)
        elif isinstance(price, str):
            try:
                numeric_price = float(price.strip())
            except (TypeError, ValueError):
                numeric_price = None
        if numeric_price is not None:
            # PDD cards generally use fen; small decimal values are already
            # yuan and must not be divided a second time.
            amount = numeric_price / 100 if abs(numeric_price) >= 100 else numeric_price
            price_text = f" · ¥{amount:.2f}"
        return f"商品：{goods_name or goods_id}{price_text}"

    order = _text(data.get("order_sn") or data.get("order_id") or data.get("orderNo"))
    if order:
        return f"订单：{order}"

    for key in ("text", "content", "msg", "message", "description", "title", "summary"):
        candidate = data.get(key)
        candidate = parse_payload(candidate)
        if isinstance(candidate, str) and candidate.strip():
            return candidate.strip()
        if isinstance(candidate, Mapping):
            nested = _structured_item_text(candidate)
            if nested and nested != "[结构化消息]":
                return nested

    # Titan envelopes and card payloads often put the useful object below a
    # generic ``data``/``info``/``goods_info`` key while leaving ``content``
    # empty.  Walk those containers after the well-known text fields so the
    # operator sees a product summary instead of a raw structured placeholder.
    for key in ("data", "info", "goods", "goods_info", "payload", "body"):
        candidate = parse_payload(data.get(key))
        if isinstance(candidate, Mapping):
            nested = _structured_item_text(candidate)
            if nested and nested != "[结构化消息]":
                return nested
        elif isinstance(candidate, (list, tuple)):
            parts = [
                _structured_item_text(item)
                for item in candidate
                if isinstance(item, Mapping)
            ]
            parts = [part for part in parts if part and part != "[结构化消息]"]
            if parts:
                return "；".join(dict.fromkeys(parts))

    if data.get("raw_content"):
        return _text(data["raw_content"])
    if str(data.get("content") or "").strip() == "UNSUPPORTED_CONTENT":
        return "[暂不支持的消息]"
    # Some image messages omit ``type`` and only contain a media URL.
    # Classify those as images instead of exposing a meaningless structured
    # placeholder in the conversation list.
    if media_urls(data):
        return "[图片]"
    return "[结构化消息]"


def display_content(value: Any) -> str:
    """Return a compact readable preview for list items and chat bubbles.

    Unknown/unsupported payloads intentionally remain visible.  They are not
    converted to an empty string, so operators can distinguish "no message"
    from "message received but not yet decoded".
    """
    parsed = parse_payload(value)
    if parsed is None:
        return ""
    if isinstance(parsed, str):
        text = parsed.strip()
        if not text:
            return ""
        if text.lower().startswith("不支持的消息类型: system_push"):
            return ""
        if text == "UNSUPPORTED_CONTENT":
            return "[暂不支持的消息]"
        if _is_image_url(text, "url"):
            return "[图片]"
        # Decode escaped unicode from legacy records without deleting it.
        if "\\u" in text:
            try:
                decoded = json.loads('"' + text.replace('"', '\\"') + '"')
                if isinstance(decoded, str):
                    text = decoded
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
        return re.sub(r"\s+", " ", text).strip()
    if isinstance(parsed, Mapping):
        if set(parsed.keys()).issubset({"user_id", "uid"}):
            return ""
        # Auth/health/control dictionaries can share the local record stream.
        # They are not customer conversations and must not create phantom
        # sessions; typed business cards remain visible below.
        if ("result" in parsed or "status" in parsed) and not any(
            parsed.get(key) for key in (
                "text", "content", "message", "goods_name", "goods_id",
                "order_id", "order_sn",
            )
        ) and not _type_name(parsed):
            return ""
        if str(parsed.get("content") or "").strip() == "UNSUPPORTED_CONTENT":
            return "[暂不支持的消息]"
        return _structured_item_text(parsed)
    if isinstance(parsed, (list, tuple)):
        parts: list[str] = []
        for item in parsed:
            item_text = display_content(item)
            if item_text and item_text not in parts:
                parts.append(item_text)
        return "；".join(parts)
    return _text(parsed)


__all__ = ["display_content", "media_urls", "parse_payload"]
