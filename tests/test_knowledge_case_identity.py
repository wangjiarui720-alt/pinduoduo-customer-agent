"""Case UI target checks with in-memory mocked services only."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox, QTableWidgetItem
from qfluentwidgets import PushButton
from ui.Knowledge_ui import CsAddEditDialog, KnowledgeUI


def case(case_id, shop_id=1):
    return Row(id=case_id, shop_id=shop_id, title='同名案例', content='模拟内容',
               tags='', enabled=True, updated_at=None)


class KnowledgeCaseIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='店铺一'), Row(id=2, shop_name='店铺二')]
        self.service.get_all_tags.return_value = []
        self.service.list_base_rules.return_value = []
        self.service.list_products_by_shop.return_value = []
        self.cases = {10: case(10), 11: case(11)}
        self.service.list_customer_service_with_disabled.return_value = list(self.cases.values())
        self.service.get_customer_service_by_id.side_effect = lambda cid: self.cases.get(cid)
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._switch_to_cs_tab()
        self.page._show_message = Mock()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close(); self.page.deleteLater(); self.app.processEvents()

    def test_button_keeps_original_id_after_row_identity_changes(self):
        button = next(b for b in self.page.cs_table.cellWidget(1, 5).findChildren(PushButton) if b.text() == '停用')
        moved = QTableWidgetItem('同名案例'); moved.setData(Qt.ItemDataRole.UserRole, 10)
        self.page.cs_table.setItem(1, 0, moved)
        self.service.update_customer_service.return_value = True
        button.click()
        self.service.update_customer_service.assert_called_once_with(11, enabled=False)

    def test_stale_disable_button_does_not_reenable_case(self):
        button = next(b for b in self.page.cs_table.cellWidget(0, 5).findChildren(PushButton) if b.text() == '停用')
        self.cases[10].enabled = False  # another instance changed it after rendering
        button.click()
        self.service.update_customer_service.assert_not_called()
        self.page._show_message.assert_called_with('warning', '案例状态已变化，请核对后重新操作。')
        self.assertEqual(self.page.cs_table.item(0, 3).text(), '禁用')

    def test_debounced_search_reorders_rows_while_edit_is_open(self):
        self.cases[10].title = '甲案例'
        self.cases[11].title = '乙案例'
        self.page._refresh_cs_table()
        edit = next(b for b in self.page.cs_table.cellWidget(1, 5).findChildren(PushButton) if b.text() == '编辑')
        self.service.update_customer_service.return_value = True
        with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
            def wait_for_search():
                self.page.cs_search_edit.setText('乙案例')
                self.assertTrue(self.page._cs_search_timer.isActive())
                QTest.qWait(350)
                self.assertEqual(self.page.cs_table.rowCount(), 1)
                self.assertEqual(self.page.cs_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 11)
                return QDialog.DialogCode.Accepted
            dialog.return_value.exec.side_effect = wait_for_search
            dialog.return_value.get_data.return_value = dict(title='乙案例', content='修改后', tags='', enabled=True)
            edit.click()
        self.service.update_customer_service.assert_called_once_with(11, title='乙案例', content='修改后', tags='', enabled=True)

    def test_edit_aborts_after_modal_shop_switch_or_identity_replacement(self):
        for switch in (True, False):
            with self.subTest(switch=switch):
                self.page.current_shop_id = 1
                self.service.update_customer_service.reset_mock()
                self.cases[10] = case(10)
                with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
                    def accept():
                        if switch:
                            self.page.current_shop_id = 2
                        else:
                            self.cases[10] = case(10, 2)
                        return QDialog.DialogCode.Accepted
                    dialog.return_value.exec.side_effect = accept
                    dialog.return_value.get_data.return_value = dict(title='新标题', content='新内容', tags='', enabled=True)
                    self.page._edit_cs_identity(1, 10)
                self.service.update_customer_service.assert_not_called()

    def test_delete_aborts_after_modal_switch_and_toggle_checks_owner(self):
        def confirm(*args, **kwargs):
            self.page.current_shop_id = 2
            return QMessageBox.StandardButton.Yes
        with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
            self.page._delete_cs_identity(1, 10)
        self.service.delete_customer_service.assert_not_called()
        self.page.current_shop_id = 1
        self.cases[10] = case(10, 2)
        self.page._toggle_cs_identity(1, 10)
        self.service.update_customer_service.assert_not_called()

    def test_add_and_import_abort_after_modal_shop_switch(self):
        with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
            def accept():
                self.page.current_shop_id = 2
                return QDialog.DialogCode.Accepted
            dialog.return_value.exec.side_effect = accept
            dialog.return_value.get_data.return_value = dict(title='新标题', content='新内容', tags='', enabled=True)
            self.page._on_add_cs_clicked()
        self.service.add_customer_service.assert_not_called()
        self.page.current_shop_id = 1
        def choose(*args, **kwargs):
            self.page.current_shop_id = 2
            return ('demo.xlsx', '')
        with patch('ui.Knowledge_ui.QFileDialog.getOpenFileName', side_effect=choose), \
                patch.object(self.page, '_parse_excel') as parse:
            self.page._on_batch_import_clicked()
        parse.assert_not_called()
        self.service.batch_import_customer_service.assert_not_called()

    def test_import_aborts_if_shop_changes_during_parse(self):
        def parse(_path):
            self.page.current_shop_id = 2
            return ([dict(title='模拟', content='内容')], 0)
        with patch('ui.Knowledge_ui.QFileDialog.getOpenFileName', return_value=('demo.xlsx', '')), \
                patch.object(self.page, '_parse_excel', side_effect=parse):
            self.page._on_batch_import_clicked()
        self.service.batch_import_customer_service.assert_not_called()

    def test_unchanged_target_preserves_existing_add_edit_delete_and_import(self):
        data = dict(title='新标题', content='新内容', tags='', enabled=True)
        with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.get_data.return_value = data
            self.page._on_add_cs_clicked()
            self.service.add_customer_service.assert_called_once_with(shop_id=1, **data)
            self.service.update_customer_service.return_value = True
            self.page._edit_cs_identity(1, 11)
            self.service.update_customer_service.assert_called_once_with(11, **data)
        self.service.delete_customer_service.return_value = True
        with patch('ui.Knowledge_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            self.page._delete_cs_identity(1, 10)
        self.service.delete_customer_service.assert_called_once_with(10)
        self.service.batch_import_customer_service.return_value = (1, 0)
        with patch('ui.Knowledge_ui.QFileDialog.getOpenFileName', return_value=('demo.xlsx', '')), \
                patch.object(self.page, '_parse_excel', return_value=([dict(title='模拟', content='内容')], 0)):
            self.page._on_batch_import_clicked()
        self.service.batch_import_customer_service.assert_called_once_with(1, [dict(title='模拟', content='内容')])

    def test_case_lookup_callback_switch_does_not_apply_toggle(self):
        def lookup(cid):
            self.page.current_shop_id = 2
            return self.cases[cid]
        self.service.get_customer_service_by_id.side_effect = lookup
        self.page._toggle_cs_identity(1, 10)
        self.service.update_customer_service.assert_not_called()

    def test_double_click_and_row_wrappers_keep_exact_case_identity(self):
        data = dict(title='新标题', content='新内容', tags='', enabled=True)
        self.service.update_customer_service.return_value = True
        with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.get_data.return_value = data
            self.page.cs_table.cellDoubleClicked.emit(1, 0)
        self.service.update_customer_service.assert_called_once_with(11, **data)
        self.service.update_customer_service.reset_mock()
        self.page._on_toggle_cs(0)
        self.service.update_customer_service.assert_called_once_with(10, enabled=False)
        self.service.delete_customer_service.return_value = True
        with patch('ui.Knowledge_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            self.page._on_delete_cs(1)
        self.service.delete_customer_service.assert_called_once_with(11)

    def test_invalid_case_id_or_missing_record_never_writes(self):
        self.page._edit_cs_identity(1, 0)
        self.page._toggle_cs_identity(1, 999)
        self.page._delete_cs_identity(1, 999)
        self.service.update_customer_service.assert_not_called()
        self.service.delete_customer_service.assert_not_called()

    def test_case_identity_read_failure_reports_and_never_writes(self):
        self.service.get_customer_service_by_id.side_effect = RuntimeError('read unavailable')
        self.page._edit_cs_identity(1, 10)
        self.page._toggle_cs_identity(1, 10)
        self.page._delete_cs_identity(1, 10)
        self.service.update_customer_service.assert_not_called()
        self.service.delete_customer_service.assert_not_called()
        self.page._show_message.assert_called_with('error', '案例读取失败，请重试；本次未修改。')

    def test_case_recheck_failure_after_dialog_does_not_write(self):
        self.service.get_customer_service_by_id.side_effect = [self.cases[10], RuntimeError('read unavailable')]
        with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.get_data.return_value = dict(title='新标题', content='新内容', tags='', enabled=True)
            self.page._edit_cs_identity(1, 10)
        self.service.update_customer_service.assert_not_called()
        self.page._show_message.assert_called_with('error', '案例读取失败，请重试；本次未修改。')

    def test_add_error_after_possible_commit_requires_read_before_retry(self):
        calls = []
        def write(**data):
            calls.append(data)
            raise RuntimeError('commit outcome unknown')
        self.service.add_customer_service.side_effect = write
        with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.get_data.return_value = dict(title='模拟', content='内容', tags='', enabled=True)
            self.page._on_add_cs_clicked()
        self.assertEqual(len(calls), 1)
        self.assertIn('结果未确认', self.page.cs_hint_label.text())
        self.assertFalse(self.page.cs_retry_btn.isHidden())
        self.page.cs_retry_btn.click()
        self.assertEqual(len(calls), 1)
        self.assertTrue(self.page.cs_retry_btn.isHidden())

    def test_import_edit_toggle_delete_write_errors_are_not_retried(self):
        data = dict(title='模拟', content='内容', tags='', enabled=True)
        self.service.batch_import_customer_service.side_effect = RuntimeError('unknown')
        with patch('ui.Knowledge_ui.QFileDialog.getOpenFileName', return_value=('demo.xlsx', '')), \
             patch.object(self.page, '_parse_excel', return_value=([data], 0)):
            self.page._on_batch_import_clicked()
        self.service.batch_import_customer_service.assert_called_once()
        self.service.update_customer_service.side_effect = RuntimeError('unknown')
        with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.get_data.return_value = data
            self.page._edit_cs_identity(1, 10)
        self.page._toggle_cs_identity(1, 10)
        self.assertEqual(self.service.update_customer_service.call_count, 2)
        self.service.delete_customer_service.side_effect = RuntimeError('unknown')
        with patch('ui.Knowledge_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            self.page._delete_cs_identity(1, 10)
        self.service.delete_customer_service.assert_called_once_with(10)
        self.assertIn('结果未确认', self.page.cs_hint_label.text())
        self.assertFalse(self.page.cs_retry_btn.isHidden())

    def test_edit_missing_record_from_write_has_visible_feedback(self):
        self.service.update_customer_service.return_value = None
        with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
            dialog.return_value.exec.return_value = QDialog.DialogCode.Accepted
            dialog.return_value.get_data.return_value = dict(title='模拟', content='内容', tags='', enabled=True)
            self.page._edit_cs_identity(1, 10)
        self.page._show_message.assert_called_with('warning', '案例未更新，可能已发生变化，请重新核对。')

    def test_case_read_failure_clears_old_rows_and_refresh_recovers(self):
        self.assertEqual(self.page.cs_table.rowCount(), 2)
        self.page.current_shop_id = 2
        self.service.list_customer_service_with_disabled.side_effect = RuntimeError('database unavailable')
        self.page._refresh_cs_table()
        self.assertEqual(self.page.cs_table.rowCount(), 0)
        self.assertIn('读取失败', self.page.cs_hint_label.text())
        self.assertFalse(self.page.cs_retry_btn.isHidden())
        self.page._show_message.assert_called_with('error', '案例读取失败，请刷新后重试')
        self.service.list_customer_service_with_disabled.side_effect = None
        self.service.list_customer_service_with_disabled.return_value = [case(20, 2)]
        self.page.cs_retry_btn.click()
        self.assertEqual(self.page.cs_table.rowCount(), 1)
        self.assertEqual(self.page.cs_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 20)
        self.assertEqual(self.page.cs_hint_label.text(), '共 1 条')
        self.assertTrue(self.page.cs_retry_btn.isHidden())

    def test_old_shop_read_failure_does_not_clear_new_shop_results(self):
        def read(shop_id):
            if shop_id == 1:
                self.page.current_shop_id = 2
                self.page._refresh_cs_table()
                raise RuntimeError('old shop failed')
            return [case(20, 2)]
        self.service.list_customer_service_with_disabled.side_effect = read
        self.page._refresh_cs_table()
        self.assertEqual(self.page.cs_table.rowCount(), 1)
        self.assertEqual(self.page.cs_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 20)
        self.assertEqual(self.page.cs_hint_label.text(), '共 1 条')
        self.page._show_message.assert_not_called()

    def test_shop_change_hides_old_read_error_and_retry(self):
        self.service.list_customer_service_with_disabled.side_effect = RuntimeError('unavailable')
        self.page._refresh_cs_table()
        self.assertFalse(self.page.cs_retry_btn.isHidden())
        self.page.stacked_widget.setCurrentWidget(self.page.product_tab)
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual(self.page.current_shop_id, 2)
        self.assertTrue(self.page.cs_retry_btn.isHidden())
        self.assertEqual(self.page.cs_hint_label.text(), '')

    def test_failed_real_dialog_fields_are_retained_per_shop_and_copied_explicitly(self):
        submissions = iter(['  一号标题  ', '  二号标题  ', '  编辑标题  ', '  切店草稿  '])

        def accept(real_dialog):
            real_dialog.title_edit.setText(next(submissions))
            real_dialog.content_edit.setPlainText('  第一行\n第二行  ')
            real_dialog.tag_checkboxes[0].setChecked(True)
            real_dialog.tag_checkboxes[1].setChecked(False)
            real_dialog.custom_edit.setText(' 自定义 , 另一个 ')
            real_dialog.enabled_cb.setChecked(False)
            return QDialog.DialogCode.Accepted

        self.service.add_customer_service.side_effect = RuntimeError('outcome unknown')
        self.service.update_customer_service.side_effect = RuntimeError('outcome unknown')
        with patch.object(CsAddEditDialog, 'exec', accept):
            self.page._on_add_cs_clicked()
            self.page._on_add_cs_clicked()
            self.page._edit_cs_identity(1, 10)
            def switch_and_accept(dialog):
                result = accept(dialog)
                self.page.current_shop_id = 2
                return result
            with patch.object(CsAddEditDialog, 'exec', switch_and_accept):
                self.page._on_add_cs_clicked()

        self.assertEqual(self.service.add_customer_service.call_count, 2)
        self.assertEqual(self.service.update_customer_service.call_count, 1)
        drafts = self.page._cs_drafts
        self.assertEqual(len(drafts), 4)
        self.assertTrue(all(d['shop_id'] == 1 for d in drafts))
        self.assertEqual([d['state'] for d in drafts], ['结果未确认'] * 3 + ['未提交'])
        self.assertEqual(drafts[2]['case_id'], 10)
        raw = drafts[0]['snapshot']
        self.assertEqual(raw['title'], '  一号标题  ')
        self.assertEqual(raw['content'], '  第一行\n第二行  ')
        self.assertEqual(raw['tags'][:2], [('物流', True), ('售后', False)])
        self.assertEqual(raw['custom_tags'], ' 自定义 , 另一个 ')
        self.assertFalse(raw['enabled'])
        self.assertEqual(self.page.cs_drafts_btn.text(), '查看本店草稿 (0)')

        self.page.current_shop_id = 1
        viewer = self.page._create_cs_drafts_dialog(1)
        self.assertEqual(viewer.draft_list.count(), 4)
        self.assertIn('  一号标题  ', viewer.draft_preview.toPlainText())
        self.assertIn('已选：物流', viewer.draft_preview.toPlainText())
        self.assertIn('未选：售后', viewer.draft_preview.toPlainText())
        with patch('ui.Knowledge_ui.QApplication.clipboard') as clipboard:
            clipboard.assert_not_called()
            viewer.copy_button.click()
            clipboard.return_value.setText.assert_called_once_with(viewer.draft_preview.toPlainText())
            self.page.current_shop_id = 2
            viewer.copy_button.click()
            self.assertEqual(clipboard.return_value.setText.call_count, 1)
        viewer.close()
        self.assertEqual(self.page._create_cs_drafts_dialog(2).draft_list.count(), 0)

    def test_edit_recheck_failure_and_empty_write_keep_draft_but_success_does_not(self):
        def accept(dialog):
            dialog.title_edit.setText('  retained  ')
            dialog.content_edit.setPlainText('  content  ')
            return QDialog.DialogCode.Accepted

        with patch.object(CsAddEditDialog, 'exec', accept):
            self.service.get_customer_service_by_id.side_effect = [self.cases[10], RuntimeError('read')]
            self.page._edit_cs_identity(1, 10)
            self.service.update_customer_service.assert_not_called()
            self.assertEqual(self.page._cs_drafts[-1]['state'], '未提交')
            self.assertEqual(self.page._cs_drafts[-1]['snapshot']['title'], '  retained  ')
            self.service.get_customer_service_by_id.side_effect = lambda cid: self.cases[cid]
            self.service.update_customer_service.return_value = None
            self.page._edit_cs_identity(1, 10)
            self.assertEqual(self.page._cs_drafts[-1]['state'], '结果未确认')
            self.assertEqual(len(self.page._cs_drafts), 2)
            self.service.update_customer_service.return_value = True
            self.page._edit_cs_identity(1, 10)
            self.service.add_customer_service.return_value = True
            self.page._on_add_cs_clicked()
            self.assertEqual(len(self.page._cs_drafts), 2)

    def test_switch_to_shop_without_tags_drops_previous_shop_tags(self):
        self.service.get_all_tags.side_effect = lambda shop_id: ['旧标签'] if shop_id == 1 else []
        self.page._refresh_cs_table()
        self.assertEqual(self.page.tag_combo.count(), 2)
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual(self.page.current_shop_id, 2)
        self.assertEqual(self.page.tag_combo.count(), 1)
        self.assertIsNone(self.page.tag_combo.currentData())


if __name__ == '__main__':
    unittest.main()
