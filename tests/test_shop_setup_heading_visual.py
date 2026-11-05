"""Setup heading layout with isolated callbacks and mock shop information."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtWidgets import QApplication, QFrame, QLabel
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


if __name__ == '__main__':
    unittest.main()
