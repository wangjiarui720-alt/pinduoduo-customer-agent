# -*- coding: utf-8 -*-
"""会员支付占位实例（用户决定：先做占位，后替换真实通道）。

接口面与真实微信支付 v3 对齐（create/query），占位实现把订单落本地
sqlite 并提供 simulate_paid 供开发流程推进；切真实通道时实现
WechatPayProvider 同接口并在 PDD_PAYMENT_PROVIDER=wechatpay 挂上，
业务代码无需改动。

红线：占位实现绝不冒充真实支付成功——simulate_paid 产生的终态
kind 标记为 placeholder，报表/对账可识别。
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
import uuid
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_PAYMENTS_PATH = Path(__file__).resolve().parents[1] / "runtime" / \
    "membership_payments.sqlite3"

_SCHEMA = (
    "CREATE TABLE IF NOT EXISTS membership_payments_v1 ("
    "order_id TEXT PRIMARY KEY, "
    "member_key TEXT NOT NULL, "
    "plan_id TEXT NOT NULL, "
    "amount_cents INTEGER NOT NULL, "
    "status TEXT NOT NULL, "          # pending | paid
    "kind TEXT NOT NULL, "            # placeholder | wechatpay
    "created_at REAL NOT NULL, "
    "paid_at REAL)"
)


class PaymentProvider:
    """支付通道接口（真实实现须提供同签名）。"""

    kind = "base"

    def create_payment(self, *, member_key: str, plan_id: str,
                       amount_cents: int) -> Dict[str, Any]:
        raise NotImplementedError

    def query_payment(self, order_id: str) -> Optional[Dict[str, Any]]:
        raise NotImplementedError


def create_payment_provider(path=DEFAULT_PAYMENTS_PATH) -> PaymentProvider:
    """按 PDD_PAYMENT_PROVIDER 选通道；默认占位，未知名报错不静默降级。"""
    name = str(os.environ.get("PDD_PAYMENT_PROVIDER", "placeholder") or
               "placeholder").strip().lower()
    if name == "placeholder":
        return PlaceholderPaymentProvider(path)
    raise ValueError(f"未知支付通道：{name}（当前仅支持 placeholder，"
                     "wechatpay 待商户参数接入后启用）")


class PlaceholderPaymentProvider(PaymentProvider):
    """占位通道：本地 sqlite 订单，simulate_paid 推进开发流程。"""

    kind = "placeholder"

    def __init__(self, path=DEFAULT_PAYMENTS_PATH):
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

    @staticmethod
    def _row_to_dict(row) -> Dict[str, Any]:
        keys = ("order_id", "member_key", "plan_id", "amount_cents",
                "status", "kind", "created_at", "paid_at")
        return dict(zip(keys, row))

    def create_payment(self, *, member_key: str, plan_id: str,
                       amount_cents: int) -> Dict[str, Any]:
        member_key = str(member_key or "").strip()
        plan_id = str(plan_id or "").strip()
        try:
            amount = int(amount_cents)
        except (TypeError, ValueError):
            raise ValueError("amount_cents 必须是整数分")
        if not member_key or not plan_id or amount <= 0:
            raise ValueError("member_key/plan_id/amount_cents 均必填且金额为正")
        order_id = uuid.uuid4().hex
        with self.lock, closing(self._connect()) as connection:
            connection.execute(
                "INSERT INTO membership_payments_v1 "
                "(order_id, member_key, plan_id, amount_cents, status, kind, created_at) "
                "VALUES (?,?,?,?, 'pending', 'placeholder', ?)",
                (order_id, member_key, plan_id, amount, time.time()))
            connection.commit()
        return self.query_payment(order_id)  # type: ignore[return-value]

    def query_payment(self, order_id: str) -> Optional[Dict[str, Any]]:
        with self.lock, closing(self._connect()) as connection:
            row = connection.execute(
                "SELECT order_id, member_key, plan_id, amount_cents, status, kind, "
                "created_at, paid_at FROM membership_payments_v1 WHERE order_id=?",
                (str(order_id or "").strip(),)).fetchone()
        return self._row_to_dict(row) if row else None

    def simulate_paid(self, order_id: str) -> bool:
        """开发流程推进：把 pending 订单置为已支付（kind 仍为 placeholder）。"""
        with self.lock, closing(self._connect()) as connection:
            cursor = connection.execute(
                "UPDATE membership_payments_v1 SET status='paid', paid_at=? "
                "WHERE order_id=? AND status='pending'",
                (time.time(), str(order_id or "").strip()))
            connection.commit()
            return int(cursor.rowcount) == 1
