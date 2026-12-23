"""Knowledge table header presentation with isolated mock services."""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QTableWidgetItem

from ui.Knowledge_ui import CS_TABLE_ROW_LIMIT, KnowledgeUI, filter_cs_rows


class KnowledgeHeaderVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
                patch('ui.Knowledge_ui.ProductSyncService'), \
                patch.object(KnowledgeUI, '_load_shops'):
            self.page = KnowledgeUI()
        self.page._load_shops = Mock()
        self.page.show()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_all_four_headers_keep_columns_and_item_ids(self):
        tables = (
            (self.page.product_tab, self.page.product_table,
             ['商品ID', '产品信息', '价格', '记录时间', '学习状态', '操作', '平台', '店铺名称']),
            (self.page.cs_tab, self.page.cs_table, ['标题', '内容', '标签', '状态', '更新时间', '操作']),
            (self.page.scene_tab, self.page.scene_product_table, ['商品ID', '商品名称', '价格', '售前', '售中', '售后']),
            (self.page.base_rules_tab, self.page.base_rules_table, ['场景', '买家问法', '处理口径', '状态']),
        )
        for tab, table, labels in tables:
            with self.subTest(table=labels[0]):
                self.page.stacked_widget.setCurrentWidget(tab)
                table.setRowCount(1)
                item = QTableWidgetItem('模拟')
                item.setData(Qt.ItemDataRole.UserRole, 42)
                table.setItem(0, 0, item)
                self.app.processEvents()
                self.assertEqual(self.page.knowledge_shop_controls.isVisible(), tab is not self.page.base_rules_tab)
                self.assertEqual([table.horizontalHeaderItem(i).text() for i in range(table.columnCount())], labels)
                self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 42)
                header = table.horizontalHeader()
                self.assertEqual(header.defaultAlignment(), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                self.assertEqual(header.grab().toImage().pixelColor(10, 4).name(), '#ecf4ff')
        self.service.assert_not_called()
        header = self.page.product_table.horizontalHeader()
        self.assertEqual((header.visualIndex(6), header.visualIndex(7)), (2, 3))

    def test_search_debounce_and_limit_contract_remain(self):
        from types import SimpleNamespace
        self.assertEqual(self.page._cs_search_timer.interval(), 300)
        self.assertTrue(self.page._cs_search_timer.isSingleShot())
        rows = [SimpleNamespace(title=f'问题 {i}', content='内容') for i in range(503)]
        shown, total, truncated = filter_cs_rows(rows)
        self.assertEqual(CS_TABLE_ROW_LIMIT, 500)
        self.assertEqual((len(shown), total, truncated), (500, 503, True))


if __name__ == '__main__':
    unittest.main()
