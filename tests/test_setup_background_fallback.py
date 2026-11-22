"""The setup finish page remains legible if its artwork is unavailable."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtWidgets import QApplication
from ui.reception_shop_setup import ReceptionShopSetupDialog, _SetupFinishPage


class SetupBackgroundFallbackTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_missing_artwork_still_draws_visible_decorations(self):
        page = _SetupFinishPage()
        page._background = QPixmap()
        page.resize(500, 300)
        page.show()
        self.app.processEvents()
        try:
            image = page.grab().toImage()
            ratio = page.devicePixelRatioF()
            background = image.pixelColor(int(5 * ratio), int(5 * ratio))
            dot = image.pixelColor(int(365 * ratio), int(93 * ratio))
            self.assertNotEqual(background, dot)
        finally:
            page.close()
            page.deleteLater()
            self.app.processEvents()

    def test_finish_artwork_is_painted_in_the_actual_wizard(self):
        wizard = ReceptionShopSetupDialog('虚构店铺', {'reply_style': '简短自然'}, lambda *_: False)
        wizard.resize(960, 680)
        wizard.set_step(5)
        page = wizard.pages.widget(5).widget()
        page._background = QPixmap(100, 100)
        page._background.fill(QColor('#ff0000'))
        wizard.show()
        self.app.processEvents()
        try:
            image = page.grab().toImage()
            color = image.pixelColor(2, 2)
            self.assertGreater(color.red(), color.green() + 80)
        finally:
            wizard.close()
            wizard.deleteLater()
            self.app.processEvents()
