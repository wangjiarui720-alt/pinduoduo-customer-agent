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


if __name__ == "__main__":
    unittest.main()
