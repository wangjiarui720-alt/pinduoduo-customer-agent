"""Legacy page-avatar callbacks must stay bound to the originating store."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

from tests import test_native_reception as fixture
from ui.platform_browser import PlatformBrowser


class LegacyAvatarGuardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.NativeReceptionTests.setUpClass()

    def setUp(self):
        self.fx = fixture.NativeReceptionTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui = self.fx.ui
        self.a = self.fx.registry.create('taobao', 'A')
        self.b = self.fx.registry.create('tmall', 'B')
        self.browser = self.ui.ensure_session_browser(self.a['session_id'])
        self.other = self.ui.ensure_session_browser(self.b['session_id'])
        self.remember = patch.object(self.ui, '_remember_avatar').start()
        self.addCleanup(patch.stopall)
        patch.object(self.ui, 'refresh_sessions').start()

    def test_valid_owned_signal_is_kept_but_foreign_sid_is_ignored(self):
        url = 'https://example.test/a.png'
        self.browser.avatar_ready.emit(self.b['session_id'], url)
        self.assertNotIn(self.b['session_id'], self.ui._avatar_cache)
        self.remember.assert_not_called()
        self.browser.avatar_ready.emit(self.a['session_id'], url)
        self.assertEqual(self.ui._avatar_url_for(self.a), url)
        self.remember.assert_called_once_with(self.a['session_id'], url)

    def test_replaced_disposed_and_deleted_browsers_cannot_update(self):
        sid = self.a['session_id']
        url = 'https://example.test/stale.png'
        self.ui.browsers[sid] = fixture.FakeBrowser(self.a, self.ui.pages)
        self.browser.avatar_ready.emit(sid, url)
        self.ui.browsers[sid] = self.browser
        self.browser.disposed = True
        self.browser.avatar_ready.emit(sid, url)
        self.browser.disposed = False
        self.ui._deleting_sessions.add(sid)
        self.browser.avatar_ready.emit(sid, url)
        self.assertNotIn(sid, self.ui._avatar_cache)
        self.remember.assert_not_called()

    def test_destroyed_browser_and_registry_failure_fail_closed(self):
        from PyQt6 import sip
        sid = self.a['session_id']
        with patch.object(self.fx.registry, 'get', side_effect=OSError('synthetic')):
            self.browser.avatar_ready.emit(sid, 'https://example.test/a.png')
        sip.delete(self.browser)
        # A queued Python callback may outlive the underlying Qt widget.
        self.ui._owned_avatar_ready(sid, self.browser, sid, 'https://example.test/a.png')
        self.assertNotIn(sid, self.ui._avatar_cache)
        self.remember.assert_not_called()
        self.ui.browsers[sid] = fixture.FakeBrowser(self.a, self.ui.pages)

    def test_registry_read_reentering_browser_replacement_drops_result(self):
        callback = self._request()
        sid = self.a['session_id']
        original_get = self.fx.registry.get
        replacement = fixture.FakeBrowser(self.a, self.ui.pages)

        def replace_during_read(key):
            record = original_get(key)
            self.ui.browsers[sid] = replacement
            return record

        with patch.object(self.fx.registry, 'get', side_effect=replace_during_read):
            callback('https://example.test/stale.png')
        self.assertNotIn('_avatar_url', self.browser.session)
        self.remember.assert_not_called()

    def test_request_binding_rejects_first_verified_identity_then_new_request_works(self):
        sid = self.a['session_id']
        old_guard = self.browser._avatar_guard_factory()
        self.assertTrue(old_guard())
        self.fx.registry.bind_verified_identity(sid, {
            'success': True, 'platform': 'taobao', 'shop_id': 'shop-a', 'user_id': 'user-a',
        })
        self.assertFalse(old_guard())
        new_guard = self.browser._avatar_guard_factory()
        self.assertIsNotNone(new_guard)
        self.assertTrue(new_guard())

    def _request(self):
        page = SimpleNamespace(runJavaScript=Mock())
        browser = self.browser
        browser._disposed = False
        browser._page_loading = False
        browser._page = page
        browser._avatar_page_epoch = 1
        browser.view = SimpleNamespace(page=lambda: page)
        browser._on_avatar_extracted = MethodType(PlatformBrowser._on_avatar_extracted, browser)
        browser._extract_shop_avatar = MethodType(PlatformBrowser._extract_shop_avatar, browser)
        browser._extract_shop_avatar()
        return page.runJavaScript.call_args.args[1]

    def test_async_identity_change_is_rejected_before_session_cache(self):
        callback = self._request()
        sid = self.a['session_id']
        self.fx.registry.bind_verified_identity(sid, {
            'success': True, 'platform': 'taobao', 'shop_id': 'shop-a', 'user_id': 'user-a',
        })
        with patch('ui.platform_browser.QTimer.singleShot') as timer:
            callback('https://example.test/stale.png')
        self.assertNotIn('_avatar_url', self.browser.session)
        self.assertNotIn(sid, self.ui._avatar_cache)
        self.remember.assert_not_called()
        self.assertEqual(timer.call_count, 1)
        # The retry makes a fresh request under the new binding; it never
        # reuses the stale result and remains bounded to the same document.
        retry = timer.call_args.args[1]
        page = self.browser._page
        retry()
        self.assertEqual(page.runJavaScript.call_count, 2)
        page.runJavaScript.call_args.args[1]('https://example.test/fresh.png')
        self.assertEqual(self.ui._avatar_cache[sid], 'https://example.test/fresh.png')

    def test_valid_async_result_keeps_session_and_host_avatar(self):
        callback = self._request()
        callback('https://example.test/current.png')
        self.assertEqual(self.browser.session['_avatar_url'], 'https://example.test/current.png')
        self.remember.assert_called_once_with(self.a['session_id'], 'https://example.test/current.png')

    def test_rename_drops_old_result_and_new_request_uses_new_name(self):
        callback = self._request()
        self.fx.registry.rename(self.a['session_id'], '新备注')
        self.browser.session['display_name'] = '新备注'
        with patch('ui.platform_browser.QTimer.singleShot') as timer:
            callback('https://example.test/old.png')
        self.assertNotIn('_avatar_url', self.browser.session)
        self.remember.assert_not_called()
        timer.call_args.args[1]()
        page = self.browser._page
        self.assertIn('新备注', page.runJavaScript.call_args.args[0])
        page.runJavaScript.call_args.args[1]('https://example.test/new.png')
        self.remember.assert_called_once_with(self.a['session_id'], 'https://example.test/new.png')

    def test_older_overlapping_request_cannot_overwrite_newer_avatar(self):
        old = self._request()
        page = self.browser._page
        self.browser._extract_shop_avatar()
        new = page.runJavaScript.call_args.args[1]
        new('https://example.test/new.png')
        old('https://example.test/old.png')
        self.assertEqual(self.browser.session['_avatar_url'], 'https://example.test/new.png')
        self.remember.assert_called_once_with(self.a['session_id'], 'https://example.test/new.png')

    def test_navigation_or_owned_browser_change_blocks_async_result(self):
        callback = self._request()
        self.browser._avatar_page_epoch += 1
        callback('https://example.test/stale.png')
        self.assertNotIn('_avatar_url', self.browser.session)
        callback = self._request()
        self.ui.browsers[self.a['session_id']] = fixture.FakeBrowser(self.a, self.ui.pages)
        callback('https://example.test/stale.png')
        self.assertNotIn('_avatar_url', self.browser.session)
        self.remember.assert_not_called()

    def test_retry_does_not_restart_after_context_changes(self):
        callback = self._request()
        with patch('ui.platform_browser.QTimer.singleShot') as timer:
            callback(None)
        self.assertEqual(timer.call_count, 1)
        retry = timer.call_args.args[1]
        self.browser._avatar_page_epoch += 1
        self.browser._extract_shop_avatar = Mock()
        retry()
        self.browser._extract_shop_avatar.assert_not_called()


if __name__ == '__main__':
    unittest.main()
