"""Official pending tickets enter the original fake production send chain."""
from dataclasses import replace
import unittest
from tests import test_reception_store_production as fixtures
from core.reception_store_dispatch import StorePendingCandidate, StoreFocusProof, PENDING_REPLY_BASELINE_KIND
from core.reception_auto_reply import _message_key


class PendingProductionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ReceptionStoreProductionTests.setUpClass()
    def setUp(self):
        self.fx = fixtures.ReceptionStoreProductionTests()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)
        self.fx.cut_ready()
    def submit(self, name="pending-a", target="A"):
        fx = self.fx
        candidate = StorePendingCandidate(fx.scope, 1, fx.ref(name, target), fx.fixture.now,
            account_verified=True, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, latest_incoming_verified=True,
            pending_reply_verified=True, observation_complete=True)
        self.assertEqual(fx.scheduler.observe_pending(candidate).status, "QUEUED")
        request = fx.scheduler.next_target(fx.scope, 1)
        proof = StoreFocusProof(fx.scope, 1, request.event.message, fx.fixture.now,
            account_verified=True, association_verified=True, page_ready=True, observation_complete=True,
            composer_empty=True, attachments_present=False, at_latest=True, is_unreplied=True, manual=False)
        ticket = fx.scheduler.focus_complete(request, proof)
        self.assertEqual(ticket.baseline_kind, PENDING_REPLY_BASELINE_KIND)
        self.assertEqual(fx.scheduler.handoff(ticket, fx.controller).status, "DELEGATED")
        return ticket
    def raw(self, name="pending-a", target="A", **changes):
        return self.fx.cut_raw(name, target, **changes)

    def test_true_pending_baseline_promotes_and_sends_once_via_original_jve_and_confirmation(self):
        fx = self.fx; sid = fx.fixture.sid
        self.submit()
        raw = self.raw()
        _, snapshot = fx.controller._target_snapshot(sid, raw)
        fx.fixture.core._ledger.baseline([_message_key(snapshot)])
        fx.fixture.transport.respond(sid, raw)
        fx.wait_prepared()
        self.assertTrue(fx.controller._prepared[sid].job.snapshot.pending_reply_authorized)
        self.assertNotIn("pending-a", fx.controller._prepared[sid].job.snapshot.baseline_message_ids)
        self.assertEqual(fx.fixture.engine.await_count, 1)
        fx.fixture.transport.respond(sid, self.raw())
        self.assertEqual(len(fx.fixture.transport.sends), 1)
        fx.fixture.transport.respond(sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        fx.controller.tick()
        fx.fixture.transport.respond(sid, self.raw(outgoing="synthetic safe candidate"))
        fx.wait_idle()
        self.assertEqual(fx.fixture.core.status_for(snapshot), "SENT")
        self.assertFalse(fx.scheduler.metadata(fx.scope)["in_flight"])
        self.assertEqual(len(fx.fixture.transport.sends), 1)
        self.assertEqual(fx.fixture.engine.await_count, 1)

    def test_unseen_pending_first_claim_preserves_other_historical_baseline_ids(self):
        fx = self.fx; sid = fx.fixture.sid
        self.submit()
        _, snapshot = fx.controller._snapshot(sid, self.raw())
        self.assertTrue(snapshot.pending_reply_authorized)
        self.assertIsNone(fx.fixture.core.status_for(snapshot))
        self.assertTrue(snapshot.baseline_message_ids)
        for value in snapshot.baseline_message_ids:
            self.assertEqual(fx.fixture.core.status_for(replace(snapshot, message_id=value)), "BASELINE")
        fx.fixture.transport.respond(sid, self.raw())
        fx.wait_prepared()
        self.assertEqual(fx.fixture.engine.await_count, 1)
        self.assertEqual(fx.fixture.transport.sends, [])

    def test_prior_sent_unknown_or_draft_never_gets_new_generation_or_send(self):
        fx = self.fx; sid = fx.fixture.sid
        self.submit()
        _, snapshot = fx.controller._target_snapshot(sid, self.raw())
        fx.fixture.core._ledger.claim(_message_key(snapshot), "SENT_UNVERIFIED")
        fx.fixture.transport.respond(sid, self.raw())
        fx.wait_idle()
        fx.fixture.engine.assert_not_awaited()
        self.assertEqual(fx.fixture.transport.sends, [])
        self.assertEqual(fx.fixture.core.status_for(snapshot), "SENT_UNVERIFIED")

    def test_changed_outbound_tail_cancels_pending_without_sending(self):
        fx = self.fx; sid = fx.fixture.sid
        self.submit()
        fx.fixture.transport.respond(sid, self.raw(outgoing="another official reply"))
        fx.wait_idle()
        self.assertEqual(fx.scheduler.metadata(fx.scope)["status"], "READY")
        self.assertEqual(fx.fixture.transport.sends, [])
        fx.fixture.engine.assert_not_awaited()

    def test_missing_or_duplicate_official_cohort_does_not_grant_pending_baseline(self):
        fx = self.fx; sid = fx.fixture.sid
        self.submit()
        for raw in (fx.raw("pending-a"), self.raw()):
            if "model_message_ids" in raw["baseline"]:
                raw["baseline"]["model_message_ids"].append("pending-a")
                raw["baseline"]["model_count"] += 1
            with self.assertRaises(ValueError):
                fx.controller._snapshot(sid, raw)
        self.assertEqual(fx.fixture.transport.sends, [])
        fx.fixture.engine.assert_not_awaited()

    def test_independent_policy_refusal_leaves_draft_without_sending(self):
        fx = self.fx; sid = fx.fixture.sid
        fx.fixture.engine.return_value = {"text": "synthetic held draft", "jev_available": True,
                                         "may_auto_send": False, "reason": "policy_rejected"}
        self.submit()
        _, snapshot = fx.controller._target_snapshot(sid, self.raw())
        fx.fixture.core._ledger.baseline([_message_key(snapshot)])
        fx.fixture.transport.respond(sid, self.raw())
        fx.wait_idle()
        self.assertEqual(fx.fixture.core.status_for(snapshot), "DRAFT_REVIEW")
        self.assertEqual(fx.fixture.transport.sends, [])
        # Unsent drafts may be reconsidered by a later fresh pending proof;
        # they are not confirmed or uncertain sends and never bypass policy.
        self.assertTrue(fx.fixture.core._ledger.claim_pending(_message_key(snapshot)))
        self.assertEqual(fx.fixture.engine.await_count, 1)


if __name__ == "__main__":
    unittest.main()
