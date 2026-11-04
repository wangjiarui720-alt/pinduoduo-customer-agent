"""Original native SDK cleanup witness contract; all data/page I/O is synthetic.

A witness proves only the retirement of one original source context and run.
New context defaults or stale callbacks cannot be treated as its confirmation.
"""
import unittest

from tests import test_reception_store_source as fixture_module


class NativeSourceCleanupWitnessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture_module.OwnedNativeStoreSourceTests.setUpClass()

    def setUp(self):
        self.f = fixture_module.OwnedNativeStoreSourceTests(
            'test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
        self.f.setUp()
        self.addCleanup(self.f.tearDown)
        self.f.start()
        self.source, self.sid, self.token = self.f.source, self.f.sid, self.f.token
        self.witness = self.source.capture_cleanup_witness(self.sid, self.token)
        self.assertIsNotNone(self.witness)

    def confirmed(self, sid=None, token=None, witness=None):
        value = self.source.cleanup_witness_confirmed(
            self.sid if sid is None else sid,
            self.token if token is None else token,
            self.witness if witness is None else witness)
        self.assertIs(type(value), bool)
        return value

    def test_active_or_stop_pending_never_counts_as_confirmed(self):
        self.assertFalse(self.confirmed())
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.assertFalse(self.confirmed())

    def test_only_original_successful_stop_confirms_original_witness(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop')
        self.assertTrue(self.confirmed())

    def test_unverified_stop_never_confirms(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop', status='ERROR', cleanup_verified=False)
        self.assertFalse(self.confirmed())

    def test_not_started_reply_cannot_confirm_a_previously_active_subscription(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop', status='STOPPED', cleanup_verified=True, unsubscribe_called=False,
            subscription_installed=False, handle_verified=False, cleanup_reason='not_started')
        self.assertFalse(self.confirmed())

    def test_stop_from_wrong_renderer_epoch_never_confirms(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop', document_epoch='333333.1')
        self.assertFalse(self.confirmed())

    def test_stop_from_wrong_renderer_owner_never_confirms(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        call = next(c for c in reversed(self.f.page.calls) if c[0] == 'stop')
        old = call[1]['ownerToken']
        other = ('0' if old[0] != '0' else '1') + old[1:]
        self.f.respond('stop', owner_token=other)
        self.assertFalse(self.confirmed())

    def test_stop_with_unverified_handle_never_confirms(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop', handle_verified=False)
        self.assertFalse(self.confirmed())

    def test_stop_without_unsubscribe_called_never_confirms(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop', unsubscribe_called=False)
        self.assertFalse(self.confirmed())

    def test_stop_without_installed_subscription_never_confirms(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop', subscription_installed=False)
        self.assertFalse(self.confirmed())

    def test_stop_without_acknowledged_start_never_confirms(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop', start_acknowledged=False)
        self.assertFalse(self.confirmed())

    def test_stop_with_remaining_active_subscription_never_confirms(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop', active=True)
        self.assertFalse(self.confirmed())

    def test_stop_with_cleanup_diagnostic_never_confirms(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop', diagnostics=['INGRESS_CLEANUP_UNVERIFIED'])
        self.assertFalse(self.confirmed())

    def test_wrong_sid_run_and_forged_witness_never_confirm(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop')
        self.assertTrue(self.confirmed())
        self.assertFalse(self.confirmed(sid='different-synthetic-store'))
        self.assertFalse(self.confirmed(token=object()))
        self.assertFalse(self.confirmed(witness=object()))

    def test_different_source_instance_cannot_accept_witness(self):
        other = fixture_module.OwnedNativeStoreSourceTests(
            'test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
        other.setUp()
        self.addCleanup(other.tearDown)
        other.start()
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop')
        self.assertTrue(self.confirmed())
        self.assertIs(other.source.cleanup_witness_confirmed(self.sid, self.token, self.witness), False)

    def test_pinduoduo_active_run_cannot_capture_douyin_witness(self):
        fixture_module.OwnedNativeStorePinduoduoSourceTests.setUpClass()
        other = fixture_module.OwnedNativeStorePinduoduoSourceTests(
            'test_preflight_is_readonly_and_exposes_pdd_capability')
        other.setUp()
        self.addCleanup(other.tearDown)
        other.source.start_preflight()
        other.source.tick()
        other.respond('preflight')
        other.controller._epochs[other.sid] = 1
        self.assertTrue(other.source.start(other.sid, other.token))
        other.respond('start')
        self.assertIsNone(other.source.capture_cleanup_witness(other.sid, other.token))

    def test_release_witness_is_bounded_idempotent_and_fails_closed(self):
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.f.respond('stop')
        self.assertTrue(self.confirmed())
        self.assertIs(self.source.release_cleanup_witness(self.sid, self.token, self.witness), True)
        self.assertFalse(self.confirmed())
        self.assertIs(self.source.release_cleanup_witness(self.sid, self.token, self.witness), False)

    def test_release_session_invalidates_witness_even_with_later_stop_success(self):
        self.assertFalse(self.source.release_session(self.sid))
        self.assertFalse(self.confirmed())
        self.f.respond('stop')
        self.assertTrue(self.source.release_session(self.sid))
        self.assertFalse(self.confirmed())

    def test_dispose_invalidates_witness(self):
        self.source.dispose()
        self.assertFalse(self.confirmed())

    def test_repeated_capture_is_bounded_to_same_original_run(self):
        copies = [self.source.capture_cleanup_witness(self.sid, self.token) for _ in range(100)]
        nonempty = [value for value in copies if value is not None]
        self.assertLessEqual(len({id(value) for value in nonempty}), 1)
        self.assertTrue(all(value is self.witness for value in nonempty))
        self.assertIsNone(self.source.capture_cleanup_witness(self.sid, object()))

    def test_new_context_default_true_does_not_confirm_old_failed_run(self):
        old = self.source._contexts[self.sid]
        self.f.host._identity_epochs[self.sid] = 2
        self.source.tick()
        self.f.respond('stop', status='ERROR', cleanup_verified=False)
        self.assertFalse(old.cleanup_confirmed)
        self.f.now += 6.0
        self.source.tick()
        self.source.tick()
        self.f.respond('preflight')
        new = self.source._contexts[self.sid]
        self.assertIsNot(new, old)
        self.assertTrue(self.source.metadata(self.sid)['cleanup_confirmed'])
        self.assertFalse(self.confirmed())

    def test_late_old_stop_callback_cannot_confirm_new_run(self):
        # A clean stop is required before another run can start.
        self.assertTrue(self.source.stop(self.sid, self.token))
        old_stop = next(call for call in reversed(self.f.page.calls) if call[0] == 'stop')
        # Only a verified stop permits another run. A late duplicate callback
        # from that old request must not confirm the new run's witness.
        self.f.respond('stop')
        self.f.now += 6.0
        self.source.tick()
        self.source.tick()
        self.f.respond('preflight')
        new_token = object()
        self.assertTrue(self.source.start(self.sid, new_token))
        self.f.respond('start')
        new_witness = self.source.capture_cleanup_witness(self.sid, new_token)
        self.assertIsNotNone(new_witness)
        old_stop[2](self.f.result(old_stop))
        self.assertIs(self.source.cleanup_witness_confirmed(self.sid, new_token, new_witness), False)
        self.assertTrue(self.confirmed())

    def test_failed_stop_cannot_rearm_or_be_cleared_by_late_callback(self):
        self.f.host._identity_epochs[self.sid] = 2
        self.source.tick()
        old_stop = next(call for call in reversed(self.f.page.calls) if call[0] == 'stop')
        self.f.respond('stop', status='ERROR', cleanup_verified=False)
        self.assertTrue(self.source.metadata(self.sid)['receive_result_unverified'])
        self.assertFalse(self.confirmed())
        old_stop[2](self.f.result(old_stop))
        self.assertTrue(self.source.metadata(self.sid)['receive_result_unverified'])
        self.assertFalse(self.confirmed())
        self.f.now += 6.0
        self.source.tick()
        self.assertFalse(self.source.start(self.sid, object()))


if __name__ == '__main__':
    unittest.main()
