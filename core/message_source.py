"""P0 统一消息事件与来源抽象；不负责回复或平台请求。"""
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Protocol


@dataclass(frozen=True)
class MessageEvent:
    source: str
    shop_id: str
    buyer_id: str
    conversation_id: str
    message_id: str
    content: str
    timestamp: Optional[datetime]
    sender: str


class MessageSource(Protocol):
    source_name: str

    def to_event(self, **fields) -> MessageEvent:
        ...


def _timestamp(value) -> Optional[datetime]:
    if isinstance(value, datetime):
        return value
    try:
        number = float(value)
        if number > 10_000_000_000:
            number /= 1000
        return datetime.fromtimestamp(number) if number > 0 else None
    except (TypeError, ValueError, OverflowError, OSError):
        return None


class WebSocketSource:
    source_name = "websocket"

    def to_event(self, **fields) -> MessageEvent:
        shop_id = str(fields.get("shop_id") or "")
        buyer_id = str(fields.get("buyer_id") or "")
        return MessageEvent(
            source=str(fields.get("source") or self.source_name),
            shop_id=shop_id, buyer_id=buyer_id,
            conversation_id=str(fields.get("conversation_id") or f"{shop_id}:{buyer_id}"),
            message_id=str(fields.get("message_id") or "").strip(),
            content=str(fields.get("content") or ""),
            timestamp=_timestamp(fields.get("timestamp")),
            sender=str(fields.get("sender") or "unknown"),
        )


class ReconciliationSource(WebSocketSource):
    source_name = "reconcile_scan"
