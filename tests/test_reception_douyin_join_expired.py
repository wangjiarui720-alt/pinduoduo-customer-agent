"""Synthetic JS + Qt handoff; never accesses a real account or business database."""
import unittest
from unittest.mock import patch

from tests import test_reception_douyin_native_ingress as js_fixtures
from tests import test_reception_store_source as qt_fixtures

from ui import reception_store_source as candidate

class JoinExpiryIntegration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_fixtures.OwnedNativeStoreSourceTests.setUpClass()

    def setUp(self):
        for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS', '_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
            guard = patch.object(candidate, name, set())
            guard.start(); self.addCleanup(guard.stop)
        self.p = patch.object(qt_fixtures, 'OwnedNativeStoreSource', candidate.OwnedNativeStoreSource)
        self.p.start(); self.addCleanup(self.p.stop)
        self.f = qt_fixtures.OwnedNativeStoreSourceTests('test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
        self.f.setUp(); self.addCleanup(self.f.doCleanups); self.addCleanup(self.f.tearDown)
        self.f.start()

    def actual_js(self, steps):
        j = js_fixtures.DouyinNativeIngressTests('test_pending_has_bounded_age_and_duplicate_never_resurrects_it')
        return j.run_case(steps)['results']

    def handoff(self, js_result):
        f = self.f
        f.source.tick()
        rows = [f.event_row(message=row['message_id'], sequence=10 + row['seq']) for row in js_result['events']]
        f.respond('poll', last_sequence=10 + js_result['last_sequence'], events=rows,
                  pending_count=js_result['pending_count'], diagnostics=js_result['diagnostics'])

    def test_js_expired_batch_pauses_instead_of_claiming_healthy(self):
        result = self.actual_js([{'action':'start'}, {'kind':'callback'},
            {'kind':'clock','value':5001}, {'action':'poll'}, {'kind':'model'},
            {'kind':'callback'}, {'action':'poll'}])
        expired, later = result[1:]
        self.assertIn('INGRESS_JOIN_EXPIRED', expired['diagnostics'])
        self.assertEqual(expired['pending_count'], 0)
        self.assertEqual(later['events'], [])  # known ID cannot be reintroduced
        self.handoff(expired)
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
        self.assertEqual(self.f.events, [])
        self.assertEqual(self.f.statuses[-1][2], 'STOPPED')
        self.f.respond('stop')
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

    def test_expired_plus_later_joined_event_does_not_admit_batch(self):
        result = self.actual_js([{'action':'start'}, {'kind':'callback','id':'FIRST'},
            {'kind':'clock','value':1000}, {'kind':'callback','id':'SECOND'},
            {'kind':'model','id':'SECOND'}, {'kind':'clock','value':5001}, {'action':'poll'}])[-1]
        self.assertIn('INGRESS_JOIN_EXPIRED', result['diagnostics'])
        self.assertEqual([e['message_id'] for e in result['events']], ['SECOND'])
        self.handoff(result)
        self.assertEqual(self.f.events, [])
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

    def test_background_message_reaches_the_qt_receiver_once_without_pausing_the_shop(self):
        result = self.actual_js([{'action': 'start'}, {'kind': 'callback'},
            {'kind': 'model', 'lazy': True}, {'kind': 'clock', 'value': 6000},
            {'action': 'poll'}, {'kind': 'callback'}, {'action': 'poll'}])
        self.handoff(result[1])
        self.handoff(result[2])
        self.assertEqual(len(self.f.events), 1)
        self.assertEqual(self.f.events[0][-1].message.message_id, 'OFFICIAL_MESSAGE_NEW')
        state = self.f.source.metadata(self.f.sid)
        self.assertEqual(state['phase'], 'ACTIVE')
        self.assertFalse(state.get('receive_result_unverified', False))

    def test_unexpired_pending_then_join_remains_live_and_delivers(self):
        result = self.actual_js([{'action':'start'}, {'kind':'callback'}, {'action':'poll'},
            {'kind':'model'}, {'action':'poll'}])
        self.assertEqual(result[1]['pending_count'], 1)
        self.assertNotIn('INGRESS_JOIN_EXPIRED', result[1]['diagnostics'])
        self.handoff(result[1])
        self.assertEqual(self.f.source.metadata(self.f.sid)['phase'], 'ACTIVE')
        self.handoff(result[2])
        self.assertEqual(len(self.f.events), 1)
        self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified', False))

    def test_soft_pending_remains_allowed(self):
        self.f.source.tick()
        self.f.respond('poll', pending_count=1, diagnostics=['INGRESS_JOIN_PENDING'])
        self.assertEqual(self.f.source.metadata(self.f.sid)['phase'], 'ACTIVE')
        self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified', False))

    def test_joined_pending_does_not_create_a_stop_warning(self):
        result = self.actual_js([{'action': 'start'}, {'kind': 'callback'}, {'action': 'poll'},
            {'kind': 'model'}, {'action': 'poll'}])
        self.handoff(result[1])
        self.handoff(result[2])
        self.assertEqual(len(self.f.events), 1)
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified', False))

    def test_stopping_after_pending_poll_marks_receive_unverified(self):
        result = self.actual_js([{'action':'start'}, {'kind':'callback'}, {'action':'poll'},
            {'action':'stop'}, {'kind':'model'}, {'kind':'callback'}, {'action':'poll'}])
        self.assertEqual(result[1]['pending_count'], 1)
        # Stop now reports the count discarded before its queue was cleared.
        self.assertEqual(result[2]['pending_count'], 1)
        self.assertEqual(result[2]['stop_inspection'], 'owned-stop-inspection-v2')
        self.assertEqual(result[-1]['events'], [])
        self.handoff(result[1])
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        # Stop removed a previously observed callback still waiting to join.
        self.assertTrue(self.f.source.metadata(self.f.sid).get('receive_result_unverified', False))

    def test_stop_with_later_poll_in_flight_keeps_warning(self):
        result = self.actual_js([{'action': 'start'}, {'kind': 'callback'}, {'action': 'poll'}])
        self.handoff(result[1])
        self.f.source.tick()
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

    def test_reentrant_stop_on_warning_is_idempotent(self):
        result = self.actual_js([{'action': 'start'}, {'kind': 'callback'}, {'action': 'poll'}])
        self.handoff(result[1])
        self.f.source.capability_changed.connect(lambda sid: self.f.source.stop(sid, self.f.token))
        self.f.source.stop(self.f.sid, self.f.token)
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])
        self.assertEqual(sum(call[0] == 'stop' for call in self.f.page.calls), 1)
        self.f.respond('stop')
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

    def test_malformed_pending_count_cannot_clear_prior_uncertainty(self):
        result = self.actual_js([{'action': 'start'}, {'kind': 'callback'}, {'action': 'poll'}])
        self.handoff(result[1])
        self.f.source.tick()
        self.f.respond('poll', pending_count='zero')
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

    def test_stopping_after_full_batch_marks_possible_remaining_events(self):
        steps = [{'action': 'start'}]
        for index in range(17):
            steps.extend([{'kind': 'callback', 'id': 'NEW_' + str(index)},
                          {'kind': 'model', 'id': 'NEW_' + str(index)}])
        steps.extend([{'action': 'poll'}, {'action': 'stop'}])
        result = self.actual_js(steps)
        self.assertEqual(len(result[1]['events']), 16)
        self.assertEqual(result[1]['pending_count'], 0)
        self.handoff(result[1])
        self.assertEqual(len(self.f.events), 16)
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

    def test_full_batch_followed_by_drained_poll_does_not_warn_on_stop(self):
        steps = [{'action': 'start'}]
        for index in range(17):
            steps.extend([{'kind': 'callback', 'id': 'NEW_' + str(index)},
                          {'kind': 'model', 'id': 'NEW_' + str(index)}])
        steps.extend([{'action': 'poll'}, {'action': 'poll'}])
        result = self.actual_js(steps)
        self.assertEqual([len(item['events']) for item in result[1:]], [16, 1])
        self.handoff(result[1])
        self.handoff(result[2])
        self.assertEqual(len(self.f.events), 17)
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified', False))

    def test_empty_poll_after_full_batch_does_not_prove_queue_drained(self):
        steps = [{'action': 'start'}]
        for index in range(17):
            steps.extend([{'kind': 'callback', 'id': 'NEW_' + str(index)},
                          {'kind': 'model', 'id': 'NEW_' + str(index)}])
        steps.extend([{'action': 'poll'}, {'kind': 'busy', 'isInitPulling': True},
                      {'action': 'poll'}])
        result = self.actual_js(steps)
        self.assertEqual([len(item['events']) for item in result[1:]], [16, 0])
        self.handoff(result[1])
        self.handoff(result[2])
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.assertTrue(self.f.source.metadata(self.f.sid)['receive_result_unverified'])

    def test_full_busy_then_short_batch_clears_warning(self):
        steps = [{'action': 'start'}]
        for index in range(17):
            steps.extend([{'kind': 'callback', 'id': 'NEW_' + str(index)},
                          {'kind': 'model', 'id': 'NEW_' + str(index)}])
        steps.extend([{'action': 'poll'}, {'kind': 'busy', 'isInitPulling': True},
                      {'action': 'poll'}, {'kind': 'busy', 'isInitPulling': False},
                      {'action': 'poll'}])
        result = self.actual_js(steps)
        self.assertEqual([len(item['events']) for item in result[1:]], [16, 0, 1])
        for item in result[1:]:
            self.handoff(item)
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified', False))


class PddIsolation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        qt_fixtures.OwnedNativeStorePinduoduoSourceTests.setUpClass()

    def setUp(self):
        for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS', '_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
            guard = patch.object(candidate, name, set())
            guard.start(); self.addCleanup(guard.stop)
        self.p = patch.object(qt_fixtures, 'OwnedNativeStoreSource', candidate.OwnedNativeStoreSource)
        self.p.start(); self.addCleanup(self.p.stop)
        self.f = qt_fixtures.OwnedNativeStorePinduoduoSourceTests('test_pdd_release_requires_stop_ack_and_never_restarts')
        self.f.setUp(); self.addCleanup(self.f.doCleanups); self.addCleanup(self.f.tearDown)
        self.f.source.start_preflight(); self.f.source.tick(); self.f.respond('preflight')
        self.f.controller._epochs[self.f.sid] = 1
        self.assertTrue(self.f.source.start(self.f.sid, self.f.token)); self.f.respond('start')

    def test_synthetic_pdd_soft_code_keeps_existing_behavior(self):
        self.f.source.tick()
        self.f.respond('poll', diagnostics=['INGRESS_JOIN_EXPIRED'])
        self.assertEqual(self.f.source.metadata(self.f.sid)['phase'], 'ACTIVE')
        self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified', False))

    def test_pdd_pending_stop_keeps_existing_behavior(self):
        self.f.source.tick()
        self.f.respond('poll', pending_count=1)
        self.assertTrue(self.f.source.stop(self.f.sid, self.f.token))
        self.assertFalse(self.f.source.metadata(self.f.sid).get('receive_result_unverified', False))


if __name__ == '__main__':
    unittest.main()
