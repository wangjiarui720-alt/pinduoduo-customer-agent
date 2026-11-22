"""Product detail image snapshots, using only mock shops and local pixels."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtWidgets import QApplication, QDialog

from ui.Knowledge_ui import KnowledgeUI, ProductDetailDialog


class ProductDetailThumbnailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.product = Row(id=7, shop_id=1, goods_id=123, goods_name='商品',
                           extracted_content='内容', thumb_url='https://img.pddpic.com/1.png',
                           price='', last_extracted_at=None)
        self.service = Mock()
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='A', channel_id=1, shop_id='a'),
                                                   Row(id=2, shop_name='B', channel_id=1, shop_id='b')]
        self.service.list_products_by_shop.side_effect = lambda shop: [self.product] if shop == 1 else []
        self.service.get_product_by_goods_id.return_value = self.product
        self.service.list_base_rules.return_value = []
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._show_message = Mock()
        self.row_identity = self.page._thumbnail_rows[0]
        self.page._thumbnail_requested.add(self.row_identity)
        pixmap = QPixmap(38, 38)
        pixmap.fill(QColor('#eb1c24'))
        item = self.page.product_table.item(0, 1)
        item.setIcon(QIcon(pixmap))
        item.setData(Qt.ItemDataRole.AccessibleDescriptionRole, '商品图片已显示')

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def _open(self, callback):
        with patch.object(ProductDetailDialog, 'exec', callback):
            self.page._view_product_identity(1, 123, 7)

    def test_detail_shows_verified_shop_snapshot_without_changing_product(self):
        def inspect(dialog):
            dialog.show()
            self.app.processEvents()
            label = dialog.product_id_label
            self.assertEqual(label.accessibleName(), '商品 ID：123 · 店铺：A')
            self.assertIn('店铺：A', label.text())
            self.assertEqual(dialog.get_data(), {'goods_name': '商品', 'extracted_content': '内容'})
            return QDialog.DialogCode.Rejected
        self._open(inspect)
        self.service.update_product.assert_not_called()

    def test_current_visible_image_is_copied_as_snapshot_without_network(self):
        def inspect(dialog):
            self.assertEqual(dialog.product_image.accessibleName(), '商品图片')
            before = dialog.product_image.pixmap().toImage().pixelColor(10, 10).name()
            self.assertEqual(before, '#eb1c24')
            # List updates or late image callbacks cannot replace an open detail snapshot.
            self.page.product_table.item(0, 1).setIcon(QIcon())
            self.page.shop_combo.setCurrentIndex(1)
            self.assertEqual(dialog.product_image.pixmap().toImage().pixelColor(10, 10).name(), before)
            self.assertEqual(dialog.content_edit.toPlainText(), '内容')
            return QDialog.DialogCode.Rejected
        with patch.object(self.page, '_ensure_product_thumbnail_loader', side_effect=AssertionError('network')):
            self._open(inspect)

    def test_url_or_item_identity_change_uses_placeholder(self):
        def inspect(dialog):
            self.assertIn('占位', dialog.product_image.accessibleName())
            return QDialog.DialogCode.Rejected
        self.product.thumb_url = 'https://img.pddpic.com/changed.png'
        self._open(inspect)
        self.product.thumb_url = self.row_identity[4]
        self.page.product_table.item(0, 0).setData(Qt.ItemDataRole.UserRole, 99)
        self._open(inspect)

    def test_shop_change_during_product_lookup_rejects_stale_detail(self):
        def lookup(*_args):
            self.page.shop_combo.setCurrentIndex(1)
            return self.product
        self.service.get_product_by_goods_id.side_effect = lookup
        with patch('ui.Knowledge_ui.QMessageBox.warning') as warning, \
             patch('ui.Knowledge_ui.ProductDetailDialog') as dialog:
            self.page._view_product_identity(1, 123, 7)
        warning.assert_called_once()
        dialog.assert_not_called()

    def test_placeholder_and_draft_remain_available_in_standalone_dialog(self):
        dialog = ProductDetailDialog(self.product)
        self.addCleanup(dialog.close)
        self.assertIn('占位', dialog.product_image.accessibleName())
        dialog.name_edit.setText('  新名称  ')
        dialog.content_edit.setPlainText('  新内容  ')
        self.assertEqual(dialog.get_raw_snapshot(), {'goods_name': '  新名称  ', 'extracted_content': '  新内容  '})
        self.assertEqual(self.product.goods_name, '商品')


if __name__ == '__main__':
    unittest.main()
