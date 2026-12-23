"""Synthetic source + owned focus + real scheduler/reply core; no live account."""
import copy
import unittest

from tests import test_reception_store_runtime as runtime_fixtures
from core.reception_auto_reply import DEFAULT_FALLBACK_REPLY
from tests.test_reception_store_focus import RecordingPage
from ui.reception_store_focus import OwnedStoreFocusAdapter
from ui.reception_store_runtime import SOURCE_CAPABILITY_V3


class ContinuousCustomerReceptionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime_fixtures.ReceptionStoreRuntimeTests.setUpClass()

    def setUp(self):
        self.case = runtime_fixtures.ReceptionStoreRuntimeTests(
            "test_default_off_and_exact_verified_capability_required_without_fallback")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.f = self.case.fixture
        self.sid = self.case.sid
        self.page = RecordingPage(self.f.browser.profile)
        self.f.browser.view.owned_page = self.page
        self.focus = OwnedStoreFocusAdapter(self.f.host, controller=self.case.controller,
            scope_provider=self.case.source.current_scope, clock=lambda: self.f.now,
            autostart=False)
        self.addCleanup(self.focus.dispose)
        self.case.runtime.focus_adapter = self.focus
        self.case.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.case.source.on_start = self.case.emit_sdk_cut
        self.assertTrue(self.case.runtime.enable(self.sid, True)["ready"])
        self.expected_sends = []
        original_send = self.f.transport.send

        def record_send(page, session, profile, expected, text, callback):
            self.expected_sends.append(copy.deepcopy(expected))
            original_send(page, session, profile, expected, text, callback)

        self.f.transport.send = record_send

    def raw(self, name, target, *, outgoing=None):
        raw = self.case.case.cut_raw(name, target, outgoing=outgoing)
        if outgoing is not None:
            receipt = "official-out-" + name
            raw["messages"][-1]["message_id"] = receipt
            raw["baseline"]["message_ids"][-1] = receipt
            raw["baseline"]["latest_message_id"] = receipt
            raw["baseline"]["model_message_ids"][-1] = receipt
            raw["baseline"]["tail_server_id"] = receipt
        return raw

    def focus_target(self, name, target, sequence, *, stale_action=None):
        self.case.emit_sdk_event(self.sid, self.case.token,
            name=name, target=target, registration_sequence=sequence)
        self.case.runtime.tick()
        # StoreProductionNativeAutoReplyController 默认 sdk_target_mode=True：
        # 焦点请求直接派发 owned-model READ（无选择 ACTION 脚本），一次读取
        # 即可证明目标；迟到的旧回调会被退役 pending 幂等忽略。
        callback = self.page.commands[-1][1]
        if stale_action is not None:
            count = len(self.page.commands)
            stale_action({"schema_version": 1, "status": "BLOCKED", "invoked": False,
                "can_send": False, "reason": "FOCUS_CURRENT_PAGE_UNVERIFIED"})
            self.assertEqual(len(self.page.commands), count)
            self.assertEqual(self.focus.metadata(self.sid)["last_action_result"],
                {"status": "SDK_TARGET_READ", "invoked": False})
        self.page.respond(self.raw(name, target))
        self.assertTrue(self.case.runtime.metadata(self.sid)["in_flight"])
        self.f.transport.respond(self.sid, self.raw(name, target))
        self.case.case.wait_prepared()
        return callback

    def confirm_target(self, name, target, outgoing="synthetic safe candidate"):
        before = len(self.f.transport.sends)
        self.f.transport.respond(self.sid, self.raw(name, target))
        self.assertEqual(len(self.f.transport.sends), before + 1)
        self.f.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.case.controller.tick()
        self.f.transport.respond(self.sid, self.raw(name, target, outgoing=outgoing))
        self.case.case.wait_idle()
        self.assertTrue(self.case.runtime.metadata(self.sid)["ready"])
        self.assertFalse(self.case.runtime.metadata(self.sid)["in_flight"])

    def test_a_b_a_uses_fresh_official_target_each_time_and_ignores_late_old_focus(self):
        old_action = self.focus_target("a-first", "A", 11)
        self.confirm_target("a-first", "A")
        self.f.now += 0.2
        self.focus_target("b-first", "B", 12, stale_action=old_action)
        self.confirm_target("b-first", "B")
        self.f.now += 0.2
        self.focus_target("a-return", "A", 13, stale_action=old_action)
        self.confirm_target("a-return", "A")
        self.assertEqual(self.f.engine.await_count, 3)
        self.assertEqual(len(self.f.transport.sends), 3)
        self.assertEqual([(raw["identity"]["customer_id"],
            raw["identity"]["conversation_id"], raw["latest_inbound"]["message_id"])
            for raw in self.expected_sends], [
                ("buyer-A", "conversation-A", "a-first"),
                ("buyer-B", "conversation-B", "b-first"),
                ("buyer-A", "conversation-A", "a-return")])

    def test_jve_rejection_for_b_falls_back_and_a_can_continue_with_new_event(self):
        # JEV 仅提供建议，从不是发送门禁（ui/reception_auto_reply 生成层注释）：
        # engine 对 B 给出 jev_rejected 时走兜底回复保证回复率，A 的新事件继续正常发送。
        self.focus_target("a-first", "A", 11)
        self.confirm_target("a-first", "A")
        self.f.engine.return_value = {"text": "synthetic rejected candidate", "jev_available": True,
            "may_auto_send": False, "reason": "jev_rejected", "verdict_summary": "synthetic gate only"}
        self.focus_target("b-review", "B", 12)
        self.confirm_target("b-review", "B", outgoing=DEFAULT_FALLBACK_REPLY)
        self.case.case.wait_idle()
        self.assertEqual(len(self.f.transport.sends), 2)
        self.assertTrue(self.case.runtime.metadata(self.sid)["ready"])
        self.assertFalse(self.case.runtime.metadata(self.sid)["in_flight"])
        self.f.engine.return_value = {"text": "synthetic safe candidate", "jev_available": True,
            "may_auto_send": True, "reason": "ready", "verdict_summary": "synthetic gate only"}
        self.focus_target("a-return", "A", 13)
        self.confirm_target("a-return", "A")
        self.assertEqual(self.f.engine.await_count, 3)
        self.assertEqual([raw["latest_inbound"]["message_id"] for raw in self.expected_sends],
            ["a-first", "b-review", "a-return"])


def setUpModule():
    # 合成状态机套件与真实凭据/网络/真实 config 解耦：会员配额与营业时间门禁
    # 一律放行（先例：test_native_auto_reply 2026-11-09，网络故障下 fail-closed
    # 门禁把 prepare 全部 CANCELLED 成 quota_exhausted，与被测行为无关）。
    from unittest.mock import patch
    from core.reception_auto_reply import ReceptionAutoReply

    def _allow(*_args, **_kwargs):
        return None

    for _gate in ("_quota_block_reason", "_business_hours_block_reason"):
        _p = patch.object(ReceptionAutoReply, _gate, staticmethod(_allow))
        _p.start()
        unittest.addModuleCleanup(_p.stop)
    # JEV 拒绝兜底回复默认走 DEFAULT_FALLBACK_REPLY（"好的，收到～"）；隔离本机
    # config.json 的 global_fallback.content（实测被配成「您好，已收到您的消息…」），
    # 否则兜底文本与测试期望的 outgoing 对不上、SENT 回执无法确认、in_flight 卡住。
    _p = patch("core.shop_fallback_config.clarification_text", return_value="")
    _p.start()
    unittest.addModuleCleanup(_p.stop)
