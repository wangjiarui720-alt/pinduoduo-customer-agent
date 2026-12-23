# -*- coding: utf-8 -*-
"""单店兜底回复配置（OneDesk「店铺专属兜底」口径，G-1 数据模型）。

存储：runtime/shop_fallback_config.json，键为会话 id（sid）。
语义（店铺卡徽标三态）：
- ``shop``：本店配置了专属兜底话术且启用（徽标「店铺专属兜底」）；
- ``global``：全局兜底开启但本店无专属配置（徽标「全局兜底」）；
- ``None``：全局兜底未开启且本店无专属配置（无徽标）。
回复链路消费顺序：店铺专属兜底 > 全局兜底 > 无兜底（ai_handler）。
"""
import json
import os
import time
from pathlib import Path

MAX_TEXT_CHARS = 500


def _config_path(root: str) -> Path:
    return Path(root) / "runtime" / "shop_fallback_config.json"


def _load(root: str) -> dict:
    try:
        payload = json.loads(_config_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def get_fallback(root: str, sid: str) -> dict | None:
    """返回本店兜底配置 ``{"enabled": bool, "text": str, "updated_at": float}``。

    无配置或数据损坏返回 None；损坏条目按无配置处理（fail-closed）。
    """
    if not isinstance(sid, str) or not sid.strip():
        return None
    entry = _load(root).get(sid)
    if not isinstance(entry, dict):
        return None
    enabled = entry.get("enabled")
    text = entry.get("text")
    if not isinstance(enabled, bool) or not isinstance(text, str):
        return None
    return {"enabled": enabled, "text": text,
            "updated_at": float(entry.get("updated_at") or 0.0)}


def set_fallback(root: str, sid: str, enabled: bool, text: str) -> dict:
    """写入本店兜底配置（启用时话术不得为空，上限 500 字）。"""
    if not isinstance(sid, str) or not sid.strip():
        raise ValueError("sid_required")
    if not isinstance(enabled, bool):
        raise ValueError("enabled_must_be_bool")
    if not isinstance(text, str):
        raise ValueError("text_must_be_str")
    if enabled and not text.strip():
        raise ValueError("text_required_when_enabled")
    payload = _load(root)
    if not enabled and not text.strip():
        payload.pop(sid, None)
    else:
        payload[sid] = {"enabled": enabled, "text": text[:MAX_TEXT_CHARS],
                        "updated_at": time.time()}
    path = _config_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return get_fallback(root, sid) or {}


def fallback_mode(root: str, sid: str, global_enabled: bool | None) -> str | None:
    """店铺卡徽标三态：shop / global / None。"""
    entry = get_fallback(root, sid)
    if entry and entry["enabled"] and entry["text"].strip():
        return "shop"
    if global_enabled is True:
        return "global"
    return None


def clarification_text(sid: str, *, root=None, read_config=None, now=None,
                       include_global: bool = True) -> str:
    """Configured wording when a buyer's question cannot be answered.

    ``include_global=False`` restricts the lookup to the shop-specific
    clarification text: the global fallback (``config.json global_fallback``)
    is a last-resort acknowledgement, not a substitute for an AI answer that
    is already specific to the buyer's question.
    """
    from datetime import datetime, time as wall_time
    if root is None:
        root = Path(__file__).resolve().parents[1]
    entry = get_fallback(root, sid)
    if entry and entry["enabled"] and entry["text"].strip():
        return entry["text"].strip()[:MAX_TEXT_CHARS]
    if not include_global:
        return ""
    if read_config is None:
        from config import get_config as read_config
    policy = read_config("global_fallback", {})
    if not isinstance(policy, dict) or policy.get("enabled") is not True:
        return ""
    value = policy.get("content")
    if not isinstance(value, str) or not value.strip():
        return ""
    try:
        start = wall_time.fromisoformat(policy.get("start", "00:00:00"))
        end = wall_time.fromisoformat(policy.get("end", "23:59:59"))
        current = (now or datetime.now()).time().replace(microsecond=0)
        active = start <= current <= end if start <= end else current >= start or current <= end
    except (ValueError, TypeError):
        return ""
    return value.strip()[:MAX_TEXT_CHARS] if active else ""
