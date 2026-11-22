"""V2.0.2 review-recovery MVP: task creation and suggestions only."""
from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional


def _ensure_order_column(engine) -> None:
    """Add the nullable order field for existing SQLite installs."""
    try:
        from sqlalchemy import text
        with engine.begin() as connection:
            columns = connection.execute(text("PRAGMA table_info(review_recovery_tasks)")).fetchall()
            existing = {str(row[1]) for row in columns}
            for name, sql_type in (("order_id", "VARCHAR(100)"), ("order_business_status", "VARCHAR(64)"), ("order_shipping_status", "VARCHAR(64)"), ("order_aftersale_status", "VARCHAR(64)"), ("order_latest_trace", "TEXT")):
                if columns and name not in existing:
                    connection.execute(text(f"ALTER TABLE review_recovery_tasks ADD COLUMN {name} {sql_type}"))
    except Exception:
        pass


@dataclass
class ReviewRecoveryTask:
    task_id: str
    shop_id: str
    customer_uid: str
    source: str
    source_text: str
    problem_type: str
    customer_value: str
    risk_level: str
    recommended_action: str
    suggested_reply: str
    order_id: str = ""
    order_business_status: str = ""
    order_shipping_status: str = ""
    order_aftersale_status: str = ""
    order_latest_trace: str = ""
    status: str = "pending_review"
    created_at: datetime = field(default_factory=datetime.now)


def save_review_task(task: ReviewRecoveryTask) -> bool:
    """Persist a task using the existing database; never executes an action."""
    try:
        from Decision.models import Base, ReviewRecoveryTaskRecord
        from database.db_manager import db_manager
        Base.metadata.create_all(db_manager.engine)
        _ensure_order_column(db_manager.engine)
        from sqlalchemy.orm import sessionmaker
        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        with Session() as session:
            if session.get(ReviewRecoveryTaskRecord, task.task_id):
                return True
            session.add(ReviewRecoveryTaskRecord(
                task_id=task.task_id, shop_id=task.shop_id, customer_uid=task.customer_uid,
                order_id=task.order_id or None,
                source=task.source, source_text=task.source_text, problem_type=task.problem_type,
                customer_value=task.customer_value, risk_level=task.risk_level,
                recommended_action=task.recommended_action, suggested_reply=task.suggested_reply,
                status=task.status, created_at=task.created_at,
            ))
            session.commit()
        return True
    except Exception:
        return False


def list_review_tasks(status: Optional[str] = None, limit: int = 200):
    from Decision.models import ReviewRecoveryTaskRecord
    from database.db_manager import db_manager
    from sqlalchemy import select
    from sqlalchemy.orm import sessionmaker
    from Decision.models import Base
    Base.metadata.create_all(db_manager.engine)
    _ensure_order_column(db_manager.engine)
    Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
    with Session() as session:
        stmt = select(ReviewRecoveryTaskRecord).order_by(ReviewRecoveryTaskRecord.created_at.desc()).limit(limit)
        if status and status != "all":
            stmt = stmt.where(ReviewRecoveryTaskRecord.status == status)
        return list(session.scalars(stmt))


def update_review_task(task_id: str, *, status: Optional[str] = None,
                       customer_value: Optional[str] = None,
                       suggested_reply: Optional[str] = None,
                       result_note: Optional[str] = None,
                       source_text: Optional[str] = None,
                       problem_type: Optional[str] = None,
                       risk_level: Optional[str] = None,
                       recommended_action: Optional[str] = None,
                       order_id: Optional[str] = None,
                       order_business_status: Optional[str] = None,
                       order_shipping_status: Optional[str] = None,
                       order_aftersale_status: Optional[str] = None,
                       order_latest_trace: Optional[str] = None) -> bool:
    from Decision.models import ReviewRecoveryTaskRecord
    from database.db_manager import db_manager
    from sqlalchemy.orm import sessionmaker
    from Decision.models import Base
    Base.metadata.create_all(db_manager.engine)
    _ensure_order_column(db_manager.engine)
    Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
    with Session() as session:
        task = session.get(ReviewRecoveryTaskRecord, str(task_id))
        if not task:
            return False
        if status in {"pending_review", "in_progress", "completed", "failed"}:
            task.status = status
        if customer_value is not None:
            task.customer_value = str(customer_value)
        if suggested_reply is not None:
            task.suggested_reply = str(suggested_reply)
        if result_note is not None:
            task.result_note = str(result_note)
        if source_text is not None:
            task.source_text = str(source_text)
        if problem_type is not None:
            task.problem_type = str(problem_type)
        if risk_level in {"low", "medium", "high"}:
            task.risk_level = str(risk_level)
        if recommended_action is not None:
            task.recommended_action = str(recommended_action)
        if order_id is not None:
            task.order_id = str(order_id).strip() or None
        for field, value in (("order_business_status", order_business_status), ("order_shipping_status", order_shipping_status), ("order_aftersale_status", order_aftersale_status), ("order_latest_trace", order_latest_trace)):
            if value is not None:
                setattr(task, field, str(value))
        session.commit()
    return True


def analyze_review_risk(text: str) -> Optional[dict]:
    value = (text or "").strip()
    if not value:
        return None
    if not any(word in value for word in ("差评", "一星", "两星", "投诉", "举报", "垃圾", "骗子")):
        return None
    if any(word in value for word in ("质量", "破损", "坏了", "瑕疵")):
        problem = "quality"
    elif any(word in value for word in ("尺码", "大小", "合身")):
        problem = "size"
    elif any(word in value for word in ("物流", "快递", "没到")):
        problem = "logistics"
    else:
        problem = "service"
    high = any(word in value for word in ("投诉", "举报", "平台介入", "骗子"))
    return {
        "problem_type": problem,
        "risk_level": "high" if high else "medium",
        "recommended_action": "人工审核后联系并确认问题，不自动承诺赔付",
        "suggested_reply": "您好，很抱歉这次体验没有达到预期。我们已记录您的问题，会先核实具体情况并给您一个明确处理方案。",
    }


def create_review_task(*, shop_id: str, customer_uid: str, source: str,
                       text: str, customer_value: str = "unknown", order_id: str = "") -> Optional[ReviewRecoveryTask]:
    result = analyze_review_risk(text)
    if not result:
        return None
    existing = _find_active_task(shop_id=str(shop_id), customer_uid=str(customer_uid))
    if existing:
        merged_text = (existing.source_text or "").strip()
        if str(text).strip() and str(text).strip() not in merged_text:
            merged_text = f"{merged_text}\n{text}".strip()
        update_review_task(
            existing.task_id,
            source_text=merged_text,
            problem_type=result["problem_type"],
            risk_level="high" if existing.risk_level == "high" or result["risk_level"] == "high" else result["risk_level"],
            recommended_action=result["recommended_action"],
            suggested_reply=result["suggested_reply"],
        )
        existing.source_text = merged_text
        existing.problem_type = result["problem_type"]
        existing.risk_level = "high" if existing.risk_level == "high" or result["risk_level"] == "high" else result["risk_level"]
        existing.recommended_action = result["recommended_action"]
        existing.suggested_reply = result["suggested_reply"]
        return existing
    if customer_value == "unknown":
        customer_value = infer_customer_value(shop_id=str(shop_id), customer_uid=str(customer_uid))
    task = ReviewRecoveryTask(
        task_id=uuid.uuid4().hex, shop_id=str(shop_id), customer_uid=str(customer_uid), order_id=str(order_id or ""),
        source=str(source), source_text=str(text), customer_value=str(customer_value), **result,
    )
    save_review_task(task)
    return task


def _find_active_task(*, shop_id: str, customer_uid: str):
    try:
        from sqlalchemy import select
        from sqlalchemy.orm import sessionmaker
        from database.db_manager import db_manager
        from Decision.models import Base, ReviewRecoveryTaskRecord
        Base.metadata.create_all(db_manager.engine)
        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        with Session() as session:
            stmt = (select(ReviewRecoveryTaskRecord)
                    .where(ReviewRecoveryTaskRecord.shop_id == shop_id,
                           ReviewRecoveryTaskRecord.customer_uid == customer_uid,
                           ReviewRecoveryTaskRecord.status.in_(("pending_review", "in_progress")))
                    .order_by(ReviewRecoveryTaskRecord.created_at.desc()).limit(1))
            record = session.scalar(stmt)
            if not record:
                return None
            return ReviewRecoveryTask(
                task_id=record.task_id, shop_id=record.shop_id, customer_uid=record.customer_uid,
                order_id=str(getattr(record, "order_id", "") or ""),
                order_business_status=str(getattr(record, "order_business_status", "") or ""),
                order_shipping_status=str(getattr(record, "order_shipping_status", "") or ""),
                order_aftersale_status=str(getattr(record, "order_aftersale_status", "") or ""),
                order_latest_trace=str(getattr(record, "order_latest_trace", "") or ""),
                source=record.source, source_text=record.source_text, problem_type=record.problem_type,
                customer_value=record.customer_value, risk_level=record.risk_level,
                recommended_action=record.recommended_action, suggested_reply=record.suggested_reply,
                status=record.status, created_at=record.created_at,
            )
    except Exception:
        return None


def infer_customer_value(*, shop_id: str, customer_uid: str) -> str:
    """基于已验证的客户画像给出建议等级；缺少数据时保持 unknown。"""
    try:
        from sqlalchemy import select
        from sqlalchemy.orm import sessionmaker
        from database.db_manager import db_manager
        from Decision.models import Base, CustomerIdentity, CustomerProfile
        Base.metadata.create_all(db_manager.engine)
        Session = sessionmaker(bind=db_manager.engine, expire_on_commit=False)
        with Session() as session:
            identity = session.scalar(select(CustomerIdentity).where(
                CustomerIdentity.shop_id == str(shop_id), CustomerIdentity.buyer_id == str(customer_uid)
            ))
            if not identity:
                return "unknown"
            profile = session.get(CustomerProfile, identity.customer_id)
            if not profile:
                return "unknown"
            orders = int(profile.purchase_count or 0)
            spend = int(profile.total_spend_cents or 0)
            aftersales = int(profile.aftersale_count or 0)
            if orders >= 5 or spend >= 100000 or (orders >= 3 and aftersales == 0):
                return "高"
            if orders >= 2 or spend >= 30000:
                return "中"
            if orders >= 1 or spend > 0:
                return "低"
    except Exception:
        return "unknown"
    return "unknown"
