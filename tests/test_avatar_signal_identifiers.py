"""Avatar identity signals must retain platform identifiers losslessly."""
import unittest

from PyQt6.QtCore import QObject
from PyQt6.QtWidgets import QApplication

from ui.douyin_shop_avatar import DouyinShopAvatarController
from ui.pdd_shop_avatar import PddShopAvatarController


class AvatarSignalIdentifierTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_shop_and_operator_identifiers_survive_qt_signal(self):
        owner = QObject()
        expected = ('synthetic-session', '123456789123456789',
                    '987654321987654321', 1, 'https://example.invalid/avatar')
        for controller_type in (PddShopAvatarController, DouyinShopAvatarController):
            with self.subTest(controller=controller_type.__name__):
                controller = controller_type(owner)
                received = []
                controller.completed.connect(lambda *values: received.append(values))
                controller.completed.emit(*expected)
                self.assertEqual(received, [expected])

