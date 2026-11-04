"""Local native-reception reply rules; no browser, network, or send actions."""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from collections.abc import Mapping
from pathlib import Path


DEFAULT_PATH = Path(__file__).resolve().parents[1] / "runtime" / "reception_reply_strategies.json"
PLATFORMS = {"all", "pinduoduo", "douyin"}
# How a keyword is compared against the buyer's message. "contains" is the
# historical behavior and stays the default so saved rules keep matching.
MATCH_MODES = ("contains", "regex", "whole")
# Which conversation turn a rule may fire on. "first" is the buyer's opening
# message; "followup" requires a previous buyer message in the same snapshot.
TURN_SCOPES = ("any", "first", "followup")
_LOCK = threading.RLock()
_FIELDS = {"id", "name", "enabled", "platform", "shop_id", "keywords", "excluded_keywords",
           "priority", "reply", "direct_reply", "goods_ids",
           "match_mode", "turn_scope", "handoff"}
# Rules saved before match_mode/turn_scope/handoff existed. They are read with
# the historical defaults instead of being rejected as an incomplete record.
_LEGACY_FIELDS = _FIELDS - {"match_mode", "turn_scope", "handoff"}
EXCHANGE_FORMAT = "native-reception-reply-rules"
MAX_EXCHANGE_BYTES = 64 * 1024 * 1024
_EXCHANGE_FIELDS = _FIELDS - {"enabled"}
_PUNCTUATION = "[\u3002\uff0c\uff01\uff1f\u3001\uff1b\uff1a,.;:!?\\s]+"


class ReceptionReplyStrategyError(ValueError):
    pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReceptionReplyStrategyError("回复规则文件含重复字段，请保留原文件后修复")
        result[key] = value
    return result


def _text(value, label, limit, *, empty=False):
    if not isinstance(value, str):
        raise ReceptionReplyStrategyError(f"{label}必须是文本")
    value = value.strip()
    if (not value and not empty) or len(value) > limit or "\x00" in value:
        raise ReceptionReplyStrategyError(f"{label}为空或超过长度限制（{limit}字）")
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise ReceptionReplyStrategyError(f"{label}包含无效Unicode文本") from None
    return value


def official_id_present(value):
    return (isinstance(value, str) and 0 < len(value) <= 256 and value == value.strip()
            and value.casefold() not in {"0", "-1", "unknown", "none", "null"}
            and not value.startswith("shop_")
            and not any(char.isspace() or ord(char) < 32 for char in value))


def _terms(value, label, *, required=False, identifiers=False):
    if not isinstance(value, list) or len(value) > 100:
        raise ReceptionReplyStrategyError(f"{label}必须是最多100项的列表")
    result = []
    for item in value:
        item = _text(item, label, 256 if identifiers else 200)
        if identifiers and not official_id_present(item):
            raise ReceptionReplyStrategyError(f"{label}包含无效官方ID")
        if item not in result:
            result.append(item)
    if required and not result:
        raise ReceptionReplyStrategyError("至少填写一个触发关键词")
    return result


def validate_rule(rule, *, stored=False):
    if not isinstance(rule, Mapping) or set(rule) - _FIELDS:
        raise ReceptionReplyStrategyError("回复规则字段格式错误")
    if stored and set(rule) != _FIELDS and set(rule) != _LEGACY_FIELDS:
        raise ReceptionReplyStrategyError("已存回复规则字段不完整，请保留原文件后修复")
    result = dict(rule)
    result.setdefault("id", uuid.uuid4().hex)
    result.setdefault("enabled", False)
    result.setdefault("platform", "all")
    result.setdefault("shop_id", "")
    result.setdefault("excluded_keywords", [])
    result.setdefault("priority", 0)
    result.setdefault("direct_reply", False)
    result.setdefault("goods_ids", [])
    result.setdefault("match_mode", "contains")
    result.setdefault("turn_scope", "any")
    result.setdefault("handoff", False)
    try:
        if not isinstance(result["id"], str) or uuid.UUID(result["id"]).hex != result["id"]:
            raise ValueError()
    except (ValueError, AttributeError):
        raise ReceptionReplyStrategyError("规则ID必须是规范UUID") from None
    result["name"] = _text(result.get("name"), "规则名称", 80)
    result["reply"] = _text(result.get("reply"), "回复内容", 2000)
    for field in ("enabled", "direct_reply", "handoff"):
        if type(result[field]) is not bool:
            raise ReceptionReplyStrategyError("启用、直接回复和转人工开关必须是布尔值")
    if not isinstance(result["match_mode"], str) or result["match_mode"] not in MATCH_MODES:
        raise ReceptionReplyStrategyError("关键词匹配方式不受支持")
    if not isinstance(result["turn_scope"], str) or result["turn_scope"] not in TURN_SCOPES:
        raise ReceptionReplyStrategyError("生效轮次不受支持")
    if not isinstance(result["platform"], str) or result["platform"] not in PLATFORMS:
        raise ReceptionReplyStrategyError("规则平台不受支持")
    result["shop_id"] = _text(result["shop_id"], "官方店铺ID", 256, empty=True)
    if result["shop_id"] and (not official_id_present(result["shop_id"]) or result["platform"] == "all"):
        raise ReceptionReplyStrategyError("指定官方店铺时必须指定其平台")
    if type(result["priority"]) is not int or not -1_000_000 <= result["priority"] <= 1_000_000:
        raise ReceptionReplyStrategyError("优先级必须是-1000000到1000000的整数")
    result["keywords"] = _terms(result.get("keywords"), "触发关键词", required=True)
    result["excluded_keywords"] = _terms(result["excluded_keywords"], "排除关键词")
    result["goods_ids"] = _terms(result["goods_ids"], "官方商品ID", identifiers=True)
    if result["match_mode"] == "regex" and not compile_keywords(result["keywords"]):
        raise ReceptionReplyStrategyError("触发关键词不是可用的正则表达式")
    return result


def compile_keywords(keywords):
    """Compile regex keywords once. Invalid patterns make the rule unusable.

    A rule that cannot be compiled must never silently match nothing: returning
    None lets the resolver skip it, so a typo cannot disable a handoff rule
    while appearing to be enabled.
    """
    compiled = []
    for pattern in keywords:
        try:
            compiled.append(re.compile(pattern))
        except (re.error, RecursionError, ValueError, OverflowError, TypeError):
            return None
    return compiled


def _normalized_segments(text):
    """Split buyer text into punctuation-delimited, case-folded segments."""
    return [segment for segment in re.split(_PUNCTUATION, text.casefold()) if segment]


def keyword_hits(text, keyword, mode):
    """Return True when one keyword matches the buyer text under ``mode``."""
    if mode == "regex":
        try:
            return re.search(keyword, text) is not None
        except (re.error, RecursionError, ValueError, OverflowError, TypeError):
            return False
    if mode == "whole":
        # A whole-message match also accepts one complete sentence inside a
        # longer message, so "什么时候发货？" matches a rule for "什么时候发货".
        target = re.sub(_PUNCTUATION, "", keyword.casefold())
        return bool(target) and target in _normalized_segments(text)
    return keyword.casefold() in text


def _atomic_json_write(path, payload):
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with temporary.open("x", encoding="utf-8") as handle:
            json.dump(payload, handle, ensure_ascii=False, indent=2, allow_nan=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except (OSError, UnicodeError) as exc:
        raise ReceptionReplyStrategyError("回复规则保存失败，未确认写入；请检查文件权限或磁盘") from exc
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass


def _read_exchange(path):
    try:
        with Path(path).open("rb") as handle:
            content = handle.read(MAX_EXCHANGE_BYTES + 1)
        if len(content) > MAX_EXCHANGE_BYTES:
            raise ReceptionReplyStrategyError("导入文件超过64MB，整批未导入")
        payload = json.loads(content.decode("utf-8-sig"), object_pairs_hook=_unique_object)
    except ReceptionReplyStrategyError:
        raise
    except (OSError, UnicodeError, ValueError, RecursionError) as exc:
        raise ReceptionReplyStrategyError("导入文件不是可读取的UTF-8 JSON，整批未导入") from exc
    if (not isinstance(payload, dict) or set(payload) != {"format", "schema_version", "rules"}
            or payload["format"] != EXCHANGE_FORMAT or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1 or not isinstance(payload["rules"], list)
            or not 1 <= len(payload["rules"]) <= 10000):
        raise ReceptionReplyStrategyError("请选择本页导出的v1规则JSON（1至10000条），整批未导入")
    legacy_exchange = _LEGACY_FIELDS - {"enabled"}
    rules = []
    for rule in payload["rules"]:
        if not isinstance(rule, dict) or (set(rule) != _EXCHANGE_FIELDS
                                          and set(rule) != legacy_exchange):
            raise ReceptionReplyStrategyError("导入规则字段不完整或含额外字段；格式不含enabled、账号或凭据")
        rules.append(validate_rule({**rule, "enabled": False}, stored=True))
    if len({rule["id"] for rule in rules}) != len(rules):
        raise ReceptionReplyStrategyError("导入文件内UUID重复，整批未导入；请为新增规则使用不同UUID")
    return rules


class ReceptionReplyStrategyStore:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DEFAULT_PATH

    def _read(self):
        if not self.path.exists():
            return []
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"), object_pairs_hook=_unique_object)
        except ReceptionReplyStrategyError:
            raise
        except (OSError, UnicodeError, ValueError, RecursionError) as exc:
            raise ReceptionReplyStrategyError("回复规则读取失败，请保留原文件并检查") from exc
        if (not isinstance(payload, dict) or set(payload) != {"schema_version", "rules"}
                or type(payload["schema_version"]) is not int or payload["schema_version"] != 1
                or not isinstance(payload["rules"], list) or len(payload["rules"]) > 10000):
            raise ReceptionReplyStrategyError("回复规则文件版本或格式不受支持，请保留原文件")
        rules = [validate_rule(rule, stored=True) for rule in payload["rules"]]
        if len({rule["id"] for rule in rules}) != len(rules):
            raise ReceptionReplyStrategyError("回复规则ID重复，请保留原文件后修复")
        return rules

    def list_rules(self):
        with _LOCK:
            return copy.deepcopy(self._read())

    load = list_rules

    def _write(self, rules):
        _atomic_json_write(self.path, {"schema_version": 1, "rules": rules})

    def export_rules(self, path):
        """Export all persisted rules and scopes, without activation or host data."""
        destination = Path(path)
        if destination.resolve() == self.path.resolve():
            raise ReceptionReplyStrategyError("导出文件不能覆盖正在使用的本地规则库，请另选JSON文件")
        with _LOCK:
            rules = [{key: value for key, value in rule.items() if key in _EXCHANGE_FIELDS}
                     for rule in self._read()]
            payload = {"format": EXCHANGE_FORMAT, "schema_version": 1, "rules": rules}
            if len(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8")) > MAX_EXCHANGE_BYTES:
                raise ReceptionReplyStrategyError("导出内容超过64MB，未修改目标文件")
            _atomic_json_write(destination, payload)
        return len(rules)

    def import_rules(self, path):
        """Validate the whole batch, reject UUID collisions, then append disabled."""
        incoming = _read_exchange(path)
        with _LOCK:
            existing = self._read()
            ids = {rule["id"] for rule in existing}
            if any(rule["id"] in ids for rule in incoming):
                raise ReceptionReplyStrategyError("UUID与现有规则冲突，整批未导入；不会覆盖，请为新增规则使用不同UUID")
            if len(existing) + len(incoming) > 10000:
                raise ReceptionReplyStrategyError("导入后规则数量超过10000条，整批未导入")
            self._write(existing + incoming)
        return copy.deepcopy(incoming)

    def save_rule(self, rule):
        validated = validate_rule(rule)
        with _LOCK:
            rules = self._read()  # Never replace a corrupt file with an empty list.
            for index, existing in enumerate(rules):
                if existing["id"] == validated["id"]:
                    rules[index] = validated
                    break
            else:
                if len(rules) >= 10000:
                    raise ReceptionReplyStrategyError("规则数量已达上限")
                rules.append(validated)
            self._write(rules)
        return copy.deepcopy(validated)

    def delete_rule(self, rule_id):
        with _LOCK:
            rules = self._read()
            remaining = [rule for rule in rules if rule["id"] != rule_id]
            if len(remaining) == len(rules):
                raise ReceptionReplyStrategyError("规则不存在，请刷新后重试")
            self._write(remaining)

    def set_enabled(self, rule_id, enabled):
        if type(enabled) is not bool:
            raise ReceptionReplyStrategyError("启用状态必须是布尔值")
        with _LOCK:
            for rule in self._read():
                if rule["id"] == rule_id:
                    rule["enabled"] = enabled
                    return self.save_rule(rule)
        raise ReceptionReplyStrategyError("规则不存在，请刷新后重试")


def buyer_turn_count(snapshot):
    """Count buyer messages already present in the snapshot's own history.

    An empty history is not proof of a first question: the current page readers
    do not always carry prior turns. Callers must treat 0 as "unknown, at least
    no earlier buyer message is visible" rather than a proven opening message.
    """
    history = getattr(snapshot, "history", None)
    if not isinstance(history, (list, tuple)):
        return 0
    count = 0
    for item in history:
        if isinstance(item, Mapping) and item.get("role") == "user":
            content = item.get("content")
            if isinstance(content, str) and content.strip():
                count += 1
    return count


class ReceptionReplyStrategyResolver:
    def __init__(self, store=None):
        self.store = store if store is not None else ReceptionReplyStrategyStore()

    def resolve(self, job):
        snapshot = getattr(job, "snapshot", None)
        if (snapshot is None or getattr(snapshot, "identity_verified", False) is not True
                or getattr(snapshot, "platform", None) not in {"pinduoduo", "douyin"}
                or not official_id_present(getattr(snapshot, "shop_id", None))):
            return None
        text = getattr(snapshot, "source_text", None)
        if not isinstance(text, str) or not text.strip():
            return None
        text = text.casefold()
        turns = buyer_turn_count(snapshot)
        for rule in sorted(self.store.list_rules(), key=lambda item: (-item["priority"], item["id"])):
            if not rule["enabled"] or rule["platform"] not in {"all", snapshot.platform}:
                continue
            if rule["shop_id"] and rule["shop_id"] != snapshot.shop_id:
                continue
            if rule["goods_ids"]:
                goods_id = getattr(snapshot, "goods_id", "")
                if not official_id_present(goods_id) or goods_id not in rule["goods_ids"]:
                    continue
            scope = rule.get("turn_scope", "any")
            if scope == "first" and turns > 0:
                continue
            # Without a visible earlier buyer message, "followup" cannot be
            # established; do not let it fire on an unproven later turn.
            if scope == "followup" and turns < 1:
                continue
            mode = rule.get("match_mode", "contains")
            if mode == "regex" and compile_keywords(rule["keywords"]) is None:
                continue
            if (not any(keyword_hits(text, word, mode) for word in rule["keywords"])
                    or any(word.casefold() in text for word in rule["excluded_keywords"])):
                continue
            key = "direct_reply" if rule["direct_reply"] else "reference_reply"
            return {"matched": True, "rule_id": rule["id"], "rule_name": rule["name"],
                    "match_mode": mode, "handoff": rule.get("handoff") is True, key: rule["reply"]}
        return None

    __call__ = resolve
