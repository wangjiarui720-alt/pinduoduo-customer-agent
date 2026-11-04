"""公共发货规则的统一读取和基础问法回答。"""
from __future__ import annotations

from typing import Any

DEFAULT_SHIPPING_POLICY = {
    "origin": "广州",
    "dispatch_hours": 48,
    "presale_rule": "按商品页面标注的预售时间发货",
    "carrier": "申通快递",
}


def get_shipping_policy(raw: Any = None) -> dict[str, Any]:
    """合并并校验公共规则；缺失或非法值回到安全默认值。"""
    result = dict(DEFAULT_SHIPPING_POLICY)
    if not isinstance(raw, dict):
        return result
    for key in ("origin", "presale_rule", "carrier"):
        value = str(raw.get(key, "") or "").strip()
        if value:
            result[key] = value
    try:
        hours = int(raw.get("dispatch_hours", result["dispatch_hours"]))
    except (TypeError, ValueError):
        hours = result["dispatch_hours"]
    if 1 <= hours <= 720:
        result["dispatch_hours"] = hours
    return result


def answer_shipping_query(query: str, policy: dict[str, Any] | None = None) -> str:
    """回答基础发货问法，支持一句话中同时询问多个项目。"""
    text = str(query or "")
    cfg = get_shipping_policy(policy)
    answers = []
    if any(word in text for word in ("哪里发货", "从哪里发", "从哪发", "哪儿发", "哪边发", "是哪里发", "发货地", "发货地址", "哪个仓", "哪发")):
        answers.append(f"默认从{cfg['origin']}发货")
    if any(word in text for word in ("几天发货", "多久发货", "多久发出", "多久能发", "几小时发出", "发货时间", "发货时效", "什么时候发", "什么时候能发", "何时发", "几时发", "几时能发", "发货要多久")):
        answers.append(f"现货付款后默认{cfg['dispatch_hours']}小时内发出，预售商品{cfg['presale_rule']}")
    if any(word in text for word in ("什么快递", "哪家快递", "什么物流", "发什么物流", "快递是哪家", "快递是什么")):
        answers.append(f"默认使用{cfg['carrier']}，具体以订单实际揽收为准")
    if any(word in text for word in ("包邮", "运费")):
        answers.append("运费以拼多多订单页面及平台规则为准")
    return "；".join(answers) + "。" if answers else ""
