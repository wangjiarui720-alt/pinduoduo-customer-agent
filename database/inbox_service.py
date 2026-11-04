"""P0 统一 Message Inbox 服务。只负责幂等持久化，不直接触发回复。"""
import json
from datetime import datetime
from typing import Optional

from sqlalchemy import select, update, func
from sqlalchemy.exc import IntegrityError
from database.db_manager import db_manager
from database.models import MessageInbox
from utils.logger_loguru import get_logger


logger = get_logger("MessageInbox")

# 拼多多平台系统通知类消息类型（机器人暂停/恢复、工单提醒、纠纷预警、物流通知、
# 回复速度提醒等）。这些不是买家发来的聊天内容，不需要回复，入库即置 SKIPPED，
# 不计入"待回复"，避免工作台待回复计数虚高。
SYSTEM_NOTICE_TYPES = {8, 31, 42, 51, 64, 76, 1002}

# 部分平台通知以纯文本下发（不带 JSON type 包装），按话术关键词识别。
# 命中即视为系统通知，不触发 AI 回复、不计待回复。
SYSTEM_NOTICE_KEYWORDS = (
    "退货商品已签收",
    "请您尽快处理售后",
    "已为您创建为工单",
    "消费者要求指定快递",
    "您好像还没有配置",
    "为避免插嘴",
    "机器人已暂停接待",
    "让机器人学会此回复",
    "责任澄清单待处理",
    "纠纷预警",
    "可能前往以下回复速度快的店铺",
    "退款成功通知",
    "机器人识别到",
    "订单已超承诺发货时间",
    "机器人点数少于",
    "为保障您的购物权益",
    "[待收货]",
    "疑似发错商品",
    "平台已帮您梳理售后",
    "人工跟进",
    "请及时跟进",
)


def is_system_notice(message_content: str) -> bool:
    """判断一条 inbox 消息内容是否为平台系统通知（无需回复）。"""
    text = str(message_content or "")
    try:
        data = json.loads(text)
    except Exception:
        data = None
    if isinstance(data, dict):
        if isinstance(data.get("type"), int) and data["type"] in SYSTEM_NOTICE_TYPES:
            return True
        inner = str(data.get("content") or "")
        if any(k in inner for k in SYSTEM_NOTICE_KEYWORDS):
            return True
        return False
    # 纯文本消息：按话术关键词判断（售后工单/平台提醒等）
    return any(k in text for k in SYSTEM_NOTICE_KEYWORDS)


class MessageInboxService:
    def dashboard_snapshot(self) -> dict:
        """返回首页展示所需的本地真实指标；无法确认的平台指标返回 None。"""
        from datetime import datetime, time
        from core.manual_review import pending_count

        day_start = datetime.combine(datetime.now().date(), time.min)
        try:
            registered_shop_ids = {
                str(item.get("shop_id"))
                for item in db_manager.get_shops_by_channel("pinduoduo")
                if item.get("shop_id")
            }
        except Exception as exc:
            raise RuntimeError("拼多多店铺注册表不可用") from exc
        inbox_scope = [
            MessageInbox.channel == "pinduoduo",
            MessageInbox.source != "cdp_dom",
            MessageInbox.shop_id.in_(registered_shop_ids),
        ]
        with db_manager.session_scope() as session:
            today_received = int(session.scalar(
                select(func.count(MessageInbox.id)).where(
                    *inbox_scope,
                    MessageInbox.received_at >= day_start,
                )
            ) or 0)
            pending = int(session.scalar(
                select(func.count(MessageInbox.id)).where(
                    *inbox_scope,
                    MessageInbox.status.in_(("RECEIVED", "PROCESSING", "RETRY"))
                )
            ) or 0)
            attempted = int(session.scalar(
                select(func.count(MessageInbox.id)).where(
                    *inbox_scope,
                    MessageInbox.reply_status.in_(("SENT_UNVERIFIED", "VERIFIED", "UNKNOWN_SEND_RESULT", "FAILED"))
                )
            ) or 0)
            successful = int(session.scalar(
                select(func.count(MessageInbox.id)).where(
                    *inbox_scope,
                    # A local/API acceptance is not platform delivery proof.
                    # Only reconciliation-confirmed replies count as successful.
                    MessageInbox.reply_status == "VERIFIED"
                )
            ) or 0)
        try:
            review_count = pending_count(strict=True)
        except Exception as exc:
            logger.warning(f"人工复核数量暂不可用: {exc}")
            review_count = None
        return {
            "today_received": today_received,
            "pending": pending,
            "ai_reply_rate": round(successful * 100 / attempted) if attempted else None,
            "high_risk": review_count,
            # 当前没有可靠的平台订单/满意度事实源，禁止用本地估算冒充平台数据。
            "order_inquiries": None,
            "satisfaction": None,
        }

    def health_snapshot(self, shop_id: Optional[str] = None) -> dict:
        """返回 Inbox 可观测状态，不执行任何发送动作。"""
        with db_manager.session_scope() as session:
            stmt = select(
                MessageInbox.status, MessageInbox.reply_status,
                MessageInbox.received_at, MessageInbox.processed_at,
                MessageInbox.message_timestamp, MessageInbox.source,
            )
            if shop_id:
                stmt = stmt.where(MessageInbox.shop_id == str(shop_id))
            rows = session.execute(stmt).all()
        snapshot = {
            "total": len(rows), "received": 0, "processing": 0,
            "replied": 0, "retry": 0, "failed": 0, "verified": 0,
            "unknown_send_result": 0,
            "sent_unverified": 0,
            "last_inbox_message_at": None,
            "last_processed_at": None,
            "last_reply_at": None,
            "recovered_message_count": 0,
        }
        reply_states = {"SENT_UNVERIFIED", "VERIFIED", "UNKNOWN_SEND_RESULT", "FAILED"}
        for row in rows:
            # Keep compatibility with lightweight mocked rows used by older
            # callers/tests which only supplied (status, reply_status).
            status = row[0] if len(row) > 0 else None
            reply_status = row[1] if len(row) > 1 else None
            received_at = row[2] if len(row) > 2 else None
            processed_at = row[3] if len(row) > 3 else None
            message_timestamp = row[4] if len(row) > 4 else None
            source = row[5] if len(row) > 5 else None
            key = str(status or "").lower()
            if key in snapshot:
                snapshot[key] += 1
            if reply_status == "UNKNOWN_SEND_RESULT":
                snapshot["unknown_send_result"] += 1
            if reply_status == "SENT_UNVERIFIED":
                snapshot["sent_unverified"] += 1
            inbox_at = received_at or message_timestamp
            if inbox_at and (snapshot["last_inbox_message_at"] is None or inbox_at > snapshot["last_inbox_message_at"]):
                snapshot["last_inbox_message_at"] = inbox_at
            if processed_at and (snapshot["last_processed_at"] is None or processed_at > snapshot["last_processed_at"]):
                snapshot["last_processed_at"] = processed_at
            if processed_at and str(reply_status or "").upper() in reply_states:
                if snapshot["last_reply_at"] is None or processed_at > snapshot["last_reply_at"]:
                    snapshot["last_reply_at"] = processed_at
            if str(source or "") == "reconcile_scan":
                snapshot["recovered_message_count"] += 1
        return snapshot

    def recover_stale_processing(self, timeout_seconds: int = 300) -> int:
        """安全标记崩溃遗留消息；发送结果未知时禁止盲目重发。"""
        from datetime import timedelta
        cutoff = datetime.now() - timedelta(seconds=max(30, int(timeout_seconds)))
        with db_manager.session_scope() as session:
            result = session.execute(
                update(MessageInbox)
                .where(MessageInbox.status == "PROCESSING",
                       MessageInbox.updated_at < cutoff)
                .values(status="FAILED", reply_status="UNKNOWN_SEND_RESULT",
                        retry_count=MessageInbox.retry_count + 1,
                        last_error="processing_timeout_recovered_reconciliation_required",
                        updated_at=datetime.now())
            )
            count = int(result.rowcount or 0)
            if count:
                logger.warning(
                    f"P0_INBOX_RECOVERED stale_processing={count} "
                    "status=FAILED reason=UNKNOWN_SEND_RESULT; 禁止自动重发"
                )
            return count

    def update_status(self, *, channel: str, shop_id: str, platform_message_id: str,
                      status: str, reply_status: Optional[str] = None,
                      reply_message_id: Optional[str] = None, last_error: Optional[str] = None):
        key = str(platform_message_id or "").strip()
        if not key:
            return False
        with db_manager.session_scope() as session:
            row = session.scalar(select(MessageInbox).where(
                MessageInbox.channel == channel,
                MessageInbox.shop_id == str(shop_id),
                MessageInbox.platform_message_id == key,
            ))
            if not row:
                return False
            row.status = status
            row.reply_status = reply_status or row.reply_status
            row.reply_message_id = reply_message_id or row.reply_message_id
            row.last_error = last_error
            # PROCESSING marks the start of work, not completion.  Keeping
            # processed_at empty here prevents health metrics from reporting
            # a message as processed before the handler has produced a result.
            if status in {"REPLIED", "VERIFIED", "FAILED", "RETRY", "SKIPPED"}:
                row.processed_at = datetime.now()
            logger.info(f"P0_INBOX_STATUS shop_id={shop_id} msg_id={key} status={status} reply_status={row.reply_status}")
            return True
    def upsert_inbound(self, *, channel: str, shop_id: str, buyer_id: str,
                       conversation_id: str = "", platform_message_id: str,
                       message_content: str, source: str = "websocket",
                       message_timestamp: Optional[datetime] = None):
        """按平台消息 ID 幂等写入，返回 (row, created)。"""
        key = str(platform_message_id or "").strip()
        if not key:
            raise ValueError("platform_message_id 不能为空，禁止仅用文本去重")
        with db_manager.session_scope() as session:
            row = session.scalar(select(MessageInbox).where(
                MessageInbox.channel == channel,
                MessageInbox.shop_id == str(shop_id),
                MessageInbox.platform_message_id == key,
            ))
            if row:
                return row, False
            row = MessageInbox(
                channel=channel, shop_id=str(shop_id), buyer_id=str(buyer_id or ""),
                conversation_id=str(conversation_id or ""), platform_message_id=key,
                message_timestamp=message_timestamp, message_content=str(message_content or ""),
                source=source,
                # 平台系统通知类消息（机器人暂停/工单提醒/纠纷预警等）不是买家聊天，
                # 直接 SKIPPED，不进待回复队列，也不会触发自动回复。
                status="SKIPPED" if is_system_notice(str(message_content or "")) else "RECEIVED",
            )
            # The select-then-insert pair is intentionally protected by the
            # database unique constraint as well: a live WebSocket and a
            # reconciliation scan can observe the same message concurrently.
            # Use a savepoint so a competing insert does not poison the outer
            # session transaction; the losing writer can then return the
            # already-persisted row as a normal duplicate.
            try:
                with session.begin_nested():
                    session.add(row)
                    session.flush()
            except IntegrityError:
                existing = session.scalar(select(MessageInbox).where(
                    MessageInbox.channel == channel,
                    MessageInbox.shop_id == str(shop_id),
                    MessageInbox.platform_message_id == key,
                ))
                if existing:
                    return existing, False
                # Preserve unexpected integrity errors (for example, a
                # migration/schema problem) instead of acknowledging a
                # message that was not actually written.
                raise
            logger.info(f"P0_INBOX_RECEIVED shop_id={shop_id} buyer_id={buyer_id} source={source} msg_id={key}")
            return row, True


message_inbox_service = MessageInboxService()
