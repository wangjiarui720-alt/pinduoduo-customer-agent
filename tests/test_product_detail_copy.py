"""Product knowledge copy is an explicit, unsaved local UI action."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import Qt, QPoint
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QDialogButtonBox
from ui.Knowledge_ui import ProductDetailDialog


class ProductDetailCopyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.product = SimpleNamespace(goods_id=123, goods_name='商品', extracted_content='原始内容')
        self.dialog = ProductDetailDialog(self.product)
        self.dialog.show()
        self.app.processEvents()

    def tearDown(self):
        self.dialog.close()
        self.dialog.deleteLater()
        self.app.processEvents()

    def test_copy_current_draft_by_keyboard_then_cancel_does_not_save(self):
        self.dialog.content_edit.setPlainText('  草稿\n第二行  ')
        clipboard = Mock()
        clipboard.text.return_value = '  草稿\n第二行  '
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=clipboard):
            self.dialog.copy_content_button.setFocus()
            QTest.keyClick(self.dialog.copy_content_button, Qt.Key.Key_Space)
        clipboard.setText.assert_called_once_with('  草稿\n第二行  ')
        self.assertIn('未保存', self.dialog.copy_status.text())
        self.dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Cancel).click()
        self.assertEqual(self.dialog.result(), QDialog.DialogCode.Rejected)
        self.assertEqual(self.product.extracted_content, '原始内容')

    def test_copy_original_empty_and_failure_keep_draft(self):
        clipboard = Mock()
        clipboard.text.return_value = '原始内容'
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=clipboard):
            self.dialog.copy_content_button.click()
        clipboard.setText.assert_called_once_with('原始内容')
        self.dialog.content_edit.setPlainText('  \n ')
        clipboard.reset_mock()
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=clipboard):
            self.dialog.copy_content_button.click()
        clipboard.setText.assert_not_called()
        self.assertIn('剪贴板未改变', self.dialog.copy_status.text())
        self.dialog.content_edit.setPlainText('草稿内容')
        clipboard.setText.side_effect = RuntimeError('unavailable')
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=clipboard):
            self.dialog.copy_content_button.click()
        self.assertIn('复制失败', self.dialog.copy_status.text())
        self.assertEqual(self.dialog.content_edit.toPlainText(), '草稿内容')

    def test_unconfirmed_clipboard_write_does_not_claim_success(self):
        clipboard = Mock()
        clipboard.text.return_value = '其他内容'
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=clipboard):
            self.dialog.copy_content_button.click()
        self.assertIn('未确认', self.dialog.copy_status.text())

    def test_copy_controls_fit_compact_and_regular_widths(self):
        self.dialog.content_edit.setPlainText('')
        self.dialog.copy_content_button.click()
        for width in (440, 500, 700):
            with self.subTest(width=width):
                self.dialog.resize(width, 400)
                self.app.processEvents()
                button = self.dialog.copy_content_button
                pos = button.mapTo(self.dialog, QPoint())
                self.assertGreaterEqual(pos.x(), 0)
                self.assertLessEqual(pos.x() + button.width(), self.dialog.width())
                self.assertGreater(self.dialog.content_edit.height(), 90)
                box = self.dialog.findChild(QDialogButtonBox)
                self.assertLessEqual(box.mapTo(self.dialog, QPoint()).y() + box.height(), self.dialog.height())


if __name__ == '__main__':
    unittest.main()
