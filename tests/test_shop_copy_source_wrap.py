"""The source identity stays readable without changing copy selection."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import Qt, QRect
from PyQt6.QtWidgets import QApplication, QLabel, QScrollArea
from ui.reception_shop_copy import ReceptionShopCopyDialog


class ShopCopySourceWrapTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_short_source_leaves_room_for_targets(self):
        dialog = ReceptionShopCopyDialog("示例服饰店", [{"label": "目标店", "scope": ("douyin", "2")}], Mock())
        self.addCleanup(dialog.deleteLater)
        dialog.resize(500, 420)
        dialog.show()
        self.app.processEvents()
        self.app.processEvents()
        area = dialog.findChild(QScrollArea, "copy-source-scroll")
        self.assertEqual(area.height(), 40)
        self.assertEqual(area.verticalScrollBar().maximum(), 0)
        dialog.close()

    def test_long_source_wraps_or_scrolls_without_hiding_actions(self):
        for name in ('W' * 500, '测试店铺' * 150, '<b>' + 'W' * 500 + '</b>'):
            with self.subTest(name=name):
                callback = Mock(return_value=True)
                scope = ('douyin', 'test-shop')
                dialog = ReceptionShopCopyDialog(name, [{'label': '目标店', 'scope': scope}], callback)
                try:
                    dialog.show()
                    label = dialog.findChild(QLabel, 'copy-source-label')
                    area = dialog.findChild(QScrollArea, 'copy-source-scroll')
                    for width in (500, 700, 500):
                        dialog.resize(width, 420)
                        self.app.processEvents()
                        self.app.processEvents()
                        self.assertEqual(dialog.width(), width)
                        self.assertEqual(label.text(), '复制来源：' + name)
                        self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)
                        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                        self.assertEqual(area.horizontalScrollBar().maximum(), 0)
                        self.assertGreater(area.verticalScrollBar().maximum(), 0)
                        area.verticalScrollBar().setValue(area.verticalScrollBar().maximum())
                        self.assertEqual(area.verticalScrollBar().value(), area.verticalScrollBar().maximum())
                        rect = QRect(dialog.confirm.mapTo(dialog, dialog.confirm.rect().topLeft()), dialog.confirm.size())
                        self.assertTrue(dialog.rect().contains(rect))
                        self.assertTrue(dialog.status.isVisible())
                    label.setStyleSheet('font-size:18px;color:#2C3E50')
                    self.app.processEvents()
                    self.app.processEvents()
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                    callback.assert_not_called()
                    dialog._select_all(True)
                    self.assertEqual(dialog.selected_scopes(), [scope])
                    dialog.confirm.click()
                    callback.assert_called_once_with([scope])
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
