"""将一次合并回复的结果回写给每条原始平台消息。"""
from datetime import datetime, timedelta

from database.inbox_service import message_inbox_service
from database.models import MessageInbox
from database.db_manager import db_manager
from utils.logger_loguru import get_logger

logger = get_logger("InboxStatus")


def context_message_ids(context) -> list[str]:
    kwargs = getattr(context, "kwargs", None)
    ids = getattr(kwargs, "inbox_message_ids", None)
    if ids:
        return list(dict.fromkeys(str(value).strip() for value in ids if str(value).strip()))
    message_id = str(getattr(kwargs, "msg_id", "") or "").strip()
    return [message_id] if message_id else []


def update_context_status(context, shop_id: str, status: str, **fields) -> int:
    count = 0
    for message_id in context_message_ids(context):
        if message_inbox_service.update_status(
            channel="pinduoduo", shop_id=str(shop_id),
            platform_message_id=message_id, status=status, **fields
        ):
            count += 1
    return count


def mark_same_burst_sibling_replied(context, shop_id: str, window_seconds: int = 120,
                                     **fields) -> int:
    """AI 回复成功后，把同一买家在同一时间窗口内仍挂在待回复里的
    其他消息（如 Titan 标记为“不支持”的图片/视频）一并标记为已回复。

    这些消息本身不会单独触发 AI 回复（INBOX_ONLY），但买家这一轮已经
    通过相邻的文本/卡片消息得到了回复，不应继续计入待回复。
    """
    kwargs = getattr(context, "kwargs", None)
    buyer_id = str(getattr(kwargs, "from_uid", "") or "").strip()
    if not buyer_id or not shop_id:
        return 0

    already = set(context_message_ids(context))
    now = datetime.now()
    window_start = now - timedelta(seconds=max(30, int(window_seconds)))

    updated = 0
    try:
        with db_manager.session_scope() as session:
            rows = session.query(MessageInbox).filter(
                MessageInbox.channel == "pinduoduo",
                MessageInbox.shop_id == str(shop_id),
                MessageInbox.buyer_id == buyer_id,
                MessageInbox.status.in_(("RECEIVED", "PROCESSING", "RETRY")),
            ).all()
            for row in rows:
                if str(row.platform_message_id) in already:
                    continue
                # 仅清理同一时间窗口内的消息，避免把买家更早的未处理问题误标
                ref_time = row.received_at or row.message_timestamp or row.created_at
                if ref_time is not None and ref_time < window_start:
                    continue
                row.status = "REPLIED"
                row.reply_status = fields.get("reply_status", "SENT_UNVERIFIED")
                row.processed_at = now
                row.updated_at = now
                updated += 1
        if updated:
            logger.info(
                f"P0_INBOX_BURST_SIBLINGS_REPLIED shop_id={shop_id} buyer={buyer_id} "
                f"count={updated}"
            )
    except Exception as exc:
        logger.warning(f"同窗口消息状态回写失败: {exc}")
    return updated
