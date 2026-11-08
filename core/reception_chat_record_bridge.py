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

# B-32 可追溯性迁移（幂等，每进程只跑一次）：旧库的 chat_records 与
# reception_ingest_v1 可能没有 platform 列。
_MIGRATION_DONE = False


def _ensure_platform_columns(connection) -> None:
    global _MIGRATION_DONE
    if _MIGRATION_DONE:
        return
    for table in ("chat_records", "reception_ingest_v1"):
        columns = {row[1] for row in connection.exec_driver_sql(
            f"PRAGMA table_info({table})").fetchall()}
        if columns and "platform" not in columns:
            connection.exec_driver_sql(
                f"ALTER TABLE {table} ADD COLUMN platform VARCHAR(20) NOT NULL DEFAULT ''")
    _MIGRATION_DONE = True


class ReceptionChatRecordBridge:
    """把原生链收发事件幂等写入 chat_records（默认禁用，注入后启用）。"""

    def __init__(self, session_factory=None, enabled_platforms=("pinduoduo", "douyin")):
        self.session_factory = session_factory
        self.enabled_platforms = tuple(enabled_platforms)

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

    # ---------- 实现 ----------

    def _record(self, *, message_key: str, role: str, shop_key: str,
                shop_name: str, customer_uid: str, content: str,
                platform: str = "") -> bool:
        if not (message_key and shop_key and content):
            return False
        try:
            return self._record_locked(message_key=message_key, role=role, shop_key=shop_key,
                                       shop_name=shop_name, customer_uid=customer_uid,
                                       content=content, platform=platform)
        except Exception as exc:
            logger.warning(f"统一入库跳过（{type(exc).__name__}）: {exc}")
            return False

    def _record_locked(self, *, message_key: str, role: str, shop_key: str,
                       shop_name: str, customer_uid: str, content: str,
                       platform: str = "") -> bool:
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
                is_learned=False,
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
