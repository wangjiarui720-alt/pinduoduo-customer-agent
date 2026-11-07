"""Responsive product rows with isolated shops, clipboard and images."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt, QItemSelectionModel
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import PushButton

from ui.Knowledge_ui import KnowledgeUI
from tests.test_knowledge_product_pagination import product


class ProductCompactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.products = {1: [product(i) for i in range(1, 53)], 2: [product(1, 2)]}
        self.products[1][0].goods_id = 123456789123456789
        self.products[1][0].goods_name = '非常长的示例商品名称需要在窄屏省略但可以查看完整信息'
        self.service = Mock()
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='店铺 A', channel_id=1, shop_id='a'),
                                                   Row(id=2, shop_name='店铺 B', channel_id=1, shop_id='b')]
        self.service.list_base_rules.return_value = []
        self.service.list_products_by_shop.side_effect = lambda shop: list(self.products[shop])
        self.service.get_product_by_goods_id.side_effect = lambda shop, goods: next(
            (p for p in self.products[shop] if p.goods_id == goods), None)
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._show_message = Mock()
        self.host = QWidget()
        layout = QVBoxLayout(self.host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.page)
        self.host.setFixedSize(320, 700)
        self.host.show()
        self.app.processEvents()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.host.close()
        self.page.deleteLater()
        self.host.deleteLater()
        self.app.processEvents()

    def button(self, cell, text):
        return next(x for x in cell.findChildren(PushButton) if x.text() == text)

    def test_compact_320_400_and_wide_geometry_and_access(self):
        page = self.page
        for width in (320, 400, 650, 849):
            self.host.setFixedWidth(width)
            self.app.processEvents()
            table = page.product_table
            cell = table.cellWidget(0, 1)
            self.assertTrue(cell.isVisible())
            self.assertEqual(table.horizontalScrollBar().maximum(), 0)
            self.assertEqual(cell.geometry(), table.visualItemRect(table.item(0, 1)))
            for name in ('compact-product-image', 'compact-product-name', 'compact-product-id',
                         'compact-product-status'):
                child = cell.findChild(QLabel, name)
                self.assertTrue(child.isVisible(), name)
                self.assertTrue(cell.rect().contains(child.geometry()), name)
            for text in ('复制', '详情', '删除'):
                button = self.button(cell, text)
                self.assertTrue(button.isVisible())
                self.assertTrue(cell.rect().contains(button.geometry()), text)
            self.assertEqual(cell.findChild(QLabel, 'compact-product-id').toolTip(), '123456789123456789')
            self.assertEqual(cell.findChild(QLabel, 'compact-product-name').toolTip(), self.products[1][0].goods_name)
            self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 1001)
        self.host.setFixedWidth(850)
        self.app.processEvents()
        self.assertFalse(page.product_table._compact_products)
        cell = page.product_table.cellWidget(0, 1)
        self.assertTrue(cell._compact_content.isVisible())
        self.assertTrue(page.product_table.isColumnHidden(0))
        self.assertTrue(cell.findChild(QLabel, 'compact-product-id').isVisible())
        self.assertFalse(cell._compact_status.isVisible())
        self.assertTrue(self.button(cell, '复制').isVisible())
        self.assertTrue(all(not action.isVisible() for action in cell._compact_actions))
        self.assertTrue(page.product_table.cellWidget(0, 5).isVisible())
        self.assertEqual(page.product_table.item(0, 0).text(), '123456789123456789')

    def test_compact_keyboard_copy_and_old_rows_reject_actions(self):
        page = self.page
        cell = page.product_table.cellWidget(0, 1)
        old_copy = self.button(cell, '复制')
        clipboard = Mock()
        clipboard.text.return_value = '123456789123456789'
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=clipboard):
            QTest.keyClick(old_copy, Qt.Key.Key_Space)
            clipboard.setText.assert_called_once_with('123456789123456789')
            page.product_next_page_button.click()
            old_copy.click()
            self.assertEqual(clipboard.setText.call_count, 1)
            page.shop_combo.setCurrentIndex(1)
            old_copy.click()
            self.assertEqual(clipboard.setText.call_count, 1)

    def test_wide_product_information_mouse_selection_and_bound_copy(self):
        page = self.page
        self.host.setFixedWidth(1100)
        self.app.processEvents()
        table = page.product_table
        self.assertTrue(table.isColumnHidden(0))
        self.assertEqual(table.horizontalHeaderItem(1).text(), '商品信息')
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 1001)
        cell = table.cellWidget(0, 1)
        name = cell.findChild(QLabel, 'compact-product-name')
        image = cell.findChild(QLabel, 'compact-product-image')
        identifier = cell.findChild(QLabel, 'compact-product-id')
        self.assertTrue(all(child.isVisible() for child in (name, image, identifier)))
        self.assertEqual(identifier.accessibleName(), '123456789123456789')
        self.assertEqual(identifier.toolTip(), '123456789123456789')
        self.assertEqual(table.item(0, 4).text(), '已有内容')
        self.assertEqual(table.item(0, 2).text(), self.products[1][0].price)
        short_cell = table.cellWidget(1, 1)
        short_id = short_cell.findChild(QLabel, 'compact-product-id')
        short_copy = self.button(short_cell, '复制')
        right = short_id.mapTo(short_cell, short_id.rect().topRight()).x()
        left = short_copy.mapTo(short_cell, short_copy.rect().topLeft()).x()
        self.assertGreaterEqual(left - right, 0)
        self.assertLessEqual(left - right, 8)
        table.selectRow(1)
        QTest.mouseClick(name, Qt.MouseButton.LeftButton)
        self.assertEqual(table.currentRow(), 0)
        QTest.mouseDClick(image, Qt.MouseButton.LeftButton)
        self.assertEqual(table.currentRow(), 0)
        copy = self.button(cell, '复制')
        clipboard = Mock()
        clipboard.text.return_value = '123456789123456789'
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=clipboard):
            copy.click()
            clipboard.setText.assert_called_once_with('123456789123456789')
            page.product_next_page_button.click()
            copy.click()
            self.assertEqual(clipboard.setText.call_count, 1)

    def test_wide_hidden_id_is_not_left_as_current_column(self):
        table = self.page.product_table
        self.host.setFixedWidth(1100)
        self.app.processEvents()
        table.selectionModel().setCurrentIndex(table.model().index(3, 0),
                                               QItemSelectionModel.SelectionFlag.NoUpdate)
        self.page._arrange_product_table()
        self.assertEqual((table.currentRow(), table.currentColumn()), (3, 1))
        QTest.keyClick(table, Qt.Key.Key_Down)
        self.assertEqual(table.currentRow(), 4)

    def test_width_transition_preserves_selection_and_keyboard_navigation(self):
        page = self.page
        table = page.product_table
        self.host.setFixedWidth(900)
        self.app.processEvents()
        table.selectRow(2)
        table.selectionModel().setCurrentIndex(table.model().index(2, 4),
                                               QItemSelectionModel.SelectionFlag.NoUpdate)
        reads = self.service.list_products_by_shop.call_count
        page._product_search_timer.start(300)
        self.host.setFixedWidth(320)
        self.app.processEvents()
        self.assertEqual((table.currentRow(), table.currentColumn()), (2, 1))
        self.assertTrue(table.item(2, 0).isSelected())
        self.assertTrue(table.item(2, 4).isSelected())
        self.assertTrue(page._product_search_timer.isActive())
        self.assertEqual(self.service.list_products_by_shop.call_count, reads)
        QTest.keyClick(table, Qt.Key.Key_Down)
        self.assertEqual(table.currentRow(), 3)
        self.host.setFixedWidth(900)
        self.app.processEvents()
        QTest.keyClick(table, Qt.Key.Key_Up)
        self.assertEqual(table.currentRow(), 2)
        self.assertEqual(self.service.list_products_by_shop.call_count, reads)

    def test_thumbnail_updates_only_bound_row_and_survives_width_changes(self):
        page = self.page
        identity = page._thumbnail_rows[0]
        page._thumbnail_requested.add(identity)
        pixmap = QPixmap(38, 38)
        pixmap.fill(QColor('red'))
        page._apply_product_thumbnail(0, identity, QIcon(pixmap))
        image = page.product_table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image')
        self.assertEqual(image.pixmap().toImage().pixelColor(10, 10).name(), '#ff0000')
        self.host.setFixedWidth(900)
        self.app.processEvents()
        self.host.setFixedWidth(320)
        self.app.processEvents()
        self.assertEqual(image.pixmap().toImage().pixelColor(10, 10).name(), '#ff0000')
        page.product_next_page_button.click()
        new_image = page.product_table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image')
        before = new_image.pixmap().cacheKey()
        page._thumbnail_requested.add(identity)
        page._apply_product_thumbnail(0, identity, QIcon(pixmap))
        self.assertEqual(new_image.pixmap().cacheKey(), before)

    def test_width_transition_preserves_scroll_anchor_and_selected_row(self):
        page = self.page
        table = page.product_table
        self.host.setFixedWidth(900)
        self.app.processEvents()
        table.selectRow(0)
        table.verticalScrollBar().setValue(table.verticalScrollBar().maximum() // 2)
        self.app.processEvents()
        first = table.rowAt(0)
        offset = -table.rowViewportPosition(first)
        self.assertGreater(first, 0)
        reads = self.service.list_products_by_shop.call_count
        self.host.setFixedWidth(320)
        self.app.processEvents()
        self.assertEqual(table.rowAt(0), first)
        self.assertEqual(-table.rowViewportPosition(first), offset)
        self.assertEqual(table.currentRow(), 0)
        self.assertTrue(table.item(0, 0).isSelected())
        self.host.setFixedWidth(900)
        self.app.processEvents()
        self.assertEqual(table.rowAt(0), first)
        self.assertEqual(-table.rowViewportPosition(first), offset)
        self.assertEqual(self.service.list_products_by_shop.call_count, reads)

    def test_image_accessibility_reports_missing_and_failed_images(self):
        page = self.page
        image = page.product_table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image')
        self.assertIn('不可用', image.accessibleName())
        identity = list(page._thumbnail_rows[0])
        identity[4] = 'https://img.pddpic.com/test.png'
        identity = tuple(identity)
        page._thumbnail_rows[0] = identity
        page._thumbnail_requested.add(identity)
        page._product_thumbnail_loaded(identity[4], b'not an image')
        self.assertEqual(image.accessibleName(), '商品图片暂不可用')
        self.assertEqual(image.toolTip(), '商品图片暂不可用')


if __name__ == '__main__':
    unittest.main()
