"""Persisted reply-scope preferences, independent of any shop's runtime arm.

The strict legacy classifier and native configured-scope check read the same
saved configuration. No message text, identity, sender or worker is stored.
"""
import json
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path


POLICY_KEY = "auto_reply_policy"
_CATEGORIES = ("logistics", "presale", "goods")
_POLICY_FIELDS = {"schema_version", "configured", *_CATEGORIES}
_HIGH_RISK = ("投诉", "举报", "平台介入", "差评", "骗子", "退款", "退货", "赔偿", "赔付",
              "维权", "假货", "欺诈", "起诉", "过敏", "破损", "漏发", "少发")
# Default high-risk handoff vocabulary. Ordinary aftersale words (退款/退货/
# 破损/漏发/少发) are deliberately excluded: the native chain is allowed to
# discuss aftersale questions, and only unrecoverable or adversarial signals
# hold a reply for a human. Shops may extend the list through configuration.
_RISK_CORE = ("投诉", "举报", "平台介入", "差评", "骗子", "假货", "欺诈", "起诉",
              "维权", "过敏", "律师", "工商", "消协", "曝光", "报警")
_KEYWORDS = {
    "logistics": ("物流", "快递", "发货", "到哪", "什么时候到", "运单", "多久到", "到货"),
    "goods": ("尺寸", "尺码", "颜色", "黑色", "白色", "材质", "库存", "有货", "面料", "版型"),
    "presale": ("售前", "怎么用", "多少钱", "价格", "优惠", "下单", "怎么拍", "怎么买", "购买", "包邮"),
}
_LABELS = {"logistics": "普通物流咨询", "presale": "普通售前咨询", "goods": "商品属性咨询"}


class AutoReplyPolicyError(ValueError):
    """A configuration cannot be read or durably saved; never allow by default."""


@dataclass(frozen=True)
class AutoReplyDecision:
    allowed: bool
    reason: str
    category: str


def _store(config_store):
    if config_store is not None:
        return config_store
    from config import config
    return config


def load_auto_reply_policy(*, config_store=None) -> dict:
    """Read the saved JSON, not Config.reload's silent error/default fallback."""
    try:
        store = _store(config_store)
        with Path(store.config_path).open("r", encoding="utf-8") as stream:
            payload = json.load(stream)
        if not isinstance(payload, dict):
            raise ValueError("invalid_config_root")
        from config import ConfigModel
        ConfigModel.model_validate(payload)
        if POLICY_KEY not in payload:
            return {"schema_version": 1, "configured": False, **dict.fromkeys(_CATEGORIES, True)}
        policy = payload[POLICY_KEY]
        if (not isinstance(policy, dict) or set(policy) != _POLICY_FIELDS
                or type(policy.get("schema_version")) is not int or policy["schema_version"] != 1
                or policy.get("configured") is not True
                or any(type(policy.get(key)) is not bool for key in _CATEGORIES)):
            raise ValueError("invalid_reply_policy")
        return dict(policy)
    except Exception as exc:
        raise AutoReplyPolicyError("自动回复范围配置不可读取或格式无效，已禁止自动发送") from exc


def save_auto_reply_policy(*, logistics: bool, presale: bool, goods: bool, config_store=None) -> dict:
    """Use the existing Config atomic writer and require its success result."""
    values = {"logistics": logistics, "presale": presale, "goods": goods}
    if any(type(value) is not bool for value in values.values()):
        raise AutoReplyPolicyError("自动回复范围开关必须为布尔值")
    policy = {"schema_version": 1, "configured": True, **values}
    try:
        store = _store(config_store)
        # Config.set mutates its cache before save() can return False. Isolate
        # that cache so an unrelated later save cannot activate a failed edit.
        # Its existing shared lock also serializes against normal Config saves.
        with getattr(store, "_lock", None) or nullcontext():
            load_auto_reply_policy(config_store=store)
            from config import Config
            writer = Config(config_path=store.config_path, auto_create=False)
            writer.set(POLICY_KEY, policy, save=False)
            if writer.save() is not True:
                raise OSError("reply_policy_not_saved")
            store.reload()
    except AutoReplyPolicyError:
        raise
    except Exception as exc:
        raise AutoReplyPolicyError("自动回复范围保存失败，未确认配置已更新") from exc
    return dict(policy)


def _classify(text, *, risk_advisory=False):
    value = text.strip() if isinstance(text, str) else ""
    if not risk_advisory and any(word in value for word in _HIGH_RISK):
        return value, ("high_risk",)
    return value, tuple(category for category, words in _KEYWORDS.items() if any(word in value for word in words))


def _decision(text, config_store, *, allow_unknown, risk_advisory=False):
    value, categories = _classify(text, risk_advisory=risk_advisory)
    if categories == ("high_risk",):
        return AutoReplyDecision(False, "命中高风险售后或投诉信号，转人工", "high_risk")
    try:
        policy = load_auto_reply_policy(config_store=config_store)
    except AutoReplyPolicyError:
        return AutoReplyDecision(False, "自动回复范围配置不可用，禁止自动发送", "config_error")
    if not value:
        return AutoReplyDecision(False, "没有可判断的客户消息，禁止自动发送", "unknown")
    for category in categories:
        if policy[category] is not True:
            return AutoReplyDecision(False, _LABELS[category] + "自动回复范围已关闭", category)
    if categories:
        category = categories[0]
        return AutoReplyDecision(True, _LABELS[category] + "在允许范围内，仍需其他发送条件通过", category)
    if allow_unknown:
        reason = "未显式保存自动范围，JVE 仅提供建议" if not policy["configured"] else "未命中关闭的分类，JVE 仅提供建议"
        return AutoReplyDecision(True, reason, "unknown")
    return AutoReplyDecision(False, "未命中低风险白名单，转人工或生成草稿", "unknown")


def decide_auto_reply(text: str, *, config_store=None) -> AutoReplyDecision:
    """Strict allowlist classification for callers that need a known category."""
    return _decision(text, config_store, allow_unknown=False)


def check_configured_reply_scope(text: str, *, config_store=None) -> AutoReplyDecision:
    """Apply explicit category preferences, not a JVE or keyword risk veto.

    Native reception may discuss aftersales without performing a refund or
    promising an unverified action. Disabled matched categories (including
    mixed questions) and unreadable configuration still block. The separate
    legacy allowlist caller retains its original behavior.
    """
    return _decision(text, config_store, allow_unknown=True, risk_advisory=True)


HANDOFF_POLICY_KEY = "auto_reply_handoff"
_HANDOFF_FIELDS = {"schema_version", "configured", "risk_handoff", "risk_words"}
_MAX_RISK_WORDS = 200
_MAX_RISK_WORD_CHARS = 50


def default_handoff_policy() -> dict:
    """Unconfigured means the conservative behaviour: hold high risk for a human."""
    return {"schema_version": 1, "configured": False, "risk_handoff": True, "risk_words": []}


def load_handoff_policy(*, config_store=None) -> dict:
    """Read saved high-risk handoff preferences.

    The saved JSON is read directly, like ``load_auto_reply_policy``, so a
    silent default inside Config cannot switch the handoff behaviour off.
    """
    try:
        store = _store(config_store)
        with Path(store.config_path).open("r", encoding="utf-8") as stream:
            payload = json.load(stream)
        if not isinstance(payload, dict):
            raise ValueError("invalid_config_root")
        from config import ConfigModel
        ConfigModel.model_validate(payload)
        if HANDOFF_POLICY_KEY not in payload:
            return default_handoff_policy()
        policy = payload[HANDOFF_POLICY_KEY]
        if (not isinstance(policy, dict) or set(policy) != _HANDOFF_FIELDS
                or type(policy.get("schema_version")) is not int or policy["schema_version"] != 1
                or policy.get("configured") is not True
                or type(policy.get("risk_handoff")) is not bool
                or not isinstance(policy.get("risk_words"), list)
                or len(policy["risk_words"]) > _MAX_RISK_WORDS
                or any(not isinstance(word, str) or not 0 < len(word.strip()) <= _MAX_RISK_WORD_CHARS
                       for word in policy["risk_words"])):
            raise ValueError("invalid_handoff_policy")
        words = []
        for word in policy["risk_words"]:
            word = word.strip()
            if word not in words:
                words.append(word)
        return {"schema_version": 1, "configured": True,
                "risk_handoff": policy["risk_handoff"], "risk_words": words}
    except Exception as exc:
        raise AutoReplyPolicyError("高风险转人工配置不可读取或格式无效，已按转人工处理") from exc


def save_handoff_policy(*, risk_handoff: bool, risk_words=None, config_store=None) -> dict:
    if type(risk_handoff) is not bool:
        raise AutoReplyPolicyError("高风险转人工开关必须为布尔值")
    words = [] if risk_words is None else list(risk_words)
    if (not isinstance(words, list) or len(words) > _MAX_RISK_WORDS
            or any(not isinstance(word, str) or not 0 < len(word.strip()) <= _MAX_RISK_WORD_CHARS
                   for word in words)):
        raise AutoReplyPolicyError(f"风险词最多{_MAX_RISK_WORDS}个，每个不超过{_MAX_RISK_WORD_CHARS}字")
    cleaned = []
    for word in words:
        word = word.strip()
        if word not in cleaned:
            cleaned.append(word)
    policy = {"schema_version": 1, "configured": True, "risk_handoff": risk_handoff, "risk_words": cleaned}
    try:
        store = _store(config_store)
        with getattr(store, "_lock", None) or nullcontext():
            load_handoff_policy(config_store=store)
            from config import Config
            writer = Config(config_path=store.config_path, auto_create=False)
            writer.set(HANDOFF_POLICY_KEY, policy, save=False)
            if writer.save() is not True:
                raise OSError("handoff_policy_not_saved")
            store.reload()
    except AutoReplyPolicyError:
        raise
    except Exception as exc:
        raise AutoReplyPolicyError("高风险转人工配置保存失败，未确认配置已更新") from exc
    return dict(policy)


def risk_vocabulary(policy=None) -> tuple[str, ...]:
    """Built-in signals plus any shop-added words, deduplicated."""
    words = list(_RISK_CORE)
    for word in (policy or {}).get("risk_words", ()):
        if isinstance(word, str) and word.strip() and word not in words:
            words.append(word)
    return tuple(words)


def detect_risk(text: str, *, policy=None) -> tuple[str, ...]:
    """Return the matched high-risk signals; empty means none matched."""
    value = text.strip() if isinstance(text, str) else ""
    if not value:
        return ()
    return tuple(word for word in risk_vocabulary(policy) if word in value)


def check_risk_handoff(text: str, *, config_store=None) -> AutoReplyDecision:
    """Hold adversarial or unrecoverable messages for a human agent.

    This never performs a platform transfer. It only decides that the automatic
    reply must not be sent, so no reply may claim the buyer was transferred.
    An unreadable configuration falls back to holding the reply.
    """
    try:
        policy = load_handoff_policy(config_store=config_store)
    except AutoReplyPolicyError as exc:
        return AutoReplyDecision(False, str(exc), "risk_handoff")
    if policy.get("risk_handoff") is not True:
        return AutoReplyDecision(True, "高风险转人工已关闭", "risk_handoff")
    matched = detect_risk(text, policy=policy)
    if matched:
        return AutoReplyDecision(False, "命中高风险信号（" + "、".join(matched[:3]) + "），转人工处理",
                                 "risk_handoff")
    return AutoReplyDecision(True, "未命中高风险信号，仍需其他发送条件通过", "risk_handoff")
