"""Product icon actions preserve the existing identity and keyboard contract."""
import os
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from ui.Knowledge_ui import KnowledgeUI, ProductActionIconButton


class ProductActionVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        service = Mock()
        service.get_all_shops.return_value = [Row(id=1, shop_name='店铺', channel_id=1, shop_id='one')]
        service.list_base_rules.return_value = []
        service.list_products_by_shop.return_value = [
            Row(id=101, shop_id=1, goods_id='p101', goods_name='同名商品',
                extracted_content='商品知识', price='29', last_extracted_at=None),
            Row(id=102, shop_id=1, goods_id='p102', goods_name='同名商品',
                extracted_content='', price='29', last_extracted_at=None),
        ]
        with patch('ui.Knowledge_ui.container.get', return_value=service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page.resize(480, 650)
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_compact_icons_keep_names_tooltips_and_keyboard_identity(self):
        table = self.page.product_table
        self.assertEqual(table.item(1, 0).data(Qt.ItemDataRole.UserRole), 102)
        actions = table.cellWidget(1, 5).findChildren(ProductActionIconButton)
        self.assertEqual([button.text() for button in actions], ['学习', '查看学习信息', '删除'])
        for button, expected in zip(actions, ('AI 学习商品：同名商品（商品 ID：p102）',
                                              '查看学习信息：同名商品（商品 ID：p102）',
                                              '删除商品知识：同名商品（商品 ID：p102）')):
            self.assertEqual(button.accessibleName(), expected)
            document = QTextDocument()
            document.setHtml(button.toolTip())
            self.assertEqual(document.toPlainText(), expected)
            self.assertFalse(button._product_icon.isNull())
            self.assertEqual((button.width(), button.height()), (40, 32))
        with patch.object(self.page, '_learn_product_identity') as learn, \
             patch.object(self.page, '_view_product_identity') as view, \
             patch.object(self.page, '_delete_product_identity') as delete:
            for button in actions:
                button.setFocus()
                QTest.keyClick(button, Qt.Key.Key_Space)
            learn.assert_called_once_with(1, 'p102', 102, self.page._thumbnail_generation)
            view.assert_called_once_with(1, 'p102', 102)
            delete.assert_called_once_with(1, 'p102', 102)


if __name__ == '__main__':
    unittest.main()
