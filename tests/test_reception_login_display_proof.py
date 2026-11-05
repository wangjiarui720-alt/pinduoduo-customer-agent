"""Store login labels require current, correctly bound identity evidence."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from ui.native_reception import NativeReceptionUI


class ReceptionLoginDisplayProofTests(unittest.TestCase):
    def setUp(self):
        self.sid = 'synthetic-session'
        self.session = {'session_id': self.sid, 'platform': 'pinduoduo',
                        'shop_id': 'shop-a', 'user_id': 'user-a', 'identity_verified': True,
                        'legacy_account': {'channel_name': 'pinduoduo', 'shop_id': 'shop-a', 'user_id': 'user-a'}}
        self.proof = {'session_id': self.sid, 'platform': 'pinduoduo', 'shop_id': 'shop-a',
                      'user_id': 'user-a', 'identity_verified': True}
        self.fleet = SimpleNamespace(store_metadata=Mock(return_value={'enabled': True, 'ready': True}),
                                     pdd=SimpleNamespace(backend_session_binding=Mock(return_value=None)))
        self.host = SimpleNamespace(fleet=self.fleet, account_states={}, page_states={}, browsers={},
                                    auto_controller=None, store_runtime=None)

    def flags(self, session=None):
        return NativeReceptionUI._session_flags(self.host, session or self.session)

    def test_saved_binding_alone_is_not_online_or_on_duty(self):
        flags = self.flags()
        self.assertFalse(flags['verified'])
        self.assertFalse(flags['duty'])
        self.assertTrue(flags['pending'])

    def test_browser_proof_requires_ready_chat_and_verified_identity(self):
        self.host.browsers[self.sid] = SimpleNamespace(current_route_kind='chat_url')
        self.host.account_states[self.sid] = 'verified'
        self.host.page_states[self.sid] = ('loading', '')
        self.assertFalse(self.flags()['verified'])
        self.host.page_states[self.sid] = ('ready', '')
        self.assertTrue(self.flags()['verified'])
        self.host.browsers[self.sid].current_route_kind = 'login'
        self.assertFalse(self.flags()['verified'])
        self.host.fleet = None
        dy = dict(self.session, platform='douyin')
        self.assertFalse(self.flags(dy)['verified'])
        self.host.browsers[self.sid].current_route_kind = 'chat_url'
        self.assertTrue(self.flags(dy)['verified'])
        self.host.account_states[self.sid] = 'unverified'
        self.assertFalse(self.flags(dy)['verified'])

    def test_backend_proof_requires_matching_legacy_and_embedded_bindings(self):
        self.fleet.pdd.backend_session_binding.return_value = self.proof
        self.assertTrue(self.flags()['verified'])
        self.assertTrue(self.flags()['duty'])
        self.host.account_states[self.sid] = 'mismatch'
        self.assertFalse(self.flags()['verified'])
        self.assertFalse(self.flags()['duty'])
        self.host.account_states.pop(self.sid)
        for key in ('session_id', 'platform', 'shop_id', 'user_id'):
            with self.subTest(key=key):
                self.fleet.pdd.backend_session_binding.return_value = dict(self.proof, **{key: 'other'})
                self.assertFalse(self.flags()['verified'])
                self.assertFalse(self.flags()['duty'])
        self.fleet.pdd.backend_session_binding.return_value = self.proof
        legacy_only = dict(self.session, identity_verified=False, shop_id='', user_id='')
        self.assertTrue(self.flags(legacy_only)['verified'])
        self.assertFalse(self.flags(dict(self.session, shop_id='other'))['verified'])
        self.assertFalse(self.flags(dict(self.session, legacy_account=None))['verified'])

    def test_backend_read_failure_cannot_fake_login_or_break_rendering(self):
        self.fleet.store_metadata.side_effect = RuntimeError('unavailable')
        self.fleet.pdd.backend_session_binding.side_effect = RuntimeError('unavailable')
        self.assertFalse(self.flags()['verified'])
        self.assertFalse(self.flags()['duty'])
        self.host.browsers[self.sid] = SimpleNamespace(current_route_kind='chat_url')
        self.host.account_states[self.sid] = 'verified'
        self.host.page_states[self.sid] = ('ready', '')
        self.assertTrue(self.flags()['verified'])
        self.assertFalse(self.flags()['duty'])

    def test_douyin_duty_requires_current_identity_and_runtime(self):
        self.host.fleet = None
        dy = dict(self.session, platform='douyin')
        self.host.browsers[self.sid] = SimpleNamespace(current_route_kind='chat_url')
        self.host.account_states[self.sid] = 'verified'
        self.host.page_states[self.sid] = ('ready', '')
        self.host.auto_controller = SimpleNamespace(
            capability=lambda _sid: {'can_send': True, 'mode': 'send'},
            is_enabled=lambda _sid: True)
        self.host.store_runtime = SimpleNamespace(metadata=lambda _sid: {'enabled': True, 'ready': True})
        self.assertTrue(self.flags(dy)['duty'])
        self.assertFalse(self.flags(dict(dy, identity_verified=False))['duty'])
        self.host.page_states[self.sid] = ('loading', '')
        self.assertFalse(self.flags(dy)['duty'])


if __name__ == '__main__':
    unittest.main()
