"""Membership server API tests: in-memory-equivalent temp DB, dev SMS print."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("VUTIDE_SMS_PROVIDER", "dev")

from fastapi.testclient import TestClient

from server.vutide_server import db, main, sms


class MembershipServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        os.environ["VUTIDE_SERVER_DB"] = str(Path(cls.folder.name) / "members.sqlite3")
        cls.client = TestClient(main.app)

    def setUp(self):
        # fresh database per test
        path = Path(os.environ["VUTIDE_SERVER_DB"])
        if path.exists():
            path.unlink()
        # capture the dev sms code from stdout
        self._codes = {}
        self._orig_send = sms.send_code

        def capture(phone):
            import secrets
            code = "".join(secrets.choice("0123456789") for _ in range(6))
            import time as _time
            con = db.connect()
            con.execute("INSERT OR REPLACE INTO verification_codes(phone,code,expires_at,attempts) VALUES(?,?,?,0)",
                        (phone, code, _time.time() + 300))
            con.commit()
            con.close()
            self._codes[phone] = code
            return True

        patcher = patch.object(sms, "send_code", capture)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _register(self, phone="13800000001", password="password123"):
        r = self.client.post("/api/auth/request_code", json={"phone": phone})
        self.assertEqual(r.status_code, 200)
        code = self._codes[phone]
        r = self.client.post("/api/auth/register",
                             json={"phone": phone, "code": code, "password": password})
        self.assertEqual(r.status_code, 200)
        return r.json()["token"]

    def _auth(self, token):
        return {"Authorization": "Bearer " + token}

    def test_register_login_and_quota_snapshot(self):
        token = self._register()
        r = self.client.get("/api/quota", headers=self._auth(token))
        self.assertEqual(r.status_code, 200)
        data = r.json()
        self.assertEqual(data["plan"], "试用版")
        self.assertEqual(data["daily_limit"], 50)
        self.assertFalse(data["exhausted"])
        # wrong password rejected
        r = self.client.post("/api/auth/login", json={"phone": "13800000001", "password": "wrong-password"})
        self.assertEqual(r.status_code, 401)

    def test_change_password_flow(self):
        # OneDesk 1:1（设置密码卡）：旧密码校验 + 新密码生效 + 首次可不填
        token = self._register(phone="13800000005", password="password123")
        auth = self._auth(token)
        # 有密码时必须携带旧密码
        r = self.client.post("/api/auth/change_password",
                             json={"old_password": "", "new_password": "newpassword9"},
                             headers=auth)
        self.assertEqual(r.status_code, 401)
        # 旧密码错误
        r = self.client.post("/api/auth/change_password",
                             json={"old_password": "wrongpass1", "new_password": "newpassword9"},
                             headers=auth)
        self.assertEqual(r.status_code, 401)
        # 正确修改 → 新密码可登录、旧密码失效
        r = self.client.post("/api/auth/change_password",
                             json={"old_password": "password123", "new_password": "newpassword9"},
                             headers=auth)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])
        r = self.client.post("/api/auth/login",
                             json={"phone": "13800000005", "password": "newpassword9"})
        self.assertEqual(r.status_code, 200)
        r = self.client.post("/api/auth/login",
                             json={"phone": "13800000005", "password": "password123"})
        self.assertEqual(r.status_code, 401)
        # 新密码过短被模型校验拒绝
        r = self.client.post("/api/auth/change_password",
                             json={"old_password": "newpassword9", "new_password": "short"},
                             headers=self._auth(
                                 self.client.post("/api/auth/login",
                                                  json={"phone": "13800000005",
                                                        "password": "newpassword9"}).json()["token"]))
        self.assertEqual(r.status_code, 422)

    def test_usage_idempotent_and_exhaustion(self):
        token = self._register()
        headers = self._auth(token)
        r = self.client.post("/api/usage", json={"client_msg_id": "aaaaaaaa1111", "count": 1}, headers=headers)
        self.assertTrue(r.json()["accepted"])
        self.assertEqual(r.json()["used_today"], 1)
        # same client_msg_id replayed must not double-charge
        r = self.client.post("/api/usage", json={"client_msg_id": "aaaaaaaa1111", "count": 1}, headers=headers)
        self.assertEqual(r.json()["used_today"], 1)
        # fill up to the trial limit (50)
        for i in range(49):
            self.client.post("/api/usage", json={"client_msg_id": f"bbbbbbbb{i:04d}", "count": 1}, headers=headers)
        r = self.client.post("/api/usage", json={"client_msg_id": "cccccccc0001", "count": 1}, headers=headers)
        self.assertFalse(r.json()["accepted"])
        self.assertTrue(r.json()["exhausted"])

    def test_shop_bind_respects_plan_limit(self):
        token = self._register()
        headers = self._auth(token)
        r = self.client.post("/api/shops/bind",
                             json={"platform": "douyin", "shop_id": "shop-aaaa"}, headers=headers)
        self.assertEqual(r.status_code, 200)
        # trial allows exactly one shop
        r = self.client.post("/api/shops/bind",
                             json={"platform": "pinduoduo", "shop_id": "shop-bbbb"}, headers=headers)
        self.assertEqual(r.status_code, 402)
        # unbind then bind the second one
        r = self.client.delete("/api/shops/douyin/shop-aaaa", headers=headers)
        self.assertEqual(r.status_code, 200)
        r = self.client.post("/api/shops/bind",
                             json={"platform": "pinduoduo", "shop_id": "shop-bbbb"}, headers=headers)
        self.assertEqual(r.status_code, 200)

    def test_admin_grant_upgrades_plan(self):
        token = self._register()
        headers = self._auth(token)
        r = self.client.post("/api/admin/grant",
                             json={"phone": "13800000001", "plan_id": "pro", "months": 1},
                             headers={"X-Admin-Key": "dev-admin-key"})
        self.assertEqual(r.status_code, 200)
        data = self.client.get("/api/quota", headers=headers).json()
        self.assertEqual(data["plan"], "专业版")
        self.assertEqual(data["daily_limit"], 1000)
        self.assertEqual(data["shop_limit"], 5)
        # wrong admin key rejected
        r = self.client.post("/api/admin/grant",
                             json={"phone": "13800000001", "plan_id": "pro", "months": 1},
                             headers={"X-Admin-Key": "bad"})
        self.assertEqual(r.status_code, 401)

    def test_invalid_token_rejected(self):
        r = self.client.get("/api/quota", headers=self._auth("not-a-token"))
        self.assertEqual(r.status_code, 401)

    def test_plan_order_full_flow(self):
        """套餐订单：创建（服务端价目）→ 列表 → 支付生效 → 额度快照升级。"""
        token = self._register()
        headers = self._auth(token)
        r = self.client.post("/api/orders",
                             json={"kind": "plan", "plan": "pro"}, headers=headers)
        self.assertEqual(r.status_code, 200)
        order = r.json()
        self.assertEqual(order["item"], "专业版")
        self.assertEqual(order["price"], "¥1699")   # 服务端价目，50% 价
        self.assertEqual(order["status"], "pending")
        # 客户端报价不可信：kind=plan 不接受任意 price 字段
        # 支付前额度不变（仍试用版）
        self.assertEqual(self.client.get("/api/quota", headers=headers).json()["plan"], "试用版")
        # 错误 admin key 不能确认支付
        r = self.client.post("/api/orders/%d/confirm_pay" % order["id"],
                             headers={**headers, "X-Admin-Key": "bad"})
        self.assertEqual(r.status_code, 401)
        # 确认支付 → 订单 paid → 订阅生效（专业版 50% 价目）
        r = self.client.post("/api/orders/%d/confirm_pay" % order["id"],
                             headers={**headers, "X-Admin-Key": "dev-admin-key"})
        self.assertEqual(r.status_code, 200)
        data = self.client.get("/api/quota", headers=headers).json()
        self.assertEqual(data["plan"], "专业版")
        self.assertEqual(data["daily_limit"], 685)
        self.assertEqual(data["shop_limit"], 99)  # 专业版无限店铺用 99 表示
        # 订单列表可见且状态 paid；重复确认幂等
        orders = self.client.get("/api/orders", headers=headers).json()["orders"]
        self.assertEqual(orders[0]["status"], "paid")
        r = self.client.post("/api/orders/%d/confirm_pay" % order["id"],
                             headers={**headers, "X-Admin-Key": "dev-admin-key"})
        self.assertTrue(r.json()["already_paid"])

    def test_custom_quota_order_flow(self):
        """自定义额度订单：金额 = 万次 × 50；支付后按 30 天摊日限额。"""
        token = self._register()
        headers = self._auth(token)
        r = self.client.post("/api/orders",
                             json={"kind": "custom_quota", "units_wan": 3}, headers=headers)
        self.assertEqual(r.status_code, 200)
        order = r.json()
        self.assertEqual(order["item"], "自定义额度 3 万次回复")
        self.assertEqual(order["price"], "¥150")
        # 非法数量拒绝
        r = self.client.post("/api/orders",
                             json={"kind": "custom_quota", "units_wan": 0}, headers=headers)
        self.assertEqual(r.status_code, 422)
        r = self.client.post("/api/orders",
                             json={"kind": "custom_quota", "units_wan": 2000}, headers=headers)
        self.assertEqual(r.status_code, 422)
        # 支付生效：不替换订阅，额度包在订阅上限上叠加（3 万次/30 天 = +1000/日）
        r = self.client.post("/api/orders/%d/confirm_pay" % order["id"],
                             headers={**headers, "X-Admin-Key": "dev-admin-key"})
        self.assertEqual(r.status_code, 200)
        data = self.client.get("/api/quota", headers=headers).json()
        self.assertEqual(data["plan"], "试用版")
        self.assertEqual(data["daily_limit"], 50 + 1000)

    def test_unknown_plan_rejected(self):
        token = self._register()
        r = self.client.post("/api/orders",
                             json={"kind": "plan", "plan": "vip_gold"},
                             headers=self._auth(token))
        self.assertEqual(r.status_code, 404)


class WechatPayNotifyTests(unittest.TestCase):
    """2026-11-15 微信支付接入：Native 下单 + 回调验签解密激活全链路。

    测试内自造两对 RSA 密钥模拟真实拓扑：A=商户（API 请求签名，本测试
    patch 掉 create_native 不真调微信），B=微信支付方（回调签名，服务端用
    B 公钥验签）。resource 用 APIv3 密钥 AES-256-GCM 加密——与服务端解密
    互为镜像，任何一端字段错误都会在这里暴露。
    """

    @classmethod
    def setUpClass(cls):
        import base64 as _b64
        import json as _json
        from cryptography.hazmat.primitives import hashes as _hashes
        from cryptography.hazmat.primitives.asymmetric import padding as _padding
        from cryptography.hazmat.primitives.ciphers.aead import AESGCM as _AESGCM
        cls.folder = tempfile.TemporaryDirectory()
        os.environ["VUTIDE_SERVER_DB"] = str(Path(cls.folder.name) / "members.sqlite3")
        cls.client = TestClient(main.app)
        cls._b64, cls._json = _b64, _json
        cls._padding, cls._hashes, cls._AESGCM = _padding, _hashes, _AESGCM
        # 两对测试密钥 + APIv3 密钥（32 字节）
        from cryptography.hazmat.primitives.asymmetric import rsa
        from cryptography.hazmat.primitives import serialization
        cls.merchant_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.wechat_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.merchant_pem = Path(cls.folder.name) / "apiclient_key.pem"
        cls.merchant_pem.write_bytes(cls.merchant_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption()))
        cls.pub_pem = Path(cls.folder.name) / "wxpub.pem"
        cls.pub_pem.write_bytes(cls.wechat_key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        cls.apiv3 = "0123456789abcdef0123456789abcdef"

    @classmethod
    def tearDownClass(cls):
        cls.folder.cleanup()

    def setUp(self):
        path = Path(os.environ["VUTIDE_SERVER_DB"])
        if path.exists():
            path.unlink()
        env = patch.dict(os.environ, {
            "VUTIDE_WXPAY_MCHID": "1900000001", "VUTIDE_WXPAY_APPID": "wx_test_appid",
            "VUTIDE_WXPAY_CERT_SERIAL": "TESTSERIAL001",
            "VUTIDE_WXPAY_PRIVATE_KEY_PATH": str(self.merchant_pem),
            "VUTIDE_WXPAY_APIV3_KEY": self.apiv3,
            "VUTIDE_WXPAY_NOTIFY_URL": "https://api.example.com/api/wechat/notify",
            "VUTIDE_WXPAY_PUBLIC_KEY_PATH": str(self.pub_pem),
            "VUTIDE_WXPAY_PUBLIC_KEY_ID": "PUB_KEY_ID_TEST001",
        })
        env.start()
        self.addCleanup(env.stop)

    def _create_order(self, token):
        r = self.client.post("/api/orders", json={"kind": "plan", "plan": "light"},
                             headers=self._auth(token))
        self.assertEqual(r.status_code, 200)
        return r.json()

    def _signed_notify(self, order, *, amount=None, out_trade_no=None,
                       trade_state="SUCCESS", tamper=False):
        """构造微信回调报文：AES-GCM resource + Wechatpay 签名头。"""
        import time as _time
        import uuid as _uuid
        out_trade_no = out_trade_no or order["out_trade_no"]
        resource_payload = self._json.dumps({
            "out_trade_no": out_trade_no, "trade_state": trade_state,
            "transaction_id": "wx_txn_" + _uuid.uuid4().hex[:8],
            "amount": {"total": amount if amount is not None
                       else int(round(float(str(order["price"]).lstrip("¥")) * 100))},
            "payer": {"openid": "o_test"},
        }).encode("utf-8")
        nonce = _uuid.uuid4().hex[:12]
        ciphertext = self._AESGCM(self.apiv3.encode()).encrypt(
            nonce.encode(), resource_payload, b"transaction")
        envelope = self._json.dumps({"resource": {
            "ciphertext": self._b64.b64encode(ciphertext).decode(),
            "nonce": nonce, "associated_data": "transaction"}}).encode("utf-8")
        timestamp, header_nonce = str(int(_time.time())), _uuid.uuid4().hex
        message = f"{timestamp}\n{header_nonce}\n".encode() + envelope + b"\n"
        signature = self.wechat_key.sign(message, self._padding.PKCS1v15(),
                                         self._hashes.SHA256())
        headers = {"Wechatpay-Timestamp": timestamp, "Wechatpay-Nonce": header_nonce,
                   "Wechatpay-Serial": "PUB_KEY_ID_TEST001",
                   "Wechatpay-Signature": self._b64.b64encode(signature).decode()}
        if tamper:
            headers["Wechatpay-Signature"] = self._b64.b64encode(b"bad" * 100).decode()
        return self.client.post("/api/wechat/notify", content=envelope, headers=headers)

    def _auth(self, token):
        return {"Authorization": "Bearer " + token}

    def _register_with_sms(self, phone="13800000001"):
        # WechatPayNotifyTests 需要自己的验证码捕获（setUp 未装 sms patch）。
        # 先 request_code 再预置验证码行覆盖——send_code 会写随机码，预置必须
        # 在其后才能被 check_code 命中。
        import secrets
        import time as _time
        r = self.client.post("/api/auth/request_code", json={"phone": phone})
        self.assertEqual(r.status_code, 200)
        code = "".join(secrets.choice("0123456789") for _ in range(6))
        con = db.connect()
        con.execute("INSERT OR REPLACE INTO verification_codes(phone,code,expires_at,attempts)"
                    " VALUES(?,?,?,0)", (phone, code, _time.time() + 300))
        con.commit()
        con.close()
        r = self.client.post("/api/auth/register",
                             json={"phone": phone, "code": code, "password": "password123"})
        self.assertEqual(r.status_code, 200)
        return r.json()["token"]

    def test_order_without_gateway_config_has_no_code_url(self):
        # 通道未配置（env 缺失）时订单保持 pending 且无 code_url——客户端
        # 落"联系客服"文案，绝不静默伪装已开通支付。
        env = patch.dict(os.environ, {"VUTIDE_WXPAY_MCHID": ""})
        env.start()
        self.addCleanup(env.stop)
        token = self._register_with_sms()
        order = self._create_order(token)
        self.assertNotIn("code_url", order)
        self.assertEqual(order["status"], "pending")

    def test_native_order_returns_code_url_and_callback_activates(self):
        token = self._register_with_sms()
        with patch.object(main.wxpay, "create_native",
                          return_value="weixin://wxpay/bizpayurl?pr=test"):
            order = self._create_order(token)
        self.assertEqual(order["code_url"], "weixin://wxpay/bizpayurl?pr=test")
        self.assertEqual(order["status"], "pending")
        # 回调激活：验签→解密→金额核对→幂等激活→订阅生效。
        r = self._signed_notify(order)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"code": "SUCCESS"})
        detail = self.client.get("/api/orders/%d" % order["id"],
                                 headers=self._auth(token)).json()
        self.assertEqual(detail["status"], "paid")
        data = self.client.get("/api/quota", headers=self._auth(token)).json()
        self.assertEqual(data["daily_limit"], 333)  # 轻享版 1W 次/30 天
        # 订单归属校验：其他用户查不到该订单。
        other = self._register_with_sms(phone="13800000002")
        r = self.client.get("/api/orders/%d" % order["id"], headers=self._auth(other))
        self.assertEqual(r.status_code, 404)

    def test_callback_idempotent_tamper_and_amount_mismatch(self):
        token = self._register_with_sms()
        with patch.object(main.wxpay, "create_native",
                          return_value="weixin://wxpay/bizpayurl?pr=test"):
            order = self._create_order(token)
        # 签名被篡改 → 401，订单保持 pending。
        r = self._signed_notify(order, tamper=True)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.client.get("/api/orders/%d" % order["id"],
                                         headers=self._auth(token)).json()["status"], "pending")
        # 金额不符 → 400（防篡改），订单仍 pending。
        r = self._signed_notify(order, amount=1)
        self.assertEqual(r.status_code, 400)
        # 正确回调 → paid；同一回调重放 → 幂等 SUCCESS，订阅只有一条。
        self.assertEqual(self._signed_notify(order).status_code, 200)
        self.assertEqual(self._signed_notify(order).json(), {"code": "SUCCESS"})
        con = db.connect()
        try:
            # 幂等正确态：注册赠送 trial + 订单激活 light 各一条——重放不得
            # 再插 light 订阅。
            subs = con.execute("SELECT COUNT(*) n FROM subscriptions WHERE user_id="
                               "(SELECT id FROM users WHERE phone='13800000001')"
                               " AND plan_id='light'").fetchone()
            self.assertEqual(subs["n"], 1)
        finally:
            con.close()

    def test_non_success_state_does_not_activate(self):
        token = self._register_with_sms()
        with patch.object(main.wxpay, "create_native",
                          return_value="weixin://wxpay/bizpayurl?pr=test"):
            order = self._create_order(token)
        r = self._signed_notify(order, trade_state="NOTPAY")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(self.client.get("/api/orders/%d" % order["id"],
                                         headers=self._auth(token)).json()["status"], "pending")

    def test_out_trade_no_format_is_wechat_compatible(self):
        # 微信 out_trade_no 约束：6-32 位、字母数字-_|*。订单号前缀可追溯。
        token = self._register_with_sms()
        with patch.object(main.wxpay, "create_native",
                          return_value="weixin://wxpay/bizpayurl?pr=test") as mock:
            order = self._create_order(token)
        out_trade_no = mock.call_args.args[0]
        self.assertLessEqual(len(out_trade_no), 32)
        self.assertGreaterEqual(len(out_trade_no), 6)
        self.assertIn("wx", out_trade_no)
        self.assertTrue(order["id"] >= 1)


if __name__ == "__main__":
    unittest.main()
