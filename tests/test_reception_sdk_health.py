"""An idle verified page may recover; no delivery record grants reload rights."""
import json
import shutil
import subprocess
import unittest
from unittest.mock import Mock, patch

from tests import test_reception_page_resume as page_resume
from ui.reception_auto_reply import OwnedPageTransport
from ui.reception_sdk_health import _read_script


class SdkInitializationRecoveryTests(unittest.TestCase):
    def fixture(self):
        h = page_resume.PageResumeTests().harness()
        # Match the built-in adapter's runtime-only stop. The legacy fixture's
        # fallback set_enabled also writes policy, unlike the production path.
        def stop_runtime(sid):
            h.adapter.states[sid].update(enabled=False, ready=False, phase='PAUSED')
            return True
        h.adapter.stop_runtime = stop_runtime
        h.host.auto_controller.transport = OwnedPageTransport()
        h.page = Mock()
        h.host.browsers['a'].view.page = lambda: h.page
        h.host.browsers['a'].reload = Mock()
        h.health = h.c._sdk_initialization_recovery
        h.health.checks.clear()  # Start this monitor fixture after host readiness.
        return h

    @staticmethod
    def result(**fields):
        return {'reason': 'SDK_HISTORY_INITIALIZATION_FAILED', 'document_epoch': '1000', 'idle': True, **fields}

    def callback(self, h):
        h.health.tick()
        h.page.runJavaScript.assert_called_once()
        return h.page.runJavaScript.call_args.args[1]

    def test_observed_failure_uses_existing_pause_and_fresh_page_admission(self):
        h = self.fixture()
        before = list(h.registry.writes)
        callback = self.callback(h)
        callback(self.result())
        callback(self.result())
        h.host.browsers['a'].reload.assert_called_once_with()
        self.assertIn('a', h.c._page_resumes)
        self.assertFalse(h.adapter.metadata('a')['enabled'])
        self.assertEqual(h.registry.writes, before)
        self.assertTrue(h.registry.get('a')['auto_reply_enabled'])
        h.c._tick_page_resumes()
        self.assertIn('a', h.c._page_resumes)  # Old ready status cannot resume.
        page_resume.PageResumeTests().loaded(h)
        h.c._tick_page_resumes()
        h.c.tick()
        self.assertTrue(h.c.store_metadata('a')['ready'])

    def test_unknown_healthy_draft_or_foreign_document_never_reload(self):
        for result in (None, {}, self.result(idle=False), self.result(idle=1),
                       self.result(document_epoch='2000'), self.result(reason='OTHER'),
                       dict(self.result(), extra='untrusted')):
            with self.subTest(result=result):
                h = self.fixture()
                self.callback(h)(result)
                h.host.browsers['a'].reload.assert_not_called()
                self.assertNotIn('a', h.c._page_resumes)

    def test_host_busy_unverified_paused_or_disabled_is_not_probed(self):
        for case in ('pending', 'in_flight', 'unverified_dispatch', 'pause', 'deleting',
                     'identity', 'page', 'preference', 'platform', 'transport', 'pilot', 'disposed'):
            with self.subTest(case=case):
                h = self.fixture()
                if case in ('pending', 'in_flight', 'unverified_dispatch'): h.shutdown['a'] = {case: True}
                elif case == 'pause': h.c.pause(['a'])
                elif case == 'deleting': h.host._deleting_sessions.add('a')
                elif case == 'identity': h.host.account_states['a'] = 'unverified'
                elif case == 'page': h.host.page_states['a'] = ('loading', '')
                elif case == 'preference': h.registry.records['a']['auto_reply_enabled'] = False
                elif case == 'platform': h.registry.records['a']['platform'] = 'pinduoduo'
                elif case == 'transport': h.host.auto_controller.transport = Mock()
                elif case == 'pilot': h.c._pilot_only.add('a')
                else: h.c._disposed = True
                h.health.tick()
                h.page.runJavaScript.assert_not_called()

    def test_late_callback_rechecks_all_local_ownership_and_activity(self):
        for case in ('pause', 'selected', 'epoch', 'shop', 'page', 'pending', 'unknown', 'expired'):
            with self.subTest(case=case):
                h = self.fixture()
                callback = self.callback(h)
                if case == 'pause': h.c.pause(['a'])
                elif case == 'selected': h.host.current_session_id = 'a'
                elif case == 'epoch': h.host.auto_controller._epochs['a'] += 1
                elif case == 'shop': h.registry.records['a']['shop_id'] = 'other'
                elif case == 'page': h.host.browsers['a'].view.page = Mock(return_value=object())
                elif case == 'pending': h.shutdown['a'] = {'pending': True}
                elif case == 'unknown': h.unknown['a'] = True
                else: h.now += 10
                callback(self.result())
                h.host.browsers['a'].reload.assert_not_called()

    def test_read_and_reload_cooldowns_do_not_extend_or_replay_the_callback(self):
        h = self.fixture()
        old = self.callback(h)
        h.health.tick()
        self.assertEqual(h.page.runJavaScript.call_count, 1)
        h.now = 120
        h.health.tick()
        self.assertEqual(h.page.runJavaScript.call_count, 2)
        old(self.result())
        h.host.browsers['a'].reload.assert_not_called()
        h.page.runJavaScript.call_args.args[1](self.result())
        self.assertEqual(h.health.reloaded['a'], 120)
        page_resume.PageResumeTests().loaded(h)
        h.c._tick_page_resumes()
        h.now = 240
        h.health.tick()
        self.assertEqual(h.page.runJavaScript.call_count, 2)

    def test_normal_page_capture_can_reject_reentrancy_without_reload(self):
        h = self.fixture()
        callback = self.callback(h)
        h.c.capture_page_resume = Mock(return_value=False)
        callback(self.result())
        h.c.capture_page_resume.assert_called_once_with('a')
        h.host.browsers['a'].reload.assert_not_called()

    def test_busy_or_ineligible_local_checks_are_also_throttled(self):
        h = self.fixture()
        h.health._target = Mock(return_value=None)
        h.health.tick()
        h.health.tick()
        h.health._target.assert_called_once_with('a')
        h.now += 120
        h.health.tick()
        self.assertEqual(h.health._target.call_count, 2)

    @unittest.skipUnless(shutil.which('node'), 'Node is required for composed reader verification')
    def test_composed_reader_requires_exact_account_document_empty_editor_and_failed_sdk(self):
        capability = "({native_context_state:'ready',available:false,diagnostics:['SDK_HISTORY_INITIALIZATION_FAILED']})"
        base = dict(account_identity_verified=True, adapter_verified=True, account_diagnostics=[],
                    account_state=dict(login_expired=False, network_error=False),
                    identity=dict(shop_id='shop', operator_id='operator'),
                    baseline=dict(document_epoch='1000'), composer_empty=True,
                    attachments_present=False, render_pending=False)
        cases = [({}, True), ({'composer_empty': False}, False), ({'attachments_present': True}, False),
                 ({'render_pending': True}, False), ({'account_identity_verified': False}, False),
                 ({'identity': {'shop_id': 'other', 'operator_id': 'operator'}}, False),
                 ({'baseline': {'document_epoch': '2000'}}, False)]
        for change, allowed in cases:
            with self.subTest(change=change):
                with patch('ui.reception_sdk_health.build_sdk_send_probe_script', return_value=capability), \
                     patch('ui.reception_sdk_health.build_snapshot_script', return_value=json.dumps({**base, **change})):
                    script = _read_script(('s', 'douyin', 'shop', 'operator', 'profile'), '1000')
                result = subprocess.run([shutil.which('node'), '-'],
                    input='global.performance={timeOrigin:1000};process.stdout.write(JSON.stringify(' + script + '));',
                    capture_output=True, text=True, check=True, timeout=10)
                self.assertEqual(json.loads(result.stdout), self.result() if allowed else None)
