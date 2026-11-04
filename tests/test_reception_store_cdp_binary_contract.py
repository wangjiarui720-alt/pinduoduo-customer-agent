"""Independent V5 binary-only proof/queue/runtime checks; fake pages, gate and transport.

No CDP socket, WebEngine profile, real model/JVE or platform send is started.
The runtime cases use the existing store controller, core and temporary ledger.
"""
import copy
from dataclasses import replace
import json
import unittest

from core.reception_store_dispatch import (CDP_BINARY_DELIVERY_CONTRACT, CDP_DELIVERY_CONTRACT, SDK_DELIVERY_CONTRACT,
    StoreCohort, StoreDispatchScheduler, event_delivery_contract)
from tests import test_reception_store_dispatch as core_fixtures
from tests import test_reception_store_runtime as runtime_fixtures
from ui.reception_store_runtime import SOURCE_CAPABILITY_CDP_BINARY_V5, SOURCE_CAPABILITY_CDP_V4, SOURCE_CAPABILITY_V3
from tests.test_reception_store_cdp_contract import cdp_proof


def binary_proof(sequence=11):
    return dict(source="verified_cdp_binary_delivery", delivery_contract=CDP_BINARY_DELIVERY_CONTRACT,
        cdp_binary_delivery_verified=True, cdp_delivery_verified=False, sdk_delivery_verified=False, protocol_buyer_verified=True,
        loaded_id_exclusion_verified=True, realtime_verified=False, history=None,
        automated_source=None, suppressed=None, registration_sequence=sequence)


class StoreCdpBinaryContractTests(unittest.TestCase):
    def setUp(self):
        self.f = core_fixtures.ReceptionStoreDispatchTests("test_v3_sdk_delivery_is_separate_from_legacy_realtime_history_and_nonbot_claims")
        self.f.setUp()
        self.flow, self.scope = self.f.flow, self.f.scope

    def event(self, name="new-a", target="A", sequence=11, **changes):
        return replace(self.f.event(name, target), **{**binary_proof(sequence), **changes})

    def ready(self, flow=None, contract=CDP_BINARY_DELIVERY_CONTRACT):
        flow = flow or self.flow
        self.assertEqual(flow.arm(self.scope, 1).status, "BASELINE_PENDING")
        self.assertEqual(flow.install_baseline(self.f.cut(delivery_contract=contract)).status, "READY")

    def test_exact_v5_contract_is_not_sdk_or_legacy_history_or_automation_proof(self):
        self.ready()
        event = self.event()
        self.assertEqual(event_delivery_contract(event), CDP_BINARY_DELIVERY_CONTRACT)
        self.assertIs(event.sdk_delivery_verified, False)
        self.assertIs(event.cdp_delivery_verified, False)
        self.assertIs(event.realtime_verified, False)
        self.assertEqual((event.history, event.automated_source, event.suppressed), (None, None, None))
        self.assertEqual(self.flow.observe(event).reason, "VERIFIED_CDP_BINARY_DELIVERY")
        request = self.flow.next_target(self.scope, 1)
        ticket = self.flow.focus_complete(request, self.f.proof(request))
        self.assertEqual(ticket.baseline_kind, "nonreplaying_registration_cut")
        self.assertEqual(ticket.baseline_message_ids, ())
        self.assertEqual(self.flow.handoff(ticket, self.f.adapter).status, "DELEGATED")
        self.assertFalse(ticket.can_send)
        self.assertNotIn("official", repr(event) + repr(ticket) + json.dumps(self.flow.metadata(self.scope)))

    def test_missing_truthy_or_mixed_v5_proofs_do_not_queue_or_raise_watermark(self):
        self.ready()
        for changes in ({"cdp_binary_delivery_verified": False}, {"cdp_binary_delivery_verified": 1},
                        {"cdp_delivery_verified": True}, {"cdp_delivery_verified": 0},
                        {"sdk_delivery_verified": True}, {"sdk_delivery_verified": 0},
                        {"protocol_buyer_verified": False}, {"loaded_id_exclusion_verified": None},
                        {"association_verified": False}, {"message_identity_verified": 1},
                        {"generation_verified": False}, {"direction_verified": False},
                        {"history": False}, {"automated_source": False}, {"suppressed": False},
                        {"realtime_verified": True}, {"direction": "unknown"},
                        {"registration_sequence": True}, {"registration_sequence": None},
                        {"registration_sequence": 2147483648}, {"source": "verified_sdk_new_delivery"},
                        {"source": "verified_cdp_text_delivery"}, {"delivery_contract": CDP_DELIVERY_CONTRACT}):
            with self.subTest(changes=changes):
                event = self.event(**changes)
                self.assertIsNone(event_delivery_contract(event))
                self.assertEqual(self.flow.observe(event).status, "REJECTED")
        state = self.flow._shops[(self.scope.platform, self.scope.shop_id)]
        self.assertEqual(state.target_sequences, {})
        self.assertEqual(self.flow._records, {})
        for old in (self.f.event(), self.f.event(registration_sequence=11), self.f.sdk_event(),
                    replace(self.f.event(), **cdp_proof())):
            for flag in (True, 1, None):
                with self.subTest(old=old.delivery_contract, flag=flag):
                    self.assertIsNone(event_delivery_contract(replace(old, cdp_binary_delivery_verified=flag)))

    def test_all_prior_contracts_and_cdp_contract_refuse_cross_delivery_and_cohort_shapes(self):
        for kind in ("v1", "v2", "v3", "v4", "v5"):
            with self.subTest(kind=kind):
                flow = self.f.make_flow()
                flow.arm(self.scope, 1)
                cohort = self.f.cohort() if kind == "v1" else self.f.cut(delivery_contract={
                    "v2": "", "v3": SDK_DELIVERY_CONTRACT, "v4": CDP_DELIVERY_CONTRACT,
                    "v5": CDP_BINARY_DELIVERY_CONTRACT}[kind])
                self.assertEqual(flow.install_baseline(cohort).status, "READY")
                wrong = self.f.sdk_event() if kind == "v5" else self.event()
                self.assertEqual(flow.observe(wrong).reason, "DELIVERY_CONTRACT_MISMATCH")
                self.assertEqual(flow.metadata(self.scope)["queued"], 0)
        for changes in ({"complete": True}, {"messages": (self.f.message("old"),)},
                        {"association_verified": True}, {"message_identity_verified": True},
                        {"registration_sequence": True}, {"registration_sequence": None},
                        {"registration_sequence": -1}, {"registration_sequence": 2147483648}):
            flow = self.f.make_flow()
            flow.arm(self.scope, 1)
            self.assertEqual(flow.install_baseline(self.f.cut(
                delivery_contract=CDP_BINARY_DELIVERY_CONTRACT, **changes)).status, "BASELINE_PENDING")
        flow = self.f.make_flow()
        flow.arm(self.scope, 1)
        self.assertEqual(flow.install_baseline(replace(self.f.cohort(),
            delivery_contract=CDP_BINARY_DELIVERY_CONTRACT)).status, "BASELINE_PENDING")

    def test_v5_preserves_postcut_watermark_fairness_dedupe_and_unknown_busy_pause(self):
        self.ready()
        self.assertEqual(self.flow.observe(self.event(sequence=10)).reason, "REGISTRATION_SEQUENCE_UNVERIFIED")
        self.assertEqual(self.flow.observe(self.event("a2", sequence=12)).status, "QUEUED")
        self.assertEqual(self.flow.observe(self.event("a1", sequence=11)).status, "SUPERSEDED")
        self.assertEqual(self.flow.observe(self.event("b1", "B", 11)).status, "QUEUED")
        first = self.flow.next_target(self.scope, 1)
        self.assertEqual(first.event.message.message_id, "a2")
        ticket = self.flow.focus_complete(first, self.f.proof(first))
        self.flow.handoff(ticket, self.f.adapter)
        self.assertIsNone(self.flow.next_target(self.scope, 1))
        self.assertEqual(self.flow.complete(ticket, "COMPLETED").status, "READY")
        self.assertEqual(self.flow.observe(self.event("a2", sequence=99)).status, "DUPLICATE")
        second = self.flow.next_target(self.scope, 1)
        self.assertEqual(second.event.message.message_id, "b1")
        second_ticket = self.flow.focus_complete(second, self.f.proof(second))
        self.flow.handoff(second_ticket, self.f.adapter)
        self.assertEqual(self.flow.complete(second_ticket, "UNVERIFIED").status, "PAUSED")
        self.assertTrue(self.flow.metadata(self.scope)["in_flight"])
        self.assertEqual(self.flow.arm(self.scope, 1).reason, "HANDOFF_PENDING")
        self.assertIsNone(self.flow.next_target(self.scope, 1))


class StoreCdpBinaryRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime_fixtures.ReceptionStoreRuntimeTests.setUpClass()

    def setUp(self):
        self.case = runtime_fixtures.ReceptionStoreRuntimeTests("test_default_off_and_exact_verified_capability_required_without_fallback")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.fixture, self.store = self.case.fixture, self.case.case
        self.source, self.focus, self.runtime = self.case.source, self.case.focus, self.case.runtime
        self.controller, self.scheduler = self.case.controller, self.case.scheduler
        self.sid, self.scope = self.case.sid, self.case.scope
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_CDP_BINARY_V5)
        self.source.on_start = self.emit_cut

    @property
    def token(self):
        return self.source.started[-1][1]

    def emit_cut(self, sid, token, contract=CDP_BINARY_DELIVERY_CONTRACT):
        scope, generation = self.source.current_scope(sid)
        self.source.baseline.emit(sid, token, StoreCohort(scope, generation, self.fixture.now,
            source="verified_nonreplaying_registration_cut", generation_verified=True,
            baseline_kind="nonreplaying_registration_cut", registration_sequence=10, delivery_contract=contract))

    def emit(self, name="new-a", target="A", sequence=11, **changes):
        self.source.emit_event(self.sid, self.token, name, target, **{**binary_proof(sequence), **changes})

    def prepare_existing(self, name="new-a", target="A"):
        self.runtime.tick()
        self.focus.respond()
        self.fixture.transport.respond(self.sid, self.store.cut_raw(name, target))
        self.store.wait_prepared()

    def confirm(self, name="new-a", target="A"):
        self.fixture.transport.respond(self.sid, self.store.cut_raw(name, target))
        self.fixture.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.assertTrue(self.scheduler.metadata(self.scope)["in_flight"])
        self.controller.tick()
        self.fixture.transport.respond(self.sid, self.store.cut_raw(name, target, outgoing="synthetic safe candidate"))
        self.store.wait_idle()

    def test_v5_default_off_closed_capability_and_honest_metadata_wait_for_cut_ack(self):
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.runtime.tick()
        self.assertEqual(self.source.started, [])
        for changes in ({"verified": 1}, {"schema_version": True}, {"protocol_buyer": False}, {"loaded_id_exclusion": None},
                        {"delivery_origin": "sdk_message_receive"}, {"freshness_semantics": "callback_after_registration"},
                        {"delivery_origin": "owned_cdp_websocket_text"},
                        {"history_semantics": "created_after_enable"}, {"extra": True}):
            self.source.capabilities = {**SOURCE_CAPABILITY_CDP_BINARY_V5, **changes}
            self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
        self.assertEqual(self.source.started, [])
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_CDP_BINARY_V5)
        self.source.on_start = lambda sid, token: None
        state = self.runtime.enable(self.sid, True)
        self.assertTrue(state["enabled"])
        self.assertFalse(state["ready"])
        self.assertEqual(state["delivery_contract"], CDP_BINARY_DELIVERY_CONTRACT)
        self.assertEqual(state["delivery_origin"], "owned_cdp_websocket_binary")
        self.assertEqual(state["freshness_semantics"], "frame_after_registration")
        self.assertEqual(state["history_semantics"], "loaded_ids_excluded_other_history_unknown")
        self.assertEqual(state["automation_semantics"], "protocol_buyer_excludes_merchant_echo_system")
        self.assertTrue(state["may_include_offline_delivery"])
        self.assertFalse(state["created_after_enable_verified"])
        self.assertFalse(state["buyer_human_verified"])
        self.emit_cut(self.sid, self.token)
        self.assertTrue(self.runtime.metadata(self.sid)["ready"])
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.sends, [])

    def test_two_cdp_customers_use_original_controller_core_mock_gate_and_receipt_path_serially(self):
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        self.emit()
        self.emit("new-b", "B", 12)
        self.prepare_existing()
        snapshot = self.controller._prepared[self.sid].job.snapshot
        self.assertEqual(snapshot.baseline_message_ids, ("hidden-old-A",))
        self.assertEqual(self.fixture.core.status_for(replace(snapshot, message_id="hidden-old-A")), "BASELINE")
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 1)
        self.assertEqual(self.fixture.transport.sends, [])
        self.confirm()
        self.prepare_existing("new-b", "B")
        self.confirm("new-b", "B")
        self.assertEqual(self.fixture.engine.await_count, 2)
        self.assertEqual(len(self.fixture.transport.sends), 2)
        self.assertFalse(self.scheduler.metadata(self.scope)["in_flight"])
        self.assertTrue(self.runtime.metadata(self.sid)["ready"])
        self.assertEqual(self.source.stopped, [])

    def test_v5_pause_cancels_focus_and_ignores_old_frames_without_generation_or_send(self):
        self.runtime.enable(self.sid, True)
        token = self.token
        self.emit()
        self.runtime.tick()
        request, callback = self.focus.requests[-1]
        self.runtime.enable(self.sid, False)
        self.assertEqual(self.focus.cancelled, [request])
        callback(self.focus.proof(request))
        self.emit("new-b", "B", 12)
        self.source.status.emit(self.sid, token, "READY")
        self.runtime.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.sends, [])
        self.assertEqual(len(self.source.stopped), 1)

    def test_sdk_cut_or_runtime_contract_change_never_upgrades_cdp_run(self):
        for incompatible in (SDK_DELIVERY_CONTRACT, CDP_DELIVERY_CONTRACT):
            with self.subTest(contract=incompatible):
                self.source.on_start = lambda sid, token, c=incompatible: self.emit_cut(sid, token, c)
                self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
                self.assertEqual(self.runtime.metadata(self.sid)["reason"], "DELIVERY_CONTRACT_MISMATCH")
        self.source.on_start = self.emit_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        self.emit(sdk_delivery_verified=True)
        self.runtime.tick()
        self.assertEqual(self.focus.requests, [])
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.runtime.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.sends, [])

    def test_switching_to_text_capability_cancels_pending_focus_and_old_token_cannot_revive(self):
        self.runtime.enable(self.sid, True)
        old_token = self.token
        self.emit()
        self.runtime.tick()
        request, callback = self.focus.requests[-1]
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_CDP_V4)
        self.runtime.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertEqual(self.focus.cancelled, [request])
        callback(self.focus.proof(request))
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_CDP_BINARY_V5)
        self.source.emit_event(self.sid, old_token, "late-binary", "B", **binary_proof(99))
        self.source.status.emit(self.sid, old_token, "READY")
        self.runtime.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.sends, [])

    def test_v5_unknown_submission_keeps_existing_handoff_busy_and_blocks_rearm(self):
        self.runtime.enable(self.sid, True)
        self.emit()
        self.emit("new-b", "B", 12)
        self.prepare_existing()
        self.fixture.transport.respond(self.sid, self.store.cut_raw())
        self.fixture.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.fixture.now += self.controller.confirmation_timeout + 1
        self.controller.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertTrue(self.scheduler.metadata(self.scope)["in_flight"])
        self.assertEqual(len(self.source.stopped), 1)
        self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
        self.runtime.tick()
        self.assertEqual(len(self.source.started), 1)
        self.assertEqual(len(self.focus.requests), 1)
        self.assertEqual(len(self.fixture.transport.sends), 1)


if __name__ == "__main__":
    unittest.main()
