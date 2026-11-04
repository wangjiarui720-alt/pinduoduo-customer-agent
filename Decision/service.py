"""V2.0.1 customer identity and decision shadow service.

This module only records observations. It never sends a message or invokes a tool.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from typing import Optional

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .models import (
    AgentActionLog, Base, CustomerIdentity, CustomerProfile, CustomerState,
    CustomerStatusHistory, DecisionEvent, DecisionInputObservation, MerchantPolicy,
)

POLICY_VERSION = "v2.0.1"
DEFAULT_POLICY = {"decision_shadow_mode": True, "compensation_enabled": False}


@dataclass(frozen=True)
class Decision:
    category: str
    risk_tags: tuple[str, ...]
    risk_level: str
    confidence: float
    evidence: tuple[str, ...]
    alternatives: tuple[str, ...]
    recommended_action: str = "continue_existing_customer_service"


def classify(text: str) -> Decision:
    """Small explainable baseline classifier; tags can coexist with a primary category."""
    value = (text or "").strip()
    review = any(word in value for word in ("差评", "一星", "两星", "评价很差"))
    complaint = any(word in value for word in ("投诉", "举报", "平台介入", "拼多多介入"))
    aftersale = any(word in value for word in ("退款", "退货", "换货", "坏了", "破损", "发错", "少件", "质量问题"))
    tags = tuple(tag for hit, tag in ((review, "review_risk"), (complaint, "complaint_risk")) if hit)
    if review:
        return Decision("review_risk", tags, "high", .85, ("买家消息含明确评价风险表述",), ("complaint", "aftersale"))
    if complaint:
        return Decision("complaint", tags, "high", .85, ("买家消息含明确投诉或平台介入表述",), ("aftersale",))
    if aftersale:
        return Decision("aftersale", tags, "medium", .75, ("买家消息含售后诉求",), ("normal_inquiry",))
    return Decision("normal_inquiry", (), "low", .55, ("未命中明确售后、投诉或评价风险规则",), ())


def _json(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class DecisionService:
    def __init__(self, engine=None):
        if engine is None:
            from database.db_manager import db_manager
            engine = db_manager.engine
        self.engine = engine
        # Only create the new tables. Existing application tables are untouched.
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine, expire_on_commit=False)

    def observe(self, *, channel: str, shop_id: str, buyer_id: str, text: str,
                message_id: Optional[str] = None, message_type: str = "text",
                nickname: Optional[str] = None) -> Optional[str]:
        """Persist a shadow decision and return its event ID, or None if identity is missing."""
        channel, shop_id, buyer_id = (str(x or "").strip() for x in (channel, shop_id, buyer_id))
        if not all((channel, shop_id, buyer_id)) or buyer_id.lower() in {"none", "null", "unknown"}:
            return None
        event_id = self._event_id(channel, shop_id, buyer_id, message_id)
        decision = classify(text)
        with self.sessions() as session:
            existing = session.scalar(select(DecisionEvent).where(DecisionEvent.event_id == event_id))
            if existing:
                return event_id
            try:
                customer_id = self._identity(session, channel, shop_id, buyer_id, nickname)
                policy_version = self._policy_version(session, shop_id)
                event = DecisionEvent(
                    event_id=event_id, customer_id=customer_id, shop_id=shop_id, buyer_id=buyer_id,
                    source_message_id=message_id, category=decision.category,
                    risk_tags_json=_json(decision.risk_tags), risk_level=decision.risk_level,
                    confidence=decision.confidence, evidence_json=_json(decision.evidence),
                    alternatives_json=_json(decision.alternatives),
                    recommended_action=decision.recommended_action,
                    policy_version=policy_version, execution_mode="shadow",
                )
                session.add(event)
                session.add(DecisionInputObservation(
                    event_id=event_id, message_text=text or "", message_type=message_type,
                ))
                self._update_state(session, customer_id, shop_id, event_id, decision, policy_version)
                session.add(AgentActionLog(
                    action_id=event_id + ":customer_service", source_event_id=event_id,
                    customer_id=customer_id, shop_id=shop_id, agent_name="decision_center",
                    input_snapshot_json=_json({
                        "message_type": message_type,
                        "text_sha256": hashlib.sha256((text or "").encode("utf-8")).hexdigest(),
                        "text_length": len(text or ""),
                        "order_id": None,
                    }),
                    decision_json=_json({
                        "category": decision.category, "risk_tags": decision.risk_tags,
                        "confidence": decision.confidence, "evidence": decision.evidence,
                        "alternatives": decision.alternatives, "policy_version": policy_version,
                    }),
                    requested_action=decision.recommended_action,
                ))
                # This is a local rule-based Jev candidate, not an external Jev API call.
                # It is recorded only; the existing reply/send path remains authoritative.
                try:
                    from core.jev_decision import get_jev_provider
                    problem_type = {
                        "review_risk": "service", "complaint": "service",
                        "aftersale": "refund" if any(word in (text or "") for word in ("退款", "退货", "退钱")) else "quality",
                    }.get(decision.category, "")
                    jev_provider = get_jev_provider()
                    recommendation = jev_provider.recommend_next_action(
                        text=text, risk_level=decision.risk_level, problem_type=problem_type,
                    )
                    session.add(AgentActionLog(
                        action_id=event_id + ":jev_shadow", source_event_id=event_id,
                        customer_id=customer_id, shop_id=shop_id, agent_name="jev_local_shadow",
                        input_snapshot_json=_json({"category": decision.category, "risk_level": decision.risk_level,
                                                   "problem_type": problem_type, "order_id": None}),
                        decision_json=_json({"action": recommendation.action,
                                             "confidence": recommendation.confidence,
                                             "reason": recommendation.reason,
                                             "alternatives": recommendation.alternatives,
                                             "provider": recommendation.provider,
                                             "execution_mode": recommendation.execution_mode}),
                        requested_action=recommendation.action,
                    ))
                except Exception:
                    # Shadow advice must never disrupt customer identity, decision logging or replies.
                    pass
                session.commit()
            except IntegrityError:
                session.rollback()
                if session.scalar(select(DecisionEvent).where(DecisionEvent.event_id == event_id)):
                    return event_id
                raise
        return event_id

    def record_result(self, event_id: Optional[str], *, sent: bool, fallback: bool = False,
                      fallback_reason: Optional[str] = None) -> None:
        if not event_id:
            return
        with self.sessions() as session:
            log = session.scalar(select(AgentActionLog).where(AgentActionLog.action_id == event_id + ":customer_service"))
            if not log or log.execution_status == "executed":
                return
            log.executed_action = "existing_customer_service"
            log.execution_status = "executed" if sent else "failed"
            log.result_code = "fallback_sent" if sent and fallback else ("reply_sent" if sent else "reply_failed")
            log.finished_at = datetime.now()
            if fallback and fallback_reason:
                observation = session.get(DecisionInputObservation, event_id)
                if observation:
                    observation.fallback_reason = fallback_reason
            session.commit()

    @staticmethod
    def _event_id(channel: str, shop_id: str, buyer_id: str, message_id: Optional[str]) -> str:
        if message_id:
            key = "|".join((channel, shop_id, buyer_id, str(message_id)))
            return hashlib.sha256(key.encode("utf-8")).hexdigest()
        return uuid.uuid4().hex  # No platform message ID: never deduplicate distinct identical messages.

    @staticmethod
    def _identity(session: Session, channel: str, shop_id: str, buyer_id: str,
                  nickname: Optional[str]) -> int:
        identity = session.scalar(select(CustomerIdentity).where(
            CustomerIdentity.channel == channel, CustomerIdentity.shop_id == shop_id,
            CustomerIdentity.buyer_id == buyer_id,
        ))
        if identity:
            identity.last_seen_at = datetime.now()
            if nickname:
                identity.nickname_snapshot = str(nickname)[:100]
            return identity.customer_id
        profile = CustomerProfile()  # Aggregates remain NULL until a verified order source exists.
        session.add(profile)
        session.flush()
        session.add(CustomerIdentity(customer_id=profile.id, channel=channel, shop_id=shop_id,
                                     buyer_id=buyer_id, nickname_snapshot=(str(nickname)[:100] if nickname else None)))
        return profile.id

    @staticmethod
    def _policy_version(session: Session, shop_id: str) -> str:
        policy = session.scalar(select(MerchantPolicy).where(
            MerchantPolicy.shop_id == shop_id, MerchantPolicy.status == "active",
        ).order_by(MerchantPolicy.effective_at.desc(), MerchantPolicy.id.desc()))
        return policy.policy_version if policy else POLICY_VERSION

    @staticmethod
    def _update_state(session: Session, customer_id: int, shop_id: str, event_id: str,
                      decision: Decision, policy_version: str) -> None:
        state = session.get(CustomerState, customer_id)
        target = {
            "normal_inquiry": "normal", "aftersale": "aftersale",
            "complaint": "complaint_risk", "review_risk": "review_risk",
        }[decision.category]
        if state is None:
            state = CustomerState(customer_id=customer_id, shop_id=shop_id, status=target,
                                  risk_level=decision.risk_level)
            session.add(state)
            old = "unresolved"
        else:
            old = state.status
            # A normal follow-up is not proof that a complaint has been resolved.
            if target != "normal" or old == "normal":
                state.status = target
                state.risk_level = decision.risk_level
            state.state_version += 1
            state.updated_at = datetime.now()
        if old != state.status:
            session.add(CustomerStatusHistory(
                transition_id=event_id + ":status", customer_id=customer_id, shop_id=shop_id,
                old_status=old, new_status=state.status, reason_code=decision.category,
                source_event_id=event_id, policy_version=policy_version,
            ))


@lru_cache(maxsize=1)
def get_decision_service() -> DecisionService:
    return DecisionService()


def observe_shadow(**kwargs) -> Optional[str]:
    """Called inside a worker thread so first-time schema checks do not block the event loop."""
    return get_decision_service().observe(**kwargs)


def record_shadow_result(event_id: Optional[str], **kwargs) -> None:
    get_decision_service().record_result(event_id, **kwargs)
