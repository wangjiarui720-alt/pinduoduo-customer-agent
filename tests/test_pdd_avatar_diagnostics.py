"""Avatar diagnostics contain fixed outcomes only, never page/account data."""
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtGui import QImage, QColor
from PyQt6.QtWidgets import QApplication
from tests import test_pdd_shop_avatar_controller as fixture
from ui.native_reception import NativeReceptionUI
from ui.pdd_shop_avatar import pdd_avatar_diagnostic


class PddAvatarDiagnosticsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.f = fixture.PddAvatarControllerTests('test_verified_result_only_once')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)

    def test_fixed_outcomes_never_log_inputs(self):
        secret = 'SYNTHETIC_SECRET_ACCOUNT_URL'
        with patch('ui.pdd_shop_avatar._avatar_logger') as logger:
            self.f.begin_read()
            self.f.page.reply('BLOCKED', secret, response=secret)
            pdd_avatar_diagnostic(secret)
            pdd_avatar_diagnostic({'reason': secret})
            self.assertEqual([call.args for call in logger.info.call_args_list], [
                ('PDD_AVATAR {}', 'lookup_started'), ('PDD_AVATAR {}', 'protocol_rejected')])
            self.assertNotIn(secret, str(logger.info.call_args_list))
            self.assertNotIn(self.f.sid, str(logger.info.call_args_list))
            self.assertNotIn(fixture.LOGO, str(logger.info.call_args_list))

    def test_verified_empty_failed_timeout_and_identity_are_distinct(self):
        with patch('ui.pdd_shop_avatar._avatar_logger') as logger:
            self.f.begin_read()
            self.f.send_ready()
            self.f.host._identity_epochs[self.f.sid] += 1
            self.f.begin_read()
            self.f.page.reply('BLOCKED', 'EMPTY')
            self.f.host._identity_epochs[self.f.sid] += 1
            self.f.begin_read()
            self.f.page.reply('BLOCKED', 'REQUEST')
            self.f.host._identity_epochs[self.f.sid] += 1
            self.f.begin_read()
            self.f.page.reply('BLOCKED', 'TIMEOUT')
            self.f.host._identity_epochs[self.f.sid] += 1
            self.f.begin_read()
            self.f.now[0] += 2
            self.f.send_ready()
            self.f.host._identity_epochs[self.f.sid] += 1
            self.f.begin_read()
            self.f.send_ready(shop_id='different')
            events = [call.args[1] for call in logger.info.call_args_list]
            for event in ('lookup_started', 'lookup_verified', 'logo_empty', 'request_failed',
                          'page_request_timeout', 'host_lookup_timeout', 'identity_rejected'):
                self.assertIn(event, events)
            text = str(logger.info.call_args_list)
            for secret in (fixture.LOGO, self.f.sid, 'shop-A', 'operator-A', 'different'):
                self.assertNotIn(secret, text)

    def test_diagnostics_failure_cannot_raise(self):
        with patch('ui.pdd_shop_avatar._avatar_logger') as logger:
            logger.info.side_effect = RuntimeError('private exception text')
            pdd_avatar_diagnostic('lookup_started')

    def test_fetch_and_decoding_report_only_fixed_events(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'temporary-image.png'
            host = SimpleNamespace(_disposed=False, _avatar_fetching=set(), _avatar_failed=set(),
                _avatar_pixmaps={}, _avatar_disk_path=lambda _key: path, _schedule_refresh=Mock(),
                avatar_loaded=SimpleNamespace(emit=Mock()))
            with patch('ui.pdd_shop_avatar._avatar_logger') as logger, \
                 patch('urllib.request.build_opener', side_effect=RuntimeError('private exception text')):
                NativeReceptionUI._fetch_avatar(host, fixture.LOGO, True)
                NativeReceptionUI._on_avatar_loaded(host, 'pdd:' + fixture.LOGO)
                image = QImage(8, 8, QImage.Format.Format_ARGB32)
                image.fill(QColor('red'))
                self.assertTrue(image.save(str(path)))
                NativeReceptionUI._on_avatar_loaded(host, 'pdd:' + fixture.LOGO)
                events = [call.args[1] for call in logger.info.call_args_list]
                self.assertEqual(events, ['image_fetch_failed', 'image_decode_failed', 'image_decoded'])
                text = str(logger.info.call_args_list)
                for secret in (fixture.LOGO, str(path), 'private exception text'):
                    self.assertNotIn(secret, text)


if __name__ == '__main__': unittest.main()
