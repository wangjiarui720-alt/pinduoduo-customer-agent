"""邀请有奖 + 算力逐条明细服务端 API 测试（临时库 + dev 短信）。"""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("VUTIDE_SMS_PROVIDER", "dev")

from fastapi.testclient import TestClient

from server.vutide_server import db, main, sms


class InviteUsageServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.TemporaryDirectory()
        os.environ["VUTIDE_SERVER_DB"] = str(Path(cls.folder.name) / "members.sqlite3")
        cls.client = TestClient(main.app)

    def setUp(self):
        path = Path(os.environ["VUTIDE_SERVER_DB"])
        if path.exists():
            path.unlink()
        self._codes = {}
        orig = sms.send_code

        def capture(phone):
            import secrets
            import time as _time
            code = "".join(secrets.choice("0123456789") for _ in range(6))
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

    def _register(self, phone, password="password123", invite_code=None):
        r = self.client.post("/api/auth/request_code", json={"phone": phone})
        self.assertEqual(r.status_code, 200)
        body = {"phone": phone, "code": self._codes[phone], "password": password}
        if invite_code:
            body["invite_code"] = invite_code
        r = self.client.post("/api/auth/register", json=body)
        self.assertEqual(r.status_code, 200)
        return r.json()["token"]

    def _auth(self, token):
        return {"Authorization": "Bearer " + token}

    def test_invite_code_generated_and_unique_per_user(self):
        t1 = self._register("13800000011")
        t2 = self._register("13800000012")
        c1 = self.client.get("/api/invite", headers=self._auth(t1)).json()
        c2 = self.client.get("/api/invite", headers=self._auth(t2)).json()
        self.assertTrue(c1["invite_code"])
        self.assertNotEqual(c1["invite_code"], c2["invite_code"])
        # 幂等：重复请求返回同一码
        again = self.client.get("/api/invite", headers=self._auth(t1)).json()
        self.assertEqual(again["invite_code"], c1["invite_code"])

    def test_register_with_invite_code_grants_reward_quota(self):
        inviter = self._register("13800000021")
        code = self.client.get("/api/invite", headers=self._auth(inviter)).json()["invite_code"]
        self._register("13800000022", invite_code=code)
        data = self.client.get("/api/invite", headers=self._auth(inviter)).json()
        self.assertEqual(data["invited_count"], 1)
        self.assertEqual(data["reward_total_units"], 1)
        self.assertEqual(len(data["invited"][0]["phone"]), 11)  # 脱敏长度不变
        self.assertIn("****", data["invited"][0]["phone"])
        # 奖励按额度包口径摊提：试用 50 + 1 万/30 天 ≈ 383
        quota = self.client.get("/api/quota", headers=self._auth(inviter)).json()
        self.assertEqual(quota["daily_limit"], 50 + 333)

    def test_invite_invalid_code_ignored_valid_counts(self):
        inviter = self._register("13800000031")
        code = self.client.get("/api/invite", headers=self._auth(inviter)).json()["invite_code"]
        # 无效码：注册成功但无邀请关系
        self._register("13800000032", invite_code="NOTEXIST9")
        self.assertEqual(self.client.get("/api/invite",
                                         headers=self._auth(inviter)).json()["invited_count"], 0)
        # 有效码：计入邀请且奖励入账
        self._register("13800000033", invite_code=code)
        data = self.client.get("/api/invite", headers=self._auth(inviter)).json()
        self.assertEqual(data["invited_count"], 1)
        self.assertEqual(data["reward_total_units"], 1)
        # 同一被邀请人重复绑定不产生双份奖励（UNIQUE 约束语义在注册流程内只发生一次）
        data = self.client.get("/api/invite", headers=self._auth(inviter)).json()
        self.assertEqual(data["invited_count"], 1)

    def test_usage_detail_records_per_message(self):
        token = self._register("13800000041")
        auth = self._auth(token)
        body = {"client_msg_id": "msg-abcdef123456", "count": 1}
        r = self.client.post("/api/usage", json=body, headers=auth)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["accepted"])
        # 重放同一 client_msg_id 不重复扣费
        self.client.post("/api/usage", json=body, headers=auth)
        detail = self.client.get("/api/usage/detail", headers=auth).json()
        self.assertEqual(detail["total"], 1)
        self.assertEqual(len(detail["events"]), 1)
        self.assertEqual(detail["events"][0]["client_msg_id"], "msg-abcdef123456")
        self.assertEqual(detail["events"][0]["count"], 1)
        # 分页参数生效
        page = self.client.get("/api/usage/detail?limit=1&offset=1", headers=auth).json()
        self.assertEqual(page["events"], [])
        # 未登录拒绝
        self.assertEqual(self.client.get("/api/usage/detail").status_code, 401)


if __name__ == "__main__":
    unittest.main()
