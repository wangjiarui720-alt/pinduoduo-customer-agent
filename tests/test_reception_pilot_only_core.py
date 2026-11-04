"""The explicitly requested pilot-only process cannot fall back to ordinary sends."""
import os
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from core.reception_auto_reply import ReceptionAutoReply, SendReservation, _message_key
import tests.test_reception_douyin_pilot_core as pilot_fixture


class PilotOnlyCoreGateTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {"VUTIDE_DOUYIN_PILOT_ONLY": "1"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.fixture = pilot_fixture.DouyinPilotCoreTests(methodName="runTest")
        self.fixture.setUp()
        # IsolatedAsyncioTestCase.doCleanups() requires its own test runner;
        # this fixture is embedded, so clean up its resources explicitly.
        for item in self.fixture.patches:
            self.addCleanup(item.stop)
        self.addCleanup(self.fixture.tmp.cleanup)
        self.flow = self.fixture.flow

    def test_clean_and_legacy_databases_fail_closed_without_permit(self):
        self.assertTrue(self.flow.store_guarded("douyin", self.fixture.scope.shop_id))
        self.assertTrue(self.flow.store_guarded("pinduoduo", "other-shop"))
        with self.assertRaisesRegex(ValueError, "pilot_only_requires_authority"):
            self.flow.set_enabled(self.fixture.scope.session_id, True)
        self.assertFalse(self.flow._state(self.fixture.scope.session_id).enabled)
        self.fixture.add_legacy()
        self.assertTrue(self.flow.store_guarded("douyin", self.fixture.scope.shop_id))
        with self.assertRaisesRegex(ValueError, "pilot_only_requires_authority"):
            self.flow.set_enabled("other-session", True)

    def test_direct_snapshot_cannot_claim_pdd_or_unpermitted_douyin(self):
        # Exercise a hostile/stale caller bypassing set_enabled: the core must
        # reject independently before it can write a generation to the ledger.
        sid = self.fixture.scope.session_id
        self.flow._state(sid).enabled = True
        for platform in ("douyin", "pinduoduo"):
            snapshot = replace(self.fixture.snapshot, platform=platform)
            self.assertIsNone(self.flow._start_job(snapshot, allow_new_job=True))
            self.assertIsNone(self.flow._ledger.status(_message_key(snapshot)))

    def test_public_observe_paths_do_not_generate_without_permit(self):
        sid = self.fixture.scope.session_id
        self.flow._state(sid).enabled = True
        for platform in ("douyin", "pinduoduo"):
            for route in ("target", "selected"):
                snapshot = replace(self.fixture.snapshot, platform=platform, route_mode=route,
                                   message_id=f"{platform}-{route}")
                baseline = replace(snapshot, message_id="", source_text="")
                self.assertIsNone(self.flow.observe(baseline, allow_new_job=False))
                self.assertIsNone(self.flow.observe(snapshot))
                self.assertIsNone(self.flow._ledger.status(_message_key(snapshot)))
        self.assertFalse(self.flow._jobs)

    def test_permit_rejects_non_ticketed_source_and_manual_takeover(self):
        self.fixture.enable()
        self.assertIsNone(self.fixture.observe(replace(self.fixture.snapshot, message_id="other")))
        self.assertIsNone(self.flow._ledger.status(_message_key(replace(self.fixture.snapshot, message_id="other"))))
        self.flow.set_manual(self.fixture.scope.session_id, True)
        self.assertIsNone(self.fixture.observe())
        self.assertIsNone(self.flow._ledger.status(_message_key(self.fixture.snapshot)))

    async def test_real_ticket_permit_works_and_revoke_cannot_fall_back(self):
        self.fixture.add_legacy()
        self.fixture.enable()
        self.assertFalse(self.flow.pilot_guarded(self.fixture.scope.session_id, "douyin",
            self.fixture.scope.shop_id, self.fixture.scope.operator_id))
        job = self.fixture.observe()
        self.assertIsNotNone(job)
        prepared = await self.flow.prepare(job)
        self.assertIsInstance(self.flow.reserve_send(prepared, self.fixture.snapshot), SendReservation)
        self.assertTrue(self.flow.disable_douyin_pilot(self.fixture.scope.session_id))
        self.assertFalse(self.flow._state(self.fixture.scope.session_id).enabled)
        with self.assertRaisesRegex(ValueError, "pilot_only_requires_authority"):
            self.flow.set_enabled(self.fixture.scope.session_id, True)
        self.assertTrue(self.flow.store_guarded("douyin", self.fixture.scope.shop_id))

    async def test_unowned_prepared_and_reservation_cannot_bypass_final_gate(self):
        self.fixture.enable()
        job = self.fixture.observe()
        prepared = await self.flow.prepare(job)
        # Even if a stale path loses its original pilot job binding, a clean
        # ledger must never be enough to create a platform reservation.
        self.flow._pilot_jobs.pop(job.job_id)
        result = self.flow.reserve_send(prepared, self.fixture.snapshot)
        self.assertEqual(result.reason, "pilot_only_requires_authority")
        self.assertFalse(self.flow._reservations)
        self.assertNotEqual(self.flow.status_for(self.fixture.snapshot), "SENT_UNVERIFIED")

    def test_pilot_only_is_frozen_at_construction(self):
        os.environ.pop("VUTIDE_DOUYIN_PILOT_ONLY", None)
        self.assertTrue(self.flow.store_guarded("douyin", self.fixture.scope.shop_id))
        with self.assertRaisesRegex(ValueError, "pilot_only_requires_authority"):
            self.flow.set_enabled(self.fixture.scope.session_id, True)

    def test_ordinary_process_keeps_existing_behavior(self):
        with patch.dict(os.environ, {"VUTIDE_DOUYIN_PILOT_ONLY": "0"}), TemporaryDirectory() as folder:
            flow = ReceptionAutoReply(ledger_path=Path(folder) / "ordinary.sqlite",
                reply_engine=AsyncMock(return_value={"text": "reply", "may_auto_send": True}))
            self.assertFalse(flow.store_guarded("douyin", self.fixture.scope.shop_id))
            self.assertFalse(flow.store_guarded("pinduoduo", "other-shop"))
            flow.set_enabled("ordinary-session", True)
            self.assertTrue(flow._state("ordinary-session").enabled)

