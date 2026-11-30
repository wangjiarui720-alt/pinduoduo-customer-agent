"""Production listener lifetime must cover a read and its retained retry."""
import shutil
import unittest

from tests import test_reception_store_dual_factory as factory_cases
from tests import test_reception_store_source as source_cases


class ProductionIngressLeaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        factory_cases.DualFactoryTests.setUpClass()
        source_cases.OwnedNativeStoreSourceTests.setUpClass()

    def setUp(self):
        self.factory = factory_cases.DualFactoryTests()
        self.factory.setUp()
        self.addCleanup(self.factory.tearDown)
        self.factory.build()
        self.production = self.factory.ui.store_source.native

    def source(self):
        f = source_cases.OwnedNativeStoreSourceTests()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.addCleanup(f.tearDown)
        f.source.timeout = self.production.timeout
        f.source.lease_ms = self.production.lease_ms
        f.preflight()
        f.controller._epochs[f.sid] = 1
        self.assertTrue(f.source.start(f.sid, f.token))
        f.respond('start', poll_replay='owned-poll-replay-v1')
        return f

    def test_production_has_room_for_two_reads_and_keeps_default_source_unchanged(self):
        self.assertGreaterEqual(self.production.lease_ms / 1000,
                                2*self.production.timeout + 30)
        from ui.reception_store_source import OwnedNativeStoreSource
        default_source = OwnedNativeStoreSource(self.factory.ui)
        self.addCleanup(default_source.dispose)
        self.assertEqual(default_source.lease_ms, 30000)
        self.assertFalse(self.factory.ui.auto_controller.is_enabled(self.factory.sid))

    def test_twenty_five_second_poll_delivers_once_without_resubscribing(self):
        f = self.source()
        f.source.tick()
        first = f.page.calls[-1]
        raw = f.result(first, poll_id=1, last_sequence=11, events=[f.event_row()])
        f.now += 25
        first[2](raw)
        first[2](raw)
        self.assertEqual(len(f.events), 1)
        self.assertEqual([c[0] for c in f.page.calls], ['preflight', 'start', 'poll'])
        self.assertFalse(f.source.metadata(f.sid).get('receive_result_unverified', False))

    def test_lost_callback_can_retry_same_poll_before_listener_lease_expires(self):
        f = self.source()
        f.source.tick()
        started, first = f.now, f.page.calls[-1]
        raw = f.result(first, poll_id=1, last_sequence=11, events=[f.event_row()])
        request = f.source._pending[f.sid]
        self.assertEqual(request.deadline-started, self.production.timeout)
        f.now = request.deadline + .01
        f.source.tick()
        retry = f.page.calls[-1]
        self.assertEqual((retry[0], retry[1]['pollId']), ('poll', 1))
        f.now += 25
        self.assertLess(f.now-started, first[1]['durationMs']/1000)
        first[2](raw)
        self.assertEqual(f.events, [])
        retry[2](raw)
        retry[2](raw)
        self.assertEqual(len(f.events), 1)
        self.assertFalse(f.source.metadata(f.sid).get('receive_result_unverified', False))
        self.assertEqual(sum(c[0] == 'start' for c in f.page.calls), 1)

    def test_two_missing_callbacks_still_stop_and_require_cleanup_proof(self):
        f = self.source()
        f.source.tick()
        for _ in range(2):
            f.now = f.source._pending[f.sid].deadline + .01
            f.source.tick()
        self.assertEqual(f.page.calls[-1][0], 'stop')
        self.assertEqual(f.events, [])
        self.assertFalse(f.source.start(f.sid, object()))


@unittest.skipUnless(shutil.which('node'), 'Node required for actual listener contract')
class ProductionIngressJavascriptTests(unittest.TestCase):
    def run_case(self, steps):
        from tests import test_reception_douyin_native_ingress as native_cases
        return native_cases.DouyinNativeIngressTests().run_case(steps)

    def test_configured_listener_replays_after_old_deadline_and_still_expires(self):
        from ui.reception_store_source import PRODUCTION_INGRESS_LEASE_MS
        duration = PRODUCTION_INGRESS_LEASE_MS
        cfg = {'durationMs': duration}
        out = self.run_case([
            {'action': 'start', 'cfg': {**cfg, 'pollId': 0}},
            {'kind': 'clock', 'value': 45000},
            {'kind': 'callback', 'id': 'OFFICIAL_MESSAGE_LONG_LEASE'},
            {'kind': 'model', 'id': 'OFFICIAL_MESSAGE_LONG_LEASE'},
            {'action': 'poll', 'cfg': {**cfg, 'pollId': 1}},
            {'kind': 'clock', 'value': 70000},
            {'action': 'poll', 'cfg': {**cfg, 'pollId': 1}},
            {'kind': 'clock', 'value': 70000+duration}, {'kind': 'timer'},
            {'action': 'poll', 'cfg': {**cfg, 'pollId': 2}},
            {'action': 'stop', 'cfg': {**cfg, 'inspectExpiredStop': True}},
        ])
        start, first, replay, expired, stopped = out['results']
        self.assertEqual(first['status'], 'ACTIVE')
        self.assertEqual([e['message_id'] for e in first['events']], ['OFFICIAL_MESSAGE_LONG_LEASE'])
        self.assertEqual(first, replay)
        self.assertEqual((expired['status'], expired['events']), ('EXPIRED', []))
        self.assertEqual(stopped['exported_count'], 1)
        self.assertEqual(start['registration_cut'], stopped['registration_cut'])
        self.assertEqual((out['subscribeCalls'], out['unsubscribeCalls']), (1, 1))

    def test_long_listener_lease_does_not_preserve_changed_account_permission(self):
        from ui.reception_store_source import PRODUCTION_INGRESS_LEASE_MS
        cfg = {'durationMs': PRODUCTION_INGRESS_LEASE_MS}
        out = self.run_case([
            {'action': 'start', 'cfg': {**cfg, 'pollId': 0}},
            {'action': 'poll', 'cfg': {**cfg, 'pollId': 1}},
            {'kind': 'clock', 'value': 70000}, {'kind': 'account', 'value': False},
            {'action': 'poll', 'cfg': {**cfg, 'pollId': 1}},
        ])
        result = out['results'][-1]
        self.assertEqual(result['status'], 'BLOCKED')
        self.assertEqual(result['events'], [])
        self.assertFalse(result['active'])
        self.assertEqual((out['subscribeCalls'], out['unsubscribeCalls']), (1, 1))


if __name__ == '__main__':
    unittest.main()
