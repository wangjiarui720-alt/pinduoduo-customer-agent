"""PDD avatar UI assembly; fake sessions, pages and metadata only."""
import copy
import os
from pathlib import Path
import sys
import tempfile
from types import MethodType, SimpleNamespace, ModuleType
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from ui.native_reception import NativeReceptionUI
from tests import test_reception_identity_timeout as identity_fixture


URL = "https://mms.pinduoduo.com/chat-merchant/index.html"
LOGO = "https://cdn.pddpic.com/page.png"


class Profile:
    def __init__(self, path): self.path = path
    def persistentStoragePath(self): return self.path


class Page:
    def __init__(self, profile): self.profile_obj, self.current_url = profile, URL
    def profile(self): return self.profile_obj
    def url(self): return SimpleNamespace(toString=lambda: self.current_url)


class Browser:
    def __init__(self, session, profile, page):
        self.session, self.profile, self.page = copy.deepcopy(session), profile, page
        self.current_route_kind, self._disposed = "chat_url", False
        self.view = SimpleNamespace(page=lambda: self.page, url=lambda: self.page.url())


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name)
        registry = EmbeddedSessionRegistry(path / 'sessions.json', profile_root=path / 'profiles')
        session = registry.create('pinduoduo')
        self.sid = session['session_id']
        registry.bind_verified_identity(self.sid, {'success': True, 'platform': 'pinduoduo',
            'shop_id': 'shop-A', 'user_id': 'user-A'})
        self.profile = Profile(session['profile_dir'])
        self.page = Page(self.profile)
        self.browser = Browser(registry.get(self.sid), self.profile, self.page)
        self.host = SimpleNamespace(registry=registry, _disposed=False, _host_lock_failed=False,
            _deleting_sessions=set(), browsers={self.sid: self.browser},
            _identity_epochs={self.sid: 7}, account_states={self.sid: 'verified'},
            page_states={self.sid: ('ready', '')}, _pdd_avatar_bindings={}, _pdd_page_avatars={},
            _avatar_failed={'pdd:' + LOGO}, _schedule_refresh=Mock(), _remember_avatar=Mock(),
            _load_shop_logos=Mock(return_value={'shop-A': 'https://cdn.pddpic.com/db.png'}))
        self.host.pdd_avatars = SimpleNamespace(probe=Mock(return_value=True), cancel=Mock(), _pending={})
        for name in ('_pdd_avatar_binding', '_pdd_avatar_binding_current', '_probe_pdd_shop_avatar',
                     '_on_pdd_avatar_verified', '_cancel_pdd_shop_avatar', '_avatar_url_for'):
            setattr(self.host, name, MethodType(getattr(NativeReceptionUI, name), self.host))

    def probe(self):
        self.assertTrue(self.host._probe_pdd_shop_avatar(self.sid, self.browser))

    def test_probe_rejects_stale_browser_account(self):
        self.browser.session['user_id'] = 'previous-operator'
        self.assertFalse(self.host._probe_pdd_shop_avatar(self.sid, self.browser))
        self.host.pdd_avatars.probe.assert_not_called()

    def test_newly_verified_registry_can_probe_when_browser_snapshot_is_unbound(self):
        self.browser.session.update(identity_verified=False, shop_id='', user_id='')
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), LOGO)

    def test_account_change_after_probe_discards_late_logo(self):
        self.probe()
        self.browser.session['shop_id'] = 'different-shop'
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.assertNotIn(self.sid, self.host._pdd_page_avatars)
        self.host._schedule_refresh.assert_not_called()
        self.host._remember_avatar.assert_not_called()

    def test_verified_page_logo_wins_then_stale_context_uses_db(self):
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), LOGO)
        self.assertNotIn('pdd:' + LOGO, self.host._avatar_failed)
        self.host._schedule_refresh.assert_called_once_with()
        self.host._remember_avatar.assert_called_once()
        self.host._identity_epochs[self.sid] += 1
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)),
                         'https://cdn.pddpic.com/db.png')
        self.assertNotIn(self.sid, self.host._pdd_page_avatars)

    def test_logo_read_does_not_return_or_remove_reentrant_replacement(self):
        for outcome in (False, True):
            with self.subTest(outcome=outcome):
                self.probe()
                self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
                original = self.host._pdd_page_avatars[self.sid]
                newer = (original[0], 'https://cdn.pddpic.com/new.png')
                def replace(*_):
                    self.host._pdd_page_avatars[self.sid] = newer
                    return outcome
                with patch.object(self.host, '_pdd_avatar_binding_current', side_effect=replace):
                    self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), '')
                self.assertIs(self.host._pdd_page_avatars.get(self.sid), newer)

    def test_logo_read_hides_cached_image_if_account_changes_during_check(self):
        self.probe();self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        original = self.host._pdd_page_avatars[self.sid]
        def change(*_):
            self.host.account_states[self.sid] = 'unverified'
            return True
        with patch.object(self.host, '_pdd_avatar_binding_current', side_effect=change):
            self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), '')
        self.assertIs(self.host._pdd_page_avatars.get(self.sid), original)

    def test_temporary_unverified_hides_but_restores_same_bound_logo(self):
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.host._pilot_core = lambda: None
        NativeReceptionUI._probe_identity_unverified(self.host, self.sid)
        self.assertEqual(self.host.account_states[self.sid], 'unverified')
        self.assertEqual(self.host._identity_epochs[self.sid], 7)
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), '')
        self.assertIn(self.sid, self.host._pdd_page_avatars)
        self.host._load_shop_logos.assert_not_called()
        self.host.pdd_avatars.cancel.assert_called_once_with(self.sid, transient=True)
        self.host.account_states[self.sid] = 'verified'
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), LOGO)
        self.host.pdd_avatars.probe.assert_called_once()

    def test_wrong_or_unknown_live_account_hides_page_and_db_logos(self):
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        for state in ('mismatch', 'unverified', None):
            with self.subTest(state=state):
                if state is None:
                    self.host.account_states.pop(self.sid, None)
                else:
                    self.host.account_states[self.sid] = state
                self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), '')
                self.assertIn(self.sid, self.host._pdd_page_avatars)
        self.host._load_shop_logos.assert_not_called()

    def test_forged_or_stale_snapshot_never_uses_db_or_page_logo(self):
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        actual = self.host.registry.get(self.sid)
        for forged in (dict(actual, shop_id='shop-B'), dict(actual, user_id='user-B'),
                       dict(actual, session_id='a' * 32), dict(actual, identity_verified=False)):
            with self.subTest(forged=forged):
                self.assertEqual(self.host._avatar_url_for(forged), '')
        self.host._load_shop_logos.assert_not_called()
        self.assertEqual(self.host._avatar_url_for(actual), LOGO)

    def test_deleted_or_unreadable_registry_fails_closed(self):
        actual = self.host.registry.get(self.sid)
        self.host._deleting_sessions.add(self.sid)
        self.assertEqual(self.host._avatar_url_for(actual), '')
        self.host._deleting_sessions.clear()
        with patch.object(self.host.registry, 'get', side_effect=RuntimeError('unavailable')):
            self.assertEqual(self.host._avatar_url_for(actual), '')
        self.host._load_shop_logos.assert_not_called()

    def test_db_fallback_rechecks_identity_after_loading(self):
        actual = self.host.registry.get(self.sid)
        changed = dict(actual, shop_id='another-shop')
        with patch.object(self.host.registry, 'get', side_effect=[actual, changed]):
            self.assertEqual(self.host._avatar_url_for(actual), '')
        self.host._load_shop_logos.assert_called_once()

    def test_db_logo_hidden_when_verified_browser_has_other_account(self):
        self.browser.session['user_id'] = 'previous-operator'
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), '')
        self.host._load_shop_logos.assert_not_called()

    def test_db_logo_hidden_if_browser_account_changes_during_lookup(self):
        def read_logos():
            self.browser.session['user_id'] = 'previous-operator'
            return {'shop-A': 'https://cdn.pddpic.com/db.png'}
        self.host._load_shop_logos.side_effect = read_logos
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), '')
        self.host._load_shop_logos.assert_called_once()

    def test_db_logo_retains_unbound_new_browser_fallback(self):
        self.browser.session.update(identity_verified=False, shop_id='', user_id='')
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)),
                         'https://cdn.pddpic.com/db.png')

    def test_two_verified_accounts_of_same_shop_remain_independent(self):
        other = self.host.registry.create('pinduoduo')
        self.host.registry.bind_verified_identity(other['session_id'],
            {'success': True, 'platform': 'pinduoduo', 'shop_id': 'shop-A', 'user_id': 'user-B'})
        self.host.account_states[other['session_id']] = 'verified'
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), LOGO)
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(other['session_id'])),
                         'https://cdn.pddpic.com/db.png')
        forged = dict(self.host.registry.get(other['session_id']), user_id='user-A')
        self.assertEqual(self.host._avatar_url_for(forged), '')

    def test_real_navigation_still_clears_temporarily_hidden_logo(self):
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.host._pilot_core = lambda: None
        NativeReceptionUI._probe_identity_unverified(self.host, self.sid)
        self.host._invalidate_pilot_navigation = Mock(return_value=False)
        NativeReceptionUI._pilot_location_observed(self.host, self.sid, self.browser,
                                                   'https://mms.pinduoduo.com/login/')
        self.assertNotIn(self.sid, self.host._pdd_page_avatars)
        self.host.account_states[self.sid] = 'verified'
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)),
                         'https://cdn.pddpic.com/db.png')

    def test_late_navigation_event_keeps_current_verified_logo(self):
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.host._invalidate_pilot_navigation = Mock(return_value=False)
        current = self.host._pdd_page_avatars[self.sid]
        NativeReceptionUI._pilot_location_observed(self.host, self.sid, self.browser,
                                                   'https://mms.pinduoduo.com/old-page')
        self.assertIs(self.host._pdd_page_avatars.get(self.sid), current)
        self.host.pdd_avatars.cancel.assert_not_called()

    def test_current_navigation_invalidates_previous_verified_logo(self):
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.host._invalidate_pilot_navigation = Mock(return_value=False)
        self.page.current_url = URL + '?next=1'
        NativeReceptionUI._pilot_location_observed(self.host, self.sid, self.browser, self.page.current_url)
        self.assertNotIn(self.sid, self.host._pdd_page_avatars)
        self.host.pdd_avatars.cancel.assert_called_once()

    def test_navigation_binding_check_does_not_cancel_reentrant_newer_result(self):
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.host._invalidate_pilot_navigation = Mock(return_value=False)
        old = self.host._pdd_page_avatars[self.sid]
        newer = (old[0], 'https://cdn.pddpic.com/new.png')
        def replace(*_):
            self.host._pdd_page_avatars[self.sid] = newer
            return False
        self.host._pdd_avatar_binding_current = replace
        NativeReceptionUI._pilot_location_observed(self.host, self.sid, self.browser,
                                                   'https://mms.pinduoduo.com/old-page')
        self.assertIs(self.host._pdd_page_avatars.get(self.sid), newer)
        self.host.pdd_avatars.cancel.assert_not_called()

    def test_new_page_pending_survives_stale_cached_avatar(self):
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.page.current_url = URL + '?next=1'
        self.probe()
        current_binding = self.host._pdd_avatar_bindings[self.sid]
        self.host._invalidate_pilot_navigation = Mock(return_value=False)
        NativeReceptionUI._pilot_location_observed(self.host, self.sid, self.browser, self.page.current_url)
        self.assertIs(self.host._pdd_avatar_bindings.get(self.sid), current_binding)
        self.host.pdd_avatars.cancel.assert_not_called()
        self.assertNotEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), LOGO)
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.assertEqual(self.host._avatar_url_for(self.host.registry.get(self.sid)), LOGO)

    def test_current_cached_avatar_survives_stale_pending_binding(self):
        self.probe()
        old_binding = self.host._pdd_avatar_bindings[self.sid]
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.page.current_url = URL + '?next=1'
        self.probe()
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        current = self.host._pdd_page_avatars[self.sid]
        self.host._pdd_avatar_bindings[self.sid] = old_binding
        self.host._invalidate_pilot_navigation = Mock(return_value=False)
        NativeReceptionUI._pilot_location_observed(self.host, self.sid, self.browser, self.page.current_url)
        self.assertIs(self.host._pdd_page_avatars.get(self.sid), current)
        self.host.pdd_avatars.cancel.assert_not_called()

    def test_changed_binding_or_invalid_result_never_updates_ui(self):
        cases = (
            lambda: self.host._identity_epochs.__setitem__(self.sid, 8),
            lambda: self.host.account_states.__setitem__(self.sid, 'unverified'),
            lambda: self.host.page_states.__setitem__(self.sid, ('loading', '')),
            lambda: self.host._deleting_sessions.add(self.sid),
            lambda: setattr(self.page, 'current_url', 'https://example.org/'),
            lambda: setattr(self.browser, 'page', Page(self.profile)),
            lambda: setattr(self.profile, 'path', self.profile.path + '-changed'),
        )
        for change in cases:
            with self.subTest(change=change):
                self.host._pdd_avatar_bindings.clear()
                self.host._pdd_page_avatars.clear()
                self.host._deleting_sessions.clear()
                self.host._identity_epochs[self.sid] = 7
                self.host.account_states[self.sid] = 'verified'
                self.host.page_states[self.sid] = ('ready', '')
                self.page.current_url = URL
                self.browser.page = self.page
                self.profile.path = self.host.registry.get(self.sid)['profile_dir']
                self.probe()
                change()
                self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
                self.assertNotIn(self.sid, self.host._pdd_page_avatars)
        self.host._schedule_refresh.assert_not_called()

    def test_bad_identity_epoch_or_url_cannot_replace_logo(self):
        for shop, user, epoch, url in (('other', 'user-A', 7, LOGO), ('shop-A', 'other', 7, LOGO),
                                       ('shop-A', 'user-A', 8, LOGO),
                                       ('shop-A', 'user-A', 7, 'http://127.0.0.1/x')):
            with self.subTest(shop=shop, user=user, epoch=epoch):
                self.probe()
                self.host._on_pdd_avatar_verified(self.sid, shop, user, epoch, url)
                self.assertNotIn(self.sid, self.host._pdd_page_avatars)
        self.host._schedule_refresh.assert_not_called()

    def test_cancel_clears_only_own_session_and_does_not_write(self):
        self.probe()
        self.host._pdd_page_avatars['other'] = ('untouched', 'untouched')
        self.host._cancel_pdd_shop_avatar(self.sid)
        self.host._on_pdd_avatar_verified(self.sid, 'shop-A', 'user-A', 7, LOGO)
        self.assertEqual(self.host._pdd_page_avatars, {'other': ('untouched', 'untouched')})
        self.host.pdd_avatars.cancel.assert_called_once_with(self.sid)
        self.host._schedule_refresh.assert_not_called()

    def test_unverified_never_probes_and_controller_failure_is_isolated(self):
        self.host.account_states[self.sid] = 'unverified'
        self.assertFalse(self.host._probe_pdd_shop_avatar(self.sid, self.browser))
        self.host.pdd_avatars.probe.assert_not_called()
        self.host.account_states[self.sid] = 'verified'
        self.host.pdd_avatars.probe.side_effect = RuntimeError('synthetic')
        self.assertFalse(self.host._probe_pdd_shop_avatar(self.sid, self.browser))
        self.assertEqual(self.host.account_states[self.sid], 'verified')
        self.assertEqual(self.host.page_states[self.sid], ('ready', ''))

    def test_old_official_db_http_upgrades_but_untrusted_stays_hidden(self):
        db = Mock()
        db.get_shops_by_channel.return_value = [
            {'channel_name':'pinduoduo', 'shop_id':'shop-A', 'shop_logo':'http://t16img.yangkeduo.com/x.png?k=v'},
            {'channel_name':'pinduoduo', 'shop_id':'shop-B', 'shop_logo':'http://yangkeduo.com.evil.invalid/x'}]
        module = ModuleType('database.db_manager')
        module.db_manager = db
        host = SimpleNamespace(_shop_logos={}, _shop_logos_loaded=False)
        with patch.dict(sys.modules, {'database.db_manager': module}):
            result = NativeReceptionUI._load_shop_logos(host)
        self.assertEqual(result, {'shop-A':'https://t16img.yangkeduo.com/x.png?k=v'})


class IdentityAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = identity_fixture.IdentityTimeoutTests('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.record['platform'] = 'pinduoduo'
        self.fixture.host._probe_pdd_shop_avatar = Mock()

    def test_only_fresh_verified_identity_triggers_lookup(self):
        self.fixture.probe()
        self.fixture.callbacks[-1]({})
        self.fixture.host._probe_pdd_shop_avatar.assert_called_once_with('a', self.fixture.browser)

    def test_unverified_or_stale_identity_never_triggers_lookup(self):
        with patch('core.reception_dom.normalize_account_identity',
                   return_value={'verified': False, 'shop_id': '', 'user_id': ''}):
            self.fixture.probe()
            self.fixture.callbacks[-1]({})
        self.fixture.host._probe_pdd_shop_avatar.assert_not_called()
        self.fixture.probe()
        self.fixture.host._identity_epochs['a'] += 1
        self.fixture.callbacks[-1]({})
        self.fixture.host._probe_pdd_shop_avatar.assert_not_called()

    def test_douyin_lookup_also_requires_fresh_verified_identity(self):
        self.fixture.record['platform'] = 'douyin'
        self.fixture.host._probe_douyin_shop_avatar = Mock()
        with patch('core.reception_dom.normalize_account_identity',
                   return_value={'verified': False, 'shop_id': '', 'user_id': ''}):
            self.fixture.probe()
            self.fixture.callbacks[-1]({})
        self.fixture.host._probe_douyin_shop_avatar.assert_not_called()

    def test_failed_identity_cancels_only_pending_avatar_and_preserves_grace(self):
        for platform, bindings_name, cancel_name in (
            ('pinduoduo', '_pdd_avatar_bindings', '_cancel_pdd_shop_avatar'),
            ('douyin', '_douyin_avatar_bindings', '_cancel_douyin_shop_avatar'),
        ):
            with self.subTest(platform=platform):
                self.fixture.record['platform'] = platform
                self.fixture.host._identity_fail_streak.clear()
                bindings = {'a': object(), 'other': object()}
                setattr(self.fixture.host, bindings_name, bindings)
                cancel = Mock(side_effect=RuntimeError('synthetic cancellation error'))
                setattr(self.fixture.host, cancel_name, cancel)
                with patch('core.reception_dom.normalize_account_identity',
                           return_value={'verified': False, 'shop_id': '', 'user_id': ''}):
                    self.fixture.probe()
                    self.fixture.callbacks[-1]({})
                self.assertNotIn('a', bindings)
                self.assertIn('other', bindings)
                cancel.assert_called_once()
                self.assertEqual(self.fixture.host.account_states['a'], 'verified')

    def test_identity_timeout_cancels_pending_avatar_before_grace(self):
        bindings = {'a': object()}
        self.fixture.host._pdd_avatar_bindings = bindings
        self.fixture.host._cancel_pdd_shop_avatar = Mock()
        self.fixture.probe()
        self.fixture.now += 8
        self.fixture.expirations[-1]()
        self.assertNotIn('a', bindings)
        self.fixture.host._cancel_pdd_shop_avatar.assert_called_once_with(
            'a', clear_cached=False, transient=True)
        self.assertEqual(self.fixture.host.account_states['a'], 'verified')


if __name__ == '__main__': unittest.main()
