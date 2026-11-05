"""Rule table identity and nested refreshes, using synthetic service data."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import QApplication, QDialog, QTableWidgetItem
from ui.Knowledge_ui import KnowledgeUI


def rule(rid, title):
    return SimpleNamespace(id=rid, section_title=title, scenario=title, aliases='问',
                           answer='答', enabled=True, updated_at=None)


class BaseRuleReentryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.a, self.b = rule(1, '同名'), rule(2, '同名')
        self.service = Mock()
        self.service.get_all_shops.return_value = []
        self.service.list_base_rules.return_value = [self.a, self.b]
        self.service.update_base_rule.return_value = True
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
                patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._show_message = Mock()
        self.page._switch_to_base_rules_tab()

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def ids(self):
        t = self.page.base_rules_table
        return [t.item(row, 0).data(Qt.ItemDataRole.UserRole) for row in range(t.rowCount())]

    def edit_first(self):
        data = dict(scenario='同名', aliases='问', answer='新答', enabled=True)
        with patch('ui.Knowledge_ui.BaseRuleEditDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.get_data.return_value = data
            dialog.return_value.get_raw_snapshot.return_value = data
            self.page.base_rules_table.cellDoubleClicked.emit(0, 0)
        return dialog

    def test_nested_refresh_on_row_count_keeps_newer_rows_and_cache(self):
        t = self.page.base_rules_table
        original = t.setRowCount
        invoked = False
        def reenter(count):
            nonlocal invoked
            original(count)
            if not invoked:
                invoked = True
                self.service.list_base_rules.return_value = [self.b, self.a]
                self.assertTrue(self.page._refresh_base_rules_table())
        with patch.object(t, 'setRowCount', side_effect=reenter):
            self.assertIsNone(self.page._refresh_base_rules_table())
        self.assertEqual(self.ids(), [2, 1])
        self.assertEqual([r.id for r in self.page._base_rules], [2, 1])
        self.assertFalse(self.page._base_rules_refresh_required)
        dialog = self.edit_first()
        self.assertEqual(dialog.call_args.args[0].id, 2)
        self.assertEqual(self.service.update_base_rule.call_args.args[0], 2)

    def test_nested_refresh_during_cell_write_keeps_newer_result(self):
        t = self.page.base_rules_table
        original = t.setItem
        invoked = False
        def reenter(row, column, item):
            nonlocal invoked
            original(row, column, item)
            if not invoked:
                invoked = True
                self.service.list_base_rules.return_value = [self.b, self.a]
                self.assertTrue(self.page._refresh_base_rules_table())
        with patch.object(t, 'setItem', side_effect=reenter):
            self.assertIsNone(self.page._refresh_base_rules_table())
        self.assertEqual(self.ids(), [2, 1])
        self.assertEqual([r.id for r in self.page._base_rules], [2, 1])

    def test_nested_refresh_during_disabled_foreground_keeps_newer_result(self):
        self.a.enabled = False
        invoked = False
        def changed(item):
            nonlocal invoked
            if not invoked and item.foreground().color() == QColor(Qt.GlobalColor.gray):
                invoked = True
                self.service.list_base_rules.return_value = [self.b, self.a]
                self.page._refresh_base_rules_table()
        self.page.base_rules_table.itemChanged.connect(changed)
        self.assertIsNone(self.page._refresh_base_rules_table())
        self.assertTrue(invoked)
        self.assertEqual(self.ids(), [2, 1])
        self.assertEqual([r.id for r in self.page._base_rules], [2, 1])

    def test_visible_id_wins_over_reordered_cache_even_for_same_names(self):
        self.page._base_rules = [self.b, self.a]
        self.assertEqual(self.ids(), [1, 2])
        dialog = self.edit_first()
        self.assertEqual(dialog.call_args.args[0].id, 1)
        self.assertEqual(self.service.update_base_rule.call_args.args[0], 1)

    def test_missing_title_id_never_falls_back_to_row_index(self):
        self.page.base_rules_table.setItem(0, 0, QTableWidgetItem('同名'))
        dialog = self.edit_first()
        dialog.assert_not_called()
        self.service.update_base_rule.assert_not_called()

    def test_old_failing_read_does_not_clear_newer_success(self):
        count = 0
        def read():
            nonlocal count
            count += 1
            if count == 1:
                self.assertTrue(self.page._refresh_base_rules_table())
                raise RuntimeError('old read failed')
            return [self.b, self.a]
        self.service.list_base_rules.side_effect = read
        self.assertIsNone(self.page._refresh_base_rules_table())
        self.assertEqual(self.ids(), [2, 1])
        self.assertEqual([r.id for r in self.page._base_rules], [2, 1])
        self.assertTrue(self.page._base_rules_loaded)
        self.assertFalse(self.page._base_rules_refresh_required)


if __name__ == '__main__':
    unittest.main()
