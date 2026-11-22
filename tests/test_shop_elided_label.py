import os
import sys
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import QApplication

from ui.native_reception import _ShopElidedLabel as Label


class TrackedLabel(Label):
    def __init__(self, *args, **kwargs):
        self.change_count = 0
        super().__init__(*args, **kwargs)

    def changeEvent(self, event):
        if event.type() in (QEvent.Type.FontChange, QEvent.Type.StyleChange):
            self.change_count += 1
        super().changeEvent(event)


class ElisionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.full = 'A very long store name for an elision check <plain>'
        self.label = TrackedLabel(self.full)
        self.label.resize(120, 40)
        self.label.show()
        self.app.processEvents()

    def tearDown(self):
        self.label.close()
        self.label.deleteLater()
        self.app.processEvents()

    def check_label(self):
        label = self.label
        expected = label.fontMetrics().elidedText(
            self.full, Qt.TextElideMode.ElideRight, max(0, label.contentsRect().width()))
        self.assertEqual(label.text(), expected)
        self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()), label.contentsRect().width())
        tooltip = QTextDocument(); tooltip.setHtml(label.toolTip())
        self.assertEqual(tooltip.toPlainText(), self.full)
        self.assertEqual(label.accessibleName(), self.full)
        self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)
        self.assertLess(label.change_count, 20, 'font/style changes must not recurse')

    def test_font_change_at_fixed_width(self):
        self.check_label()
        original_width = self.label.width()
        f = self.label.font()
        f.setPixelSize(30)
        self.label.setFont(f)
        self.app.processEvents()
        self.assertEqual(self.label.width(), original_width)
        self.check_label()
        f.setPixelSize(11)
        self.label.setFont(f)
        self.app.processEvents()
        self.check_label()

    def test_style_change_at_fixed_width(self):
        self.check_label()
        original_width = self.label.width()
        self.label.setStyleSheet('font-size: 28px;')
        self.app.processEvents()
        self.assertEqual(self.label.width(), original_width)
        self.check_label()
        self.label.setStyleSheet('font-size: 10px;')
        self.app.processEvents()
        self.check_label()

    def test_resize_and_full_text_restoration(self):
        self.check_label()
        self.label.resize(self.label.fontMetrics().horizontalAdvance(self.full) + 50, 40)
        self.app.processEvents()
        self.check_label()
        self.assertEqual(self.label.text(), self.full)
        self.label.resize(100, 40)
        self.app.processEvents()
        self.check_label()

    def test_chinese_store_name_with_larger_font(self):
        label = TrackedLabel('姿兰服饰女装旗舰店长名称测试店铺')
        label.resize(120, 40)
        label.show()
        font = label.font()
        font.setPixelSize(26)
        label.setFont(font)
        self.app.processEvents()
        expected = label.fontMetrics().elidedText(label.full_text, Qt.TextElideMode.ElideRight, label.contentsRect().width())
        self.assertEqual(label.text(), expected)
        self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()), label.contentsRect().width())
        tooltip = QTextDocument(); tooltip.setHtml(label.toolTip())
        self.assertEqual(tooltip.toPlainText(), label.full_text)
        self.assertEqual(label.accessibleName(), label.full_text)
        self.assertLess(label.change_count, 20)
        label.close()

    def test_markup_in_store_text_remains_literal_in_tooltip(self):
        name = '<b>示例 & 店铺</b>'
        label = TrackedLabel(name)
        try:
            tooltip = QTextDocument(); tooltip.setHtml(label.toolTip())
            self.assertEqual(tooltip.toPlainText(), name)
            self.assertEqual(label.accessibleName(), name)
        finally:
            label.close()


if __name__ == '__main__':
    unittest.main(verbosity=2)
