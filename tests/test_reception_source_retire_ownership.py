"""Retire ownership on synchronous release; synthetic Qt pages only."""
import os
import unittest
from dataclasses import replace
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from tests import test_reception_store_source as fixtures

class Candidate(unittest.TestCase):
    idle_stop_inspection = 'owned-stop-inspection-v2'

    @classmethod
    def setUpClass(cls): fixtures.OwnedNativeStoreSourceTests.setUpClass()
    def setUp(self):
        self.f = fixtures.OwnedNativeStoreSourceTests('test_stop_drops_late_poll_and_reentrant_stop_does_not_erase_cleanup_request')
        self.f.setUp(); self.addCleanup(self.f.doCleanups); self.addCleanup(self.f.tearDown)
        self.f.start(); self.f.source.tick()
        self.old = self.f.source._pending[self.f.sid]
    def test_new_pending_is_preserved_then_stop_can_retry(self):
        f = self.f; fresh = object()
        self.old.release_activity = lambda: f.source._pending.__setitem__(f.sid, fresh)
        f.source.stop(f.sid, f.token)
        self.assertIs(f.source._pending[f.sid], fresh)
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertFalse(f.source.metadata(f.sid)['cleanup_confirmed'])
        f.source._pending.pop(f.sid)
        f.source.tick()
        self.assertEqual(f.source._pending[f.sid].action, 'stop')
        f.respond('stop')
        self.assertTrue(f.source.metadata(f.sid)['cleanup_confirmed'])
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
    def test_release_exception_does_not_claim_success_and_retry_works(self):
        f = self.f
        def fail(): raise ValueError('synthetic release failure')
        self.old.release_activity = fail
        f.source.stop(f.sid, f.token)
        self.assertNotIn(f.sid, f.source._pending)
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertFalse(f.source.metadata(f.sid)['cleanup_confirmed'])
        f.source.tick()
        self.assertEqual(f.source._pending[f.sid].action, 'stop')
        f.respond('stop')
        self.assertTrue(f.source.metadata(f.sid)['cleanup_confirmed'])
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
    def test_release_session_waits_for_confirmed_stop_after_release_error(self):
        f = self.f
        def fail(): raise ValueError('synthetic release failure')
        self.old.release_activity = fail
        self.assertFalse(f.source.release_session(f.sid))
        self.assertIn(f.sid, f.source._contexts)
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertFalse(f.source._contexts[f.sid].cleanup_confirmed)
        self.assertFalse(f.source.release_session(f.sid))
        self.assertEqual(f.source._pending[f.sid].action, 'stop')
        f.respond('stop')
        self.assertTrue(f.source.release_session(f.sid))
    def test_release_installs_new_pending_then_raises(self):
        f = self.f; fresh = object()
        def reenter():
            f.source._pending[f.sid] = fresh
            raise ValueError('synthetic release failure')
        self.old.release_activity = reenter
        f.source.stop(f.sid, f.token)
        self.assertIs(f.source._pending[f.sid], fresh)
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertFalse(f.source.metadata(f.sid)['cleanup_confirmed'])
        f.source._pending.pop(f.sid)
        f.source.tick(); self.assertEqual(f.source._pending[f.sid].action, 'stop')
        f.respond('stop')
    def test_warning_signal_can_replace_pending_before_old_drop(self):
        f = self.f
        fresh = replace(self.old, token=object(), timer=None, release_activity=None)
        epoch = f.host._identity_epochs[f.sid]
        def replace_pending(sid): f.source._pending[sid] = fresh
        f.source.capability_changed.connect(replace_pending)
        try:
            # Account drift creates a real warning before the old poll is
            # released. An interrupted poll on the same scope waits for proof.
            f.host._identity_epochs[f.sid] = epoch + 1
            f.source.stop(f.sid, f.token)
            self.assertIs(f.source._pending[f.sid], fresh)
            self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
            self.assertFalse(f.source.metadata(f.sid)['cleanup_confirmed'])
        finally:
            f.source.capability_changed.disconnect(replace_pending)
            f.source._pending.pop(f.sid, None)
            f.host._identity_epochs[f.sid] = epoch
        f.source.tick(); self.assertEqual(f.source._pending[f.sid].action, 'stop')
        f.respond('stop')
    def test_warning_signal_replaces_context_and_pending_before_old_drop(self):
        f = self.f; old = self.old.context; newer = type(old)(old.owned, old.generation + 1); fresh = object()
        def reenter(sid):
            f.source._contexts[sid] = newer
            f.source._pending[sid] = fresh
        f.source.capability_changed.connect(reenter)
        try:
            f.source.stop(f.sid, f.token)
            self.assertIs(f.source._contexts[f.sid], newer)
            self.assertIs(f.source._pending[f.sid], fresh)
            self.assertFalse(old.cleanup_confirmed)
            self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        finally:
            f.source.capability_changed.disconnect(reenter)
            f.source._pending.pop(f.sid, None)
            f.source._contexts[f.sid] = old
    def test_release_replaces_run_and_pending_after_old_drop(self):
        f = self.f; ctx = self.old.context; original = ctx.run; newer = replace(original, token=object()); fresh = object()
        def reenter():
            ctx.run = newer
            f.source._pending[f.sid] = fresh
        self.old.release_activity = reenter
        try:
            f.source.stop(f.sid, f.token)
            self.assertIs(ctx.run, newer)
            self.assertIs(f.source._pending[f.sid], fresh)
            self.assertFalse(ctx.cleanup_confirmed)
            self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        finally:
            f.source._pending.pop(f.sid, None)
            ctx.run = original
    def test_release_reenters_stop_and_synchronously_completes(self):
        f = self.f; original = f.page.runJavaScript
        def run(script, callback):
            original(script, callback)
            call = f.page.calls[-1]
            if call[0] == 'stop': callback(f.result(call))
        f.page.runJavaScript = run
        self.old.release_activity = lambda: f.source.stop(f.sid, f.token)
        f.source.stop(f.sid, f.token)
        self.assertEqual(sum(call[0] == 'stop' for call in f.page.calls), 1)
        self.assertTrue(f.source._contexts[f.sid].cleanup_confirmed)
        self.assertEqual(f.source.states[f.sid]['phase'], 'STOPPED')
        self.assertEqual(f.source.states[f.sid]['reason'], 'CLEANUP_CONFIRMED')
    def test_normal_retire_still_dispatches_and_confirms_stop(self):
        f = self.f
        f.source.stop(f.sid, f.token)
        self.assertEqual(f.source._pending[f.sid].action, 'stop')
        self.assertFalse(f.source.metadata(f.sid).get('receive_result_unverified', False))
        f.respond('stop', stop_inspection=self.idle_stop_inspection)
        self.assertTrue(f.source.metadata(f.sid)['cleanup_confirmed'])
        self.assertFalse(f.source.metadata(f.sid).get('receive_result_unverified', False))

    def test_stop_without_matching_receipt_keeps_receive_warning(self):
        f = self.f
        f.source.stop(f.sid, f.token)
        f.respond('stop', registration_cut=9, stop_inspection=self.idle_stop_inspection)
        self.assertTrue(f.source.metadata(f.sid)['cleanup_confirmed'])
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])

class PddCandidate(Candidate):
    idle_stop_inspection = 'owned-pdd-idle-stop-v1'

    @classmethod
    def setUpClass(cls): fixtures.OwnedNativeStorePinduoduoSourceTests.setUpClass()
    def setUp(self):
        self.f = fixtures.OwnedNativeStorePinduoduoSourceTests('test_pdd_release_requires_stop_ack_and_never_restarts')
        self.f.setUp(); self.addCleanup(self.f.doCleanups); self.addCleanup(self.f.tearDown)
        f = self.f
        f.source.start_preflight(); f.source.tick(); f.respond('preflight')
        f.controller._epochs[f.sid] = 1
        self.assertTrue(f.source.start(f.sid, f.token)); f.respond('start')
        f.source.tick(); self.old = f.source._pending[f.sid]

class Preflight(unittest.TestCase):
    @classmethod
    def setUpClass(cls): fixtures.OwnedNativeStoreSourceTests.setUpClass()
    def test_preflight_release_error_does_not_invent_receive_uncertainty(self):
        f = fixtures.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
        f.setUp(); self.addCleanup(f.doCleanups); self.addCleanup(f.tearDown)
        f.source.start_preflight(); f.source.tick(); pending = f.source._pending[f.sid]
        def fail(): raise ValueError('synthetic preflight release')
        pending.release_activity = fail
        f.source._retire(f.sid, pending.context, 'SCOPE_CHANGED')
        self.assertNotIn('receive_result_unverified', f.source.metadata(f.sid))
        self.assertNotIn(f.sid, f.source._pending)
        f.now += 6
        f.source.tick()
        self.assertIn(f.sid, f.source._pending)
        self.assertEqual(f.source._pending[f.sid].action, 'preflight')
        f.respond('preflight')
        self.assertIsNotNone(f.source.capability(f.sid))

if __name__ == '__main__': unittest.main(verbosity=2)
