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

    def test_stale_document_timeout_cannot_invalidate_new_account_state(self):
        self.probe()
        self.host._identity_epochs['a'] += 1
        self.expirations[0]()
        self.host.fleet.capture_page_resume.assert_not_called()
        self.assertEqual(self.host.account_states['a'], 'verified')


if __name__ == '__main__':
    unittest.main()
