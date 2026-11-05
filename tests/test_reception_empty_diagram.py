"""Static empty-page illustration, isolated from store and platform state."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QRectF
from PyQt6.QtWidgets import QApplication, QLabel
from ui.reception_empty import ReceptionEmptyPage


class ReceptionEmptyDiagramTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_responsive_illustration_and_existing_add_action(self):
        action = Mock()
        page = ReceptionEmptyPage(action)
        self.addCleanup(page.close)
        for width in (320, 850):
            with self.subTest(width=width):
                page.resize(width, 540)
                page.show()
                self.app.processEvents()
                diagram = page.diagram
                pills = diagram._decorative_pills()
                if width == 320:
                    self.assertEqual(pills, ())
                else:
                    self.assertEqual([p[1] for p in pills], ['AI 匹配', '知识库'])
                    center = diagram.width() / 2
                    blocks = (QRectF(center - 65, 14, 130, 130),
                              QRectF(max(8, center - 210), 64, 74, 34),
                              QRectF(min(diagram.width() - 82, center + 130), 64, 74, 34))
                    for rect, _label, _color in pills:
                        self.assertTrue(QRectF(diagram.rect()).contains(rect))
                        self.assertFalse(any(rect.intersects(block) for block in blocks))
                    self.assertFalse(pills[0][0].intersects(pills[1][0]))
                self.assertIn('示意图', diagram.accessibleName())
                self.assertIn('不表示接待状态', diagram.accessibleName())
                texts = ' '.join(label.text() for label in page.findChildren(QLabel))
                self.assertIn('失效后需要重新登录', texts)
                self.assertNotIn('在线', texts)
                self.assertTrue(page.add_button.isVisible())
        page.add_button.click()
        action.assert_called_once_with(False)


if __name__ == '__main__':
    unittest.main()
