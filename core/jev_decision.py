"""JEV 决策层适配器。

当前生产默认使用本地规则影子 provider。这里冻结 provider 契约，
为未来接入 JEV 官方服务预留替换点；在拿到官方 endpoint、鉴权和
响应 schema 前，绝不猜测协议，也不发起外部请求。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class JevRecommendation:
    action: str
    confidence: float
    reason: str
    alternatives: tuple[str, ...] = ()
    execution_mode: str = "shadow"
    provider: str = "local_rules"


class JevProvider(Protocol):
    """只读决策建议 provider 契约。

    provider 只能返回建议，不能发送消息、退款、外呼或修改订单。
    """

    name: str

    def recommend_next_action(
        self, *, text: str, risk_level: str = "low", problem_type: str = ""
    ) -> JevRecommendation:
        ...


class LocalRuleJevProvider:
    """现有本地规则 provider，保持历史行为不变。"""

    name = "local_rules"

    def recommend_next_action(
        self, *, text: str, risk_level: str = "low", problem_type: str = ""
    ) -> JevRecommendation:
        value = (text or "").strip()
        if risk_level == "high" or problem_type == "service":
            return JevRecommendation(
                action="transfer_after_sales_human",
                confidence=0.92,
                reason="高风险投诉或服务问题，先安抚并转售后人工",
                alternatives=("continue_safe_reply",),
                provider=self.name,
            )
        if problem_type == "refund" or any(word in value for word in ("退款", "退货", "退钱")):
            return JevRecommendation(
                action="verify_order_and_refund_policy",
                confidence=0.86,
                reason="涉及退款/退货，需要先核验订单和店铺规则",
                alternatives=("transfer_after_sales_human",),
                provider=self.name,
            )
        if any(word in value for word in ("哪里发货", "从哪里发", "发货地", "哪个仓")):
            return JevRecommendation(
                action="answer_shipping_origin_or_verify",
                confidence=0.94,
                reason="客户明确询问发货地；优先使用店铺/商品知识，缺失时转为核实话术",
                alternatives=("transfer_after_sales_human",),
                provider=self.name,
            )
        if any(word in value for word in ("几天发货", "多久发货", "什么时候发", "什么快递", "运费")):
            return JevRecommendation(
                action="answer_shipping_policy_or_verify",
                confidence=0.91,
                reason="客户明确询问发货时效或物流规则，不承诺未知时间和地点",
                alternatives=("transfer_after_sales_human",),
                provider=self.name,
            )
        if problem_type in {"quality", "logistics"}:
            return JevRecommendation(
                action="send_safe_after_sales_reply",
                confidence=0.78,
                reason="可先发送不承诺金额的售后安抚话术并查询订单",
                alternatives=("transfer_after_sales_human",),
                provider=self.name,
            )
        return JevRecommendation(
            action="continue_existing_customer_service",
            confidence=0.60,
            reason="未发现需要升级的高风险信号",
            provider=self.name,
        )


class UnavailableJevProvider:
    """外部 JEV 尚未具备协议/凭据时的明确不可用 provider。"""

    name = "jev_external"

    def __init__(self, reason: str = "JEV_EXTERNAL_UNAVAILABLE"):
        self.reason = reason

    def recommend_next_action(
        self, *, text: str, risk_level: str = "low", problem_type: str = ""
    ) -> JevRecommendation:
        return JevRecommendation(
            action="jev_unavailable",
            confidence=0.0,
            reason=self.reason,
            alternatives=("continue_existing_customer_service", "transfer_after_sales_human"),
            execution_mode="unavailable",
            provider=self.name,
        )


def get_jev_provider(mode: str | None = None) -> JevProvider:
    """按显式模式选择 provider，默认保持本地影子模式。

    ``PDD_JEV_MODE=external`` 只会返回明确的 UNAVAILABLE provider，
    不会猜测外部协议或偷偷联网；拿到官方协议后再实现对应 provider。
    """
    selected = str(mode if mode is not None else os.getenv("PDD_JEV_MODE", "local_shadow"))
    if selected.strip().lower() in {"external", "external_shadow", "jev"}:
        return UnavailableJevProvider()
    return LocalRuleJevProvider()


def recommend_next_action(*, text: str, risk_level: str = "low", problem_type: str = "") -> JevRecommendation:
    return get_jev_provider().recommend_next_action(
        text=text, risk_level=risk_level, problem_type=problem_type
    )
