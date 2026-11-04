"""Owned PDD source keeps request ownership across activity-hold callbacks."""
import os
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from tests import test_reception_store_source as fixtures


class PddActivityHoldReentry(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.OwnedNativeStorePinduoduoSourceTests.setUpClass()

    def setUp(self):
        self.f = fixtures.OwnedNativeStorePinduoduoSourceTests(
            'test_preflight_is_readonly_and_exposes_pdd_capability')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)
        f = self.f
        f.source.start_preflight()
        f.source.tick()
        f.respond('preflight')
        f.controller._epochs[f.sid] = 1
        self.assertTrue(f.source.start(f.sid, f.token))
        f.respond('start')

    def test_release_during_poll_hold_does_not_submit_or_leak(self):
        f, release = self.f, Mock()
        def hold(_page):
            request = f.source._pending.get(f.sid)
            if getattr(request, 'action', None) == 'poll':
                self.assertFalse(f.source.release_session(f.sid))
                return release
            return lambda: None
        with patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
            count = len(f.page.calls)
            f.source.tick()
            actions = [call[0] for call in f.page.calls[count:]]
            self.assertEqual(actions, ['stop'])
            self.assertEqual(f.source._pending[f.sid].action, 'stop')
            release.assert_called_once_with()
        f.respond('stop')
        self.assertTrue(f.source.release_session(f.sid))

    def test_replaced_context_and_pending_are_not_overwritten(self):
        f, release = self.f, Mock()
        old = f.source._contexts[f.sid]
        new = type(old)(old.owned, old.generation + 1)
        sentinel = object()
        def hold(_page):
            f.source._contexts[f.sid] = new
            f.source._pending[f.sid] = sentinel
            return release
        try:
            with patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
                count = len(f.page.calls)
                f.source.tick()
                self.assertEqual(len(f.page.calls), count)
                self.assertIs(f.source._contexts[f.sid], new)
                self.assertIs(f.source._pending[f.sid], sentinel)
                release.assert_called_once_with()
        finally:
            f.source._pending.pop(f.sid, None)
            f.source._contexts[f.sid] = old

    def test_replaced_run_cancels_original_without_clearing_new_run(self):
        f, release = self.f, Mock()
        ctx = f.source._contexts[f.sid]
        old = ctx.run
        newer = replace(old, token=object())
        def hold(_page):
            ctx.run = newer
            return release
        try:
            with patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
                count = len(f.page.calls)
                f.source.tick()
                self.assertEqual(len(f.page.calls), count)
                self.assertIs(ctx.run, newer)
                self.assertNotIn(f.sid, f.source._pending)
                release.assert_called_once_with()
        finally:
            ctx.run = old

    def test_reentrant_release_during_stop_hold_keeps_cleanup_request(self):
        f, release = self.f, Mock()
        def hold(_page):
            self.assertEqual(f.source._pending[f.sid].action, 'stop')
            self.assertFalse(f.source.release_session(f.sid))
            return release
        with patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
            self.assertTrue(f.source.stop(f.sid, f.token))
            self.assertEqual(f.source._pending[f.sid].action, 'stop')
            release.assert_not_called()
            f.respond('stop')
            release.assert_called_once_with()
        self.assertTrue(f.source.release_session(f.sid))

    def test_failed_release_after_lost_poll_is_not_retried_or_submitted(self):
        f, release = self.f, Mock(side_effect=RuntimeError('synthetic release error'))
        def hold(_page):
            self.assertFalse(f.source.release_session(f.sid))
            return release
        # Nested stop uses its own activity hold; reentry is only on poll.
        first = [True]
        def selective_hold(page):
            if first[0]:
                first[0] = False
                return hold(page)
            return lambda: None
        with patch('ui.reception_native_input.hold_owned_page_active', side_effect=selective_hold):
            count = len(f.page.calls)
            f.source.tick()
            self.assertEqual([call[0] for call in f.page.calls[count:]], ['stop'])
            self.assertEqual(f.source._pending[f.sid].action, 'stop')
            release.assert_called_once_with()
        f.respond('stop')

    def test_lost_poll_still_releases_when_old_timer_cleanup_raises(self):
        f, release = self.f, Mock()
        old = f.source._contexts[f.sid]
        new = type(old)(old.owned, old.generation + 1)
        sentinel = object()
        original_drop = f.source._drop_request
        def hold(_page):
            f.source._contexts[f.sid] = new
            f.source._pending[f.sid] = sentinel
            f.source._drop_request = Mock(side_effect=RuntimeError('synthetic timer failure'))
            return release
        try:
            with patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
                count = len(f.page.calls)
                f.source.tick()
                self.assertEqual(len(f.page.calls), count)
                self.assertIs(f.source._pending[f.sid], sentinel)
                release.assert_called_once_with()
        finally:
            f.source._drop_request = original_drop
            f.source._pending.pop(f.sid, None)
            f.source._contexts[f.sid] = old


if __name__ == '__main__':
    unittest.main()
