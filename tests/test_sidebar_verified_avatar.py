"""Sidebars reuse the manager's store-bound avatar loader."""
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication

from tests.test_manager_avatar_bound import ManagerAvatarBound
from ui.native_reception import NativeReceptionUI


class SidebarVerifiedAvatarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.fixture = ManagerAvatarBound('test_same_url_independent_and_fair')
        self.fixture.setUp()
        self.host = self.fixture.h
        self.host._avatar_dirty_sids = set()
        self.host._avatar_dirty_keys = set()
        self.host._schedule_refresh = Mock()

    def image_for(self, sid):
        return NativeReceptionUI._avatar_pixmap_for(
            self.host, self.fixture.url, pdd=True, session=self.fixture.rows[sid])

    def test_same_url_is_scoped_to_each_verified_store(self):
        with patch('threading.Thread'):
            self.assertIsNone(self.image_for('a'))
            self.assertIsNone(self.image_for('b'))
        a = self.host._manager_avatar_pending['a'][0]
        b = self.host._manager_avatar_pending['b'][0]
        self.fixture.finish('a', a, 'red')
        self.fixture.finish('b', b, 'blue')
        self.assertEqual(self.image_for('a').toImage().pixelColor(0, 0), QColor('red'))
        self.assertEqual(self.image_for('b').toImage().pixelColor(0, 0), QColor('blue'))

    def test_douyin_same_url_keeps_verified_stores_separate(self):
        for sid in ('a', 'b'):
            self.fixture.rows[sid]['platform'] = 'douyin'
        def image_for_douyin(sid):
            return NativeReceptionUI._avatar_pixmap_for(
                self.host, self.fixture.url, douyin=True, session=self.fixture.rows[sid])
        with patch('threading.Thread'):
            self.assertIsNone(image_for_douyin('a'))
            self.assertIsNone(image_for_douyin('b'))
        a = self.host._manager_avatar_pending['a'][0]
        b = self.host._manager_avatar_pending['b'][0]
        self.fixture.finish('a', a, 'red')
        self.fixture.finish('b', b, 'blue')
        self.assertEqual(image_for_douyin('a').toImage().pixelColor(0, 0), QColor('red'))
        self.assertEqual(image_for_douyin('b').toImage().pixelColor(0, 0), QColor('blue'))

    def test_rebinding_discards_late_image_and_wakes_waiting_store(self):
        with patch('threading.Thread'):
            self.assertIsNone(self.image_for('a'))
            self.assertIsNone(self.image_for('b'))
            self.assertIsNone(self.image_for('c'))
        self.assertNotIn('c', self.host._manager_avatar_pending)
        token = self.host._manager_avatar_pending['a'][0]
        self.host._invalidate_manager_avatar('a')
        self.fixture.finish('a', token, 'red')
        self.assertNotIn('a', self.host._manager_avatar_cache)
        self.assertIn('c', self.host._avatar_dirty_sids)
        with patch('threading.Thread') as thread:
            self.assertIsNone(self.image_for('c'))
            thread.return_value.start.assert_called_once()

    def test_invalidating_displayed_avatar_refreshes_its_sidebar_row(self):
        with patch('threading.Thread'):
            self.assertIsNone(self.image_for('a'))
        token = self.host._manager_avatar_pending['a'][0]
        self.fixture.finish('a', token, 'red')
        self.assertIsNotNone(self.image_for('a'))
        self.host._avatar_dirty_sids.clear()
        self.host._invalidate_manager_avatar('a')
        self.assertIn('a', self.host._avatar_dirty_sids)
        self.assertNotIn('a', self.host._manager_avatar_cache)

    def test_stale_requested_url_does_not_paint_a_different_cached_image(self):
        with patch('threading.Thread'):
            self.assertIsNone(self.image_for('a'))
        token = self.host._manager_avatar_pending['a'][0]
        self.fixture.finish('a', token, 'red')
        self.host._avatar_dirty_sids.clear()
        result = NativeReceptionUI._avatar_pixmap_for(
            self.host, 'https://fake.invalid/old.png', pdd=True,
            session=self.fixture.rows['a'])
        self.assertIsNone(result)
        self.assertIn('a', self.host._avatar_dirty_sids)

    def test_wrong_platform_does_not_request_avatar(self):
        with patch.object(self.host, '_manager_avatar_for') as load:
            self.assertIsNone(NativeReceptionUI._avatar_pixmap_for(
                self.host, self.fixture.url, douyin=True, session=self.fixture.rows['a']))
            load.assert_not_called()

    def test_rebinding_during_final_check_does_not_paint_old_image(self):
        with patch('threading.Thread'):
            self.assertIsNone(self.image_for('a'))
        token = self.host._manager_avatar_pending['a'][0]
        self.fixture.finish('a', token, 'red')
        load = self.host._manager_avatar_for
        check = self.host._avatar_refresh_context_current
        def load_then_rebind(session):
            result = load(session)
            def invalidate_during_check(context):
                self.host._invalidate_manager_avatar('a')
                return check(context)
            self.host._avatar_refresh_context_current = invalidate_during_check
            return result
        self.host._manager_avatar_for = load_then_rebind
        self.assertIsNone(self.image_for('a'))
        self.assertNotIn('a', self.host._manager_avatar_cache)

    def test_failed_download_schedules_one_retry_without_repeating_timers(self):
        class Host:
            _disposed = False
            _manager_avatar_retry = {'a': ('context', 130.0)}
            _avatar_dirty_sids = set()
            _avatar_dirty_keys = set()
            _schedule_refresh = Mock()
            def _manager_avatar_for(self, _session):
                return None
        host = Host()
        with patch('ui.native_reception.time.monotonic', return_value=100.0), \
             patch('ui.native_reception.QTimer.singleShot') as timer:
            for _ in range(2):
                NativeReceptionUI._avatar_pixmap_for(
                    host, 'https://fake.invalid/logo.png', pdd=True,
                    session={'session_id': 'a', 'platform': 'pinduoduo'})
            timer.assert_called_once()
            delay, wake = timer.call_args.args
            self.assertGreaterEqual(delay, 30000)
            wake()
        self.assertIn('a', host._avatar_dirty_sids)

