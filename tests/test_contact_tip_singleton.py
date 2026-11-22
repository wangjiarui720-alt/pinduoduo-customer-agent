"""Contact help stays single without changing the current page or shops."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
from ui.main_ui import MainWindow


class ContactTipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.host = SimpleNamespace(
            titleBar=object(), navigationInterface=Mock(), logger=Mock())
        self.host.navigationInterface.isHidden.return_value = True

    def show(self):
        MainWindow.showQRCode(self.host)

    def test_repeat_opens_one_then_closed_tip_can_be_reopened(self):
        first, second = Mock(), Mock()
        first.isVisible.return_value = True
        with patch('ui.main_ui.TeachingTip.create', side_effect=[first, second]) as create:
            self.show()
            self.show()
            self.assertEqual(create.call_count, 1)
            first.raise_.assert_called_once()
            first.isVisible.return_value = False
            self.show()
            self.assertEqual(create.call_count, 2)
            self.assertIs(create.call_args.kwargs['target'], self.host.titleBar)

    def test_deleted_tip_and_reentrant_creation_are_safe(self):
        dead = Mock()
        dead.isVisible.side_effect = RuntimeError('deleted Qt object')
        self.host._contact_tip = dead
        tip = Mock()
        def create(**kwargs):
            self.show()
            return tip
        with patch('ui.main_ui.TeachingTip.create', side_effect=create) as factory:
            self.show()
            factory.assert_called_once()
            self.assertIs(self.host._contact_tip, tip)
            self.assertFalse(self.host._contact_tip_creating)

    def test_switching_shell_reanchors_without_stacking(self):
        first, second = Mock(), Mock()
        first.isVisible.return_value = True
        with patch('ui.main_ui.TeachingTip.create', side_effect=[first, second]) as create:
            self.show()
            self.host.navigationInterface.isHidden.return_value = False
            self.show()
            first.close.assert_called_once()
            self.assertEqual(create.call_count, 2)
            self.assertIs(create.call_args.kwargs['target'], self.host.navigationInterface)
            self.assertIs(self.host._contact_tip, second)

    def test_real_tip_reuses_visible_widget_and_reopens_after_close(self):
        app = self.app
        host = QWidget()
        host.titleBar = QWidget(host)
        host.navigationInterface = QWidget(host)
        host.navigationInterface.hide()
        host.logger = Mock()
        host.show()
        self.addCleanup(host.close)
        MainWindow.showQRCode(host)
        first = host._contact_tip
        self.assertTrue(first.isVisible())
        MainWindow.showQRCode(host)
        self.assertIs(host._contact_tip, first)
        first.close()
        QTest.qWait(250)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.processEvents()
        MainWindow.showQRCode(host)
        self.assertIsNot(host._contact_tip, first)
        self.assertTrue(host._contact_tip.isVisible())

    def test_real_tip_reanchors_when_navigation_is_opened(self):
        host = QWidget()
        host.titleBar = QWidget(host)
        host.navigationInterface = QWidget(host)
        host.navigationInterface.hide()
        host.logger = Mock()
        host.show()
        self.addCleanup(host.close)
        MainWindow.showQRCode(host)
        first = host._contact_tip
        self.assertTrue(first.isVisible())
        host.navigationInterface.show()
        MainWindow.showQRCode(host)
        second = host._contact_tip
        self.assertIsNot(first, second)
        self.assertFalse(first.isVisible())
        self.assertTrue(second.isVisible())
        self.assertIs(second.target, host.navigationInterface)
        MainWindow.showQRCode(host)
        self.assertIs(host._contact_tip, second)
