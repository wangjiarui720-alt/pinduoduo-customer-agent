"""The titlebar must not display a fabricated account identity."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QWidget
from ui.main_ui import VutideTitleBar


class TitlebarLocalProfileTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.parent = QWidget()
        self.parent.open_tool = Mock()
        self.bar = VutideTitleBar(self.parent)
        self.parent.show()
        self.parent.activateWindow()

    def tearDown(self):
        self.bar.close()
        self.parent.close()
        self.parent.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_local_workspace_identity_and_navigation_survive_resize(self):
        profile = self.bar.findChild(QWidget, 'main-shell-user')
        label = self.bar.findChild(QLabel, 'shell-user-label')
        self.assertIsNotNone(profile)
        self.assertIsNotNone(label)
        self.assertEqual(label.text(), '本地工作台')
        self.assertEqual(profile.accessibleName(), '本地工作台，账户信息未接入')
        self.assertEqual(profile.toolTip(), '当前未接入工作台账户信息')
        for width in (900, 1100, 1440):
            with self.subTest(width=width):
                self.parent.resize(width, 75)
                self.bar.resize(width, 75)
                self.app.processEvents()
                self.assertTrue(label.isVisible())
                self.assertEqual(label.text(), '本地工作台')
                self.assertTrue(self.bar.closeBtn.isVisible())
        button = self.bar.shortcut_buttons['help']
        button.setEnabled(True)
        button.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(button, Qt.Key.Key_Space)
        self.parent.open_tool.assert_called_once_with('help')


if __name__ == '__main__':
    unittest.main()
