"""Pilot ingress tests: real in-process scheduler/controller, temporary data only."""
import copy
import asyncio
from dataclasses import replace
import unittest
from unittest.mock import patch

from core.reception_auto_reply import SendAdapterResult, _message_key
from core.reception_store_dispatch import (
    StorePendingCandidate, PDD_NATIVE_DELIVERY_CONTRACT, PDD_NATIVE_EVENT_SOURCE,
)
from tests import test_reception_store_runtime as runtime_fixtures
from ui.reception_store_production import _DouyinPilotAuthority


class PilotIngressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime_fixtures.ReceptionStoreRuntimeTests.setUpClass()

    def setUp(self):
        self.case = runtime_fixtures.ReceptionStoreRuntimeTests("test_sdk_pending_scan_requires_baseline_and_uses_existing_dispatch")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.fixture = self.case.fixture
        self.sid, self.runtime = self.case.sid, self.case.runtime
        self.controller, self.core = self.case.controller, self.fixture.core
        self.core._douyin_pilot_only = True
        self.fixture.host.store_runtime = self.runtime
        self.case.source.capabilities = copy.deepcopy(runtime_fixtures.SOURCE_CAPABILITY_V3)
        self.case.source.on_start = self.case.emit_sdk_cut
        self.fixture.registry.set_reply_policy(self.sid, auto_reply_enabled=False, ai_enabled=True)
        with self.core._ledger._connect() as db:
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', ?)", ("a" * 64, 1.0))

    def _enable_pilot(self):
        record = self.fixture.registry.get(self.sid)
        authority = self.controller.prepare_douyin_pilot_authority(self.sid)
        self.assertIsNotNone(authority)
        self.core.enable_bounded_douyin_pilot(self.sid, record["shop_id"], record["user_id"], authority, frozenset({'a' * 64}))
        return authority

    def test_process_local_overlay_and_pending_are_both_bounded(self):
        self._enable_pilot()
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        self.assertFalse(self.fixture.registry.get(self.sid)["auto_reply_enabled"])
        self.assertIsNone(self.runtime.pending_context(self.sid))
        run = self.runtime._runs[self.sid]
        candidate = StorePendingCandidate(run.scope, run.generation, self.case.case.ref("old"), self.fixture.now,
            account_verified=True, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, latest_incoming_verified=True,
            pending_reply_verified=True, observation_complete=True)
        self.assertEqual(self.runtime.submit_pending(self.sid, run.token, candidate).status, "REJECTED")
        self.runtime.enable(self.sid, False)
        self.assertFalse(self.core.pilot_active(self.sid))
        self.assertFalse(self.fixture.registry.get(self.sid)["auto_reply_enabled"])

    def test_authority_accepts_only_actual_sdk_ticket_and_rejects_replacement(self):
        authority = self._enable_pilot()
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        token = self.case.source.started[-1][1]
        self.case.emit_sdk_event(self.sid, token)
        self.runtime.tick()
        self.case.focus.respond()
        ticket = self.controller._store_tickets[self.sid]
        raw = self.case.case.cut_raw()
        _, snapshot = self.controller._snapshot(self.sid, raw)
        self.assertIs(authority.capture(snapshot), ticket)
        self.assertTrue(authority.validate(snapshot, ticket))
        self.assertFalse(authority.validate(replace(snapshot, message_id="different"), ticket))
        self.assertFalse(authority.validate(snapshot, replace(ticket)))
        self.runtime.enable(self.sid, False)
        self.assertFalse(authority.validate(snapshot, ticket))

    def test_pdd_contract_and_pending_event_do_not_enter_scheduler(self):
        self._enable_pilot()
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        token = self.case.source.started[-1][1]
        self.case.source.emit_event(self.sid, token, name="pdd-probe", source=PDD_NATIVE_EVENT_SOURCE,
            delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT, sdk_delivery_verified=False,
            cdp_delivery_verified=False, cdp_binary_delivery_verified=False,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True,
            realtime_verified=False, history=None, automated_source=None, suppressed=None,
            registration_sequence=11)
        self.assertEqual(self.case.scheduler.metadata(self.case.scope)["queued"], 0)
        self.assertEqual(self.fixture.transport.sends, [])

    def test_legacy_source_contract_cannot_start_pilot(self):
        self._enable_pilot()
        self.case.source.capabilities = copy.deepcopy(runtime_fixtures.SOURCE_CAPABILITY)
        result = self.runtime.enable(self.sid, True)
        self.assertFalse(result["enabled"])
        self.assertEqual(result["reason"], "PILOT_SOURCE_UNVERIFIED")
        self.assertEqual(self.case.source.started, [])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_new_unmapped_unknown_after_opt_in_blocks_start(self):
        self._enable_pilot()
        with self.core._ledger._connect() as db:
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', ?)", ("b" * 64, 1.0))
        record = self.fixture.registry.get(self.sid)
        self.assertTrue(self.core.pilot_guarded(self.sid, "douyin", record["shop_id"], record["user_id"]))
        self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
        self.assertEqual(self.case.source.started, [])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_unregistered_authority_of_same_type_cannot_start_pilot(self):
        record = self.fixture.registry.get(self.sid)
        genuine = self.controller.prepare_douyin_pilot_authority(self.sid)
        self.assertIsNotNone(genuine)
        unregistered = _DouyinPilotAuthority(self.controller, self.sid, record)
        self.assertFalse(unregistered.binding_valid(self.sid, record["shop_id"], record["user_id"]))
        with self.assertRaises(ValueError):
            self.core.enable_douyin_pilot(self.sid, record["shop_id"], record["user_id"], unregistered)
        self.assertFalse(self.core.pilot_active(self.sid))

    def test_failed_core_revocation_still_invalidates_page_authority(self):
        authority = self._enable_pilot()
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        record = self.fixture.registry.get(self.sid)
        with patch.object(self.core, "disable_douyin_pilot", side_effect=RuntimeError("simulated")):
            self.runtime.enable(self.sid, False)
        self.assertFalse(authority.binding_valid(self.sid, record["shop_id"], record["user_id"]))
        self.assertFalse(self.core.pilot_binding_valid(self.sid, "douyin", record["shop_id"], record["user_id"]))
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertEqual(self.fixture.transport.sends, [])
        self.core.disable_douyin_pilot(self.sid)

    def test_page_change_and_identity_change_revoke_binding(self):
        authority = self._enable_pilot()
        record = self.fixture.registry.get(self.sid)
        self.assertTrue(authority.binding_valid(self.sid, record["shop_id"], record["user_id"]))
        self.fixture.host.account_states[self.sid] = "unverified"
        self.assertFalse(authority.binding_valid(self.sid, record["shop_id"], record["user_id"]))
        self.fixture.host.account_states[self.sid] = "verified"
        self.controller._page_changed(self.sid, self.fixture.browser)
        self.assertFalse(self.core.pilot_active(self.sid))
        self.assertFalse(authority.binding_valid(self.sid, record["shop_id"], record["user_id"]))

    def _owned_sdk_snapshot(self):
        self._enable_pilot()
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        token = self.case.source.started[-1][1]
        self.case.emit_sdk_event(self.sid, token)
        self.runtime.tick()
        self.case.focus.respond()
        return self.controller._snapshot(self.sid, self.case.case.cut_raw())[1]

    def test_real_owned_sdk_ticket_can_reserve_without_persisting_auto_switch(self):
        snapshot = self._owned_sdk_snapshot()
        job = self.core.observe(snapshot)
        self.assertIsNotNone(job)
        prepared = asyncio.run(self.core.prepare(job))
        self.assertEqual(prepared.status, "PREPARED")
        reservation = self.core.reserve_send(prepared, snapshot)
        self.assertEqual(self.core.status_for(snapshot), "SENT_UNVERIFIED")
        self.assertTrue(self.core.store_guarded("douyin", snapshot.shop_id))
        result = self.core.complete_send(reservation, SendAdapterResult(status="NOT_SENT",
            reservation_id=reservation.reservation_id, side_effect_started=False))
        self.assertEqual(result.status, "CANCELLED")
        self.assertFalse(self.fixture.registry.get(self.sid)["auto_reply_enabled"])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_exact_old_unknown_key_is_not_reclaimed_in_pilot(self):
        snapshot = self._owned_sdk_snapshot()
        with self.core._ledger._connect() as db:
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', ?)",
                       (_message_key(snapshot), 1.0))
        self.assertIsNone(self.core.observe(snapshot))
        self.assertEqual(self.core.status_for(snapshot), "SENT_UNVERIFIED")
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.sends, [])

    def test_changed_identity_epoch_cannot_reserve_prepared_ticket(self):
        snapshot = self._owned_sdk_snapshot()
        job = self.core.observe(snapshot)
        self.assertIsNotNone(job)
        prepared = asyncio.run(self.core.prepare(job))
        self.assertEqual(prepared.status, "PREPARED")
        self.fixture.host._identity_epochs[self.sid] += 1
        outcome = self.core.reserve_send(prepared, snapshot)
        self.assertNotEqual(type(outcome).__name__, "SendReservation")
        self.assertNotEqual(self.core.status_for(snapshot), "SENT_UNVERIFIED")
        self.assertEqual(self.fixture.transport.sends, [])

    def test_pilot_sdk_pipeline_completes_fake_delivery_without_persisting_switch(self):
        self._enable_pilot()
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        token = self.case.source.started[-1][1]
        self.case.emit_sdk_event(self.sid, token)
        self.runtime.tick()
        self.case.focus.respond()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.case.case.wait_prepared()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.assertEqual(len(self.fixture.transport.sends), 1)
        self.fixture.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.controller.tick()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw(outgoing="synthetic safe candidate"))
        self.case.case.wait_idle()
        self.assertFalse(self.case.scheduler.metadata(self.case.scope)["in_flight"])
        self.assertEqual(self.fixture.engine.await_count, 1)
        self.assertFalse(self.fixture.registry.get(self.sid)["auto_reply_enabled"])


if __name__ == "__main__":
    unittest.main()
