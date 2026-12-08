"""原生接待链统一入库桥（P-003 对齐）。

原生接待链此前只写 runtime/reception_auto_reply.sqlite3 三列账本，
聊天学习与 AI 辅助记录继续读旧的 chat_records——新链收发在旧视图里
不可见，学习闭环断开。本桥把两类事件补写进 chat_records：

- 新买家消息（incoming、正式文本）→ role=customer；
- 平台确认送达的 AI 回复（confirmed SENT）→ role=assistant。

幂等：``reception_ingest_v1(message_key, role)`` 主键表保证同一条
源消息/同一条回复只写一次，重复 observe 不产生重复行。

安全边界：桥默认**禁用**（session_factory 为 None 时全部为空操作），
由应用装配显式注入；任何异常都吞掉并返回 False，绝不把接待主链
拖垮——与安抚/配额等旁路同一原则。
"""
from __future__ import annotations

from typing import Any, Mapping, Optional

from utils.logger_loguru import get_logger

logger = get_logger("ReceptionChatRecordBridge")

_INGEST_TABLE_SQL = """
CREATE TABLE IF NOT EXISTS reception_ingest_v1 (
    message_key    TEXT NOT NULL,
    role           TEXT NOT NULL,
    platform       TEXT NOT NULL DEFAULT '',
    chat_record_id INTEGER,
    created_at     TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (message_key, role)
)
"""

# B-32 可追溯性迁移（幂等）：旧库的 chat_records 与 reception_ingest_v1
# 可能没有 platform 列。PRAGMA 检查很便宜，按连接重复执行即可——不要用
# 进程级标志：测试/多库场景下第一个现代库会把标志置位，让后续旧库
# 迁移被整体跳过（跨测试污染实锤）。
def _ensure_platform_columns(connection) -> None:
    for table in ("chat_records", "reception_ingest_v1"):
        columns = {row[1] for row in connection.exec_driver_sql(
            f"PRAGMA table_info({table})").fetchall()}
        if columns and "platform" not in columns:
            connection.exec_driver_sql(
                f"ALTER TABLE {table} ADD COLUMN platform VARCHAR(20) NOT NULL DEFAULT ''")


class ReceptionChatRecordBridge:
    """把原生链收发事件幂等写入 chat_records（默认禁用，注入后启用）。"""

    def __init__(self, session_factory=None, enabled_platforms=("pinduoduo", "douyin")):
        self.session_factory = session_factory
        self.enabled_platforms = tuple(enabled_platforms)
        from core.reception_followup import ReceptionFollowups
        self.followups = ReceptionFollowups(session_factory)

    # ---------- 入口 ----------

    def record_buyer_message(self, snapshot, message_key: str = "") -> bool:
        if self.session_factory is None or snapshot is None:
            return False
        if getattr(snapshot, "direction", "") != "incoming":
            return False
        platform = getattr(snapshot, "platform", "")
        if platform not in self.enabled_platforms:
            return False
        if getattr(snapshot, "source_kind", "text") != "text":
            return False
        content = (getattr(snapshot, "source_text", "") or "").strip()
        if not content:
            return False
        return self._record(
            message_key=message_key or _message_key_of(snapshot, "customer"), role="customer",
            shop_key=getattr(snapshot, "shop_id", ""),
            shop_name=getattr(snapshot, "shop_name", "") or "",
            customer_uid=getattr(snapshot, "customer_uid", "") or "",
            content=content, platform=platform)

    def record_reply(self, snapshot, text: str, message_key: str = "") -> bool:
        if self.session_factory is None or snapshot is None:
            return False
        platform = getattr(snapshot, "platform", "")
        if platform not in self.enabled_platforms:
            return False
        content = (text or "").strip()
        if not content:
            return False
        return self._record(message_key=message_key or _message_key_of(snapshot, "assistant"),
                            role="assistant",
                            shop_key=getattr(snapshot, "shop_id", ""),
                            shop_name=getattr(snapshot, "shop_name", "") or "",
                            customer_uid=getattr(snapshot, "customer_uid", "") or "",
                            content=content, platform=platform)

    def record_fallback_reply(self, snapshot, text, message_key):
        # Keep the delivered draft in history, outside the automatic training set.
        return self._record(message_key=message_key, role="assistant", shop_key=snapshot.shop_id,
            shop_name=snapshot.shop_name, customer_uid=snapshot.customer_uid, content=text,
            platform=snapshot.platform, exclude_from_learning=True)

    def record_sent_id(self, message_key: str, outgoing_message_id: str,
                       platform: str = "") -> bool:
        """AI 回复平台确认送达时，占位 (outgoing_id, 'assistant_out')。

        人工采集判别器：扫描到的客服尾消息若 serverId 已在此占位，说明是
        本系统发的（record_reply 的幂等键基于买家消息 ID，不含 AI 回复自身
        的 serverId，单靠 assistant 占位区分不了人工/AI）。
        """
        if self.session_factory is None:
            return False
        key = (outgoing_message_id or "").strip()
        if not (message_key and key):
            return False
        try:
            with self.session_factory() as session:
                connection = session.connection()
                connection.exec_driver_sql(_INGEST_TABLE_SQL)
                connection.exec_driver_sql(
                    "INSERT OR IGNORE INTO reception_ingest_v1 "
                    "(message_key, role, platform) VALUES (?, 'assistant_out', ?)",
                    (key, platform or ""))
                connection.exec_driver_sql("INSERT OR IGNORE INTO reception_ingest_v1 (message_key, role, platform) VALUES (?, 'native_ai_out', ?)",
                                           (key, platform or ""))
                session.commit()
            return True
        except Exception as exc:
            logger.warning(f"AI 发送占位跳过（{type(exc).__name__}）: {exc}")
            return False

    def record_assistant_message(self, *, shop_key: str, shop_name: str = "",
                                 customer_uid: str = "", content: str,
                                 server_id: str, platform: str = "") -> bool:
        """人工客服在平台页面直接发出的回复采集入库（role=assistant）。

        判别：serverId 已有 'assistant_out' 占位 = 本系统 AI 发的，跳过；
        否则视为人工回复，幂等键 (serverId, 'assistant') 保证重复扫描不
        重复入库。入 chat_records 后由既有自动学习管线（is_learned=False
        → chat_learning）自然消费——人工回复进入学习闭环。
        """
        if self.session_factory is None:
            return False
        server = (server_id or "").strip()
        content = (content or "").strip()
        if not (server and content and shop_key):
            return False
        try:
            from database.models import Base, ChatRecord
            with self.session_factory() as session:
                connection = session.connection()
                Base.metadata.create_all(bind=connection)
                connection.exec_driver_sql(_INGEST_TABLE_SQL)
                _ensure_platform_columns(connection)
                session.flush()
                from core.reception_followup import reserved_staff_capture
                if reserved_staff_capture(connection, platform, shop_key, customer_uid, server, content):
                    return False
                # AI 发送占位在前：占位已存在说明是本系统发的，跳过。
                connection.exec_driver_sql(
                    "INSERT OR IGNORE INTO reception_ingest_v1 "
                    "(message_key, role, platform) VALUES (?, 'assistant_out', ?)",
                    (server, platform or ""))
                session.flush()
                marked_ai = connection.exec_driver_sql(
                    "SELECT changes()").fetchone()[0] == 0
                if marked_ai:
                    session.rollback()
                    return False
                try:
                    connection.exec_driver_sql(
                        "INSERT INTO reception_ingest_v1 "
                        "(message_key, role, platform) VALUES (?, 'assistant', ?)",
                        (server, platform or ""))
                    session.flush()
                except Exception:
                    session.rollback()
                    return False
                record = ChatRecord(
                    shop_key=str(shop_key),
                    shop_name=shop_name or None,
                    customer_uid=str(customer_uid) if customer_uid else None,
                    role="assistant",
                    content=content,
                    platform=platform,
                    is_learned=False,
                )
                session.add(record)
                session.flush()
                connection.exec_driver_sql(
                    "UPDATE reception_ingest_v1 SET chat_record_id=? WHERE message_key=? AND role='assistant' AND platform=?",
                    (record.id, server, platform or ""))
                session.commit()
            return True
        except Exception as exc:
            logger.warning(f"人工回复采集跳过（{type(exc).__name__}）: {exc}")
            return False

    # ---------- 实现 ----------

    def _record(self, *, message_key: str, role: str, shop_key: str,
                shop_name: str, customer_uid: str, content: str,
                platform: str = "", exclude_from_learning: bool = False) -> bool:
        if not (message_key and shop_key and content):
            return False
        try:
            return self._record_locked(message_key=message_key, role=role, shop_key=shop_key,
                                       shop_name=shop_name, customer_uid=customer_uid,
                                       content=content, platform=platform, exclude_from_learning=exclude_from_learning)
        except Exception as exc:
            logger.warning(f"统一入库跳过（{type(exc).__name__}）: {exc}")
            return False

    def _record_locked(self, *, message_key: str, role: str, shop_key: str,
                       shop_name: str, customer_uid: str, content: str,
                       platform: str = "", exclude_from_learning: bool = False) -> bool:
        from database.models import Base, ChatRecord

        with self.session_factory() as session:
            connection = session.connection()
            # 空库也能落库：模型表与幂等表都缺就建（create_all 幂等）。
            Base.metadata.create_all(bind=connection)
            connection.exec_driver_sql(_INGEST_TABLE_SQL)
            _ensure_platform_columns(connection)
            session.flush()
            # 幂等键先占位：并发/重复 observe 时第二个写入者直接返回。
            try:
                connection.exec_driver_sql(
                    "INSERT INTO reception_ingest_v1 (message_key, role, platform) VALUES (?, ?, ?)",
                    (message_key, role, platform))
                session.flush()
            except Exception:
                session.rollback()
                return False
            record = ChatRecord(
                shop_key=str(shop_key),
                shop_name=shop_name or None,
                customer_uid=str(customer_uid) if customer_uid else None,
                role=role,
                content=content,
                platform=platform,
                is_learned=exclude_from_learning,
            )
            session.add(record)
            session.flush()
            record_id = getattr(record, "id", None)
            if record_id is not None:
                connection.exec_driver_sql(
                    "UPDATE reception_ingest_v1 SET chat_record_id=? "
                    "WHERE message_key=? AND role=?",
                    (record_id, message_key, role))
            session.commit()
        return True


def _message_key_of(snapshot, suffix: str) -> str:
    raw = getattr(snapshot, "message_key", "") or getattr(snapshot, "message_id", "")
    return f"{raw}:{suffix}" if raw else ""


def default_bridge():
    """应用装配入口：用全局 db_manager 构建桥；失败返回 None（保持禁用）。"""
    try:
        from database.db_manager import db_manager
        return ReceptionChatRecordBridge(session_factory=db_manager.Session)
    except Exception as exc:
        logger.warning(f"统一入库桥不可用（保持禁用）: {type(exc).__name__}: {exc}")
        return None
