"""PDD page-activity reentry must not dispatch against stale scope."""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from tests import test_reception_store_source as fixtures


class PddActivityHoldScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.OwnedNativeStorePinduoduoSourceTests.setUpClass()

    def setUp(self):
        self.f = fixtures.OwnedNativeStorePinduoduoSourceTests(
            'test_preflight_is_readonly_and_exposes_pdd_capability')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)

    def prepare(self):
        f = self.f
        f.source.start_preflight()
        f.source.tick()
        f.respond('preflight')
        f.controller._epochs[f.sid] = 1

    def start(self):
        self.prepare()
        f = self.f
        self.assertTrue(f.source.start(f.sid, f.token))
        f.respond('start')

    def drift_during_hold(self):
        f, release = self.f, Mock()
        def hold(_page):
            f.host._identity_epochs[f.sid] += 1
            return release
        return release, hold

    def test_preflight_drift_cancels_read_without_inventing_receive_loss(self):
        f = self.f
        release, hold = self.drift_during_hold()
        f.source.start_preflight()
        with patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
            f.source.tick()
            self.assertEqual(f.page.calls, [])
            release.assert_called_once_with()
            self.assertNotIn(f.sid, f.source._pending)
            self.assertNotIn('receive_result_unverified', f.source.metadata(f.sid))

    def test_start_drift_cancels_start_and_retains_warning(self):
        self.prepare()
        f = self.f
        release, hold = self.drift_during_hold()
        with patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
            before = len(f.page.calls)
            self.assertFalse(f.source.start(f.sid, f.token))
            self.assertEqual(len(f.page.calls), before)
            release.assert_called_once_with()
            self.assertNotIn(f.sid, f.source._pending)
            self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])

    def test_poll_drift_cancels_poll_and_retains_warning(self):
        self.start()
        f = self.f
        release, hold = self.drift_during_hold()
        with patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
            before = len(f.page.calls)
            f.source.tick()
            self.assertEqual(len(f.page.calls), before)
            release.assert_called_once_with()
            self.assertNotIn(f.sid, f.source._pending)
            self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])

    def test_stop_scope_drift_still_submits_cleanup(self):
        self.start()
        f = self.f
        release, hold = self.drift_during_hold()
        with patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
            before = len(f.page.calls)
            self.assertTrue(f.source.stop(f.sid, f.token))
            self.assertEqual([call[0] for call in f.page.calls[before:]], ['stop'])
            release.assert_not_called()
            f.respond('stop')
            release.assert_called_once_with()

    def test_scope_read_reentry_preserves_new_pending(self):
        self.start()
        f, release = self.f, Mock()
        old_valid, sentinel = f.source._valid, object()
        def hold(_page):
            def changed(sid, _ctx):
                f.source._pending[sid] = sentinel
                return True
            f.source._valid = changed
            return release
        try:
            with patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
                before = len(f.page.calls)
                f.source.tick()
                self.assertEqual(len(f.page.calls), before)
                self.assertIs(f.source._pending[f.sid], sentinel)
                release.assert_called_once_with()
        finally:
            f.source._valid = old_valid
            f.source._pending.pop(f.sid, None)


if __name__ == '__main__':
    unittest.main()
