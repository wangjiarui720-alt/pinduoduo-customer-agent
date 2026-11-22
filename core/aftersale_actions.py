# -*- coding: utf-8 -*-
"""售后动作核心（B-36）：退款决策 + 改地址工单。

用户已定边界（2026-11-08）：
1. 同意退款：仅小额（≤4 元）可自动；超过阈值自动生成驳回草稿，
   生成不了再转人工；
2. 小额赔付：沿用 core/reception_compensation.py（单笔 10 元、
   每日 100 元、3/5/10 元阶梯——与本边界完全一致，无需改动）；
3. 改地址：不自动操作平台，只生成「单号-原地址-新地址」工单，
   运营每天复制给快递处理，处理完点"已处理"。

验收红线（矩阵）：每条动作声明有执行证明；无证明不承诺已完成。
因此退款决策只产出"决定 + 买家草稿"（草稿措辞不承诺已完成），
实际执行工具（平台 API/DOM 写入）另行验收后接入。
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from utils.logger_loguru import get_logger

logger = get_logger("AftersaleActions")

DEFAULT_TICKET_PATH = Path(__file__).resolve().parents[1] / "runtime" / \
    "aftersale_tickets.sqlite3"


def _auto_refund_max_cents() -> int:
    """自动同意退款的单笔上限（分），默认 4 元；0/负数关闭自动同意。"""
    try:
        value = int(float(os.environ.get("PDD_AUTO_REFUND_MAX_YUAN", "4") or 0) * 100)
    except ValueError:
        return 400
    return value if value > 0 else 400


def decide_refund(refund_amount_cents=None, *,
                  max_auto_cents: Optional[int] = None) -> Dict[str, Any]:
    """按金额给出退款处置决定。

    - 金额缺失/非法 → human（转人工，不猜测）；
    - ≤ 上限（默认 4 元）→ auto_approve，附"办理中"措辞草稿
      （无执行证明前绝不承诺"已退款"）；
    - > 上限 → auto_reject，附驳回草稿（执行工具接入前同样只是建议，
      由运营/执行器复核后提交）。

    返回 {decision, cap_cents, amount_cents, draft, reason}。
    """
    cap = _auto_refund_max_cents() if max_auto_cents is None else max(0, int(max_auto_cents))
    try:
        amount = int(refund_amount_cents) if refund_amount_cents is not None else None
    except (TypeError, ValueError):
        amount = None
    if amount is None or amount <= 0:
        return {"decision": "human", "cap_cents": cap, "amount_cents": amount,
                "draft": "", "reason": "金额缺失或非法，转人工核对"}
    if amount <= cap:
        yuan = amount / 100
        return {"decision": "auto_approve", "cap_cents": cap, "amount_cents": amount,
                "draft": (f"亲，您的退款申请（{yuan:g}元）符合小额极速退款条件，"
                          "我们正在为您办理，请留意平台到账通知～"),
                "reason": f"金额≤自动同意上限（{cap / 100:g}元）"}
    yuan = amount / 100
    return {"decision": "auto_reject", "cap_cents": cap, "amount_cents": amount,
            "draft": ("亲，您的退款申请经审核暂不符合退款条件（商品已在正常"
                      "使用/超出售后政策范围），如有疑问可以联系人工客服帮您"
                      "复核，给您带来不便非常抱歉～"),
            "reason": f"金额超过自动同意上限（{cap / 100:g}元），按边界自动驳回"}


class AddressTicketStore:
    """改地址工单存储（本地 sqlite，只服务人工快递流程）。"""

    def __init__(self, path=DEFAULT_TICKET_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with closing(self._connect()) as connection:
            connection.execute(
                "CREATE TABLE IF NOT EXISTS aftersale_address_tickets_v1 ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "tracking_no TEXT NOT NULL, "
                "old_address TEXT NOT NULL, "
                "new_address TEXT NOT NULL, "
                "note TEXT NOT NULL DEFAULT '', "
                "status TEXT NOT NULL DEFAULT 'pending', "
                "created_at REAL NOT NULL, "
                "processed_at REAL)")
            connection.commit()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.execute("PRAGMA busy_timeout=3000")
        return connection

    def create_ticket(self, *, tracking_no: str, new_address: str,
                      old_address: str = "", note: str = "") -> Optional[int]:
        """新建工单；同单号+同新地址的未处理工单去重（返回已有 id）。"""
        tracking_no = str(tracking_no or "").strip()
        old_address = str(old_address or "").strip()
        new_address = str(new_address or "").strip()
        if not tracking_no or not new_address:
            return None
        with self.lock, closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT id FROM aftersale_address_tickets_v1 WHERE tracking_no=? "
                "AND new_address=? AND status='pending'",
                (tracking_no, new_address)).fetchone()
            if row:
                return int(row[0])
            cursor = connection.execute(
                "INSERT INTO aftersale_address_tickets_v1 "
                "(tracking_no, old_address, new_address, note, status, created_at) "
                "VALUES (?,?,?,?, 'pending', ?)",
                (tracking_no, old_address, new_address, str(note or "").strip(),
                 time.time()))
            connection.commit()
            return int(cursor.lastrowid)

    def list_tickets(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        """按状态列工单；None=全部，新的在前。"""
        query = ("SELECT id, tracking_no, old_address, new_address, note, status, "
                 "created_at, processed_at FROM aftersale_address_tickets_v1")
        params: tuple = ()
        if status:
            query += " WHERE status=?"
            params = (status,)
        query += " ORDER BY id DESC"
        with self.lock, closing(self._connect()) as connection:
            rows = connection.execute(query, params).fetchall()
        keys = ("id", "tracking_no", "old_address", "new_address", "note",
                "status", "created_at", "processed_at")
        return [dict(zip(keys, row)) for row in rows]

    def mark_processed(self, ticket_ids: Iterable[int]) -> int:
        """把工单标记为已处理（幂等，重复标记不重复计数）。"""
        ids = sorted({int(value) for value in (ticket_ids or ())
                      if str(value).strip().isdigit()})
        if not ids:
            return 0
        marks = ",".join("?" * len(ids))
        with self.lock, closing(self._connect()) as connection:
            cursor = connection.execute(
                f"UPDATE aftersale_address_tickets_v1 SET status='processed', "
                f"processed_at=? WHERE id IN ({marks}) AND status='pending'",
                (time.time(), *ids))
            connection.commit()
            return int(cursor.rowcount)

    @staticmethod
    def format_for_express(tickets: Iterable[Dict[str, Any]]) -> str:
        """快递转发格式：每行「单号-原地址-新地址」。"""
        lines = []
        for ticket in tickets or ():
            if str(ticket.get("status") or "") != "pending":
                continue
            lines.append(f"{ticket.get('tracking_no')}-"
                         f"{ticket.get('old_address')}-"
                         f"{ticket.get('new_address')}")
        return "\n".join(lines)
