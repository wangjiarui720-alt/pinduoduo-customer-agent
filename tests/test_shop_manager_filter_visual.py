"""Offline checks for the store-manager filter bar and reset interaction."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class ShopManagerFilterVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.tmp.name) / 'sessions.json')
        self.first = self.registry.create('douyin', 'Synthetic Alpha')
        self.registry.create('pinduoduo', 'Synthetic Beta')
        self.host = FakeNativeHost(self.registry)
        self.host.delete_session = Mock()
        self.before = self.registry.path.read_bytes()
        self.ui = ReceptionShopManagerUI(self.host)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def test_filter_colors_and_reset_keep_selection_at_both_widths(self):
        for width in (480, 1350):
            with self.subTest(width=width):
                self.ui.resize(width, 650)
                self.ui.show()
                QTest.qWait(200)
                color = self.ui.filter_card.grab().toImage().pixelColor(8, 10)
                self.assertEqual(color.name(), '#f3f7fc')  # 2026-11-13 统一到 TOKENS.mist
                reset = self.ui.reset_button.grab().toImage().pixelColor(8, self.ui.reset_button.height() // 2)
                search = self.ui.refresh_button.grab().toImage().pixelColor(8, self.ui.refresh_button.height() // 2)
                self.assertEqual(reset.name(), '#e9f2fd')
                self.assertEqual(search.name(), '#4265f5')
                self.ui.table.selectRow(next(i for i in range(self.ui.table.rowCount())
                    if self.ui.table.item(i, 0).data(Qt.ItemDataRole.UserRole) == self.first['session_id']))
                self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('douyin'))
                self.ui.search_edit.setText('Synthetic Alpha')
                self.ui.status_filter.setCurrentIndex(self.ui.status_filter.findData('pending'))
                self.ui.filter_scroll.ensureWidgetVisible(self.ui.reset_button, 0, 0)
                self.app.processEvents()
                rect = self.ui.reset_button.rect().translated(self.ui.reset_button.mapTo(self.ui.filter_scroll.viewport(), QPoint()))
                self.assertTrue(self.ui.filter_scroll.viewport().rect().contains(rect))
                self.ui.reset_button.click()
                self.assertEqual(self.ui.platform_filter.currentData(), '')
                self.assertEqual(self.ui.status_filter.currentData(), '')
                self.assertEqual(self.ui.search_edit.text(), '')
                self.assertEqual(self.ui._selected_sid(), self.first['session_id'])
                self.assertEqual(self.registry.path.read_bytes(), self.before)
                self.host.delete_session.assert_not_called()


if __name__ == '__main__':
    unittest.main()
