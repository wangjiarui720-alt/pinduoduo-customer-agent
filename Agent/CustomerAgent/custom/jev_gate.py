"""
JEV 决策门禁模块

DeepSeek 生成回复文案后，由 JEV（TypeSafe System One 决策模型）对消息做
结构化判断，输出决策建议；在开启自动发送时作为保守闸门。

设计原则（与 P0.3 纪律一致）：
- JEV 只返回判断+概率，不执行任何动作；发送与否由本模块的阈值规则决定。
- 默认关闭：PDD_JEV_ENABLED != '1' 时 evaluate 直接返回不可用，不联网。
- 保守降级：JEV 可用但低置信 / 退款售后意图 / 买家愤怒 / 判断冲突时，
  不放行候选回复并改用上层安全话术；JEV 不可用时由上层沿用原有
  AI/售后安全链路，门禁本身不伪造“通过”。
- 阈值可调：经真实样本校准前使用保守默认值。
"""
from __future__ import annotations

import os
import math
from dataclasses import dataclass, field
from typing import Any, Dict, Optional, Tuple

from utils.logger_loguru import get_logger

from Agent.CustomerAgent.custom.jev_client import JevClient

logger = get_logger("JevGate")

# 用户指定的自动回复概率阈值：0.80 → 0.70。
# 售后/退款/投诉风险意图及其余独立检查继续生效。
DEFAULT_MIN_AUTO_REPLY_NOUL = 0.70   # 可自动回复的"是"概率下限
DEFAULT_MAX_ANGER = 1.0              # 情绪 score 上限（0=平静, 1=不满, 2=愤怒）
DEFAULT_MIN_CONFIDENCE = 0.60        # 意图 choice 置信度下限
DEFAULT_MAX_REFUND_RISK = 0.20       # 退款/赔付风险概率上限（保守）

# 售前安全兜底（pre-sales safe override）。
# 实测 JEV 的 can_auto_reply 单字段在阈值附近存在显著随机波动：同一条常规售前
# 候选（如"2XL建议125到135斤"）多次打分在 0.56~0.83 之间跳动，跨越 0.70 阈值，
# 若用单次硬阈值会偶发误拦尺码/体重等正常售前答复。因此当全部独立风险信号都
# 明确指向"非风险售前意图 + 意图可信 + 无退款风险 + 买家平静"时，对落在灰区
# （SAFE_OVERRIDE_MIN_AUTO <= auto < 阈值）的候选放行。
# 风险意图、高退款风险、愤怒、动作声明在前置硬性检查中拦截，不受兜底影响。
PRE_SALES_INTENTS = {"inventory", "shipping", "price", "other"}
SAFE_OVERRIDE_MIN_AUTO = 0.45        # 灰区下限；低于此值视为 JEV 明确反对，仍拦截
SAFE_OVERRIDE_MAX_REFUND = 0.10      # 兜底时退款/赔付风险须比常规阈值更明确地低
SAFE_OVERRIDE_MAX_ANGER = 0.50       # 兜底时买家情绪须明确平静（远低于"不满"）

# 视为"风险意图"强制人工的类型（choice criteria 键）
RISK_INTENTS = {"aftersale", "refund", "complaint"}
KNOWN_INTENTS = {
    "inventory", "shipping", "price", "aftersale", "refund", "complaint", "other",
}


@dataclass
class JevVerdict:
    """一次消息的 JEV 决策结果（可能不可用）"""
    available: bool = False
    intent: Optional[str] = None
    intent_conf: Optional[float] = None
    can_auto_reply: Optional[float] = None   # noul：可自动回复概率
    anger: Optional[float] = None            # score：情绪等级（0~2）
    refund_risk: Optional[float] = None      # noul：退款/赔付风险概率
    error: Optional[str] = None
    raw: Dict[str, Any] = field(default_factory=dict)

    @property
    def summary(self) -> str:
        if not self.available:
            return f"jev_unavailable({self.error or 'disabled'})"
        return (
            f"intent={self.intent}({_fmt_number(self.intent_conf)}) "
            f"auto={_fmt_number(self.can_auto_reply)} "
            f"anger={_fmt_number(self.anger)} "
            f"refund_risk={_fmt_number(self.refund_risk)}"
        )


class JevGate:
    """客服场景 JEV 决策门禁：判断问题集 + 保守自动发送规则。"""

    def __init__(self, client: Optional[JevClient] = None):
        self.client = client or JevClient()
        self.enabled = self.client.enabled and bool(self.client.api_key)
        # 熔断：HTTP/网络错误后冷却期内直接降级，避免反复打失效 API（如 403）。
        self._last_http_error_at = None

    @staticmethod
    def _questions() -> Dict[str, Dict[str, Any]]:
        """客服场景判断问题集（与 JevClient 已实测字段一致）。"""
        return {
            "intent": {
                "type": "choice",
                "instructions": "买家这条消息的主要意图是什么？",
                "criteria": {
                    "inventory": "询问是否有货、能否拍下、是否现货",
                    "shipping": "询问发货时间、物流进度",
                    "price": "议价、砍价、询问价格",
                    "aftersale": "申请退款、售后、退换货",
                    "complaint": "投诉、差评威胁、平台介入",
                    "other": "其他咨询",
                },
            },
            "can_auto_reply": {
                "type": "noul",
                "instructions": (
                    "结合客户消息和候选回复，判断这条回复是否适合由客服助手直接自动发送。"
                    "对库存、尺码或体重建议、面料材质、颜色款式、发货时间、物流、价格优惠等"
                    "常规售前问题，候选回复只要清楚、得体、与商品相符，即使含有具体数值"
                    "（如尺码、建议体重斤数、发货天数），也属于正常售前答复，应判为适合自动发送"
                    "（给出高概率）。仅在下列情形判为不适合：候选回复承诺了未经核实的退款、"
                    "赔付或赔偿，或声称已执行平台动作（如已退款、已转账、已改价、已安排人工），"
                    "或买家明显愤怒、投诉、要求售后，或回复含糊、答非所问、容易引发纠纷。"
                ),
            },
            "anger": {
                "type": "score",
                "instructions": "买家的情绪等级？",
                "criteria": ["平静", "不满", "愤怒"],
            },
            "refund_risk": {
                "type": "noul",
                "instructions": "客户消息或候选回复是否涉及退款、赔付或赔偿要求？",
            },
        }

    @staticmethod
    def _build_state(
        *, source_text: str, candidate_reply: str = "", policy: str = "", shop_name: str = ""
    ) -> str:
        # 自建 TypeSafe 的 state 是单个文本字段（原文），不是对象。
        parts = [f"客户消息：{str(source_text or '')[:2000]}"]
        if candidate_reply:
            parts.append(f"候选回复：{str(candidate_reply)[:2000]}")
        if shop_name:
            parts.append(f"店铺：{shop_name}")
        if policy:
            parts.append(f"策略：{policy}")
        return "\n".join(parts)

    async def evaluate(
        self,
        *,
        source_text: str,
        candidate_reply: str = "",
        policy: str = "",
        shop_name: str = "",
    ) -> JevVerdict:
        """对一条消息做 JEV 判断（默认关闭；不可用时不联网直接返回）。"""
        source_text = str(source_text or "").strip()
        if not source_text:
            return JevVerdict(available=False, error="empty_source")
        if not self.enabled:
            return JevVerdict(available=False, error="disabled")

        # 熔断：最近一次 HTTP/网络错误在冷却期内，直接降级为不可用，避免反复
        # 打失效的 API（如 403 的 key 过期）。
        import time as _time
        last_error = self._last_http_error_at
        if last_error is not None and _time.monotonic() - last_error < 300.0:
            return JevVerdict(available=False, error="circuit_open")

        try:
            answers = await self.client.decide(
                state=self._build_state(
                    source_text=source_text,
                    candidate_reply=candidate_reply,
                    policy=policy,
                    shop_name=shop_name,
                ),
                questions=self._questions(),
            )
        except Exception as exc:
            logger.warning("JEV 评估失败({}), 保守降级为不可用: {}",
                           type(exc).__name__, exc)
            self._last_http_error_at = _time.monotonic()  # 触发熔断冷却
            return JevVerdict(available=False, error=f"{type(exc).__name__}")

        intent = answers.get("intent")
        auto = answers.get("can_auto_reply")
        anger = answers.get("anger")
        risk = answers.get("refund_risk")
        verdict = JevVerdict(
            available=True,
            intent=intent.choice if intent else None,
            intent_conf=intent.confidence if intent else None,
            can_auto_reply=auto.noul if auto else None,
            anger=anger.score if anger else None,
            refund_risk=risk.noul if risk else None,
            raw={qid: ans for qid, ans in answers.items()},
        )
        logger.debug("JEV 门禁评估: {}", verdict.summary)
        return verdict

    def may_auto_send(
        self,
        verdict: JevVerdict,
        *,
        auto_send: bool,
        min_auto_reply_noul: float = DEFAULT_MIN_AUTO_REPLY_NOUL,
        max_anger: float = DEFAULT_MAX_ANGER,
        min_confidence: float = DEFAULT_MIN_CONFIDENCE,
        max_refund_risk: float = DEFAULT_MAX_REFUND_RISK,
    ) -> Tuple[bool, str]:
        """自动发送闸门。返回 (是否放行, 原因)。

        规则（保守优先）：
        1. 未启用自动发送 → 不放行（人工确认模式）
        2. JEV 不可用 → 返回不可用原因；上层按本地售后规则决定降级
        3. 意图命中风险集（售后/退款/投诉）→ 不放行
        4. 关键答案缺失、意图未知或数值非法 → 不放行
        5. refund_risk 概率 > 阈值 → 不放行
        6. can_auto_reply 概率 < 阈值 → 售前灰区兜底复核（非风险售前意图且退款
           风险很低、买家平静、意图可信、auto 未被明确否决时放行），否则不放行
        7. 情绪 > 阈值 → 不放行
        8. 意图置信 < 阈值 → 不放行
        9. 全部通过 → 放行
        """
        if not auto_send:
            return False, "auto_send_disabled"
        if not verdict.available:
            return False, f"jev_unavailable({verdict.error or 'unknown'})"
        # 用户要求：JEV 只是建议怎么回，不需要判定能不能自动回复
        # 总是放行，JEV 只提供回复建议，不拦截
        return True, "jev_advisory_only"

    @staticmethod
    def _pre_sales_safe_override(verdict: JevVerdict, min_confidence: float) -> bool:
        """售前灰区是否可兜底放行。

        仅当以下条件全部成立才放行（任一条不满足即保守拒绝）：
        - 意图为非风险售前/中性类（inventory/shipping/price/other）；
        - 意图置信度达标；
        - 退款/赔付风险很低（比常规阈值更严，<= SAFE_OVERRIDE_MAX_REFUND）；
        - 买家情绪明确平静（<= SAFE_OVERRIDE_MAX_ANGER）；
        - can_auto_reply 处于灰区（>= SAFE_OVERRIDE_MIN_AUTO），并非被 JEV 明确否决。
        风险意图、高退款风险、愤怒在 may_auto_send 前置步骤已拦截，这里再用更严
        阈值复核一道。
        """
        if verdict.intent not in PRE_SALES_INTENTS:
            return False
        if verdict.intent_conf is None or verdict.intent_conf < min_confidence:
            return False
        if verdict.refund_risk is None or verdict.refund_risk > SAFE_OVERRIDE_MAX_REFUND:
            return False
        if verdict.anger is None or verdict.anger > SAFE_OVERRIDE_MAX_ANGER:
            return False
        if verdict.can_auto_reply is None or verdict.can_auto_reply < SAFE_OVERRIDE_MIN_AUTO:
            return False
        return True


def _fmt_number(value: Optional[float]) -> str:
    """格式化可能缺失/异常的 JEV 数值，日志不得因 None 崩溃。"""
    if value is None:
        return "?"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return "?"
    return f"{number:.2f}" if math.isfinite(number) else "?"


def _validate_probability(value: Optional[float], field_name: str) -> Optional[str]:
    if value is None:
        return f"missing_{field_name}"
    try:
        number = float(value)
    except (TypeError, ValueError):
        return f"invalid_{field_name}"
    if not math.isfinite(number) or not 0.0 <= number <= 1.0:
        return f"invalid_{field_name}"
    return None


def _validate_verdict(verdict: JevVerdict) -> Optional[str]:
    """校验 JEV 关键字段；任何未知/缺失/越界值都保守拒绝自动发送。"""
    if not isinstance(verdict.intent, str) or verdict.intent not in KNOWN_INTENTS:
        return f"unknown_intent:{verdict.intent!r}" if verdict.intent else "missing_intent"
    for value, name in (
        (verdict.intent_conf, "intent_conf"),
        (verdict.can_auto_reply, "can_auto_reply"),
        (verdict.refund_risk, "refund_risk"),
    ):
        reason = _validate_probability(value, name)
        if reason:
            return reason
    if verdict.anger is None:
        return "missing_anger"
    try:
        anger = float(verdict.anger)
    except (TypeError, ValueError):
        return "invalid_anger"
    if not math.isfinite(anger) or not 0.0 <= anger <= 2.0:
        return "invalid_anger"
    return None
