"""Exercise the shop status tabs with isolated fake sessions and real Qt."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.native_reception import NativeReceptionUI


class ReceptionInitialFilterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / 'sessions.json')
        self.ui = NativeReceptionUI(registry=self.registry, enable_auto_reply=False,
                                    enable_identity_probe=False, import_legacy=False)
        self.ui.resize(900, 650)
        self.ui.show()
        self.app.processEvents()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.folder.cleanup()

    def selected(self):
        tab = self.ui.session_filter
        return tab.tabData(tab.currentIndex())

    @staticmethod
    def flags(*, duty=False, verified=True, pending=False):
        return {'duty': duty, 'verified': verified, 'pending': pending,
                'observing': False, 'login_required': False}

    def test_empty_startup_then_verified_shop_chooses_nonempty_tab_once(self):
        self.assertEqual(self.selected(), 'pending')
        self.assertFalse(self.ui._auto_filter_done)
        self.registry.create('douyin', '测试店')
        with patch.object(self.ui, '_session_flags', return_value=self.flags()):
            self.ui.refresh_sessions()
        self.assertEqual(self.selected(), 'verified')
        self.assertEqual(self.ui.shop_list.count(), 2)  # platform heading + shop
        with patch.object(self.ui, '_session_flags', return_value=self.flags(duty=True)):
            self.ui.refresh_sessions()
        self.assertEqual(self.selected(), 'verified')

    def test_first_usable_duty_is_preferred_over_verified(self):
        self.registry.create('douyin', '测试店')
        with patch.object(self.ui, '_session_flags', return_value=self.flags(duty=True)):
            self.ui.refresh_sessions()
        self.assertEqual(self.selected(), 'duty')

    def test_loading_shop_can_later_autoselect_verified(self):
        self.registry.create('douyin', '测试店')
        with patch.object(self.ui, '_session_flags', return_value=self.flags(verified=False, pending=True)):
            self.ui.refresh_sessions()
        self.assertEqual(self.selected(), 'pending')
        self.assertFalse(self.ui._auto_filter_done)
        with patch.object(self.ui, '_session_flags', return_value=self.flags()):
            self.ui.refresh_sessions()
        self.assertEqual(self.selected(), 'verified')

    def test_clicking_already_selected_pending_preserves_explicit_choice(self):
        tab = self.ui.session_filter
        self.assertEqual(self.selected(), 'pending')
        QTest.mouseClick(tab, Qt.MouseButton.LeftButton, pos=tab.tabRect(2).center())
        self.assertTrue(self.ui._auto_filter_done)
        self.registry.create('douyin', '测试店')
        with patch.object(self.ui, '_session_flags', return_value=self.flags(duty=True)):
            self.ui.refresh_sessions()
        self.assertEqual(self.selected(), 'pending')
        self.assertEqual(self.ui.shop_list.count(), 0)

    def test_mouse_choice_of_verified_wins_over_available_duty(self):
        self.registry.create('douyin', '测试店')
        tab = self.ui.session_filter
        with patch.object(self.ui, '_session_flags', return_value=self.flags(duty=True)):
            QTest.mouseClick(tab, Qt.MouseButton.LeftButton, pos=tab.tabRect(1).center())
            self.ui.refresh_sessions()
        self.assertEqual(self.selected(), 'verified')

    def test_keyboard_activation_of_current_tab_is_explicit(self):
        tab = self.ui.session_filter
        tab.setFocus()
        for key in (Qt.Key.Key_Space, Qt.Key.Key_Return, Qt.Key.Key_Enter):
            with self.subTest(key=key):
                self.ui._auto_filter_done = False
                QTest.keyClick(tab, key)
                self.assertTrue(self.ui._auto_filter_done)
        self.registry.create('douyin', '测试店')
        with patch.object(self.ui, '_session_flags', return_value=self.flags(duty=True)):
            self.ui.refresh_sessions()
        self.assertEqual(self.selected(), 'pending')

    def test_keyboard_choice_survives_background_duty_and_preserves_draft(self):
        session = self.registry.create('douyin', '测试店')
        self.ui.current_session_id = session['session_id']
        self.ui.draft_text.setPlainText('未发送草稿')
        current_page = self.ui.pages.currentWidget()
        tab = self.ui.session_filter
        tab.setFocus()
        with patch.object(self.ui, '_session_flags', return_value=self.flags()):
            QTest.keyClick(tab, Qt.Key.Key_Left)  # pending -> verified
        self.assertEqual(self.selected(), 'verified')
        with patch.object(self.ui, '_session_flags', return_value=self.flags(duty=True)):
            self.ui.refresh_sessions()
        self.assertEqual(self.selected(), 'verified')
        self.assertEqual(self.ui.current_session_id, session['session_id'])
        self.assertEqual(self.ui.draft_text.toPlainText(), '未发送草稿')
        self.assertIs(self.ui.pages.currentWidget(), current_page)

    def test_new_shop_navigation_explicitly_keeps_pending_filter(self):
        self.ui.search.setText('旧搜索')
        with patch.object(self.ui, '_session_flags', return_value=self.flags(duty=True)), \
                patch.object(self.ui, 'open_session') as open_session:
            session = self.ui.create_shop('douyin', '新增店')
            self.assertEqual(self.selected(), 'pending')
            self.ui.refresh_sessions()
        self.assertTrue(self.ui._auto_filter_done)
        self.assertEqual(self.selected(), 'pending')
        self.assertEqual(self.ui.search.text(), '')
        open_session.assert_called_once_with(session['session_id'])

    def test_background_refresh_keeps_list_scroll_position(self):
        for i in range(14):
            self.registry.create('douyin', f'测试店{i}')
        with patch.object(self.ui, '_session_flags', return_value=self.flags()):
            self.ui.session_filter.setCurrentIndex(1)
            self.ui.shop_list.verticalScrollBar().setValue(5)
            previous = self.ui.shop_list.verticalScrollBar().value()
            self.assertGreater(previous, 0)
            self.ui.refresh_sessions()
        self.assertEqual(self.ui.shop_list.verticalScrollBar().value(), previous)


if __name__ == '__main__':
    unittest.main()
