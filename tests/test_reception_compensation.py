"""Compensation: decide softly, promise within budget, ledger on confirmed send.

The decision is stateless (negative turns come from conversation history, JEV
fields from the early verdict). A promise is only spent from the daily budget
after the send layer confirms the reply went out; cancelled sends spend nothing.
"""
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot, SendAdapterResult
from core.reception_compensation import (ReceptionCompensationEngine, count_negative_turns,
                                          extract_promised_amount, load_compensation_config)
from core.reception_reply_engine import ReceptionReplyEngine
from core.reception_risk_review import RiskReviewStore


class CompensationDecisionTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.config_path = Path(self.folder.name) / "config.json"
        self.config_path.write_text('{"compensation": {"enabled": true, "max_percent": 0.3,'
                                    ' "single_cap_cents": 1000, "daily_cap_cents": 5000,'
                                    ' "min_amount_cents": 100}}', encoding="utf-8")
        self.state_path = Path(self.folder.name) / "state.json"
        self.engine = ReceptionCompensationEngine(self.state_path, self.config_path)

    def test_config_defaults_and_clamps(self):
        config = load_compensation_config(self.config_path)
        self.assertEqual((config["max_percent"], config["single_cap_cents"]), (0.3, 1000))

    def test_non_negative_message_never_mentions_compensation(self):
        decision = self.engine.decide(source_text="这款是长袖还是短袖？")
        self.assertEqual(decision["tier"], "none")

    def test_first_negative_turn_starts_soft(self):
        decision = self.engine.decide(source_text="衣服掉色了，我要退货")
        self.assertEqual(decision["tier"], "soft")
        self.assertEqual(decision["negative_turns"], 1)

    def test_second_negative_turn_allows_compensation_within_cap(self):
        history = [{"role": "user", "content": "上次说掉色你们没解决"},
                   {"role": "assistant", "content": "抱歉"}]
        decision = self.engine.decide(source_text="再不处理我就投诉了", history=history)
        self.assertEqual(decision["tier"], "compensation")
        self.assertEqual(decision["cap_cents"], 500)  # 投诉威胁 → 阶梯第2档
        self.assertEqual(decision["negative_turns"], 2)

    def test_ladder_starts_low_and_rises_with_turns(self):
        h2 = [{"role": "user", "content": "掉色没解决"}]
        h3 = h2 + [{"role": "assistant", "content": "抱歉"}, {"role": "user", "content": "还在掉色"}]
        h4 = h3 + [{"role": "assistant", "content": "再帮您看看"}, {"role": "user", "content": "衣服还是掉色"}]
        self.assertEqual(self.engine.decide(source_text="掉色还是没解决", history=h2)["cap_cents"], 300)
        self.assertEqual(self.engine.decide(source_text="掉色还是没解决", history=h3)["cap_cents"], 500)
        self.assertEqual(self.engine.decide(source_text="掉色还是没解决", history=h4)["cap_cents"], 1000)

    def test_jev_severity_raises_ladder_step(self):
        mild = self.engine.decide(source_text="你们这衣服骗人", verdict=SimpleNamespace(anger=1.3, refund_risk=None, intent=None))
        self.assertEqual(mild["cap_cents"], 300)
        mid = self.engine.decide(source_text="你们这衣服骗人", verdict=SimpleNamespace(anger=1.6, refund_risk=None, intent=None))
        self.assertEqual(mid["cap_cents"], 500)
        top = self.engine.decide(source_text="你们这衣服骗人", verdict=SimpleNamespace(anger=1.9, refund_risk=None, intent=None))
        self.assertEqual(top["cap_cents"], 1000)

    def test_same_session_payout_is_not_repeated(self):
        self.engine.record_promise(message_key="p1", platform="douyin", shop_id="90001",
                                   session_id="s1", amount_cents=300)
        history = [{"role": "user", "content": "掉色没解决"}]
        again = self.engine.decide(platform="douyin", shop_id="90001", session_id="s1",
                                   source_text="掉色还没解决", history=history)
        self.assertEqual(again["tier"], "soft")
        self.assertIn("重复", again["reason"])
        other = self.engine.decide(platform="douyin", shop_id="90001", session_id="s2",
                                   source_text="掉色还没解决", history=history)
        self.assertEqual(other["tier"], "compensation")

    def test_buyer_confirmation_of_pending_payout(self):
        self.engine.record_promise(message_key="p1", platform="douyin", shop_id="90001",
                                   session_id="s1", amount_cents=300)
        confirmed = self.engine.decide(platform="douyin", shop_id="90001", session_id="s1",
                                       source_text="好的，就这样吧")
        self.assertEqual((confirmed["tier"], confirmed["amount_cents"]), ("confirm", 300))
        still_angry = self.engine.decide(platform="douyin", shop_id="90001", session_id="s1",
                                         source_text="还是不行，还是掉色")
        self.assertNotEqual(still_angry["tier"], "confirm")
        self.assertTrue(self.engine.confirm_session_payout(platform="douyin", shop_id="90001",
                                                           session_id="s1"))
        self.assertEqual(self.engine.list_payouts("confirmed")[0]["amount_cents"], 300)
        self.assertEqual(self.engine.daily_stats()["pending_execute"], 1)  # confirmed 仍待执行
        self.assertTrue(self.engine.mark_executed("p1"))
        self.assertEqual(self.engine.daily_stats()["pending_execute"], 0)

    def test_jev_anger_escalates_even_on_first_turn(self):
        verdict = SimpleNamespace(anger=1.6, refund_risk=None, intent="complaint")
        decision = self.engine.decide(source_text="你们就是骗人", verdict=verdict)
        self.assertEqual(decision["tier"], "compensation")

    def test_daily_budget_exhaustion_downgrades_to_soft(self):
        self.engine.record_promise(message_key="spent-1", amount_cents=5000)
        history = [{"role": "user", "content": "掉色问题没解决"}]
        decision = self.engine.decide(source_text="再不处理我就投诉了", history=history)
        self.assertEqual(decision["tier"], "soft")
        self.assertIn("额度", decision["reason"])

    def test_disabled_config_never_compensates(self):
        self.config_path.write_text('{"compensation": {"enabled": false}}', encoding="utf-8")
        verdict = SimpleNamespace(anger=2.0, refund_risk=None, intent=None)
        decision = self.engine.decide(source_text="衣服掉色了要求赔偿", verdict=verdict)
        self.assertEqual(decision["tier"], "soft")

    def test_extract_promised_amount_clamps_to_cap(self):
        self.assertEqual(extract_promised_amount("给您补5元运费，稍后到账", 1000), 500)
        self.assertEqual(extract_promised_amount("赔付15元", 1000), 1000)
        self.assertEqual(extract_promised_amount("这单给您10元平台小额打款补偿，稍后到账", 1000), 1000)
        self.assertEqual(extract_promised_amount("订单页点申请售后就行", 1000), 0)

    def test_record_mark_and_daily_stats(self):
        self.engine.record_promise(message_key="k1", amount_cents=300, source_text="掉色",
                                   reply_text="补您3元")
        self.assertIsNone(self.engine.record_promise(message_key="k1", amount_cents=300))
        stats = self.engine.daily_stats()
        self.assertEqual((stats["count"], stats["total_cents"], stats["remaining_cents"]),
                         (1, 300, 4700))
        self.assertEqual(stats["pending_execute"], 1)
        self.assertTrue(self.engine.mark_executed("k1"))
        self.assertEqual(self.engine.daily_stats()["pending_execute"], 0)
        self.assertFalse(self.engine.mark_failed("k1"))  # already terminal

    def test_negative_turn_counts_only_buyer_messages(self):
        history = [{"role": "assistant", "content": "退款走订单页申请售后"},
                   {"role": "user", "content": "质量问题没解决"}]
        self.assertEqual(count_negative_turns("我要投诉", history), 2)


class CompensationEngineIntegrationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = SimpleNamespace(
            initialize=AsyncMock(),
            chat=AsyncMock(return_value=SimpleNamespace(content="给您补3元运费，稍后到账。")),
            _client=SimpleNamespace(close=AsyncMock()), _fallback_client=None)
        self.gate = Mock()
        self.gate.evaluate = AsyncMock(return_value=SimpleNamespace(
            available=True, summary="advice", anger=None, refund_risk=None, intent=None))

    def _engine(self, decision):
        compensation = SimpleNamespace(decide=lambda **kwargs: decision)
        return ReceptionReplyEngine(
            client_factory=Mock(return_value=self.client),
            config_loader=Mock(return_value=SimpleNamespace(validate=Mock(return_value=True))),
            gate_factory=Mock(return_value=self.gate),
            knowledge_loader=Mock(return_value="本店商品事实。"),
            instruction_loader=lambda: "答复自然简短。",
            strategy_resolver=lambda job: None,
            scope_checker=lambda source: SimpleNamespace(allowed=True),
            shop_settings_loader=lambda platform, shop_id: {},
            risk_checker=lambda source: SimpleNamespace(allowed=True, reason=""),
            compensation_engine=compensation)

    def _kwargs(self, source):
        return dict(source_text=source, platform="douyin", platform_label="抖音",
                    shop_id="90001", customer_uid="buyer-1", identity_verified=True,
                    shop_name="店", session_id="session-1")

    async def test_compensation_tier_shapes_prompt_and_records_amount(self):
        engine = self._engine({"tier": "compensation", "cap_cents": 500})
        result = await engine.prepare(**self._kwargs("衣服掉色了，我要求赔偿"))
        prompt = self.client.chat.await_args.args[0][0]["content"]
        self.assertIn("【赔付额度", prompt)
        self.assertIn("从低档起步", prompt)
        self.assertIn("仅退款", prompt)
        self.assertIn("已承诺赔付 3 元", result["review_note"])
        self.assertEqual(result["compensation"]["amount_cents"], 300)
        self.assertEqual(result["compensation"]["cap_cents"], 500)

    async def test_confirm_tier_prompts_acknowledgement(self):
        engine = self._engine({"tier": "confirm", "cap_cents": 0, "amount_cents": 300})
        result = await engine.prepare(**self._kwargs("好的，就这样吧"))
        prompt = self.client.chat.await_args.args[0][0]["content"]
        self.assertIn("【赔付确认】", prompt)
        self.assertIn("买家已确认赔付 3 元方案", result["review_note"])
        self.assertEqual(result["compensation"]["tier"], "confirm")

    async def test_soft_tier_forbids_payout_wording(self):
        engine = self._engine({"tier": "soft", "cap_cents": 0})
        await engine.prepare(**self._kwargs("衣服掉色了，怎么办"))
        prompt = self.client.chat.await_args.args[0][0]["content"]
        self.assertIn("【赔付策略】", prompt)
        self.assertIn("不主动提出赔付", prompt)

    async def test_neutral_question_gets_no_compensation_block(self):
        engine = self._engine({"tier": "none", "cap_cents": 0})
        result = await engine.prepare(**self._kwargs("这款是长袖还是短袖？"))
        prompt = self.client.chat.await_args.args[0][0]["content"]
        # The base prompt legitimately mentions 赔付 in its general ban; only
        # the granted-budget block must be absent.
        self.assertNotIn("【赔付", prompt)
        self.assertEqual(result["review_note"], "")
        self.assertIsNone(result["compensation"])


class CompensationSendLedgerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.review_path = Path(self.folder.name) / "reviews.json"
        self.comp_path = Path(self.folder.name) / "comp.json"

    def snapshot(self, **changes):
        base = ReceptionSnapshot(platform="douyin", session_id="session-comp", shop_id="90001",
            operator_id="operator-1", customer_uid="customer-1", conversation_id="conversation-1",
            message_id="baseline-comp", source_text="baseline", page_epoch=1, observed_at=1000.0,
            identity_verified=True, direction="incoming", is_latest=True, is_unreplied=True,
            page_ready=True, observation_complete=True)
        return replace(base, **changes)

    async def _run(self, message_id, engine_result, adapter_result):
        async def engine(job):
            return engine_result
        flow = ReceptionAutoReply(ledger_path=Path(self.folder.name) / f"ledger-{message_id}.db",
                                  reply_engine=engine, clock=lambda: 1000.0,
                                  risk_review_path=self.review_path,
                                  compensation_path=self.comp_path)
        flow.set_enabled("session-comp", True)
        self.assertIsNone(flow.observe(self.snapshot()))
        current = self.snapshot(message_id=message_id, source_text="衣服掉色了，我要求赔偿")
        job = flow.observe(current)
        prepared = await flow.prepare(job)
        reservation = flow.reserve_send(prepared, current)
        return flow.complete_send(reservation, adapter_result(reservation.reservation_id))

    async def test_confirmed_send_ledgers_promise_and_review_note(self):
        outcome = await self._run("msg-comp-1",
            {"text": "给您补3元运费，稍后到账。", "jev_available": True,
             "may_auto_send": False, "reason": "risk_handoff",
             "review_note": "已承诺赔付 3 元，待通过平台小额打款执行",
             "compensation": {"tier": "compensation", "cap_cents": 500, "amount_cents": 300}},
            lambda rid: SendAdapterResult(status="SENT", reservation_id=rid,
                                          platform_confirmed=True, outgoing_message_id="mid-1",
                                          side_effect_started=True))
        self.assertEqual(outcome.status, "SENT")
        payouts = ReceptionCompensationEngine(self.comp_path).list_payouts()
        self.assertEqual(len(payouts), 1)
        self.assertEqual((payouts[0]["amount_cents"], payouts[0]["status"]), (300, "promised"))
        item = RiskReviewStore(self.review_path).list_items("pending")[0]
        self.assertIn("已承诺赔付 3 元", item["note"])
        self.assertEqual(ReceptionCompensationEngine(self.comp_path).daily_stats()["total_cents"], 300)

    async def test_cancelled_send_spends_no_budget(self):
        outcome = await self._run("msg-comp-cancel",
            {"text": "给您补3元运费。", "jev_available": True, "may_auto_send": True,
             "reason": "ready",
             "review_note": "已承诺赔付 3 元，待通过平台小额打款执行",
             "compensation": {"tier": "compensation", "cap_cents": 500, "amount_cents": 300}},
            lambda rid: SendAdapterResult(status="NOT_SENT", reservation_id=rid,
                                          side_effect_started=False))
        self.assertEqual(outcome.status, "CANCELLED")
        self.assertEqual(ReceptionCompensationEngine(self.comp_path).list_payouts(), [])
        self.assertEqual(RiskReviewStore(self.review_path).list_items("pending"), [])

    async def test_buyer_confirmation_marks_ledger_and_review(self):
        # 预置本会话上一轮承诺的待执行赔付
        ReceptionCompensationEngine(self.comp_path).record_promise(
            message_key="seed-promise", platform="douyin", shop_id="90001",
            session_id="session-comp", amount_cents=300)
        outcome = await self._run("msg-comp-confirm",
            {"text": "好的，已为您登记3元打款，稍后到账。", "jev_available": True,
             "may_auto_send": True, "reason": "ready",
             "review_note": "买家已确认赔付 3 元方案，可执行平台小额打款",
             "compensation": {"tier": "confirm", "amount_cents": 300}},
            lambda rid: SendAdapterResult(status="SENT", reservation_id=rid,
                                          platform_confirmed=True, outgoing_message_id="mid-3",
                                          side_effect_started=True))
        self.assertEqual(outcome.status, "SENT")
        payouts = ReceptionCompensationEngine(self.comp_path).list_payouts()
        self.assertEqual(len(payouts), 1)  # 确认轮不新增账本记录
        self.assertEqual(payouts[0]["status"], "confirmed")
        item = RiskReviewStore(self.review_path).list_items("pending")[-1]
        self.assertIn("买家已确认赔付", item["note"])

    async def test_payout_promise_without_risk_words_still_reaches_review(self):
        outcome = await self._run("msg-comp-ready",
            {"text": "给您补3元运费，稍后到账。", "jev_available": True, "may_auto_send": True,
             "reason": "ready",
             "review_note": "已承诺赔付 3 元，待通过平台小额打款执行",
             "compensation": {"tier": "compensation", "cap_cents": 500, "amount_cents": 300}},
            lambda rid: SendAdapterResult(status="SENT", reservation_id=rid,
                                          platform_confirmed=True, outgoing_message_id="mid-2",
                                          side_effect_started=True))
        self.assertEqual(outcome.status, "SENT")
        # No risk word in the ledger path, but a promised payout must still be
        # visible to the human review entry.
        self.assertIn("已承诺赔付 3 元",
                      RiskReviewStore(self.review_path).list_items("pending")[-1]["note"])
        self.assertEqual(ReceptionCompensationEngine(self.comp_path).daily_stats()["count"], 1)


if __name__ == "__main__":
    unittest.main()
