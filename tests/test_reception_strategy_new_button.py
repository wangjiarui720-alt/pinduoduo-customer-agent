"""Visual and keyboard checks use isolated rule data, never a real shop."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from core.reception_reply_strategies import ReceptionReplyStrategyStore
from ui.reception_strategy_editor import ReceptionStrategyEditorUI


class StrategyNewButtonTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'rules.json'
        self.store = ReceptionReplyStrategyStore(self.path)
        self.host = SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: []))
        self.ui = ReceptionStrategyEditorUI(self.host, store=self.store)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()

    def test_wide_and_narrow_button_is_visible_blue_and_disabled_is_muted(self):
        self.ui.show()
        for width in (480, 1100):
            with self.subTest(width=width):
                self.ui.resize(width, 700)
                self.app.processEvents()
                button = self.ui.new_button
                self.assertTrue(button.isVisible())
                self.assertLessEqual(button.mapTo(self.ui, button.rect().topRight()).x(), self.ui.width())
                normal = button.grab().toImage().pixelColor(8, button.height() // 2)
                self.assertGreater(normal.blue(), normal.red() + 90)
                button.setEnabled(False)
                self.app.processEvents()
                disabled = button.grab().toImage().pixelColor(8, button.height() // 2)
                self.assertLess(abs(disabled.blue() - disabled.red()), 40)
                self.assertNotEqual(normal, disabled)
                button.setEnabled(True)

    def test_keyboard_focus_and_activation_do_not_write_rules(self):
        self.ui.resize(900, 700)
        self.ui.show()
        self.ui.activateWindow()
        self.ui.new_button.setFocus(Qt.FocusReason.TabFocusReason)
        self.app.processEvents()
        self.assertTrue(self.ui.new_button.hasFocus())
        self.assertIs(self.ui.content_stack.currentWidget(), self.ui.overview)
        QTest.keyClick(self.ui.new_button, Qt.Key.Key_Space)
        self.assertIsNot(self.ui.content_stack.currentWidget(), self.ui.overview)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.ui.enabled_check.isChecked())


if __name__ == '__main__':
    unittest.main()
