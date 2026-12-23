"""Responsive product filters, isolated from real stores and databases."""
import os
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from ui.Knowledge_ui import KnowledgeUI


class KnowledgeProductFilterLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='模拟店', channel_id=1, shop_id='shop-a')]
        self.service.list_base_rules.return_value = []
        self.service.list_products_by_shop.return_value = [
            Row(id=101, shop_id=1, goods_id=101, goods_name='Alpha', extracted_content='知识', learn_status='learned', price='29', last_extracted_at=None),
            Row(id=102, shop_id=1, goods_id=102, goods_name='Beta', extracted_content='', learn_status='pending', price='29', last_extracted_at=None),
        ]
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
                patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._load_shops = Mock()
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_filter_rows_reflow_and_keep_current_shop_and_results(self):
        self.page.product_name_search.setText('Beta')
        self.assertEqual(self.page._product_search_timer.interval(), 300)
        self.assertTrue(self.page._product_search_timer.isSingleShot())
        QTest.qWait(340)
        self.page.product_content_filter.setCurrentIndex(2)
        self.assertEqual(self.page.product_table.rowCount(), 1)
        self.assertEqual(self.page.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 102)
        reads = self.service.list_products_by_shop.call_count
        self.page.product_retry_btn.show()
        self.page.product_drafts_btn.show()
        # 窄探针不能低于页面最小宽度：lite 保留了「内容导入」页签，pivot
        # 的 minimumSizeHint（随平台字体度量）可能把窄界顶到 500 以上。
        narrow = max(500, self.page.minimumSizeHint().width())
        for width, wide in ((narrow, False), (849, False), (850, True), (1100, True), (narrow, False)):
            with self.subTest(width=width):
                self.page.resize(width, 650)
                QTest.qWait(35)
                self.assertEqual(self.page.width(), width, (
                    self.page.minimumSize().width(), self.page.minimumSizeHint().width(),
                    self.page.product_tab.minimumSizeHint().width(),
                    self.page._product_filters.minimumSize().width(),
                    self.page._product_toolbar.minimumSize().width()))
                self.assertEqual(self.page._product_filters_wide, wide)
                for label, control, name in (
                    (self.page._product_id_label, self.page.product_id_search, '产品 ID'),
                    (self.page._product_name_label, self.page.product_name_search, '商品名'),
                    (self.page._product_content_label, self.page.product_content_filter, '学习状态'),
                ):
                    self.assertIs(label.buddy(), control)
                    self.assertEqual(control.accessibleName(), name)
                first_y = self.page.product_id_search.y()
                status_y = self.page.product_content_filter.y()
                if wide:
                    self.assertLessEqual(abs(status_y - first_y), 2)
                else:
                    self.assertGreater(status_y, first_y)
                for control in (self.page.product_id_search, self.page.product_name_search,
                                self.page.product_content_filter, self.page.product_hint_label,
                                self.page.product_retry_btn, self.page.product_drafts_btn):
                    point = control.mapTo(self.page, control.rect().topLeft())
                    self.assertTrue(self.page.rect().contains(point))
                    self.assertTrue(self.page.rect().contains(point + control.rect().bottomRight()))
                self.assertEqual(self.page.product_name_search.text(), 'Beta')
                self.assertEqual(self.page.product_content_filter.currentData(), 'unlearned')
                self.assertEqual(self.page.current_shop_id, 1)
                self.assertEqual(self.page.product_table.rowCount(), 1)
                self.assertEqual(self.page.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 102)
                self.assertEqual(self.service.list_products_by_shop.call_count, reads)


if __name__ == '__main__':
    unittest.main()
