"""逐店人工提醒聚合（OneDesk「NeedsHumanAttention」对齐，core 侧）。

把三个"需要人工跟进"的数据源按店铺聚合，供侧栏角标/提醒面板消费：

- 风险复核（core.reception_risk_review.RiskReviewStore pending）；
- 人工复核队列（core.manual_review pending，数据库表）；
- 物流工单（core.logistics_tickets pending）。

只读聚合，不发送、不改状态；任一数据源读取失败按 0 计并记 debug，
不让单源故障抹掉其它来源的提醒。
"""
from __future__ import annotations

from typing import Any, Dict, Optional

from utils.logger_loguru import get_logger

logger = get_logger("ReceptionAttention")


def _risk_pending_counts(risk_store) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for item in risk_store.list_items(status="pending") or []:
        key = _shop_key(item.get("platform", ""), item.get("shop_id", ""))
        counts[key] = counts.get(key, 0) + 1
    return counts


def _manual_pending_counts(list_pending) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for row in list_pending(limit=500) or []:
        key = _shop_key("pinduoduo", row.get("shop_key", ""))
        counts[key] = counts.get(key, 0) + 1
    return counts


def _ticket_pending_counts(ticket_store) -> Dict[str, int]:
    counts: Dict[str, int] = {}
    for row in ticket_store.list_tickets(status="pending", limit=500) or []:
        key = _shop_key(row.get("platform", ""), row.get("shop_id", ""))
        counts[key] = counts.get(key, 0) + 1
    return counts


def _shop_key(platform: str, shop_id: str) -> str:
    return f"{str(platform or '')}:{str(shop_id or '')}"


def per_shop_attention(*, risk_store=None, manual_pending=None,
                       ticket_store=None) -> Dict[str, Dict[str, Any]]:
    """按店铺聚合待人工处理数量；store 缺省时自动构建（失败按空计）。"""
    if risk_store is None:
        try:
            from core.reception_risk_review import RiskReviewStore
            risk_store = RiskReviewStore()
        except Exception as exc:
            logger.debug(f"风险复核数据源不可用: {type(exc).__name__}: {exc}")
            risk_store = None
    if ticket_store is None:
        try:
            from core.logistics_tickets import LogisticsTicketStore
            ticket_store = LogisticsTicketStore()
        except Exception as exc:
            logger.debug(f"物流工单数据源不可用: {type(exc).__name__}: {exc}")
            ticket_store = None
    if manual_pending is None:
        try:
            from core import manual_review
            manual_pending = manual_review.list_pending_reviews
        except Exception as exc:
            logger.debug(f"人工复核数据源不可用: {type(exc).__name__}: {exc}")
            manual_pending = None

    risk_counts: Dict[str, int] = {}
    manual_counts: Dict[str, int] = {}
    ticket_counts: Dict[str, int] = {}
    if risk_store is not None:
        try:
            risk_counts = _risk_pending_counts(risk_store)
        except Exception as exc:
            logger.debug(f"风险复核统计失败: {type(exc).__name__}: {exc}")
    if manual_pending is not None:
        try:
            manual_counts = _manual_pending_counts(manual_pending)
        except Exception as exc:
            logger.debug(f"人工复核统计失败: {type(exc).__name__}: {exc}")
    if ticket_store is not None:
        try:
            ticket_counts = _ticket_pending_counts(ticket_store)
        except Exception as exc:
            logger.debug(f"物流工单统计失败: {type(exc).__name__}: {exc}")

    result: Dict[str, Dict[str, Any]] = {}
    for key in set(risk_counts) | set(manual_counts) | set(ticket_counts):
        platform, _, shop_id = key.partition(":")
        result[key] = {
            "platform": platform,
            "shop_id": shop_id,
            "risk_reviews": risk_counts.get(key, 0),
            "manual_reviews": manual_counts.get(key, 0),
            "logistics_tickets": ticket_counts.get(key, 0),
        }
        result[key]["total"] = sum(result[key][name] for name in
                                   ("risk_reviews", "manual_reviews", "logistics_tickets"))
    return dict(sorted(result.items(), key=lambda pair: (-pair[1]["total"], pair[0])))


def total_attention(**kwargs) -> int:
    """全局待人工处理总数（三源合计）。"""
    return sum(entry["total"] for entry in per_shop_attention(**kwargs).values())
