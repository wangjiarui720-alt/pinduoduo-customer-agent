"""JevGate 决策门禁测试（mock JevClient，不发起真实网络请求）。"""
import asyncio
import math
import os
import unittest
from unittest import mock

from Agent.CustomerAgent.custom.jev_client import JevAnswer
from Agent.CustomerAgent.custom.jev_gate import JevGate, JevVerdict


class FakeJevClient:
    """可编程假客户端：构造 JevAnswer 字典，不联网。"""

    def __init__(self, answers=None, enabled=True, api_key="sk-test"):
        self.answers = answers or {}
        self.enabled = enabled
        self.api_key = api_key
        self.calls = []

    async def decide(self, state, questions, model=None):
        self.calls.append((state, questions))
        return self.answers


def make_answers(*, intent="shipping", intent_conf=0.8, auto=0.9, anger=0.2, risk=0.1):
    return {
        "intent": JevAnswer("intent", "choice", choice=intent, probabilities={}, confidence=intent_conf),
        "can_auto_reply": JevAnswer("can_auto_reply", "noul", noul=auto),
        "anger": JevAnswer("anger", "score", score=anger, legend=["平静", "不满", "愤怒"]),
        "refund_risk": JevAnswer("refund_risk", "noul", noul=risk),
    }


class JevGateEvaluateTests(unittest.TestCase):
    def test_disabled_by_default(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            gate = JevGate()
        self.assertFalse(gate.enabled)
        verdict = asyncio.get_event_loop().run_until_complete(
            gate.evaluate(source_text="能拍下吗")
        )
        self.assertFalse(verdict.available)
        self.assertEqual(verdict.error, "disabled")

    def test_empty_source(self):
        with mock.patch.dict(os.environ, {"PDD_JEV_ENABLED": "1", "TYPESAFE_API_KEY": "k"}, clear=True):
            gate = JevGate(client=FakeJevClient())
        verdict = asyncio.get_event_loop().run_until_complete(
            gate.evaluate(source_text="   ")
        )
        self.assertFalse(verdict.available)
        self.assertEqual(verdict.error, "empty_source")

    def test_evaluates_and_parses(self):
        fake = FakeJevClient(answers=make_answers())
        with mock.patch.dict(os.environ, {"PDD_JEV_ENABLED": "1", "TYPESAFE_API_KEY": "k"}, clear=True):
            gate = JevGate(client=fake)
        verdict = asyncio.get_event_loop().run_until_complete(
            gate.evaluate(
                source_text="能拍下就有货吗？多久发货",
                candidate_reply="现货，付款后48小时内发出。",
                policy="现货48小时发",
                shop_name="姿兰服饰女装店",
            )
        )
        self.assertTrue(verdict.available)
        self.assertEqual(verdict.intent, "shipping")
        self.assertAlmostEqual(verdict.intent_conf, 0.8)
        self.assertAlmostEqual(verdict.can_auto_reply, 0.9)
        self.assertAlmostEqual(verdict.anger, 0.2)
        self.assertAlmostEqual(verdict.refund_risk, 0.1)
        self.assertEqual(len(fake.calls), 1)
        state = fake.calls[0][0]
        self.assertIn("message", state)
        self.assertEqual(state["policy"], "现货48小时发")
        self.assertEqual(state["candidate_reply"], "现货，付款后48小时内发出。")
        self.assertEqual(state["shop"], "姿兰服饰女装店")

    def test_failure_degrades_conservatively(self):
        class BoomClient(FakeJevClient):
            async def decide(self, state, questions, model=None):
                raise RuntimeError("boom")

        with mock.patch.dict(os.environ, {"PDD_JEV_ENABLED": "1", "TYPESAFE_API_KEY": "k"}, clear=True):
            gate = JevGate(client=BoomClient())
        verdict = asyncio.get_event_loop().run_until_complete(
            gate.evaluate(source_text="你好")
        )
        self.assertFalse(verdict.available)
        self.assertEqual(verdict.error, "RuntimeError")


class JevGateMayAutoSendTests(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"PDD_JEV_ENABLED": "1", "TYPESAFE_API_KEY": "k"}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)

    def _gate(self, **kwargs):
        fake = FakeJevClient(answers=make_answers(**kwargs))
        return JevGate(client=fake)

    def _ok_verdict(self, **kwargs):
        fake = FakeJevClient(answers=make_answers(**kwargs))
        loop = asyncio.new_event_loop()
        try:
            verdict = loop.run_until_complete(
                JevGate(client=fake).evaluate(source_text="能拍下吗")
            )
        finally:
            loop.close()
        return verdict

    def test_auto_send_disabled_blocks(self):
        ok, reason = JevGate().may_auto_send(self._ok_verdict(), auto_send=False)
        self.assertFalse(ok)
        self.assertEqual(reason, "auto_send_disabled")

    def test_unavailable_blocks(self):
        ok, reason = JevGate().may_auto_send(JevVerdict(available=False), auto_send=True)
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("jev_unavailable"))

    def test_risk_intent_blocks(self):
        verdict = self._ok_verdict(intent="refund", risk=0.9)
        ok, reason = JevGate().may_auto_send(verdict, auto_send=True)
        self.assertFalse(ok)
        self.assertEqual(reason, "risk_intent:refund")

    def test_low_auto_reply_blocks(self):
        verdict = self._ok_verdict(auto=0.5)
        ok, reason = JevGate().may_auto_send(verdict, auto_send=True)
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("low_auto_reply"))

    def test_angry_blocks(self):
        verdict = self._ok_verdict(anger=1.5)
        ok, reason = JevGate().may_auto_send(verdict, auto_send=True)
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("angry_customer"))

    def test_low_intent_conf_blocks(self):
        verdict = self._ok_verdict(intent_conf=0.4)
        ok, reason = JevGate().may_auto_send(verdict, auto_send=True)
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("low_intent_conf"))

    def test_all_pass_allows(self):
        ok, reason = JevGate().may_auto_send(self._ok_verdict(), auto_send=True)
        self.assertTrue(ok)
        self.assertEqual(reason, "ok")

    def test_high_refund_risk_blocks_even_for_non_risk_intent(self):
        verdict = self._ok_verdict(risk=0.21)
        ok, reason = JevGate().may_auto_send(verdict, auto_send=True)
        self.assertFalse(ok)
        self.assertEqual(reason, "high_refund_risk:0.21")

    def test_auto_0_75_now_passes_after_threshold_relaxed(self):
        # 阈值已从 0.80 放宽到 0.70：0.75 的自动回复置信度应放行。
        verdict = self._ok_verdict(auto=0.75)
        ok, reason = JevGate().may_auto_send(verdict, auto_send=True)
        self.assertTrue(ok, reason)
        self.assertEqual(reason, "ok")

    def test_auto_0_65_still_blocks(self):
        # 低于新阈值 0.70 仍应拦截。
        verdict = self._ok_verdict(auto=0.65)
        ok, reason = JevGate().may_auto_send(verdict, auto_send=True)
        self.assertFalse(ok)
        self.assertTrue(reason.startswith("low_auto_reply"))

    def test_user_threshold_0_70_boundary(self):
        for probability, expected in ((0.6999, False), (0.70, True), (0.79, True)):
            with self.subTest(probability=probability):
                allowed, _ = JevGate().may_auto_send(self._ok_verdict(auto=probability), auto_send=True)
                self.assertIs(allowed, expected)

    def test_missing_required_answer_fails_closed(self):
        verdict = JevVerdict(
            available=True,
            intent="shipping",
            intent_conf=0.9,
            can_auto_reply=0.95,
            anger=0.0,
            refund_risk=None,
        )
        ok, reason = JevGate().may_auto_send(verdict, auto_send=True)
        self.assertFalse(ok)
        self.assertEqual(reason, "missing_refund_risk")

    def test_unknown_intent_fails_closed(self):
        verdict = self._ok_verdict(intent="new_intent")
        ok, reason = JevGate().may_auto_send(verdict, auto_send=True)
        self.assertFalse(ok)
        self.assertEqual(reason, "unknown_intent:'new_intent'")

    def test_nan_and_out_of_range_values_fail_closed(self):
        for field, value, expected in (
            ("intent_conf", math.nan, "invalid_intent_conf"),
            ("can_auto_reply", math.inf, "invalid_can_auto_reply"),
            ("refund_risk", 1.1, "invalid_refund_risk"),
            ("anger", -0.1, "invalid_anger"),
        ):
            verdict = self._ok_verdict()
            setattr(verdict, field, value)
            ok, reason = JevGate().may_auto_send(verdict, auto_send=True)
            self.assertFalse(ok, field)
            self.assertEqual(reason, expected, field)

    def test_summary_tolerates_missing_values(self):
        summary = JevVerdict(available=True, intent="shipping").summary
        self.assertIn("intent=shipping(?)", summary)
        self.assertIn("refund_risk=?", summary)


if __name__ == "__main__":
    unittest.main()
