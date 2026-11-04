"""Product detail presentation contracts; isolated values and no service calls."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace
import unittest

from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication, QDialog, QDialogButtonBox
from ui.Knowledge_ui import ProductDetailDialog


class ProductDetailVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_compact_editor_keeps_facts_and_draft_without_mutating_product(self):
        product = SimpleNamespace(goods_id=12345, goods_name="演示商品", extracted_content="原始知识")
        dialog = ProductDetailDialog(product)
        self.addCleanup(dialog.close)
        dialog.resize(440, 400)
        dialog.show()
        self.app.processEvents()
        self.assertEqual((dialog.width(), dialog.height()), (440, 400))
        self.assertIn("12345", dialog.product_id_label.text())
        self.assertEqual(dialog.content_edit.toPlainText(), "原始知识")
        dialog.name_edit.setText("修改后的名称")
        dialog.content_edit.setPlainText("待保存的知识")
        dialog.resize(700, 500)
        dialog.resize(440, 400)
        self.app.processEvents()
        self.assertEqual(dialog.get_data(), {"goods_name": "修改后的名称", "extracted_content": "待保存的知识"})
        box = dialog.findChild(QDialogButtonBox)
        self.assertLessEqual(box.mapTo(dialog, QPoint()).y() + box.height(), dialog.height())
        self.assertGreater(dialog.content_edit.height(), 90)
        box.button(QDialogButtonBox.StandardButton.Cancel).click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual((product.goods_name, product.extracted_content), ("演示商品", "原始知识"))

    def test_missing_optional_id_and_save_return_existing_fields(self):
        dialog = ProductDetailDialog(SimpleNamespace(goods_name="商品", extracted_content=None))
        self.addCleanup(dialog.close)
        self.assertEqual(dialog.get_data(), {"goods_name": "商品", "extracted_content": ""})
        dialog.content_edit.setPlainText("  新知识  ")
        dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Ok).click()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialog.get_data()["extracted_content"], "新知识")
