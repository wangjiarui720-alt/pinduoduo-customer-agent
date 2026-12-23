"""Two-customer regression for pre-handoff expiry; no live platform or model."""
from dataclasses import replace
import unittest
from unittest.mock import patch

from core.reception_store_dispatch import StoreFocusFailure, StoreFocusProof
from tests import test_reception_store_dispatch as dispatch_fixture
from tests import test_reception_store_focus as focus_fixture
from tests import test_reception_store_runtime as runtime_fixture


class CandidateSchedulerTests(unittest.TestCase):
    def setUp(self):
        self.case = dispatch_fixture.ReceptionStoreDispatchTests()
        self.case.setUp()
        self.case.ready()
        self.flow, self.scope = self.case.flow, self.case.scope

    def pair(self):
        self.flow.observe(self.case.event("a"))
        self.flow.observe(self.case.event("b", "B"))
        return self.flow.next_target(self.scope, 1)

    def test_original_focus_expiry_keeps_second_customer_and_rejects_late_proof(self):
        self.flow.observe(self.case.event("a"))
        first = self.flow.next_target(self.scope, 1)
        # Give the second arrival its own freshness window. With the current
        # defaults, simultaneous arrivals expire at the same event deadline.
        self.case.now += 1
        self.flow.observe(self.case.event("b", "B"))
        self.case.now = first.expires_at
        self.flow.expire()
        self.assertEqual(self.flow.metadata(self.scope)["status"], "READY")
        second = self.flow.next_target(self.scope, 1)
        self.assertEqual(second.event.message.message_id, "b")
        self.assertGreater(second.expires_at, self.case.now)
        self.assertIsNone(self.flow.focus_complete(first, self.case.proof(first)))
        self.assertTrue(self.flow.owns_focus_request(second))
        self.assertIsNotNone(self.flow.focus_complete(second, self.case.proof(second)))
        self.assertEqual(self.case.adapter.received, [])

    def test_early_failure_cannot_supply_an_earlier_deadline_to_scheduler(self):
        request = self.pair()
        failure = StoreFocusFailure(request, "DEADLINE_EXPIRED")
        self.assertFalse(failure.can_send)
        self.assertFalse(hasattr(failure, "deadline"))
        self.assertIsNone(self.flow.focus_complete(request, failure))
        self.assertEqual(self.flow.metadata(self.scope)["status"], "PAUSED")

    def test_fresh_same_customer_already_answered_is_local_only(self):
        request = self.pair()
        self.assertIsNone(self.flow.focus_complete(request,
            self.case.proof(request, is_unreplied=False, at_latest=False)))
        self.assertEqual(self.flow.metadata(self.scope)["status"], "READY")
        self.assertEqual(self.flow.next_target(self.scope, 1).event.message.message_id, "b")

    def test_expired_queued_realtime_keeps_fresh_queue_in_order(self):
        self.flow.observe(self.case.event("old"))
        self.case.now += 16
        self.flow.observe(self.case.event("fresh", "B"))
        self.flow.expire()
        self.assertEqual(self.flow.metadata(self.scope)["status"], "READY")
        self.assertEqual(self.flow.next_target(self.scope, 1).event.message.message_id, "fresh")

    def test_next_target_drops_expired_realtime_without_global_pause(self):
        self.flow.observe(self.case.event("old"))
        self.case.now += 16
        self.flow.observe(self.case.event("fresh", "B"))
        request = self.flow.next_target(self.scope, 1)
        self.assertEqual(request.event.message.message_id, "fresh")
        self.assertEqual(self.flow.metadata(self.scope)["status"], "READY")

    def test_handed_off_delivery_unknown_still_pauses(self):
        request = self.pair()
        ticket = self.flow.focus_complete(request, self.case.proof(request))
        self.flow.handoff(ticket, self.case.adapter)
        self.assertEqual(self.flow.complete(ticket, "UNVERIFIED").status, "PAUSED")
        self.assertIsNone(self.flow.next_target(self.scope, 1))


class CandidateRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime_fixture.ReceptionStoreRuntimeTests.setUpClass()

    def setUp(self):
        self.case = runtime_fixture.ReceptionStoreRuntimeTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.r, self.f, self.sid = self.case.runtime, self.case.fixture, self.case.sid
        self.assertTrue(self.r.enable(self.sid, True)["ready"])
        self.token = self.case.source.started[-1][1]
        self.case.source.emit_event(self.sid, self.token, "a")
        self.case.source.emit_event(self.sid, self.token, "b", "B")
        self.r.tick()
        self.request, self.callback = self.case.focus.requests[-1]

    def timeout(self):
        self.f.now += 5
        self.callback(StoreFocusFailure(self.request, "DEADLINE_EXPIRED"))

    def test_short_adapter_timeout_waits_original_lease_then_hands_off_next_customer(self):
        self.timeout()
        self.assertTrue(self.r.metadata(self.sid)["ready"])
        self.assertIs(self.r._runs[self.sid].focus, self.request)
        self.callback(self.case.focus.proof(self.request))
        self.assertEqual(self.case.controller._store_tickets, {})
        self.assertEqual(len(self.case.focus.requests), 1)
        # 短超时失败进入指数退避（首败 +5s）；下一位客户的领取在退避
        # 到期后恢复——同一输入框的阻塞对整店生效，等草稿清除即可。
        self.f.now = max(self.request.expires_at, self.r._runs[self.sid].focus_retry_at)
        self.r.tick()
        second = self.case.focus.requests[-1][0]
        self.assertEqual(second.event.message.message_id, "b")
        self.assertIn(self.request, self.case.focus.cancelled)
        self.callback(StoreFocusFailure(self.request, "REQUEST_EXPIRED"))
        self.assertIs(self.r._runs[self.sid].focus, second)
        self.case.focus.respond()
        self.assertTrue(self.case.scheduler.metadata(self.case.scope)["in_flight"])
        self.assertTrue(self.r.metadata(self.sid)["ready"])
        self.assertEqual(self.case.source.stopped, [])
        self.f.engine.assert_not_awaited()
        self.assertEqual(self.f.transport.sends, [])

    def test_owner_change_while_waiting_still_disables_source(self):
        self.timeout()
        self.f.host.account_states[self.sid] = "unverified"
        self.r.tick()
        self.assertFalse(self.r.metadata(self.sid)["enabled"])
        self.assertTrue(self.case.source.stopped)
        self.assertEqual(len(self.case.focus.requests), 1)

    def test_manual_proof_still_stops_entire_store(self):
        self.callback(replace(self.case.focus.proof(self.request), manual=True, composer_empty=False))
        self.assertFalse(self.r.metadata(self.sid)["enabled"])
        self.assertTrue(self.case.source.stopped)

    def test_untyped_failure_still_stops_entire_store(self):
        self.callback(None)
        self.assertFalse(self.r.metadata(self.sid)["enabled"])
        self.assertTrue(self.case.source.stopped)

    def test_policy_pause_cannot_be_revived_by_timeout(self):
        self.timeout()
        self.r.enable(self.sid, False)
        self.f.now = self.request.expires_at
        self.callback(StoreFocusFailure(self.request, "REQUEST_EXPIRED"))
        self.r.tick()
        self.assertFalse(self.r.metadata(self.sid)["enabled"])
        self.assertEqual(len(self.case.focus.requests), 1)

    def test_reentrant_scope_check_cannot_erase_next_customer_request(self):
        selected = []
        def recheck(run):
            self.f.now = self.request.expires_at
            self.case.scheduler.expire()
            following = self.case.scheduler.next_target(self.case.scope, 1)
            run.focus = following
            selected.append(following)
            return True
        with patch.object(self.r, "_recheck", side_effect=recheck):
            self.callback(self.case.focus.proof(self.request))
        self.assertEqual(len(selected), 1)
        self.assertIs(self.r._runs[self.sid].focus, selected[0])
        self.assertTrue(self.case.scheduler.owns_focus_request(selected[0]))
        self.assertEqual(self.case.controller._store_tickets, {})


class CandidateAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        focus_fixture.StoreFocusAdapterTests.setUpClass()

    def setUp(self):
        self.case = focus_fixture.StoreFocusAdapterTests()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)

    def test_plain_timeout_has_no_account_proof_and_preserves_enable(self):
        request = self.case.start()
        # focus_window 2026-11-19 由 5s→10s（pinduoduo/douyin 异步拉取需更
        # 长窗口，5s 在 pull 未结算时耗尽 retry loop）；10s 后 deadline 到期。
        self.case.f.now += 10
        self.case.adapter.tick()
        failure = self.case.proofs[0]
        self.assertIs(type(failure), StoreFocusFailure)
        self.assertIs(failure.request, request)
        self.assertFalse(failure.can_send)
        self.assertFalse(hasattr(failure, "account_verified"))
        self.assertTrue(self.case.adapter.metadata(self.case.sid)["enabled"])
        self.case.page.respond(focus_fixture.ACTION_RESULT)
        self.assertEqual(len(self.case.proofs), 1)
        self.case.assert_no_reply_work()

    def test_owner_revocation_wins_when_deadline_also_passes(self):
        self.case.start()
        self.case.f.now += 5
        self.case.f.host._identity_epochs[self.case.sid] += 1
        self.case.adapter.tick()
        self.assertIs(type(self.case.proofs[0]), StoreFocusProof)
        self.assertFalse(self.case.proofs[0].account_verified)
        self.assertFalse(self.case.adapter.metadata(self.case.sid)["enabled"])
        self.assertEqual(self.case.adapter.metadata(self.case.sid)["last_failure"]["reason"], "LOCAL_REVOKED")
        self.case.assert_no_reply_work()
