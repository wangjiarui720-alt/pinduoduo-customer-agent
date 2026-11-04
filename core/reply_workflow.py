"""Safe AI reply-draft workflow.

Generation and sending are deliberately separate.  This module is usable by
the UI and by tests without starting a channel or making a network request.
"""
from __future__ import annotations

import asyncio
import os
import threading
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Callable, Dict, Optional

from Agent.CustomerAgent.custom.knowledge_action_router import sanitize_final_reply
from utils.logger_loguru import get_logger

logger = get_logger("ReplyWorkflow")
AUTO_SEND = os.getenv("AUTO_SEND", "false").strip().lower() in {"1", "true", "yes", "on"}


@dataclass
class ReplyDraft:
    draft_id: str
    channel: str
    shop_id: str
    user_id: str
    customer_uid: str
    message_id: str
    source_text: str
    text: str
    decision_event_id: Optional[str] = None
    status: str = "pending_review"
    created_at: datetime = field(default_factory=datetime.now)
    sent_at: Optional[datetime] = None
    send_result: Optional[Dict[str, Any]] = None
    jev_verdict: Optional[Dict[str, Any]] = None


class ReplyWorkflow:
    """In-memory draft registry with idempotent, human-confirmed sending."""

    def __init__(self, *, bot=None, sender_factory: Optional[Callable[[str, str], Any]] = None):
        self.bot = bot
        self.sender_factory = sender_factory or self._default_sender_factory
        self._drafts: Dict[str, ReplyDraft] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _default_sender_factory(shop_id: str, user_id: str):
        from Channel.pinduoduo.utils.API.send_message import SendMessage
        return SendMessage(shop_id, user_id)

    async def generate_draft(self, *, context, metadata: Dict[str, Any], bot=None) -> ReplyDraft:
        """Generate a draft and persist a decision observation; never sends."""
        source_text = str(getattr(context, "content", "") or "").strip()
        channel = str(metadata.get("channel") or "pinduoduo")
        shop_id = str(metadata.get("shop_id") or "")
        user_id = str(metadata.get("user_id") or "")
        customer_uid = str(metadata.get("from_uid") or metadata.get("customer_uid") or "")
        message_id = str(metadata.get("message_id") or "")
        if not source_text:
            raise ValueError("source_text_required")
        if not shop_id or not customer_uid:
            raise ValueError("shop_and_customer_required")

        event_id = await asyncio.to_thread(self._observe, channel, shop_id, customer_uid,
                                           source_text, message_id, context)
        active_bot = bot or self.bot
        if active_bot is not None:
            if hasattr(active_bot, "async_reply"):
                result = await active_bot.async_reply(source_text, context)
            elif hasattr(active_bot, "reply"):
                result = await asyncio.to_thread(active_bot.reply, source_text, context)
            else:
                raise RuntimeError("bot_reply_not_available")
            candidate = getattr(result, "content", result)
        else:
            candidate = await self._generate_with_existing_llm(source_text, context, metadata)
        text = sanitize_final_reply(str(candidate or "").strip())
        if not text:
            raise RuntimeError("empty_ai_draft")

        draft = ReplyDraft(
            draft_id=uuid.uuid4().hex, channel=channel, shop_id=shop_id, user_id=user_id,
            customer_uid=customer_uid, message_id=message_id, source_text=source_text,
            text=text, decision_event_id=event_id,
        )
        with self._lock:
            self._drafts[draft.draft_id] = draft
        logger.info("生成AI回复草稿（未发送） draft_id={}", draft.draft_id)
        return draft

    @staticmethod
    async def _generate_with_existing_llm(source_text, context, metadata):
        """Reuse the configured LLM client with tools disabled for draft-only work."""
        from Agent.CustomerAgent.custom.agent_config import AgentConfig
        from Agent.CustomerAgent.custom.llm_client import LLMClient
        config = AgentConfig.load_from_config()
        if not config.validate():
            raise RuntimeError("llm_config_missing")
        client = LLMClient(
            api_key=config.api_key, api_base=config.api_base, model_name=config.model_name,
            temperature=config.temperature, max_tokens=max(config.max_tokens, 180),
            tool_call_max_tokens=config.tool_call_max_tokens,
            request_timeout_seconds=config.request_timeout_seconds,
            max_concurrent_requests=config.max_concurrent_requests,
            fallback_api_key=config.fallback_api_key, fallback_api_base=config.fallback_api_base,
            fallback_model_name=config.fallback_model_name,
            fallback_timeout_seconds=config.fallback_timeout_seconds,
            fallback_enabled=config.fallback_enabled, tools=[],
        )
        await client.initialize()
        platform_label = str((metadata or {}).get("platform_label") or "拼多多").strip()[:40]
        messages = [
            {"role": "system", "content": f"你是{platform_label}商家客服的草稿助手。仅生成供人工审核的回复，不调用工具、不承诺退款赔付、不索要评价修改。订单、物流和库存若未提供可靠数据，不得编造。回复简洁、礼貌。"},
            {"role": "user", "content": source_text},
        ]
        response = await client.chat(messages, tool_choice="none", tools=[])
        return response.content

    def get(self, draft_id: str) -> Optional[ReplyDraft]:
        with self._lock:
            return self._drafts.get(str(draft_id))

    def confirm_and_send(self, draft_id: str, *, shop_id: str, channel: str,
                         customer_uid: Optional[str] = None, message_id: str = "",
                         from_uid: Optional[str] = None, user_id: Optional[str] = None,
                         edited_text: Optional[str] = None,
                         confirmed: bool = False) -> ReplyDraft:
        """Send exactly once after explicit human confirmation and identity checks."""
        with self._lock:
            draft = self._drafts.get(str(draft_id))
            if draft is None:
                raise KeyError("draft_not_found")
            if not confirmed:
                raise PermissionError("human_confirmation_required")
            customer_uid = str(customer_uid or from_uid or "")
            checks = {
                "shop_id": (draft.shop_id, str(shop_id)),
                "channel": (draft.channel, str(channel)),
                "customer_uid": (draft.customer_uid, str(customer_uid)),
                "message_id": (draft.message_id, str(message_id)),
            }
            for name, (expected, actual) in checks.items():
                if expected != actual:
                    raise ValueError(f"identity_mismatch:{name}")
            if user_id is not None and str(user_id) != draft.user_id:
                raise ValueError("identity_mismatch:user_id")
            if draft.status == "sent":
                return draft
            text = str(edited_text if edited_text is not None else draft.text).strip()
            if not text:
                raise ValueError("reply_text_required")
            if AUTO_SEND is False and not confirmed:
                raise PermissionError("auto_send_disabled")
            draft.status = "sending"
            draft.text = text
            try:
                sender = self.sender_factory(draft.shop_id, draft.user_id)
                result = sender.send_text(draft.customer_uid, text)
            except Exception as exc:
                draft.status = "send_failed"
                draft.send_result = {"error": str(exc)}
                self._record_result(draft, False, "send_exception")
                try:
                    logger.error("安全发送失败 draft_id={}: {}", draft.draft_id, exc)
                except Exception:
                    pass
                return draft

            ok = isinstance(result, dict) and result.get("success") is True
            draft.send_result = result if isinstance(result, dict) else {"raw": result}
            if not ok:
                draft.status = "send_failed"
                self._record_result(draft, False, "send_failed")
                return draft

            # Commit the delivery outcome before any best-effort persistence or
            # logging. A post-send failure must never make a delivered draft
            # look retryable to a subsequent confirmation.
            draft.status = "sent"
            draft.sent_at = datetime.now()
            try:
                self._record_chat(draft)
            except Exception:
                pass
            try:
                self._record_result(draft, True, "reply_sent")
            except Exception:
                pass
            try:
                logger.info("人工确认回复发送成功 draft_id={}", draft.draft_id)
            except Exception:
                pass
            return draft

    @staticmethod
    def _observe(channel, shop_id, customer_uid, text, message_id, context):
        try:
            from Decision.service import observe_shadow
            return observe_shadow(channel=channel, shop_id=shop_id, buyer_id=customer_uid,
                                  text=text, message_id=message_id or None,
                                  message_type=str(getattr(getattr(context, "type", None), "value", "text")))
        except Exception as exc:
            logger.warning("决策观察失败: {}", exc)
            return None

    @staticmethod
    def _record_result(draft: ReplyDraft, sent: bool, reason: str):
        if draft.decision_event_id:
            try:
                from Decision.service import record_shadow_result
                record_shadow_result(draft.decision_event_id, sent=sent,
                                     fallback=not sent, fallback_reason=None if sent else reason)
            except Exception as exc:
                logger.warning("决策结果记录失败: {}", exc)

    @staticmethod
    def _record_chat(draft: ReplyDraft):
        try:
            from database.chat_record_service import ChatRecordService
            ChatRecordService().add_record(shop_key=draft.shop_id, shop_name=None,
                                           customer_uid=draft.customer_uid, role="assistant",
                                           content=draft.text)
        except Exception as exc:
            logger.warning("发送结果写入聊天记录失败: {}", exc)
