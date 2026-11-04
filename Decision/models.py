"""V2.0.1 tables; isolated from existing application models."""

from datetime import datetime

from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import declarative_base

Base = declarative_base()


class CustomerProfile(Base):
    __tablename__ = "customer_profiles"
    id = Column(Integer, primary_key=True)
    purchase_count = Column(Integer, nullable=True)
    total_spend_cents = Column(Integer, nullable=True)
    aftersale_count = Column(Integer, nullable=True)
    statistics_updated_at = Column(DateTime, nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class CustomerIdentity(Base):
    __tablename__ = "customer_identities"
    id = Column(Integer, primary_key=True)
    customer_id = Column(Integer, ForeignKey("customer_profiles.id"), nullable=False)
    channel = Column(String(32), nullable=False)
    shop_id = Column(String(100), nullable=False)
    buyer_id = Column(String(100), nullable=False)
    nickname_snapshot = Column(String(100), nullable=True)
    first_seen_at = Column(DateTime, default=datetime.now, nullable=False)
    last_seen_at = Column(DateTime, default=datetime.now, nullable=False)
    __table_args__ = (UniqueConstraint("channel", "shop_id", "buyer_id", name="uq_customer_platform_identity"),)


class CustomerState(Base):
    __tablename__ = "customer_states"
    customer_id = Column(Integer, ForeignKey("customer_profiles.id"), primary_key=True)
    shop_id = Column(String(100), nullable=False)
    status = Column(String(32), default="normal", nullable=False)
    risk_level = Column(String(16), default="low", nullable=False)
    contact_preference = Column(String(24), default="unknown", nullable=False)
    active_order_id = Column(String(100), nullable=True)
    state_version = Column(Integer, default=1, nullable=False)
    updated_at = Column(DateTime, default=datetime.now, nullable=False)


class CustomerStatusHistory(Base):
    __tablename__ = "customer_status_history"
    id = Column(Integer, primary_key=True)
    transition_id = Column(String(180), unique=True, nullable=False)
    customer_id = Column(Integer, ForeignKey("customer_profiles.id"), nullable=False)
    shop_id = Column(String(100), nullable=False)
    old_status = Column(String(32), nullable=False)
    new_status = Column(String(32), nullable=False)
    reason_code = Column(String(64), nullable=False)
    source_event_id = Column(String(180), nullable=False)
    decided_by = Column(String(32), default="decision_rules", nullable=False)
    policy_version = Column(String(32), nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class DecisionEvent(Base):
    __tablename__ = "decision_events"
    id = Column(Integer, primary_key=True)
    event_id = Column(String(180), unique=True, nullable=False)
    customer_id = Column(Integer, ForeignKey("customer_profiles.id"), nullable=False)
    shop_id = Column(String(100), nullable=False)
    buyer_id = Column(String(100), nullable=False)
    source_message_id = Column(String(120), nullable=True)
    category = Column(String(32), nullable=False)
    risk_tags_json = Column(Text, nullable=False)
    risk_level = Column(String(16), nullable=False)
    confidence = Column(Float, nullable=False)
    evidence_json = Column(Text, nullable=False)
    alternatives_json = Column(Text, nullable=False)
    recommended_action = Column(String(64), nullable=False)
    policy_version = Column(String(32), nullable=False)
    execution_mode = Column(String(16), default="shadow", nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class DecisionInputObservation(Base):
    """Exact message observed by a shadow decision; kept separate for additive migration."""
    __tablename__ = "decision_input_observations"
    event_id = Column(String(180), primary_key=True)
    message_text = Column(Text, nullable=False)
    message_type = Column(String(32), nullable=False)
    fallback_reason = Column(String(64), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class AgentActionLog(Base):
    __tablename__ = "agent_action_logs"
    id = Column(Integer, primary_key=True)
    action_id = Column(String(180), unique=True, nullable=False)
    source_event_id = Column(String(180), nullable=False)
    customer_id = Column(Integer, ForeignKey("customer_profiles.id"), nullable=False)
    shop_id = Column(String(100), nullable=False)
    agent_name = Column(String(64), nullable=False)
    input_snapshot_json = Column(Text, nullable=False)
    decision_json = Column(Text, nullable=False)
    requested_action = Column(String(64), nullable=False)
    executed_action = Column(String(64), nullable=True)
    execution_status = Column(String(24), default="suggested", nullable=False)
    result_code = Column(String(64), nullable=True)
    cost_amount_cents = Column(Integer, nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    finished_at = Column(DateTime, nullable=True)


class MerchantPolicy(Base):
    __tablename__ = "merchant_policies"
    id = Column(Integer, primary_key=True)
    shop_id = Column(String(100), nullable=False)
    policy_version = Column(String(32), nullable=False)
    policy_json = Column(Text, nullable=False)
    status = Column(String(16), nullable=False)
    effective_at = Column(DateTime, nullable=True)
    created_by = Column(String(100), nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
    __table_args__ = (UniqueConstraint("shop_id", "policy_version", name="uq_merchant_policy_version"),)


class ReviewRecoveryTaskRecord(Base):
    __tablename__ = "review_recovery_tasks"
    task_id = Column(String(64), primary_key=True)
    shop_id = Column(String(100), nullable=False)
    customer_uid = Column(String(100), nullable=False)
    order_id = Column(String(100), nullable=True)
    order_business_status = Column(String(64), nullable=True)
    order_shipping_status = Column(String(64), nullable=True)
    order_aftersale_status = Column(String(64), nullable=True)
    order_latest_trace = Column(Text, nullable=True)
    source = Column(String(32), nullable=False)
    source_text = Column(Text, nullable=False)
    problem_type = Column(String(32), nullable=False)
    customer_value = Column(String(32), nullable=False)
    risk_level = Column(String(16), nullable=False)
    recommended_action = Column(Text, nullable=False)
    suggested_reply = Column(Text, nullable=False)
    status = Column(String(24), default="pending_review", nullable=False)
    result_note = Column(Text, nullable=True)
    created_at = Column(DateTime, default=datetime.now, nullable=False)


class CompensationAuditLog(Base):
    __tablename__ = "compensation_audit_logs"
    id = Column(Integer, primary_key=True)
    shop_id = Column(String(100), nullable=False)
    order_id = Column(String(100), nullable=True)
    customer_value = Column(String(32), nullable=False)
    risk_level = Column(String(16), nullable=False)
    order_amount_cents = Column(Integer, nullable=False)
    suggested_amount_cents = Column(Integer, nullable=False)
    allowed = Column(Boolean, nullable=False)
    requires_approval = Column(Boolean, nullable=False)
    reason = Column(Text, nullable=False)
    created_at = Column(DateTime, default=datetime.now, nullable=False)
