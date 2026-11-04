"""Pre-dispatch lifecycle using temporary registry and synthetic Qt pages."""
import unittest
from unittest.mock import Mock, patch

from tests import test_reception_store_source as fixtures
import ui.reception_store_source as source_module


class PreDispatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.OwnedNativeStoreSourceTests.setUpClass()
        fixtures.OwnedNativeStorePinduoduoSourceTests.setUpClass()

    def make_fixture(self, platform):
        cls = (fixtures.OwnedNativeStoreSourceTests if platform == 'douyin'
               else fixtures.OwnedNativeStorePinduoduoSourceTests)
        f = cls('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe'
                if platform == 'douyin' else 'test_pdd_release_requires_stop_ack_and_never_restarts')
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.addCleanup(f.tearDown)
        f.source.start_preflight()
        f.source.tick()
        f.respond('preflight')
        f.controller._epochs[f.sid] = 1
        self.assertTrue(f.source.start(f.sid, f.token))
        f.respond('start')
        return f

    def test_expired_before_dispatch_never_submits_poll(self):
        for platform in ('douyin', 'pinduoduo'):
            with self.subTest(platform=platform):
                f = self.make_fixture(platform)
                builder = source_module.build_source_script
                def delayed(action, *args, **kwargs):
                    result = builder(action, *args, **kwargs)
                    if action == 'poll':
                        f.now += f.source.timeout
                    return result
                with patch.object(source_module, 'build_source_script', side_effect=delayed):
                    f.source.tick()
                self.assertFalse(any(c[0] == 'poll' for c in f.page.calls))
                self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
                self.assertEqual(f.events, [])

    def test_clock_reentry_keeps_new_request_and_releases_old_timer(self):
        f = self.make_fixture('douyin')
        builder = source_module.build_source_script
        saved, successor = {}, object()
        def build(action, *args, **kwargs):
            result = builder(action, *args, **kwargs)
            if action == 'poll':
                saved['old'] = f.source._pending[f.sid]
                def clock():
                    f.source._pending[f.sid] = successor
                    return f.now
                f.source.clock = clock
            return result
        try:
            with patch.object(source_module, 'build_source_script', side_effect=build):
                f.source.tick()
            self.assertIs(f.source._pending[f.sid], successor)
            self.assertIsNone(saved['old'].timer)
            self.assertFalse(any(c[0] == 'poll' for c in f.page.calls))
            self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        finally:
            f.source.clock = lambda: f.now
            f.source._pending.pop(f.sid, None)

    def test_pdd_expired_predispatch_releases_activity_once(self):
        f = self.make_fixture('pinduoduo')
        builder = source_module.build_source_script
        releases = []
        def delayed(action, *args, **kwargs):
            result = builder(action, *args, **kwargs)
            if action == 'poll':
                f.now += f.source.timeout
            return result
        def hold(_page):
            release = Mock()
            releases.append(release)
            return release
        with patch.object(source_module, 'build_source_script', side_effect=delayed), \
                patch('ui.reception_native_input.hold_owned_page_active', side_effect=hold):
            f.source.tick()
        self.assertTrue(releases)
        releases[0].assert_called_once_with()
        self.assertFalse(any(c[0] == 'poll' for c in f.page.calls))
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])

    def test_context_or_run_replaced_before_dispatch_is_not_used(self):
        for replacement in ('context', 'run'):
            with self.subTest(replacement=replacement):
                f = self.make_fixture('douyin')
                builder = source_module.build_source_script
                ctx = f.source._contexts[f.sid]
                old_run = ctx.run
                saved = {}
                def build(action, *args, **kwargs):
                    result = builder(action, *args, **kwargs)
                    if action == 'poll':
                        saved['request'] = f.source._pending[f.sid]
                        if replacement == 'context':
                            f.source._contexts[f.sid] = type(ctx)(ctx.owned, ctx.generation + 1)
                        else:
                            ctx.run = object()
                    return result
                try:
                    with patch.object(source_module, 'build_source_script', side_effect=build):
                        f.source.tick()
                    self.assertFalse(any(c[0] == 'poll' for c in f.page.calls))
                    self.assertIsNone(saved['request'].timer)
                    self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
                finally:
                    f.source._contexts[f.sid] = ctx
                    ctx.run = old_run

    def test_cleanup_release_error_preserves_successor_and_marks_unknown(self):
        f = self.make_fixture('douyin')
        builder = source_module.build_source_script
        successor = object()
        def build(action, *args, **kwargs):
            result = builder(action, *args, **kwargs)
            if action == 'poll':
                old = f.source._pending[f.sid]
                old.release_activity = Mock(side_effect=RuntimeError('synthetic release failure'))
                f.source._pending[f.sid] = successor
            return result
        try:
            with patch.object(source_module, 'build_source_script', side_effect=build):
                f.source.tick()
            self.assertIs(f.source._pending[f.sid], successor)
            self.assertFalse(any(c[0] == 'poll' for c in f.page.calls))
            self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        finally:
            f.source._pending.pop(f.sid, None)

    def test_stop_is_dispatched_for_retired_run_and_can_be_confirmed(self):
        for platform in ('douyin', 'pinduoduo'):
            with self.subTest(platform=platform):
                f = self.make_fixture(platform)
                self.assertTrue(f.source.stop(f.sid, f.token))
                self.assertEqual(f.page.calls[-1][0], 'stop')
                self.assertTrue(f.source._contexts[f.sid].run.retired)
                f.respond('stop')
                self.assertTrue(f.source.metadata(f.sid)['cleanup_confirmed'])

if __name__ == '__main__':
    unittest.main()
