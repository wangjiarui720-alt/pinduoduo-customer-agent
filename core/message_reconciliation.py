"""P0 平台消息对账框架。

扫描器通过依赖注入提供，未配置扫描器时安全跳过；本模块不猜测平台接口，也不直接发送消息。
"""
from dataclasses import dataclass
from datetime import datetime, timedelta
from collections.abc import Mapping
from typing import Iterable, Optional
from core.platform_message_source import PlatformMessageSource
from utils.logger_loguru import get_logger


logger = get_logger("MessageReconciliation")


@dataclass
class ReconciliationItem:
    shop_id: str
    buyer_id: str
    conversation_id: str
    platform_message_id: str
    content: str
    message_timestamp: Optional[datetime] = None


@dataclass
class ReconciliationResult:
    shop_id: str
    scanned: int = 0
    recovered: int = 0
    skipped: int = 0
    failed: int = 0
    reason: str = ""
    platform_state: str = "UNKNOWN"
    platform_unanswered_count: Optional[int] = None


@dataclass
class ReplyVerificationResult:
    shop_id: str
    conversation_id: str
    reply_message_id: str
    state: str = "UNKNOWN"
    reason: str = ""


class MessageReconciliationWorker:
    def __init__(self, source: Optional[PlatformMessageSource] = None,
                 scanner=None,
                 lookback_seconds: int = 1800):
        self.source = source
        self.scanner = scanner  # legacy test seam; platform source is the production seam.
        self.lookback_seconds = max(60, int(lookback_seconds))

    @staticmethod
    def _coerce_item(raw_item, shop_id: str) -> Optional[ReconciliationItem]:
        """Normalize source records without trusting an implementation-specific shape."""
        if isinstance(raw_item, ReconciliationItem):
            return raw_item
        if isinstance(raw_item, Mapping):
            raw_shop = raw_item.get("shop_id")
            if raw_shop is not None and (isinstance(raw_shop, bool) or not isinstance(raw_shop, (str, int))):
                return None
            return ReconciliationItem(
                shop_id=shop_id if raw_shop is None or raw_shop == "" else str(raw_shop),
                buyer_id=str(raw_item.get("buyer_id") or ""),
                conversation_id=str(raw_item.get("conversation_id") or ""),
                platform_message_id=str(
                    raw_item.get("platform_message_id")
                    or raw_item.get("message_id")
                    or ""
                ),
                content=str(raw_item.get("content") or ""),
                message_timestamp=raw_item.get("message_timestamp")
                or raw_item.get("timestamp"),
            )
        return None

    def _persist_items(self, *, shop_id: str, items: Iterable, result: ReconciliationResult) -> None:
        """Persist already-verified source items into the unified Inbox.

        This helper is deliberately fed only by an explicit reconciliation
        call.  It does not fetch, poll, or send anything; duplicate handling
        remains in ``MessageInboxService.upsert_inbound``.
        """
        from core.message_source import ReconciliationSource
        from core.message_ingress import persist_message_event

        items = list(items or [])
        result.scanned = len(items)
        for index, raw_item in enumerate(items):
            item = self._coerce_item(raw_item, shop_id)
            if item is None:
                result.failed += 1
                logger.error(
                    f"P0_RECONCILE_ITEM_INVALID index={index}"
                )
                continue
            item_shop = item.shop_id
            if (item_shop is not None and (isinstance(item_shop, bool)
                    or not isinstance(item_shop, (str, int)))):
                result.failed += 1
                logger.error(f"P0_RECONCILE_SHOP_INVALID index={index}")
                continue
            # Missing shop means the scoped source omitted a redundant field;
            # an explicit different shop must never be relabelled as this one.
            if item_shop is not None and item_shop != "" and str(item_shop) != shop_id:
                result.failed += 1
                logger.error(f"P0_RECONCILE_SHOP_MISMATCH index={index}")
                continue
            if not item.platform_message_id or not item.buyer_id:
                result.skipped += 1
                logger.warning(
                    f"P0_RECONCILE_ITEM_SKIPPED shop_id={shop_id} index={index} "
                    "reason=MISSING_MESSAGE_OR_BUYER_ID"
                )
                continue
            event = ReconciliationSource().to_event(
                shop_id=shop_id, buyer_id=item.buyer_id,
                conversation_id=item.conversation_id,
                message_id=item.platform_message_id,
                content=item.content, timestamp=item.message_timestamp,
                sender="buyer",
            )
            _, created = persist_message_event(event)
            if created:
                result.recovered += 1
            else:
                result.skipped += 1

    def reconcile_sync_shop(self, account: dict) -> ReconciliationResult:
        """Ingest an explicitly requested incremental ``sync/message`` result.

        ``PddSyncMessageSource.sync_messages`` is a compensation seam, not an
        unanswered-conversation listing.  Keeping this operation separate
        prevents a sync response from being mistaken for a zero pending count.
        UNKNOWN/FAILED responses are surfaced without writing or acknowledging
        any message.
        """
        shop_id = str(account.get("shop_id") or "")
        result = ReconciliationResult(shop_id=shop_id)
        sync = getattr(self.source, "sync_messages", None) if self.source else None
        if not callable(sync):
            result.reason = "sync_not_configured"
            logger.info(f"P0_SYNC_RECONCILE_SKIPPED shop_id={shop_id} reason={result.reason}")
            return result
        try:
            payload = sync(shop_id)
            if not isinstance(payload, dict):
                result.failed = 1
                result.reason = "INVALID_SOURCE_RESULT"
                result.platform_state = "UNKNOWN"
                return result
            state = str(payload.get("state") or "UNKNOWN").upper()
            result.platform_state = state
            if isinstance(payload.get("count"), int):
                result.platform_unanswered_count = payload["count"]
            if state == "UNKNOWN":
                result.reason = str(payload.get("reason") or "UNKNOWN")
                return result
            if state == "FAILED":
                result.failed = 1
                result.reason = str(payload.get("reason") or "FAILED")
                return result
            if state == "NO":
                result.reason = str(payload.get("reason") or "SYNC_EMPTY")
                return result
            if state != "YES":
                result.failed = 1
                result.reason = str(payload.get("reason") or state)
                return result
            items = payload.get("items")
            if not isinstance(items, list):
                result.failed = 1
                result.reason = "MISSING_ITEMS"
                return result
            self._persist_items(shop_id=shop_id, items=items, result=result)
            result.reason = str(payload.get("reason") or "SYNC_RESPONSE")
            logger.info(
                f"P0_SYNC_RECONCILE_RESULT shop_id={shop_id} scanned={result.scanned} "
                f"recovered={result.recovered} skipped={result.skipped} failed={result.failed}"
            )
        except Exception as exc:
            result.failed = 1
            result.reason = str(exc)
            logger.error(f"P0_SYNC_RECONCILE_FAILED shop_id={shop_id} error={exc}")
        return result

    def reconcile_shop(self, account: dict) -> ReconciliationResult:
        shop_id = str(account.get("shop_id") or "")
        result = ReconciliationResult(shop_id=shop_id)
        if not self.source and not self.scanner:
            result.reason = "scanner_not_configured"
            logger.info(f"P0_RECONCILE_SKIPPED shop_id={shop_id} reason={result.reason}")
            return result
        window = {
            "shop_id": shop_id,
            "user_id": str(account.get("user_id") or ""),
            "since": datetime.now() - timedelta(seconds=self.lookback_seconds),
        }
        try:
            if self.source:
                listing = self.source.list_unanswered_conversations(shop_id)
                if not isinstance(listing, dict):
                    result.failed = 1
                    result.reason = "INVALID_SOURCE_RESULT"
                    logger.error(
                        f"P0_RECONCILE_FAILED shop_id={shop_id} error={result.reason}"
                    )
                    return result

                listing_state = str(listing.get("state") or "UNKNOWN").upper()
                result.platform_state = listing_state
                if isinstance(listing.get("count"), int):
                    result.platform_unanswered_count = listing["count"]
                if listing_state == "UNKNOWN":
                    result.reason = str(listing.get("reason") or "UNKNOWN")
                    logger.info(f"P0_RECONCILE_UNKNOWN shop_id={shop_id} reason={result.reason}")
                    return result
                if listing_state not in {"YES", "NO"}:
                    result.failed = 1
                    result.reason = str(listing.get("reason") or listing_state)
                    logger.error(
                        f"P0_RECONCILE_FAILED shop_id={shop_id} error={result.reason} "
                        f"state={listing_state}"
                    )
                    return result

                raw_items = listing.get("items")
                if listing_state == "YES" and raw_items is None:
                    result.failed = 1
                    result.reason = "MISSING_ITEMS"
                    logger.error(
                        f"P0_RECONCILE_FAILED shop_id={shop_id} error={result.reason}"
                    )
                    return result
                items = list(raw_items or [])
            else:
                items = list(self.scanner(window) or [])
            self._persist_items(shop_id=shop_id, items=items, result=result)
            logger.info(
                f"P0_RECONCILE_RESULT shop_id={shop_id} scanned={result.scanned} "
                f"recovered={result.recovered} skipped={result.skipped} failed={result.failed}"
            )
        except Exception as exc:
            result.failed = 1
            result.reason = str(exc)
            logger.error(f"P0_RECONCILE_FAILED shop_id={shop_id} error={exc}")
        return result

    def verify_reply(self, *, shop_id: str, conversation_id: str,
                     reply_message_id: str) -> ReplyVerificationResult:
        """只读确认发送结果；发送函数成功不等于 VERIFIED。"""
        result = ReplyVerificationResult(
            shop_id=str(shop_id or ""), conversation_id=str(conversation_id or ""),
            reply_message_id=str(reply_message_id or ""),
        )
        if not self.source:
            result.reason = "scanner_not_configured"
            return result
        try:
            raw = self.source.verify_reply(result.shop_id, result.conversation_id, result.reply_message_id)
            if not isinstance(raw, dict):
                result.reason = "INVALID_SOURCE_RESULT"
                return result
            state = str(raw.get("reply_state") or raw.get("state") or "UNKNOWN").upper()
            result.state = state if state in {"VERIFIED", "UNVERIFIED", "FAILED", "VERIFY_FAILED", "UNKNOWN"} else "UNKNOWN"
            result.reason = str(raw.get("reason") or "")
        except Exception as exc:
            result.state = "UNKNOWN"
            result.reason = f"SOURCE_ERROR:{type(exc).__name__}"
            logger.error(f"P0_REPLY_VERIFY_FAILED shop_id={result.shop_id} error={exc}")
        return result
