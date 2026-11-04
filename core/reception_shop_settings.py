"""Local AI preferences keyed only by platform and explicit official shop ID.

This store does not verify an identity, read profiles, generate replies or arm
automation. Callers must supply a verified official scope; no display name,
legacy account or browser-session fallback exists here.
"""
from __future__ import annotations

import copy
import json
import os
import re
import threading
import uuid
from pathlib import Path

from core.embedded_sessions import DEFAULT_PATH


SETTINGS_PATH = DEFAULT_PATH.parent / "reception_shop_settings.json"
REPLY_STYLES = ("萝莉型", "可爱型", "实用性", "专业型", "热情型", "高冷型", "幽默型",
                "温柔型", "霸气型", "文艺型", "耿直型", "佛系型", "御姐型")
LEGACY_REPLY_STYLES = ("简短自然", "耐心说明", "专业简洁")
# Changing the selectable catalogue must not silently change existing defaults.
DEFAULT_REPLY_STYLE = "简短自然"
DEFAULT_SETTINGS = {"instructions": "", "knowledge_context": "", "reply_style": DEFAULT_REPLY_STYLE, "reply_prefix": ""}
_FIELDS = set(DEFAULT_SETTINGS)
_SOURCE_FIELDS = {"internal_shop_id", "channel_name", "official_shop_id"}
_LOCK = threading.RLock()


class ReceptionShopSettingsError(ValueError):
    pass


def _scope(platform, shop_id):
    if not isinstance(platform, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", platform):
        raise ReceptionShopSettingsError("平台标识无效")
    if (not isinstance(shop_id, str) or not 0 < len(shop_id) <= 256 or shop_id != shop_id.strip()
            or shop_id.casefold() in {"0", "-1", "unknown", "none", "null", "unverified"}
            or any(char.isspace() or ord(char) < 32 or ord(char) == 127 for char in shop_id)):
        raise ReceptionShopSettingsError("请提供已核验的官方店铺 ID")
    return platform, shop_id


def normalize_knowledge_source(value):
    """An explicit reference into the existing DB; never an account binding."""
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != _SOURCE_FIELDS
            or type(value["internal_shop_id"]) is not int or not 0 < value["internal_shop_id"] <= 2**63 - 1):
        raise ReceptionShopSettingsError("共享知识源引用无效，请重新选择原知识库店铺")
    channel, shop_id = _scope(value["channel_name"], value["official_shop_id"])
    return {"internal_shop_id": value["internal_shop_id"], "channel_name": channel, "official_shop_id": shop_id}


def _settings(value):
    if not isinstance(value, dict) or not _FIELDS <= set(value) or set(value) - (_FIELDS | {"knowledge_source", "service_profile"}):
        raise ReceptionShopSettingsError("店铺 AI 配置字段无效")
    result = {}
    for field, limit in (("instructions", 6000), ("knowledge_context", 6000), ("reply_prefix", 80)):
        text = value[field]
        if (not isinstance(text, str) or len(text) > limit
                or any((ord(char) < 32 and (field == "reply_prefix" or char not in "\n\t"))
                       or ord(char) == 127 for char in text)):
            raise ReceptionShopSettingsError("店铺 AI 配置文本无效或超过长度限制")
        result[field] = text.strip()
    if value["reply_style"] not in REPLY_STYLES + LEGACY_REPLY_STYLES or not isinstance(value["reply_style"], str):
        raise ReceptionShopSettingsError("回复风格不在可选范围内")
    result["reply_style"] = value["reply_style"]
    if "knowledge_source" in value:
        result["knowledge_source"] = normalize_knowledge_source(value["knowledge_source"])
    if "service_profile" in value:
        from core.reception_service_profile import normalize_service_profile
        try:
            result["service_profile"] = normalize_service_profile(value["service_profile"])
        except ValueError as exc:
            raise ReceptionShopSettingsError(str(exc)) from exc
    return result


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ReceptionShopSettingsError("店铺 AI 配置包含重复字段")
        result[key] = value
    return result


class ReceptionShopSettingsStore:
    def __init__(self, path=SETTINGS_PATH):
        self.path = Path(path).expanduser().resolve()

    def _read(self):
        try:
            with self.path.open("r", encoding="utf-8") as stream:
                payload = json.load(stream, object_pairs_hook=_unique_object)
        except FileNotFoundError:
            return {}
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ReceptionShopSettingsError("店铺 AI 配置读取失败，请保留原文件后检查") from exc
        if (not isinstance(payload, dict) or set(payload) != {"schema_version", "shops"}
                or type(payload["schema_version"]) is not int or payload["schema_version"] != 1
                or not isinstance(payload["shops"], dict)):
            raise ReceptionShopSettingsError("店铺 AI 配置版本或格式无效")
        for platform, shops in payload["shops"].items():
            if not isinstance(shops, dict):
                raise ReceptionShopSettingsError("店铺 AI 配置范围无效")
            # An empty map still has to carry a valid platform key.
            _scope(platform, "platform-validation")
            for shop_id, settings in shops.items():
                _scope(platform, shop_id)
                _settings(settings)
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
            raise ReceptionShopSettingsError("店铺 AI 配置保存失败，未确认已写入") from exc
        finally:
            temporary.unlink(missing_ok=True)

    def get(self, platform, shop_id):
        platform, shop_id = _scope(platform, shop_id)
        with _LOCK:
            settings = self._read().get(platform, {}).get(shop_id)
            return _settings(settings) if settings is not None else {}

    def save(self, platform, shop_id, settings):
        platform, shop_id = _scope(platform, shop_id)
        settings = _settings(settings)
        with _LOCK:
            shops = self._read()  # Never overwrite a corrupt existing file.
            shops.setdefault(platform, {})[shop_id] = settings
            self._write(shops)
        return copy.deepcopy(settings)

    def copy_preferences(self, source_platform, source_shop_id, target_platform, target_shop_id):
        source = _scope(source_platform, source_shop_id)
        target = _scope(target_platform, target_shop_id)
        if source == target:
            raise ReceptionShopSettingsError("请选择另一家已核验店铺")
        with _LOCK:
            shops = self._read()
            settings = shops.get(source[0], {}).get(source[1])
            if settings is None:
                raise ReceptionShopSettingsError("请先保存源店铺配置后再复制")
            target_settings = _settings(shops.get(target[0], {}).get(target[1], DEFAULT_SETTINGS))
            for field in ("instructions", "reply_style", "reply_prefix"):
                target_settings[field] = settings[field]
            target_settings = _settings(target_settings)
            shops.setdefault(target[0], {})[target[1]] = target_settings
            self._write(shops)
        return copy.deepcopy(target_settings)

    def copy_basic_configuration(self, source_platform, source_shop_id, targets, *,
                                 expected_source=None, expected_targets=None):
        """Copy six-step configuration in one commit, preserving other fields."""
        source = _scope(source_platform, source_shop_id)
        if not isinstance(targets, (list, tuple)) or not 0 < len(targets) <= 1000:
            raise ReceptionShopSettingsError("请选择需要复制到的店铺")
        normalized = []
        for target in targets:
            if not isinstance(target, (tuple, list)) or len(target) != 2:
                raise ReceptionShopSettingsError("复制目标范围无效")
            scope = _scope(*target)
            if scope == source or scope in normalized:
                raise ReceptionShopSettingsError("复制目标不能包含源店铺或重复店铺")
            normalized.append(scope)
        if expected_targets is not None and set(expected_targets) != set(normalized):
            raise ReceptionShopSettingsError("复制目标核对记录不完整")
        with _LOCK:
            shops = self._read()
            raw_source = shops.get(source[0], {}).get(source[1])
            if raw_source is None or "service_profile" not in raw_source:
                raise ReceptionShopSettingsError("请先完成并保存源店铺的六步基础配置")
            source_settings = _settings(raw_source)
            if expected_source is not None and source_settings != expected_source:
                raise ReceptionShopSettingsError("源配置已变化，请重新打开复制窗口")
            result = {}
            for target in normalized:
                previous = shops.get(target[0], {}).get(target[1])
                actual = _settings(previous) if previous is not None else {}
                if expected_targets is not None and actual != expected_targets[target]:
                    raise ReceptionShopSettingsError("目标配置已变化，请重新打开复制窗口")
                updated = copy.deepcopy(actual or DEFAULT_SETTINGS)
                # Only the six-step fields; instructions, knowledge/source and
                # prefix belong to each target and must remain untouched.
                updated["reply_style"] = source_settings["reply_style"]
                updated["service_profile"] = copy.deepcopy(source_settings["service_profile"])
                result[target] = _settings(updated)
            for (platform, shop_id), settings in result.items():
                shops.setdefault(platform, {})[shop_id] = settings
            self._write(shops)
        return copy.deepcopy(result)
