"""Keyword controls remain usable in compact windows without touching real data."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication
from qfluentwidgets import PushButton

from ui.keyword_ui import KeywordManagerWidget


class KeywordCompactLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.loader = patch.object(KeywordManagerWidget, "loadKeywordsFromDB")
        self.loader.start()
        self.widget = KeywordManagerWidget()
        for index in range(20):
            self.widget.table_widget.addKeyword(f"关键词 {index}")

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()
        self.loader.stop()

    def test_compact_widths_keep_controls_visible_and_table_scrollable(self):
        for width in (320, 480, 800):
            with self.subTest(width=width):
                self.widget.resize(width, 400)
                self.widget.show()
                self.app.processEvents()
                self.assertEqual(self.widget.width(), width)
                for button in (self.widget.add_btn, self.widget.import_btn):
                    point = button.mapTo(self.widget, button.rect().topLeft())
                    self.assertTrue(self.widget.rect().contains(point))
                    self.assertTrue(self.widget.rect().contains(point + button.rect().bottomRight()))
                table = self.widget.table_widget
                self.assertGreater(table.verticalScrollBar().maximum(), 0)
                action = table.cellWidget(0, 1)
                for button in action.findChildren(PushButton):
                    point = button.mapTo(table.viewport(), button.rect().topLeft())
                    self.assertTrue(table.viewport().rect().contains(point))
                    self.assertTrue(table.viewport().rect().contains(point + button.rect().bottomRight()))

    def test_action_buttons_emit_original_keyword(self):
        self.widget.resize(320, 400)
        self.widget.show()
        self.app.processEvents()
        table = self.widget.table_widget
        # Disconnect the manager's dialog handlers; signal payloads are tested directly.
        table.edit_clicked.disconnect()
        table.delete_clicked.disconnect()
        edit_spy, delete_spy = QSignalSpy(table.edit_clicked), QSignalSpy(table.delete_clicked)
        buttons = {button.text(): button for button in table.cellWidget(0, 1).findChildren(PushButton)}
        QTest.mouseClick(buttons["编辑"], Qt.MouseButton.LeftButton)
        QTest.mouseClick(buttons["删除"], Qt.MouseButton.LeftButton)
        self.assertEqual(list(edit_spy), [["关键词 0"]])
        self.assertEqual(list(delete_spy), [["关键词 0"]])


if __name__ == "__main__":
    unittest.main()
