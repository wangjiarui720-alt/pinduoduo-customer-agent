"""Synthetic host/UI only; no platform account, real DB, or send operation."""
import copy
import math
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from ui.reception_pilot_once import OneShotPilot, PilotLaunchIntent, binding_digest


class Registry:
    def __init__(self):
        self.rows = [dict(session_id='test-session', platform='douyin', shop_id='test-shop',
                          user_id='test-operator', display_name='Synthetic', identity_verified=True,
                          ai_enabled=True, auto_reply_enabled=False, last_opened_at=1)]
    def get(self, sid):
        return next((copy.deepcopy(r) for r in self.rows if r['session_id']==sid), None)
    def list_sessions(self):
        return copy.deepcopy(self.rows)


class Core:
    _douyin_pilot_only = True
    def __init__(self):
        self.active = set()
    def pilot_active(self, sid):
        return sid in self.active


class Fleet:
    def __init__(self):
        self.by_id = {}
    def store_metadata(self, sid):
        return self.by_id.get(sid, dict(enabled=False, requested=False, desired=False,
                                       stop_unverified=False, dispatch_pending=False))


class Host:
    def __init__(self):
        self._disposed = self._host_lock_failed = False
        self._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.registry = Registry()
        self.core = Core()
        self.shutdown_by_id = {}
        self.auto_controller = SimpleNamespace(core=self.core, shutdown_state=lambda sid:
            self.shutdown_by_id.get(sid, dict(enabled=False, pending=False, in_flight=False, unverified_dispatch=False)))
        self.fleet, self.store_runtime = Fleet(), object()
        self.source_by_id = {}
        self.store_source = SimpleNamespace(metadata=lambda sid:
            self.source_by_id.get(sid, dict(cleanup_done=True, cleanup_confirmed=True)))
        self._pilot_guard_token = None
        self.current_session_id = 'previous'
        self.account_states = {'test-session': 'verified'}
        self.page_states = {'test-session': ('ready', '')}
        self.browsers = {'test-session': SimpleNamespace(_disposed=False, current_route_kind='chat_url', view=SimpleNamespace(url=lambda: SimpleNamespace(toString=lambda:'https://im.jinritemai.com/pc_seller_v2/main/workspace')))}
        self.pilot_button = SimpleNamespace(isEnabled=lambda: True)
        self.opened, self.toggles = [], []
    def open_session(self, sid):
        self.opened.append(sid)
        self.current_session_id = sid
        self.registry.rows[0]['last_opened_at'] += 1  # ordinary MRU side effect
    def _refresh_pilot_controls(self):
        pass
    def _toggle_douyin_pilot(self):
        self.toggles.append(self.current_session_id)
        self.core.active.add(self.current_session_id)


class PilotBootstrapExperiment(unittest.TestCase):
    def setUp(self):
        self.env = patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY':'1'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.host = Host()
        self.manager = SimpleNamespace(_pilot_only=True)
        self.now = 10.0
        self.initial = copy.deepcopy(self.host.registry.rows[0])
        self.intent = PilotLaunchIntent('Synthetic', binding_digest(self.initial), frozenset())
        self.launch = OneShotPilot(self.host, self.intent, self.manager, clock=lambda:self.now, timeout=20)

    def test_single_target_calls_existing_ui_path_once_and_preserves_preferences(self):
        self.assertEqual(self.launch.step(), 'REQUESTED')
        self.assertEqual(self.launch.step(), 'REQUESTED')
        self.assertEqual(self.host.opened, ['test-session'])
        self.assertEqual(self.host.toggles, ['test-session'])
        self.assertFalse(self.host.registry.rows[0]['auto_reply_enabled'])
        self.assertEqual(self.host.registry.rows[0]['last_opened_at'], 2)

    def test_wait_for_authenticated_chat_then_one_attempt(self):
        self.host.account_states['test-session'] = 'unverified'
        self.host.page_states['test-session'] = ('loading','')
        self.host.browsers['test-session'].current_route_kind = 'login'
        self.assertEqual(self.launch.step(), 'WAIT_READY')
        self.host.account_states['test-session'] = 'verified'
        self.host.page_states['test-session'] = ('ready','')
        self.host.browsers['test-session'].current_route_kind = 'chat_url'
        self.assertEqual(self.launch.step(), 'REQUESTED')
        self.assertEqual(len(self.host.opened), 1)
        self.assertEqual(len(self.host.toggles), 1)

    def test_mode_host_and_manager_must_be_pilot_only(self):
        for change in ('env', 'core', 'manager', 'host', 'lock'):
            with self.subTest(change=change):
                self.setUp()
                if change == 'env': os.environ['VUTIDE_DOUYIN_PILOT_ONLY'] = '0'
                if change == 'core': self.host.core._douyin_pilot_only = False
                if change == 'manager': self.manager._pilot_only = False
                if change == 'host': self.host._disposed = True
                if change == 'lock': self.host._host_lock = None
                self.assertEqual(self.launch.step(), 'MODE_OR_HOST_INVALID')
                self.assertEqual(self.host.toggles, [])

    def test_target_name_binding_and_identity_must_remain_unique(self):
        for change in ('duplicate_name','duplicate_binding','fingerprint','identity','ai','pdd'):
            with self.subTest(change=change):
                self.setUp()
                row = self.host.registry.rows[0]
                if change == 'duplicate_name': self.host.registry.rows.append(dict(row, session_id='other', shop_id='other-shop'))
                if change == 'duplicate_binding': self.host.registry.rows.append(dict(row, session_id='other', display_name='Other'))
                if change == 'fingerprint': row['user_id'] = 'different'
                if change == 'identity': row['identity_verified'] = False
                if change == 'ai': row['ai_enabled'] = False
                if change == 'pdd': row['platform'] = 'pinduoduo'
                self.assertEqual(self.launch.step(), 'BINDING_INVALID')
                self.assertEqual(self.host.toggles, [])

    def test_selection_change_during_wait_cancels_without_reselecting(self):
        self.host.page_states['test-session'] = ('loading','')
        self.assertEqual(self.launch.step(), 'WAIT_READY')
        self.host.current_session_id = 'other-session'
        self.assertEqual(self.launch.step(), 'SELECTION_CHANGED')
        self.assertEqual(self.host.opened, ['test-session'])
        self.assertEqual(self.host.toggles, [])

    def test_explicit_cancel_and_other_route_are_terminal(self):
        self.host.page_states['test-session'] = ('loading','')
        self.assertEqual(self.launch.step(), 'WAIT_READY')
        self.assertEqual(self.launch.cancel(), 'CANCELLED')
        self.host.page_states['test-session'] = ('ready','')
        self.assertEqual(self.launch.step(), 'CANCELLED')
        self.assertEqual(self.host.toggles, [])
        self.setUp()
        self.host.browsers['test-session'].current_route_kind = 'other'
        self.assertEqual(self.launch.step(), 'NAVIGATION_CHANGED')
        self.assertEqual(self.host.toggles, [])

    def test_blank_only_waits_before_first_chat_while_unverified_and_loading(self):
        sid='test-session'
        browser=self.host.browsers[sid]
        browser.current_route_kind='other'
        browser.view=SimpleNamespace(url=lambda: SimpleNamespace(toString=lambda: 'about:blank'))
        self.host.account_states[sid]='unverified'
        self.host.page_states[sid]=('loading','')
        self.assertEqual(self.launch.step(), 'WAIT_READY')
        self.launch.observed_location(sid,browser,'about:blank')
        self.assertEqual(self.launch.state,'WAIT_READY')
        self.launch.observed_location(sid,browser,'https://im.jinritemai.com/pc_seller_v2/main/task-order/pigeon')
        self.assertEqual(self.launch.state,'CANCELLED')
        self.assertEqual(self.host.toggles,[])

    def test_blank_after_chat_or_verified_or_ready_never_restarts(self):
        for variant in ('after_chat','verified','ready'):
            with self.subTest(variant=variant):
                self.setUp()
                sid='test-session'; browser=self.host.browsers[sid]
                browser.current_route_kind='other'
                browser.view=SimpleNamespace(url=lambda: SimpleNamespace(toString=lambda: ''))
                self.host.account_states[sid]='verified' if variant=='verified' else 'unverified'
                self.host.page_states[sid]=('ready' if variant=='ready' else 'loading','')
                if variant=='after_chat': self.launch._first_chat_url='https://im.jinritemai.com/pc_seller_v2/main/workspace'
                self.assertEqual(self.launch.step(),'NAVIGATION_CHANGED')
                self.assertEqual(self.host.toggles,[])

    def test_timeout_and_nonfinite_clock_never_start(self):
        self.host.page_states['test-session'] = ('loading','')
        self.assertEqual(self.launch.step(), 'WAIT_READY')
        self.now = 30.0
        self.assertEqual(self.launch.step(), 'TIMEOUT')
        self.assertEqual(self.host.toggles, [])
        with self.assertRaises(ValueError):
            OneShotPilot(self.host, self.intent, self.manager, clock=lambda:math.nan)

    def test_any_existing_or_unknown_fleet_and_active_pilot_rejects(self):
        for case in ('active', 'guard', 'other_fleet', 'missing_state', 'pending', 'in_flight',
                     'unverified_dispatch', 'source_cleanup_unknown'):
            with self.subTest(case=case):
                self.setUp()
                if case == 'active': self.host.core.active.add('test-session')
                if case == 'guard': self.host._pilot_guard_token = object()
                if case == 'other_fleet':
                    other = dict(self.host.registry.rows[0], session_id='other', display_name='Other', shop_id='other-shop')
                    self.host.registry.rows.append(other)
                    self.host.fleet.by_id['other'] = dict(enabled=True,requested=True,desired=True,stop_unverified=False,dispatch_pending=False)
                if case == 'missing_state': self.host.fleet.by_id['test-session'] = {}
                if case in {'pending', 'in_flight', 'unverified_dispatch'}:
                    self.host.shutdown_by_id['test-session'] = dict(enabled=False, pending=False, in_flight=False,
                                                                     unverified_dispatch=False, **{})
                    self.host.shutdown_by_id['test-session'][case] = True
                if case == 'source_cleanup_unknown': self.host.source_by_id['test-session'] = {'cleanup_done':True}
                self.assertIn(self.launch.step(), {'ALREADY_ACTIVE_OR_GUARDED','FLEET_UNVERIFIED'})
                self.assertEqual(self.host.opened, [])  # no existing store may be stopped by selection
                self.assertEqual(self.host.toggles, [])

    def test_disabled_button_and_reentrant_binding_change_fail_closed(self):
        self.host.pilot_button = SimpleNamespace(isEnabled=lambda:False)
        self.assertEqual(self.launch.step(), 'UI_NOT_READY')
        self.assertEqual(self.host.toggles, [])
        self.setUp()
        self.host._refresh_pilot_controls = lambda: self.host.registry.rows[0].update(user_id='changed')
        self.assertEqual(self.launch.step(), 'BINDING_CHANGED')
        self.assertEqual(self.host.toggles, [])

    def test_cancel_during_reentrant_selection_or_refresh_never_starts(self):
        for phase in ('selection', 'refresh'):
            with self.subTest(phase=phase):
                self.setUp()
                if phase == 'selection':
                    original = self.host.open_session
                    def select_then_cancel(sid):
                        original(sid)
                        self.launch.cancel()  # user switch/stop reenters while opening
                    self.host.open_session = select_then_cancel
                else:
                    self.host._refresh_pilot_controls = self.launch.cancel
                self.assertEqual(self.launch.step(), 'CANCELLED')
                self.assertEqual(self.host.toggles, [])


class RealQtCoordinatorExperiment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import test_pilot_qt_cdp_integration as fixture
        fixture.PilotQtCdpIntegrationTests.setUpClass()

    def setUp(self):
        from tests import test_pilot_qt_cdp_integration as fixture
        from ui.auto_reply.manager import auto_reply_manager
        self.case = fixture.PilotQtCdpIntegrationTests(
            'test_pilot_card_reports_real_running_and_stopped_state_without_writing_preference')
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        patcher = patch.object(auto_reply_manager, '_pilot_only', True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.manager = auto_reply_manager
        self.host = self.case.ui
        # SyntheticSource does not model transport cleanup; this injected fake
        # proves the coordinator call path only, not real SDK unsubscription.
        self.host.store_source.metadata = lambda sid: dict(cleanup_done=True, cleanup_confirmed=True)
        self.row = self.case.fixture.registry.get(self.case.sid)
        self.intent = PilotLaunchIntent(self.row['display_name'], binding_digest(self.row), frozenset(['a' * 64]))
        self.now = 100.0

    def test_existing_real_ui_controller_arms_only_selected_synthetic_store(self):
        launch = OneShotPilot(self.host, self.intent, self.manager, clock=lambda:self.now)
        self.host._pilot_once = launch
        self.assertEqual(launch.step(), 'REQUESTED')
        for _ in range(5): self.host.fleet.tick()
        self.assertTrue(self.case.fixture.core.pilot_active(self.case.sid))
        self.assertTrue(self.case.runtime.metadata(self.case.sid)['ready'])
        self.assertFalse(self.case.fixture.registry.get(self.case.sid)['auto_reply_enabled'])
        self.assertEqual(self.case.fixture.transport.sends, [])
        self.assertEqual(launch.step(), 'REQUESTED')


if __name__ == '__main__': unittest.main()
