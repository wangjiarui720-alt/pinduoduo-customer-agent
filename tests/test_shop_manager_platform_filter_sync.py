"""Platform choices follow the existing host registry without changing scope."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

from PyQt6 import sip
from PyQt6.QtCore import Qt, QSignalBlocker, QEvent
from PyQt6.QtGui import QHelpEvent, QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QPushButton
from core.embedded_sessions import EmbeddedSessionRegistry
from tests import test_reception_shop_manager as fixture


KEY = 'web_1234567890abcdef1234567890abcdef'
EXTRA = {KEY: {'name': '示例平台', 'entry_url': 'https://merchant.example.com/chat'}}


def plain_tooltip(value):
    document = QTextDocument()
    document.setHtml(value)
    return document.toPlainText()


class PlatformFilterSyncTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ReceptionShopManagerTests.setUpClass()
        cls.app = fixture.ReceptionShopManagerTests.app

    def setUp(self):
        self.fx = fixture.ReceptionShopManagerTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui = self.fx.ui
        self.host = self.fx.host

    def replace_registry(self, platforms=None):
        old = self.host.registry
        new = EmbeddedSessionRegistry(path=old.path, profile_root=old.profile_root, platforms=platforms)
        self.host.registry = new
        return new

    def test_long_platform_tooltips_follow_selection_rename_and_deferred_popup(self):
        key_a, key_b = 'web_' + 'a' * 32, 'web_' + 'b' * 32
        prefix = '相同平台名称' * 8
        first, second, renamed = prefix + '甲', prefix + '乙', prefix + '新乙'
        definitions = dict(self.host.registry.platforms())
        definitions[key_a] = {'name': first}
        definitions[key_b] = {'name': second}
        self.ui.resize(1100, 700)
        self.ui.show()
        self.ui.activateWindow()
        self.ui.search_edit.setFocus()
        self.app.processEvents()
        with patch.object(self.host.registry, 'platforms', return_value=definitions):
            self.ui.refresh_sessions()
            combo = self.ui.platform_filter
            self.assertEqual(combo.accessibleName(), '平台筛选')
            for key, name in ((key_a, first), (key_b, second)):
                combo.setCurrentIndex(combo.findData(key))
                self.assertEqual(combo.currentData(), key)
                self.assertIn(name, plain_tooltip(combo.toolTip()))
                self.assertIn(name, combo.accessibleDescription())
            combo.showPopup()
            self.app.processEvents()
            view = combo.view()
            index = combo.model().index(combo.findData(key_a), 0)
            view.scrollTo(index)
            self.app.processEvents()
            pos = view.visualRect(index).center()
            event = QHelpEvent(QEvent.Type.ToolTip, pos, view.viewport().mapToGlobal(pos))
            with patch('ui.reception_shop_manager.QToolTip.showText') as show:
                self.app.sendEvent(view.viewport(), event)
                self.assertEqual(plain_tooltip(show.call_args.args[1]), first)
            definitions[key_b] = {'name': renamed}
            self.ui.refresh_sessions()
            self.assertTrue(self.ui._platform_filter_deferred)
            self.assertEqual(combo.currentData(), key_b)
            self.assertIn(second, plain_tooltip(combo.toolTip()))
            combo.hidePopup()
            self.ui.search_edit.setFocus()
            for _ in range(40):
                if combo.currentText() == renamed:
                    break
                QTest.qWait(20)
            self.assertEqual(combo.currentData(), key_b)
            self.assertEqual(combo.currentText(), renamed)
            self.assertIn(renamed, plain_tooltip(combo.toolTip()))
            self.assertIn(renamed, combo.accessibleDescription())

    def test_reset_and_select_shop_update_description_with_signals_blocked(self):
        combo = self.ui.platform_filter
        combo.setCurrentIndex(combo.findData('douyin'))
        self.assertIn('抖音', plain_tooltip(combo.toolTip()))
        self.ui.reset_filters()
        self.assertEqual(combo.currentData(), '')
        self.assertEqual(plain_tooltip(combo.toolTip()), '当前平台：全部平台')
        self.assertEqual(combo.accessibleDescription(), '当前平台：全部平台')
        combo.setCurrentIndex(combo.findData('douyin'))
        self.assertTrue(self.ui.select_current_shop(self.fx.a['session_id']))
        self.assertEqual(combo.currentData(), '')
        self.assertEqual(plain_tooltip(combo.toolTip()), '当前平台：全部平台')
        self.assertEqual(combo.accessibleDescription(), '当前平台：全部平台')
        self.assertEqual(self.ui._selected_sid(), self.fx.a['session_id'])

    def test_html_like_platform_name_is_shown_as_literal_text(self):
        name = '<b>店铺 &amp; 平台</b>'
        definitions = dict(self.host.registry.platforms())
        definitions[KEY] = {'name': name}
        with patch.object(self.host.registry, 'platforms', return_value=definitions):
            self.ui.refresh_sessions()
            combo = self.ui.platform_filter
            combo.setCurrentIndex(combo.findData(KEY))
            self.assertEqual(combo.currentData(), KEY)
            self.assertEqual(combo.accessibleDescription(), '当前平台：' + name)
            self.assertEqual(plain_tooltip(combo.toolTip()), '当前平台：' + name)
            self.ui.show(); combo.showPopup(); self.app.processEvents()
            view = combo.view()
            index = combo.model().index(combo.findData(KEY), 0)
            view.scrollTo(index); self.app.processEvents()
            pos = view.visualRect(index).center()
            event = QHelpEvent(QEvent.Type.ToolTip, pos, view.viewport().mapToGlobal(pos))
            with patch('ui.reception_shop_manager.QToolTip.showText') as show:
                self.app.sendEvent(view.viewport(), event)
                self.assertEqual(plain_tooltip(show.call_args.args[1]), name)
            combo.hidePopup()

    def test_new_platform_is_selectable_without_losing_selection_or_checked_rows(self):
        self.assertEqual(self.ui.platform_filter.findData(KEY), -1)
        a = self.fx.a['session_id']
        self.ui.table.selectRow(self.fx.row(a))
        self.ui.table.item(self.fx.row(a), 0).setCheckState(Qt.CheckState.Checked)
        self.ui.search_edit.setText('Store')
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('pinduoduo'))
        new = self.replace_registry(EXTRA)
        created = new.create(KEY, '模拟新店')
        self.ui.refresh_sessions()
        self.assertGreater(self.ui.platform_filter.findData(KEY), 0)
        self.assertEqual(self.ui.platform_filter.currentData(), 'pinduoduo')
        self.assertEqual(self.ui.search_edit.text(), 'Store')
        self.assertEqual(self.ui._selected_sid(), a)
        self.assertIn(a, self.ui._checked_sessions)
        self.ui.search_edit.clear()
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData(KEY))
        ids = [self.ui.table.item(i, 0).data(Qt.ItemDataRole.UserRole)
               for i in range(self.ui.table.rowCount())]
        self.assertEqual(ids, [created['session_id']])

    def test_removed_selected_platform_never_expands_scope_implicitly(self):
        new = self.replace_registry(EXTRA)
        created = new.create(KEY, '模拟新店')
        self.ui.refresh_sessions()
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData(KEY))
        new.remove(created['session_id'])
        self.replace_registry()
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.platform_filter.currentData(), KEY)
        self.assertIn('不可用', self.ui.platform_filter.currentText())
        self.assertIn('主动选择其他平台', self.ui.status_label.text())
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData(''))
        self.assertEqual(self.ui.platform_filter.currentData(), '')
        self.assertEqual(self.ui.platform_filter.findData(KEY), -1)
        self.assertEqual(self.ui.table.rowCount(), 2)

    def test_read_failure_preserves_choices_and_current_scope(self):
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('douyin'))
        before = [(self.ui.platform_filter.itemData(i), self.ui.platform_filter.itemText(i))
                  for i in range(self.ui.platform_filter.count())]
        with patch.object(self.host.registry, 'platforms', side_effect=OSError('synthetic')):
            self.ui.refresh_sessions()
        after = [(self.ui.platform_filter.itemData(i), self.ui.platform_filter.itemText(i))
                 for i in range(self.ui.platform_filter.count())]
        self.assertEqual(after, before)
        self.assertEqual(self.ui.platform_filter.currentData(), 'douyin')
        self.assertIn('平台筛选暂无法核验', self.ui.status_label.text())
        self.assertFalse(self.ui._read_failed)

    def test_table_read_failure_does_not_apply_new_platform_choices(self):
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('douyin'))
        new = self.replace_registry(EXTRA)
        with patch.object(new, 'list_sessions', side_effect=OSError('synthetic')):
            self.ui.refresh_sessions()
        self.assertEqual(self.ui.platform_filter.findData(KEY), -1)
        self.assertEqual(self.ui.platform_filter.currentData(), 'douyin')
        self.assertTrue(self.ui._read_failed)
        self.ui.refresh_sessions()
        self.assertGreater(self.ui.platform_filter.findData(KEY), 0)
        self.assertEqual(self.ui.platform_filter.currentData(), 'douyin')
        self.assertFalse(self.ui._read_failed)

    def test_missing_current_choice_does_not_expand_to_all_platforms(self):
        a = self.fx.a['session_id']
        self.ui.table.item(self.fx.row(a), 0).setCheckState(Qt.CheckState.Checked)
        self.host.delete_session = Mock()
        old_rows = self.ui.table.rowCount()
        with QSignalBlocker(self.ui.platform_filter):
            self.ui.platform_filter.setCurrentIndex(-1)
        self.ui.refresh_sessions()
        self.assertIsNone(self.ui.platform_filter.currentData())
        self.assertTrue(self.ui._read_failed)
        self.assertEqual(self.ui.table.rowCount(), old_rows)
        self.assertIn('平台筛选选项异常', self.ui.status_label.text())
        self.ui.delete_checked()
        self.host.delete_session.assert_not_called()
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData(''))
        self.assertFalse(self.ui._read_failed)
        self.assertEqual(self.ui.platform_filter.currentData(), '')

    def test_duplicate_option_never_becomes_an_actionable_scope(self):
        self.host.delete_session = Mock()
        with QSignalBlocker(self.ui.platform_filter):
            self.ui.platform_filter.addItem('重复平台', 'douyin')
        self.ui.refresh_sessions()
        self.assertTrue(self.ui._read_failed)
        self.assertIn('平台筛选选项异常', self.ui.status_label.text())
        self.ui.delete_checked()
        self.host.delete_session.assert_not_called()
        self.ui.platform_filter.removeItem(self.ui.platform_filter.count() - 1)
        self.ui.refresh_sessions()
        self.assertFalse(self.ui._read_failed)

    def test_open_popup_defers_then_focus_out_updates_without_stealing_focus(self):
        self.ui.resize(1100, 700)
        self.ui.show()
        self.ui.platform_filter.setFocus()
        self.app.processEvents()
        self.ui.platform_filter.showPopup()
        self.app.processEvents()
        self.replace_registry(EXTRA)
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.platform_filter.findData(KEY), -1)
        self.assertTrue(self.ui._platform_filter_deferred)
        self.ui.platform_filter.hidePopup()
        self.ui.search_edit.setFocus()
        for _ in range(30):
            if self.ui.platform_filter.findData(KEY) >= 0:
                break
            QTest.qWait(20)
        self.assertGreater(self.ui.platform_filter.findData(KEY), 0)
        self.assertIs(self.app.focusWidget(), self.ui.search_edit)
        self.assertEqual(self.ui.platform_filter.currentData(), '')

    def test_reentrant_registry_replacement_retries_new_snapshot(self):
        old = self.host.registry
        definitions = old.platforms()
        called = []
        def replace_during_read():
            if not called:
                called.append(True)
                self.replace_registry(EXTRA)
            return definitions
        with patch.object(old, 'platforms', side_effect=replace_during_read):
            self.ui.refresh_sessions()
        self.assertEqual(self.ui.platform_filter.findData(KEY), -1)
        for _ in range(30):
            if self.ui.platform_filter.findData(KEY) >= 0:
                break
            QTest.qWait(20)
        self.assertGreater(self.ui.platform_filter.findData(KEY), 0)
        self.assertFalse(self.ui._read_failed)

    def test_registry_replacement_during_row_build_blocks_old_actions(self):
        a = self.fx.a['session_id']
        old_registry = self.host.registry
        old_partial = [old_registry.get(self.fx.b['session_id'])]
        self.ui.table.selectRow(self.fx.row(a))
        self.ui.table.item(self.fx.row(a), 0).setCheckState(Qt.CheckState.Checked)
        self.host.delete_session = Mock()
        old_row_controls = self.ui._row_controls
        fleet = SimpleNamespace(start=Mock(), pause=Mock())
        intercepted = []
        def replace_during_row(row, sid):
            if not intercepted:
                self.replace_registry(EXTRA)
                self.host.fleet = fleet
                intercepted.append(self.ui._available())
                self.ui.delete_checked()
                self.ui._start_all()
                self.host.fleet = None
            old_row_controls(row, sid)
        self.ui._row_snapshot = None
        with patch.object(old_registry, 'list_sessions', return_value=old_partial), \
             patch.object(self.ui, '_row_controls', side_effect=replace_during_row):
            self.ui.refresh_sessions()
        self.assertEqual(intercepted, [False])
        self.host.delete_session.assert_not_called()
        fleet.start.assert_not_called()
        self.assertTrue(self.ui._read_failed)
        self.assertIn(a, self.ui._checked_sessions)
        for _ in range(30):
            if not self.ui._read_failed:
                break
            QTest.qWait(20)
        self.assertFalse(self.ui._read_failed)
        self.assertGreater(self.ui.platform_filter.findData(KEY), 0)

    def test_reentrant_selection_round_trip_does_not_apply_old_scope(self):
        self.replace_registry(EXTRA)
        changed = []
        def change_selection(*_args):
            if not changed:
                changed.append(True)
                self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('douyin'))
                self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData(''))
        model = self.ui.platform_filter.model()
        model.rowsInserted.connect(change_selection)
        try:
            self.ui.refresh_sessions()
            self.assertTrue(changed)
            self.assertEqual(self.ui.platform_filter.currentData(), '')
            self.assertTrue(self.ui._platform_filter_interfered)
            for _ in range(30):
                if not self.ui._platform_filter_interfered:
                    break
                QTest.qWait(20)
            self.assertFalse(self.ui._platform_filter_interfered)
            self.assertEqual(self.ui.platform_filter.currentData(), '')
            self.assertGreater(self.ui.platform_filter.findData(KEY), 0)
        finally:
            model.rowsInserted.disconnect(change_selection)

    def test_reentrant_scope_change_blocks_old_rows_and_batch_immediately(self):
        a = self.fx.a['session_id']
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('pinduoduo'))
        self.ui.table.selectRow(self.fx.row(a))
        self.ui.table.item(self.fx.row(a), 0).setCheckState(Qt.CheckState.Checked)
        self.host.delete_session = Mock()
        self.replace_registry(EXTRA)
        intercepted = []
        fleet = SimpleNamespace(start=Mock(), pause=Mock())
        def change_selection(*_args):
            if intercepted:
                return
            self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('douyin'))
            self.host.fleet = fleet
            intercepted.append((self.ui._read_failed, self.ui.delete_button.isEnabled()))
            self.ui.delete_checked()
            self.ui._start_all()
            self.host.fleet = None
        model = self.ui.platform_filter.model()
        model.rowsInserted.connect(change_selection)
        try:
            self.ui.refresh_sessions()
            self.assertEqual(intercepted, [(True, False)])
            self.host.delete_session.assert_not_called()
            fleet.start.assert_not_called()
            self.assertEqual(self.ui.platform_filter.currentData(), 'douyin')
            self.assertTrue(self.ui._read_failed)
            for _ in range(30):
                if not self.ui._read_failed:
                    break
                QTest.qWait(20)
            self.assertFalse(self.ui._read_failed)
            ids = [self.ui.table.item(i, 0).data(Qt.ItemDataRole.UserRole)
                   for i in range(self.ui.table.rowCount())]
            self.assertNotIn(a, ids)
        finally:
            model.rowsInserted.disconnect(change_selection)

    def test_model_callback_cannot_act_before_selection_signal(self):
        a = self.fx.a['session_id']
        self.ui.table.selectRow(self.fx.row(a))
        self.ui.table.item(self.fx.row(a), 0).setCheckState(Qt.CheckState.Checked)
        self.host.delete_session = Mock()
        self.replace_registry(EXTRA)
        fleet = SimpleNamespace(start=Mock(), pause=Mock())
        intercepted = []
        def before_insert(*_args):
            if intercepted:
                return
            self.host.fleet = fleet
            intercepted.append(self.ui._available())
            self.ui._check_visible(False)
            item = self.ui.table.item(self.fx.row(a), 0)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.ui.delete_checked()
            self.ui._start_all()
            self.host.fleet = None
        model = self.ui.platform_filter.model()
        model.rowsAboutToBeInserted.connect(before_insert)
        try:
            self.ui.refresh_sessions()
            self.assertEqual(intercepted, [False])
            self.host.delete_session.assert_not_called()
            fleet.start.assert_not_called()
            self.assertFalse(self.ui._read_failed)
            self.assertIn(a, self.ui._checked_sessions)
            self.assertEqual(self.ui.table.item(self.fx.row(a), 0).checkState(), Qt.CheckState.Checked)
        finally:
            model.rowsAboutToBeInserted.disconnect(before_insert)

    def test_unchanged_row_focus_survives_refresh_and_new_platform_option(self):
        a = self.fx.a['session_id']
        self.host._identity_epochs = {}
        self.ui.resize(1100, 700)
        self.ui.show()
        self.ui.activateWindow()
        self.app.processEvents()
        row = self.fx.row(a)
        self.ui.table.scrollToItem(self.ui.table.item(row, 7))
        self.app.processEvents()
        button = next(item for item in self.ui.table.cellWidget(row, 7).findChildren(QPushButton)
                      if item.text() == '设置')
        button.setFocus(Qt.FocusReason.TabFocusReason)
        self.assertTrue(button.hasFocus())
        self.ui.refresh_sessions()
        self.assertFalse(sip.isdeleted(button))
        self.assertTrue(button.hasFocus())
        self.replace_registry(EXTRA)
        self.ui.refresh_sessions()
        self.assertFalse(sip.isdeleted(button))
        self.assertTrue(button.hasFocus())
        self.assertGreater(self.ui.platform_filter.findData(KEY), 0)

    def test_focus_during_model_update_defers_and_recovers_after_focus_out(self):
        self.ui.resize(1100, 700)
        self.ui.show()
        self.ui.activateWindow()
        self.ui.search_edit.setFocus()
        self.app.processEvents()
        self.replace_registry(EXTRA)
        focused = []
        def focus_during_insert(*_args):
            if not focused:
                focused.append(True)
                self.ui.platform_filter.setFocus()
        model = self.ui.platform_filter.model()
        model.rowsAboutToBeInserted.connect(focus_during_insert)
        try:
            self.ui.refresh_sessions()
            self.assertTrue(focused)
            self.assertFalse(self.ui._read_failed)
            self.assertTrue(self.ui._platform_filter_deferred)
            self.ui.search_edit.setFocus()
            for _ in range(40):
                if not self.ui._read_failed and not self.ui._platform_filter_deferred:
                    break
                QTest.qWait(20)
            self.assertFalse(self.ui._read_failed)
            self.assertFalse(self.ui._platform_filter_deferred)
            self.assertEqual(self.ui.platform_filter.currentData(), '')
            self.assertGreater(self.ui.platform_filter.findData(KEY), 0)
            self.assertIs(self.app.focusWidget(), self.ui.search_edit)
        finally:
            model.rowsAboutToBeInserted.disconnect(focus_during_insert)

    def test_manual_pause_remains_possible_if_scope_is_unknown(self):
        fleet = SimpleNamespace(start=Mock(), pause=Mock())
        self.host.fleet = fleet
        self.ui._read_failed = True
        self.ui._pause_all()
        fleet.pause.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
