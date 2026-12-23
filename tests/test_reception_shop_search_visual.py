import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QColor, QFont, QFontDatabase
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.native_reception import NativeReceptionUI
from tests.test_native_reception import FakeBrowser


class ReceptionShopSearchVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        if Path("C:/Windows/Fonts/msyh.ttc").exists():
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
            cls.app.setFont(QFont("Microsoft YaHei", 9))

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.alpha = self.registry.create("pinduoduo", "Alpha")
        self.beta = self.registry.create("pinduoduo", "Beta")
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser, import_legacy=False)
        self.ui.resize(1200, 760)
        self.ui.show()
        self.ui.shop_list.setFocus()
        self.app.processEvents()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def visible_shop_ids(self):
        return {self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole)
                for i in range(self.ui.shop_list.count())}

    def test_icon_focus_keyboard_and_filter_preserve_shop_context(self):
        search = self.ui.search
        self.assertEqual(search.accessibleName(), "搜索店铺")
        self.assertEqual(search.placeholderText(), "搜索店铺名称")
        self.assertTrue(self.ui.shop_tools_button.isVisible())
        original_shop = self.ui.current_session_id

        # Clicking the painted icon is still a normal click in the editor.
        QTest.mouseClick(search, Qt.MouseButton.LeftButton, pos=QPoint(12, search.height() // 2))
        self.assertTrue(search.hasFocus())
        QTest.keyClicks(search, "Alpha")
        self.app.processEvents()
        self.assertEqual(search.text(), "Alpha")
        self.assertIn(self.alpha["session_id"], self.visible_shop_ids())
        self.assertNotIn(self.beta["session_id"], self.visible_shop_ids())
        self.assertEqual(self.ui.current_session_id, original_shop)

        self.assertTrue(self.ui.shop_search_empty.isHidden())
        QTest.keyClick(search, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClicks(search, "missing-shop-475")
        self.app.processEvents()
        self.assertEqual(self.visible_shop_ids(), set())
        self.assertTrue(self.ui.shop_search_empty.isVisible())
        with patch.object(self.registry, "list_sessions", side_effect=OSError("fixture")):
            self.ui.refresh_sessions()
            self.assertTrue(self.ui.shop_list_error.isVisible())
            self.assertTrue(self.ui.shop_search_empty.isHidden())
        self.ui.refresh_sessions()
        self.assertTrue(self.ui.shop_list_error.isHidden())
        self.assertTrue(self.ui.shop_search_empty.isVisible())
        self.assertEqual(self.ui.current_session_id, original_shop)

        QTest.keyClick(search, Qt.Key.Key_A, Qt.KeyboardModifier.ControlModifier)
        QTest.keyClick(search, Qt.Key.Key_Backspace)
        self.app.processEvents()
        self.assertEqual(search.text(), "")
        self.assertIn(self.alpha["session_id"], self.visible_shop_ids())
        self.assertIn(self.beta["session_id"], self.visible_shop_ids())
        self.assertTrue(self.ui.shop_search_empty.isHidden())

    def test_compact_search_hint_fits_without_changing_filter(self):
        search = self.ui.search
        original_shop = self.ui.current_session_id
        search.setFixedWidth(80)
        self.app.processEvents()
        self.assertIn(search.placeholderText(), ("搜索店铺", "找店"))
        self.assertLessEqual(search.fontMetrics().horizontalAdvance(search.placeholderText())
                             + search.textMargins().left() + 16, search.width())
        self.assertEqual(search.accessibleName(), "搜索店铺")
        self.assertEqual(search.toolTip(), "搜索店铺名称")
        self.assertEqual(self.ui.current_session_id, original_shop)
        search.setFixedWidth(150)
        self.app.processEvents()
        self.assertEqual(search.placeholderText(), "搜索店铺名称")

        original_font = search.font()
        larger_font = QFont(original_font)
        larger_font.setPointSize(22)
        search.setFont(larger_font)
        self.app.processEvents()
        self.assertNotEqual(search.placeholderText(), "搜索店铺名称")
        self.assertLessEqual(search.fontMetrics().horizontalAdvance(search.placeholderText())
                             + search.textMargins().left() + 16, search.width())
        search.setFont(original_font)
        self.app.processEvents()
        self.assertEqual(search.placeholderText(), "搜索店铺名称")

    def test_background_glyph_and_placeholder_fit_search_field(self):
        search = self.ui.search
        self.assertEqual(search.height(), 34)
        self.assertGreaterEqual(search.width(), 100)
        self.assertGreater(search.textMargins().left(), 16)
        self.assertLessEqual(search.fontMetrics().horizontalAdvance(search.placeholderText())
                             + search.textMargins().left() + 16, search.width())
        image = search.grab().toImage()
        scale = image.devicePixelRatio()
        self.assertEqual(image.pixelColor(round(search.width() * scale * 0.8),
                                          round(search.height() * scale * 0.5)), QColor("#F0F0F0"))
        # At least one glyph pixel is darker than the grey background.
        pixels = [image.pixelColor(round(x * scale), round(y * scale))
                  for x in range(7, 19) for y in range(8, 25)]
        self.assertTrue(any(c.red() < 190 and c.green() < 190 and c.blue() < 190 for c in pixels))


if __name__ == "__main__":
    unittest.main()
