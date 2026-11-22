# -*- coding: utf-8 -*-
"""订单备注建议器（B-24 对齐，core 只读）。

对标矩阵验收口径：「独立只读建议与人工提交」。本模块只做两件事：
1. 从买家对话与订单快照**确定性**推断是否需要备注（关键词场景，
   不经 AI、不引用知识库）；
2. 生成建议文案与依据（命中的买家原话摘录），供运营复制到平台
   订单页人工提交。

边界：绝不自动提交、不写 DOM、不接发送通道、无任何网络副作用；
旧服务的"自动提交结果 UNKNOWN"正是本模块要消灭的不确定性。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Tuple

from utils.logger_loguru import get_logger

logger = get_logger("OrderRemark")

_MAX_EVIDENCE = 2
_MAX_EVIDENCE_LEN = 60


@dataclass(frozen=True)
class RemarkSuggestion:
    scene: str            # 场景标识（address_change / urge_ship / ...）
    label: str            # 供 UI 显示的场景名
    suggested_text: str   # 建议写入订单备注的文案（运营可改后提交）
    evidence: Tuple[str, ...] = field(default_factory=tuple)  # 买家原话摘录
    order_id: str = ""    # 命中的订单；空=无订单上下文（通用提醒类）

    def remark_line(self) -> str:
        """可直接复制的一行备注（前缀场景标签）。"""
        prefix = f"[{self.label}] " if self.label else ""
        return f"{prefix}{self.suggested_text}"


# 场景规则：按顺序匹配，同一场景只产一条建议。requires_unshipped=True
# 的场景只在订单存在且未发货时给出（已发货语境文案无意义）。
_SCENES: Tuple[Dict[str, Any], ...] = (
    {
        "scene": "address_change",
        "label": "改地址",
        "keywords": ("改地址", "地址错了", "地址填错", "换个地址", "修改地址", "新地址"),
        "requires_unshipped": True,
        "text": "买家要求修改收货地址，请人工核实新地址后更新",
    },
    {
        "scene": "urge_ship",
        "label": "催发货",
        "keywords": ("催发货", "什么时候发货", "多久发货", "迟迟不发货", "几天能发"),
        "requires_unshipped": True,
        "text": "买家催促发货，请优先安排",
    },
    {
        "scene": "aftersale",
        "label": "售后",
        "keywords": ("退款", "退货", "换货", "售后", "质量问题"),
        "requires_unshipped": False,
        "text": "买家提出售后诉求，处理进展请同步备注",
    },
    {
        "scene": "complaint",
        "label": "投诉倾向",
        "keywords": ("投诉", "315", "差评", "举报", "平台介入"),
        "requires_unshipped": False,
        "text": "买家有投诉/差评倾向，请人工跟进安抚",
    },
)

_UNSHIPPED_STATES = ("待发货", "未发货", "待付款")


def _is_buyer_text(role: str, content: str) -> bool:
    return str(role or "").strip().lower() in ("customer", "buyer", "买家") \
        and str(content or "").strip() != ""


def _excerpt(content: str, keyword: str) -> str:
    """摘录包含关键词的句子片段（≤_MAX_EVIDENCE_LEN，压空白）。"""
    text = re.sub(r"\s+", " ", str(content or "")).strip()
    index = text.find(keyword)
    if index < 0:
        return text[:_MAX_EVIDENCE_LEN]
    start = max(0, index - 20)
    return text[start:start + _MAX_EVIDENCE_LEN]


def _unshipped(order: Optional[Dict[str, Any]]) -> bool:
    if not order:
        return False
    status = " ".join(str(order.get(key) or "") for key in
                      ("business_status", "order_status", "shipping_status"))
    return any(state in status for state in _UNSHIPPED_STATES)


def suggest_order_remarks(messages: Iterable[Tuple[str, str]] = (),
                          order: Optional[Dict[str, Any]] = None,
                          order_id: str = "") -> List[RemarkSuggestion]:
    """从买家消息与订单快照生成备注建议；无命中返回空列表。

    messages 为 (role, content) 序列（旧消息在前）；order 为订单摘要
    dict（字段同 OrderStatusSnapshot 归一化输出）。只读，无副作用。
    """
    buyer_texts = [str(content) for role, content in (messages or ())
                   if _is_buyer_text(role, content)]
    if not buyer_texts:
        return []
    unshipped = _unshipped(order)
    suggestions: List[RemarkSuggestion] = []
    for rule in _SCENES:
        evidence: List[str] = []
        for keyword in rule["keywords"]:
            for text in buyer_texts:
                if keyword in text and len(evidence) < _MAX_EVIDENCE:
                    excerpt = _excerpt(text, keyword)
                    if excerpt not in evidence:
                        evidence.append(excerpt)
        if not evidence:
            continue
        if rule["requires_unshipped"] and not unshipped:
            continue
        suggestions.append(RemarkSuggestion(
            scene=rule["scene"], label=rule["label"],
            suggested_text=rule["text"], evidence=tuple(evidence),
            order_id=str(order_id or "").strip(),
        ))
    return suggestions


def build_remark_context(suggestions: List[RemarkSuggestion]) -> str:
    """把建议汇总为给运营看的一段文字；空列表返回空串。"""
    lines: List[str] = []
    for item in suggestions or ():
        line = item.remark_line()
        if item.evidence:
            line += "（依据：" + "；".join(item.evidence) + "）"
        lines.append(line)
    return "\n".join(lines)
