"""Read the seven OneDesk-parity global settings from config.json.

These keys are GLOBAL defaults. Per-shop stores (``reception_reply_timing``,
``reception_shop_settings`` and the ``auto_reply_handoff`` policy) take
precedence when present; these readers only supply the fallback a shop uses
when it has no own configuration.

Every reader validates types and ranges and returns a conservative default on
mismatch, so a malformed value can never silently enable or disable a
safety-relevant behaviour (keyword handoff, fallback, marker).
"""
from config import config as _default_config


def _store(config_store):
    if config_store is not None:
        return config_store
    return _default_config


def _section(config_store, key):
    value = _store(config_store).get(key, {})
    return value if isinstance(value, dict) else {}


def reply_time(config_store=None):
    """-> {"normal": int 0-5, "first": int 0-5} seconds."""
    section = _section(config_store, "reply_time")
    normal, first = section.get("normal", 3), section.get("first", 2)
    if type(normal) is not int or not 0 <= normal <= 5:
        normal = 3
    if type(first) is not int or not 0 <= first <= 5:
        first = 2
    return {"normal": normal, "first": first}


def human_coop(config_store=None):
    """-> {"enabled": bool, "wait": int 10-120} seconds."""
    section = _section(config_store, "human_coop")
    enabled, wait = section.get("enabled", True), section.get("wait", 30)
    if type(enabled) is not bool:
        enabled = True
    if type(wait) is not int or not 10 <= wait <= 120:
        wait = 30
    return {"enabled": enabled, "wait": wait}


def auto_reply_marker(config_store=None):
    """-> {"enabled": bool, "text": str 1-16 chars}. Empty text means no prefix."""
    section = _section(config_store, "auto_reply_marker")
    enabled, text = section.get("enabled", False), section.get("text", "")
    if type(enabled) is not bool:
        enabled = False
    if not isinstance(text, str):
        text = ""
    text = text.strip()[:16]
    return {"enabled": enabled, "text": text}


def keyword_handoff(config_store=None):
    """-> tuple[str, ...] deduplicated handoff keywords (max 200)."""
    section = _section(config_store, "keyword_handoff")
    words = section.get("keywords", [])
    if not isinstance(words, list):
        return ()
    cleaned = []
    for word in words:
        if isinstance(word, str) and word.strip() and word.strip() not in cleaned:
            cleaned.append(word.strip())
            if len(cleaned) >= 200:
                break
    return tuple(cleaned)


def handoff_notify(config_store=None):
    """-> {"voice_enabled": bool, "order_note_enabled": bool}."""
    section = _section(config_store, "handoff_notify")
    return {"voice_enabled": section.get("voice_enabled", False) is True,
            "order_note_enabled": section.get("order_note_enabled", False) is True}


def cross_shop_notice(config_store=None):
    """-> "realtime" | "30min" | "off" (conservative default "30min")."""
    section = _section(config_store, "cross_shop_notice")
    mode = section.get("mode", "30min")
    return mode if mode in ("realtime", "30min", "off") else "30min"


def global_earliest_send_at(observed_at, is_first=True, config_store=None):
    """全局 reply_time + human_coop 的发送时刻（无单店节奏配置时回落）。

    返回 ``observed_at + human_wait + reply_delay``；参数非数值时原样返回。
    """
    if not isinstance(observed_at, (int, float)):
        return observed_at
    coop = human_coop(config_store)
    timing = reply_time(config_store)
    wait = coop["wait"] if coop["enabled"] else 0
    delay = timing["first"] if is_first else timing["normal"]
    return observed_at + wait + delay


def global_fallback(config_store=None):
    """-> {"enabled", "start", "end", "delay", "ai_fallback", "content"}."""
    section = _section(config_store, "global_fallback")
    enabled, ai_fallback = section.get("enabled", False), section.get("ai_fallback", True)
    start, end = section.get("start", "00:00:00"), section.get("end", "23:59:59")
    delay, content = section.get("delay", 30), section.get("content", "")
    if type(enabled) is not bool:
        enabled = False
    if type(ai_fallback) is not bool:
        ai_fallback = True
    if not isinstance(start, str):
        start = "00:00:00"
    if not isinstance(end, str):
        end = "23:59:59"
    if type(delay) is not int or not 5 <= delay <= 86400:
        delay = 30
    if not isinstance(content, str):
        content = ""
    return {"enabled": enabled, "start": start, "end": end,
            "delay": delay, "ai_fallback": ai_fallback, "content": content.strip()}
