"""Long learned points should remain readable without displacing the editor."""
import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication, QDialogButtonBox, QLabel
from ui.Knowledge_ui import ProductDetailDialog


class ProductPointsLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_long_points_leave_editor_and_actions_usable(self):
        points = ['测试卖点内容' * 10 for _ in range(30)]
        product = SimpleNamespace(goods_id='123', goods_name='测试商品',
                                  extracted_content='原始内容', learn_status='failed',
                                  selling_points=json.dumps(points, ensure_ascii=False))
        dialog = ProductDetailDialog(product)
        self.addCleanup(dialog.close)
        dialog.setFont(QFont('Microsoft YaHei UI', 9))
        dialog.resize(440, 400)
        dialog.show()
        self.app.processEvents()
        dialog.content_edit.setPlainText('未保存的草稿')
        self.assertGreaterEqual(dialog.name_edit.height(), dialog.name_edit.fontMetrics().height() + 12)
        self.assertGreaterEqual(dialog.content_edit.height(), 90)
        buttons = dialog.findChild(QDialogButtonBox)
        self.assertLessEqual(buttons.mapTo(dialog, QPoint()).y() + buttons.height(), dialog.height())
        self.assertEqual(dialog.content_edit.toPlainText(), '未保存的草稿')
        self.assertIn(points[-1], dialog.learn_points_label.toPlainText())
        self.assertEqual(dialog.learning_status_label.text(), '知识库学习状态：学习失败')
        self.assertIn('已保存的学习卖点', [label.text() for label in dialog.learn_points_frame.findChildren(QLabel)])
        bar = dialog.learn_points_scroll.verticalScrollBar()
        self.assertEqual(dialog.learn_points_scroll.accessibleName(), '学习卖点内容')
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum())
        self.assertEqual(bar.value(), bar.maximum())
        self.assertEqual(dialog.get_data()['extracted_content'], '未保存的草稿')

    def test_missing_points_stay_hidden_and_html_is_literal(self):
        empty = ProductDetailDialog(SimpleNamespace(goods_name='测试', extracted_content='', selling_points='[]'))
        self.addCleanup(empty.close)
        empty.show()
        self.app.processEvents()
        self.assertFalse(empty.learn_points_frame.isVisible())
        text = '<b>买家可见文本</b>'
        dialog = ProductDetailDialog(SimpleNamespace(goods_name='测试', extracted_content='',
                                                     selling_points=json.dumps([text], ensure_ascii=False)))
        self.addCleanup(dialog.close)
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.learn_points_frame.isVisible())
        self.assertEqual(dialog.learn_points_label.toPlainText(), text)
        self.assertTrue(dialog.learn_points_label.isReadOnly())

    def test_enlarging_dialog_expands_points_without_losing_draft(self):
        product = SimpleNamespace(goods_name='测试', extracted_content='原内容',
                                  selling_points=json.dumps(['卖点内容' * 80], ensure_ascii=False))
        dialog = ProductDetailDialog(product)
        self.addCleanup(dialog.close)
        dialog.resize(440, 400)
        dialog.show()
        self.app.processEvents()
        small_height = dialog.learn_points_scroll.height()
        dialog.content_edit.setPlainText('未保存草稿')
        dialog.resize(700, 800)
        self.app.processEvents()
        self.assertGreater(dialog.learn_points_scroll.height(), small_height)
        self.assertGreaterEqual(dialog.content_edit.height(), 90)
        self.assertEqual(dialog.content_edit.toPlainText(), '未保存草稿')
        dialog.resize(440, 400)
        self.app.processEvents()
        self.assertGreaterEqual(dialog.content_edit.height(), 90)
        self.assertEqual(dialog.content_edit.toPlainText(), '未保存草稿')

    def test_long_shop_name_elides_and_preserves_full_context(self):
        product = SimpleNamespace(goods_id='123', goods_name='测试', extracted_content='内容')
        dialog = ProductDetailDialog(product)
        self.addCleanup(dialog.close)
        name = '这是用于测试的很长店铺名称' * 6
        dialog.set_shop_context(name)
        dialog.resize(440, 400)
        dialog.show()
        self.app.processEvents()
        label = dialog.product_id_label
        self.assertTrue(label.text().endswith('…'))
        self.assertIn(name, label.accessibleName())
        self.assertIn(name, label.toolTip())
        self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()), label.width())

    def test_unbroken_learning_text_is_reachable_in_narrow_dialog(self):
        point = 'A' * 1200
        product = SimpleNamespace(goods_name='虚构商品', extracted_content='草稿',
                                  selling_points=json.dumps([point]))
        dialog = ProductDetailDialog(product)
        self.addCleanup(dialog.close)
        dialog.resize(440, 400)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.learn_points_scroll.horizontalScrollBar().maximum(), 0)
        bar = dialog.learn_points_scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum())
        self.assertEqual(bar.value(), bar.maximum())
        self.assertEqual(dialog.learn_points_label.toPlainText(), point)
        dialog.learn_points_label.selectAll()
        self.assertEqual(dialog.learn_points_label.textCursor().selectedText(), point)
        self.assertEqual(dialog.content_edit.toPlainText(), '草稿')

    def test_copy_feedback_with_long_points_keeps_editor_and_buttons_visible(self):
        previous_font = self.app.font()
        QFontDatabase.addApplicationFont(r'C:\Windows\Fonts\msyh.ttc')
        self.app.setFont(QFont('Microsoft YaHei UI', 9))
        self.addCleanup(self.app.setFont, previous_font)
        product = SimpleNamespace(goods_id='123', goods_name='虚构商品', extracted_content='草稿',
                                  selling_points=json.dumps(['卖点' * 600], ensure_ascii=False))
        dialog = ProductDetailDialog(product)
        self.addCleanup(dialog.close)
        dialog.setFont(QFont('Microsoft YaHei UI', 9))
        dialog.resize(440, 400)
        dialog.show()
        self.app.processEvents()
        clipboard = Mock()
        clipboard.text.return_value = '草稿'
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=clipboard):
            dialog.copy_content_button.click()
        self.app.processEvents()
        buttons = dialog.findChild(QDialogButtonBox)
        self.assertTrue(dialog.copy_status.isVisible())
        self.assertGreaterEqual(dialog.content_edit.height(), 90)
        self.assertLessEqual(dialog.name_label.geometry().bottom(), dialog.name_edit.geometry().top())
        self.assertLessEqual(dialog.name_edit.geometry().bottom(), dialog.product_id_label.geometry().top())
        self.assertLessEqual(buttons.mapTo(dialog, QPoint()).y() + buttons.height(), dialog.height())
        self.assertEqual(dialog.content_edit.toPlainText(), '草稿')
