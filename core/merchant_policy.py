"""MerchantPolicy 配置服务。策略只用于计算建议，不执行资金动作。"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Any


DEFAULT_COMPENSATION_POLICY = {
    "max_by_customer_value": {"unknown": 0, "低": 500, "中": 1000, "高": 2000},
    "max_percent": 0.1,
    "absolute_max_cents": 2000,
    "high_risk_block": True,
    "require_human_approval": True,
}


def validate_compensation_policy(policy: dict[str, Any]) -> dict[str, Any]:
    """校验并规范化策略；任何资金上限配置都不允许为负。"""
    if not isinstance(policy, dict):
        raise ValueError("补偿策略必须是对象")
    result = dict(DEFAULT_COMPENSATION_POLICY)
    limits = policy.get("max_by_customer_value", result["max_by_customer_value"])
    if not isinstance(limits, dict):
        raise ValueError("客户价值补偿上限格式错误")
    result["max_by_customer_value"] = {}
    for level in ("unknown", "低", "中", "高"):
        value = int(limits.get(level, 0) or 0)
        if value < 0:
            raise ValueError(f"客户价值 {level} 的补偿上限不能为负数")
        result["max_by_customer_value"][level] = value
    percent = float(policy.get("max_percent", result["max_percent"]))
    if not 0 <= percent <= 1:
        raise ValueError("补偿比例必须在 0% 到 100% 之间")
    absolute = int(policy.get("absolute_max_cents", result["absolute_max_cents"]) or 0)
    if absolute < 0:
        raise ValueError("绝对补偿上限不能为负数")
    result.update({"max_percent": percent, "absolute_max_cents": absolute,
                   "high_risk_block": bool(policy.get("high_risk_block", True)),
                   "require_human_approval": True})
    return result


def load_compensation_policy(shop_id: str) -> dict[str, Any]:
    from sqlalchemy import select
    from sqlalchemy.orm import sessionmaker
    from database.db_manager import db_manager
    from Decision.models import Base, MerchantPolicy
    Base.metadata.create_all(db_manager.engine)
    Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
    with Session() as session:
        row = session.scalar(select(MerchantPolicy).where(
            MerchantPolicy.shop_id == str(shop_id), MerchantPolicy.status == "active"
        ).order_by(MerchantPolicy.id.desc()))
        policy = dict(DEFAULT_COMPENSATION_POLICY)
        if row:
            try:
                saved = json.loads(row.policy_json or "{}")
                if isinstance(saved.get("compensation"), dict):
                    policy.update(saved["compensation"])
            except (TypeError, ValueError, json.JSONDecodeError):
                pass
        return policy


def save_compensation_policy(*, shop_id: str, policy: dict[str, Any], created_by: str = "merchant") -> bool:
    policy = validate_compensation_policy(policy)
    from sqlalchemy import select
    from sqlalchemy.orm import sessionmaker
    from database.db_manager import db_manager
    from Decision.models import Base, MerchantPolicy
    Base.metadata.create_all(db_manager.engine)
    Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
    with Session() as session:
        active = session.scalars(select(MerchantPolicy).where(
            MerchantPolicy.shop_id == str(shop_id), MerchantPolicy.status == "active"
        )).all()
        for row in active:
            row.status = "archived"
        version = f"v2.0.3-{datetime.now().strftime('%Y%m%d%H%M%S')}"
        session.add(MerchantPolicy(
            shop_id=str(shop_id), policy_version=version,
            policy_json=json.dumps({"compensation": policy}, ensure_ascii=False),
            status="active", effective_at=datetime.now(), created_by=str(created_by),
        ))
        session.commit()
    return True
