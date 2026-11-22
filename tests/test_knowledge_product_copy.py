"""Product ID copying with isolated service and clipboard fakes."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import PushButton

from ui.Knowledge_ui import KnowledgeUI
from tests.test_knowledge_product_pagination import product


class ProductIdCopyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [
            Row(id=1, shop_name='店铺 A', channel_id=1, shop_id='shop-a'),
            Row(id=2, shop_name='店铺 B', channel_id=1, shop_id='shop-b')]
        self.service.list_base_rules.return_value = []
        self.products = {1: [product(i) for i in range(1, 53)],
                         2: [product(1, 2)]}
        self.service.list_products_by_shop.side_effect = lambda shop: list(self.products[shop])
        self.service.get_product_by_goods_id.side_effect = lambda shop, goods: next(
            (p for p in self.products[shop] if p.goods_id == goods), None)
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._show_message = Mock()
        self.clipboard = Mock()
        self.clipboard.text.return_value = '1'

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def button(self):
        return next(button for button in self.page.product_table.cellWidget(0, 0).findChildren(PushButton)
                    if button.text() == '复制商品')

    def test_copy_goods_id_and_preserve_table_record_id(self):
        p = self.page
        self.assertEqual(p.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 1001)
        self.assertIn('商品 ID', self.button().accessibleName())
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=self.clipboard):
            self.button().click()
        self.clipboard.setText.assert_called_once_with('1')
        p._show_message.assert_called_once_with('success', '商品 ID 已复制。')

    def test_old_page_search_and_cross_shop_do_not_copy(self):
        p = self.page
        first = (p.current_shop_id, p._current_shop_identity, 1, 1001,
                 p._shop_view_epoch, p._thumbnail_generation)
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=self.clipboard):
            p.product_next_page_button.click()
            p._copy_product_id(*first)
            p.product_previous_page_button.click()
            self.button().click()
            p.product_name_search.setText('1')
            current = (p.current_shop_id, p._current_shop_identity, 1, 1001,
                       p._shop_view_epoch, p._thumbnail_generation)
            p._copy_product_id(*current)
            p._product_search_timer.stop()
            p.shop_combo.setCurrentIndex(1)
            p._copy_product_id(*first)
        self.assertEqual(self.clipboard.setText.call_count, 1)
        self.clipboard.setText.assert_called_once_with('1')
        self.assertEqual(p.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 2001)

    def test_missing_id_or_record_and_clipboard_failures_are_reported(self):
        p = self.page
        args = (p.current_shop_id, p._current_shop_identity, 1, 1001,
                p._shop_view_epoch, p._thumbnail_generation)
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=self.clipboard):
            p._copy_product_id(args[0], args[1], '', args[3], *args[4:])
            self.service.get_product_by_goods_id.return_value = None
            self.service.get_product_by_goods_id.side_effect = None
            p._copy_product_id(*args)
            self.clipboard.setText.assert_not_called()
            self.service.get_product_by_goods_id.return_value = self.products[1][0]
            self.clipboard.text.return_value = 'other'
            p._copy_product_id(*args)
            self.assertIn('未确认', p._show_message.call_args.args[1])
            self.clipboard.setText.side_effect = RuntimeError('clipboard locked')
            p._copy_product_id(*args)
            self.assertIn('复制失败', p._show_message.call_args.args[1])

    def test_identity_change_during_lookup_cannot_copy(self):
        p = self.page
        args = (p.current_shop_id, p._current_shop_identity, 1, 1001,
                p._shop_view_epoch, p._thumbnail_generation)
        def switch_during_lookup(shop, goods):
            p.shop_combo.setCurrentIndex(1)
            return self.products[1][0]
        self.service.get_product_by_goods_id.side_effect = switch_during_lookup
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=self.clipboard):
            p._copy_product_id(*args)
        self.clipboard.setText.assert_not_called()

    def test_long_id_is_accessible_and_copy_button_is_not_clipped(self):
        self.products[1][0].goods_id = 123456789123456789
        self.page._refresh_product_table()
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.addWidget(self.page)
        try:
            host.show()
            for width in (1400, 320):
                host.resize(width, 700)
                self.app.processEvents()
                cell = self.page.product_table.cellWidget(0, 1)
                label = cell.findChild(QLabel, 'compact-product-id')
                from PyQt6.QtGui import QTextDocument
                document = QTextDocument()
                document.setHtml(label.toolTip())
                self.assertEqual(document.toPlainText(), '123456789123456789')
                self.assertEqual(label.accessibleName(), '123456789123456789')
                if width == 1400:
                    self.assertEqual(label.text(), '123456789123456789')
                button = next(button for button in cell.findChildren(PushButton) if button.text() == '复制商品')
                self.assertTrue(button.isVisible(), f'host width {width}')
                self.assertTrue(cell.rect().contains(button.geometry()), f'host width {width}')
        finally:
            layout.removeWidget(self.page)
            self.page.setParent(None)
            host.close()


if __name__ == '__main__':
    unittest.main()
