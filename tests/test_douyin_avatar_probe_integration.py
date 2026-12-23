"""Offline lifecycle tests for the reception host's metadata-only probe."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI, _douyin_avatar_event


class DouyinAvatarIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.temp.name) / 'sessions.json')
        self.sid = self.registry.create('douyin', 'test')['session_id']
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
                                    import_legacy=False, enable_auto_reply=False)
        if self.ui.douyin_avatar_probe is not None:
            self.ui.douyin_avatar_probe.dispose()
        self.fake = Mock()
        self.fake._pending = {}
        self.ui.douyin_avatar_probe = self.fake
        self.ui._douyin_avatar_binding = Mock(return_value=('test-binding',))
        self.ui.open_session(self.sid)
        self.browser = self.ui.browsers[self.sid]
        self.browser._disposed = False
        self.callbacks = []
        page = SimpleNamespace(runJavaScript=lambda _script, callback: self.callbacks.append(callback))
        self.browser.view = SimpleNamespace(page=lambda: page)
        self.browser.current_route_kind = 'chat_url'

    def tearDown(self):
        self.ui.dispose()
        self.ui.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def _identity(self, verified=True):
        identity = {'verified': verified, 'shop_id': 'shop-A', 'user_id': 'operator-A'}
        with patch('core.reception_dom.build_account_identity_script', return_value='fake'), \
             patch('core.reception_dom.normalize_account_identity', return_value=identity):
            self.ui._probe_account_identity(self.sid, self.browser)
            self.assertTrue(self.callbacks)
            self.callbacks.pop()({})

    def test_verified_identity_starts_only_own_probe(self):
        self._identity()
        self.fake.probe.assert_called_once_with(self.sid, self.browser)
        self.assertEqual(self.ui.account_states[self.sid], 'verified')

    def test_probe_failure_does_not_break_verified_identity(self):
        self.fake.probe.side_effect = RuntimeError('sensitive platform data')
        self._identity()
        self.assertEqual(self.ui.account_states[self.sid], 'verified')
        self.assertTrue(self.registry.get(self.sid)['identity_verified'])

    def test_unverified_identity_and_page_invalidation_cancel_probe(self):
        self.ui._probe_identity_unverified(self.sid)
        self.fake.cancel.assert_called_with(self.sid, transient=True)
        self.fake.cancel.reset_mock()
        self.ui._page_state_changed(self.sid, 'loading', 'loading')
        self.fake.cancel.assert_called_with(self.sid, transient=False)

    def test_changed_page_cancels_but_stale_browser_does_not(self):
        self.fake._pending[self.sid] = SimpleNamespace(url='old-page')
        self.ui._pilot_location_observed(self.sid, self.browser, 'new-page')
        self.fake.cancel.assert_called_once_with(self.sid, transient=False)
        self.fake.cancel.reset_mock()
        self.ui._pilot_location_observed(self.sid, object(), 'another-page')
        self.fake.cancel.assert_not_called()

    def test_exit_disposes_probe(self):
        self.assertTrue(self.ui.dispose())
        self.fake.dispose.assert_called_once_with()

    def test_log_only_accepts_fixed_categories(self):
        with patch('loguru.logger.info') as info:
            for item in ('started', 'request_failed', 'request_timeout', 'probe_deadline', 'rejected', 'MISSING',
                         'EMPTY', 'NON_HTTPS', 'HTTPS_DOUYINPIC', 'HTTPS_BYTEIMG',
                         'HTTPS_JINRITEMAI', 'HTTPS_SNSSDK', 'HTTPS_DOUYIN',
                         'HTTPS_ECOMBDIMG', 'HTTPS_OTHER', 'start_callback_deadline', 'read_callback_deadline',
                         'ready_queued', 'probe_scheduled', 'lookup_verified', 'lookup_rejected'):
                _douyin_avatar_event(item)
            self.assertEqual(info.call_count, 21)
            info.reset_mock()
            for item in ('https://example.invalid/private', 'shop-A', None, {}, ['EMPTY']):
                _douyin_avatar_event(item)
            info.assert_not_called()


if __name__ == '__main__':
    unittest.main()
