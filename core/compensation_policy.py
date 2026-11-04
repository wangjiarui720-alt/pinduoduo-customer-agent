"""V2.0.3 补偿策略计算层。只计算建议，不执行资金动作。"""
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CompensationRecommendation:
    allowed: bool
    amount_cents: int
    requires_approval: bool
    reason: str
    execution_mode: str = "suggestion"


def record_compensation_audit(*, shop_id: str, order_id: str, customer_value: str,
                              risk_level: str, order_amount_cents: int,
                              recommendation: CompensationRecommendation) -> bool:
    """记录补偿建议审计，不执行任何资金动作。"""
    try:
        from database.db_manager import db_manager
        from Decision.models import Base, CompensationAuditLog
        from sqlalchemy.orm import sessionmaker
        Base.metadata.create_all(db_manager.engine)
        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        with Session() as session:
            session.add(CompensationAuditLog(
                shop_id=str(shop_id), order_id=str(order_id or "") or None,
                customer_value=str(customer_value), risk_level=str(risk_level),
                order_amount_cents=max(0, int(order_amount_cents or 0)),
                suggested_amount_cents=max(0, int(recommendation.amount_cents)),
                allowed=bool(recommendation.allowed), requires_approval=bool(recommendation.requires_approval),
                reason=str(recommendation.reason),
            ))
            session.commit()
        return True
    except Exception:
        return False


def calculate_compensation(*, order_amount_cents: int, customer_value: str,
                           risk_level: str, policy: dict[str, Any] | None = None) -> CompensationRecommendation:
    cfg = policy or {}
    amount = max(0, int(order_amount_cents or 0))
    if amount <= 0:
        return CompensationRecommendation(False, 0, True, "缺少有效订单金额，禁止计算补偿")
    if risk_level == "high" and cfg.get("high_risk_block", True):
        return CompensationRecommendation(False, 0, True, "高风险订单默认禁止自动补偿")
    limits = cfg.get("max_by_customer_value") or {"unknown": 0, "低": 500, "中": 1000, "高": 2000}
    configured_limit = max(0, int(limits.get(customer_value, limits.get("unknown", 0)) or 0))
    percent_limit = max(0, int(amount * float(cfg.get("max_percent", 0.1))))
    cap = max(0, int(cfg.get("absolute_max_cents", configured_limit) or 0))
    suggested = min(configured_limit, percent_limit, cap or configured_limit)
    approval = bool(cfg.get("require_human_approval", True)) or suggested > 0
    return CompensationRecommendation(suggested > 0, suggested, approval,
                                      "按店铺策略计算，需人工审批后执行")
