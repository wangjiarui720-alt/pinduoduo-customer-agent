"""Keyboard shortcuts must not silently select a store-status filter."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtTest import QTest

import tests.test_reception_initial_filter as fixture


class ReceptionFilterKeyModifiersTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ReceptionInitialFilterTests.setUpClass()

    def setUp(self):
        self.harness = fixture.ReceptionInitialFilterTests(
            'test_empty_startup_then_verified_shop_chooses_nonempty_tab_once')
        self.harness.setUp()
        self.addCleanup(self.harness.tearDown)
        self.ui = self.harness.ui
        self.ui.session_filter.setFocus()

    def test_modified_shortcuts_do_not_block_later_initial_selection(self):
        tab = self.ui.session_filter
        for key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            for modifier in (Qt.KeyboardModifier.ControlModifier,
                             Qt.KeyboardModifier.ShiftModifier,
                             Qt.KeyboardModifier.AltModifier,
                             Qt.KeyboardModifier.MetaModifier,
                             Qt.KeyboardModifier.GroupSwitchModifier):
                with self.subTest(key=key, modifier=modifier):
                    QTest.keyClick(tab, key, modifier)
                    self.assertFalse(self.ui._auto_filter_done)
                    self.assertEqual(self.harness.selected(), 'pending')
        self.harness.registry.create('douyin', '模拟店')
        with patch.object(self.ui, '_session_flags', return_value=self.harness.flags()):
            self.ui.refresh_sessions()
        self.assertEqual(self.harness.selected(), 'verified')
        self.assertEqual(self.ui.shop_list.count(), 2)

    def test_unmodified_activation_and_keypad_enter_remain_explicit(self):
        tab = self.ui.session_filter
        for key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            with self.subTest(key=key):
                self.ui._auto_filter_done = False
                QTest.keyClick(tab, key)
                self.assertTrue(self.ui._auto_filter_done)
        self.ui._auto_filter_done = False
        keypad_enter = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Enter,
                                 Qt.KeyboardModifier.KeypadModifier)
        QCoreApplication.sendEvent(tab, keypad_enter)
        self.assertTrue(self.ui._auto_filter_done)


if __name__ == '__main__':
    unittest.main()
