"""A read started before a focus timeout must not masquerade as a new read."""
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core.reception_store_dispatch import StoreFocusFailure, StorePendingCandidate
from tests import test_reception_store_dispatch as fixtures
from tests.test_reception_pending import result
from ui.reception_pending import PendingReplyScanner


class PendingReadRaceTests(unittest.TestCase):
    def setUp(self):
        self.fx = fixtures.ReceptionStoreDispatchTests()
        self.fx.setUp()
        self.fx.flow = self.fx.make_flow(focus_timeout=2.0)
        self.fx.ready()
        self.sid = self.fx.scope.session_id
        self.callbacks = []
        self.outcomes = []
        self.page = SimpleNamespace(runJavaScript=lambda script, callback: self.callbacks.append(callback))
        self.token = object()
        self.run = SimpleNamespace(enabled=True)
        self.runtime = SimpleNamespace(
            _runs={self.sid: self.run}, scheduler=self.fx.flow,
            controller=SimpleNamespace(can_accept_target=lambda sid: True),
            pending_context=lambda sid: (self.fx.scope, 1, self.token, self.page),
            submit_pending=self._submit,
        )
        self.scanner = PendingReplyScanner(self.runtime, clock=lambda: self.fx.now, interval=1.0)
        patcher = patch("ui.reception_pending.build_pending_script", return_value="READ_ONLY_SCRIPT")
        patcher.start()
        self.addCleanup(patcher.stop)

    def _submit(self, sid, token, candidate):
        self.assertEqual((sid, token), (self.sid, self.token))
        outcome = self.fx.flow.observe_pending(candidate)
        self.outcomes.append((candidate.observed_at, outcome.status, outcome.reason))
        return outcome

    def _result(self):
        payload = result("pending-a")
        payload["candidates"][0].update(shop_id=self.fx.scope.shop_id, buyer_id="buyer-A",
                                         conversation_id="conversation-A")
        return payload

    def test_read_started_before_live_timeout_does_not_requeue_after_callback(self):
        self.scanner.tick()
        old_callback = self.callbacks[-1]
        read_started = self.fx.now
        self.fx.now += 0.2
        self.assertEqual(self.fx.flow.observe(self.fx.event("pending-a")).status, "QUEUED")
        request = self.fx.flow.next_target(self.fx.scope, 1)
        self.fx.now = request.expires_at
        self.fx.flow.expire()
        self.fx.now += 0.1
        old_callback(self._result())
        self.assertEqual(self.outcomes[-1][0], read_started)
        self.assertNotEqual(self.outcomes[-1][1], "QUEUED")
        self.assertEqual(self.fx.flow.metadata(self.fx.scope)["queued"], 0)
        self.assertIsNone(self.fx.flow.focus_complete(request, StoreFocusFailure(request, "REQUEST_EXPIRED")))
        self.assertEqual(self.fx.adapter.received, [])

        # A read actually started after the timeout can establish a new proof.
        self.scanner.tick()
        new_callback = self.callbacks[-1]
        self.assertIsNot(new_callback, old_callback)
        new_callback(self._result())
        self.assertEqual(self.outcomes[-1][1], "QUEUED")
        self.assertEqual(self.fx.flow.metadata(self.fx.scope)["queued"], 1)
        count = len(self.outcomes)
        old_callback(self._result())
        self.assertEqual(len(self.outcomes), count)
        self.assertEqual(self.fx.adapter.received, [])

    def test_read_started_before_live_queue_expiration_requires_new_read(self):
        for mode in ("expire", "next_target"):
            with self.subTest(mode=mode):
                fx = fixtures.ReceptionStoreDispatchTests()
                fx.setUp()
                fx.flow = fx.make_flow(max_event_age=4.0)
                fx.now -= 3.0
                fx.ready()
                fx.now += 3.0
                sid = fx.scope.session_id
                callbacks, outcomes = [], []
                page = SimpleNamespace(runJavaScript=lambda script, callback: callbacks.append(callback))
                token = object()
                runtime = SimpleNamespace(
                    _runs={sid: SimpleNamespace(enabled=True)}, scheduler=fx.flow,
                    controller=SimpleNamespace(can_accept_target=lambda _: True),
                    pending_context=lambda _: (fx.scope, 1, token, page),
                    submit_pending=lambda _sid, _token, candidate: outcomes.append(fx.flow.observe_pending(candidate)) or outcomes[-1],
                )
                scanner = PendingReplyScanner(runtime, clock=lambda: fx.now, interval=1.0)
                scanner.tick()
                callback = callbacks[-1]
                fx.now += 0.2
                event = fx.event("pending-a", observed_at=fx.now - 3.0)
                self.assertEqual(fx.flow.observe(event).status, "QUEUED")
                fx.now += 1.1
                if mode == "expire":
                    fx.flow.expire()
                else:
                    self.assertIsNone(fx.flow.next_target(fx.scope, 1))
                raw = result("pending-a")
                raw["candidates"][0].update(shop_id=fx.scope.shop_id, buyer_id="buyer-A",
                                             conversation_id="conversation-A")
                callback(raw)
                self.assertNotEqual(outcomes[-1].status, "QUEUED")
                self.assertEqual(fx.flow.metadata(fx.scope)["queued"], 0)
                fx.now += 0.001
                scanner.tick()
                callbacks[-1](raw)
                self.assertEqual(outcomes[-1].status, "QUEUED")

    def test_equal_read_timestamp_does_not_prove_it_followed_expiry(self):
        now = self.fx.now
        candidate = lambda observed: StorePendingCandidate(self.fx.scope, 1, self.fx.message("pending-a"), observed,
            account_verified=True, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, latest_incoming_verified=True,
            pending_reply_verified=True, observation_complete=True)
        self.assertEqual(self.fx.flow.observe_pending(candidate(now)).status, "QUEUED")
        request = self.fx.flow.next_target(self.fx.scope, 1)
        self.fx.now = request.expires_at
        self.fx.flow.expire()
        self.assertNotEqual(self.fx.flow.observe_pending(candidate(self.fx.now)).status, "QUEUED")
        self.fx.now += 0.001
        self.assertEqual(self.fx.flow.observe_pending(candidate(self.fx.now)).status, "QUEUED")


if __name__ == "__main__":
    unittest.main()
