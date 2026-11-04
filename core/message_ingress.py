"""统一消息入口：两个来源先持久化到同一个 Inbox。"""
from core.message_source import MessageEvent
from database.inbox_service import message_inbox_service


def persist_message_event(event: MessageEvent):
    if not event.shop_id or not event.buyer_id or not event.message_id:
        raise ValueError("消息缺少 shop_id、buyer_id 或平台 message_id")
    if event.sender != "buyer":
        raise ValueError("仅买家消息可进入待回复 Inbox")
    return message_inbox_service.upsert_inbound(
        channel="pinduoduo", shop_id=event.shop_id, buyer_id=event.buyer_id,
        conversation_id=event.conversation_id, platform_message_id=event.message_id,
        message_content=event.content, source=event.source,
        message_timestamp=event.timestamp,
    )
