import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock

from tests.test_reception_fleet_reconnect import Harness, _scope, record


class PageResumeTests(unittest.TestCase):
    def test_identity_timeout_needs_new_probe_and_resumes_same_document_once(self):
        h = self.harness()
        self.assertTrue(h.c.capture_page_resume('a', identity_timeout=True))
        h.c._tick_page_resumes()
        self.assertIn('a', h.c._page_resumes)
        h.host.account_states['a'] = 'unverified'
        h.c.identity_probe_verified('a')
        h.c._tick_page_resumes()
        self.assertIn('a', h.c._page_resumes)
        h.host.account_states['a'] = 'verified'
        h.source['a']['ready'] = True
        before = len(h.adapter.prepares)
        h.c._tick_page_resumes()
        h.c.tick()
        self.assertNotIn('a', h.c._page_resumes)
        self.assertEqual(len(h.adapter.prepares), before + 1)
        self.assertTrue(h.c.store_metadata('a')['ready'])

    def test_identity_timeout_cannot_restore_after_pause_epoch_change_or_unknown_send(self):
        for change in ('pause', 'epoch', 'identity_epoch', 'unknown', 'shop', 'timeout'):
            with self.subTest(change=change):
                h = self.harness()
                self.assertTrue(h.c.capture_page_resume('a', identity_timeout=True))
                h.c.identity_probe_verified('a')
                if change == 'pause': h.c.pause(['a'])
                elif change == 'epoch': h.host.auto_controller._epochs['a'] += 1
                elif change == 'identity_epoch': h.host._identity_epochs['a'] += 1
                elif change == 'unknown': h.unknown['a'] = True
                elif change == 'shop': h.registry.records['a']['shop_id'] = 'other'
                else: h.now += 121
                before = len(h.adapter.prepares)
                h.c._tick_page_resumes()
                self.assertNotIn('a', h.c._page_resumes)
                self.assertEqual(len(h.adapter.prepares), before)

    def test_pdd_identity_timeout_stops_with_exact_run_and_waits_for_fresh_checks(self):
        h = self.harness('pinduoduo')
        expect_stop = h.host.store_source.expect_identity_timeout_stop
        expect_stop.side_effect = lambda *_: h.adapter.metadata('a')['enabled']
        self.assertFalse(h.c.capture_page_resume('a'))
        expect_stop.assert_not_called()

        self.assertTrue(h.c.capture_page_resume('a', identity_timeout=True))
        expect_stop.assert_called_once_with('a', h.host.store_source.current_scope('a')[0])
        self.assertFalse(h.adapter.metadata('a')['enabled'])
        self.assertTrue(h.registry.get('a')['auto_reply_enabled'])
        self.assertEqual(h.c.store_metadata('a')['phase'], 'RECONNECTING')

        h.c._tick_page_resumes()
        self.assertIn('a', h.c._page_resumes)  # The saved identity is insufficient.
        h.source['a']['ready'] = False
        h.c.identity_probe_verified('a')
        h.c._tick_page_resumes()
        self.assertIn('a', h.c._page_resumes)  # A new identity alone is insufficient.
        h.source['a']['ready'] = True
        h.c._tick_page_resumes()
        h.c.tick()
        h.c._tick_page_resumes()
        self.assertEqual(h.adapter.runs['a'], 2)
        self.assertTrue(h.c.store_metadata('a')['ready'])

    def test_pdd_identity_timeout_requires_original_run_and_idle_dispatch(self):
        for case in ('different_run', 'in_flight'):
            with self.subTest(case=case):
                h = self.harness('pinduoduo')
                expect_stop = h.host.store_source.expect_identity_timeout_stop
                if case == 'different_run':
                    expect_stop.return_value = False
                else:
                    h.shutdown['a'] = {'in_flight': True}
                self.assertFalse(h.c.capture_page_resume('a', identity_timeout=True))
                self.assertNotIn('a', h.c._page_resumes)
                self.assertTrue(h.adapter.metadata('a')['enabled'])
                self.assertEqual(expect_stop.call_count, int(case == 'different_run'))

    def harness(self, platform='douyin'):
        h = Harness() if platform == 'douyin' else Harness([record('a', platform=platform)])
        h.host.page_states = {'a': ('ready', '')}
        h.document = '1:1000'
        h.host.store_source.current_scope = lambda sid: (NS(
            platform=platform, shop_id='shop-a', operator_id='user-a',
            document_epoch=h.document), 1)
        if platform == 'pinduoduo':
            h.host.store_source.expect_identity_timeout_stop = Mock(return_value=True)
            h.source['a']['ready'] = True

            def stop_runtime(sid, enabled):
                self.assertFalse(enabled)
                h.adapter.states[sid].update(enabled=False, ready=False, phase='PAUSED')
                return True

            h.host._set_auto_enabled = stop_runtime
            adapter = _scope['PinduoduoFleetAdapter'](h.host)
            adapter.prepare = h.adapter.prepare
            adapter.inspect = h.adapter.inspect
            adapter.metadata = h.adapter.metadata
            adapter.set_enabled = h.adapter.set_enabled
            h.c.adapters[platform] = h.c.fleet.adapters[platform] = adapter
        h.start()
        return h

    def loaded(self, h):
        h.host._identity_epochs['a'] += 1
        h.host.auto_controller._epochs['a'] += 1
        h.document = '2:2000'
        h.adapter.set_enabled('a', False)
        h.host.page_states['a'] = ('ready', '')
        h.host.account_states['a'] = 'verified'
        h.source['a']['ready'] = True

    def test_same_shop_fresh_document_readmits_once_through_normal_start(self):
        h = self.harness()
        self.assertTrue(h.c.capture_page_resume('a'))
        self.assertTrue(h.c.desired('a'))
        self.assertEqual(h.c.store_metadata('a')['phase'], 'RECONNECTING')
        h.c._tick_page_resumes()
        self.assertIn('a', h.c._page_resumes)  # Original document cannot resume.
        self.loaded(h)
        before = len(h.adapter.prepares)
        h.c._tick_page_resumes()
        h.c.tick()
        self.assertNotIn('a', h.c._page_resumes)
        self.assertEqual(len(h.adapter.prepares), before + 1)
        h.c._tick_page_resumes()
        self.assertEqual(len(h.adapter.prepares), before + 1)
        self.assertTrue(h.c.store_metadata('a')['ready'])

    def test_capture_requires_running_idle_verified_douyin(self):
        for change in ('paused', 'unknown', 'inflight', 'pending', 'account', 'ai', 'pdd'):
            with self.subTest(change=change):
                h = self.harness()
                if change == 'paused': h.c.pause(['a'])
                elif change == 'unknown': h.unknown['a'] = True
                elif change == 'inflight': h.shutdown['a'] = {'in_flight': True}
                elif change == 'pending': h.shutdown['a'] = {'pending': True}
                elif change == 'account': h.host.account_states['a'] = 'unverified'
                elif change == 'ai': h.registry.records['a']['ai_enabled'] = False
                else: h.registry.records['a']['platform'] = 'pinduoduo'
                self.assertFalse(h.c.capture_page_resume('a'))

    def test_resume_rejects_pause_identity_owner_unknown_send_and_timeout(self):
        for change in ('pause', 'shop', 'profile', 'page', 'expired', 'unknown', 'ai', 'delete', 'timeout'):
            with self.subTest(change=change):
                h = self.harness()
                self.assertTrue(h.c.capture_page_resume('a'))
                self.loaded(h)
                if change == 'pause': h.c.pause(['a'])
                elif change == 'shop': h.registry.records['a']['shop_id'] = 'other'
                elif change == 'profile': h.host.browsers['a'].profile = object()
                elif change == 'page': h.host.browsers['a'].view.page = lambda: object()
                elif change == 'expired': h.host.account_states['a'] = 'expired'
                elif change == 'unknown': h.unknown['a'] = True
                elif change == 'ai': h.registry.records['a']['ai_enabled'] = False
                elif change == 'delete': h.host._deleting_sessions.add('a')
                else: h.now += 121
                before = len(h.adapter.prepares)
                h.c._tick_page_resumes()
                self.assertNotIn('a', h.c._page_resumes)
                self.assertEqual(len(h.adapter.prepares), before)

    def test_waits_for_identity_fresh_source_and_sender_shutdown(self):
        h = self.harness()
        self.assertTrue(h.c.capture_page_resume('a'))
        self.loaded(h)
        for reason in ('identity', 'source', 'pending', 'same_document'):
            with self.subTest(reason=reason):
                h.host.account_states['a'] = 'unverified' if reason == 'identity' else 'verified'
                h.shutdown['a'] = {'pending': reason == 'pending'}
                h.document = '2:1000' if reason == 'same_document' else '2:2000'
                h.source['a']['ready'] = reason != 'source'
                h.c._tick_page_resumes()
                self.assertIn('a', h.c._page_resumes)
        h.document = '2:2000'
        h.c._tick_page_resumes()
        self.assertNotIn('a', h.c._page_resumes)

    def test_reentrant_manual_pause_during_source_probe_cannot_restart(self):
        h = self.harness()
        self.assertTrue(h.c.capture_page_resume('a'))
        self.loaded(h)
        original = h.host.store_source.current_scope
        def probe(sid):
            h.c.pause([sid])
            return original(sid)
        h.host.store_source.current_scope = probe
        before = len(h.adapter.prepares)
        h.c._tick_page_resumes()
        self.assertEqual(len(h.adapter.prepares), before)


if __name__ == '__main__':
    unittest.main()
