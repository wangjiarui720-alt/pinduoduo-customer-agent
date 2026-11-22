"""Offline status badges retain the item model, filters and selection."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch
from PyQt6.QtCore import Qt, QRect
from PyQt6.QtGui import QColor, QImage, QPainter
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QStyleOptionViewItem, QStyle
from ui.Knowledge_ui import KnowledgeUI, ProductContentBadgeDelegate


class ProductBadgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='模拟店', channel_id=1, shop_id='shop-a')]
        self.service.list_base_rules.return_value = []
        self.service.list_products_by_shop.return_value = [
            Row(id=i, shop_id=1, goods_id=i, goods_name='同名', extracted_content=content,
                learn_status='learned' if content else 'pending', price='29', last_extracted_at=None)
            for i, content in ((101, '知识'), (102, ''))]
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._load_shops = Mock()
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_badges_are_compact_and_keep_both_state_colors(self):
        table = self.page.product_table
        delegate = table.itemDelegateForColumn(4)
        self.assertIsInstance(delegate, ProductContentBadgeDelegate)
        for row, expected in ((0, '#e7f7ef'), (1, '#f2f4f7')):
            index = table.model().index(row, 4)
            image = QImage(180, 50, QImage.Format.Format_ARGB32)
            image.fill(QColor('white'))
            opt = QStyleOptionViewItem(table.viewOptions()) if hasattr(table, 'viewOptions') else QStyleOptionViewItem()
            opt.rect = QRect(0, 0, 180, 50)
            opt.widget = table
            opt.font = table.font()
            opt.fontMetrics = table.fontMetrics()
            painter = QPainter(image)
            delegate.paint(painter, opt, index)
            painter.end()
            rect = delegate.badge_rect(opt, index.data())
            self.assertLess(rect.width(), opt.rect.width())
            self.assertLess(rect.height(), opt.rect.height())
            self.assertEqual(image.pixelColor(rect.left() + 5, rect.center().y()).name(), expected)
            self.assertNotEqual(image.pixelColor(1, 1).name(), expected)

    def test_resize_keyboard_selection_filter_and_identity(self):
        table = self.page.product_table
        table.setFocus()
        table.selectRow(0)
        for width in (480, 1100):
            self.page.resize(width, 650)
            self.app.processEvents()
            QTest.keyClick(table, Qt.Key.Key_Down)
            self.assertEqual(table.currentRow(), 1)
            self.assertEqual(table.item(1, 0).data(Qt.ItemDataRole.UserRole), 102)
            self.assertTrue(table.item(1, 4).isSelected())
            QTest.keyClick(table, Qt.Key.Key_Up)
        self.page.product_content_filter.setCurrentIndex(2)
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 102)
        self.assertEqual(self.page.current_shop_id, 1)
        self.assertEqual(self.service.list_products_by_shop.call_count, 1)

    def test_selected_item_keeps_selection_background_behind_badge(self):
        table = self.page.product_table
        index = table.model().index(0, 4)
        delegate = table.itemDelegateForColumn(4)
        colors = []
        for selected in (False, True):
            image = QImage(180, 50, QImage.Format.Format_ARGB32)
            image.fill(QColor('white'))
            opt = QStyleOptionViewItem()
            opt.rect = QRect(0, 0, 180, 50)
            opt.widget = table
            opt.font = table.font()
            opt.fontMetrics = table.fontMetrics()
            opt.state = QStyle.StateFlag.State_Enabled | QStyle.StateFlag.State_Active
            if selected:
                opt.state |= QStyle.StateFlag.State_Selected
            painter = QPainter(image)
            delegate.paint(painter, opt, index)
            painter.end()
            colors.append(image.pixelColor(2, 25).name())
        self.assertNotEqual(colors[0], colors[1])

    def test_unknown_badge_uses_warning_color_without_losing_identity(self):
        self.service.list_products_by_shop.return_value[0].learn_status = None
        self.page._refresh_product_table()
        item = self.page.product_table.item(0, 4)
        self.assertEqual(item.text(), '状态待核验')
        self.page.resize(1200, 700)
        self.app.processEvents()
        table = self.page.product_table
        self.assertGreaterEqual(table.columnWidth(4), table.fontMetrics().horizontalAdvance(item.text()) + 26)
        self.assertEqual(item.background().color().name(), '#fff4e5')
        self.assertEqual(self.page.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 101)


if __name__ == '__main__':
    unittest.main()
