"""Small, deterministic helpers for natural customer-service replies.

This module does not generate or send text.  It only gives the model compact,
conversation-aware instructions so a reply can sound like a real shop clerk
without sacrificing the existing fact and safety boundaries.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping


_GREETING_MARKERS = ("你好", "您好", "在吗", "在不在", "有人吗", "哈喽")
_THANKS_MARKERS = ("谢谢", "感谢", "辛苦了", "收到啦", "好的谢谢")
_EMOTION_MARKERS = (
    "生气", "失望", "无语", "差评", "投诉", "骗子", "垃圾", "退款", "赔偿",
    "怎么还", "一直没", "太慢", "不满意", "骗人",
)


def _text(value: Any) -> str:
    return str(value or "").strip()


def _recent(history: Iterable[Mapping[str, Any]] | None, role: str, limit: int = 3) -> list[str]:
    items: list[str] = []
    for message in reversed(list(history or [])):
        if not isinstance(message, Mapping) or message.get("role") != role:
            continue
        content = _text(message.get("content"))
        if content:
            items.append(content)
        if len(items) >= limit:
            break
    return list(reversed(items))


def build_reply_style_guidance(
    query: str,
    history: Iterable[Mapping[str, Any]] | None = None,
) -> str:
    """Return a compact style block tailored to the current turn.

    The guidance is intentionally phrased as constraints instead of canned
    replies.  This keeps the model free to answer the actual question while
    making repeated, robotic openings less likely.
    """
    text = _text(query)
    normalized = text.lower()
    recent_assistant = _recent(history, "assistant", limit=3)
    recent_user = _recent(history, "user", limit=2)
    lines = [
        "【真人化回复规范】",
        "先读懂买家这句话真正要什么（咨询、催发货、比价议价、不满投诉还是售后），按这个意图回答，不要只看关键词套模板。",
        "像熟悉店铺业务的真人客服：先答这句话，需要时补一句关键信息，一到两句就收住；不要写成公告或知识库条目。",
        "根据上下文自然承接，不要每条都用“亲/您好/好的”开头，不要重复问过的问题，不要机械复述客户原话。",
        "需要核实、售后或物流问题时，最多再多说一句说明下一步；只使用系统提供的事实，缺信息时只问一个最关键的问题。",
        "不要输出内部流程、场景名、工具名、模型名、置信度、JSON 或“稍等片刻”的空泛拖延话术。",
        "不要用固定开头或固定结尾；与上一句说法重复时换一种表达方式。",
        # 2026-11-14 回复质量优化：线上实测出现语义杂糅（“运费减免退还
        # 还在审核中会免运费，您先别急来来”）与语气词堆砌（“哈~~”）。此
        # 前规范只管“别模板化”，没有通顺性与语气词约束。
        "每句话都通顺完整：一个意思说完再说下一个，不要半句话跳到下一个意思，也不要把两个不相关的事实硬拼进同一句。",
        "语气词克制：不要堆叠“哈/呀/啦/哦/来来/~~”，一整条回复最多一个语气词；热情靠把事说清楚，不靠语气词。",
        # No few-shot existed anywhere on this path, so tone was carried by
        # constraints alone. These pairs show the target register: short and
        # plain rather than padded out. The facts inside them are placeholders.
        "示例只示范语气和句式，其中的具体事实必须换成当前店铺可靠上下文里的真实信息，没有就照实说需要核实：",
        "买家催发货——生硬：“已发货，请耐心等待。” 简洁：“这单我帮您查下进度，发出后单号发您。”",
        "买家问尺码——生硬：“建议拍M码。” 简洁：“105斤拍M正好，想宽松点拿L。”",
        "语句杂糅——不通顺：“运费减免退还还在审核中会免运费您先别急来来。” 通顺：“运费减免的退还还在审核，通过后会自动免运费，您先别急。”",
        "本节只管措辞别模板化；字数、详略和业务口径以商家要求为准。",
    ]
    has_card_in_history = any(
        marker in str(item)
        for marker in ("商品卡片：", "商品ID：", "商品：")
        for item in (recent_user or [])
    ) or any(marker in text for marker in ("商品卡片：", "商品ID：", "商品："))
    if has_card_in_history:
        lines.append(
            "客户已经发了商品卡片：把它当作当前商品，不要再次索要商品链接或款式；"
            "卡片未提供的材质/成分不能猜，直接说明缺少该字段并只提出一个可执行的下一步；"
            "复述材质等属性时只说有出处的信息，不附加“亲肤舒适”这类没有出处的卖点。"
        )
        if any(marker in text for marker in ("有货", "现货", "库存", "发货", "多久发", "什么时候发")):
            lines.append(
                "买家在问发货或库存：卡片标题里的【N天内发货】【现货】这类标注就是可靠事实，"
                "直接按标注回答能不能拍、多久发，不要反问尺码，也不要说库存需要核实。"
            )
    if _has_chinese_greeting(text) or re.search(
        r"(?<!\w)(?:hello|hi)(?!\w)", normalized
    ):
        lines.append("本轮是问候或试探：自然回应并邀请客户说明具体需求，不要直接猜商品或发货问题。")
    if any(marker in text for marker in _THANKS_MARKERS):
        lines.append("客户在致谢：简短回应即可，不要再次推销或重复完整规则。")
    if any(marker in text for marker in _EMOTION_MARKERS):
        lines.append("客户带有不满或售后情绪：先承认感受，再说明正在核实的具体动作；不要争辩，也不要承诺未经确认的退款、赔偿或时限。")
    if recent_assistant:
        # Keep enough context to avoid verbatim repetition, but cap the block
        # so a long historical reply cannot consume the model context window.
        compact = [item[:80] for item in recent_assistant]
        lines.append("最近已发出的客服话术（只用于避免原句重复，不要照抄）：" + "｜".join(compact))
    if recent_user:
        lines.append("客户前面提过：" + "｜".join(item[:60] for item in recent_user))
    return "\n".join(lines)


def _has_chinese_greeting(text: str) -> bool:
    """Match a greeting as a phrase, not inside product questions."""
    return bool(
        re.search(
            r"(?:^|[\s,，。！？!?：:])(?:你好|您好|在吗|在不在|有人吗|哈喽)(?=$|[\s,，。！？!?：:])",
            text,
        )
    )

