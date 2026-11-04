"""Offline responsive help navigation; no account or service access."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication, QPushButton, QWidget
from ui.reception_help import ReceptionHelpUI, SECTIONS


class ReceptionHelpCompactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = QWidget()
        self.host.setFixedSize(400, 300)
        self.page = ReceptionHelpUI(self.host)
        self.page.setGeometry(0, 0, 400, 300)
        self.host.show()
        self.app.processEvents()

    def tearDown(self):
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()

    def test_compact_directory_preserves_all_sections_and_anchor_navigation(self):
        self.assertTrue(self.page.compact_directory.isVisible())
        self.assertFalse(self.page.directory_scroll.isVisible())
        self.assertGreaterEqual(self.page.document.width(), 300)
        self.assertEqual(self.page.compact_directory.count(), len(SECTIONS))
        with patch.object(self.page.document, 'scrollToAnchor') as scroll:
            self.page.compact_directory.activated.emit(5)
            scroll.assert_called_once_with('chapter-5')
        self.page.document.verticalScrollBar().setValue(0)
        self.page.compact_directory.activated.emit(5)
        self.app.processEvents()
        self.assertGreater(self.page.document.verticalScrollBar().value(), 0)
        returned = []
        self.page.return_requested.connect(lambda: returned.append(True))
        self.page.back_button.click()
        self.assertEqual(returned, [True])
        for name, _ in SECTIONS:
            self.assertIn(name, self.page.document.toPlainText())

    def test_wide_and_short_window_keeps_directory_scrollable(self):
        self.host.setFixedSize(800, 300)
        self.page.setGeometry(0, 0, 800, 300)
        self.app.processEvents()
        self.assertFalse(self.page.compact_directory.isVisible())
        self.assertTrue(self.page.directory_scroll.isVisible())
        self.assertGreater(self.page.directory_scroll.verticalScrollBar().maximum(), 0)
        buttons = [b for b in self.page.directory_scroll.findChildren(QPushButton) if b.text().startswith('06')]
        self.assertEqual(len(buttons), 1)
        self.page.directory_scroll.ensureWidgetVisible(buttons[0])
        with patch.object(self.page.document, 'scrollToAnchor') as scroll:
            buttons[0].click()
            scroll.assert_called_once_with('chapter-5')


if __name__ == '__main__':
    unittest.main()
