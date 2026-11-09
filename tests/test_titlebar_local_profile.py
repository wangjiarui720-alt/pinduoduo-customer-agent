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
        expiry = self.bar.findChild(QLabel, 'shell-user-expiry')
        self.assertIsNotNone(profile)
        self.assertIsNotNone(label)
        # d8e8e97 起可见身份 = 会员/本地模式两行芯片；完整状态文本退居隐藏
        # 载体（可被省略号化），但原始值必须原样保留。
        self.assertEqual(self.bar._user_status_raw, '本地工作台')
        self.assertIsNotNone(expiry)
        self.assertEqual(expiry.text(), '本地模式')
        self.assertEqual(profile.accessibleName(), '本地工作台，账户信息未接入')
        self.assertEqual(profile.toolTip(), '当前未接入工作台账户信息')
        for width in (900, 1100, 1440):
            with self.subTest(width=width):
                self.parent.resize(width, 75)
                self.bar.resize(width, 75)
                self.app.processEvents()
                # 窄窗身份芯片让位导航（>=1040 才显示），原始状态文本仍保留
                self.assertEqual(expiry.isVisible(), width >= 1040)
                self.assertEqual(self.bar._user_status_raw, '本地工作台')
                self.assertTrue(self.bar.closeBtn.isVisible())
        button = self.bar.shortcut_buttons['help']
        button.setEnabled(True)
        button.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(button, Qt.Key.Key_Space)
        self.parent.open_tool.assert_called_once_with('help')


if __name__ == '__main__':
    unittest.main()
