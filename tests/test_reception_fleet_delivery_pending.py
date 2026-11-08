"""Actual controller/fleet regression across a fake asynchronous send.

Temporary registry/ledger, fake pages/model/gate/transport; no platform IO.
"""
import copy
import unittest

from core.reception_fleet import ReceptionFleet
from tests import test_reception_production as fixtures
from tests.test_reception_fleet import Adapter, Registry, record


class ControllerAdapter:
    def __init__(self, fixture):
        self.fixture = fixture
        self.calls = []

    def inspect(self, sid):
        return {**self.fixture.registry.get(sid), "ready": True, "can_send": True}

    def set_enabled(self, sid, enabled):
        self.calls.append(enabled)
        self.fixture.controller.set_enabled(sid, enabled)

    def metadata(self, sid):
        controller = self.fixture.controller
        enabled = controller.is_enabled(sid)
        return {"enabled": enabled, "ready": enabled, "phase": "RUNNING" if enabled else "PAUSED",
            "reason": "READY" if enabled else "EXPLICIT_PAUSE",
            "unverified_dispatch": controller.has_unverified_dispatch(sid),
            "dispatch_pending": controller.dispatch_pending(sid)}


class FleetDeliveryPendingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ReceptionProductionTests.setUpClass()

    def setUp(self):
        self.fx = fixtures.ReceptionProductionTests(
            "test_unchanged_profile_completes_normal_baseline_prepare_and_official_confirmation")
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.adapter = ControllerAdapter(self.fx)
        self.fleet = ReceptionFleet(self.fx.registry, {"douyin": self.adapter})
        self.fleet.enable([self.fx.sid])

    def commit(self):
        fresh = self.fx.prepare()
        self.fx.transport.respond(self.fx.sid, fresh)
        self.assertEqual(len(self.fx.transport.sends), 1)
        return self.fx.core._latest[self.fx.sid]

    def state(self):
        return self.fleet.reconcile()["stores"][self.fx.sid]

    def test_original_send_and_independent_confirmation_survive_fleet_ticks(self):
        latest = self.commit()
        self.assertTrue(self.fx.controller.has_unverified_dispatch(self.fx.sid))
        for stage in ("queued_send", "submitted", "confirm_request"):
            with self.subTest(stage=stage):
                self.assertTrue(self.fx.controller.dispatch_pending(self.fx.sid))
                state = self.state()
                self.assertTrue(state["requested"])
                self.assertEqual(state["reason"], "BACKEND_DELIVERY_PENDING")
                self.assertTrue(state["dispatch_pending"])
                self.assertEqual(self.adapter.calls, [True])
                if stage == "queued_send":
                    self.fx.transport.respond(self.fx.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
                elif stage == "submitted":
                    self.fx.controller.tick()
        self.fx.transport.respond(self.fx.sid,
            self.fx.raw("new-official-inbound", outgoing="synthetic safe candidate"))
        self.assertEqual(self.fx.core.status_for(latest), "SENT")
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        self.assertFalse(self.fx.controller.has_unverified_dispatch(self.fx.sid))
        self.assertEqual(self.state()["reason"], "BACKEND_READY")
        self.assertEqual(len(self.fx.transport.sends), 1)
        self.fx.engine.assert_awaited_once()

    def test_explicit_pause_keeps_committed_unknown_and_never_retries(self):
        latest = self.commit()
        state = self.fleet.disable([self.fx.sid])["stores"][self.fx.sid]
        self.assertEqual(state["phase"], "STOP_UNVERIFIED")
        self.assertFalse(state["dispatch_pending"])
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        self.assertEqual(self.fx.core.status_for(latest), "SENT_UNVERIFIED")
        self.fx.transport.respond(self.fx.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.fx.controller.tick()
        self.state()
        self.assertEqual(len(self.fx.transport.sends), 1)
        self.assertEqual(self.adapter.calls, [True, False])

    def test_send_timeout_is_terminal_unknown_not_live_pending(self):
        latest = self.commit()
        self.fx.now += self.fx.controller.js_timeout
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        self.fx.controller.tick()
        self.assertEqual(self.fx.core.status_for(latest), "SENT_UNVERIFIED")
        self.assertEqual(self.state()["reason"], "DELIVERY_UNVERIFIED")
        self.assertEqual(len(self.fx.transport.sends), 1)

    def test_total_confirmation_deadline_overrides_newer_confirmation_request(self):
        latest = self.commit()
        self.fx.transport.respond(self.fx.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.fx.now += self.fx.controller.confirmation_timeout - 0.1
        self.fx.controller.tick()
        self.assertTrue(self.fx.controller.dispatch_pending(self.fx.sid))
        self.fx.now += 0.2
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        self.fx.controller.tick()
        self.assertEqual(self.fx.core.status_for(latest), "SENT_UNVERIFIED")
        self.assertEqual(self.state()["reason"], "DELIVERY_UNVERIFIED")

    def test_terminal_unknown_cannot_be_hidden_by_another_committed_state(self):
        self.commit()
        self.fx.controller._unverified_dispatches[self.fx.sid] = {
            "synthetic-terminal-attempt": self.fx.controller.clock()}
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        self.assertEqual(self.state()["reason"], "DELIVERY_UNVERIFIED")

    def test_late_send_callback_before_timer_cannot_reset_confirmation_window(self):
        latest = self.commit()
        self.fx.now += self.fx.controller.js_timeout
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        self.fx.transport.respond(self.fx.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        self.assertNotIn(self.fx.sid, self.fx.controller._sends)
        self.assertEqual(self.fx.core.status_for(latest), "SENT_UNVERIFIED")
        self.assertEqual(self.state()["reason"], "DELIVERY_UNVERIFIED")
        self.assertEqual(len(self.fx.transport.sends), 1)

    def test_late_confirm_callback_before_timer_keeps_terminal_unknown(self):
        latest = self.commit()
        self.fx.transport.respond(self.fx.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.fx.now += self.fx.controller.confirmation_timeout - 0.1
        self.fx.controller.tick()
        self.fx.now += 0.1
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        self.fx.transport.respond(self.fx.sid,
            self.fx.raw("new-official-inbound", outgoing="synthetic safe candidate"))
        self.assertEqual(self.fx.core.status_for(latest), "SENT_UNVERIFIED")
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        self.assertEqual(self.state()["reason"], "DELIVERY_UNVERIFIED")
        self.assertEqual(len(self.fx.transport.sends), 1)

    def test_stale_context_or_detached_payload_is_not_pending_proof(self):
        self.commit()
        pending = self.fx.controller._pending[self.fx.sid]
        original = pending["payload"]
        pending["payload"] = copy.copy(original)
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        pending["payload"] = original
        self.fx.controller._epochs[self.fx.sid] += 1
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))

    def test_before_send_candidate_is_not_committed_pending_dispatch(self):
        self.fx.prepare()
        self.assertFalse(self.fx.controller.dispatch_pending(self.fx.sid))
        self.assertFalse(self.fx.controller.has_unverified_dispatch(self.fx.sid))
        self.assertEqual(self.state()["reason"], "BACKEND_READY")
        self.assertEqual(self.fx.transport.sends, [])


class FleetPendingContractTests(unittest.TestCase):
    def test_truthy_pending_never_overrides_unknown_or_stop_uncertainty(self):
        for pending, stop_unknown in ((1, False), ("true", False), (True, True)):
            with self.subTest(pending=pending, stop_unknown=stop_unknown):
                rows = {"shop": record("shop")}
                adapter = Adapter(rows)
                fleet = ReceptionFleet(Registry(rows), {"douyin": adapter})
                fleet.enable(["shop"])
                adapter.states["shop"].update(unverified_dispatch=True, dispatch_pending=pending,
                                             stop_unverified=stop_unknown)
                state = fleet.reconcile()["stores"]["shop"]
                self.assertFalse(state["requested"])
                self.assertEqual(state["reason"], "DELIVERY_UNVERIFIED")

    def test_pending_does_not_bypass_live_identity_or_stopped_backend(self):
        for changed in ("identity", "disabled", "phase"):
            with self.subTest(changed=changed):
                rows = {"shop": record("shop")}
                adapter = Adapter(rows)
                fleet = ReceptionFleet(Registry(rows), {"douyin": adapter})
                fleet.enable(["shop"])
                adapter.states["shop"].update(unverified_dispatch=True, dispatch_pending=True)
                if changed == "identity":
                    adapter.views["shop"]["user_id"] = "changed-operator"
                elif changed == "disabled":
                    adapter.states["shop"]["enabled"] = False
                else:
                    adapter.states["shop"]["phase"] = "PAUSED"
                self.assertFalse(fleet.reconcile()["stores"]["shop"]["requested"])


if __name__ == "__main__":
    unittest.main()
