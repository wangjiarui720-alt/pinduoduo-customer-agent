"""Quota check and idempotent usage deduction."""
import sqlite3
import time

from . import db


def active_subscription(con: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    now = time.time()
    return con.execute(
        "SELECT s.*, p.name AS plan_name, p.daily_reply_limit, p.shop_limit FROM subscriptions s"
        " JOIN plans p ON p.id = s.plan_id"
        " WHERE s.user_id=? AND s.status='active' AND s.expires_at > ?"
        " ORDER BY s.expires_at DESC LIMIT 1", (user_id, now)).fetchone()


def _pack_daily_bonus(con: sqlite3.Connection, user_id: int) -> int:
    """已支付额度包的日摊提叠加（orders 表即额度包账本）。

    购买 N 万次回复 = 30 天内每日 +N万/30 次（总量≈N 万次）；包过期后
    未用完的部分不再有效，与订阅时长语义一致。无有效订阅时不叠加。
    邀请奖励（invite_reward）与购买额度包同口径入账。
    """
    now = time.time()
    window_start = now - db.CUSTOM_DURATION_DAYS * 86400
    row = con.execute(
        "SELECT COALESCE(SUM(quota_units),0) AS units FROM orders"
        " WHERE user_id=? AND kind IN ('custom_quota','invite_reward')"
        " AND status='paid'"
        " AND paid_at >= ? AND paid_at <= ?",
        (user_id, window_start, now)).fetchone()
    total_wan = int(row["units"])
    if total_wan <= 0:
        return 0
    return max(1, round(total_wan * 10000 / db.CUSTOM_DURATION_DAYS))


def quota_snapshot(con: sqlite3.Connection, user_id: int) -> dict:
    sub = active_subscription(con, user_id)
    if sub is None:
        return {"plan": None, "daily_limit": 0, "shop_limit": 0, "used_today": 0,
                "exhausted": True, "expired": True,
                "expires_at": None}
    row = con.execute(
        "SELECT COALESCE(SUM(ai_replies_used),0) AS used FROM usage_daily WHERE user_id=? AND date=?",
        (user_id, db.today())).fetchone()
    used = int(row["used"])
    limit = int(sub["daily_reply_limit"]) + _pack_daily_bonus(con, user_id)
    return {"plan": sub["plan_name"], "daily_limit": limit, "shop_limit": int(sub["shop_limit"]),
            "used_today": used, "exhausted": used >= limit, "expired": False,
            "expires_at": sub["expires_at"]}


def record_usage(con: sqlite3.Connection, user_id: int, client_msg_id: str, count: int) -> dict:
    """Idempotent by (user_id, client_msg_id): retries and offline outbox
    replays must not double-charge. Returns the post-write snapshot."""
    con.execute("BEGIN IMMEDIATE")
    try:
        cur = con.execute(
            "INSERT OR IGNORE INTO usage_events(user_id, client_msg_id, count, created_at) VALUES(?,?,?,?)",
            (user_id, client_msg_id, count, time.time()))
        if cur.rowcount > 0:
            con.execute(
                "INSERT INTO usage_daily(user_id, date, ai_replies_used) VALUES(?,?,?)"
                " ON CONFLICT(user_id, date) DO UPDATE SET ai_replies_used = ai_replies_used + ?",
                (user_id, db.today(), count, count))
        con.commit()
    except Exception:
        con.rollback()
        raise
    return quota_snapshot(con, user_id)
