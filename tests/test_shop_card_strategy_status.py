"""A shop card must not invent the store's fallback strategy."""
import os
import unittest

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from ui.native_reception import _ShopCard


class ShopCardStrategyStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_supported_platform_does_not_claim_unread_strategy(self):
        for verified, ai, duty, reception in (
                (True, True, True, '值班中'),
                (True, False, False, '接待已暂停'),
                (False, True, False, '接收待核验'),
                (False, False, False, '结果待核验')):
            with self.subTest(verified=verified, ai=ai, duty=duty, reception=reception):
                card = _ShopCard(QIcon(), '模拟店铺', verified, '', duty,
                                 ai_enabled=ai, reception_state=reception, auto_supported=True)
                try:
                    tag = card.findChild(QLabel, 'receptionCardStrategyState')
                    self.assertEqual(tag.text(), '策略待核验')
                    self.assertEqual(tag.accessibleName(), '策略待核验')
                    self.assertIn('未读取具体策略', tag.toolTip())
                    self.assertIn('不代表自动接待已开启', tag.toolTip())
                    self.assertEqual(card.findChild(QPushButton, 'receptionCardState').text(), reception)
                    self.assertEqual(card.toggle.isChecked(), ai)
                    self.assertFalse(card.toggle.isEnabled())
                    requests = QSignalSpy(card.manage_requested)
                    QTest.mouseClick(tag, Qt.MouseButton.LeftButton)
                    self.assertEqual(len(requests), 0)
                    self.assertEqual(card.toggle.isChecked(), ai)
                finally:
                    card.close()
                    card.deleteLater()

    def test_unsupported_platform_stays_manual(self):
        card = _ShopCard(QIcon(), '模拟店铺', False, '', False, auto_supported=False)
        try:
            tag = card.findChild(QLabel, 'receptionCardStrategyState')
            self.assertEqual(tag.text(), '人工接待')
            self.assertEqual(tag.accessibleName(), '人工接待')
            self.assertIn('消息需在平台页面人工回复', tag.toolTip())
            self.assertEqual(card.findChild(QPushButton, 'receptionCardState').text(), '仅人工接待')
        finally:
            card.close()
            card.deleteLater()


if __name__ == '__main__':
    unittest.main()
