"""Offline tests for shop-avatar binding and rendering; no live platform data."""
import copy
import os
import tempfile
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from ui.native_reception import NativeReceptionUI

ROUTE = 'https://im.jinritemai.com/pc_seller_v2/main/workspace'
LOGO_A = 'https://img.ecombdimg.com/synthetic-a.png'
LOGO_B = 'https://img.ecombdimg.com/synthetic-b.png'


class Profile:
    def __init__(self, path): self.path = path
    def persistentStoragePath(self): return self.path


class Page:
    def __init__(self, profile): self.profile_obj, self.current_url = profile, ROUTE
    def profile(self): return self.profile_obj
    def url(self): return SimpleNamespace(toString=lambda: self.current_url)


class Browser:
    def __init__(self, session):
        self.session = copy.deepcopy(session)
        self.profile = Profile(session['profile_dir'])
        self.page = Page(self.profile)
        self.view = SimpleNamespace(page=lambda: self.page, url=lambda: self.page.url())
        self.current_route_kind, self._disposed = 'chat_url', False


class DouyinShopAvatarUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        path = Path(self.temp.name)
        registry = EmbeddedSessionRegistry(path / 'sessions.json', profile_root=path / 'profiles')
        self.a, self.b = [], []
        for target, shop, user in ((self.a, 'shop-A', 'user-A'), (self.b, 'shop-B', 'user-B')):
            sid = registry.create('douyin')['session_id']
            registry.bind_verified_identity(sid, {'success': True, 'platform': 'douyin',
                                                  'shop_id': shop, 'user_id': user})
            target.extend([sid, Browser(registry.get(sid))])
        self.host = SimpleNamespace(registry=registry, _disposed=False, _host_lock_failed=False,
            _deleting_sessions=set(), browsers={self.a[0]: self.a[1], self.b[0]: self.b[1]},
            _identity_epochs={self.a[0]: 7, self.b[0]: 8},
            account_states={self.a[0]: 'verified', self.b[0]: 'verified'},
            page_states={self.a[0]: ('ready', ''), self.b[0]: ('ready', '')},
            _douyin_avatar_bindings={}, _deferred_douyin_avatar_sids=set(),
            _douyin_page_avatars={}, _avatar_failed=set(),
            _avatar_cache={}, _load_avatar_store=Mock(return_value={}), _schedule_refresh=Mock(),
            _remember_avatar=Mock())
        self.host.douyin_avatar_probe = SimpleNamespace(probe=Mock(return_value=True), cancel=Mock(), _pending={})
        for name in ('_douyin_avatar_binding', '_douyin_avatar_binding_current', '_probe_douyin_shop_avatar',
                     '_on_douyin_avatar_verified', '_cancel_douyin_shop_avatar', '_avatar_url_for'):
            setattr(self.host, name, MethodType(getattr(NativeReceptionUI, name), self.host))

    def receive(self, target, shop, user, epoch, url):
        sid, browser = target
        self.assertTrue(self.host._probe_douyin_shop_avatar(sid, browser))
        self.host._on_douyin_avatar_verified(sid, shop, user, epoch, url)

    def test_avatar_waits_for_reception_start_without_using_a_probe_attempt(self):
        sid, browser = self.a
        self.host.fleet = SimpleNamespace(store_metadata=Mock(return_value={"phase": "PREPARING"}))
        self.assertFalse(self.host._probe_douyin_shop_avatar(sid, browser))
        self.host.douyin_avatar_probe.probe.assert_not_called()
        self.assertNotIn(sid, self.host._douyin_avatar_bindings)
        self.assertIn(sid, self.host._deferred_douyin_avatar_sids)
        self.host.fleet.store_metadata.return_value = {"phase": "RUNNING"}
        self.host._stop_failed_pilot = Mock()
        self.host._render_fleet_summary = Mock()
        self.host.current_session_id = ""
        metadata = {"stores": {sid: {"platform": "douyin", "ready": True}}}
        NativeReceptionUI._fleet_changed(self.host, metadata)
        NativeReceptionUI._fleet_changed(self.host, metadata)
        self.host.douyin_avatar_probe.probe.assert_called_once_with(sid, browser)
        self.assertNotIn(sid, self.host._deferred_douyin_avatar_sids)

    def test_newly_ready_verified_store_probes_without_prior_deferral(self):
        sid, browser = self.a
        self.host._stop_failed_pilot = Mock()
        self.host._render_fleet_summary = Mock()
        self.host.current_session_id = ""
        NativeReceptionUI._fleet_changed(self.host, {"stores": {
            sid: {"platform": "douyin", "ready": True},
            self.b[0]: {"platform": "douyin", "ready": False},
        }})
        self.host.douyin_avatar_probe.probe.assert_called_once_with(sid, browser)

    def test_terminal_probe_event_drains_waiting_verified_store(self):
        sid, browser = self.b
        self.host._deferred_douyin_avatar_sids.add(sid)
        self.host._douyin_avatar_ready_sids = {sid}
        self.host._drain_douyin_avatar_queue = MethodType(
            NativeReceptionUI._drain_douyin_avatar_queue, self.host)
        self.host._schedule_douyin_avatar_drain = MethodType(
            NativeReceptionUI._schedule_douyin_avatar_drain, self.host)
        with patch("ui.native_reception.QTimer.singleShot") as schedule:
            NativeReceptionUI._douyin_avatar_probe_status(self.host, "started")
            schedule.assert_not_called()
            NativeReceptionUI._douyin_avatar_probe_status(self.host, "read_callback_deadline")
            schedule.assert_called_once_with(0, self.host._drain_douyin_avatar_queue)
        schedule.call_args.args[1]()
        self.host.douyin_avatar_probe.probe.assert_called_once_with(sid, browser)
        self.assertNotIn(sid, self.host._deferred_douyin_avatar_sids)

    def test_verified_logos_are_scoped_to_each_store(self):
        self.receive(self.a, 'shop-A', 'user-A', 7, LOGO_A)
        self.receive(self.b, 'shop-B', 'user-B', 8, LOGO_B)
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.a[0])), LOGO_A)
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.b[0])), LOGO_B)
        self.assertEqual(self.host._schedule_refresh.call_count, 2)

    def test_verified_disk_logo_requires_current_browser_identity(self):
        sid, browser = self.a
        self.receive(self.a, 'shop-A', 'user-A', 7, LOGO_A)
        self.host._remember_avatar.assert_called_once()
        key, url = self.host._remember_avatar.call_args.args
        self.host._load_avatar_store.return_value = {key: url}
        self.host._douyin_page_avatars.clear()
        record = self.host.registry.get(sid)
        self.assertEqual(self.host._avatar_url_for(record), LOGO_A)
        browser.session['user_id'] = 'other-operator'
        self.assertEqual(self.host._avatar_url_for(record), '')

    def test_logo_read_does_not_return_or_remove_reentrant_replacement(self):
        sid = self.a[0]
        for outcome in (False, True):
            with self.subTest(outcome=outcome):
                self.receive(self.a, 'shop-A', 'user-A', 7, LOGO_A)
                original = self.host._douyin_page_avatars[sid]
                newer = (original[0], 'https://img.ecombdimg.com/new.png')
                def replace(*_):
                    self.host._douyin_page_avatars[sid] = newer
                    return outcome
                with patch.object(self.host, '_douyin_avatar_binding_current', side_effect=replace):
                    self.assertEqual(self.host._avatar_url_for(self.host.registry.get(sid)), '')
                self.assertIs(self.host._douyin_page_avatars.get(sid), newer)

    def test_logo_read_hides_cached_image_if_account_changes_during_check(self):
        self.receive(self.a, 'shop-A', 'user-A', 7, LOGO_A)
        sid = self.a[0]; original = self.host._douyin_page_avatars[sid]
        def change(*_):
            self.host.account_states[sid] = 'unverified'
            return True
        with patch.object(self.host, '_douyin_avatar_binding_current', side_effect=change):
            self.assertEqual(self.host._avatar_url_for(self.host.registry.get(sid)), '')
        self.assertIs(self.host._douyin_page_avatars.get(sid), original)

    def test_probe_rejects_stale_browser_account(self):
        sid, browser = self.a
        browser.session['user_id'] = 'previous-operator'
        self.assertFalse(self.host._probe_douyin_shop_avatar(sid, browser))
        self.host.douyin_avatar_probe.probe.assert_not_called()

    def test_newly_verified_registry_can_probe_when_browser_snapshot_is_unbound(self):
        sid, browser = self.a
        browser.session.update(identity_verified=False, shop_id='', user_id='')
        self.assertTrue(self.host._probe_douyin_shop_avatar(sid, browser))
        self.host._on_douyin_avatar_verified(sid, 'shop-A', 'user-A', 7, LOGO_A)
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(sid)), LOGO_A)

    def test_account_change_after_probe_discards_late_logo(self):
        sid, browser = self.a
        self.assertTrue(self.host._probe_douyin_shop_avatar(sid, browser))
        browser.session['shop_id'] = 'different-shop'
        self.host._on_douyin_avatar_verified(sid, 'shop-A', 'user-A', 7, LOGO_A)
        self.assertNotIn(sid, self.host._douyin_page_avatars)
        self.host._schedule_refresh.assert_not_called()

    def test_invalid_identity_epoch_and_host_cannot_update_other_store(self):
        for shop, user, epoch, url in (('shop-B', 'user-A', 7, LOGO_A),
                                       ('shop-A', 'user-B', 7, LOGO_A),
                                       ('shop-A', 'user-A', 8, LOGO_A),
                                       ('shop-A', 'user-A', 7, 'https://invalid.example/logo.png')):
            with self.subTest(shop=shop, user=user, epoch=epoch, url=url):
                self.receive(self.a, shop, user, epoch, url)
                self.assertNotIn(self.a[0], self.host._douyin_page_avatars)
                self.assertNotIn(self.b[0], self.host._douyin_page_avatars)
        self.host._schedule_refresh.assert_not_called()

    def test_stale_binding_rejects_old_callback(self):
        sid, browser = self.a
        for change in (lambda: self.host._identity_epochs.__setitem__(sid, 9),
                       lambda: self.host.account_states.__setitem__(sid, 'unverified'),
                       lambda: self.host.page_states.__setitem__(sid, ('loading', '')),
                       lambda: self.host._deleting_sessions.add(sid),
                       lambda: setattr(browser.page, 'current_url', 'https://invalid.example/'),
                       lambda: setattr(browser.profile, 'path', browser.profile.path + '-changed')):
            with self.subTest(change=change):
                self.host._identity_epochs[sid] = 7
                self.host.account_states[sid] = 'verified'
                self.host.page_states[sid] = ('ready', '')
                self.host._deleting_sessions.clear()
                browser.page.current_url = ROUTE
                browser.profile.path = self.host.registry.get(sid)['profile_dir']
                self.assertTrue(self.host._probe_douyin_shop_avatar(sid, browser))
                change()
                self.host._on_douyin_avatar_verified(sid, 'shop-A', 'user-A', 7, LOGO_A)
                self.assertNotIn(sid, self.host._douyin_page_avatars)
        self.host._schedule_refresh.assert_not_called()

    def test_transient_identity_loss_hides_cached_logo_until_reverified(self):
        self.receive(self.a, 'shop-A', 'user-A', 7, LOGO_A)
        sid = self.a[0]
        self.host._cancel_douyin_shop_avatar(sid, transient=True)
        self.host.account_states[sid] = 'unverified'
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(sid)), '')
        self.host.account_states[sid] = 'verified'
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(sid)), LOGO_A)

    def test_invalid_snapshot_cannot_display_or_destroy_current_logo(self):
        record = self.host.registry.get(self.a[0])
        for forged in (dict(record, shop_id='shop-B'), dict(record, user_id='user-B'),
                       dict(record, identity_verified=False)):
            with self.subTest(case=(forged['shop_id'], forged['user_id'], forged['identity_verified'])):
                self.receive(self.a, 'shop-A', 'user-A', 7, LOGO_A)
                self.assertEqual(self.host._avatar_url_for(forged), '')
                self.assertEqual(self.host._avatar_url_for(record), LOGO_A)

    def test_cancel_invalidates_only_target_and_old_callback_is_ignored(self):
        self.receive(self.b, 'shop-B', 'user-B', 8, LOGO_B)
        self.assertTrue(self.host._probe_douyin_shop_avatar(*self.a))
        self.host._cancel_douyin_shop_avatar(self.a[0])
        self.host._on_douyin_avatar_verified(self.a[0], 'shop-A', 'user-A', 7, LOGO_A)
        self.assertNotIn(self.a[0], self.host._douyin_page_avatars)
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.b[0])), LOGO_B)

    def test_image_download_rejects_redirect_without_writing(self):
        import urllib.error
        handlers = []
        def build_opener(handler):
            handlers.append(handler)
            opener = Mock()
            opener.open.side_effect = urllib.error.HTTPError(LOGO_A, 302, 'redirect', {}, None)
            return opener
        signal = Mock()
        file = Path(self.temp.name) / 'image'
        host = SimpleNamespace(_avatar_disk_path=lambda _: file, avatar_loaded=signal)
        with patch('urllib.request.build_opener', side_effect=build_opener), \
             patch('urllib.request.urlopen') as urlopen:
            NativeReceptionUI._fetch_avatar(host, LOGO_A, douyin=True)
        self.assertEqual(len(handlers), 1)
        self.assertIsNone(handlers[0].redirect_request(None, None, 302, '', {}, 'https://invalid.example/'))
        urlopen.assert_not_called()
        self.assertFalse(file.exists())
        signal.emit.assert_called_once_with('douyin:' + LOGO_A)


if __name__ == '__main__': unittest.main()
