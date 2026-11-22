"""Duplicate status must not imply that an observed buyer message is absent."""
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from core.reception_auto_reply import _message_key
from tests import test_native_auto_reply as native_fixture
from tests import test_reception_receive_status_ui as ui_fixture

DUPLICATE_TEXT = '本轮未取得此消息的处理权，未发起发送。请在平台会话中核对是否已有回复。'
IDLE_TEXT = '仅观察本店页面当前打开的会话；没有可处理的新消息'


def verified_snapshot(session, message_id='baseline'):
    raw = native_fixture.snapshot(session, message_id)
    raw.update(account_identity_verified=True, account_diagnostics=[],
               account_state={'login_expired': False, 'network_error': False})
    return raw


class ControllerDuplicateStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        native_fixture.NativeAutoReplyTests.setUpClass()

    def setUp(self):
        self.fixture = native_fixture.NativeAutoReplyTests('test_persisted_preferences_never_arm_runtime_automatically')
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        for session in (self.fixture.a, self.fixture.b):
            sid = session['session_id']
            self.fixture.registry.bind_verified_identity(sid, {
                'success': True, 'platform': session['platform'],
                'shop_id': 'official-' + sid, 'user_id': 'official-operator'})

    def _arm_and_baseline(self, session):
        f = self.fixture
        sid = session['session_id']
        f.controller.set_enabled(sid, True)
        f.controller.tick()
        f.transport.respond(sid, verified_snapshot(session))
        self.assertEqual(f.core.last_outcomes[sid].status, 'BASELINE')
        f.engine.assert_not_awaited()

    def _check_states(self, session):
        f = self.fixture
        self._arm_and_baseline(session)
        sid = session['session_id']
        for state in ('CANCELLED', 'SENT', 'SENT_UNVERIFIED'):
            with self.subTest(ledger_status=state):
                raw = verified_snapshot(session, 'synthetic-' + state)
                data, current = f.controller._snapshot(sid, raw)
                self.assertIs(data['account_identity_verified'], True)
                self.assertTrue(f.core._ledger.claim(_message_key(current), state))
                f.controller.tick()
                f.transport.respond(sid, raw)
                self.assertEqual(f.core.last_outcomes[sid].reason, 'duplicate_message')
                self.assertEqual(f.statuses[-1][2], DUPLICATE_TEXT)
                f.engine.assert_not_awaited()
                self.assertFalse(f.transport.sends)

    def test_pinduoduo_duplicate_does_not_claim_delivery(self):
        self._check_states(self.fixture.a)

    def test_douyin_duplicate_does_not_claim_delivery(self):
        self._check_states(self.fixture.b)

    def test_other_idle_retains_existing_wording(self):
        f = self.fixture
        self._arm_and_baseline(f.a)
        sid = f.a['session_id']
        def idle(*args, **kwargs):
            f.core._outcome(sid, 'SKIPPED', 'other_case')
        with patch.object(f.core, 'observe', side_effect=idle):
            f.controller.tick()
            f.transport.respond(sid, verified_snapshot(f.a, 'synthetic-idle'))
        self.assertEqual(f.statuses[-1][2], IDLE_TEXT)
        f.engine.assert_not_awaited()
        self.assertFalse(f.transport.sends)


class StoreDuplicateStatusDisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ui_fixture.Integration.setUpClass()

    def setUp(self):
        self.fixture = ui_fixture.Integration('test_signal_refreshes_current_card_and_real_table_with_other_shop_unchanged')
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)

    def test_running_store_preserves_duplicate_warning(self):
        f = self.fixture
        sid = f.sid
        f.ui.auto_controller.capability = lambda _: {'mode': 'send', 'can_observe': True, 'can_send': True}
        f.ui.auto_controller.is_enabled = lambda _: True
        f.ui.store_runtime = SimpleNamespace(
            _capable=lambda _: True,
            metadata=lambda _: {'enabled': True, 'ready': True, 'phase': 'RUNNING',
                'pending_replies': {'phase': 'READY', 'candidate_count': 1, 'last_blocked_count': 0},
                'queued': 0})
        f.rows[sid].update(enabled=True, ready=True, requested=True, desired=True, phase='RUNNING', reason='')
        f.ui.auto_outcomes[sid] = ('SKIPPED', DUPLICATE_TEXT)
        f.ui._restore_auto_controls()
        self.assertIn(DUPLICATE_TEXT, f.ui.auto_status_label.text())
        f.assert_preserved()
