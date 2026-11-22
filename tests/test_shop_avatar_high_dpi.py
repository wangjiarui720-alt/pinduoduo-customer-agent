import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

from PyQt6.QtCore import QEvent
from PyQt6.QtGui import QColor, QIcon, QPainter, QPixmap
from PyQt6.QtWidgets import QApplication

from ui.native_reception import _ShopAvatarLabel, _rounded_pixmap, _text_avatar_pixmap


class ShopAvatarDpiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    @staticmethod
    def sample():
        source = QPixmap(200, 200)
        source.fill(QColor("red"))
        painter = QPainter(source)
        painter.fillRect(100, 0, 100, 200, QColor("blue"))
        painter.end()
        source.setDevicePixelRatio(2.0)
        return source

    def test_default_helper_keeps_existing_logical_and_physical_size(self):
        result = _rounded_pixmap(self.sample(), 44)
        self.assertEqual((result.width(), result.height(), result.devicePixelRatioF()), (44, 44, 1.0))

    def test_high_density_keeps_original_pixels_and_rounded_mask(self):
        result = _rounded_pixmap(self.sample(), 44, device_pixel_ratio=1.5)
        self.assertEqual((result.width(), result.height(), result.devicePixelRatioF()), (66, 66, 1.5))
        image = result.toImage()
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        self.assertGreater(image.pixelColor(12, 33).red(), 200)
        self.assertGreater(image.pixelColor(54, 33).blue(), 200)

    def test_text_fallback_uses_physical_resolution(self):
        result = _text_avatar_pixmap("示例店", device_pixel_ratio=1.5)
        self.assertEqual((result.width(), result.height(), result.devicePixelRatioF()), (66, 66, 1.5))
        image = result.toImage()
        self.assertEqual(image.pixelColor(0, 0).alpha(), 0)
        ink = [(x, y) for x in range(66) for y in range(66)
               if image.pixelColor(x, y).alpha() > 200 and image.pixelColor(x, y).red() < 100
               and image.pixelColor(x, y).green() < 160]
        self.assertTrue(ink)
        self.assertGreater(min(x for x, y in ink), 5)
        self.assertLess(max(x for x, y in ink), 60)
        self.assertGreater(min(y for x, y in ink), 5)
        self.assertLess(max(y for x, y in ink), 60)

    def test_fractional_density_preserves_logical_size(self):
        result = _rounded_pixmap(self.sample(), 44, device_pixel_ratio=1.25)
        self.assertEqual((result.width(), result.height(), result.devicePixelRatioF()), (55, 55, 1.25))
        self.assertEqual(result.width() / result.devicePixelRatioF(), 44)

    def test_label_repaints_source_when_screen_density_changes(self):
        label = _ShopAvatarLabel(QIcon(), "示例店", self.sample())
        self.assertEqual((label.width(), label.height()), (44, 44))
        self.assertEqual(label.accessibleName(), "店铺头像")
        with patch.object(label, "devicePixelRatioF", return_value=2.0), \
                patch.object(label, "setPixmap", wraps=label.setPixmap) as set_pixmap:
            self.app.sendEvent(label, QEvent(QEvent.Type.DevicePixelRatioChange))
        result = set_pixmap.call_args.args[0]
        self.assertEqual((result.width(), result.height(), result.devicePixelRatioF()), (88, 88, 2.0))
        self.assertEqual(label.accessibleName(), "店铺头像")

    def test_label_repaints_text_fallback_when_screen_density_changes(self):
        label = _ShopAvatarLabel(QIcon(), "示例店", None)
        self.assertEqual(label.accessibleName(), "店铺头像占位")
        with patch.object(label, "devicePixelRatioF", return_value=2.0), \
                patch.object(label, "setPixmap", wraps=label.setPixmap) as set_pixmap:
            self.app.sendEvent(label, QEvent(QEvent.Type.DevicePixelRatioChange))
        result = set_pixmap.call_args.args[0]
        self.assertEqual((result.width(), result.height(), result.devicePixelRatioF()), (88, 88, 2.0))
        self.assertEqual(label.accessibleName(), "店铺头像占位")

    def test_empty_name_icon_fallback_is_supported(self):
        label = _ShopAvatarLabel(QIcon(self.sample()), "", None)
        self.assertFalse(label.pixmap().isNull())
        self.assertEqual(label.accessibleName(), "店铺头像占位")

    def test_identity_invalidation_clears_image_and_recovery_renders_new_image(self):
        original = QPixmap(100, 100)
        original.fill(QColor("red"))
        replacement = QPixmap(100, 100)
        replacement.fill(QColor("blue"))
        label = _ShopAvatarLabel(QIcon(), "示例店", original)
        with patch.object(label, "devicePixelRatioF", return_value=1.5), \
                patch.object(label, "setPixmap", wraps=label.setPixmap) as set_pixmap:
            label.set_avatar_source(None)
            self.assertEqual(label.accessibleName(), "店铺头像占位")
            placeholder = label.pixmap().toImage().pixelColor(33, 33)
            self.assertNotEqual((placeholder.red(), placeholder.green(), placeholder.blue()), (255, 0, 0))
            label.set_avatar_source(replacement)
            self.assertEqual(label.accessibleName(), "店铺头像")
            result = set_pixmap.call_args.args[0]
            self.assertEqual((result.width(), result.height(), result.devicePixelRatioF()), (66, 66, 1.5))
            self.assertGreater(result.toImage().pixelColor(33, 33).blue(), 200)


if __name__ == "__main__":
    unittest.main()
