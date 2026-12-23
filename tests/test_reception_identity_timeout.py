"""Exercise real probe callback ordering without a browser or real accounts."""
from types import SimpleNamespace as NS, MethodType
import unittest
from unittest.mock import Mock, patch

from ui.native_reception import NativeReceptionUI


class IdentityTimeoutTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.
        self.callbacks, self.expirations = [], []
        self.page = NS()
        self.browser = NS(_disposed=False, current_route_kind='chat_url', view=NS(page=lambda: self.page))
        self.record = dict(platform='douyin', identity_verified=True, shop_id='shop-one', user_id='user-one')
        self.host = NS(_disposed=False, _deleting_sessions=set(), _host_lock_failed=False,
            _identity_probe_enabled=True, _identity_pending={}, _identity_fail_streak={},
            browsers={'a': self.browser},
            page_states={'a': ('ready', '')}, account_states={'a': 'verified'}, _identity_epochs={'a': 1},
            registry=NS(get=lambda sid: self.record), fleet=Mock(), cache_observer=None,
            shop_labels=None, current_session_id='other', refresh_sessions=Mock())
        # The synthetic host calls the real UI probe method without building a
        # widget; bind its new pilot-aware identity transition method too.
        self.host._pilot_core = lambda: None
        self.host._refresh_pilot_controls = Mock()
        self.host._schedule_refresh = lambda: None
        self.host._probe_identity_unverified = MethodType(NativeReceptionUI._probe_identity_unverified, self.host)
        self.host.fleet.capture_page_resume.side_effect = lambda *a, **kw: self.assertEqual(
            self.host.account_states['a'], 'verified')
        self.enter = patch('ui.reception_native_input.run_owned_page_script',
            side_effect=lambda page, script, callback, **kw: self.callbacks.append(callback))
        self.timer = patch('ui.native_reception.QTimer.singleShot',
            side_effect=lambda delay, callback: self.expirations.append(callback))
        self.clock = patch('ui.native_reception.time.monotonic', side_effect=lambda: self.now)
        self.normalizer = patch('core.reception_dom.normalize_account_identity',
            return_value={'verified': True, 'shop_id': 'shop-one', 'user_id': 'user-one'})
        for p in (self.enter, self.timer, self.clock, self.normalizer):
            p.start()
            self.addCleanup(p.stop)

    def probe(self):
        NativeReceptionUI._probe_account_identity(self.host, 'a', self.browser)

    def test_timer_timeout_needs_two_consecutive_failures_to_invalidate(self):
        # OneDesk 稳定对齐：一次瞬态探针超时不掉线，连续两次才降级。
        self.probe()
        self.now += 8
        self.expirations[-1]()  # 第一次超时：宽限，保持 verified
        self.host.fleet.capture_page_resume.assert_not_called()
        self.assertEqual(self.host.account_states['a'], 'verified')
        self.probe()
        self.now += 8
        self.expirations[-1]()  # 第二次超时：降级
        self.host.fleet.capture_page_resume.assert_called_once_with('a', identity_timeout=True)
        self.assertEqual(self.host.account_states['a'], 'unverified')
        # 下一次成功探针恢复并通知。
        self.probe()
        self.callbacks[-1]({})
        self.assertEqual(self.host.account_states['a'], 'verified')
        self.host.fleet.identity_probe_verified.assert_called_once_with('a')

    def test_late_response_needs_two_failures_before_invalidation(self):
        # 迟到响应（>8s）同样只做宽限，不立即判失效。
        self.probe()
        self.now += 9
        self.callbacks[0]({})
        self.expirations[0]()  # pending 已被 received 弹出，返回
        self.host.fleet.capture_page_resume.assert_not_called()
        self.host.fleet.identity_probe_verified.assert_not_called()
        self.assertEqual(self.host.account_states['a'], 'verified')

    def test_pdd_next_successful_probe_clears_single_timeout_without_stopping_reception(self):
        self.record['platform'] = 'pinduoduo'
        self.probe()
        self.now += 8
        self.expirations[-1]()
        self.assertEqual(self.host._identity_fail_streak['a'], 1)
        self.host.fleet.capture_page_resume.assert_not_called()
        self.host.fleet.identity_probe_verified.assert_not_called()
        self.probe()
        self.callbacks[-1]({})
        self.assertNotIn('a', self.host._identity_fail_streak)
        self.assertEqual(self.host.account_states['a'], 'verified')
        self.host.fleet.identity_probe_verified.assert_called_once_with('a')

    def test_first_timeout_after_binding_change_invalidates_even_without_prior_failures(self):
        self.probe()
        self.record = dict(self.record, user_id='other-user')
        self.now += 8
        self.expirations[-1]()
        self.assertEqual(self.host.account_states['a'], 'unverified')
        self.host.fleet.identity_probe_verified.assert_not_called()

    def test_late_observation_of_another_operator_invalidates_existing_identity(self):
        with patch('core.reception_dom.normalize_account_identity',
                   return_value={'verified': True, 'shop_id': 'shop-one', 'user_id': 'other-user'}):
            self.probe()
            self.now += 9
            self.callbacks[-1]({})
        self.assertEqual(self.host.account_states['a'], 'unverified')
        self.host.fleet.identity_probe_verified.assert_not_called()

    def test_platform_logout_invalidates_on_first_read(self):
        with patch('core.reception_dom.normalize_account_identity', return_value={'verified': False}):
            self.probe()
            self.callbacks[-1]({'account_state': {'login_expired': True}})
        self.assertEqual(self.host.account_states['a'], 'unverified')
        self.host.fleet.identity_probe_verified.assert_not_called()

    def test_bound_login_expiry_shows_on_chat_route_and_clears_after_login(self):
        self.normalizer.stop()
        self.record['session_id'] = 'a'
        self.host.auto_controller = self.host.store_runtime = None
        self.host.account_states['a'] = 'unverified'
        self.host._schedule_refresh = Mock()
        flags = lambda: NativeReceptionUI._session_flags(self.host, self.record)
        source = {'kind': 'window_mobx_mst', 'global_key': '__monaGlobalStore',
                  'path': ['data', 'initContextData', 'Store', 'instance'], 'evidence': 'test fixture'}
        payload = {'schema_version': 1, 'platform': 'douyin', 'account_identity_verified': False,
                   'identity': {'shop_id': 'shop-one', 'operator_id': 'user-one'},
                   'identity_sources': {'shop_id': dict(source, mobx_fields=['shopInfo', 'id']),
                                        'operator_id': dict(source, mobx_fields=['selfInfo', 'id'])},
                   'account_state': {'login_expired': True, 'network_error': False},
                   'account_diagnostics': ['ACCOUNT_LOGIN_EXPIRED']}
        self.assertFalse(flags()['login_required'])
        self.probe()
        self.callbacks[-1](payload)
        self.assertTrue(flags()['login_required'])
        self.assertFalse(flags()['verified'])
        self.host._schedule_refresh.assert_called_once()
        self.host.fleet.identity_probe_verified.assert_not_called()

        self.record['user_id'] = 'new-operator'
        self.assertFalse(flags()['login_required'])
        self.record['user_id'] = 'user-one'
        old_page, self.page = self.page, NS()
        self.assertFalse(flags()['login_required'])
        self.page = old_page
        self.host._identity_epochs['a'] += 1
        self.assertFalse(flags()['login_required'])

        self.probe()
        self.callbacks[-1](payload)
        self.assertTrue(flags()['login_required'])
        self.probe()
        self.callbacks[-1]({**payload, 'account_identity_verified': True, 'account_diagnostics': [],
                            'account_state': {'login_expired': False, 'network_error': False}})
        self.assertTrue(flags()['verified'])
        self.assertFalse(flags()['login_required'])
        self.host.account_states['a'] = 'unverified'
        self.assertFalse(flags()['login_required'])

    def test_inconclusive_probe_cannot_approve_reception_or_shop_label(self):
        self.host.shop_labels = Mock()
        self.host._label_authorizations = {}
        with patch('core.reception_dom.normalize_account_identity', return_value={'verified': False}):
            self.probe()
            self.callbacks[-1]({})
        self.assertEqual(self.host.account_states['a'], 'verified')
        self.host.fleet.identity_probe_verified.assert_not_called()
        self.host.shop_labels.authorize.assert_not_called()
        self.host.shop_labels.probe.assert_not_called()

    def test_reentrant_account_invalidation_does_not_authorize_shop_label(self):
        self.host.shop_labels = Mock()
        self.host._label_authorizations = {}
        self.host.fleet.identity_probe_verified.side_effect = (
            lambda sid: self.host.account_states.update({sid: 'unverified'}))
        self.probe()
        self.callbacks[-1]({})
        self.host.fleet.identity_probe_verified.assert_called_once_with('a')
        self.host.shop_labels.authorize.assert_not_called()
        self.host.shop_labels.probe.assert_not_called()

    def test_deadline_can_use_a_fresh_poll_from_the_same_active_listener(self):
        self.host._identity_fail_streak['a'] = 1
        self.host.store_source = NS(has_fresh_account_poll=Mock(return_value=True))
        self.probe()
        self.now += 8
        self.expirations[-1]()
        self.host.store_source.has_fresh_account_poll.assert_called_once_with('a', 100.)
        self.host.fleet.capture_page_resume.assert_not_called()
        self.assertEqual(self.host.account_states['a'], 'verified')
        self.assertNotIn('a', self.host._identity_fail_streak)

    def test_pilot_and_late_result_do_not_use_receive_poll_fallback(self):
        self.host.store_source = NS(has_fresh_account_poll=Mock(return_value=True))
        self.probe()
        self.now += 9
        self.callbacks[-1]({})
        self.host.store_source.has_fresh_account_poll.assert_not_called()
        self.host._pilot_guard_sid = 'a'
        self.host._pilot_guard_token = object()
        self.probe()
        self.now += 8
        self.expirations[-1]()
        self.host.store_source.has_fresh_account_poll.assert_not_called()
        self.assertEqual(self.host.account_states['a'], 'unverified')

    def test_second_timeout_waits_for_its_owned_native_start_proof(self):
        token = object()
        source = self.host.store_source = NS(
            has_fresh_account_poll=Mock(return_value=False),
            startup_account_observation=Mock(side_effect=[
                ('PENDING', token, 12.), ('VERIFIED', token, 0.)]))
        self.host._identity_fail_streak['a'] = 1
        self.probe()
        self.now += 8
        self.expirations[-1]()
        self.assertEqual(self.host.account_states['a'], 'verified')
        self.assertIn('a', self.host._identity_pending)
        self.assertEqual(len(self.expirations), 2)

        self.callbacks[0]({})  # The expired standalone probe has no authority.
        self.assertIn('a', self.host._identity_pending)
        self.now += 4
        self.expirations[-1]()
        self.assertEqual(source.startup_account_observation.call_args.args, ('a', 100., token))
        self.assertEqual(self.host.account_states['a'], 'verified')
        self.assertNotIn('a', self.host._identity_pending)
        self.assertNotIn('a', self.host._identity_fail_streak)
        self.host.fleet.capture_page_resume.assert_not_called()

    def test_start_wait_cannot_extend_or_replace_missing_identity_proof(self):
        self.host.store_source = NS(startup_account_observation=Mock(
            return_value=('PENDING', object(), 12.)))
        self.host._identity_fail_streak['a'] = 1
        self.probe()
        self.now += 8
        self.expirations[-1]()
        self.assertEqual(self.host.account_states['a'], 'verified')
        self.now += 4
        self.expirations[-1]()
        self.assertEqual(len(self.expirations), 2)
        self.assertEqual(self.host.account_states['a'], 'unverified')
        self.host.fleet.capture_page_resume.assert_called_once_with('a', identity_timeout=True)

    def test_start_recheck_does_not_modify_identity_after_page_replacement(self):
        token = object()
        read_start = Mock(return_value=('PENDING', token, 1.25))
        self.host.store_source = NS(startup_account_observation=read_start)
        self.host._identity_fail_streak['a'] = 1
        self.probe()
        self.now += 8
        self.expirations[-1]()
        from ui.native_reception import QTimer
        self.assertEqual(QTimer.singleShot.call_args.args[0], 1250)
        self.host._identity_epochs['a'] += 1
        self.expirations[-1]()
        read_start.assert_called_once()
        self.assertEqual(self.host.account_states['a'], 'verified')
        self.assertNotIn('a', self.host._identity_pending)

    def test_start_wait_does_not_apply_to_strict_or_late_probes(self):
        self.host.store_source = NS(startup_account_observation=Mock(
            return_value=('PENDING', object(), 12.)))
        self.host._identity_fail_streak['a'] = 1
        self.probe()
        self.now += 9
        self.callbacks[-1]({})
        self.assertEqual(self.host.account_states['a'], 'unverified')
        self.host.account_states['a'] = 'verified'
        self.host._pilot_guard_sid, self.host._pilot_guard_token = 'a', object()
        self.probe()
        self.now += 8
        self.expirations[-1]()
        self.host.store_source.startup_account_observation.assert_not_called()
        self.assertEqual(self.host.account_states['a'], 'unverified')

    def test_poll_proof_cannot_preserve_a_changed_account_binding(self):
        self.host._identity_fail_streak['a'] = 1
        self.host.store_source = NS(has_fresh_account_poll=Mock(return_value=True))
        self.probe()
        self.record = dict(self.record, user_id='other-user')
        self.now += 8
        self.expirations[-1]()
        self.assertEqual(self.host.account_states['a'], 'unverified')

    def test_stale_document_timeout_cannot_invalidate_new_account_state(self):
        self.probe()
        self.host._identity_epochs['a'] += 1
        self.expirations[0]()
        self.host.fleet.capture_page_resume.assert_not_called()
        self.assertEqual(self.host.account_states['a'], 'verified')

    def test_periodic_probes_are_spread_within_one_interval(self):
        self.host.browsers.update(b=NS(), c=NS())
        self.host._probe_account_identity = Mock()
        with patch('ui.native_reception.QTimer.singleShot') as timer:
            NativeReceptionUI._probe_open_accounts(self.host)
            self.host._probe_account_identity.assert_called_once_with('a', self.browser)
            timer.assert_called_once()
            delay1, next_probe = timer.call_args.args
            next_probe()
            self.assertEqual(timer.call_count, 2)
            delay2, next_probe = timer.call_args.args
            self.assertTrue(0 < delay1 + delay2 < 15000)
            next_probe()
            self.assertEqual(timer.call_count, 2)

        self.assertEqual([call.args[0] for call in self.host._probe_account_identity.call_args_list],
                         ['a', 'b', 'c'])

    def test_periodic_background_probe_reuses_a_fresh_same_page_poll(self):
        self.host._identity_fail_streak['a'] = 1
        self.host._probe_account_identity = Mock()
        self.host._probe_douyin_shop_avatar = Mock()
        self.browser.session = {"platform": "douyin"}
        self.host.store_source = NS(has_fresh_account_poll=Mock(return_value=True))
        NativeReceptionUI._probe_open_accounts(self.host)
        self.host.store_source.has_fresh_account_poll.assert_called_once_with('a', 97.)
        self.host._probe_account_identity.assert_not_called()
        self.host._probe_douyin_shop_avatar.assert_called_once_with('a', self.browser)
        self.assertNotIn('a', self.host._identity_fail_streak)

        self.host.store_source.has_fresh_account_poll.return_value = False
        NativeReceptionUI._probe_open_accounts(self.host)
        self.host._probe_account_identity.assert_called_once_with('a', self.browser)
        self.host._probe_douyin_shop_avatar.assert_called_once_with('a', self.browser)

    def test_periodic_background_probe_waits_for_pending_start_without_resetting_failures(self):
        token = object()
        self.host.store_source = NS(
            has_fresh_account_poll=Mock(return_value=False),
            startup_account_observation=Mock(side_effect=[("PENDING", token, 12.), None]))
        self.host._identity_fail_streak["a"] = 1
        self.host._probe_account_identity = Mock()

        NativeReceptionUI._probe_open_accounts(self.host)
        self.host._probe_account_identity.assert_not_called()
        self.assertEqual(self.host._identity_fail_streak["a"], 1)
        NativeReceptionUI._probe_open_accounts(self.host)
        self.host._probe_account_identity.assert_called_once_with("a", self.browser)

    def test_periodic_probe_round_waits_for_capacity_then_reaches_each_store(self):
        pending = self.host._identity_pending
        launched = []
        for sid in ('b', 'c', 'd'):
            self.host.browsers[sid] = NS()

        def send(sid, _browser):
            launched.append(sid)
            pending[sid] = object()

        self.host._probe_account_identity = Mock(side_effect=send)
        NativeReceptionUI._probe_open_accounts(self.host)
        self.expirations.pop(0)()  # b starts while a is waiting.
        self.expirations.pop(0)()  # c waits while both reads are outstanding.
        self.assertEqual(launched, ['a', 'b'])
        self.assertEqual(len(self.expirations), 1)
        NativeReceptionUI._probe_open_accounts(self.host)
        self.assertEqual(len(self.expirations), 1)

        pending.pop('a')
        self.expirations.pop(0)()
        self.assertEqual(launched, ['a', 'b', 'c'])
        self.assertEqual(set(pending), {'b', 'c'})
        pending.pop('b')
        self.expirations.pop(0)()
        self.assertEqual(launched, ['a', 'b', 'c', 'd'])
        self.assertEqual(set(pending), {'c', 'd'})
        self.assertFalse(self.expirations)
        self.assertIsNone(self.host._identity_probe_round)

    def test_periodic_round_uses_existing_probe_and_fresh_poll_at_capacity(self):
        self.host.browsers['b'] = NS()
        self.host._identity_pending.update(b=object(), foreground=object())
        self.host._identity_fail_streak['a'] = 1
        self.host.store_source = NS(has_fresh_account_poll=Mock(return_value=True))
        self.host._probe_account_identity = Mock()

        NativeReceptionUI._probe_open_accounts(self.host)
        self.assertNotIn('a', self.host._identity_fail_streak)
        self.expirations.pop(0)()
        self.host.store_source.has_fresh_account_poll.assert_called_once_with('a', 97.)
        self.host._probe_account_identity.assert_not_called()
        self.assertFalse(self.expirations)
        self.assertIsNone(self.host._identity_probe_round)

    def test_foreground_and_pilot_periodic_probes_still_read_directly(self):
        self.host._probe_account_identity = Mock()
        self.host.store_source = NS(has_fresh_account_poll=Mock(return_value=True))
        self.host.current_session_id = 'a'
        NativeReceptionUI._probe_open_accounts(self.host)
        self.host.current_session_id = 'other'
        self.host._pilot_guard_sid, self.host._pilot_guard_token = 'a', object()
        NativeReceptionUI._probe_open_accounts(self.host)
        self.host.store_source.has_fresh_account_poll.assert_not_called()
        self.assertEqual(self.host._probe_account_identity.call_count, 2)

    def test_periodic_proof_for_a_replaced_browser_does_not_clear_existing_failures(self):
        self.host._probe_account_identity = Mock()
        self.host._identity_fail_streak['a'] = 1

        def replace_browser(_sid, _since):
            self.host.browsers['a'] = NS()
            return True

        self.host.store_source = NS(has_fresh_account_poll=replace_browser)
        NativeReceptionUI._probe_open_accounts(self.host)
        self.host._probe_account_identity.assert_not_called()
        self.assertEqual(self.host._identity_fail_streak['a'], 1)

    def test_delayed_round_is_not_restarted_and_skips_replaced_browser(self):
        self.host.browsers.update(b=NS(), c=NS())
        self.host._probe_account_identity = Mock()
        with patch('ui.native_reception.QTimer.singleShot') as timer:
            NativeReceptionUI._probe_open_accounts(self.host)
            next_probe = timer.call_args.args[1]
            self.now += 20
            NativeReceptionUI._probe_open_accounts(self.host)
            timer.assert_called_once()
            self.host.browsers['b'] = NS()
            next_probe()
            timer.call_args.args[1]()
            self.assertIsNone(self.host._identity_probe_round)

            NativeReceptionUI._probe_open_accounts(self.host)
            next_probe()

        self.assertEqual([call.args[0] for call in self.host._probe_account_identity.call_args_list],
                         ['a', 'c', 'a'])


if __name__ == '__main__':
    unittest.main()
