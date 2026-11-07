"""Vutide membership server: auth, quota, shops, admin. All stdlib+FastAPI."""
import time

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from sqlite3 import Row as _Row

from . import config, db, quota, security, sms

app = FastAPI(title="Vutide Membership", docs_url=None, redoc_url=None)


@app.middleware("http")
async def _no_store(request, call_next):
    # The API sits behind a CDN on the shared domain; without this header the
    # CDN caches GET responses (quota snapshots went stale for hours).
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


def current_user(authorization: str = Header(default="")) -> _Row:
    token = authorization.removeprefix("Bearer ").strip()
    uid = security.verify_token(token)
    if uid is None:
        raise HTTPException(401, "token_unverified")
    con = db.connect()
    row = con.execute("SELECT id, phone, status FROM users WHERE id=?", (uid,)).fetchone()
    con.close()
    if row is None or row["status"] != "active":
        raise HTTPException(401, "account_unavailable")
    return row


class CodeRequest(BaseModel):
    phone: str = Field(min_length=11, max_length=11, pattern=r"^1\d{10}$")


class RegisterRequest(CodeRequest):
    code: str = Field(min_length=6, max_length=6)
    password: str = Field(min_length=8, max_length=64)


class LoginRequest(CodeRequest):
    password: str = Field(min_length=1, max_length=64)


class UsageRequest(BaseModel):
    client_msg_id: str = Field(min_length=8, max_length=64)
    count: int = Field(default=1, ge=1, le=8)


class ShopBindRequest(BaseModel):
    platform: str = Field(pattern=r"^(douyin|pinduoduo)$")
    shop_id: str = Field(min_length=4, max_length=64)


class GrantRequest(BaseModel):
    phone: str = Field(min_length=11, max_length=11)
    # "unlimited" is the internal-testing plan (owner's own shops).
    plan_id: str = Field(pattern=r"^(trial|basic|pro|unlimited)$")
    months: int = Field(default=1, ge=1, le=120)


@app.get("/api/health")
def health():
    return {"ok": True, "time": time.time()}


@app.post("/api/auth/request_code")
def request_code(body: CodeRequest):
    sms.send_code(body.phone)
    return {"ok": True}


@app.post("/api/auth/register")
def register(body: RegisterRequest):
    if not sms.check_code(body.phone, body.code):
        raise HTTPException(400, "code_unverified")
    con = db.connect()
    try:
        if con.execute("SELECT 1 FROM users WHERE phone=?", (body.phone,)).fetchone():
            raise HTTPException(409, "phone_registered")
        con.execute("BEGIN IMMEDIATE")
        cur = con.execute("INSERT INTO users(phone,password_hash,created_at) VALUES(?,?,?)",
                          (body.phone, security.hash_password(body.password), time.time()))
        uid = cur.lastrowid
        now = time.time()
        con.execute(
            "INSERT INTO subscriptions(user_id,plan_id,starts_at,expires_at,status) VALUES(?,?,?,?,?)",
            (uid, "trial", now, now + config.trial_plan_days() * 86400, "active"))
        con.commit()
        token, expires_at = security.issue_token(uid)
        return {"token": token, "expires_at": expires_at}
    except HTTPException:
        con.rollback()
        raise
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


@app.post("/api/auth/login")
def login(body: LoginRequest):
    con = db.connect()
    try:
        row = con.execute("SELECT id, password_hash, status FROM users WHERE phone=?",
                          (body.phone,)).fetchone()
        if row is None or not security.verify_password(body.password, row["password_hash"]):
            raise HTTPException(401, "credentials_unverified")
        if row["status"] != "active":
            raise HTTPException(403, "account_disabled")
        token, expires_at = security.issue_token(row["id"])
        return {"token": token, "expires_at": expires_at}
    finally:
        con.close()


@app.get("/api/quota")
def get_quota(user=Depends(current_user)):
    con = db.connect()
    try:
        return quota.quota_snapshot(con, user["id"])
    finally:
        con.close()


@app.post("/api/usage")
def report_usage(body: UsageRequest, user=Depends(current_user)):
    con = db.connect()
    try:
        snapshot = quota.quota_snapshot(con, user["id"])
        if snapshot["expired"]:
            raise HTTPException(403, "subscription_expired")
        # Over-limit sends must never happen: the client checks before
        # generating, this is the authoritative gate for the race window.
        if snapshot["exhausted"]:
            return {**snapshot, "accepted": False}
        return {**quota.record_usage(con, user["id"], body.client_msg_id, body.count),
                "accepted": True}
    finally:
        con.close()


@app.get("/api/shops")
def list_shops(user=Depends(current_user)):
    con = db.connect()
    try:
        rows = con.execute("SELECT platform, shop_id, bound_at FROM bound_shops WHERE user_id=?",
                           (user["id"],)).fetchall()
        return {"shops": [dict(r) for r in rows]}
    finally:
        con.close()


@app.post("/api/shops/bind")
def bind_shop(body: ShopBindRequest, user=Depends(current_user)):
    con = db.connect()
    try:
        sub = quota.active_subscription(con, user["id"])
        if sub is None:
            raise HTTPException(403, "subscription_expired")
        count = con.execute("SELECT COUNT(*) AS n FROM bound_shops WHERE user_id=?",
                            (user["id"],)).fetchone()["n"]
        if count >= int(sub["shop_limit"]):
            raise HTTPException(402, "shop_limit_reached")
        con.execute("INSERT OR IGNORE INTO bound_shops(user_id,platform,shop_id,bound_at) VALUES(?,?,?,?)",
                    (user["id"], body.platform, body.shop_id, time.time()))
        con.commit()
        return {"ok": True, "bound": count + 1, "limit": int(sub["shop_limit"])}
    finally:
        con.close()


@app.delete("/api/shops/{platform}/{shop_id}")
def unbind_shop(platform: str, shop_id: str, user=Depends(current_user)):
    con = db.connect()
    try:
        con.execute("DELETE FROM bound_shops WHERE user_id=? AND platform=? AND shop_id=?",
                    (user["id"], platform, shop_id))
        con.commit()
        return {"ok": True}
    finally:
        con.close()


def _require_admin(x_admin_key: str = Header(default="")):
    import hmac as _hmac
    if not _hmac.compare_digest(x_admin_key, config.admin_key()):
        raise HTTPException(401, "admin_key_unverified")


@app.post("/api/admin/grant")
def grant(body: GrantRequest, x_admin_key: str = Header(default="")):
    _require_admin(x_admin_key)
    con = db.connect()
    try:
        user = con.execute("SELECT id FROM users WHERE phone=?", (body.phone,)).fetchone()
        if user is None:
            raise HTTPException(404, "user_not_found")
        plan = con.execute("SELECT id FROM plans WHERE id=?", (body.plan_id,)).fetchone()
        if plan is None:
            raise HTTPException(404, "plan_not_found")
        now = time.time()
        con.execute("UPDATE subscriptions SET status='replaced' WHERE user_id=? AND status='active'",
                    (user["id"],))
        con.execute("INSERT INTO subscriptions(user_id,plan_id,starts_at,expires_at,status) VALUES(?,?,?,?,?)",
                    (user["id"], body.plan_id, now, now + body.months * 30 * 86400, "active"))
        con.commit()
        return {"ok": True}
    finally:
        con.close()
