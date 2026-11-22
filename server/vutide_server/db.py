"""SQLite schema and plan seeding. One connection per request keeps it simple;
WAL mode plus short transactions is plenty for the first hundreds of users."""
import sqlite3
import time
from pathlib import Path

from . import config

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phone TEXT NOT NULL UNIQUE,
    password_hash TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS plans (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    daily_reply_limit INTEGER NOT NULL,
    shop_limit INTEGER NOT NULL,
    price_monthly REAL NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS subscriptions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    plan_id TEXT NOT NULL REFERENCES plans(id),
    starts_at REAL NOT NULL,
    expires_at REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'active'
);
CREATE TABLE IF NOT EXISTS usage_daily (
    user_id INTEGER NOT NULL REFERENCES users(id),
    date TEXT NOT NULL,
    ai_replies_used INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, date)
);
CREATE TABLE IF NOT EXISTS bound_shops (
    user_id INTEGER NOT NULL REFERENCES users(id),
    platform TEXT NOT NULL,
    shop_id TEXT NOT NULL,
    bound_at REAL NOT NULL,
    PRIMARY KEY (user_id, platform, shop_id)
);
CREATE TABLE IF NOT EXISTS usage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    client_msg_id TEXT NOT NULL,
    count INTEGER NOT NULL,
    created_at REAL NOT NULL,
    UNIQUE (user_id, client_msg_id)
);
CREATE TABLE IF NOT EXISTS verification_codes (
    phone TEXT PRIMARY KEY,
    code TEXT NOT NULL,
    expires_at REAL NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS invites (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    inviter_id INTEGER NOT NULL REFERENCES users(id),
    invited_user_id INTEGER NOT NULL UNIQUE REFERENCES users(id),
    reward_units INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id),
    item TEXT NOT NULL,
    price REAL NOT NULL,
    kind TEXT NOT NULL DEFAULT 'plan',
    plan_id TEXT,
    quota_units INTEGER,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at REAL NOT NULL,
    paid_at REAL
);
"""

_DEFAULT_PLANS = [
    ("trial", "试用版", 50, 1, 0.0),
    ("basic", "基础版", 300, 2, 99.0),
    ("pro", "专业版", 1000, 5, 269.0),
    # Internal testing: effectively unlimited for the owner's own shops.
    # Not listed anywhere user-facing; grant via /api/admin/grant.
    ("unlimited", "内部测试", 1000000, 50, 0.0),
]

# 客户端套餐页（ui/membership_plans.py 50% 定价）对应的服务端价目。
# 新 id 不覆盖既有 pro 行——老用户订阅引用 plans.pro，价格/限额不能漂移。
# daily_reply_limit 按订阅时长摊总量：轻享 1W 次/30天≈333/日；专业 25W 次
# /365天≈685/日；企业 75W 次/365天≈2055/日。
_PLAN_CATALOG = {
    "light": ("light", "轻享版", 333, 10, 99.0),
    "pro": ("pro_plus", "专业版", 685, 99, 1699.0),
    "enterprise": ("enterprise", "企业版", 2055, 99, 3399.0),
}
_PLAN_DURATION_MONTHS = {"light": 1, "pro": 12, "enterprise": 12}
CUSTOM_UNIT_PRICE = 50.0  # ¥/万次（custom_quota 按 30 天摊日限额）
CUSTOM_DURATION_DAYS = 30


def connect() -> sqlite3.Connection:
    path = Path(config.db_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(path), timeout=10)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.executescript(_SCHEMA)
    _migrate_orders(con)
    _migrate_users(con)
    for plan in _DEFAULT_PLANS:
        con.execute(
            "INSERT OR REPLACE INTO plans(id,name,daily_reply_limit,shop_limit,price_monthly)"
            " VALUES(?,?,?,?,?)", plan)
    for plan in _PLAN_CATALOG.values():
        con.execute(
            "INSERT OR REPLACE INTO plans(id,name,daily_reply_limit,shop_limit,price_monthly)"
            " VALUES(?,?,?,?,?)", plan)
    con.commit()
    return con


def today() -> str:
    return time.strftime("%Y-%m-%d")


# 2026-11-15 微信支付接入：orders 表补支付列（线上库已存在，幂等 ALTER）。
# out_trade_no = "wx{order_id}{随机后缀}" 满足微信 6-32 位唯一约束；code_url
# 是 Native 二维码内容；transaction_id 留微信支付单号供对账。
_WX_ORDER_COLUMNS = (
    ("out_trade_no", "TEXT"),
    ("wx_code_url", "TEXT"),
    ("transaction_id", "TEXT"),
)


def _migrate_orders(con: sqlite3.Connection) -> None:
    existing = {row[1] for row in con.execute("PRAGMA table_info(orders)")}
    if not existing:
        return
    for name, sql_type in _WX_ORDER_COLUMNS:
        if name not in existing:
            con.execute(f"ALTER TABLE orders ADD COLUMN {name} {sql_type}")
    con.commit()


# 2026-11-23 邀请有奖：users 表补 invite_code 列（老库幂等 ALTER；首次
# 请求时惰性生成唯一码，注册时可携带他人邀请码绑定奖励关系）。
def _migrate_users(con: sqlite3.Connection) -> None:
    existing = {row[1] for row in con.execute("PRAGMA table_info(users)")}
    if not existing:
        return
    if "invite_code" not in existing:
        con.execute("ALTER TABLE users ADD COLUMN invite_code TEXT")
        con.commit()


def invite_reward_units_wan() -> int:
    """邀请奖励额度（万次）。可通过 VUTIDE_INVITE_REWARD_WAN 调整。"""
    import os
    try:
        return max(0, int(os.environ.get("VUTIDE_INVITE_REWARD_WAN", "1")))
    except ValueError:
        return 1


def get_or_create_invite_code(con: sqlite3.Connection, user_id: int) -> str:
    """惰性生成 8 位唯一邀请码（大写字母+数字，去掉易混淆字符）。"""
    import secrets
    alphabet = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    row = con.execute("SELECT invite_code FROM users WHERE id=?", (user_id,)).fetchone()
    code = row["invite_code"] if row else None
    while code is None:
        candidate = "".join(secrets.choice(alphabet) for _ in range(8))
        clash = con.execute("SELECT 1 FROM users WHERE invite_code=?",
                            (candidate,)).fetchone()
        if clash:
            continue
        con.execute("UPDATE users SET invite_code=? WHERE id=? AND invite_code IS NULL",
                    (candidate, user_id))
        con.commit()
        row = con.execute("SELECT invite_code FROM users WHERE id=?", (user_id,)).fetchone()
        code = row["invite_code"]
    return code


def user_id_by_invite_code(con: sqlite3.Connection, code: str) -> int | None:
    row = con.execute("SELECT id FROM users WHERE invite_code=?", (code,)).fetchone()
    return int(row["id"]) if row else None
