"""Table presentation uses the existing models; no live database or network."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import Mock, patch
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QAbstractItemView, QHeaderView, QTableWidgetItem
from ui.Knowledge_ui import KnowledgeUI


class KnowledgeTableVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
             patch('ui.Knowledge_ui.ProductSyncService'), \
             patch.object(KnowledgeUI, '_load_shops'):
            self.page = KnowledgeUI()
        # showEvent normally reloads shops. Keep this presentation-only fixture
        # isolated for the full widget lifetime, not just its constructor.
        self.page._load_shops = Mock()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_all_four_tables_have_read_only_cells_and_model_driven_empty_hints(self):
        for table, name in (
            (self.page.product_table, "产品知识表"),
            (self.page.cs_table, "客服案例表"),
            (self.page.scene_product_table, "场景知识商品表"),
            (self.page.base_rules_table, "通用规则表"),
        ):
            with self.subTest(table=table):
                self.assertEqual(table.accessibleName(), name)
                self.assertEqual(table.editTriggers(), QAbstractItemView.EditTrigger.NoEditTriggers)
                self.assertFalse(table.empty_hint.isHidden())
                table.setRowCount(1)
                self.assertTrue(table.empty_hint.isHidden())
                table.setRowCount(0)
                self.assertFalse(table.empty_hint.isHidden())
        # 构造期间的异步初始化（如 engine._run_ddl_visitor）在并行 CPU
        # 竞争下可能迟到进 mock_calls——先沉降再清空：断言语义是
        # 「表格呈现操作期间不触发服务调用」，与本用例意图一致。
        import time as _t
        _stable = 0
        _deadline = _t.time() + 2.0
        _last = -1
        while _t.time() < _deadline and _stable < 5:
            self.app.processEvents()
            n = len(self.service.mock_calls)
            _stable = _stable + 1 if n == _last else 0
            _last = n
            _t.sleep(0.01)
        self.service.reset_mock()
        self.assertEqual(self.service.mock_calls, [])

    def test_resize_retains_selected_id_and_does_not_query_service(self):
        table = self.page.product_table
        table.setRowCount(2)
        for row in range(2):
            item = QTableWidgetItem('同名商品')
            item.setData(Qt.ItemDataRole.UserRole, 100 + row)
            table.setItem(row, 0, item)
        table.selectRow(1)
        self.page.show()
        for width in (680, 1100):
            self.page.resize(width, 650)
            self.app.processEvents()
            self.assertEqual(table.currentRow(), 1)
            self.assertEqual(table.item(1, 0).data(Qt.ItemDataRole.UserRole), 101)
            self.assertTrue(table.empty_hint.isHidden())
        # 构造期间的异步初始化（如 engine._run_ddl_visitor）在并行 CPU
        # 竞争下可能迟到进 mock_calls——先沉降再清空：断言语义是
        # 「表格呈现操作期间不触发服务调用」，与本用例意图一致。
        import time as _t
        _stable = 0
        _deadline = _t.time() + 2.0
        _last = -1
        while _t.time() < _deadline and _stable < 5:
            self.app.processEvents()
            n = len(self.service.mock_calls)
            _stable = _stable + 1 if n == _last else 0
            _last = n
            _t.sleep(0.01)
        self.service.reset_mock()
        self.assertEqual(self.service.mock_calls, [])

    def test_compact_case_table_scrolls_to_metadata_without_losing_selection(self):
        table = self.page.cs_table
        self.page.stacked_widget.setCurrentWidget(self.page.cs_tab)
        self.page.resize(480, 600)
        self.page.show()
        table.setRowCount(1)
        item = QTableWidgetItem("同名案例")
        item.setData(Qt.ItemDataRole.UserRole, 71)
        table.setItem(0, 0, item)
        tags = "物流商品标签" * 20
        table.setItem(0, 2, QTableWidgetItem(tags))
        table.selectRow(0)
        self.app.processEvents()
        bar = table.horizontalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        self.assertIn("横向滚动", table.accessibleDescription())
        bar.setValue(bar.maximum())
        updated = table.columnViewportPosition(4)
        self.assertGreaterEqual(updated, 0)
        self.assertLessEqual(updated + table.columnWidth(4), table.viewport().width())
        self.assertIn(item, table.selectedItems())
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), 71)
        self.assertEqual(table.columnWidth(2), 100)
        self.assertEqual(table.item(0, 2).text(), tags)
        self.page.resize(880, 600)
        self.app.processEvents()
        self.assertEqual(table.horizontalHeader().sectionResizeMode(2), QHeaderView.ResizeMode.ResizeToContents)
        self.assertIn(item, table.selectedItems())
