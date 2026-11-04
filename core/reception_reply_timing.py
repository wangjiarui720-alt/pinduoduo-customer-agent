"""Reply pacing and unanswered-timeout fallback preferences per shop.

This store holds timing preferences only. It never observes a page, generates
a reply, sends a message or decides identity. Two separate behaviours are
configured here:

* pacing -- how long an automatic reply waits after an eligible buyer message,
  so a human agent can answer first and so the reply does not look instant;
* fallback -- a shop-written sentence used when a buyer message stayed
  unanswered past its timeout.

Everything is disabled by default: existing shops keep their current timing
until someone turns these preferences on for that shop.
"""
from __future__ import annotations

import copy
import json
import os
import threading
import time
import uuid
from pathlib import Path

from core.embedded_sessions import DEFAULT_PATH


TIMING_PATH = DEFAULT_PATH.parent / "reception_reply_timing.json"
# Reference ranges: 0-5 s human-like delay, 10-120 s human-priority window.
MIN_DELAY_SECONDS = 0
MAX_DELAY_SECONDS = 5
MIN_HUMAN_WAIT_SECONDS = 10
MAX_HUMAN_WAIT_SECONDS = 120
MIN_TIMEOUT_SECONDS = 30
MAX_TIMEOUT_SECONDS = 3600
MAX_FALLBACK_CHARS = 500
DEFAULT_TIMING = {
    "enabled": False,
    "human_wait_seconds": 10,
    "first_reply_delay_seconds": 1,
    "followup_reply_delay_seconds": 0,
    "timeout_fallback_enabled": False,
    "timeout_fallback_seconds": 300,
    "fallback_text": "",
}
_FIELDS = set(DEFAULT_TIMING)
_BOOL_FIELDS = ("enabled", "timeout_fallback_enabled")
_LOCK = threading.RLock()


class ReceptionReplyTimingError(ValueError):
    pass


def _scope(platform, shop_id):
    if not isinstance(platform, str) or platform not in {"pinduoduo", "douyin"}:
        raise ReceptionReplyTimingError("平台不受支持")
    if (not isinstance(shop_id, str) or not 0 < len(shop_id) <= 256 or shop_id != shop_id.strip()
            or shop_id.casefold() in {"0", "-1", "unknown", "none", "null", "unverified"}
            or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in shop_id)):
        raise ReceptionReplyTimingError("请提供已核验的官方店铺 ID")
    return platform, shop_id


def _bounded_seconds(value, label, low, high):
    if isinstance(value, bool) or type(value) is not int or not low <= value <= high:
        raise ReceptionReplyTimingError(f"{label}必须是{low}到{high}的整数秒")
    return value


def validate_timing(values):
    if not isinstance(values, dict) or set(values) - _FIELDS:
        raise ReceptionReplyTimingError("回复节奏配置字段无效")
    result = dict(DEFAULT_TIMING)
    result.update(values)
    if set(result) != _FIELDS:
        raise ReceptionReplyTimingError("回复节奏配置字段无效")
    for field in _BOOL_FIELDS:
        if type(result[field]) is not bool:
            raise ReceptionReplyTimingError("回复节奏开关必须是布尔值")
    result["human_wait_seconds"] = _bounded_seconds(
        result["human_wait_seconds"], "人工优先等待", MIN_HUMAN_WAIT_SECONDS, MAX_HUMAN_WAIT_SECONDS)
    result["first_reply_delay_seconds"] = _bounded_seconds(
        result["first_reply_delay_seconds"], "首问延时", MIN_DELAY_SECONDS, MAX_DELAY_SECONDS)
    result["followup_reply_delay_seconds"] = _bounded_seconds(
        result["followup_reply_delay_seconds"], "追问延时", MIN_DELAY_SECONDS, MAX_DELAY_SECONDS)
    result["timeout_fallback_seconds"] = _bounded_seconds(
        result["timeout_fallback_seconds"], "未答超时", MIN_TIMEOUT_SECONDS, MAX_TIMEOUT_SECONDS)
    text = result["fallback_text"]
    if (not isinstance(text, str) or len(text) > MAX_FALLBACK_CHARS
            or any(ord(char) < 32 and char not in "\n\t" or ord(char) == 127 for char in text)):
        raise ReceptionReplyTimingError(f"兜底回复为空或超过{MAX_FALLBACK_CHARS}字")
    result["fallback_text"] = text.strip()
    if result["timeout_fallback_enabled"] and not result["fallback_text"]:
        raise ReceptionReplyTimingError("启用未答超时兜底时必须填写兜底回复")
    return result


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReceptionReplyTimingError("回复节奏配置包含重复字段")
        result[key] = value
    return result


class ReceptionReplyTimingStore:
    def __init__(self, path=TIMING_PATH):
        self.path = Path(path).expanduser().resolve()

    def _read(self):
        try:
            with self.path.open("r", encoding="utf-8") as stream:
                payload = json.load(stream, object_pairs_hook=_unique_object)
        except FileNotFoundError:
            return {}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ReceptionReplyTimingError("回复节奏配置读取失败，请保留原文件后检查") from exc
        if (not isinstance(payload, dict) or set(payload) != {"schema_version", "shops"}
                or type(payload["schema_version"]) is not int or payload["schema_version"] != 1
                or not isinstance(payload["shops"], dict)):
            raise ReceptionReplyTimingError("回复节奏配置版本或格式无效")
        for platform, shops in payload["shops"].items():
            if not isinstance(shops, dict):
                raise ReceptionReplyTimingError("回复节奏配置范围无效")
            _scope(platform, "platform-validation")
            for shop_id, values in shops.items():
                _scope(platform, shop_id)
                validate_timing(values)
        return payload["shops"]

    def _write(self, shops):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            with temporary.open("x", encoding="utf-8") as stream:
                json.dump({"schema_version": 1, "shops": shops}, stream, ensure_ascii=False,
                          indent=2, allow_nan=False)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(temporary, self.path)
        except OSError as exc:
            raise ReceptionReplyTimingError("回复节奏配置保存失败，未确认已写入") from exc
        finally:
            temporary.unlink(missing_ok=True)

    def get(self, platform, shop_id):
        """Return saved preferences, or the disabled default for unknown shops."""
        platform, shop_id = _scope(platform, shop_id)
        try:
            with _LOCK:
                values = self._read().get(platform, {}).get(shop_id)
        except ReceptionReplyTimingError:
            # An unreadable file must not stop reception; pacing simply stays
            # at its conservative default rather than guessing a new timing.
            return dict(DEFAULT_TIMING)
        return validate_timing(values) if values is not None else dict(DEFAULT_TIMING)

    def save(self, platform, shop_id, values):
        platform, shop_id = _scope(platform, shop_id)
        values = validate_timing(values)
        with _LOCK:
            shops = self._read()
            shops.setdefault(platform, {})[shop_id] = values
            self._write(shops)
        return copy.deepcopy(values)

    def clear(self, platform, shop_id):
        platform, shop_id = _scope(platform, shop_id)
        with _LOCK:
            shops = self._read()
            if shops.get(platform, {}).pop(shop_id, None) is None:
                return False
            self._write(shops)
        return True


def delay_seconds(timing, *, is_first=True):
    """Human-like delay applied after the human-priority window has elapsed."""
    if not isinstance(timing, dict) or timing.get("enabled") is not True:
        return 0
    key = "first_reply_delay_seconds" if is_first else "followup_reply_delay_seconds"
    value = timing.get(key, 0)
    if isinstance(value, bool) or type(value) is not int or not 0 <= value <= MAX_DELAY_SECONDS:
        return 0
    return value


def human_wait_seconds(timing):
    """How long a human agent gets to answer before the automatic reply may go."""
    if not isinstance(timing, dict) or timing.get("enabled") is not True:
        return 0
    value = timing.get("human_wait_seconds", 0)
    if isinstance(value, bool) or type(value) is not int or value < 0:
        return 0
    return min(value, MAX_HUMAN_WAIT_SECONDS)


def earliest_send_at(timing, observed_at, *, is_first=True):
    """Monotonic instant before which no automatic reply for this turn may go.

    Returns ``observed_at`` when pacing is off, so callers keep sending as soon
    as every other gate passes.
    """
    if not isinstance(observed_at, (int, float)):
        return observed_at
    return observed_at + human_wait_seconds(timing) + delay_seconds(timing, is_first=is_first)


def fallback_text(timing):
    """The shop's own timeout sentence; empty when the fallback is not armed."""
    if not isinstance(timing, dict) or timing.get("timeout_fallback_enabled") is not True:
        return ""
    text = timing.get("fallback_text", "")
    return text.strip() if isinstance(text, str) else ""


_TIMING_CACHE = {}
_TIMING_CACHE_TTL = 1.0
_CACHE_LOCK = threading.RLock()


def cached_timing(platform, shop_id, clock=None, store=None):
    """Read preferences at most once per second per shop.

    Pacing is consulted on every UI tick, so the JSON file must not be read
    that often. The default keeps the existing no-delay behaviour whenever the
    file cannot be read.
    """
    clock = clock or time.monotonic
    key = (platform, shop_id)
    now = clock()
    try:
        with _CACHE_LOCK:
            hit = _TIMING_CACHE.get(key)
            if hit is not None and now - hit[0] < _TIMING_CACHE_TTL:
                return hit[1]
        values = (store or ReceptionReplyTimingStore()).get(platform, shop_id)
    except Exception:
        values = dict(DEFAULT_TIMING)
    with _CACHE_LOCK:
        _TIMING_CACHE[key] = (now, values)
    return values


def fallback_due(timing, first_seen_at, now, *, already_used=False):
    """Whether an unanswered message has waited past the configured timeout."""
    if already_used or not fallback_text(timing):
        return False
    timeout = timing.get("timeout_fallback_seconds", 0)
    if isinstance(timeout, bool) or type(timeout) is not int or timeout <= 0:
        return False
    if not isinstance(first_seen_at, (int, float)) or not isinstance(now, (int, float)):
        return False
    return now - first_seen_at >= timeout
