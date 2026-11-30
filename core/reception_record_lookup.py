"""接待记录按源 ID 定位（B-37 对齐，core 侧只读查询）。

P-003 桥把原生链收发写入 chat_records（reception_ingest_v1 以
message_key 反查 chat_record_id），durable 账本持有发送终态。本模块
把三个数据源拼成事件级时间线：给 message_key 或 (platform, shop_id)，
返回买家消息、AI 回复与发送状态，供工作区/对账消费。

安全边界：全程只读；账本以 SQLite 只读 URI 打开（文件不存在返回
None，绝不顺手创建空库）；任何数据源缺失都降级返回已有部分，
不抛错打断消费方。
"""
from __future__ import annotations

import sqlite3
import time
from typing import Any, Dict, List

from utils.logger_loguru import get_logger

logger = get_logger("ReceptionRecordLookup")

_LEDGER_STATUSES = ("SENT", "SENT_UNVERIFIED", "CANCELLED")


def _default_session_factory():
    from database.db_manager import db_manager
    return db_manager.Session


def _chat_columns(session) -> set:
    from sqlalchemy import inspect as sa_inspect
    try:
        return {column["name"] for column in
                sa_inspect(session.get_bind()).get_columns("chat_records")}
    except Exception:
        return set()


def _ingest_ready(session) -> bool:
    """桥尚未运行过的库没有 reception_ingest_v1，按无映射降级。"""
    from sqlalchemy import inspect as sa_inspect
    try:
        names = sa_inspect(session.get_bind()).get_table_names()
        return "reception_ingest_v1" in names
    except Exception:
        return False


def _ledger_connect(ledger_path):
    """只读 URI 连接：文件不存在抛 OperationalError，绝不建空库。"""
    return sqlite3.connect(f"file:{ledger_path}?mode=ro", uri=True, timeout=2.0)


def _settlement_audit(ledger_path, keys) -> Dict[str, Dict[str, Any]]:
    """message_key -> TTL 结算审计（表缺失按无审计降级）。"""
    if not keys:
        return {}
    try:
        connection = _ledger_connect(ledger_path)
    except sqlite3.Error:
        return {}
    try:
        marks = ",".join("?" * len(keys))
        rows = connection.execute(
            f"SELECT message_key, settled_at, ttl_seconds FROM "
            f"reception_settlement_audit_v1 WHERE message_key IN ({marks})",
            tuple(keys)).fetchall()
        return {row[0]: {"settled_at": row[1], "ttl_seconds": row[2]}
                for row in rows}
    except sqlite3.Error:
        return {}
    finally:
        connection.close()


def _ledger_rows(ledger_path, keys) -> Dict[str, Dict[str, Any]]:
    """message_key -> {status, updated_at}；账本缺失/损坏时返回空。"""
    if not keys:
        return {}
    try:
        connection = _ledger_connect(ledger_path)
    except sqlite3.Error:
        return {}
    try:
        marks = ",".join("?" * len(keys))
        rows = connection.execute(
            f"SELECT message_key, status, updated_at FROM reception_messages "
            f"WHERE message_key IN ({marks})", tuple(keys)).fetchall()
        return {row[0]: {"status": row[1], "updated_at": row[2]} for row in rows}
    except sqlite3.Error as exc:
        logger.warning(f"账本读取失败（按无状态降级）: {type(exc).__name__}: {exc}")
        return {}
    finally:
        connection.close()


def pending_send_reviews(ledger_path=None, *, settle_ttl_seconds: float = 0.0
                         ) -> Dict[str, Any]:
    """待对账视图：不确定发送与门店守卫（只读，缺表降级为空）。

    返回 {"unverified": [...], "store_guards": [...]}：
    - unverified：账本中仍为 SENT_UNVERIFIED 的消息，附 owner/updated_at；
      给了 settle_ttl_seconds 时附 stale（是否已满龄可结算）。
    - store_guards：持久守卫行（store_key -> message_key/owner），对应
      被拦门店；注意无消息行的孤儿守卫会拦全店（语义见 durable 账本）。
    """
    if ledger_path is None:
        from core.reception_auto_reply import DEFAULT_LEDGER_PATH
        ledger_path = DEFAULT_LEDGER_PATH
    empty: Dict[str, Any] = {"unverified": [], "store_guards": []}
    try:
        connection = _ledger_connect(ledger_path)
    except sqlite3.Error as exc:
        logger.warning(f"账本不可读（按空对账降级）: {type(exc).__name__}: {exc}")
        return empty
    try:
        tables = {row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        if "reception_messages" not in tables:
            return empty
        unverified = []
        now = time.time()
        for message_key, owner, updated_at in connection.execute(
                "SELECT m.message_key, o.owner, m.updated_at FROM reception_messages m "
                "LEFT JOIN reception_message_owners_v1 o ON o.message_key=m.message_key "
                "WHERE m.status='SENT_UNVERIFIED'").fetchall():
            entry: Dict[str, Any] = {
                "message_key": message_key, "owner": owner or "",
                "updated_at": updated_at,
            }
            if settle_ttl_seconds > 0:
                entry["stale"] = (now - (updated_at or 0)) >= settle_ttl_seconds
            unverified.append(entry)
        guards = []
        if "reception_store_unverified_v1" in tables:
            guard_table = ("reception_unverified_guards_v1" if "reception_pdd_delivery_holds_v1" in tables
                           else "reception_store_unverified_v1")
            for store_key, message_key, owner in connection.execute(
                    "SELECT store_key, message_key, owner "
                    f"FROM {guard_table}").fetchall():
                guards.append({"store_key": store_key, "message_key": message_key,
                               "owner": owner or ""})
        return {"unverified": unverified, "store_guards": guards}
    except sqlite3.Error as exc:
        logger.warning(f"待对账读取失败（按空对账降级）: {type(exc).__name__}: {exc}")
        return empty
    finally:
        connection.close()


def record_timeline(session_factory=None, *, ledger_path=None,
                    message_key: str) -> Dict[str, Any] | None:
    """按 message_key 返回一条发送的事件级时间线；查无记录返回 None。"""
    if not isinstance(message_key, str) or not message_key.strip():
        return None
    session_factory = session_factory or _default_session_factory
    if ledger_path is None:
        from core.reception_auto_reply import DEFAULT_LEDGER_PATH
        ledger_path = DEFAULT_LEDGER_PATH
    try:
        with session_factory() as session:
            ingest_rows: List = []
            if _ingest_ready(session):
                from sqlalchemy import text
                ingest_rows = session.execute(
                    text("SELECT role, chat_record_id, created_at FROM reception_ingest_v1 "
                         "WHERE message_key=:key "
                         "ORDER BY created_at ASC, chat_record_id ASC"),
                    {"key": message_key}).fetchall()
            columns = _chat_columns(session)
            fields = [name for name in ("id", "shop_key", "shop_name", "customer_uid",
                                        "role", "content", "created_at") if name in columns]
            if not fields:
                return None
            from sqlalchemy import text
            placeholders = ",".join(f":id{n}" for n in range(len(ingest_rows)))
            params = {f"id{n}": row[1] for n, row in enumerate(ingest_rows) if row[1] is not None}
            params["key"] = message_key
            records = session.execute(
                text(f"SELECT {', '.join(fields)} FROM chat_records WHERE id IN ({placeholders})"),
                params).fetchall() if params else []
    except Exception as exc:
        logger.warning(f"记录时间线读取失败: {type(exc).__name__}: {exc}")
        return None
    by_id = {row[0]: row for row in records}
    events: List[Dict[str, Any]] = []
    for role, chat_record_id, created_at in ingest_rows:
        row = by_id.get(chat_record_id)
        if row is None:
            continue
        record = dict(zip(fields, row))
        events.append({
            "role": role or record.get("role"),
            "chat_record_id": record.get("id"),
            "shop_key": record.get("shop_key") or "",
            "shop_name": record.get("shop_name") or "",
            "customer_uid": record.get("customer_uid") or "",
            "content": record.get("content") or "",
            "recorded_at": str(record.get("created_at") or ""),
            "ingest_at": str(created_at or ""),
        })
    if not events:
        return None
    ledger = _ledger_rows(ledger_path, [message_key])
    status = ledger.get(message_key, {}).get("status")
    settlement = None
    if status == "CANCELLED":
        audit = _settlement_audit(ledger_path, [message_key]).get(message_key)
        if audit:
            settlement = {"kind": "ttl_auto",
                          "settled_at": audit["settled_at"],
                          "ttl_seconds": audit["ttl_seconds"]}
    return {"message_key": message_key, "events": events,
            "send_status": status,
            "send_status_at": ledger.get(message_key, {}).get("updated_at"),
            "settlement": settlement}


def shop_events(session_factory=None, *, ledger_path=None, platform: str = "",
                shop_id: str, limit: int = 50) -> List[Dict[str, Any]]:
    """某店最近的买家消息与回复，附 message_key 与发送状态。

    platform 传空时不过滤平台（旧数据 platform 为空串仍可见）。
    """
    if not isinstance(shop_id, str) or not shop_id.strip() or not limit > 0:
        return []
    session_factory = session_factory or _default_session_factory
    if ledger_path is None:
        from core.reception_auto_reply import DEFAULT_LEDGER_PATH
        ledger_path = DEFAULT_LEDGER_PATH
    try:
        with session_factory() as session:
            columns = _chat_columns(session)
            if not columns:
                return []
            from sqlalchemy import text
            has_platform = "platform" in columns
            fields = [name for name in ("id", "shop_key", "shop_name", "customer_uid",
                                        "role", "content", "created_at") if name in columns]
            where = "shop_key = :shop"
            params: Dict[str, Any] = {"shop": shop_id, "limit": int(limit)}
            if has_platform and platform:
                where += " AND (platform = :platform OR platform = '')"
                params["platform"] = platform
            rows = session.execute(
                text(f"SELECT {', '.join(fields)} FROM chat_records WHERE {where} "
                     f"ORDER BY created_at DESC, id DESC LIMIT :limit"), params).fetchall()
            ids = [row[0] for row in rows]
            keys_by_record: Dict[int, Dict[str, str]] = {}
            if ids and _ingest_ready(session):
                placeholders = ",".join(f":id{n}" for n in range(len(ids)))
                id_params = {f"id{n}": value for n, value in enumerate(ids)}
                ingest_rows = session.execute(
                    text(f"SELECT message_key, role, chat_record_id FROM reception_ingest_v1 "
                         f"WHERE chat_record_id IN ({placeholders})"), id_params).fetchall()
                for message_key, role, chat_record_id in ingest_rows:
                    keys_by_record[chat_record_id] = {"message_key": message_key, "role": role}
    except Exception as exc:
        logger.warning(f"店铺事件读取失败: {type(exc).__name__}: {exc}")
        return []
    events: List[Dict[str, Any]] = []
    for row in rows:
        record = dict(zip(fields, row))
        mapping = keys_by_record.get(record.get("id"), {})
        events.append({
            "chat_record_id": record.get("id"),
            "message_key": mapping.get("message_key", ""),
            "shop_key": record.get("shop_key") or "",
            "role": record.get("role") or "",
            "content": record.get("content") or "",
            "shop_name": record.get("shop_name") or "",
            "customer_uid": record.get("customer_uid") or "",
            "platform": (record.get("platform") or "") if has_platform else "",
            "recorded_at": str(record.get("created_at") or ""),
            "send_status": None,
        })
    keys = [event["message_key"] for event in events if event["message_key"]]
    ledger = _ledger_rows(ledger_path, keys)
    for event in events:
        state = ledger.get(event["message_key"])
        if state:
            event["send_status"] = state["status"]
    return events
