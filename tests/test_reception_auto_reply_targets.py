"""Offline target-route contracts; no reader, browser, platform or model calls."""
import asyncio
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot, SendReservation


class ReceptionAutoReplyTargetTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "ledger.sqlite3"
        self.now = 1000.0
        self.engine = AsyncMock(return_value={"text": "offline candidate", "jev_available": True,
                                             "may_auto_send": True, "reason": "ready"})
        self.flow = self.make_flow()
        self.flow.set_enabled("real-session", True)

    def make_flow(self, **options):
        return ReceptionAutoReply(ledger_path=self.path, reply_engine=self.engine,
                                   clock=lambda: self.now, **options)

    def snapshot(self, target="A", message="history", **changes):
        snapshot = ReceptionSnapshot(
            platform="douyin", session_id="real-session", shop_id="official-shop",
            operator_id="official-operator", customer_uid=f"buyer-{target}",
            conversation_id=f"conversation-{target}", message_id=message,
            source_text="offline buyer text", page_epoch="document-1", observed_at=self.now,
            identity_verified=True, direction="incoming", is_latest=True, is_unreplied=True,
            page_ready=True, observation_complete=True, route_mode="target", target_proof=True,
            baseline_message_ids=(message,) if message else ())
        return replace(snapshot, **changes)

    def baseline(self, flow=None, target="A", **changes):
        flow = flow or self.flow
        snapshot = self.snapshot(target=target, **changes)
        self.assertIsNone(flow.observe(snapshot))
        self.assertEqual(flow.last_outcomes[snapshot.session_id].status, "BASELINE")
        return snapshot

    def job(self, flow=None, target="A"):
        flow = flow or self.flow
        self.baseline(flow, target)
        current = self.snapshot(target, "new-message", baseline_message_ids=())
        job = flow.observe(current)
        self.assertIsNotNone(job)
        return job, current

    def test_routes_require_explicit_proof_and_never_turn_cache_first_seen_into_a_job(self):
        for changes, reason in (({"target_proof": False}, "target_proof_unverified"),
                                ({"target_proof": 1}, "target_proof_unverified"),
                                ({"route_mode": "cache"}, "invalid_route_mode"),
                                ({"customer_uid": "unknown"}, "invalid_target_identity")):
            with self.subTest(changes=changes):
                snapshot = self.snapshot(**changes)
                self.assertIsNone(self.flow.observe(snapshot))
                self.assertEqual(self.flow.last_outcomes[snapshot.session_id].reason, reason)
                self.assertIsNone(self.flow.status_for(snapshot))
        self.assertEqual(self.flow._target_states, {})
        self.engine.assert_not_called()

    def test_complete_unique_cohort_is_atomic_and_unknown_direction_history_stays_history(self):
        history = self.baseline(message="old-3", direction="", is_latest=False,
                                is_unreplied=False, baseline_message_ids=("old-1", "old-2", "old-3"))
        for message_id in history.baseline_message_ids:
            eligible_later = replace(history, message_id=message_id, direction="incoming",
                                     is_latest=True, is_unreplied=True)
            self.assertEqual(self.flow.status_for(eligible_later), "BASELINE")
            self.assertIsNone(self.flow.observe(eligible_later))
            self.assertEqual(self.flow.last_outcomes[history.session_id].reason, "duplicate_message")
        self.engine.assert_not_called()

    def test_invalid_or_incomplete_cohort_neither_builds_baseline_nor_claims_any_id(self):
        cases = [
            {"baseline_complete": False}, {"baseline_complete": 1},
            {"baseline_message_ids": ["history"]},
            {"baseline_message_ids": ("history", "history")},
            {"baseline_message_ids": ("old-other",)},
            {"baseline_message_ids": ("history", "")},
            {"baseline_message_ids": ("history", " unknown ")},
            {"baseline_message_ids": ("history", "bad\nidentifier")},
            {"baseline_message_ids": ("history", "\ud800")},
            {"baseline_message_ids": ("history", "x" * 257)},
            {"baseline_message_ids": tuple(f"id-{n}" for n in range(1001))},
        ]
        for changes in cases:
            with self.subTest(changes=changes):
                snapshot = self.snapshot(**changes)
                self.assertIsNone(self.flow.observe(snapshot))
                self.assertEqual(self.flow.last_outcomes[snapshot.session_id].reason,
                                 "target_baseline_unverified")
                self.assertEqual(self.flow._target_states, {})
                with closing(sqlite3.connect(self.path)) as connection:
                    self.assertEqual(connection.execute("SELECT COUNT(*) FROM reception_messages").fetchone()[0], 0)
        self.baseline()

    async def test_target_b_baseline_and_observation_do_not_cancel_target_a_generation(self):
        job, current = self.job()
        entered, release = asyncio.Event(), asyncio.Event()

        async def delayed(_job):
            entered.set()
            await release.wait()
            return {"text": "candidate", "jev_available": True, "may_auto_send": True, "reason": "ready"}

        self.engine.side_effect = delayed
        preparing = asyncio.create_task(self.flow.prepare(job))
        await entered.wait()
        self.baseline(target="B")
        other = self.snapshot("B", "new-B", baseline_message_ids=())
        self.assertIsNone(self.flow.observe(other))
        self.assertEqual(self.flow.last_outcomes[current.session_id].reason, "shop_worker_busy")
        self.assertIsNone(self.flow.status_for(other))
        release.set()
        prepared = await preparing
        self.assertEqual(prepared.status, "PREPARED")
        reservation = self.flow.reserve_send(prepared, current)
        self.assertIsInstance(reservation, SendReservation)
        self.flow.complete_send(reservation, {"status": "NOT_SENT", "side_effect_started": False})
        # A blocked waiting target was never claimed and may be re-read later.
        self.assertIsNotNone(self.flow.observe(other))

    async def test_target_own_source_change_is_sticky_even_after_return_to_original(self):
        job, current = self.job()
        self.flow.observe(replace(current, source_text="intervening source"), allow_new_job=False)
        self.flow.observe(current, allow_new_job=False)
        prepared = await self.flow.prepare(job)
        self.assertEqual((prepared.status, prepared.reason), ("CANCELLED", "context_invalidated"))
        self.engine.assert_not_called()

    async def test_pending_target_invalidates_only_its_job_without_rebaselining_history(self):
        job, current = self.job()
        self.baseline(target="B")
        self.flow.observe(replace(current, baseline_complete=False), allow_new_job=False)
        self.flow.observe(current, allow_new_job=False)
        self.assertEqual((await self.flow.prepare(job)).status, "CANCELLED")
        self.assertEqual(len(self.flow._target_states), 2)
        self.assertTrue(all(not target.baseline_needed for target in self.flow._target_states.values()))
        self.assertIsNone(self.flow.observe(self.snapshot("B")))
        self.assertEqual(self.flow.last_outcomes[current.session_id].reason, "duplicate_message")

    async def test_stale_target_frame_cannot_be_hidden_by_later_valid_frame(self):
        job, current = self.job()
        self.flow.observe(replace(current, observed_at=self.now - 100))
        self.flow.observe(current, allow_new_job=False)
        self.assertEqual((await self.flow.prepare(job)).status, "CANCELLED")
        self.engine.assert_not_called()

    async def test_stale_structural_scope_changes_retire_original_job_even_after_return(self):
        for changes in ({"page_epoch": "document-2"},
                        {"operator_id": "official-other-operator"},
                        {"shop_id": "official-other-shop"}):
            with self.subTest(changes=changes):
                flow = self.make_flow()
                flow.set_enabled("real-session", True)
                job, current = self.job(flow, target=next(iter(changes)))
                flow.observe(replace(current, observed_at=self.now - 100, **changes), allow_new_job=False)
                self.assertEqual(flow._target_states, {})
                flow.observe(current, allow_new_job=False)
                prepared = await flow.prepare(job)
                self.assertEqual((prepared.status, prepared.reason), ("CANCELLED", "context_invalidated"))
        self.engine.assert_not_called()

    async def test_same_scope_target_b_stale_frame_does_not_retire_target_a(self):
        job, current = self.job()
        other = self.baseline(target="B")
        self.flow.observe(replace(other, observed_at=self.now - 100), allow_new_job=False)
        self.assertEqual(len(self.flow._target_states), 2)
        prepared = await self.flow.prepare(job)
        self.assertEqual(prepared.status, "PREPARED")
        self.assertIsInstance(self.flow.reserve_send(prepared, current), SendReservation)

    async def test_shop_side_reply_cancels_during_generation_and_before_send(self):
        for during_generation in (True, False):
            with self.subTest(during_generation=during_generation):
                flow = self.make_flow()
                flow.set_enabled("real-session", True)
                job, current = self.job(flow, target=f"outgoing-{during_generation}")
                answered = replace(current, is_latest=False, is_unreplied=False)
                if during_generation:
                    async def answered_while_generating(_job):
                        flow.observe(answered, allow_new_job=False)
                        return {"text": "candidate", "jev_available": True,
                                "may_auto_send": True, "reason": "ready"}
                    self.engine.side_effect = answered_while_generating
                    self.assertEqual((await flow.prepare(job)).status, "CANCELLED")
                    self.engine.side_effect = None
                else:
                    prepared = await flow.prepare(job)
                    flow.observe(answered, allow_new_job=False)
                    self.assertEqual(flow.reserve_send(prepared, current).status, "CANCELLED")
                self.assertEqual(flow.status_for(current), "CANCELLED")

    def test_new_target_messages_require_strict_official_ids(self):
        self.baseline()
        for message_id in ("unknown", "0", " padded ", "bad\nID", "x" * 257, "\ud800"):
            with self.subTest(message_id=message_id):
                snapshot = self.snapshot(message=message_id, baseline_message_ids=())
                self.assertIsNone(self.flow.observe(snapshot))
                self.assertEqual(self.flow.last_outcomes[snapshot.session_id].reason, "invalid_source")
        self.engine.assert_not_called()

    async def test_selected_conversation_switch_does_not_cancel_background_target(self):
        job, current = self.job()
        for target in ("A", "B", "A"):
            selected = self.snapshot(target, route_mode="selected", target_proof=False)
            self.assertIsNone(self.flow.observe(selected))
            self.assertEqual(self.flow.last_outcomes[selected.session_id].status, "BASELINE")
        prepared = await self.flow.prepare(job)
        self.assertEqual(prepared.status, "PREPARED")
        self.assertIsInstance(self.flow.reserve_send(prepared, current), SendReservation)

    async def test_target_observation_does_not_replace_selected_latest(self):
        self.baseline(route_mode="selected", target_proof=False)
        selected = self.snapshot(message="selected-new", route_mode="selected", target_proof=False)
        job = self.flow.observe(selected)
        self.assertIsNotNone(job)
        self.baseline(target="B")
        self.assertEqual((await self.flow.prepare(job)).status, "PREPARED")

    async def test_pause_manual_and_document_invalidation_retire_all_same_session_targets(self):
        for action in ("pause", "manual", "invalidate", "identity", "document", "draft", "policy"):
            with self.subTest(action=action):
                flow = self.make_flow()
                flow.set_enabled("real-session", True)
                job, current = self.job(flow, target=action)
                self.baseline(flow, target=f"{action}-other")
                if action == "pause":
                    flow.pause(current.session_id)
                elif action == "manual":
                    flow.set_manual(current.session_id, True)
                elif action == "invalidate":
                    flow.invalidate_page(current.session_id)
                else:
                    changes = {"identity": {"identity_verified": False},
                               "document": {"page_epoch": "document-2", "baseline_complete": False},
                               "draft": {"draft_text": "manual draft"},
                               "policy": {"auto_reply_enabled": False}}[action]
                    flow.observe(self.snapshot(target=f"{action}-other", **changes))
                self.assertEqual(flow._target_states, {})
                self.assertEqual(flow._target_latest, {})
                self.assertEqual((await flow.prepare(job)).status, "CANCELLED")

    async def test_target_limit_refuses_new_target_without_evicting_inflight_and_pause_cleans_ram(self):
        flow = self.make_flow(max_target_states=1)
        flow.set_enabled("real-session", True)
        job, current = self.job(flow)
        self.assertIsNone(flow.observe(self.snapshot("B")))
        self.assertEqual(flow.last_outcomes[current.session_id].reason, "target_state_limit")
        self.assertIsNone(flow.status_for(self.snapshot("B")))
        self.assertEqual((await flow.prepare(job)).status, "PREPARED")
        self.assertEqual(len(flow._target_states), 1)
        flow.pause(current.session_id)
        self.assertEqual((flow._target_states, flow._target_latest), ({}, {}))

    async def test_idle_target_release_does_not_drop_a_live_job_or_persistent_deduplication(self):
        job, current = self.job()
        key = {name: getattr(current, name) for name in (
            "platform", "session_id", "shop_id", "operator_id", "page_epoch",
            "customer_uid", "conversation_id")}
        self.assertFalse(self.flow.release_idle_target(**key))
        prepared = await self.flow.prepare(job)
        reservation = self.flow.reserve_send(prepared, current)
        self.assertIsInstance(reservation, SendReservation)
        self.assertFalse(self.flow.release_idle_target(**key))
        self.flow.complete_send(reservation)
        self.assertTrue(self.flow.release_idle_target(**key))
        self.assertEqual(self.flow._target_states, {})
        self.assertEqual(self.flow.status_for(current), "SENT_UNVERIFIED")
        self.assertEqual(self.flow.status_for(self.snapshot()), "BASELINE")

    def test_target_limit_configuration_is_strict_and_global(self):
        for value in (0, 1025, True, 1.0, None):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "target_state_limit_required"):
                self.make_flow(max_target_states=value)
        flow = self.make_flow(max_target_states=1)
        flow.set_enabled("real-session", True)
        self.baseline(flow)
        other = self.snapshot("B", session_id="other-real-session")
        flow.set_enabled(other.session_id, True)
        self.assertIsNone(flow.observe(other))
        self.assertEqual(flow.last_outcomes[other.session_id].reason, "target_state_limit")
        flow.invalidate_page("real-session")
        self.assertIsNone(flow.observe(other))
        self.assertEqual(flow.last_outcomes[other.session_id].status, "BASELINE")

    async def test_reservation_requires_same_route_target_and_proof(self):
        for changes, reason in (({"route_mode": "selected"}, "route_changed"),
                                ({"customer_uid": "buyer-B", "conversation_id": "conversation-B"}, "target_changed"),
                                ({"target_proof": False}, "target_proof_unverified")):
            with self.subTest(changes=changes):
                flow = self.make_flow()
                flow.set_enabled("real-session", True)
                target = f"target-{reason}"
                job, current = self.job(flow, target)
                prepared = await flow.prepare(job)
                outcome = flow.reserve_send(prepared, replace(current, **changes))
                self.assertEqual((outcome.status, outcome.reason), ("CANCELLED", reason))

    async def test_real_session_ledger_identity_survives_restart_and_ambiguous_send(self):
        job, current = self.job()
        self.assertEqual(job.snapshot.session_id, "real-session")
        prepared = await self.flow.prepare(job)
        reservation = self.flow.reserve_send(prepared, current)
        self.assertIsInstance(reservation, SendReservation)
        self.assertEqual(self.flow.complete_send(reservation).status, "SENT_UNVERIFIED")
        restarted = self.make_flow()
        restarted.set_enabled("new-real-session", True)
        baseline = replace(self.snapshot(message="new-history"), session_id="new-real-session",
                           operator_id="new-official-operator")
        self.assertIsNone(restarted.observe(baseline))
        old = replace(current, session_id=baseline.session_id, operator_id=baseline.operator_id)
        self.assertIsNone(restarted.observe(old))
        self.assertEqual(restarted.status_for(old), "SENT_UNVERIFIED")
        with closing(sqlite3.connect(self.path)) as connection:
            rows = connection.execute("SELECT message_key,status FROM reception_messages").fetchall()
        self.assertTrue(all(len(key) == 64 for key, _ in rows))
        self.assertNotIn("real-session", repr(rows))
        self.assertEqual(self.engine.await_count, 1)

    async def test_target_generated_candidate_does_not_require_available_jev(self):
        # JEV is advisory only: a generated DeepSeek candidate is PREPARED and
        # proceeds even when JEV is unavailable.
        job, current = self.job()
        self.engine.return_value = {"text": "draft", "jev_available": False, "may_auto_send": True}
        prepared = await self.flow.prepare(job)
        self.assertEqual(prepared.status, "PREPARED")
        self.assertIsInstance(self.flow.reserve_send(prepared, current), SendReservation)


if __name__ == "__main__":
    unittest.main()
