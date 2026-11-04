"""Synthetic registry and account cleanup callbacks; no user data or DB."""
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.reception_shop_actions import NativeShopActions


class ForgetCheckpointTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.registry = EmbeddedSessionRegistry(Path(self.tmp.name) / 'sessions.json')
        self.ref = {'channel_name': 'pinduoduo', 'shop_id': 'synthetic-shop', 'user_id': 'synthetic-user'}
        old = self.registry.create('pinduoduo', 'old', legacy_account=self.ref)
        self.sid = old['session_id']
        self.assertIsNotNone(self.registry.remove(self.sid))
        self.fleet = SimpleNamespace(forget_session=Mock(side_effect=[False, True]))
        self.host = SimpleNamespace(registry=self.registry,
            shop_login=SimpleNamespace(account_cleanup_must_retain=Mock(return_value=False)), fleet=self.fleet,
            page_states={}, draft_states={}, auto_states={}, auto_outcomes={}, auto_candidates={},
            account_states={}, _identity_pending={}, _deleting_sessions={self.sid}, refresh_sessions=Mock(),
            _disposed=False, status=SimpleNamespace(setText=Mock()))
        self.action = NativeShopActions.__new__(NativeShopActions)
        self.action.host = self.host
        self.action._held, self.action._ready, self.action._forget_states = {self.sid: old}, {}, {}
        self.action._delete_tokens, self.action._deadlines = {}, {}
        self.action.clock = lambda: 100.0
        self.action._forget_login = Mock(return_value=True)

    def test_missing_or_invalid_controller_check_retains_credentials(self):
        for controller in (None, SimpleNamespace(),
                SimpleNamespace(account_cleanup_must_retain=Mock(return_value=None)),
                SimpleNamespace(account_cleanup_must_retain=Mock(side_effect=RuntimeError("unknown")))):
            with self.subTest(controller=controller):
                self.host.shop_login = controller
                self.fleet.forget_session.reset_mock(side_effect=True)
                self.fleet.forget_session.return_value = True
                self.action._forget_states.clear()
                self.action._held[self.sid] = {"platform": "pinduoduo", "legacy_account": self.ref}
                self.assertTrue(self.action._clear(self.sid))
                self.action._forget_login.assert_not_called()

    def test_confirmed_forget_is_not_repeated_after_later_failure(self):
        self.assertFalse(self.action._clear(self.sid))
        new = self.registry.create('pinduoduo', 'new account still logging in')
        self.assertTrue(self.action._clear(self.sid))
        self.action._forget_login.assert_called_once()
        self.assertIsNotNone(self.registry.get(new['session_id']))
        self.assertNotIn(self.sid, self.action._forget_states)

    def test_failed_or_ambiguous_forget_is_not_retried(self):
        self.action._forget_login.return_value = False
        self.assertFalse(self.action._clear(self.sid))
        self.assertFalse(self.action._clear(self.sid))
        self.action._forget_login.assert_called_once()
        self.fleet.forget_session.assert_not_called()
        self.assertEqual(self.action._forget_states[self.sid], 'UNKNOWN')
        self.action._held[self.sid]['legacy_account'] = None
        self.assertFalse(self.action._clear(self.sid))
        self.fleet.forget_session.assert_not_called()

    def test_exception_after_possible_commit_is_not_retried(self):
        self.action._forget_login.side_effect = RuntimeError('synthetic unknown commit')
        self.assertFalse(self.action._clear(self.sid))
        self.assertFalse(self.action._clear(self.sid))
        self.action._forget_login.assert_called_once()
        self.fleet.forget_session.assert_not_called()

    def test_shared_account_retention_is_not_revisited(self):
        shared = self.registry.create('pinduoduo', 'shared', legacy_account=self.ref)
        self.assertFalse(self.action._clear(self.sid))
        self.action._forget_login.assert_not_called()
        self.assertIsNotNone(self.registry.remove(shared['session_id']))
        new = self.registry.create('pinduoduo', 'new login')
        self.assertTrue(self.action._clear(self.sid))
        self.action._forget_login.assert_not_called()
        self.assertIsNotNone(self.registry.get(new['session_id']))

    def test_ambiguous_cleanup_stops_timer_and_shows_unverified(self):
        self.action._forget_login.return_value = False
        def cleanup(sid):
            self.assertFalse(self.action._clear(sid))
            return {'deleted': True, 'status': 'DELETED_LOCAL_CLEANUP_PENDING', 'retryable': True}
        self.action.lifecycle = SimpleNamespace(delete=Mock(side_effect=cleanup))
        with patch('ui.reception_shop_actions.QTimer.singleShot') as timer:
            self.action.delete(self.sid)
        timer.assert_not_called()
        self.assertFalse(self.action.deletion_in_progress(self.sid))
        self.assertEqual(self.action._forget_states[self.sid], 'UNKNOWN')
        self.assertIn('账号清理结果待核验', self.host.status.setText.call_args.args[0])

    def test_reentrant_forget_does_not_repeat_cleanup(self):
        seen = []
        def forget(_ref):
            seen.append(self.action._clear(self.sid))
            return True
        self.action._forget_login.side_effect = forget
        self.assertFalse(self.action._clear(self.sid))
        self.assertEqual(seen, [False])
        self.assertEqual(self.action._forget_states[self.sid], 'FORGOTTEN')
        self.assertTrue(self.action._clear(self.sid))
        self.action._forget_login.assert_called_once()

    def test_retained_shared_account_success_does_not_claim_it_was_removed(self):
        self.registry.create('pinduoduo', 'shared', legacy_account=self.ref)
        self.fleet.forget_session = Mock(return_value=True)
        def cleanup(sid):
            self.assertTrue(self.action._clear(sid))
            return {'deleted': True, 'status': 'DELETED', 'retryable': False}
        self.action.lifecycle = SimpleNamespace(delete=Mock(side_effect=cleanup))
        with patch('ui.reception_shop_actions.QTimer.singleShot') as timer:
            self.action.delete(self.sid)
        self.action._forget_login.assert_not_called()
        timer.assert_not_called()
        self.assertNotIn('登录绑定已清除', self.host.status.setText.call_args.args[0])

    def test_late_timer_cannot_retry_after_unknown_cleanup(self):
        results = iter([{'deleted': False, 'status': 'BLOCKED', 'retryable': True},
                        {'deleted': True, 'status': 'DELETED_LOCAL_CLEANUP_PENDING', 'retryable': True}])
        def cleanup(sid):
            result = next(results)
            if result['deleted']:
                self.action._forget_login.return_value = False
                self.assertFalse(self.action._clear(sid))
            return result
        self.action.lifecycle = SimpleNamespace(delete=Mock(side_effect=cleanup))
        with patch('ui.reception_shop_actions.QTimer.singleShot') as timer:
            self.action.delete(self.sid)
            callback = timer.call_args.args[1]
            callback()
            callback()
        self.assertEqual(self.action.lifecycle.delete.call_count, 2)
        self.action._forget_login.assert_called_once()
        self.assertFalse(self.action.deletion_in_progress(self.sid))


if __name__ == '__main__':
    unittest.main()
