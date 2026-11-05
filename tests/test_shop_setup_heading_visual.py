"""Setup heading layout with isolated callbacks and mock shop information."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtWidgets import QApplication, QFrame, QLabel
from PyQt6.QtCore import Qt, QRect
from ui.reception_shop_setup import ReceptionShopSetupDialog


class SetupHeadingVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_heading_wraps_and_draft_survives_resize_and_step_navigation(self):
        name = '模拟店铺名称用于测试换行' * 8
        save, copy = Mock(return_value=True), Mock(return_value=True)
        dialog = ReceptionShopSetupDialog(name, {'reply_style': '简短自然'}, save, copy_callback=copy)
        self.addCleanup(dialog.close)
        dialog.show()
        dialog.controls['origins'].setPlainText('模拟仓库')
        for width in (720, 1100):
            with self.subTest(width=width):
                dialog.resize(width, 680)
                self.app.processEvents()
                label = dialog.findChild(QLabel, 'setup-shop-label')
                bar = dialog.findChild(QFrame, 'setup-heading-bar')
                self.assertEqual(label.text(), name)
                self.assertTrue(label.wordWrap())
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                point = label.mapTo(bar, label.rect().topLeft())
                self.assertTrue(bar.rect().contains(point + label.rect().bottomRight()))
                self.assertEqual(len(dialog.step_buttons), 6)
                dialog.set_step(2)
                dialog.set_step(5)
                self.assertEqual(dialog.controls['origins'].toPlainText(), '模拟仓库')
                self.assertTrue(dialog.save_button.isVisible())
                self.assertFalse(dialog.copy_settings())
                save.assert_not_called()
                copy.assert_not_called()
        self.assertTrue(dialog.save())
        save.assert_called_once()
        self.assertEqual(save.call_args.args[0]['origins'], ['模拟仓库'])

    def test_unbroken_plain_shop_name_wraps_at_compact_width_and_saves(self):
        for name in ('W' * 47, '模拟店铺名称' * 20, '<b>' + 'W' * 47 + '</b>'):
            with self.subTest(name=name):
                save = Mock(return_value=True)
                dialog = ReceptionShopSetupDialog(name, {'reply_style': '简短自然'}, save)
                try:
                    dialog.resize(720, 480)
                    dialog.show()
                    label = dialog.findChild(QLabel, 'setup-shop-label')
                    dialog.controls['origins'].setPlainText('模拟仓库')
                    for width in (720, 1100, 720):
                        dialog.resize(width, 480)
                        self.app.processEvents()
                        self.app.processEvents()
                        self.assertEqual(dialog.width(), width)
                        self.assertEqual(label.text(), name)
                        self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)
                        self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                        if width == 720 and name == 'W' * 47:
                            self.assertGreater(label.fontMetrics().horizontalAdvance(name), label.width())
                            self.assertGreater(label.height(), label.fontMetrics().height())
                        self.assertEqual(len(dialog.step_buttons), 6)
                        self.assertEqual(dialog.controls['origins'].toPlainText(), '模拟仓库')
                    label.setStyleSheet('font-size:18px;color:#2C3E50')
                    self.app.processEvents()
                    self.app.processEvents()
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
                    dialog.set_step(5)
                    self.app.processEvents()
                    self.assertTrue(dialog.save_button.isVisible())
                    bar = dialog.findChild(QFrame, 'setup-heading-bar')
                    label_rect = QRect(label.mapTo(bar, label.rect().topLeft()), label.size())
                    self.assertTrue(bar.rect().contains(label_rect))
                    save_rect = QRect(dialog.save_button.mapTo(dialog, dialog.save_button.rect().topLeft()),
                                      dialog.save_button.size())
                    self.assertTrue(dialog.rect().contains(save_rect))
                    dialog.save_button.click()
                    save.assert_called_once()
                    self.assertEqual(save.call_args.args[0]['origins'], ['模拟仓库'])
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
