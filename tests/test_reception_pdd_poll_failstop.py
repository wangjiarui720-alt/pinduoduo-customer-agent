"""Isolated fake-page regression; SELECT_CANDIDATE=1 loads temp code only."""
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from tests import test_reception_store_source as base
from tests import test_reception_pinduoduo_native_ingress as pdd_fixture
from ui import reception_store_source as production

module = production

class Probe(base.OwnedNativeStorePinduoduoSourceTests):
    def setUp(self):
        self.patches = [patch.object(base, 'OwnedNativeStoreSource', module.OwnedNativeStoreSource),
                        patch.object(module, '_PROCESS_RECEIVE_UNVERIFIED_SESSIONS', set()),
                        patch.object(module, '_PROCESS_RECEIVE_UNVERIFIED_SHOPS', set())]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        super().setUp()

    def arm_and_poll(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond('preflight')
        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond('start')
        self.now += 1
        self.source.tick()
        self.assertEqual(self.source._pending[self.sid].action, 'poll')
        return self.source._pending[self.sid]

    def test_lost_poll_callback_blocks_after_stop_and_late_result(self):
        request = self.arm_and_poll()
        original_poll = next(c for c in reversed(self.page.calls) if c[0] == 'poll')
        self.now = request.deadline + 1
        self.source._expire_request(self.sid, request)
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified', False))
        self.assertEqual(self.source._pending[self.sid].action, 'stop')
        self.respond('stop')
        original_poll[2](self.result(original_poll, last_sequence=11, events=[self.event_row()]))
        self.assertEqual(self.events, [])
        self.assertIsNone(self.source.capability(self.sid))
        self.assertFalse(self.source.start(self.sid, object()))

    def test_stop_with_poll_in_flight_marks_unverified(self):
        self.arm_and_poll()
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified', False))
        self.respond('stop')
        self.assertIsNone(self.source.capability(self.sid))

    def test_same_shop_guard_survives_new_source_but_does_not_block_other_shop(self):
        request = self.arm_and_poll()
        self.now = request.deadline + 1
        self.source._expire_request(self.sid, request)
        self.assertTrue(self.source._receive_result_unverified(self.sid))
        with patch.object(self.registry, 'get', side_effect=lambda sid: (
                {'platform': 'pinduoduo', 'shop_id': self.record['shop_id']} if sid == 'same'
                else {'platform': 'pinduoduo', 'shop_id': 'synthetic-other'})):
            self.assertTrue(self.source._receive_result_unverified('same'))
            self.assertFalse(self.source._receive_result_unverified('different'))
        self.respond('stop')
        other = module.OwnedNativeStoreSource(self.host, platforms=('pinduoduo',),
            reader_source='function(){return null;}', account_script='({})')
        self.assertTrue(other._receive_result_unverified(self.sid))
        other.dispose()

    def test_scope_change_during_inflight_poll_marks_unverified(self):
        self.arm_and_poll()
        self.host._identity_epochs[self.sid] += 1
        self.source._retire(self.sid, self.source._contexts[self.sid], 'SCOPE_CHANGED')
        self.assertTrue(self.source.metadata(self.sid).get('receive_result_unverified', False))
        self.respond('stop')
        self.assertEqual(self.events, [])

    def test_warning_callback_reentrant_stop_keeps_block_and_one_stop(self):
        request = self.arm_and_poll()
        seen = []
        def on_changed(sid):
            if self.source.metadata(sid).get('receive_result_unverified') and not seen:
                seen.append(None)
                seen[0] = self.source.stop(sid, self.token)
        self.source.capability_changed.connect(on_changed)
        self.now = request.deadline + 1
        self.source._expire_request(self.sid, request)
        self.assertEqual(seen, [True])
        self.assertEqual(sum(call[0] == 'stop' for call in self.page.calls), 1)
        self.respond('stop')
        self.assertTrue(self.source.metadata(self.sid)['receive_result_unverified'])
        self.assertIsNone(self.source.capability(self.sid))


class NodeProbe(pdd_fixture.PinduoduoIngressContractTest):
    def test_dropped_poll_does_not_reappear(self):
        scenario = self._pending_history_scenario()
        rows = self._run(scenario)
        counts = [len(row['out']['events']) for row in rows]
        self.assertEqual(counts, [0, 0, 1, 0])
        # If the callback carrying rows[2] vanishes, the next poll returns no
        # event even though this synthetic buyer's pending row is unchanged.


if __name__ == '__main__':
    names = ('test_lost_poll_callback_blocks_after_stop_and_late_result',
             'test_stop_with_poll_in_flight_marks_unverified',
             'test_same_shop_guard_survives_new_source_but_does_not_block_other_shop',
             'test_scope_change_during_inflight_poll_marks_unverified',
             'test_warning_callback_reentrant_stop_keeps_block_and_one_stop')
    suite = unittest.TestSuite(Probe(name) for name in names)
    suite.addTest(NodeProbe('test_dropped_poll_does_not_reappear'))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    sys.exit(not result.wasSuccessful())
