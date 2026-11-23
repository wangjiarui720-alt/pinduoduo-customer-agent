"""Keyboard group focus must survive list refresh without switching stores."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from tests import test_native_reception as fixtures


class ShopGroupFocusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.NativeReceptionTests.setUp(self)
        self.ui.open_session(self.a['session_id'])
        self.ui.resize(850, 650)
        self.ui.show()
        self.ui.activateWindow()
        self.app.processEvents()

    def tearDown(self):
        fixtures.NativeReceptionTests.tearDown(self)

    def group(self, platform):
        for row in range(self.ui.shop_list.count()):
            item = self.ui.shop_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == 'group:' + platform:
                return item
        return None

    def test_refresh_preserves_keyboard_group_and_existing_shop(self):
        sid = self.ui.current_session_id
        page = self.ui.pages.currentWidget()
        self.ui.draft_text.setPlainText('原店草稿')
        self.ui.shop_list.setFocus()
        self.ui.shop_list.setCurrentItem(self.group('douyin'))
        self.assertTrue(self.ui.shop_list.hasFocus())
        with patch.object(self.ui, 'open_session') as open_page:
            self.ui.refresh_sessions()
            self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), 'group:douyin')
            QTest.keyClick(self.ui.shop_list, Qt.Key.Key_Return)
            open_page.assert_not_called()
        self.assertIn('douyin', self.ui._collapsed_platforms)
        self.assertEqual(self.ui.current_session_id, sid)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.draft_text.toPlainText(), '原店草稿')

    def test_disappearing_group_falls_back_to_open_store(self):
        self.ui.shop_list.setFocus()
        self.ui.shop_list.setCurrentItem(self.group('douyin'))
        with patch.object(self.registry, 'list_sessions', return_value=[self.a]):
            self.ui.refresh_sessions()
        self.assertIsNone(self.group('douyin'))
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), self.a['session_id'])

    def test_disappearing_group_fallback_rejects_changed_selection_epoch(self):
        self.ui.shop_list.setFocus()
        self.ui.shop_list.setCurrentItem(self.group('douyin'))
        page = self.ui.pages.currentWidget()
        original = self.ui.shop_list.setItemWidget
        changed = False

        def reenter(item, widget):
            nonlocal changed
            original(item, widget)
            if not changed and item.data(Qt.ItemDataRole.UserRole) == self.a['session_id']:
                changed = True
                self.ui._shop_card_menu_epoch += 1

        with patch.object(self.registry, 'list_sessions', return_value=[self.a]), \
             patch.object(self.ui.shop_list, 'setItemWidget', side_effect=reenter):
            self.ui.refresh_sessions()
        self.assertTrue(changed)
        self.assertIsNone(self.ui.shop_list.currentItem())
        self.assertEqual(self.ui.current_session_id, self.a['session_id'])
        self.assertIs(self.ui.pages.currentWidget(), page)

    def test_focus_elsewhere_does_not_restore_group(self):
        self.ui.shop_list.setFocus()
        self.ui.shop_list.setCurrentItem(self.group('douyin'))
        self.ui.search.setFocus()
        self.assertTrue(self.ui.search.hasFocus())
        # 签名优化（131 轮切店卡顿修复）后，无状态变化的 refresh 跳过重建；
        # 本用例验证的是重建时的选择恢复协议，显式作废签名强制走重建。
        self.ui._shop_list_signature = None
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), self.a['session_id'])
        self.assertTrue(self.ui.search.hasFocus())

    def test_synchronous_selection_during_read_is_not_overwritten(self):
        self.ui.shop_list.setFocus()
        self.ui.shop_list.setCurrentItem(self.group('douyin'))
        original = self.registry.list_sessions
        entered = False

        def reenter(*args, **kwargs):
            nonlocal entered
            if not entered:
                entered = True
                item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                            if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.b['session_id'])
                self.ui.shop_list.setCurrentItem(item)
            return original(*args, **kwargs)

        with patch.object(self.registry, 'list_sessions', side_effect=reenter):
            self.ui.refresh_sessions()
        self.assertEqual(self.ui.current_session_id, self.b['session_id'])
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), self.b['session_id'])

    def test_selection_of_open_store_during_rebuild_wins_over_old_group(self):
        self.ui.shop_list.setFocus()
        self.ui.shop_list.setCurrentItem(self.group('douyin'))
        selected_sid = self.ui.current_session_id
        page = self.ui.pages.currentWidget()
        self.ui.draft_text.setPlainText('保持原店草稿')
        original = self.ui.shop_list.setItemWidget
        selected = False

        def reenter(item, widget):
            nonlocal selected
            original(item, widget)
            if not selected and item.data(Qt.ItemDataRole.UserRole) == selected_sid:
                selected = True
                self.ui.shop_list.setCurrentItem(item)

        with patch.object(self.ui.shop_list, 'setItemWidget', side_effect=reenter):
            self.ui._shop_list_signature = None
            self.ui.refresh_sessions()
        self.assertTrue(selected)
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), selected_sid)
        self.assertEqual(self.ui.current_session_id, selected_sid)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.draft_text.toPlainText(), '保持原店草稿')

    def test_other_store_selection_during_blocked_rebuild_does_not_mislabel_page(self):
        self.ui.shop_list.setFocus()
        self.ui.shop_list.setCurrentItem(self.group('douyin'))
        selected_sid = self.ui.current_session_id
        page = self.ui.pages.currentWidget()
        self.ui.draft_text.setPlainText('保持原店草稿')
        original = self.ui.shop_list.setItemWidget
        selected = False

        def reenter(item, widget):
            nonlocal selected
            original(item, widget)
            if not selected and item.data(Qt.ItemDataRole.UserRole) == self.b['session_id']:
                selected = True
                self.ui.shop_list.setCurrentItem(item)

        with patch.object(self.ui.shop_list, 'setItemWidget', side_effect=reenter):
            self.ui._shop_list_signature = None
            self.ui.refresh_sessions()
        self.assertTrue(selected)
        self.assertEqual(self.ui.current_session_id, selected_sid)
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), selected_sid)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.draft_text.toPlainText(), '保持原店草稿')

    def test_reentrant_store_switch_during_group_restore_wins(self):
        self.ui.shop_list.setFocus()
        self.ui.shop_list.setCurrentItem(self.group('douyin'))
        model = self.ui.shop_list.selectionModel()
        fired = False

        def reenter(current, _previous):
            nonlocal fired
            if not fired and current.data(Qt.ItemDataRole.UserRole) == 'group:douyin':
                fired = True
                self.ui.open_session(self.b['session_id'])

        model.currentChanged.connect(reenter)
        try:
            self.ui._shop_list_signature = None
            self.ui.refresh_sessions()
        finally:
            model.currentChanged.disconnect(reenter)
        self.assertTrue(fired)
        self.assertEqual(self.ui.current_session_id, self.b['session_id'])
        self.assertIs(self.ui.pages.currentWidget(), self.ui.browsers[self.b['session_id']])
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), self.b['session_id'])

    def test_scroll_position_stays_when_group_is_retained(self):
        for i in range(10):
            self.registry.create('pinduoduo', f'模拟店{i}')
        self.ui.refresh_sessions()
        self.ui.shop_list.setFocus()
        self.ui.shop_list.setCurrentItem(self.group('pinduoduo'))
        bar = self.ui.shop_list.verticalScrollBar()
        bar.setValue(min(100, bar.maximum()))
        before = bar.value()
        self.ui.refresh_sessions()
        self.assertEqual(bar.value(), before)
        self.assertEqual(self.ui.shop_list.currentItem().data(Qt.ItemDataRole.UserRole), 'group:pinduoduo')


if __name__ == '__main__':
    unittest.main()
