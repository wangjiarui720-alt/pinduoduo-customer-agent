"""PDD logo image retry remains bounded and tied to a verified card."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import QApplication, QWidget
from ui.native_reception import NativeReceptionUI

URL = 'https://img.pddpic.com/synthetic.png'
KEY = 'pdd:' + URL


class AvatarImageRetryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.host = QWidget()
        self.addCleanup(self.host.deleteLater)
        self.host._disposed = False
        self.host._avatar_failed = set()
        self.host._avatar_fetching = set()
        self.host._avatar_pixmaps = {}
        self.host._pdd_avatar_retries = {}
        self.host._avatar_disk_path = lambda key: Path(self.tmp.name) / 'image.png'
        self.host._avatar_url_for = Mock(return_value=URL)
        self.host._fetch_avatar = Mock()
        self.host._schedule_refresh = Mock()
        self.session = {'session_id': 'synthetic'}
        self.now = 100.0
        self.timer_callbacks = []
        self.clock = patch('ui.native_reception.time.monotonic', side_effect=lambda: self.now)
        self.timer = patch('ui.native_reception.QTimer.singleShot',
                           side_effect=lambda ms, callback: self.timer_callbacks.append((ms, callback)))
        self.thread = patch('threading.Thread')
        self.clock.start(); self.timer.start(); self.threads = self.thread.start()
        self.addCleanup(self.clock.stop); self.addCleanup(self.timer.stop); self.addCleanup(self.thread.stop)

    def render(self, session=None):
        return NativeReceptionUI._avatar_pixmap_for(self.host, URL, pdd=True,
                                                     session=self.session if session is None else session)

    def fail(self):
        NativeReceptionUI._on_avatar_loaded(self.host, KEY)

    def test_repeated_failures_back_off_and_retry_with_current_binding(self):
        self.render()
        self.assertEqual(self.threads.call_count, 1)
        self.fail()
        self.assertEqual(self.timer_callbacks[0][0], 30_000)
        self.host._schedule_refresh.reset_mock()
        for _ in range(3): self.render()
        self.assertEqual(self.threads.call_count, 1)
        self.now += 30
        self.timer_callbacks[0][1]()
        self.host._schedule_refresh.assert_called_once()
        self.render()
        self.assertEqual(self.threads.call_count, 2)
        self.fail()
        self.assertEqual(self.timer_callbacks[1][0], 120_000)
        self.now += 60
        for _ in range(3): self.render()
        self.assertEqual(self.threads.call_count, 2)
        self.now += 60
        self.timer_callbacks[1][1]()
        self.render()
        self.assertEqual(self.threads.call_count, 3)

    def test_unverified_deleted_or_switched_store_never_retries(self):
        self.session.update(platform='pinduoduo', identity_verified=True,
                            shop_id='synthetic-shop', user_id='synthetic-user')
        self.host.account_states = {'synthetic': 'verified'}
        self.host.registry = Mock()
        self.host.registry.get.return_value = self.session.copy()
        self.host._load_shop_logos = Mock(return_value={'synthetic-shop': URL})
        self.host._avatar_url_for = lambda session: NativeReceptionUI._avatar_url_for(self.host, session)
        self.render(); self.fail(); self.now += 30
        self.host.account_states['synthetic'] = 'unverified'
        self.render()
        self.host.account_states['synthetic'] = 'verified'
        self.host._deleting_sessions = {'synthetic'}
        self.render()
        self.host._deleting_sessions = set()
        self.host.registry.get.return_value = dict(self.session, shop_id='other-shop')
        self.render()
        self.assertEqual(self.threads.call_count, 1)
        self.host.registry.get.return_value = self.session.copy()
        self.render()
        self.assertEqual(self.threads.call_count, 2)

    def test_old_timer_cannot_override_later_failure_and_delay_is_capped(self):
        self.render(); self.fail()
        old = self.timer_callbacks[0][1]
        for delay in (30, 120, 600, 1800):
            self.now += delay
            self.render()
            self.fail()
        self.assertEqual(self.timer_callbacks[-1][0], 1_800_000)
        self.host._schedule_refresh.reset_mock()
        old()
        self.host._schedule_refresh.assert_not_called()

    def test_successful_decode_resets_retry_budget(self):
        self.render(); self.fail(); self.now += 30; self.render()
        pixmap = QPixmap(16, 16); pixmap.fill(QColor('blue'))
        self.assertTrue(pixmap.save(str(self.host._avatar_disk_path(KEY)), 'PNG'))
        NativeReceptionUI._on_avatar_loaded(self.host, KEY)
        self.assertNotIn(KEY, self.host._pdd_avatar_retries)
        self.assertFalse(self.host._avatar_pixmaps[KEY].isNull())

    def test_corrupt_download_is_preserved_until_delayed_retry(self):
        self.render()
        image = self.host._avatar_disk_path(KEY)
        image.write_bytes(b'not an image')
        self.fail()
        self.now += 30
        self.render()
        self.assertEqual(image.read_bytes(), b'not an image')
        self.assertEqual(self.threads.call_count, 2)

    def test_early_timer_is_rescheduled_until_full_delay(self):
        self.render(); self.fail(); self.host._schedule_refresh.reset_mock()
        self.now += 29.5
        self.timer_callbacks[0][1]()
        self.assertEqual(len(self.timer_callbacks), 2)
        self.host._schedule_refresh.assert_not_called()
        self.now += .5
        self.timer_callbacks[1][1]()
        self.host._schedule_refresh.assert_called_once()
        self.render()
        self.assertEqual(self.threads.call_count, 2)

    def test_worker_start_failure_does_not_leave_download_stuck(self):
        self.threads.return_value.start.side_effect = RuntimeError('no worker')
        self.render()
        self.assertNotIn(KEY, self.host._avatar_fetching)
        self.assertIn(KEY, self.host._avatar_failed)
        self.assertEqual(self.timer_callbacks[0][0], 30_000)
        self.now += 30
        self.render()
        self.assertEqual(self.threads.call_count, 2)
        self.assertNotIn(KEY, self.host._avatar_fetching)
        self.assertEqual(self.timer_callbacks[1][0], 120_000)

    def test_timer_does_not_keep_disposed_widget_running(self):
        self.render(); self.fail(); self.host._disposed = True
        self.timer_callbacks[0][1]()
        self.host._schedule_refresh.assert_called_once()  # only failure's refresh


if __name__ == '__main__': unittest.main()
