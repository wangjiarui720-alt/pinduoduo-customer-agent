"""Do not overwrite an in-flight source request when retrying cleanup."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from tests import test_reception_store_source as fixtures


class StopRetryPendingTests(unittest.TestCase):
    fixture_type = fixtures.OwnedNativeStoreSourceTests
    fixture_test = "test_stop_drops_late_poll_and_reentrant_stop_does_not_erase_cleanup_request"

    @classmethod
    def setUpClass(cls):
        cls.fixture_type.setUpClass()

    def setUp(self):
        self.f = self.fixture_type(self.fixture_test)
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)

    def pending_preflight_during_unconfirmed_stop(self):
        f = self.f
        if hasattr(f, "start"):
            f.start()
        else:
            f.source.start_preflight()
            f.source.tick()
            f.respond("preflight")
            f.controller._epochs[f.sid] = 1
            self.assertTrue(f.source.start(f.sid, f.token))
            f.respond("start")
        self.assertTrue(f.source.stop(f.sid, f.token))
        f.respond("stop", cleanup_verified=False)
        ctx = f.source._contexts[f.sid]
        self.assertTrue(ctx.cleanup_done)
        self.assertFalse(ctx.cleanup_confirmed)
        self.assertIn(f.sid, f.source._blocked)
        # Inject a same-context in-flight read to exercise request ownership;
        # this does not establish that real Qt exposes this interleaving.
        f.source._request(f.sid, ctx, "preflight")
        return f.source._pending[f.sid]

    def test_inflight_request_is_not_overwritten_by_cleanup_retry(self):
        pending = self.pending_preflight_during_unconfirmed_stop()
        f = self.f
        stop_count = len([call for call in f.page.calls if call[0] == "stop"])
        f.source.tick()
        self.assertIs(f.source._pending[f.sid], pending)
        self.assertEqual(len([call for call in f.page.calls if call[0] == "stop"]), stop_count)
        self.assertFalse(f.source._contexts[f.sid].cleanup_confirmed)
        self.assertIsNone(f.source.capability(f.sid))

    def test_timed_out_pending_is_followed_by_cleanup_retry(self):
        pending = self.pending_preflight_during_unconfirmed_stop()
        f = self.f
        f.now = pending.deadline + 0.01
        f.source.tick()
        self.assertEqual(f.source._pending[f.sid].action, "stop")
        self.assertIsNot(f.source._pending[f.sid], pending)
        self.assertFalse(f.source._contexts[f.sid].cleanup_confirmed)
        f.respond("stop")
        self.assertTrue(f.source._contexts[f.sid].cleanup_confirmed)

    def test_completed_pending_allows_retry_and_late_callback_cannot_remove_it(self):
        pending = self.pending_preflight_during_unconfirmed_stop()
        f = self.f
        old_call = next(call for call in reversed(f.page.calls) if call[0] == "preflight")
        f.respond("preflight")
        self.assertNotIn(f.sid, f.source._pending)
        f.source.tick()
        retry = f.source._pending[f.sid]
        self.assertEqual(retry.action, "stop")
        old_call[2](f.result(old_call))
        self.assertIs(f.source._pending[f.sid], retry)
        self.assertFalse(f.source._contexts[f.sid].cleanup_confirmed)
        f.respond("stop")
        self.assertTrue(f.source._contexts[f.sid].cleanup_confirmed)


class PddStopRetryPendingTests(StopRetryPendingTests):
    fixture_type = fixtures.OwnedNativeStorePinduoduoSourceTests
    fixture_test = "test_preflight_is_readonly_and_exposes_pdd_capability"


if __name__ == "__main__":
    unittest.main()
