import asyncio
import sqlite3
import tempfile
import threading
import unittest
from dataclasses import replace
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from core.reception_auto_reply import (CARD_SIGNOFF, PreparedReply, ReceptionAutoReply, ReceptionSnapshot,
                                       ReplyOutcome, SendAdapterResult, SendReservation, _message_key)


class ReceptionAutoReplyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "ledger.db"
        self.now = 1000.0
        self.engine = AsyncMock(return_value={"text": "回复草稿", "jev_available": True,
                                              "may_auto_send": True, "reason": "ready"})
        self.flow = ReceptionAutoReply(ledger_path=self.path, reply_engine=self.engine, clock=lambda: self.now)

    def snapshot(self, **changes):
        base = ReceptionSnapshot(platform="pinduoduo", session_id="session-private", shop_id="shop-private-id",
            operator_id="operator-private", customer_uid="customer-private", conversation_id="conversation-private",
            message_id="baseline-private", source_text="客户原文-private-source", page_epoch=1, observed_at=self.now,
            identity_verified=True, direction="incoming", is_latest=True, is_unreplied=True,
            page_ready=True, observation_complete=True)
        return replace(base, **changes)

    def test_first_observation_preserves_both_clocks_without_backdating_legacy_rows(self):
        legacy = self.snapshot(message_id="m-legacy")
        fresh = self.snapshot(message_id="m-fresh")
        old_key, fresh_key = _message_key(legacy), _message_key(fresh)
        with closing(sqlite3.connect(self.path)) as conn, conn:
            conn.execute("INSERT INTO reception_reply_timing_v1 VALUES (?, ?, 1)", (old_key, 800.0))
        with patch("core.reception_auto_reply.time.time", return_value=1_750_000_000.0):
            self.flow._note_message(legacy)
            self.flow._note_message(fresh)
        self.now += 10
        with patch("core.reception_auto_reply.time.time", return_value=1_750_000_010.0):
            self.flow._note_message(fresh)
        self.assertEqual(self.flow._ledger.timing_state(old_key), (800.0, True))
        self.assertEqual(self.flow._ledger.timing_state(fresh_key), (1000.0, False))
        with closing(sqlite3.connect(self.path)) as conn:
            rows = conn.execute("SELECT message_key, first_seen_at FROM reception_reply_wall_timing_v1").fetchall()
        self.assertEqual(rows, [(fresh_key, 1_750_000_000.0)])

    def job(self, flow=None, **changes):
        flow = flow or self.flow
        flow.set_enabled("session-private", True)
        self.assertIsNone(flow.observe(self.snapshot()))
        current = self.snapshot(message_id="new-private-message", source_text="新消息-private-source", **changes)
        job = flow.observe(current)
        self.assertIsNotNone(job)
        return job, current

    async def prepared(self, flow=None):
        flow = flow or self.flow
        job, current = self.job(flow)
        return await flow.prepare(job), current

    async def test_repeat_notice_generation_failure_cannot_send_a_generic_fallback(self):
        job, _ = self.job(repeat_answer_notice_id="103")
        self.engine.side_effect = RuntimeError("test model unavailable")
        prepared = await self.flow.prepare(job)
        self.assertFalse(prepared.may_auto_send)
        self.assertEqual((prepared.status, prepared.reason), ("SKIPPED", "repeat_answer_unavailable"))
        self.assertFalse(prepared.candidate_text)

    async def test_repeat_notice_must_still_match_before_send(self):
        job, current = self.job(repeat_answer_notice_id="103")
        prepared = await self.flow.prepare(job)
        result = self.flow.reserve_send(prepared, replace(current, repeat_answer_notice_id=""))
        self.assertEqual((result.status, result.reason), ("CANCELLED", "source_changed"))

    def test_disabled_by_default_and_enable_starts_new_baseline(self):
        self.assertIsNone(self.flow.observe(self.snapshot()))
        self.assertIsNone(self.flow.observe(self.snapshot(message_id="paused-new")))
        self.flow.set_enabled("session-private", True)
        self.assertIsNone(self.flow.observe(self.snapshot(message_id="paused-new")))
        self.assertEqual(self.flow.last_outcomes["session-private"].status, "BASELINE")
        self.assertIsNotNone(self.flow.observe(self.snapshot(message_id="after-enable")))
        self.engine.assert_not_called()

    def test_card_kind_signoff_reply_uses_session_dedup_and_skips_engine(self):
        """系统卡收尾候选（kind='card'）走固定收尾语（跳过 AI），并按会话级去重：
        claim 键基于固定 __card_tail__ 而非锚点 message_id，故同一会话不同锚点
        （系统卡再次出现）也映射到同一去重键。"""
        from core.reception_auto_reply import _message_key
        self.flow.set_enabled("session-private", True)
        self.assertIsNone(self.flow.observe(self.snapshot()))  # 建立基线
        card = self.snapshot(message_id="card-anchor", kind="card",
                             is_latest=False, is_unreplied=False)
        job = self.flow.observe(card)
        self.assertIsNotNone(job)
        self.assertEqual(job.metadata.get("fallback_text"), CARD_SIGNOFF)
        self.engine.assert_not_called()
        # 会话级去重键：固定 __card_tail__，与锚点 message_id 无关。
        self.assertEqual(job.message_key, _message_key(card, message_id="__card_tail__"))
        self.assertEqual(job.message_key,
                         _message_key(replace(card, message_id="card-anchor-2"), message_id="__card_tail__"))

    def test_first_complete_page_frame_and_repeated_history_are_never_processed(self):
        self.flow.set_enabled("session-private", True)
        self.assertIsNone(self.flow.observe(self.snapshot()))
        self.assertEqual(self.flow.status_for(self.snapshot()), "BASELINE")
        self.assertIsNone(self.flow.observe(self.snapshot()))
        self.assertEqual(self.flow.last_outcomes["session-private"].reason, "duplicate_message")

    def test_duplicate_claim_does_not_write_customer_identifiers_to_trace(self):
        self.flow.set_enabled("session-private", True)
        with patch.object(self.flow._ledger, "claim_owned", return_value=False), \
                patch.object(Path, "open") as open_file:
            self.assertIsNone(self.flow._start_job(self.snapshot(), allow_new_job=True))
        open_file.assert_not_called()
        outcome = self.flow.last_outcomes["session-private"]
        self.assertEqual((outcome.status, outcome.reason), ("SKIPPED", "duplicate_message"))

    def test_new_page_epoch_establishes_new_baseline(self):
        self.flow.set_enabled("session-private", True)
        self.flow.observe(self.snapshot())
        changed = self.snapshot(message_id="history-on-new-page", page_epoch=2)
        self.assertIsNone(self.flow.observe(changed))
        self.assertEqual(self.flow.status_for(changed), "BASELINE")
        self.assertIsNone(self.flow.observe(changed))

    def test_first_pending_frame_does_not_claim_until_backed_history_is_complete(self):
        self.flow.set_enabled("session-private", True)
        pending = self.snapshot(baseline_complete=False, is_latest=False, is_unreplied=False)
        self.assertIsNone(self.flow.observe(pending))
        self.assertTrue(self.flow._states[pending.session_id].baseline_needed)
        self.assertIsNone(self.flow.status_for(pending))
        self.assertEqual(self.flow.last_outcomes[pending.session_id].reason, "baseline_incomplete")

        # The newly backed tail was already present before enabling. It belongs
        # to the first complete baseline, rather than an automatic reply job.
        backed_history = self.snapshot(message_id="already-visible-unbacked-history")
        self.assertIsNone(self.flow.observe(backed_history))
        self.assertEqual(self.flow.status_for(backed_history), "BASELINE")
        self.assertIsNone(self.flow.observe(backed_history))
        self.engine.assert_not_called()

    def test_new_customer_pending_frame_waits_for_that_conversations_history_baseline(self):
        self.flow.set_enabled("session-private", True)
        first = self.snapshot()
        self.flow.observe(first)
        pending = self.snapshot(customer_uid="other-customer", conversation_id="other-conversation",
                                message_id="other-previous-tail", baseline_complete=False,
                                is_latest=False, is_unreplied=False)
        self.assertIsNone(self.flow.observe(pending))
        self.assertTrue(self.flow._states[pending.session_id].baseline_needed)
        self.assertIsNone(self.flow.status_for(pending))
        history = replace(pending, message_id="other-backed-history", baseline_complete=True,
                          is_latest=True, is_unreplied=True)
        self.assertIsNone(self.flow.observe(history))
        self.assertEqual(self.flow.status_for(history), "BASELINE")
        self.assertIsNone(self.flow.observe(history))
        self.assertIsNone(self.flow.observe(replace(first, baseline_complete=False)))
        self.assertIsNone(self.flow.observe(first))
        self.assertEqual(self.flow.last_outcomes[first.session_id].status, "BASELINE")
        self.engine.assert_not_called()

    async def test_pending_after_stable_baseline_invalidates_old_job_but_new_backed_id_runs_once(self):
        prepared, current = await self.prepared()
        context = self.flow._states[current.session_id].context
        # Deliberately contradictory eligibility flags must not override an
        # incomplete frame, even if a future adapter gets those flags wrong.
        pending = replace(current, baseline_complete=False)
        self.assertIsNone(self.flow.observe(pending))
        self.assertFalse(self.flow._states[current.session_id].baseline_needed)
        self.assertEqual(self.flow._states[current.session_id].context, context)
        self.assertEqual(self.flow.last_outcomes[current.session_id].reason, "baseline_incomplete")
        self.assertEqual(self.flow.reserve_send(prepared, current).status, "CANCELLED")

        fresh = replace(current, message_id="truly-new-backed-message")
        job = self.flow.observe(fresh)
        self.assertIsNotNone(job)
        fresh_prepared = await self.flow.prepare(job)
        self.assertEqual(fresh_prepared.status, "PREPARED")
        reservation = self.flow.reserve_send(fresh_prepared, fresh)
        self.assertIsInstance(reservation, SendReservation)
        self.flow.complete_send(reservation, SendAdapterResult(status="NOT_SENT", side_effect_started=False))
        self.assertIsNone(self.flow.observe(fresh))
        self.assertEqual(self.flow.last_outcomes[fresh.session_id].reason, "duplicate_message")
        self.assertEqual(self.engine.await_count, 2)

    async def test_switching_conversations_baselines_history_and_allows_only_later_messages(self):
        self.flow.set_enabled("session-private", True)
        first = self.snapshot()
        self.assertIsNone(self.flow.observe(first))
        other_history = self.snapshot(customer_uid="other-customer", conversation_id="other-conversation",
                                      message_id="other-old-message")
        self.assertIsNone(self.flow.observe(other_history))
        self.assertEqual(self.flow.status_for(other_history), "BASELINE")
        self.assertIsNone(self.flow.observe(other_history))
        other_new = replace(other_history, message_id="other-new-message")
        job = self.flow.observe(other_new)
        self.assertIsNotNone(job)
        await self.flow.prepare(job)

        # Returning to the same customer's old conversation is a fresh baseline,
        # even when the last displayed message differs from its first baseline.
        returned_history = replace(first, message_id="another-old-message")
        self.assertIsNone(self.flow.observe(returned_history))
        self.assertEqual(self.flow.status_for(returned_history), "BASELINE")
        self.assertIsNone(self.flow.observe(returned_history))

    async def test_conversation_switch_invalidates_inflight_generation_even_after_return(self):
        entered, finish = asyncio.Event(), asyncio.Event()

        async def blocked(job):
            entered.set()
            await finish.wait()
            return {"text": "candidate", "jev_available": True,
                    "may_auto_send": True, "reason": "ready"}

        self.flow.reply_engine = blocked
        job, current = self.job()
        task = asyncio.create_task(self.flow.prepare(job))
        await entered.wait()
        other = replace(current, customer_uid="other-customer", conversation_id="other-conversation",
                        message_id="other-history")
        self.assertIsNone(self.flow.observe(other))
        self.assertEqual(self.flow.status_for(other), "BASELINE")
        self.assertIsNone(self.flow.observe(current))
        self.assertEqual(self.flow.last_outcomes[current.session_id].status, "BASELINE")
        finish.set()
        prepared = await task
        self.assertEqual(prepared.status, "CANCELLED")
        self.assertEqual(prepared.reason, "context_invalidated")
        self.assertIsInstance(self.flow.reserve_send(prepared, current), ReplyOutcome)
        self.assertIsNotNone(self.flow.observe(replace(current, message_id="fresh-after-return")))

    def test_first_complete_but_already_answered_incoming_is_still_baseline(self):
        self.flow.set_enabled("session-private", True)
        historical = self.snapshot(is_latest=False, is_unreplied=False)
        self.assertIsNone(self.flow.observe(historical))
        self.assertEqual(self.flow.status_for(historical), "BASELINE")
        self.assertIsNone(self.flow.observe(self.snapshot()))
        self.assertEqual(self.flow.last_outcomes["session-private"].reason, "duplicate_message")

    def test_unverified_or_incomplete_snapshot_cannot_establish_actionable_baseline(self):
        self.flow.set_enabled("session-private", True)
        for change in ({"identity_verified": False}, {"shop_id": ""}, {"operator_id": "0"},
                       {"page_ready": False}, {"observation_complete": False}, {"page_epoch": ""}):
            with self.subTest(change=change):
                self.assertIsNone(self.flow.observe(self.snapshot(**change)))
        self.assertIsNone(self.flow.observe(self.snapshot()))
        self.assertEqual(self.flow.last_outcomes["session-private"].status, "BASELINE")

    def test_only_fresh_latest_unreplied_incoming_with_empty_editor_is_eligible(self):
        self.flow.set_enabled("session-private", True)
        self.flow.observe(self.snapshot())
        for index, change in enumerate(({"direction": "outgoing"}, {"is_latest": False}, {"is_unreplied": False},
                {"draft_text": "人工正在输入"}, {"manual": True}, {"source_text": ""}, {"customer_uid": ""},
                {"conversation_id": ""}, {"observed_at": 1.0}, {"observed_at": 2000.0},
                {"sender_is_automated": True}, {"suppress_auto_reply": True}, {"auto_reply_enabled": False})):
            with self.subTest(change=change):
                self.assertIsNone(self.flow.observe(self.snapshot(message_id=f"invalid-{index}", **change)))
        self.engine.assert_not_called()

    async def test_combined_engine_runs_once_and_carries_explicit_gate_result(self):
        job, _ = self.job()
        prepared = await self.flow.prepare(job)
        self.assertIs(await self.flow.prepare(job), prepared)
        self.assertEqual(prepared.status, "PREPARED")
        self.assertTrue(prepared.jev_available)
        self.assertTrue(prepared.may_auto_send)
        self.engine.assert_awaited_once_with(job)

    @patch("core.shop_fallback_config.clarification_text", return_value="")
    async def test_jev_availability_is_independent_of_explicit_engine_eligibility(self, _clarify):
        # 隔离本机 config.json 的 global_fallback：本测试断言的是引擎放行语义，
        # 兜底文案应为 DEFAULT_FALLBACK_REPLY，而非运营配置的全局兜底。
        for index, values in enumerate(({"jev_available": False, "may_auto_send": True},
                                       {"jev_available": True, "may_auto_send": False},
                                       {"jev_available": 1, "may_auto_send": True},
                                       {"jev_available": True, "may_auto_send": 1}, {})):
            with self.subTest(values=values):
                engine = AsyncMock(return_value={"text": "自动回复文案", "reason": "ready", **values})
                flow = ReceptionAutoReply(ledger_path=self.path.with_name(f"gate-{index}.db"), reply_engine=engine, clock=lambda: self.now)
                job, current = self.job(flow)
                prepared = await flow.prepare(job)
                allowed = values.get("may_auto_send") is True
                # may_auto_send=False（引擎不放行）→ 兜底先回复，而非 DRAFT_REVIEW。
                self.assertEqual(prepared.status, "PREPARED")
                self.assertEqual(prepared.candidate_text, "自动回复文案" if allowed else "好的，收到～")
                reservation = flow.reserve_send(prepared, current)
                self.assertIsInstance(reservation, SendReservation)
                self.assertEqual(reservation.candidate_text, "自动回复文案" if allowed else "好的，收到～")

    async def test_text_generator_without_jev_still_prepares_and_reserves(self):
        flow = ReceptionAutoReply(ledger_path=self.path.with_name("no-gate.db"), generator=AsyncMock(return_value="自动回复文案"), clock=lambda: self.now)
        job, current = self.job(flow)
        prepared = await flow.prepare(job)
        self.assertFalse(prepared.jev_available)
        self.assertEqual(prepared.status, "PREPARED")
        self.assertIsInstance(flow.reserve_send(prepared, current), SendReservation)

    async def test_injected_jev_is_evaluated_once_as_advisory_without_send_gate(self):
        gate = SimpleNamespace(evaluate=AsyncMock(return_value=SimpleNamespace(available=True, summary="intent=ask")),
                               may_auto_send=Mock(return_value=(True, "ok")))
        flow = ReceptionAutoReply(ledger_path=self.path.with_name("gate.db"), generator=AsyncMock(return_value="自动回复文案"),
                                  jev_gate=gate, clock=lambda: self.now)
        job, current = self.job(flow)
        prepared = await flow.prepare(job)
        self.assertEqual(prepared.status, "PREPARED")
        self.assertIsInstance(flow.reserve_send(prepared, current), SendReservation)
        gate.evaluate.assert_awaited_once()
        gate.may_auto_send.assert_not_called()

    async def test_jev_exception_does_not_block_generator_reply(self):
        gate = SimpleNamespace(evaluate=AsyncMock(side_effect=RuntimeError("private-secret")))
        flow = ReceptionAutoReply(ledger_path=self.path.with_name("gate-error.db"), generator=AsyncMock(return_value="保留草稿"),
                                  jev_gate=gate, clock=lambda: self.now)
        job, current = self.job(flow)
        prepared = await flow.prepare(job)
        self.assertEqual(prepared.reason, "ready")
        self.assertEqual(flow.reserve_send(prepared, current).candidate_text, "保留草稿")

    async def test_pause_during_generation_cancels_late_result(self):
        started, finish = asyncio.Event(), asyncio.Event()

        async def engine(job):
            started.set()
            await finish.wait()
            return {"text": "迟到草稿", "jev_available": True, "may_auto_send": True, "reason": "ready"}

        flow = ReceptionAutoReply(ledger_path=self.path.with_name("pause.db"), reply_engine=engine, clock=lambda: self.now)
        job, _ = self.job(flow)
        task = asyncio.create_task(flow.prepare(job))
        await started.wait()
        flow.pause("session-private")
        finish.set()
        prepared = await task
        self.assertEqual(prepared.status, "CANCELLED")
        self.assertFalse(prepared.may_auto_send)

    async def test_manual_identity_page_source_editor_and_expiry_cancel_before_reservation(self):
        mutations = ({"shop_id": "other-shop"}, {"operator_id": "other-operator"}, {"session_id": "other-session"},
                     {"page_epoch": 2}, {"customer_uid": "other-customer"}, {"conversation_id": "other-conversation"},
                     {"message_id": "other-message"}, {"source_text": "已编辑消息"}, {"draft_text": "人工草稿"},
                     {"manual": True}, {"is_unreplied": False}, {"identity_verified": False},
                     {"baseline_complete": False})
        for index, change in enumerate(mutations):
            with self.subTest(change=change):
                flow = ReceptionAutoReply(ledger_path=self.path.with_name(f"cancel-{index}.db"), reply_engine=self.engine, clock=lambda: self.now)
                job, current = self.job(flow)
                prepared = await flow.prepare(job)
                outcome = flow.reserve_send(prepared, replace(current, **change))
                self.assertEqual(outcome.status, "CANCELLED")
                self.assertEqual(flow.status_for(current), "CANCELLED")
        prepared, current = await self.prepared()
        self.now += 61
        self.assertEqual(self.flow.reserve_send(prepared, replace(current, observed_at=self.now)).reason, "job_expired")

    async def test_manual_takeover_invalidates_even_if_old_snapshot_is_reused(self):
        prepared, current = await self.prepared()
        self.flow.mark_manual("session-private")
        self.assertEqual(self.flow.reserve_send(prepared, current).status, "CANCELLED")

    async def test_ai_policy_changed_while_generating_cancels_old_candidate(self):
        prepared, current = await self.prepared()
        self.assertEqual(self.flow.reserve_send(prepared, replace(current, ai_enabled=False)).reason, "policy_changed")

    async def test_ai_disabled_can_use_a_verified_direct_strategy_but_auto_disabled_cannot(self):
        job, current = self.job(ai_enabled=False)
        prepared = await self.flow.prepare(job)
        reservation = self.flow.reserve_send(prepared, current)
        self.assertIsInstance(reservation, SendReservation)
        self.assertFalse(self.flow.validate_reservation(reservation, replace(current, auto_reply_enabled=False))[0])

    async def test_non_jve_engine_failure_keeps_the_candidate_for_manual_review(self):
        self.engine.return_value = {"text": "自动回复文案", "jev_available": True, "may_auto_send": True, "reason": "strategy_unavailable"}
        prepared, current = await self.prepared()
        # 策略层不可用属配置/策略拒绝：兜底文案代答会绕过策略，因此不发送，
        # 已生成的候选保留供人工核对。
        self.assertFalse(prepared.may_auto_send)
        self.assertEqual(prepared.status, "DRAFT_REVIEW")
        self.assertEqual(prepared.reason, "strategy_unavailable")
        self.assertEqual(prepared.candidate_text, "自动回复文案")
        self.assertEqual(self.flow.reserve_send(prepared, current).status, "DRAFT_REVIEW")

    async def test_intervening_changed_observation_cannot_be_hidden_by_old_snapshot(self):
        prepared, current = await self.prepared()
        self.flow.observe(replace(current, source_text="人工看到的新消息"))
        outcome = self.flow.reserve_send(prepared, current)
        self.assertEqual(outcome.status, "CANCELLED")
        self.assertEqual(outcome.reason, "context_invalidated")

    async def test_one_worker_per_shop_across_different_session_profiles(self):
        job, current = self.job()
        other = replace(current, session_id="second-session", message_id="second-baseline")
        self.flow.set_enabled("second-session", True)
        self.flow.observe(other)
        incoming = replace(other, message_id="second-new")
        self.assertIsNone(self.flow.observe(incoming))
        self.assertEqual(self.flow.last_outcomes["second-session"].reason, "shop_worker_busy")
        self.flow.pause("session-private")
        await self.flow.prepare(job)
        self.assertIsNotNone(self.flow.observe(incoming))

    async def test_reservation_is_write_ahead_unverified_and_revalidated_before_adapter(self):
        prepared, current = await self.prepared()
        reservation = self.flow.reserve_send(prepared, current)
        self.assertIsInstance(reservation, SendReservation)
        self.assertEqual(self.flow.status_for(current), "SENT_UNVERIFIED")
        self.assertEqual(self.flow.validate_reservation(reservation, current), (True, "ready"))
        self.flow.pause("session-private")
        self.assertFalse(self.flow.validate_reservation(reservation, current)[0])
        outcome = self.flow.complete_send(reservation, SendAdapterResult(status="NOT_SENT", reservation_id=reservation.reservation_id, side_effect_started=False))
        self.assertEqual(outcome.status, "CANCELLED")

    async def test_ambiguous_send_is_not_retried_after_restart_or_new_browser_session(self):
        prepared, current = await self.prepared()
        reservation = self.flow.reserve_send(prepared, current)
        self.assertEqual(self.flow.complete_send(reservation).status, "SENT_UNVERIFIED")
        restored = ReceptionAutoReply(ledger_path=self.path, reply_engine=self.engine, clock=lambda: self.now)
        restored.set_enabled("new-browser-session", True)
        restored.observe(replace(current, session_id="new-browser-session", message_id="restart-baseline"))
        self.assertIsNone(restored.observe(replace(current, session_id="new-browser-session")))
        self.assertEqual(restored.last_outcomes["new-browser-session"].reason, "duplicate_message")

    async def test_same_platform_message_is_deduplicated_when_operator_changes(self):
        prepared, current = await self.prepared()
        reservation = self.flow.reserve_send(prepared, current)
        self.flow.complete_send(reservation)
        other = replace(current, session_id="operator-two-session", operator_id="operator-two")
        self.flow.set_enabled(other.session_id, True)
        self.flow.observe(replace(other, message_id="other-operator-baseline"))
        self.assertIsNone(self.flow.observe(other))
        self.assertEqual(self.flow.last_outcomes[other.session_id].reason, "duplicate_message")

    async def test_async_cancellation_releases_shop_worker_and_never_leaves_sendable_result(self):
        entered = asyncio.Event()

        async def blocked(job):
            entered.set()
            await asyncio.Event().wait()

        flow = ReceptionAutoReply(ledger_path=self.path.with_name("cancelled-task.db"), reply_engine=blocked, clock=lambda: self.now)
        job, current = self.job(flow)
        task = asyncio.create_task(flow.prepare(job))
        await entered.wait()
        task.cancel()
        prepared = await task
        self.assertEqual(prepared.status, "CANCELLED")
        self.assertEqual(prepared.reason, "generation_cancelled")
        self.assertEqual(flow.status_for(current), "CANCELLED")
        self.assertIsNotNone(flow.observe(replace(current, message_id="next-message-after-cancellation")))

    def test_non_finite_or_non_positive_expiry_configuration_is_rejected(self):
        for value in (0, -1, float("nan"), float("inf"), True):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ReceptionAutoReply(ledger_path=self.path.with_name("invalid-expiry.db"), reply_engine=self.engine,
                                   max_job_age=value, clock=lambda: self.now)

    async def test_only_correlated_explicit_platform_confirmation_can_be_sent(self):
        variants = ({"status": "SENT"}, {"status": "SENT", "platform_confirmed": True},
                    {"status": "SENT", "platform_confirmed": True, "outgoing_message_id": "out", "reservation_id": "wrong"},
                    {"status": "FAILED", "side_effect_started": True})
        for index, result in enumerate(variants):
            flow = ReceptionAutoReply(ledger_path=self.path.with_name(f"receipt-{index}.db"), reply_engine=self.engine, clock=lambda: self.now)
            prepared, current = await self.prepared(flow)
            reservation = flow.reserve_send(prepared, current)
            self.assertEqual(flow.complete_send(reservation, result).status, "SENT_UNVERIFIED")
        prepared, current = await self.prepared()
        reservation = self.flow.reserve_send(prepared, current)
        self.flow.invalidate_page("session-private")  # A late receipt still belongs to the original job.
        receipt = SendAdapterResult(status="SENT", reservation_id=reservation.reservation_id,
                                    platform_confirmed=True, outgoing_message_id="platform-outgoing-id", side_effect_started=True)
        self.assertEqual(self.flow.complete_send(reservation, receipt).status, "SENT")
        self.assertEqual(self.flow.status_for(current), "SENT")
        self.assertEqual(self.flow.complete_send(reservation, receipt).status, "SKIPPED")
        self.assertEqual(self.flow.status_for(current), "SENT")

    async def test_fabricated_prepared_reply_cannot_bypass_recorded_gate(self):
        job, current = self.job()
        forged = PreparedReply(job, "伪造草稿", "PREPARED", True, True, "ready")
        self.assertEqual(self.flow.reserve_send(forged, current).status, "CANCELLED")
        self.assertEqual(self.flow.status_for(current), "GENERATING")

    async def test_invalid_candidate_or_engine_failure_falls_back_to_default_reply(self):
        for index, result in enumerate(({"text": "", "jev_available": True, "may_auto_send": True},
                                         {"text": object(), "jev_available": True, "may_auto_send": True},
                                         {"text": "x" * 12001, "jev_available": True, "may_auto_send": True})):
            flow = ReceptionAutoReply(ledger_path=self.path.with_name(f"bad-engine-{index}.db"), reply_engine=AsyncMock(return_value=result), clock=lambda: self.now)
            prepared, current = await self.prepared(flow)
            # 无效候选/引擎失败 → 兜底先回复，而非 ERROR/CANCELLED。
            self.assertEqual(prepared.status, "PREPARED")
            self.assertEqual(prepared.reason, "fallback")
            self.assertIsInstance(flow.reserve_send(prepared, current), SendReservation)

    async def test_auto_reply_disabled_block_reason_is_skipped_and_releases_shop_worker(self):
        # auto_reply_disabled 是商家关闭自动回复，兜底也不应代答。
        engine = AsyncMock(return_value={"text": "", "jev_available": False, "may_auto_send": False, "reason": "auto_reply_disabled"})
        flow = ReceptionAutoReply(ledger_path=self.path.with_name("blocked-disabled.db"), reply_engine=engine, clock=lambda: self.now)
        prepared, current = await self.prepared(flow)
        self.assertEqual((prepared.status, prepared.reason, prepared.candidate_text), ("SKIPPED", "auto_reply_disabled", ""))
        self.assertFalse(prepared.may_auto_send)
        self.assertEqual(flow.status_for(current), "SKIPPED")
        self.assertIsNotNone(flow.observe(replace(current, message_id="next-after-blocked")))

    async def test_empty_candidate_config_refusals_are_skipped_instead_of_falling_back(self):
        # ai_disabled=商家关闭 AI 生成且无固定规则；strategy_unavailable=策略层
        # 给不出可用固定回复。二者都是配置/策略拒绝，用兜底文案代答等于绕过
        # 商家配置，因此必须 SKIPPED 且把消息留给人工。
        for index, reason in enumerate(("ai_disabled", "strategy_unavailable")):
            with self.subTest(reason=reason):
                engine = AsyncMock(return_value={"text": "", "jev_available": False, "may_auto_send": False, "reason": reason})
                flow = ReceptionAutoReply(ledger_path=self.path.with_name(f"config-refusal-{index}.db"),
                                          reply_engine=engine, clock=lambda: self.now)
                prepared, current = await self.prepared(flow)
                self.assertEqual((prepared.status, prepared.reason, prepared.candidate_text), ("SKIPPED", reason, ""))
                self.assertFalse(prepared.may_auto_send)
                self.assertEqual(flow.status_for(current), "SKIPPED")
                self.assertIsNotNone(flow.observe(replace(current, message_id="next-after-blocked")))

    def test_unverified_kind_source_is_skipped_unless_official_douyin_warning_candidate(self):
        # 2026-11-26 真机实锤（服务态度预警·长时间未回 2/3 小时不消失）：
        # 官方待回复快照候选经全链身份核验后，平台预警本身即「必须回复」的
        # 权威信号，与买家最后消息是不是纯文本无关（DOM 把表情/卡片/引用
        # 气泡标 kind=unverified）。普通事件流消息保持原拦截（防未核验图片
        # 与非文本源被 AI 误用）。
        unverified = dict(source_kind="unverified", source_text="【卡片消息】")
        flow = ReceptionAutoReply(ledger_path=self.path.with_name("unverified-kind.db"),
                                  reply_engine=self.engine, clock=lambda: self.now)
        flow.set_enabled("session-private", True)
        self.assertIsNone(flow.observe(self.snapshot()))
        self.assertIsNone(flow.observe(self.snapshot(message_id="normal-unverified", **unverified)))
        self.assertEqual(flow.last_outcomes["session-private"].reason, "image_reference_unverified")
        official = ReceptionAutoReply(ledger_path=self.path.with_name("official-unverified.db"),
                                      reply_engine=self.engine, clock=lambda: self.now)
        official.set_enabled("session-private", True)
        official_base = dict(platform="douyin", route_mode="target", target_proof=True,
            pending_reply_authorized=True, direction="incoming", is_latest=True,
            is_unreplied=False, baseline_complete=True,
            baseline_message_ids=("baseline-private",))
        self.assertIsNone(official.observe(self.snapshot(**official_base)))
        self.assertIsNotNone(official.observe(self.snapshot(message_id="official-unverified",
            **official_base, **unverified)))
        # image OCR 路径与任何 image_url 仍强制核验（安全边界不放松）。
        self.assertIsNone(official.observe(self.snapshot(message_id="official-with-url",
            **official_base, source_kind="text", image_url="https://example.com/a.png")))
        self.assertEqual(official.last_outcomes["session-private"].reason, "image_reference_unverified")

    @patch("core.shop_fallback_config.clarification_text", return_value="")
    async def test_technical_block_reasons_fall_back_to_default_reply_and_release_shop_worker(self, _clarify):
        # 隔离本机 config.json 的 global_fallback，断言默认兜底文案。
        reasons = ("llm_unavailable", "empty_candidate")
        for index, reason in enumerate(reasons):
            with self.subTest(reason=reason):
                engine = AsyncMock(return_value={"text": "", "jev_available": False, "may_auto_send": False, "reason": reason})
                flow = ReceptionAutoReply(ledger_path=self.path.with_name(f"fallback-{index}.db"), reply_engine=engine, clock=lambda: self.now)
                prepared, current = await self.prepared(flow)
                # 技术性失败 → 兜底先回复，保证 3 分钟回复率。
                self.assertEqual((prepared.status, prepared.reason, prepared.candidate_text), ("PREPARED", "fallback", "好的，收到～"))
                self.assertTrue(prepared.may_auto_send)
                self.assertEqual(flow.status_for(current), "PREPARED")
                # 兜底回复照常发送完成后释放 worker，下一条消息可继续处理。
                reservation = flow.reserve_send(prepared, current)
                self.assertIsInstance(reservation, SendReservation)
                flow.complete_send(reservation)
                self.assertIsNotNone(flow.observe(replace(current, message_id="next-after-blocked")))

    async def test_ledger_stores_hashes_and_states_without_original_text_or_identities(self):
        prepared, current = await self.prepared()
        reservation = self.flow.reserve_send(prepared, current)
        self.flow.complete_send(reservation)
        data = self.path.read_bytes()
        for value in (current.source_text, current.session_id, current.shop_id, current.operator_id,
                      current.customer_uid, current.conversation_id, current.message_id, prepared.candidate_text):
            self.assertNotIn(value.encode("utf-8"), data)
        with closing(sqlite3.connect(self.path)) as connection:
            columns = [row[1] for row in connection.execute("PRAGMA table_info(reception_messages)")]
        self.assertEqual(columns, ["message_key", "status", "updated_at"])

    async def test_prepare_can_run_in_worker_but_ui_reservation_is_owner_thread_only(self):
        job, current = self.job()
        prepared = await asyncio.to_thread(lambda: asyncio.run(self.flow.prepare(job)))
        self.assertEqual(prepared.status, "PREPARED")
        errors = []

        def reserve_from_wrong_thread():
            try:
                self.flow.reserve_send(prepared, current)
            except RuntimeError as exc:
                errors.append(str(exc))

        thread = threading.Thread(target=reserve_from_wrong_thread)
        thread.start()
        thread.join()
        self.assertEqual(errors, ["reception_owner_thread_required"])
        self.assertIsInstance(self.flow.reserve_send(prepared, current), SendReservation)


if __name__ == "__main__":
    unittest.main()
