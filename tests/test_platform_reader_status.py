import builtins
import os
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtWidgets import QApplication, QLabel
import ui.native_reception as reception
import ui.reception_store_source as source


class PlatformReaderStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.previous = reception._AUTO_REPLY_PLATFORMS
        reception._AUTO_REPLY_PLATFORMS = None

    def tearDown(self):
        reception._AUTO_REPLY_PLATFORMS = self.previous

    def test_failed_import_is_unknown_not_cached_and_can_recover(self):
        original = builtins.__import__

        def failing(name, *args, **kwargs):
            if name == 'ui.reception_store_source':
                raise ImportError('synthetic failure')
            return original(name, *args, **kwargs)

        with patch('builtins.__import__', side_effect=failing):
            self.assertIsNone(reception._auto_reply_platform_support('douyin'))
            self.assertIsNone(reception._AUTO_REPLY_PLATFORMS)
        with patch.object(source, '_READER_FILES', {'douyin': Path('reader.js')}):
            self.assertIs(reception._auto_reply_platform_support('douyin'), True)
            self.assertIs(reception._auto_reply_platform_support('pinduoduo'), False)

    def test_malformed_mapping_stays_unknown_and_retries(self):
        for mapping in (None, {'': Path('reader.js')}, {'douyin': None},
                        {'douyin': ''}, {'douyin': '.'}, {'douyin': 'bad\0name'}):
            with self.subTest(mapping=mapping), patch.object(source, '_READER_FILES', mapping):
                self.assertIsNone(reception._auto_reply_platform_support('douyin'))
                self.assertIsNone(reception._AUTO_REPLY_PLATFORMS)
        with patch.object(source, '_READER_FILES', {'douyin': Path('reader.js')}):
            self.assertIs(reception._auto_reply_platform_support('douyin'), True)

    def test_platform_card_displays_reader_configuration_not_readiness(self):
        for value, expected in ((None, '接入待核验'), (False, '路径未配置'), (True, '已配置接入路径')):
            with self.subTest(value=value), patch.object(reception, '_auto_reply_platform_support', return_value=value):
                card = reception._PlatformCard('douyin', {'name': '抖音'})
                try:
                    badge = card.findChild(QLabel, 'platformPickBadge' if value is True else 'platformPickBadgeMuted')
                    self.assertEqual(badge.text(), expected)
                    self.assertEqual(badge.accessibleName(), expected)
                    self.assertNotIn('可自动接待', badge.text())
                    if value is True:
                        self.assertIn('不代表', badge.toolTip())
                finally:
                    card.close()
                    card.deleteLater()


if __name__ == '__main__':
    unittest.main()
