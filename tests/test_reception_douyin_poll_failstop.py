"""Synthetic-only tests for the process-local Douyin receive uncertainty guard.

No platform, user profile, customer data or production database is accessed.
These tests do not claim to recover a poll batch already removed in the page.
"""
import unittest
from unittest.mock import patch

from tests import test_reception_store_source as source_fixtures
from tests import test_reception_store_runtime as runtime_fixtures
from tests import test_pilot_qt_cdp_integration as ui_fixtures
from ui import reception_status_reporter as reporter
from ui import reception_store_source as source_module


class PollFailStopSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source_fixtures.OwnedNativeStoreSourceTests.setUpClass()

    def setUp(self):
        # Isolate process-global warnings from unrelated synthetic fixtures.
        for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS', '_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
            patcher = patch.object(source_module, name, set())
            patcher.start(); self.addCleanup(patcher.stop)

    def create_fixture(self, pdd=False, replay=False):
        cls = (source_fixtures.OwnedNativeStorePinduoduoSourceTests if pdd else
               source_fixtures.OwnedNativeStoreSourceTests)
        if pdd:
            cls.setUpClass()
        f = cls('test_pdd_release_requires_stop_ack_and_never_restarts' if pdd else
                'test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe')
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.addCleanup(f.tearDown)
        if pdd:
            f.source.start_preflight(); f.source.tick(); f.respond('preflight')
            f.controller._epochs[f.sid] = 1
            self.assertTrue(f.source.start(f.sid, f.token)); f.respond('start')
        elif replay:
            f.preflight()
            f.controller._epochs[f.sid] = 1
            self.assertTrue(f.source.start(f.sid, f.token))
            self.assertEqual(f.page.calls[-1][1]["pollId"], 0)
            f.respond("start", poll_replay="owned-poll-replay-v1")
        else:
            f.start()
        return f

    def test_timeout_replays_a_single_numbered_poll_and_hands_off_once(self):
        f = self.create_fixture(replay=True)
        f.source.tick()
        first = f.page.calls[-1]
        self.assertEqual(first[1]["pollId"], 1)
        raw = f.result(first, poll_id=1, last_sequence=11, events=[f.event_row()])
        request = f.source._pending[f.sid]
        self.assertLess(request.deadline - f.now, f.source.lease_ms / 1000)
        f.now = request.deadline + 0.01
        f.source.tick()
        retry = f.page.calls[-1]
        self.assertEqual((retry[0], retry[1]["pollId"]), ("poll", 1))
        self.assertIsNot(retry[2], first[2])
        failure = f.source.metadata(f.sid)["last_source_failure"]
        self.assertTrue(f.source.metadata(f.sid).get("poll_callback_timed_out"))
        first[2](raw)
        self.assertEqual(f.events, [])
        self.assertTrue(f.source.metadata(f.sid).get("poll_callback_timed_out"))
        f.source.event.connect(lambda *_: f.source.tick())
        call_count = len(f.page.calls)
        retry[2](raw)
        self.assertEqual(len(f.events), 1)
        self.assertEqual(len(f.page.calls), call_count)
        self.assertFalse(f.source.metadata(f.sid).get("receive_result_unverified", False))
        self.assertFalse(f.source.metadata(f.sid).get("poll_callback_timed_out"))
        self.assertEqual(f.source.metadata(f.sid)["last_source_failure"], failure)
        f.source.tick()
        self.assertEqual(f.page.calls[-1][1]["pollId"], 2)

    def stop_after_second_numbered_poll_timeout(self):
        f = self.create_fixture(replay=True)
        f.source.tick()
        f.now = f.source._pending[f.sid].deadline + 0.01
        f.source.tick()
        retry = f.page.calls[-1]
        self.assertEqual(retry[1]["pollId"], 1)
        f.now = f.source._pending[f.sid].deadline + 0.01
        f.source.tick()
        self.assertEqual(f.page.calls[-1][0], "stop")
        self.assertEqual(f.events, [])
        self.assertFalse(f.source.metadata(f.sid).get("receive_result_unverified", False))
        self.assertFalse(f.source.start(f.sid, object()))
        return f

    def test_second_timeout_recovers_with_exact_numbered_poll_handoff(self):
        f = self.stop_after_second_numbered_poll_timeout()
        f.respond("stop", cleanup_reason="expired", exported_count=0,
                  stop_inspection="owned-expired-stop-inspection-v3")
        self.assertFalse(f.source.metadata(f.sid).get("receive_result_unverified", False))
        f.source.tick()
        f.respond("preflight")
        new_token = object()
        self.assertTrue(f.source.start(f.sid, new_token))
        f.respond("start")
        self.assertTrue(f.source.stop(f.sid, new_token))
        f.respond("stop")

    def test_second_timeout_keeps_receive_uncertainty_for_export_not_delivered(self):
        f = self.stop_after_second_numbered_poll_timeout()
        f.respond("stop", cleanup_reason="expired", exported_count=1, last_sequence=11,
                  stop_inspection="owned-expired-stop-inspection-v3")
        state = f.source.metadata(f.sid)
        self.assertTrue(state["receive_result_unverified"])
        detail = state["receive_unverified_detail"]
        self.assertEqual(detail["action"], "stop")
        self.assertEqual(detail["check"], "handoff_export_unverified")
        self.assertEqual(detail["cleanup_reason"], "expired")

    def test_second_timeout_keeps_receive_uncertainty_when_stop_times_out(self):
        f = self.stop_after_second_numbered_poll_timeout()
        f.now = f.source._pending[f.sid].deadline + 0.01
        f.source.tick()
        self.assertTrue(f.source.metadata(f.sid)["receive_result_unverified"])
        self.assertFalse(f.source.start(f.sid, object()))

    def test_identity_timeout_can_recover_an_idle_lease_that_expired_before_stop(self):
        f = self.create_fixture(replay=True)
        f.source.tick()
        scope, _ = f.source.current_scope(f.sid)
        self.assertTrue(f.source.expect_identity_timeout_stop(f.sid, scope))
        self.assertTrue(f.source.stop(f.sid, f.token))
        f.host.account_states[f.sid] = "unverified"
        f.respond("stop", cleanup_reason="expired", exported_count=0,
                  stop_inspection="owned-expired-stop-inspection-v3")
        self.assertTrue(f.source.metadata(f.sid)["cleanup_confirmed"])
        self.assertFalse(f.source.metadata(f.sid).get("receive_result_unverified", False))

    def test_identity_timeout_retains_guard_for_legacy_expired_stop(self):
        f = self.create_fixture(replay=True)
        f.source.tick()
        scope, _ = f.source.current_scope(f.sid)
        self.assertTrue(f.source.expect_identity_timeout_stop(f.sid, scope))
        self.assertTrue(f.source.stop(f.sid, f.token))
        f.host.account_states[f.sid] = "unverified"
        f.respond("stop", cleanup_reason="expired", exported_count=0)
        self.assertTrue(f.source.metadata(f.sid)["receive_result_unverified"])

    def test_wrong_poll_number_is_not_accepted_as_the_lost_result(self):
        f = self.create_fixture(replay=True)
        f.source.tick()
        f.respond("poll", poll_id=2, last_sequence=11, events=[f.event_row()])
        self.assertEqual(f.events, [])
        state = f.source.metadata(f.sid)
        self.assertTrue(state["receive_result_unverified"])
        expected = {"action": "poll", "check": "native_source_poll_receipt_unverified", "diagnostics": []}
        self.assertEqual(state["receive_unverified_detail"], expected)
        f.respond("stop", cleanup_verified=False)
        self.assertEqual(f.source.metadata(f.sid)["receive_unverified_detail"], expected)

    @staticmethod
    def expire_numbered_poll(f, **fields):
        f.source.tick()
        expired = {"status": "EXPIRED", "active": False, "cleanup_reason": "expired",
                   "cleanup_verified": True, "unsubscribe_called": True, "poll_id": None}
        f.respond("poll", **{**expired, **fields})

    def test_expired_poll_can_readmit_only_after_a_proven_drained_source(self):
        f = self.create_fixture(replay=True)
        f.source.tick()
        f.respond("poll", poll_id=1, last_sequence=11, events=[f.event_row("first")])
        self.expire_numbered_poll(f, last_sequence=11)
        self.assertEqual(f.page.calls[-1][0], "stop")
        self.assertEqual(f.source.metadata(f.sid)["last_source_failure"]["check"], "native_source_poll_lease_expired")
        self.assertFalse(f.source.start(f.sid, object()))
        f.respond("stop", cleanup_reason="expired", exported_count=1, last_sequence=11)
        self.assertTrue(f.source.metadata(f.sid)["cleanup_confirmed"])
        self.assertFalse(f.source.metadata(f.sid).get("receive_result_unverified", False))
        self.assertEqual(len(f.events), 1)
        f.source.tick()
        f.respond("preflight")
        self.assertTrue(f.source.start(f.sid, object()))

    def test_expired_poll_keeps_guard_when_stop_proof_is_incomplete(self):
        for defect in ({"exported_count": None}, {"exported_count": 1, "last_sequence": 11},
                       {"last_sequence": 11}, {"pending_count": 1}, {"cleanup_reason": "explicit_stop"}):
            with self.subTest(defect=defect):
                f = self.create_fixture(replay=True)
                self.expire_numbered_poll(f)
                f.respond("stop", **{"cleanup_reason": "expired", "exported_count": 0, **defect})
                self.assertTrue(f.source.metadata(f.sid)["receive_result_unverified"])
                self.assertEqual(f.events, [])

    def test_renderer_refusal_and_active_missing_receipt_retain_distinct_protection(self):
        cases = (
            ({"status": "BLOCKED", "active": False, "diagnostics": ["INGRESS_ACCOUNT_CHANGED"]},
             "native_source_poll_renderer_rejected"),
            ({"poll_id": None}, "native_source_poll_receipt_missing"),
            ({"poll_id": 2}, "native_source_poll_receipt_unverified"),
        )
        for payload, reason in cases:
            with self.subTest(reason=reason):
                f = self.create_fixture(replay=True)
                f.source.tick()
                f.respond("poll", **payload)
                state = f.source.metadata(f.sid)
                self.assertEqual(state["last_source_failure"]["check"], reason)
                self.assertTrue(state["receive_result_unverified"])
                self.assertEqual(f.events, [])

    def test_late_douyin_poll_pauses_and_cleanup_does_not_clear_uncertainty(self):
        f = self.create_fixture()
        f.source.tick(); call = f.page.calls[-1]
        self.assertEqual(call[0], 'poll')
        raw = f.result(call, last_sequence=11, events=[f.event_row()])
        f.now += f.source.timeout + 1; call[2](raw)
        self.assertEqual(f.events, [])
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertEqual(f.statuses[-1][2], 'STOPPED')
        f.respond('stop')
        self.assertTrue(f.source.metadata(f.sid)['cleanup_confirmed'])
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertEqual(f.source.metadata(f.sid)['reason'], 'RECEIVE_RESULT_UNVERIFIED')
        self.assertFalse(f.source.start(f.sid, object()))
        call[2](raw)  # A late callback cannot revive this run.
        self.assertEqual(f.events, [])

    def test_another_session_for_same_store_cannot_bypass_the_flag(self):
        f = self.create_fixture()
        # Pass the request budget, not a fixed number: it was widened from 8s to
        # 20s because a loaded host stalls the page for 14s, so this advance has
        # to follow the source instead of an old constant.
        f.source.tick(); f.now += f.source.timeout + 1; f.source.tick()
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        second = f.registry.create('douyin', 'synthetic duplicate binding')
        second_id = second['session_id']
        f.registry.bind_verified_identity(second_id, {'success': True, 'platform': 'douyin',
            'shop_id': f.record['shop_id'], 'user_id': 'other-synthetic-operator'})
        self.assertTrue(f.source.metadata(second_id)['receive_result_unverified'])
        self.assertFalse(f.source.start(second_id, object()))

    def test_unreadable_binding_cannot_bypass_existing_receive_warning(self):
        f = self.create_fixture()
        # Pass the request budget, not a fixed number: it was widened from 8s to
        # 20s because a loaded host stalls the page for 14s, so this advance has
        # to follow the source instead of an old constant.
        f.source.tick(); f.now += f.source.timeout + 1; f.source.tick()
        with patch.object(f.registry, 'get', return_value=None):
            self.assertTrue(f.source.metadata('unreadable-synthetic-session')['receive_result_unverified'])
            self.assertFalse(f.source.start('unreadable-synthetic-session', object()))

    def test_unaffected_store_and_pdd_binding_are_not_marked_uncertain(self):
        f = self.create_fixture()
        # Pass the request budget, not a fixed number: it was widened from 8s to
        # 20s because a loaded host stalls the page for 14s, so this advance has
        # to follow the source instead of an old constant.
        f.source.tick(); f.now += f.source.timeout + 1; f.source.tick()
        other = f.registry.create('douyin', 'another-synthetic-store')
        f.registry.bind_verified_identity(other['session_id'], {'success': True, 'platform': 'douyin',
            'shop_id': 'another-synthetic-shop', 'user_id': 'another-synthetic-operator'})
        pdd = f.registry.create('pinduoduo', 'synthetic-pdd-store')
        f.registry.bind_verified_identity(pdd['session_id'], {'success': True, 'platform': 'pinduoduo',
            'shop_id': f.record['shop_id'], 'user_id': 'synthetic-pdd-operator'})
        self.assertFalse(f.source.metadata(other['session_id']).get('receive_result_unverified', False))
        self.assertFalse(f.source.metadata(pdd['session_id']).get('receive_result_unverified', False))

    def test_invalid_poll_response_does_not_claim_the_batch_was_received(self):
        f = self.create_fixture()
        f.source.tick()
        f.respond('poll', last_sequence=11, events=[{'synthetic': 'invalid'}])
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertEqual(f.statuses[-1][2], 'STOPPED')
        self.assertEqual(f.events, [])

    def test_stopping_while_poll_is_pending_marks_receive_uncertain(self):
        f = self.create_fixture()
        f.source.tick(); call = f.page.calls[-1]
        self.assertEqual(call[0], 'poll')
        # The renderer exported an event, then closed cleanly. The stop's
        # discard count is zero because poll already removed the event.
        late = f.result(call, last_sequence=11, events=[f.event_row()])
        self.assertTrue(f.source.stop(f.sid, f.token))
        self.assertFalse(f.source.metadata(f.sid)['cleanup_done'])
        self.assertFalse(f.source.start(f.sid, object()))
        f.respond('stop', last_sequence=11, exported_count=1)
        call[2](late)
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertFalse(f.source.start(f.sid, object()))
        self.assertEqual(f.events, [])

    def test_interrupted_empty_poll_with_proven_handoff_can_start_a_new_run(self):
        f = self.create_fixture()
        f.source.tick()
        f.respond('poll', last_sequence=11, events=[f.event_row('first')])
        f.source.tick()
        # A filtered callback can advance last_sequence without any export.
        f.respond('poll', last_sequence=12)
        f.source.tick()
        old_poll = f.page.calls[-1]
        self.assertTrue(f.source.stop(f.sid, f.token))
        f.respond('stop', last_sequence=13, exported_count=1)
        self.assertTrue(f.source.metadata(f.sid)['cleanup_confirmed'])
        self.assertFalse(f.source.metadata(f.sid).get('receive_result_unverified', False))
        f.source.tick()
        f.respond('preflight')
        self.assertTrue(f.source.start(f.sid, object()))
        f.respond('start')
        f.source.tick()
        f.respond('poll', last_sequence=11, events=[f.event_row('second')])
        old_poll[2](f.result(old_poll, last_sequence=13, events=[]))
        self.assertEqual(len(f.events), 2)
        self.assertFalse(f.source.metadata(f.sid).get('receive_result_unverified', False))

    def test_interrupted_poll_requires_the_same_registration_cut(self):
        f = self.create_fixture()
        f.source.tick()
        self.assertTrue(f.source.stop(f.sid, f.token))
        f.respond('stop', registration_cut=9, exported_count=0)
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertEqual(f.events, [])

    def test_reentrant_stop_mid_batch_marks_remaining_results_uncertain(self):
        f = self.create_fixture()
        f.source.event.connect(lambda sid, token, event: f.source.stop(sid, token))
        f.source.tick()
        f.respond('poll', last_sequence=12, events=[f.event_row('a', 11), f.event_row('b', 12)])
        self.assertEqual(len(f.events), 1)
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])

    def test_preflight_ready_cannot_override_the_warning(self):
        f = self.create_fixture()
        # Pass the request budget, not a fixed number: it was widened from 8s to
        # 20s because a loaded host stalls the page for 14s, so this advance has
        # to follow the source instead of an old constant.
        f.source.tick(); f.now += f.source.timeout + 1; f.source.tick(); f.respond('stop')
        ctx = f.source._contexts[f.sid]
        ctx.ready = True
        f.source._publish(f.sid, ctx, 'READY', 'PREFLIGHT_READY')
        state = f.source.metadata(f.sid)
        self.assertFalse(state['ready'])
        self.assertEqual(state['phase'], 'BLOCKED')
        self.assertEqual(state['reason'], 'RECEIVE_RESULT_UNVERIFIED')
        self.assertIsNone(f.source.capability(f.sid))

    def test_new_source_same_process_keeps_same_store_warning(self):
        f = self.create_fixture()
        # Pass the request budget, not a fixed number: it was widened from 8s to
        # 20s because a loaded host stalls the page for 14s, so this advance has
        # to follow the source instead of an old constant.
        f.source.tick(); f.now += f.source.timeout + 1; f.source.tick(); f.respond('stop')
        fresh = type(f.source)(f.host, clock=lambda: f.now,
            reader_source='function(action,cfg,readAccount){return null;}', account_script='({})')
        self.addCleanup(fresh.dispose)
        self.assertTrue(fresh.metadata(f.sid)['receive_result_unverified'])
        self.assertFalse(fresh.start(f.sid, object()))

    def stop_after_pdd_poll_timeout(self):
        f = self.create_fixture(pdd=True)
        f.source.tick()
        poll = f.page.calls[-1]
        self.assertEqual(poll[0], 'poll')
        f.now = f.source._pending[f.sid].deadline + 0.01
        f.source.tick()
        self.assertEqual([c[0] for c in f.page.calls], ['preflight', 'start', 'poll', 'stop'])
        self.assertFalse(f.source.start(f.sid, object()))
        return f, poll

    def test_pdd_lost_poll_is_not_retried_as_normal(self):
        f, _ = self.stop_after_pdd_poll_timeout()
        f.respond('stop')  # Unsubscribe without an inspection cannot account for the missing batch.
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertEqual(f.source.metadata(f.sid)['phase'], 'BLOCKED')
        self.assertFalse(f.source.start(f.sid, object()))

    def test_pdd_poll_timeout_readmits_only_after_proof_and_fresh_baseline(self):
        f, old_poll = self.stop_after_pdd_poll_timeout()
        old_owner = old_poll[1]['ownerToken']
        failure = f.source.metadata(f.sid)['last_source_failure']
        # The PDD renderer reports the original start acknowledgement on start only.
        f.respond('stop', start_acknowledged=False, loaded_id_exclusion_verified=False,
                  stop_inspection='owned-pdd-idle-stop-v1')
        self.assertFalse(f.source.metadata(f.sid).get('receive_result_unverified', False))
        f.source.tick()
        f.respond('preflight')
        self.assertTrue(f.source.start(f.sid, object()))
        self.assertNotEqual(f.page.calls[-1][1]['ownerToken'], old_owner)
        f.respond('start')
        self.assertFalse(f.source.metadata(f.sid).get('poll_callback_timed_out'))
        f.source.tick()
        old_poll[2](f.result(old_poll, last_sequence=11, events=[f.event_row('late')]))
        self.assertEqual(f.events, [])
        f.respond('poll', last_sequence=11, events=[f.event_row('fresh')])
        self.assertEqual(len(f.events), 1)
        self.assertEqual(f.events[0][2].message.message_id, 'fresh')
        self.assertFalse(f.source.metadata(f.sid).get('poll_callback_timed_out'))
        self.assertEqual(f.source.metadata(f.sid)['last_source_failure'], failure)

    def test_pdd_handoff_proof_does_not_erase_independent_receive_warning(self):
        f, _ = self.stop_after_pdd_poll_timeout()
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        f.source._mark_receive_unverified(f.sid, f.source._contexts[f.sid])
        f.respond('stop', stop_inspection='owned-pdd-idle-stop-v1')
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertFalse(f.source.start(f.sid, object()))

    def test_pdd_poll_timeout_keeps_guard_for_missing_export_or_busy_page(self):
        for defect in ({'last_sequence': 11}, {'registration_cut': 9},
                       {'pending_count': 1}, {'stop_inspection': 'pdd-stop-history-pending-v1'},
                       {'stop_inspection': 'owned-pdd-panel-read-cancelled-stop-v1'},
                       {'document_epoch': '987654.9'}):
            with self.subTest(defect=defect):
                f, _ = self.stop_after_pdd_poll_timeout()
                proof = {'stop_inspection': 'owned-pdd-idle-stop-v1', **defect}
                f.respond('stop', **proof)
                self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
                self.assertFalse(f.source.start(f.sid, object()))
                self.assertEqual(f.events, [])

    def test_pdd_poll_timeout_without_stop_callback_stays_blocked(self):
        f, _ = self.stop_after_pdd_poll_timeout()
        f.now = f.source._pending[f.sid].deadline + 0.01
        f.source.tick()
        self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
        self.assertFalse(f.source.start(f.sid, object()))

    def test_unexpired_douyin_poll_still_delivers(self):
        f = self.create_fixture()
        f.source.tick(); f.respond('poll', last_sequence=11, events=[f.event_row()])
        self.assertEqual(len(f.events), 1)
        self.assertFalse(f.source.metadata(f.sid).get('receive_result_unverified', False))


class PollFailStopRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime_fixtures.ReceptionStoreRuntimeTests.setUpClass()

    def test_runtime_reports_receive_unknown_not_a_send_unknown(self):
        case = runtime_fixtures.ReceptionStoreRuntimeTests('test_recheck_records_fixed_failure_without_exception_payload')
        case.setUp(); self.addCleanup(case.doCleanups)
        self.assertTrue(case.runtime.enable(case.sid, True)['ready'])
        case.source.metadata = lambda sid: {'receive_result_unverified': True}
        run = case.runtime._runs[case.sid]
        case.source.status.emit(case.sid, run.token, 'STOPPED')
        self.assertFalse(case.runtime.metadata(case.sid)['enabled'])
        self.assertEqual(case.runtime.metadata(case.sid)['reason'], 'RECEIVE_RESULT_UNVERIFIED')
        self.assertFalse(case.controller.has_unverified_dispatch(case.sid))

    def test_reporter_preserves_fixed_flag_and_code_without_customer_content(self):
        projection = reporter._fixed_state({'phase': 'PAUSED', 'reason': 'RECEIVE_RESULT_UNVERIFIED',
            'receive_result_unverified': True, 'private_content': 'SYNTHETIC_PRIVATE_VALUE'})
        self.assertTrue(projection['receive_result_unverified'])
        self.assertEqual(projection['reason'], 'RECEIVE_RESULT_UNVERIFIED')
        self.assertNotIn('SYNTHETIC_PRIVATE_VALUE', str(projection))


class PollFailStopUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ui_fixtures.PilotQtCdpIntegrationTests.setUpClass()

    def test_unverified_receive_disables_pilot_and_explains_status_can_change(self):
        case = ui_fixtures.PilotQtCdpIntegrationTests('test_pilot_card_reports_real_running_and_stopped_state_without_writing_preference')
        case.setUp(); self.addCleanup(case.doCleanups)
        case.ui.store_source.metadata = lambda sid: {'receive_result_unverified': True}
        case.ui._refresh_pilot_controls()
        self.assertFalse(case.ui.pilot_button.isEnabled())
        self.assertIn('接收结果待核验', case.ui.pilot_notice.text())
        self.assertIn('状态可能变化', case.ui.pilot_notice.text())
        self.assertIn('提示消失不代表消息完整', case.ui.pilot_notice.text())
        self.assertNotIn('本次运行不能重新开启', case.ui.pilot_notice.text())
        self.assertNotIn('重启后此提示不会保留', case.ui.pilot_notice.text())
        self.assertFalse(case.fixture.registry.get(case.sid)['auto_reply_enabled'])
        self.assertEqual(case.fixture.transport.sends, [])

    def test_receive_and_send_uncertainties_remain_visible_and_guarded(self):
        case = ui_fixtures.PilotQtCdpIntegrationTests('test_pilot_card_reports_real_running_and_stopped_state_without_writing_preference')
        case.setUp(); self.addCleanup(case.doCleanups)
        case.start_pilot()
        case.controller._unverified_dispatches.setdefault(case.sid, set()).add('synthetic-unknown-send')
        case.ui._stop_douyin_pilot(case.sid)
        case.ui.store_source.metadata = lambda sid: {'receive_result_unverified': True}
        case.ui._refresh_pilot_controls()
        self.assertIn('接收结果待核验', case.ui.pilot_notice.text())
        self.assertIn('发送结果待核验', case.ui.pilot_notice.text())
        self.assertIsNotNone(case.ui._pilot_guard_token)
        self.assertEqual(case.fixture.transport.sends, [])


if __name__ == '__main__':
    unittest.main()
