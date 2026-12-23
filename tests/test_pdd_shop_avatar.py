"""Verified PDD shop identity selects its official stored logo only."""
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QIcon, QImage, QPixmap
from PyQt6.QtWidgets import QApplication, QLabel
from ui.native_reception import NativeReceptionUI, _ShopCard, _verified_avatar_store_key, _rounded_pixmap


def account(shop, logo, platform='pinduoduo'):
    return {'channel_name': platform, 'shop_id': shop, 'shop_logo': logo}


class PddAvatarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.db = Mock()
        module = types.ModuleType('database.db_manager')
        module.db_manager = self.db
        self.modules = patch.dict(sys.modules, {'database.db_manager': module})
        self.modules.start()
        self.addCleanup(self.modules.stop)
        self.host = SimpleNamespace(_shop_logos_loaded=False, _shop_logos={},
            account_states={'s1': 'verified', 's2': 'verified'},
            _avatar_cache={'s1': 'https://other.invalid/buyer.png'},
            _load_avatar_store=Mock(return_value={'s1': 'https://other.invalid/old.png'}))
        self.host._load_shop_logos = lambda: NativeReceptionUI._load_shop_logos(self.host)
        self.host._avatar_url_for = lambda session: NativeReceptionUI._avatar_url_for(self.host, session)
        self.session = {'platform': 'pinduoduo', 'session_id': 's1', 'shop_id': 'shop-a',
                        'user_id': 'user-a', 'identity_verified': True,
                        '_avatar_url': 'https://other.invalid/customer.png'}
        self.host.registry = SimpleNamespace(get=Mock(side_effect=lambda sid:
            dict(self.session, session_id=sid) if sid in ('s1', 's2') else None))

    def test_official_logo_wins_over_cached_or_dom_avatar(self):
        self.db.get_shops_by_channel.return_value = [
            account('shop-a', 'https://a.pddpic.com/official.png'),
            account('shop-a', 'https://a.pddpic.com/other-platform.png', 'douyin')]
        self.assertEqual(self.host._avatar_url_for(self.session), 'https://a.pddpic.com/official.png')
        self.assertEqual(self.host._avatar_url_for({**self.session, 'session_id': 's2'}),
                         'https://a.pddpic.com/official.png')
        self.host._load_avatar_store.assert_not_called()

    def test_duplicate_shop_records_are_ambiguous_even_if_identical_or_empty(self):
        for second in ('https://a.pddpic.com/official.png', ''):
            self.host._shop_logos_loaded = False
            self.db.get_shops_by_channel.return_value = [
                account('shop-a', 'https://a.pddpic.com/official.png'), account('shop-a', second)]
            self.assertEqual(self.host._avatar_url_for(self.session), '')

    def test_disk_logo_requires_matching_current_verified_account(self):
        self.db.get_shops_by_channel.return_value = []
        logo = 'https://a.pddpic.com/shop.png'
        key = _verified_avatar_store_key('pinduoduo', 's1', 'shop-a', 'user-a')
        self.host._load_avatar_store.return_value = {key: logo}
        self.assertEqual(self.host._avatar_url_for(self.session), logo)
        self.assertEqual(self.host._avatar_url_for(dict(self.session, session_id='s2')), '')
        self.host.account_states['s1'] = 'pending'
        self.assertEqual(self.host._avatar_url_for(self.session), '')
        self.host.account_states['s1'] = 'verified'
        self.session['user_id'] = 'user-b'
        self.assertEqual(self.host._avatar_url_for(self.session), '')

    def test_verified_logo_cache_reads_after_writer_is_recreated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'shop_avatars.json'
            writer = SimpleNamespace(_avatar_store=None, _avatar_store_path=lambda: path)
            writer._load_avatar_store = lambda: NativeReceptionUI._load_avatar_store(writer)
            key = _verified_avatar_store_key('pinduoduo', 's1', 'shop-a', 'user-a')
            logo = 'https://a.pddpic.com/shop.png'
            NativeReceptionUI._remember_avatar(writer, key, logo)
            reader = SimpleNamespace(_avatar_store=None, _avatar_store_path=lambda: path)
            self.assertEqual(NativeReceptionUI._load_avatar_store(reader), {key: logo})

    def test_unverified_missing_conflicting_and_invalid_logo_use_fallback(self):
        self.db.get_shops_by_channel.return_value = [
            account('shop-a', 'https://a.pddpic.com/one.png'),
            account('shop-a', 'https://a.pddpic.com/two.png'),
            account('shop-b', 'file:///private.png'),
            account('shop-c', 'http://img.invalid/plain.png'),
            account('shop-d', 'https://user:password@img.invalid/logo.png')]
        self.assertEqual(self.host._avatar_url_for(self.session), '')
        self.assertEqual(self.host._avatar_url_for({**self.session, 'shop_id': 'shop-b'}), '')
        self.assertEqual(self.host._avatar_url_for({**self.session, 'shop_id': 'shop-c'}), '')
        self.assertEqual(self.host._avatar_url_for({**self.session, 'shop_id': 'shop-d'}), '')
        self.assertEqual(self.host._avatar_url_for({**self.session, 'identity_verified': False}), '')

    def test_unverified_shop_does_not_query_database(self):
        self.assertEqual(self.host._avatar_url_for({**self.session, 'identity_verified': False}), '')
        self.assertEqual(self.host._avatar_url_for({**self.session, 'user_id': ''}), '')
        self.db.get_shops_by_channel.assert_not_called()

    def test_login_invalidates_stale_rows_and_retries_failed_official_url(self):
        rows = self.db.get_shops_by_channel
        rows.return_value = [account('shop-a', 'https://a.pddpic.com/old.png')]
        self.assertEqual(self.host._avatar_url_for(self.session), 'https://a.pddpic.com/old.png')
        rows.return_value = [account('shop-a', 'https://a.pddpic.com/new.png')]
        self.host._disposed = False
        self.host._deleting_sessions = set()
        self.host.browsers = {}
        self.host.registry = SimpleNamespace(get=Mock(return_value=self.session))
        self.host._avatar_failed = {'pdd:https://a.pddpic.com/new.png'}
        self.host.current_session_id = ''
        self.host.refresh_sessions = Mock()
        self.host._restore_auto_controls = Mock()
        NativeReceptionUI._shop_login_completed(self.host, 's1', dict(
            self.session, success=True))
        self.assertEqual(self.host._avatar_url_for(self.session), 'https://a.pddpic.com/new.png')
        self.assertNotIn('pdd:https://a.pddpic.com/new.png', self.host._avatar_failed)
        self.host.refresh_sessions.assert_called_once()

    def test_login_with_logo_removed_does_not_reuse_old_or_dom_logo(self):
        self.db.get_shops_by_channel.return_value = [account('shop-a', 'https://a.pddpic.com/old.png')]
        self.assertTrue(self.host._avatar_url_for(self.session))
        self.db.get_shops_by_channel.return_value = []
        self.host._disposed, self.host._deleting_sessions = False, set()
        self.host.browsers = {}
        self.host.registry = SimpleNamespace(get=Mock(return_value=self.session))
        self.host._avatar_failed = set()
        self.host.current_session_id = ''
        self.host.refresh_sessions = Mock()
        self.host._restore_auto_controls = Mock()
        NativeReceptionUI._shop_login_completed(self.host, 's1', dict(
            self.session, success=True))
        self.assertEqual(self.host._avatar_url_for(self.session), '')

    def test_read_error_is_retryable_and_never_uses_other_avatar(self):
        self.db.get_shops_by_channel.side_effect = [RuntimeError('unavailable'),
            [account('shop-a', 'https://a.pddpic.com/official.png')]]
        with patch('ui.native_reception.time.monotonic', return_value=100.0) as clock:
            self.assertEqual(self.host._avatar_url_for(self.session), '')
            self.assertEqual(self.host._avatar_url_for(self.session), '')
            self.db.get_shops_by_channel.assert_called_once()
            clock.return_value = 115.0
            self.assertEqual(self.host._avatar_url_for(self.session), 'https://a.pddpic.com/official.png')

    def test_db_logo_snapshot_refreshes_on_next_lookup_after_expiry(self):
        old, new = 'https://a.pddpic.com/old.png', 'https://a.pddpic.com/new.png'
        rows = self.db.get_shops_by_channel
        rows.return_value = [account('shop-a', old)]
        with patch('ui.native_reception.time.monotonic', return_value=100.0) as clock:
            self.assertEqual(self.host._avatar_url_for(self.session), old)
            rows.return_value = [account('shop-a', new)]
            clock.return_value = 159.9
            self.assertEqual(self.host._avatar_url_for(self.session), old)
            rows.assert_called_once()
            clock.return_value = 160.0
            self.assertEqual(self.host._avatar_url_for(self.session), new)
            self.assertEqual(rows.call_count, 2)
            rows.return_value = []
            clock.return_value = 220.0
            self.assertEqual(self.host._avatar_url_for(self.session), '')
            self.assertEqual(rows.call_count, 3)

    def test_refresh_rejects_ambiguous_rows_and_wrong_identity(self):
        rows = self.db.get_shops_by_channel
        rows.return_value = [account('shop-a', 'https://a.pddpic.com/a.png')]
        with patch('ui.native_reception.time.monotonic', return_value=10.0) as clock:
            self.assertTrue(self.host._avatar_url_for(self.session))
            rows.return_value = [account('shop-a', 'https://a.pddpic.com/a.png'),
                                 account('shop-a', 'https://a.pddpic.com/b.png'),
                                 account('shop-b', 'https://a.pddpic.com/b.png')]
            clock.return_value = 70.0
            self.assertEqual(self.host._avatar_url_for(self.session), '')
            self.host.registry.get.side_effect = [dict(self.session), dict(self.session, user_id='other')]
            clock.return_value = 130.0
            self.assertEqual(self.host._avatar_url_for(self.session), '')

    def test_expired_read_error_discards_old_logo_until_retry(self):
        rows = self.db.get_shops_by_channel
        rows.return_value = [account('shop-a', 'https://a.pddpic.com/old.png')]
        with patch('ui.native_reception.time.monotonic', return_value=100.0) as clock:
            self.assertTrue(self.host._avatar_url_for(self.session))
            rows.side_effect = RuntimeError('unavailable')
            clock.return_value = 160.0
            self.assertEqual(self.host._avatar_url_for(self.session), '')
            self.assertEqual(self.host._avatar_url_for(self.session), '')
            self.assertEqual(rows.call_count, 2)

    def test_old_db_read_cannot_override_new_login_snapshot(self):
        for old_fails in (False, True):
            with self.subTest(old_fails=old_fails):
                self.host._shop_logos_loaded = False
                self.host._shop_logos = {}
                self.host._disposed, self.host._deleting_sessions = False, set()
                self.host.browsers = {}
                self.host.registry = SimpleNamespace(get=Mock(return_value=self.session))
                self.host._avatar_failed = set()
                self.host.current_session_id = ''
                self.host.refresh_sessions = Mock()
                self.host._restore_auto_controls = Mock()
                rows = self.db.get_shops_by_channel
                rows.reset_mock()
                def read(_channel):
                    if rows.call_count == 1:
                        NativeReceptionUI._shop_login_completed(self.host, 's1', dict(self.session, success=True))
                        if old_fails:
                            raise RuntimeError('old read failed')
                        return [account('shop-a', 'https://a.pddpic.com/old.png')]
                    return [account('shop-a', 'https://a.pddpic.com/new.png')]
                rows.side_effect = read
                with patch('ui.native_reception.time.monotonic', return_value=100.0):
                    self.assertEqual(self.host._avatar_url_for(self.session), 'https://a.pddpic.com/new.png')
                    self.assertEqual(self.host._avatar_url_for(self.session), 'https://a.pddpic.com/new.png')
                self.assertEqual(rows.call_count, 2)

    def test_slow_db_read_is_single_flight_and_ttl_starts_after_return(self):
        rows = self.db.get_shops_by_channel
        observed = []
        with patch('ui.native_reception.time.monotonic', return_value=100.0) as clock:
            def slow(_channel):
                if rows.call_count == 1:
                    clock.return_value = 130.0
                    observed.append((self.host._avatar_url_for(self.session), rows.call_count))
                    clock.return_value = 200.0
                return [account('shop-a', 'https://a.pddpic.com/a.png')]
            rows.side_effect = slow
            self.assertEqual(self.host._avatar_url_for(self.session), 'https://a.pddpic.com/a.png')
            self.assertEqual(observed, [('', 1)])
            clock.return_value = 259.0
            self.assertEqual(self.host._avatar_url_for(self.session), 'https://a.pddpic.com/a.png')
            self.assertEqual(rows.call_count, 1)
            clock.return_value = 260.0
            self.assertEqual(self.host._avatar_url_for(self.session), 'https://a.pddpic.com/a.png')
            self.assertEqual(rows.call_count, 2)

    def test_slow_failed_read_retries_only_after_failure_interval(self):
        rows = self.db.get_shops_by_channel
        with patch('ui.native_reception.time.monotonic', return_value=100.0) as clock:
            def fail(_channel):
                clock.return_value = 200.0
                raise RuntimeError('unavailable')
            rows.side_effect = fail
            self.assertEqual(self.host._avatar_url_for(self.session), '')
            clock.return_value = 214.0
            self.assertEqual(self.host._avatar_url_for(self.session), '')
            self.assertEqual(rows.call_count, 1)
            clock.return_value = 215.0
            rows.side_effect = None
            rows.return_value = [account('shop-a', 'https://a.pddpic.com/a.png')]
            self.assertEqual(self.host._avatar_url_for(self.session), 'https://a.pddpic.com/a.png')
            self.assertEqual(rows.call_count, 2)

    def test_non_square_and_high_dpi_images_crop_about_centre(self):
        for width, height, ratio in ((120, 40, 1), (40, 120, 1), (120, 40, 2)):
            with self.subTest(width=width, height=height, ratio=ratio):
                image = QImage(width, height, QImage.Format.Format_ARGB32)
                image.fill(QColor('red'))
                for y in range(height):
                    for x in range(width):
                        if ((width > height and width // 3 <= x < 2 * width // 3)
                                or (height > width and height // 3 <= y < 2 * height // 3)):
                            image.setPixelColor(x, y, QColor('lime'))
                source = QPixmap.fromImage(image)
                source.setDevicePixelRatio(ratio)
                result = _rounded_pixmap(source, 44)
                self.assertEqual((result.width(), result.height()), (44, 44))
                self.assertEqual(result.devicePixelRatio(), 1.0)
                self.assertGreater(result.toImage().pixelColor(22, 22).green(), 240)
                self.assertEqual(result.toImage().pixelColor(0, 0).alpha(), 0)

    def test_square_image_is_preserved_and_null_is_rejected(self):
        source = QPixmap(32, 32)
        source.fill(QColor('blue'))
        result = _rounded_pixmap(source, 44)
        self.assertGreater(result.toImage().pixelColor(22, 22).blue(), 240)
        self.assertIsNone(_rounded_pixmap(QPixmap(), 44))

    def test_card_avatar_accessible_name_distinguishes_supplied_image_and_placeholder(self):
        supplied = QPixmap(24, 24)
        supplied.fill(QColor('blue'))
        for pixmap, name in ((supplied, '店铺头像'), (QPixmap(), '店铺头像占位'),
                             (None, '店铺头像占位')):
            with self.subTest(name=name, pixmap=pixmap):
                card = _ShopCard(QIcon(), '测试店铺', True, '', False, avatar_pixmap=pixmap)
                try:
                    label = card.findChild(QLabel, 'shop-card-avatar')
                    self.assertIsNotNone(label)
                    self.assertEqual(label.accessibleName(), name)
                    self.assertEqual((label.width(), label.height()), (44, 44))
                    self.assertFalse(label.pixmap().isNull())
                finally:
                    card.close()

    def test_pdd_redirects_are_denied_without_following_them(self):
        import urllib.error
        self.host.avatar_loaded = SimpleNamespace(emit=Mock())
        for destination in ('https://a.pddpic.com/next.png', 'https://evil.invalid/next.png'):
            with self.subTest(destination=destination):
                def build(handler):
                    opener = Mock()
                    def open_request(request, timeout):
                        self.assertEqual(timeout, 6)
                        self.assertIsNone(handler.redirect_request(request, None, 302, 'redirect', {}, destination))
                        raise urllib.error.HTTPError(request.full_url, 302, 'redirect', {}, None)
                    opener.open.side_effect = open_request
                    return opener
                with patch('urllib.request.build_opener', side_effect=build) as factory, \
                     patch('urllib.request.urlopen') as urlopen:
                    NativeReceptionUI._fetch_avatar(self.host, 'https://a.pddpic.com/logo.png', True)
                factory.assert_called_once()
                urlopen.assert_not_called()
        self.assertEqual(self.host.avatar_loaded.emit.call_count, 2)

    def test_pdd_invalid_url_never_opens_network(self):
        self.host.avatar_loaded = SimpleNamespace(emit=Mock())
        for url in ('https://pddpic.com.evil.invalid/logo', 'http://a.pddpic.com/logo',
                    'https://user@pddpic.com/logo', 'https://127.0.0.1/logo'):
            with patch('urllib.request.build_opener') as factory, patch('urllib.request.urlopen') as urlopen:
                NativeReceptionUI._fetch_avatar(self.host, url, True)
            factory.assert_not_called()
            urlopen.assert_not_called()

    def test_non_pdd_download_retains_existing_urlopen_path(self):
        self.host.avatar_loaded = SimpleNamespace(emit=Mock())
        response = Mock()
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        response.read.return_value = b''
        with patch('urllib.request.urlopen', return_value=response) as urlopen, \
             patch('urllib.request.build_opener') as factory:
            NativeReceptionUI._fetch_avatar(self.host, 'https://douyin.example/logo.png', False)
        urlopen.assert_called_once()
        factory.assert_not_called()

    def test_dom_avatars_are_ignored_for_pdd_and_deleted_sessions(self):
        self.host._disposed = False
        self.host.registry = SimpleNamespace(get=Mock(side_effect=[self.session, None,
            {'platform': 'douyin'}]))
        self.host._remember_avatar = Mock()
        self.host.refresh_sessions = Mock()
        NativeReceptionUI._on_avatar_ready(self.host, 's1', 'https://a.pddpic.com/dom.png')
        NativeReceptionUI._on_avatar_ready(self.host, 'deleted', 'https://a.pddpic.com/dom.png')
        self.host._remember_avatar.assert_not_called()
        NativeReceptionUI._on_avatar_ready(self.host, 'dy', 'https://douyin.example/logo.png')
        self.host._remember_avatar.assert_called_once_with('dy', 'https://douyin.example/logo.png')

    def test_dom_avatar_slot_ignores_unreadable_or_invalid_registry(self):
        self.host._disposed = False
        self.host.registry = SimpleNamespace(get=Mock(side_effect=[RuntimeError('unavailable'), 'invalid']))
        self.host._remember_avatar = Mock()
        self.host.refresh_sessions = Mock()
        NativeReceptionUI._on_avatar_ready(self.host, 's1', 'https://a.pddpic.com/dom.png')
        NativeReceptionUI._on_avatar_ready(self.host, 's1', 'https://a.pddpic.com/dom.png')
        self.host._remember_avatar.assert_not_called()
        self.host.refresh_sessions.assert_not_called()

    def test_stale_login_completion_cannot_clear_avatar_cache(self):
        self.host._disposed, self.host._deleting_sessions = False, set()
        self.host.browsers = {}
        self.host.registry = SimpleNamespace(get=Mock(return_value=self.session))
        self.host._shop_logos_loaded = True
        self.host._shop_logos = {'shop-a': 'https://a.pddpic.com/original.png'}
        self.host._avatar_failed = {'pdd:https://a.pddpic.com/original.png'}
        self.host.current_session_id = ''
        self.host.refresh_sessions = Mock()
        self.host._restore_auto_controls = Mock()
        NativeReceptionUI._shop_login_completed(self.host, 's1', dict(self.session, success=True, user_id='other'))
        self.assertTrue(self.host._shop_logos_loaded)
        self.assertEqual(self.host._shop_logos['shop-a'], 'https://a.pddpic.com/original.png')
        self.assertIn('pdd:https://a.pddpic.com/original.png', self.host._avatar_failed)

    def test_login_completion_status_requires_matching_verified_identity(self):
        self.host._disposed, self.host._deleting_sessions = False, set()
        self.host.browsers = {}
        self.host.registry = SimpleNamespace(get=Mock(return_value=self.session))
        self.host._avatar_failed = set()
        self.host.current_session_id = 's1'
        self.host.status = SimpleNamespace(setText=Mock())
        self.host.refresh_sessions = Mock()
        self.host._restore_auto_controls = Mock()
        good = dict(self.session, success=True)
        for result in (None, dict(good, success=False), dict(good, identity_verified=False), dict(good, platform='douyin'),
                       dict(good, session_id='other'), dict(good, shop_id='other'),
                       dict(good, user_id='other')):
            with self.subTest(result=result):
                NativeReceptionUI._shop_login_completed(self.host, 's1', result)
                text = self.host.status.setText.call_args.args[0]
                self.assertIn('待确认', text)
                self.assertNotIn('已核验', text)
        NativeReceptionUI._shop_login_completed(self.host, 's1', good)
        self.assertIn('账号已核验', self.host.status.setText.call_args.args[0])

    def test_login_completion_rechecks_identity_after_avatar_lookup(self):
        self.host._disposed, self.host._deleting_sessions = False, set()
        self.host.browsers = {}
        self.host.registry = SimpleNamespace(get=Mock(return_value=self.session))
        self.host._avatar_failed = set()
        self.host.current_session_id = 's1'
        self.host.status = SimpleNamespace(setText=Mock())
        self.host.refresh_sessions = Mock()
        self.host._restore_auto_controls = Mock()
        def change(_session):
            self.host.account_states['s1'] = 'unverified'
            return ''
        with patch.object(self.host, '_avatar_url_for', side_effect=change):
            NativeReceptionUI._shop_login_completed(self.host, 's1', dict(self.session, success=True))
        self.assertIn('待确认', self.host.status.setText.call_args.args[0])
        self.assertNotIn('已核验', self.host.status.setText.call_args.args[0])

    def test_login_completion_rechecks_registry_binding_after_lookup(self):
        self.host._disposed, self.host._deleting_sessions = False, set()
        self.host.browsers = {}
        self.host.registry = SimpleNamespace(get=Mock(side_effect=[self.session, dict(self.session, user_id='new-user')]))
        self.host._avatar_failed = set()
        self.host.current_session_id = 's1'
        self.host.status = SimpleNamespace(setText=Mock())
        self.host.refresh_sessions = Mock()
        self.host._restore_auto_controls = Mock()
        with patch.object(self.host, '_avatar_url_for', return_value=''):
            NativeReceptionUI._shop_login_completed(self.host, 's1', dict(self.session, success=True))
        self.assertIn('待确认', self.host.status.setText.call_args.args[0])


if __name__ == '__main__':
    unittest.main()
