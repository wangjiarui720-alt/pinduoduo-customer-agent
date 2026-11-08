# -*- coding: utf-8 -*-
"""退款执行器（B-36 执行层）：决定 → 平台动作 → 执行证明。

设计沿用消息域既有范式（send_text_ticket + reception_receipts）：
- 提交成功只算 SUBMITTED_UNVERIFIED（提交凭证≠已完成）；
- 只有独立的平台状态读（refund_status）确认官方状态与决定一致，
  才置 CONFIRMED，并把官方回执存进证据字段；
- 传输层可注入：真实端点抓包后实现 PddAftersaleTransport；
  占位实现在缺端点时明确拒绝执行，绝不伪造提交证据。

红线（用户验收口径）：每条动作声明有执行证明；无证明不承诺已完成。
"""
from __future__ import annotations

import json
import sqlite3
import threading
import time
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, List, Optional

DEFAULT_EXECUTOR_PATH = Path(__file__).resolve().parents[1] / "runtime" / \
    "aftersale_refund_actions.sqlite3"

# 平台官方状态 → 与决定匹配的确认集合（真实端点接入后按实际枚举校准）。
_CONFIRM_STATUS = {
    "approve": {"AGREE", "同意退款", "退款成功", "SUCCESS"},
    "reject": {"REJECT", "驳回", "拒绝退款", "REFUSED"},
}

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS aftersale_refund_actions_v1 ("
    "id INTEGER PRIMARY KEY AUTOINCREMENT, "
    "platform TEXT NOT NULL DEFAULT 'pinduoduo', "
    "shop_id TEXT NOT NULL DEFAULT '', "
    "order_id TEXT NOT NULL DEFAULT '', "
    "refund_id TEXT NOT NULL DEFAULT '', "
    "decision TEXT NOT NULL, "         # approve | reject
    "status TEXT NOT NULL, "           # pending_submit | submitted_unverified | confirmed | failed
    "evidence TEXT NOT NULL DEFAULT '', "
    "error TEXT NOT NULL DEFAULT '', "
    "created_at REAL NOT NULL, "
    "confirmed_at REAL)"
)


class AftersaleTransportError(RuntimeError):
    """传输层无法完成动作（含端点未接入）。"""


class AftersaleTransport:
    """售后动作传输层接口（真实实现须提供同签名并保证幂等）。"""

    def find_refund(self, *, platform: str, shop_id: str,
                    order_id: str) -> Optional[str]:
        """按订单定位售后单 ID；找不到返回 None。"""
        raise NotImplementedError

    def submit_refund_decision(self, *, refund_id: str,
                               decision: str) -> Dict[str, Any]:
        """提交同意/驳回；成功返回提交凭证（请求回执原文）。"""
        raise NotImplementedError

    def refund_status(self, *, refund_id: str) -> Dict[str, Any]:
        """独立读平台售后单状态（执行证明通道）。"""
        raise NotImplementedError


class PlaceholderAftersaleTransport(AftersaleTransport):
    """端点未抓包的占位传输层：拒绝一切执行，绝不伪造证据。"""

    def find_refund(self, *, platform: str, shop_id: str, order_id: str):
        raise AftersaleTransportError("售后端点未接入（需实机抓包后实现）")

    def submit_refund_decision(self, *, refund_id: str, decision: str):
        raise AftersaleTransportError("售后端点未接入（需实机抓包后实现）")

    def refund_status(self, *, refund_id: str):
        raise AftersaleTransportError("售后端点未接入（需实机抓包后实现）")


class RefundExecutor:
    """把 decide_refund 的决定落成有执行证明的平台动作记录。"""

    def __init__(self, transport: Optional[AftersaleTransport] = None,
                 path=DEFAULT_EXECUTOR_PATH):
        self.transport = transport if transport is not None \
            else PlaceholderAftersaleTransport()
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        with closing(self._connect()) as connection:
            connection.execute(_SCHEMA)
            connection.commit()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=5)
        connection.execute("PRAGMA busy_timeout=3000")
        return connection

    def _insert(self, *, platform: str, shop_id: str, order_id: str,
                refund_id: str, decision: str, status: str,
                evidence: Dict[str, Any], error: str = "") -> int:
        with self.lock, closing(self._connect()) as connection:
            cursor = connection.execute(
                "INSERT INTO aftersale_refund_actions_v1 "
                "(platform, shop_id, order_id, refund_id, decision, status, "
                " evidence, error, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                (platform, shop_id, order_id, refund_id, decision, status,
                 json.dumps(evidence, ensure_ascii=False), error, time.time()))
            connection.commit()
            return int(cursor.lastrowid)

    def _update(self, action_id: int, *, status: str,
                evidence: Optional[Dict[str, Any]] = None, error: str = "",
                confirmed: bool = False):
        with self.lock, closing(self._connect()) as connection:
            if confirmed:
                connection.execute(
                    "UPDATE aftersale_refund_actions_v1 SET status=?, "
                    "evidence=?, error=?, confirmed_at=? WHERE id=?",
                    (status, json.dumps(evidence or {}, ensure_ascii=False),
                     error, time.time(), action_id))
            else:
                connection.execute(
                    "UPDATE aftersale_refund_actions_v1 SET status=?, "
                    "evidence=?, error=? WHERE id=?",
                    (status, json.dumps(evidence or {}, ensure_ascii=False),
                     error, action_id))
            connection.commit()

    def list_actions(self, status: Optional[str] = None) -> List[Dict[str, Any]]:
        query = ("SELECT id, platform, shop_id, order_id, refund_id, decision, "
                 "status, evidence, error, created_at, confirmed_at "
                 "FROM aftersale_refund_actions_v1")
        params: tuple = ()
        if status:
            query += " WHERE status=?"
            params = (status,)
        query += " ORDER BY id DESC"
        with self.lock, closing(self._connect()) as connection:
            rows = connection.execute(query, params).fetchall()
        keys = ("id", "platform", "shop_id", "order_id", "refund_id",
                "decision", "status", "evidence", "error", "created_at",
                "confirmed_at")
        result = []
        for row in rows:
            item = dict(zip(keys, row))
            try:
                item["evidence"] = json.loads(item["evidence"] or "{}")
            except ValueError:
                item["evidence"] = {}
            result.append(item)
        return result

    # ---- 主流程 ----

    def execute(self, *, decision: str, platform: str = "pinduoduo",
                shop_id: str = "", order_id: str = "",
                refund_id: str = "") -> Dict[str, Any]:
        """执行一个退款决定；human 决定与坏输入一律拒绝。"""
        decision = str(decision or "").strip().lower()
        if decision not in ("auto_approve", "auto_reject"):
            raise ValueError("只有 auto_approve/auto_reject 可执行，"
                             "human 决定必须人工处理")
        action = "approve" if decision == "auto_approve" else "reject"
        platform = str(platform or "").strip() or "pinduoduo"
        shop_id = str(shop_id or "").strip()
        order_id = str(order_id or "").strip()

        # 1) 定位售后单
        if not refund_id:
            try:
                refund_id = str(self.transport.find_refund(
                    platform=platform, shop_id=shop_id, order_id=order_id) or "")
            except AftersaleTransportError as exc:
                action_id = self._insert(
                    platform=platform, shop_id=shop_id, order_id=order_id,
                    refund_id="", decision=action, status="failed",
                    evidence={}, error=str(exc))
                return {"action_id": action_id, "status": "failed",
                        "error": str(exc)}
        if not refund_id:
            return {"action_id": None, "status": "failed",
                    "error": f"订单 {order_id or '(未提供)'} 未定位到售后单"}

        action_id = self._insert(
            platform=platform, shop_id=shop_id, order_id=order_id,
            refund_id=refund_id, decision=action, status="pending_submit",
            evidence={})

        # 2) 提交（提交成功≠已完成）
        try:
            submission = self.transport.submit_refund_decision(
                refund_id=refund_id, decision=action)
        except AftersaleTransportError as exc:
            self._update(action_id, status="failed",
                         evidence={}, error=str(exc))
            return {"action_id": action_id, "status": "failed",
                    "error": str(exc)}
        except Exception as exc:  # 未预期异常：无法断定未提交，保守挂起
            self._update(action_id, status="submitted_unverified",
                         evidence={"submission_error": str(exc)},
                         error=str(exc))
            return {"action_id": action_id, "status": "submitted_unverified",
                    "error": str(exc)}
        self._update(action_id, status="submitted_unverified",
                     evidence={"submission": submission})

        # 3) 独立状态读 = 执行证明
        return self._verify(action_id, refund_id=refund_id, decision=action,
                            submission=submission)

    def _verify(self, action_id: int, *, refund_id: str, decision: str,
                submission: Dict[str, Any]) -> Dict[str, Any]:
        try:
            remote = self.transport.refund_status(refund_id=refund_id)
        except AftersaleTransportError as exc:
            self._update(action_id, status="submitted_unverified",
                         evidence={"submission": submission},
                         error=f"状态读失败：{exc}")
            return {"action_id": action_id, "status": "submitted_unverified",
                    "error": str(exc)}
        platform_status = str(remote.get("status") or "").strip()
        if platform_status in _CONFIRM_STATUS[decision]:
            evidence = {"submission": submission, "official": remote}
            self._update(action_id, status="confirmed", evidence=evidence,
                         confirmed=True)
            return {"action_id": action_id, "status": "confirmed",
                    "official_status": platform_status}
        # 状态与决定不符：保持未核实（绝不宣称已完成）
        self._update(action_id, status="submitted_unverified",
                     evidence={"submission": submission, "official": remote},
                     error=f"官方状态 {platform_status!r} 与决定 {decision} 不符")
        return {"action_id": action_id, "status": "submitted_unverified",
                "official_status": platform_status}
