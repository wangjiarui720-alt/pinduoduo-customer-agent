"""Vutide membership server: auth, quota, shops, admin. All stdlib+FastAPI."""
import time
import uuid

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlite3 import Row as _Row

from . import config, db, quota, security, sms, wxpay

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
    # 邀请有奖：注册时可携带邀请人的邀请码（无效码静默忽略，不阻断注册）。
    invite_code: str | None = Field(default=None, max_length=16)


class LoginRequest(CodeRequest):
    password: str = Field(min_length=1, max_length=64)


class ChangePasswordRequest(BaseModel):
    # OneDesk 1:1（设置密码卡）：旧密码「首次设置可不填」——账号历史上
    # 无密码（password_hash 为空）时允许留空；有密码则必须校验。
    old_password: str = Field(default="", max_length=64)
    new_password: str = Field(min_length=8, max_length=64)


class UsageRequest(BaseModel):
    client_msg_id: str = Field(min_length=8, max_length=64)
    count: int = Field(default=1, ge=1, le=8)


class ShopBindRequest(BaseModel):
    platform: str = Field(pattern=r"^(douyin|pinduoduo)$")
    shop_id: str = Field(min_length=4, max_length=64)


class OrderRequest(BaseModel):
    kind: str = Field(pattern=r"^(plan|custom_quota)$")
    plan: str | None = None          # kind=plan: light/pro/enterprise
    units_wan: int | None = Field(default=None, ge=1, le=1000)  # 万次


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
        _bind_invite(con, uid, body.invite_code)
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


@app.post("/api/auth/change_password")
def change_password(body: ChangePasswordRequest, user=Depends(current_user)):
    con = db.connect()
    try:
        row = con.execute("SELECT password_hash FROM users WHERE id=?",
                          (user["id"],)).fetchone()
        if row is None:
            raise HTTPException(401, "token_unverified")
        stored = row["password_hash"] or ""
        if stored and not body.old_password:
            raise HTTPException(401, "old_password_required")
        if stored and not security.verify_password(body.old_password, stored):
            raise HTTPException(401, "old_password_unverified")
        con.execute("UPDATE users SET password_hash=? WHERE id=?",
                    (security.hash_password(body.new_password), user["id"]))
        con.commit()
        return {"ok": True}
    except HTTPException:
        con.rollback()
        raise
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


@app.get("/api/usage/detail")
def usage_detail(limit: int = 100, offset: int = 0, user=Depends(current_user)):
    """算力消耗逐条明细（OneDesk aipowerusagecontrol 数据口径）。

    usage_events 由 /api/usage 幂等写入（UNIQUE(user_id, client_msg_id)），
    本端点原样分页返回，客户端不本地编造。
    """
    limit = max(1, min(limit, 500))
    con = db.connect()
    try:
        total = con.execute("SELECT COUNT(*) AS n FROM usage_events WHERE user_id=?",
                            (user["id"],)).fetchone()["n"]
        rows = con.execute(
            "SELECT id, client_msg_id, count, created_at FROM usage_events"
            " WHERE user_id=? ORDER BY id DESC LIMIT ? OFFSET ?",
            (user["id"], limit, max(0, offset))).fetchall()
        return {"total": int(total), "limit": limit, "offset": offset,
                "events": [dict(r) for r in rows]}
    finally:
        con.close()


def _bind_invite(con, invited_uid: int, invite_code: str | None) -> None:
    """注册流程内绑定邀请：奖励以 invite_reward 额度包入账（orders 表），
    与购买额度包同口径摊提；invited_user_id UNIQUE 保证幂等。"""
    if not invite_code:
        return
    inviter_id = db.user_id_by_invite_code(con, invite_code.strip().upper())
    if inviter_id is None or inviter_id == invited_uid:
        return
    units = db.invite_reward_units_wan()
    if units <= 0:
        return
    now = time.time()
    cur = con.execute(
        "INSERT OR IGNORE INTO invites(inviter_id,invited_user_id,reward_units,created_at)"
        " VALUES(?,?,?,?)", (inviter_id, invited_uid, units, now))
    if cur.rowcount == 0:
        return
    con.execute(
        "INSERT INTO orders(user_id,item,price,kind,plan_id,quota_units,status,created_at,paid_at)"
        " VALUES(?,?,?,?,?,?, 'paid', ?, ?)",
        (inviter_id, "邀请奖励 %d 万次算力" % units, 0.0, "invite_reward",
         None, units, now, now))


@app.get("/api/invite")
def invite_overview(user=Depends(current_user)):
    """邀请有奖页数据：专属码、已邀请列表（手机号脱敏）与奖励汇总。"""
    con = db.connect()
    try:
        code = db.get_or_create_invite_code(con, user["id"])
        rows = con.execute(
            "SELECT u.phone AS phone, i.reward_units, i.created_at FROM invites i"
            " JOIN users u ON u.id = i.invited_user_id"
            " WHERE i.inviter_id=? ORDER BY i.id DESC LIMIT 200",
            (user["id"],)).fetchall()
        invited = [{"phone": str(r["phone"])[:3] + "****" + str(r["phone"])[-4:],
                    "reward_units": int(r["reward_units"]),
                    "created_at": float(r["created_at"])} for r in rows]
        return {"invite_code": code,
                "reward_units_wan": db.invite_reward_units_wan(),
                "invited_count": len(invited),
                "reward_total_units": sum(i["reward_units"] for i in invited),
                "invited": invited}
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


def _order_row_payload(row) -> dict:
    payload = {
        "id": int(row["id"]), "item": row["item"],
        "price": "¥%.0f" % float(row["price"]),
        "kind": row["kind"], "status": row["status"],
        "created_at": float(row["created_at"]),
        "paid_at": row["paid_at"],
    }
    # 2026-11-15 微信支付：Native 下单成功后携带二维码内容与商户单号
    # （out_trade_no 供对账/测试构造回调），客户端弹码；老订单/未配置
    # 通道时无这些字段，客户端保持"联系客服"文案。
    if "wx_code_url" in row.keys() and row["wx_code_url"]:
        payload["code_url"] = row["wx_code_url"]
        payload["out_trade_no"] = row["out_trade_no"]
    return payload


@app.post("/api/orders")
def create_order(body: OrderRequest, user=Depends(current_user)):
    """创建订单（价格以服务端价目为准，不信任客户端报价）。"""
    now = time.time()
    if body.kind == "plan":
        catalog = db._PLAN_CATALOG.get(body.plan or "")
        if catalog is None:
            raise HTTPException(404, "plan_not_found")
        plan_id, name, _daily, _shops, price = catalog
        item = name
        plan_db_id, quota_units = plan_id, None
    else:
        units = body.units_wan or 0
        if not 1 <= units <= 1000:
            raise HTTPException(422, "units_out_of_range")
        price = units * db.CUSTOM_UNIT_PRICE
        item = "自定义额度 %d 万次回复" % units
        plan_db_id, quota_units = "quota_pack", units
    con = db.connect()
    try:
        cur = con.execute(
            "INSERT INTO orders(user_id,item,price,kind,plan_id,quota_units,status,created_at)"
            " VALUES(?,?,?,?,?,?, 'pending', ?)",
            (user["id"], item, price, body.kind, plan_db_id, quota_units, now))
        order_id = cur.lastrowid
        # 2026-11-15 微信支付 Native 下单：通道已配置时生成支付二维码。
        # 下单失败不回滚订单——订单保留 pending，用户可重试/联系客服；
        # out_trade_no 带订单号前缀保证跨重启可追溯（金额以 orders.price 为准，
        # 回调时二次核对）。
        if wxpay.configured():
            out_trade_no = "wx%06d%s" % (order_id, uuid.uuid4().hex[:10])
            try:
                code_url = wxpay.create_native(
                    out_trade_no, item, int(round(price * 100)))
            except Exception:
                con.commit()
                row = con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
                return _order_row_payload(row)
            con.execute("UPDATE orders SET out_trade_no=?, wx_code_url=? WHERE id=?",
                        (out_trade_no, code_url, order_id))
        con.commit()
        row = con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        return _order_row_payload(row)
    finally:
        con.close()


@app.get("/api/orders")
def list_orders(user=Depends(current_user)):
    con = db.connect()
    try:
        rows = con.execute(
            "SELECT * FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 100",
            (user["id"],)).fetchall()
        return {"orders": [_order_row_payload(r) for r in rows]}
    finally:
        con.close()


@app.get("/api/orders/{order_id}")
def get_order(order_id: int, user=Depends(current_user)):
    """单订单轮询：客户端扫码支付后每 2 秒查一次状态，paid 即开通。"""
    con = db.connect()
    try:
        row = con.execute("SELECT * FROM orders WHERE id=? AND user_id=?",
                          (order_id, user["id"])).fetchone()
        if row is None:
            raise HTTPException(404, "order_not_found")
        return _order_row_payload(row)
    finally:
        con.close()


@app.post("/api/wechat/notify")
async def wechat_notify(request: "Request"):
    """微信支付结果回调（v3 公钥模式验签 + APIv3 AES-GCM 解密）。

    幂等激活：status pending→paid 由 WHERE 条件保证；金额以本库订单为准
    （price * 100 与回调 total 必须一致，防篡改）；非 SUCCESS 状态仅记录。
    """
    body = await request.body()
    headers = {key: value for key, value in request.headers.items()}
    try:
        result = wxpay.verify_callback(headers, body)
    except wxpay.WxPayError:
        # 验签/解密失败必须回非 2xx，微信会重试；不泄露具体原因。
        return JSONResponse(status_code=401, content={"code": "FAIL",
                                                      "message": "verify_failed"})
    if result["trade_state"] != "SUCCESS":
        return {"code": "SUCCESS"}
    con = db.connect()
    try:
        row = con.execute("SELECT * FROM orders WHERE out_trade_no=?",
                          (result["out_trade_no"],)).fetchone()
        if row is None:
            return {"code": "SUCCESS"}  # 未知订单：不应答失败，避免微信重放风暴
        expected_cents = int(round(float(row["price"]) * 100))
        if result["amount_total"] != expected_cents:
            return JSONResponse(status_code=400, content={"code": "FAIL",
                                                          "message": "amount_mismatch"})
        if row["status"] == "paid":
            return {"code": "SUCCESS"}  # 幂等：重复通知直接确认
        con.execute("BEGIN IMMEDIATE")
        con.execute(
            "UPDATE orders SET status='paid', paid_at=?, transaction_id=? "
            "WHERE id=? AND status='pending'",
            (time.time(), result["transaction_id"], row["id"]))
        _activate_order(con, row)
        con.commit()
        return {"code": "SUCCESS"}
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def _activate_order(con, row) -> None:
    """订单支付生效：套餐插订阅；额度包不插订阅——quota_snapshot 直接从
    orders 表摊提叠加（orders 本身就是额度包账本，避免订阅替换语义）。"""
    if row["kind"] != "plan":
        return
    now = time.time()
    months = db._PLAN_DURATION_MONTHS.get(row["plan_id"], 1)
    con.execute("INSERT INTO subscriptions(user_id,plan_id,starts_at,expires_at,status)"
                " VALUES(?,?,?,?, 'active')", (row["user_id"], row["plan_id"], now,
                                               now + months * 30 * 86400))


@app.post("/api/orders/{order_id}/confirm_pay")
def confirm_pay(order_id: int, user=Depends(current_user), x_admin_key: str = Header(default="")):
    """支付确认。真实支付网关接入前由管理端模拟回调（admin key 验证）；
    网关接入后换成网关签名校验，订单归属与幂等由 orders 表保证。"""
    _require_admin(x_admin_key)
    con = db.connect()
    try:
        row = con.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()
        if row is None:
            raise HTTPException(404, "order_not_found")
        if row["status"] == "paid":
            return {"ok": True, "already_paid": True}
        con.execute("BEGIN IMMEDIATE")
        con.execute("UPDATE orders SET status='paid', paid_at=? WHERE id=? AND status='pending'",
                    (time.time(), order_id))
        _activate_order(con, row)
        con.commit()
        return {"ok": True}
    except HTTPException:
        con.rollback()
        raise
    except Exception:
        con.rollback()
        raise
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
