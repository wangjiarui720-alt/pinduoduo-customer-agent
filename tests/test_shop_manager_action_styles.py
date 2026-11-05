"""Offline rendering checks for store-manager primary and delete actions."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class ShopManagerActionStylesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.temp.name) / 'sessions.json')
        self.session = self.registry.create('douyin', 'Synthetic store')
        self.host = FakeNativeHost(self.registry)
        self.host.delete_session = Mock()
        self.before = self.registry.path.read_bytes()
        self.ui = ReceptionShopManagerUI(self.host)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    @staticmethod
    def color(button, x):
        image = button.grab().toImage()
        return image.pixelColor(x, image.height() // 2)

    def test_primary_actions_and_delete_disabled_enabled_are_visible_at_both_widths(self):
        for width in (480, 1350):
            with self.subTest(width=width):
                self.ui.resize(width, 650)
                self.ui.show()
                QTest.qWait(200)
                self.assertTrue(self.ui.refresh_button.isEnabled())
                self.assertTrue(self.ui.add_button.isEnabled())
                for button in (self.ui.refresh_button, self.ui.add_button):
                    color = self.color(button, 8)
                    self.assertGreater(color.blue(), color.red() + 90)
                    self.assertGreater(color.blue(), color.green() + 50)
                self.ui.table.item(0, 0).setCheckState(Qt.CheckState.Unchecked)
                self.assertFalse(self.ui.delete_button.isEnabled())
                disabled = self.color(self.ui.delete_button, 8)
                self.assertLess(abs(disabled.red() - disabled.green()), 10)
                self.ui.table.item(0, 0).setCheckState(Qt.CheckState.Checked)
                self.assertTrue(self.ui.delete_button.isEnabled())
                border = self.color(self.ui.delete_button, 0)
                self.assertGreater(border.red(), border.green() + 100)
                self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole),
                                 self.session['session_id'])
                self.assertEqual(self.registry.path.read_bytes(), self.before)
                self.host.delete_session.assert_not_called()


if __name__ == '__main__':
    unittest.main()
