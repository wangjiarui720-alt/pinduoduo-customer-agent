"""物流工单模块 P1 核心（docs/logistics_ticket_design.md）。

范围（本轮落地）：
- 意图识别 detect_ticket_intent：催派送 / 拦截退回 / 修改地址 三类，
  关键词 + 订单状态双判（已发货才可能催派/拦截；未发货不存在改地址以外的
  工单），避免"催发货"被误判成"催派送"。
- 工单存储 LogisticsTicketStore：runtime/logistics_tickets.sqlite3，
  状态机 pending → submitted → replied → done / cancelled，status_history
  记录每次流转；同订单同类型 24 小时内去重。

尚未落地（需业务输入，不擅自实现）：
- 微信/QQ 群窗口定位跳转（P2，uiautomation）；
- 群配置（群名清单、快递公司匹配）；
- 建单后的买家侧回复文案策略。
"""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

from utils.logger_loguru import get_logger

logger = get_logger("LogisticsTickets")

PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DB_PATH = PROJECT_ROOT / "runtime" / "logistics_tickets.sqlite3"

TICKET_TYPES = ("urge_dispatch", "intercept", "change_address")
TYPE_LABELS = {"urge_dispatch": "催派送", "intercept": "拦截退回", "change_address": "修改地址"}
STATUSES = ("pending", "submitted", "replied", "done", "cancelled")
DEDUP_WINDOW_SECONDS = 24 * 3600

# 触发词：边界明确的口语形态。"催发货/什么时候发货"是售前/履约问题，不是工单。
_INTENT_RULES = {
    "urge_dispatch": ("催派", "催派送", "怎么还没派送", "还没派", "什么时候派送", "派送怎么"),
    "intercept": ("拦截", "退回", "召回快递", "别送了", "不要了退回"),
    "change_address": ("改地址", "换个地址", "修改地址", "地址写错了", "送错地址", "换个收货地址"),
}

# 已发货状态才成立的类型；未发货订单只可能改地址。
_SHIPPED_ONLY = {"urge_dispatch", "intercept"}


def detect_ticket_intent(text: str, *, shipped: Optional[bool] = None) -> Optional[Dict[str, Any]]:
    """识别物流工单意图；无命中返回 None。

    shipped=None 表示订单状态未知：此时只按关键词给候选，由调用方
    （建单旁路）决定是否升级；shipped 明确为 False 时，催派/拦截不成立。
    """
    content = (text or "").strip()
    if not content:
        return None
    # 明确的履约咨询不建单：催发货≠催派送。
    if re.search(r"什么时候发货|几天发货|多久发货|发货了吗|发货了没", content):
        return None
    for ticket_type, keywords in _INTENT_RULES.items():
        for keyword in keywords:
            if keyword in content:
                if shipped is False and ticket_type in _SHIPPED_ONLY:
                    return None
                return {"type": ticket_type, "keyword": keyword,
                        "label": TYPE_LABELS[ticket_type]}
    return None


class LogisticsTicketStore:
    """物流工单持久化存储（SQLite，线程安全）。"""

    def __init__(self, path: Path | str = DEFAULT_DB_PATH):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.path), timeout=10)
        conn.row_factory = sqlite3.Row
        return conn

    def _ensure_schema(self) -> None:
        with self._lock:
            with closing(self._connect()) as db, db:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS logistics_tickets (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        platform TEXT NOT NULL,
                        shop_id TEXT NOT NULL,
                        session_id TEXT NOT NULL DEFAULT '',
                        customer_uid TEXT NOT NULL DEFAULT '',
                        order_id TEXT NOT NULL DEFAULT '',
                        ticket_type TEXT NOT NULL,
                        status TEXT NOT NULL DEFAULT 'pending',
                        reason_text TEXT NOT NULL DEFAULT '',
                        remark TEXT NOT NULL DEFAULT '',
                        created_at REAL NOT NULL,
                        updated_at REAL NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS logistics_ticket_history (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ticket_id INTEGER NOT NULL,
                        from_status TEXT NOT NULL,
                        to_status TEXT NOT NULL,
                        note TEXT NOT NULL DEFAULT '',
                        created_at REAL NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS idx_tickets_order
                        ON logistics_tickets(platform, order_id, ticket_type);
                """)
                # P2 字段迁移（幂等）：快递公司/单号/目标群/附加载荷。
                existing = {row["name"] for row in db.execute(
                    "PRAGMA table_info(logistics_tickets)").fetchall()}
                for column, ddl in (
                    ("express_company", "ALTER TABLE logistics_tickets ADD COLUMN express_company TEXT NOT NULL DEFAULT ''"),
                    ("tracking_no", "ALTER TABLE logistics_tickets ADD COLUMN tracking_no TEXT NOT NULL DEFAULT ''"),
                    ("target_group", "ALTER TABLE logistics_tickets ADD COLUMN target_group TEXT NOT NULL DEFAULT ''"),
                    ("payload", "ALTER TABLE logistics_tickets ADD COLUMN payload TEXT NOT NULL DEFAULT ''"),
                ):
                    if column not in existing:
                        db.execute(ddl)

    # ---------- 建单 ----------

    def create_ticket(self, *, platform: str, shop_id: str, ticket_type: str,
                      order_id: str = "", session_id: str = "", customer_uid: str = "",
                      reason_text: str = "", now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """建单；同订单同类型在去重窗口内已存在时返回 None（防重复建单）。"""
        if ticket_type not in TICKET_TYPES:
            raise ValueError(f"unknown_ticket_type: {ticket_type}")
        if platform not in {"pinduoduo", "douyin"}:
            raise ValueError(f"unknown_platform: {platform}")
        timestamp = time.time() if now is None else float(now)
        with self._lock:
            with closing(self._connect()) as db, db:
                recent = db.execute(
                    """SELECT id FROM logistics_tickets
                       WHERE platform=? AND shop_id=? AND order_id=? AND ticket_type=?
                         AND created_at >= ? AND status NOT IN ('done','cancelled')
                       ORDER BY id DESC LIMIT 1""",
                    (platform, str(shop_id), str(order_id), ticket_type,
                     timestamp - DEDUP_WINDOW_SECONDS)).fetchone()
                if recent is not None:
                    return None
                cursor = db.execute(
                    """INSERT INTO logistics_tickets
                       (platform, shop_id, session_id, customer_uid, order_id,
                        ticket_type, status, reason_text, created_at, updated_at)
                       VALUES (?,?,?,?,?,?,?,?,?,?)""",
                    (platform, str(shop_id), session_id or "", customer_uid or "",
                     str(order_id), ticket_type, "pending", reason_text or "",
                     timestamp, timestamp))
                ticket_id = cursor.lastrowid
                db.execute(
                    """INSERT INTO logistics_ticket_history
                       (ticket_id, from_status, to_status, note, created_at)
                       VALUES (?,?,?,?,?)""",
                    (ticket_id, "", "pending", "created", timestamp))
            return self.get_ticket(ticket_id)

    # ---------- 查询 / 流转 ----------

    def get_ticket(self, ticket_id: int) -> Optional[Dict[str, Any]]:
        with self._lock:
            with closing(self._connect()) as db:
                row = db.execute("SELECT * FROM logistics_tickets WHERE id=?",
                                 (int(ticket_id),)).fetchone()
            return dict(row) if row is not None else None

    def list_tickets(self, *, platform: str = "", shop_id: str = "",
                     status: str = "", limit: int = 100) -> List[Dict[str, Any]]:
        query = "SELECT * FROM logistics_tickets WHERE 1=1"
        params: List[Any] = []
        if platform:
            query += " AND platform=?"
            params.append(platform)
        if shop_id:
            query += " AND shop_id=?"
            params.append(str(shop_id))
        if status:
            if status not in STATUSES:
                raise ValueError(f"unknown_status: {status}")
            query += " AND status=?"
            params.append(status)
        query += " ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with self._lock:
            with closing(self._connect()) as db:
                rows = db.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def update_status(self, ticket_id: int, to_status: str, *, note: str = "",
                      now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        if to_status not in STATUSES:
            raise ValueError(f"unknown_status: {to_status}")
        timestamp = time.time() if now is None else float(now)
        with self._lock:
            with closing(self._connect()) as db, db:
                row = db.execute("SELECT status FROM logistics_tickets WHERE id=?",
                                 (int(ticket_id),)).fetchone()
                if row is None:
                    return None
                db.execute(
                    "UPDATE logistics_tickets SET status=?, updated_at=? WHERE id=?",
                    (to_status, timestamp, int(ticket_id)))
                db.execute(
                    """INSERT INTO logistics_ticket_history
                       (ticket_id, from_status, to_status, note, created_at)
                       VALUES (?,?,?,?,?)""",
                    (int(ticket_id), row["status"], to_status, note or "", timestamp))
        return self.get_ticket(ticket_id)

    def history(self, ticket_id: int) -> List[Dict[str, Any]]:
        with self._lock:
            with closing(self._connect()) as db:
                rows = db.execute(
                    """SELECT * FROM logistics_ticket_history WHERE ticket_id=?
                       ORDER BY id ASC""", (int(ticket_id),)).fetchall()
        return [dict(row) for row in rows]

    # ---------- P2：派单信息 / 目标群 ----------

    def set_logistics_info(self, ticket_id: int, *, express_company: str = "",
                           tracking_no: str = "", payload: str = "") -> Optional[Dict[str, Any]]:
        """补充快递公司与单号（订单链路可自动推断，也可人工补）。"""
        with self._lock:
            with closing(self._connect()) as db, db:
                cursor = db.execute(
                    """UPDATE logistics_tickets
                       SET express_company=?, tracking_no=?, payload=?, updated_at=?
                       WHERE id=?""",
                    (express_company or "", tracking_no or "", payload or "",
                     time.time(), int(ticket_id)))
                if cursor.rowcount == 0:
                    return None
        return self.get_ticket(ticket_id)

    def assign_group(self, ticket_id: int, target_group: str) -> Optional[Dict[str, Any]]:
        """绑定目标群（"wechat:中通售后群" 形式）；空串=清除绑定回人工选择。"""
        with self._lock:
            with closing(self._connect()) as db, db:
                cursor = db.execute(
                    "UPDATE logistics_tickets SET target_group=?, updated_at=? WHERE id=?",
                    (str(target_group or ""), time.time(), int(ticket_id)))
                if cursor.rowcount == 0:
                    return None
        return self.get_ticket(ticket_id)

    # ---------- P3：时效统计 ----------

    def stats(self, *, days: int = 7, now: Optional[float] = None) -> Dict[str, Any]:
        """近 N 天工单统计：按类型计数 + 待处理时效 + 建单→发群耗时。"""
        timestamp = time.time() if now is None else float(now)
        since = timestamp - days * 86400
        with self._lock:
            with closing(self._connect()) as db:
                by_type = {row["ticket_type"]: int(row["n"]) for row in db.execute(
                    """SELECT ticket_type, COUNT(*) AS n FROM logistics_tickets
                       WHERE created_at >= ? GROUP BY ticket_type""",
                    (since,)).fetchall()}
                pending_rows = db.execute(
                    """SELECT created_at, updated_at FROM logistics_tickets
                       WHERE status='pending' AND created_at >= ?""",
                    (since,)).fetchall()
                submitted_durations = [row[0] for row in db.execute(
                    """SELECT (h.created_at - t.created_at) / 3600.0
                       FROM logistics_tickets t
                       JOIN logistics_ticket_history h ON h.ticket_id = t.id
                       WHERE t.created_at >= ? AND h.to_status='submitted'
                         AND h.created_at >= t.created_at""",
                    (since,)).fetchall()]
        pending_ages = [(timestamp - row["created_at"]) / 3600.0 for row in pending_rows]
        return {
            "days": days,
            "by_type": by_type,
            "total": sum(by_type.values()),
            "pending_count": len(pending_rows),
            "pending_oldest_hours": round(max(pending_ages), 2) if pending_ages else 0.0,
            "pending_avg_hours": round(sum(pending_ages) / len(pending_ages), 2) if pending_ages else 0.0,
            "avg_hours_to_submitted": round(sum(submitted_durations) / len(submitted_durations), 2)
            if submitted_durations else None,
        }


_DEFAULT_STORE: Optional[LogisticsTicketStore] = None
_DEFAULT_STORE_LOCK = threading.Lock()


def logistics_tickets_active() -> bool:
    """旁路开关：unittest 进程默认不写真实工单库，避免测试污染；

    VUTIDE_LOGISTICS_TICKETS=1 强制开启（接线测试用），=0 强制关闭。
    """
    import os
    import sys
    setting = os.environ.get("VUTIDE_LOGISTICS_TICKETS")
    if setting == "0":
        return False
    if setting == "1":
        return True
    return "unittest" not in sys.modules


def ticket_store() -> LogisticsTicketStore:
    """进程内共享工单存储（避免每条消息重复建表检查）。"""
    global _DEFAULT_STORE
    with _DEFAULT_STORE_LOCK:
        if _DEFAULT_STORE is None:
            _DEFAULT_STORE = LogisticsTicketStore()
        return _DEFAULT_STORE


def create_ticket_from_text(text: str, *, platform: str, shop_id: str,
                            session_id: str = "", customer_uid: str = "",
                            reason_limit: int = 200,
                            store: Optional[LogisticsTicketStore] = None,
                            now: Optional[float] = None) -> Optional[Dict[str, Any]]:
    """消息文本 → 意图识别 → 建单（双平台共用旁路入口）。

    返回新建工单 dict；无意图或去重命中返回 None。异常向上抛由调用方
    包 try/except——旁路不允许拖垮消息主链。
    """
    intent = detect_ticket_intent(text)
    if intent is None:
        return None
    store = store if store is not None else ticket_store()
    return store.create_ticket(
        platform=platform, shop_id=str(shop_id), ticket_type=intent["type"],
        session_id=session_id or "", customer_uid=customer_uid or "",
        reason_text=(text or "").strip()[:max(1, reason_limit)], now=now)
