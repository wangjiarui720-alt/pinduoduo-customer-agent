# -*- coding: utf-8 -*-
"""回复方法链测试：通道/文案降级 + 防刷屏护栏（全离线，不发真消息）。"""

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from core.reception_reply_methods import (
    RESULT_FAILED,
    RESULT_SENT,
    ChannelResult,
    NeutralFallbackCopyProvider,
    PlatformComfortCopyProvider,
    ReplyChannelProvider,
    ReplyMethodPlanner,
    make_channel_provider,
)
from core.reception_reply_obligation import OfficialPendingSignal, ReplyObligationLedger

NOW = 1_764_000_000.0


class FakeClock:
    def __init__(self, start=NOW):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


def new_signal(conversation="conv-a", message="m-1"):
    return OfficialPendingSignal(
        platform="douyin", shop_id="158880699", conversation_key=conversation,
        signal_type="session_unread", observed_at=NOW, message_key=message,
    )


def sdk_channel(name="sdk_send_text", available=True, result=None, calls=None):
    def send(ctx, text):
        if calls is not None:
            calls.append((name, text))
        return result or ChannelResult(status=RESULT_SENT, outgoing_message_id="oid-1")

    return ReplyChannelProvider(
        name, lambda ctx: available and getattr(ctx, "sdk_ready", False), send)


def ai_copy(text="这款是涤纶面料"):
    def produce(ctx):
        return text
    from core.reception_reply_methods import AiReplyCopyProvider
    return AiReplyCopyProvider(prepare_fn=produce)


def planner_with(ledger, clock, *, channels=None, copies=None, **overrides):
    params = dict(
        channels=channels or [sdk_channel(), _always_dom(), _always_cdp()],
        copy_providers=copies,
        clock=clock,
    )
    params.update(overrides)
    return ReplyMethodPlanner(ledger, **params)


def _always_dom():
    return make_channel_provider(
        "dom_enter", lambda ctx: True,
        lambda ctx, text: ChannelResult(status=RESULT_SENT, outgoing_message_id="dom-1"))


def _always_cdp():
    return make_channel_provider(
        "cdp", lambda ctx: True,
        lambda ctx, text: ChannelResult(status=RESULT_SENT, outgoing_message_id="cdp-1"))


class MethodPlannerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.ledger = ReplyObligationLedger(Path(self._tmp.name) / "obligations.sqlite3")
        self.clock = FakeClock()
        self.key = self.ledger.upsert_signal(new_signal(), now=NOW)

    def tearDown(self):
        self._tmp.cleanup()

    def ctx(self, **kw):
        base = dict(ai_reply="涤纶面料回复", source_text="", shop_id="158880699",
                    customer_uid="buyer-1", sdk_ready=True)
        base.update(kw)
        return SimpleNamespace(**base)

    # ------------------------------------------------------------------
    # 通道链降级

    def test_channel_chain_prefers_sdk_then_falls_back(self):
        calls = []
        planner = planner_with(self.ledger, self.clock,
                               channels=[sdk_channel(available=False, calls=calls),
                                         _always_dom()])
        plan = planner.plan(self.key, self.ctx())
        self.assertIsNotNone(plan)
        self.assertEqual(plan.channel_name, "dom_enter")

        ledger2 = ReplyObligationLedger(self.ledger.path)
        key2 = ledger2.upsert_signal(new_signal("conv-b"), now=NOW)
        planner2 = planner_with(ledger2, self.clock,
                                channels=[sdk_channel(available=True, calls=calls)])
        plan2 = planner2.plan(key2, self.ctx())
        self.assertEqual(plan2.channel_name, "sdk_send_text")

    def test_no_available_channel_returns_none(self):
        with self.assertRaises(ValueError):
            ReplyMethodPlanner(self.ledger, channels=[], clock=self.clock)
        # 全部通道不可用
        planner2 = ReplyMethodPlanner(
            self.ledger,
            channels=[sdk_channel(available=False)],
            copy_providers=[ai_copy()],
            clock=self.clock,
        )
        self.assertIsNone(planner2.plan(self.key, self.ctx(sdk_ready=False)))

    # ------------------------------------------------------------------
    # 文案链降级

    def test_copy_chain_ai_then_comfort_then_fallback(self):
        calls = []
        comfort_hit = []

        def fake_comfort(ctx):
            comfort_hit.append(True)
            return "您好，这边关注到平台提示，会尽快为您处理～"

        copies = [
            ai_copy(""),  # AI 层放弃
            ReplyCopyProviderStub("platform_comfort", fake_comfort),
            NeutralFallbackCopyProvider(),
        ]
        planner = planner_with(self.ledger, self.clock,
                               channels=[sdk_channel(calls=calls)], copies=copies)
        plan = planner.plan(self.key, self.ctx())
        self.assertEqual(plan.copy_name, "platform_comfort")

    def test_fingerprint_guard_skips_recent_duplicate_copy(self):
        calls = []
        planner = planner_with(self.ledger, self.clock,
                               channels=[sdk_channel(calls=calls)], copies=[ai_copy()])
        plan = planner.plan(self.key, self.ctx())
        result = planner.execute(plan, self.ctx())
        self.assertEqual(result.status, RESULT_SENT)

        # 同一义务完成后再收到官方信号 → 重新 open，同文案在窗口内被护栏拒绝
        self.ledger.complete(self.key, evidence="platform_confirmed", now=self.clock.now)
        self.clock.advance(60)
        self.ledger.upsert_signal(new_signal(message="m-2"), now=self.clock.now)
        plan2 = planner.plan(self.key, self.ctx())
        self.assertIsNone(plan2)  # ai 层被指纹去重，无其他层可用

        # 窗口外放行
        self.clock.advance(2000)
        plan3 = planner.plan(self.key, self.ctx())
        self.assertIsNotNone(plan3)
        self.assertEqual(plan3.copy_name, "ai_reply")

    def test_copy_chain_falls_to_next_layer_on_duplicate(self):
        calls = []
        copies = [ai_copy("统一话术"), ai_copy("另一句话术")]
        planner = planner_with(self.ledger, self.clock,
                               channels=[sdk_channel(calls=calls)], copies=copies)
        plan = planner.plan(self.key, self.ctx())
        planner.execute(plan, self.ctx())
        # 重新拉起后第一层文案被指纹去重 → 第二层顶上
        self.ledger.complete(self.key, evidence="official_signal_cleared", now=self.clock.now)
        self.clock.advance(30)
        self.ledger.upsert_signal(new_signal(message="m-2"), now=self.clock.now)
        plan2 = planner.plan(self.key, self.ctx())
        self.assertEqual(plan2.copy_name, "ai_reply")
        self.assertNotEqual(plan2.fingerprint, plan.fingerprint)

    # ------------------------------------------------------------------
    # 护栏

    def test_single_in_flight_guard(self):
        planner = planner_with(self.ledger, self.clock, min_attempt_interval=0.0)
        plan = planner.plan(self.key, self.ctx())
        self.assertIsNotNone(plan)
        # sent → in_flight：同义务不再产计划
        planner.execute(plan, self.ctx())
        self.assertIsNone(planner.plan(self.key, self.ctx()))

    def test_global_min_interval_guard(self):
        planner = planner_with(self.ledger, self.clock, min_attempt_interval=30.0)
        plan = planner.plan(self.key, self.ctx())
        planner.execute(plan, self.ctx())
        # 另一义务也必须等全局间隔
        key2 = self.ledger.upsert_signal(new_signal("conv-b"), now=self.clock.now)
        self.assertIsNone(planner.plan(key2, self.ctx()))
        self.clock.advance(31)
        plan2 = planner.plan(key2, self.ctx())
        self.assertIsNotNone(plan2)

    def test_global_max_in_flight_guard(self):
        planner = planner_with(self.ledger, self.clock, min_attempt_interval=0.0,
                               max_in_flight=1)
        plan = planner.plan(self.key, self.ctx())
        planner.execute(plan, self.ctx())  # → in_flight=1
        key2 = self.ledger.upsert_signal(new_signal("conv-b"), now=self.clock.now)
        self.assertIsNone(planner.plan(key2, self.ctx()))

    def test_execute_records_failure_and_backoff(self):
        planner = planner_with(
            self.ledger, self.clock,
            channels=[ReplyChannelProvider(
                "sdk_send_text", lambda ctx: True,
                lambda ctx, text: (_ for _ in ()).throw(RuntimeError("sdk dead")))],
            copies=[ai_copy()])
        plan = planner.plan(self.key, self.ctx())
        result = planner.execute(plan, self.ctx())
        self.assertEqual(result.status, RESULT_FAILED)
        record = self.ledger.get(self.key)
        self.assertEqual(record.status, "open")
        self.assertEqual(record.attempts, 1)
        self.assertGreater(record.retry_after, self.clock.now)
        self.assertIsNone(planner.plan(self.key, self.ctx()))  # 退避期内不再计划

    def test_needs_human_after_exhaustion(self):
        planner = planner_with(self.ledger, self.clock, copies=[ai_copy()])
        self.assertTrue(planner.needs_human(self.key, reason="all_methods_failed"))
        self.assertEqual(self.ledger.get(self.key).status, "needs_human")

    def test_unknown_obligation_or_closed_status_never_planned(self):
        planner = planner_with(self.ledger, self.clock, copies=[ai_copy()])
        self.assertIsNone(planner.plan("nonexistent", self.ctx()))
        self.ledger.needs_human(self.key, reason="exhausted", now=NOW)
        self.assertIsNone(planner.plan(self.key, self.ctx()))

    # ------------------------------------------------------------------
    # 隐私

    def test_plan_redacted_summary_has_no_text(self):
        planner = planner_with(self.ledger, self.clock, copies=[ai_copy("绝密文案内容")])
        plan = planner.plan(self.key, self.ctx())
        summary = plan.redacted_summary()
        self.assertNotIn("text", summary)
        self.assertNotIn("绝密文案内容", str(summary))


class ReplyCopyProviderStub:
    """测试桩：与 ReplyCopyProvider 同形状。"""

    def __init__(self, name, produce):
        self.name = name
        self._produce = produce

    def produce(self, ctx):
        return self._produce(ctx)


class PlatformComfortProviderTests(unittest.TestCase):
    def test_empty_context_yields_nothing(self):
        provider = PlatformComfortCopyProvider()
        self.assertEqual(provider.produce(SimpleNamespace(
            source_text="", shop_id="", customer_uid="")), "")

    def test_neutral_fallback_returns_received_ack(self):
        text = NeutralFallbackCopyProvider._produce(SimpleNamespace())
        self.assertTrue(text.strip())


if __name__ == "__main__":
    unittest.main()
