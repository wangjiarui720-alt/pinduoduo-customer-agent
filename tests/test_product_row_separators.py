"""Product table separators use the real Qt viewport; no business services."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QAbstractItemView, QTableWidgetItem

from ui.Knowledge_ui import ProductKnowledgeTable


class ProductRowSeparatorsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.table = ProductKnowledgeTable()
        self.table.setColumnCount(2)
        self.table.setRowCount(12)
        self.table.verticalHeader().setDefaultSectionSize(50)
        self.table.verticalHeader().hide()
        self.table.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        for row in range(self.table.rowCount()):
            self.table.setItem(row, 0, QTableWidgetItem(str(row)))
            self.table.setItem(row, 1, QTableWidgetItem("商品"))
        self.table.resize(330, 190)
        self.table.show()
        QTest.qWait(30)

    def tearDown(self):
        self.table.close()
        self.table.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def assert_separator_at(self, row):
        viewport = self.table.viewport()
        y = self.table.rowViewportPosition(row) + self.table.rowHeight(row) - 1
        self.assertGreaterEqual(y, 0)
        self.assertLess(y, viewport.height())
        image = viewport.grab().toImage()
        scale = image.devicePixelRatio()
        # A one-logical-pixel pen may rasterize on either adjacent device pixel.
        colors = [image.pixelColor(int(5 * scale), min(image.height() - 1, int((y + dy) * scale)))
                  for dy in (0, 0.4)]
        self.assertTrue(any(abs(c.red() - 229) <= 3 and abs(c.green() - 234) <= 3 and
                            abs(c.blue() - 241) <= 3 for c in colors),
                        [(c.red(), c.green(), c.blue()) for c in colors])

    def test_scroll_hidden_rows_and_selection_keep_visible_separators(self):
        self.assert_separator_at(0)
        self.table.selectRow(0)
        QTest.qWait(10)
        self.assert_separator_at(0)
        self.table.setRowHidden(1, True)
        QTest.qWait(10)
        self.assert_separator_at(2)
        self.table.verticalScrollBar().setValue(160)
        QTest.qWait(30)
        first = self.table.rowAt(0)
        self.assertGreater(first, 0)
        self.assert_separator_at(first)

    def test_empty_table_does_not_draw_row_separator(self):
        self.table.setRowCount(0)
        QTest.qWait(10)
        image = self.table.viewport().grab().toImage()
        scale = image.devicePixelRatio()
        color = image.pixelColor(int(5 * scale), int(49 * scale))
        self.assertNotEqual((color.red(), color.green(), color.blue()), (229, 234, 241))


if __name__ == "__main__":
    unittest.main()
