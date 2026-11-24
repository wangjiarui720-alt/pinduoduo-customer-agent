"""Existing outbound replies explain a safe skip without changing eligibility."""
import copy
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests import test_native_auto_reply as base


NOTICE = "已检测到店铺侧后续回复，本轮跳过以免重复；继续等待新消息"


class OutboundNoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base.NativeAutoReplyTests.setUpClass()

    def setUp(self):
        self.fixture = base.NativeAutoReplyTests()
        self.fixture.setUp()
        self.fixture.arm_and_baseline(self.fixture.b)

    def tearDown(self):
        self.fixture.engine.assert_not_called()
        self.assertEqual(self.fixture.transport.sends, [])
        self.fixture.tearDown()

    def outgoing(self):
        raw = base.snapshot(self.fixture.b, "baseline", "PRIVATE_QUESTION", outgoing="PRIVATE_REPLY")
        raw["account_identity_verified"] = True
        raw["account_state"] = {"login_expired": False, "network_error": False}
        return raw

    def observe(self, raw):
        self.fixture.controller.tick()
        self.fixture.transport.respond(self.fixture.b["session_id"], raw)
        return self.fixture.statuses[-1]

    def test_verified_outbound_explains_skip_without_generating_or_sending(self):
        sid = self.fixture.b["session_id"]
        before = self.fixture.registry.path.read_bytes()
        _, kind, text = self.observe(self.outgoing())
        self.assertEqual((kind, text), ("SKIPPED", NOTICE))
        self.assertEqual(self.fixture.core.last_outcomes[sid].reason, "message_not_eligible")
        current = self.fixture.core._latest[sid]
        # 2026-11-25 权威语义：is_latest 拆分为纯视口判定（视口正常=True），
        # 尾部成分（店铺侧后续回复）保留在 is_unreplied=False。
        self.assertTrue(current.is_latest)
        self.assertFalse(current.is_unreplied)
        self.assertTrue(self.fixture.controller.is_enabled(sid))
        self.assertEqual(self.fixture.registry.path.read_bytes(), before)
        self.assertNotIn("PRIVATE_", text)
        self.assertNotIn("机器人", text)

    def test_unverified_or_incomplete_frames_do_not_claim_an_outbound_reply(self):
        incoming = base.snapshot(self.fixture.b, "baseline", "PRIVATE_QUESTION")
        incoming.update(replyable=False, account_identity_verified=True,
                        account_state={"login_expired": False, "network_error": False})
        changes = [("incoming_but_not_replyable", incoming)]
        for name, fields in (("not_at_tail", {"at_latest": False}),
                             ("account_unverified", {"account_identity_verified": False}),
                             ("render_pending", {"render_pending": True}),
                             ("identity_unverified", {"diagnostics": ["IDENTITY_UNVERIFIED"]})):
            raw = self.outgoing()
            raw.update(fields)
            changes.append((name, raw))
        wrong = self.outgoing()
        wrong["messages"][-1]["conversation_id"] = "PRIVATE_OTHER_CONVERSATION"
        changes.append(("cross_conversation", wrong))
        for name, raw in changes:
            with self.subTest(name=name):
                _, _, text = self.observe(copy.deepcopy(raw))
                self.assertNotEqual(text, NOTICE)
                self.assertNotIn("店铺侧后续回复", text)


if __name__ == "__main__":
    unittest.main()
