"""质检闭环统计（B-38 对齐）。

「先回复 → 人工复核 → 沉淀规则」这条闭环需要可度量：
- 风险复核队列（RiskReviewStore）：待复核/已处理、待复核积压时效、按平台分布；
- 回复策略沉淀（ReceptionReplyStrategyStore）：规则总数/启用数。

只做只读统计，不改队列状态。任一数据源失败返回 None 字段，不伪造零。
"""
from __future__ import annotations

import time
from typing import Any, Dict, Optional

from utils.logger_loguru import get_logger

logger = get_logger("ReceptionQuality")


def risk_review_stats(store=None, *, now: Optional[float] = None) -> Dict[str, Any]:
    """风险复核队列统计：总量/待复核/已处理/积压时效/平台分布。"""
    timestamp = time.time() if now is None else float(now)
    if store is None:
        try:
            from core.reception_risk_review import RiskReviewStore
            store = RiskReviewStore()
        except Exception as exc:
            logger.debug(f"风险复核数据源不可用: {type(exc).__name__}: {exc}")
            return {"total": None, "pending": None, "done": None,
                    "oldest_pending_hours": None, "avg_pending_hours": None,
                    "by_platform": None}
    try:
        items = store.list_items() or []
    except Exception as exc:
        logger.debug(f"风险复核统计失败: {type(exc).__name__}: {exc}")
        return {"total": None, "pending": None, "done": None,
                "oldest_pending_hours": None, "avg_pending_hours": None,
                "by_platform": None}

    pending_ages = []
    by_platform: Dict[str, int] = {}
    pending = done = 0
    for item in items:
        platform = str(item.get("platform") or "unknown")
        by_platform[platform] = by_platform.get(platform, 0) + 1
        if str(item.get("status") or "pending") == "done":
            done += 1
            continue
        pending += 1
        sent_at = item.get("sent_at")
        if isinstance(sent_at, (int, float)) and sent_at > 0:
            pending_ages.append(max(0.0, (timestamp - float(sent_at)) / 3600.0))
    return {
        "total": len(items),
        "pending": pending,
        "done": done,
        "oldest_pending_hours": round(max(pending_ages), 2) if pending_ages else 0.0,
        "avg_pending_hours": round(sum(pending_ages) / len(pending_ages), 2)
        if pending_ages else 0.0,
        "by_platform": dict(sorted(by_platform.items(), key=lambda pair: -pair[1])),
    }


def strategy_rule_stats(store=None) -> Dict[str, Optional[int]]:
    """回复策略规则总数/启用数（复核后沉淀下来的规则）。"""
    if store is None:
        try:
            from core.reception_reply_strategies import ReceptionReplyStrategyStore
            store = ReceptionReplyStrategyStore()
        except Exception as exc:
            logger.debug(f"回复策略数据源不可用: {type(exc).__name__}: {exc}")
            return {"total": None, "enabled": None}
    try:
        rules = store.list_rules() or []
    except Exception as exc:
        logger.debug(f"回复策略统计失败: {type(exc).__name__}: {exc}")
        return {"total": None, "enabled": None}
    return {"total": len(rules),
            "enabled": sum(1 for rule in rules if rule.get("enabled", True))}


def quality_summary(*, risk_store=None, strategy_store=None,
                    now: Optional[float] = None) -> Dict[str, Any]:
    """质检闭环汇总（日报/面板共用）。"""
    return {
        "risk_reviews": risk_review_stats(risk_store, now=now),
        "strategy_rules": strategy_rule_stats(strategy_store),
    }
