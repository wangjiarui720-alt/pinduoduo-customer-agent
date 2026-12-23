"""Case UI target checks with in-memory mocked services only."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt, QRect
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox, QTableWidgetItem, QWidget, QVBoxLayout
from qfluentwidgets import PushButton
from ui.Knowledge_ui import CsAddEditDialog, KnowledgeUI


def case(case_id, shop_id=1):
    return Row(id=case_id, shop_id=shop_id, title='同名案例', content='模拟内容',
               tags='', enabled=True, created_at=None, updated_at=None)


class KnowledgeCaseIdentityTests(unittest.TestCase):
    def _wait_filter_case(self, table, expected_case_id, timeout_ms=3000):
        """轮询等待 cs_table 过滤生效（首行 case id 达到预期）。

        行数不可作判据（两段过滤都是 1 行，立刻满足会假通过）；debounce
        250ms 在繁忙事件循环里可能延迟超过固定 qWait(360)——条件轮询。"""
        import time
        deadline = time.time() + timeout_ms / 1000.0
        while time.time() < deadline:
            self.app.processEvents()
            if table.rowCount() and table.item(0, 0).data(Qt.ItemDataRole.UserRole) == expected_case_id:
                return True
            time.sleep(0.02)
        return False
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [
            Row(id=1, shop_name='店铺一', channel_id=1, shop_id='platform-1'),
            Row(id=2, shop_name='店铺二', channel_id=1, shop_id='platform-2'),
        ]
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
        self.page.resize(460, 600)
        self.page.show()
        self.app.processEvents()
        header = self.page.cs_table.horizontalHeader()
        self.assertEqual([header.logicalIndex(i) for i in range(3)], [0, 1, 5])
        self.assertLessEqual(header.sectionViewportPosition(5) + header.sectionSize(5),
                             self.page.cs_table.viewport().width())
        self.page.resize(900, 600)
        self.app.processEvents()
        self.assertEqual(header.visualIndex(5), 5)
        button = next(b for b in self.page.cs_table.cellWidget(1, 5).findChildren(PushButton) if b.text() == '停用')
        self.assertEqual(button.accessibleName(), '停用案例 11')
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

    def test_disable_rejects_button_from_before_shop_context_changed(self):
        button = next(b for b in self.page.cs_table.cellWidget(0, 5).findChildren(PushButton) if b.text() == '停用')
        self.page._shop_view_epoch += 1  # Simulate switching away and back to the same shop.
        button.click()
        self.service.update_customer_service.assert_not_called()
        self.assertIn('已变化', self.page._show_message.call_args.args[1])

    def test_disable_rejects_shop_roundtrip_during_case_read(self):
        def read(case_id):
            self.page._shop_view_epoch += 1
            return self.cases.get(case_id)
        self.service.get_customer_service_by_id.side_effect = read
        self.page._toggle_cs_identity(1, 10, expected_enabled=True)
        self.service.update_customer_service.assert_not_called()
        self.assertIn('身份已变化', self.page._show_message.call_args.args[1])

    def test_unknown_case_enabled_state_never_toggles(self):
        self.cases[10].enabled = None
        self.page._refresh_cs_table()
        self.assertEqual(self.page.cs_table.item(0, 3).text(), "待核验")
        buttons = self.page.cs_table.cellWidget(0, 5).findChildren(PushButton)
        self.assertFalse(next(button for button in buttons if button.text() == "启用").isEnabled())
        self.page._toggle_cs_identity(1, 10)
        self.service.update_customer_service.assert_not_called()

    def test_case_delete_confirmation_identifies_record_and_suggests_disabling(self):
        self.cases[11].title = "<b>同名案例</b>"
        buttons = self.page.cs_table.cellWidget(1, 5).findChildren(PushButton)
        delete_button = next(button for button in buttons if button.text() == "删除")
        self.assertEqual(delete_button.accessibleName(), "删除案例 11")
        self.assertIn("停用", delete_button.toolTip())
        with patch("ui.Knowledge_ui.QMessageBox.question",
                   return_value=QMessageBox.StandardButton.No) as confirm:
            self.page._delete_cs_identity(1, 11)
        _, _, prompt, _, default = confirm.call_args.args
        self.assertIn("案例 ID：11", prompt)
        self.assertIn("&lt;b&gt;同名案例&lt;/b&gt;", prompt)
        self.assertIn("停用", prompt)
        self.assertEqual(default, QMessageBox.StandardButton.No)
        self.service.delete_customer_service.assert_not_called()

    def test_edit_and_delete_reject_buttons_from_previous_shop_context(self):
        cell = self.page.cs_table.cellWidget(0, 5)
        buttons = {button.text(): button for button in cell.findChildren(PushButton)}
        self.page._shop_view_epoch += 1
        with patch('ui.Knowledge_ui.CsAddEditDialog') as editor, \
             patch('ui.Knowledge_ui.QMessageBox.question') as confirm:
            buttons['编辑'].click()
            buttons['删除'].click()
            self.app.processEvents()
        editor.assert_not_called()
        confirm.assert_not_called()
        self.service.update_customer_service.assert_not_called()
        self.service.delete_customer_service.assert_not_called()

    def test_edit_and_delete_reject_shop_roundtrip_during_case_read(self):
        def read(case_id):
            self.page._shop_view_epoch += 1
            return self.cases.get(case_id)
        self.service.get_customer_service_by_id.side_effect = read
        with patch('ui.Knowledge_ui.CsAddEditDialog') as editor, \
             patch('ui.Knowledge_ui.QMessageBox.question') as confirm:
            self.page._edit_cs_identity(1, 10)
            self.page._delete_cs_identity(1, 10)
        editor.assert_not_called()
        confirm.assert_not_called()
        self.service.update_customer_service.assert_not_called()
        self.service.delete_customer_service.assert_not_called()

    def test_queued_case_edit_coalesces_clicks_and_respects_navigation(self):
        cell = self.page.cs_table.cellWidget(0, 5)
        button = next(button for button in cell.findChildren(PushButton) if button.text() == '编辑')
        with patch.object(self.page, '_edit_cs_identity') as editor:
            button.click(); button.click()
            editor.assert_not_called()
            self.app.processEvents()
            editor.assert_called_once()
            editor.reset_mock()
            button.click()
            self.page._switch_to_product_tab()
            self.app.processEvents()
            editor.assert_not_called()

    def test_queued_case_edit_is_cancelled_by_search_or_refresh(self):
        with patch.object(self.page, '_edit_cs_identity') as editor:
            button = next(button for button in self.page.cs_table.cellWidget(0, 5).findChildren(PushButton)
                          if button.text() == '编辑')
            button.click()
            self.page.cs_search_edit.setText('新搜索')
            self.app.processEvents()
            editor.assert_not_called()
            self.page.cs_search_edit.clear()
            self.page._refresh_cs_table()
            button = next(button for button in self.page.cs_table.cellWidget(0, 5).findChildren(PushButton)
                          if button.text() == '编辑')
            button.click()
            self.page._refresh_cs_table()
            self.app.processEvents()
            editor.assert_not_called()

    def test_edit_conflicts_preserve_raw_draft_without_overwriting_same_named_case(self):
        for field, new_value in [('enabled', False), ('content', '另一人更新'), ('tags', '新标签')]:
            with self.subTest(field=field):
                self.cases[10] = case(10)
                self.cases[11] = case(11)
                self.service.update_customer_service.reset_mock()
                with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
                    def accept():
                        setattr(self.cases[10], field, new_value)
                        return QDialog.DialogCode.Accepted
                    dialog.return_value.exec.side_effect = accept
                    dialog.return_value.get_data.return_value = dict(title='同名案例', content='我的编辑', tags='', enabled=True)
                    raw = dict(title='  同名案例  ', content='  我的编辑  ', tags=[], custom_tags='', enabled=True)
                    dialog.return_value.get_raw_snapshot.return_value = raw
                    self.page._edit_cs_identity(1, 10)
                self.service.update_customer_service.assert_not_called()
                self.assertEqual(self.page._cs_drafts[-1]['case_id'], 10)
                self.assertEqual(self.page._cs_drafts[-1]['snapshot'], raw)
                self.assertEqual(getattr(self.cases[10], field), new_value)
                self.assertEqual(self.cases[11].content, '模拟内容')

    def test_edit_partial_record_and_reentrant_shop_change_abort(self):
        for outcome in ('partial', 'reentry'):
            with self.subTest(outcome=outcome):
                self.page.current_shop_id = 1
                self.service.update_customer_service.reset_mock()
                self.cases[10] = case(10)
                def accept():
                    if outcome == 'partial':
                        del self.cases[10].enabled
                    else:
                        self.page._shop_view_epoch += 1
                    return QDialog.DialogCode.Accepted
                with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
                    dialog.return_value.exec.side_effect = accept
                    dialog.return_value.get_data.return_value = dict(title='修改', content='内容', tags='', enabled=True)
                    dialog.return_value.get_raw_snapshot.return_value = dict(title=' 修改 ', content=' 内容 ', tags=[], custom_tags='', enabled=True)
                    self.page._edit_cs_identity(1, 10)
                self.service.update_customer_service.assert_not_called()
                self.assertEqual(self.page._cs_drafts[-1]['snapshot']['content'], ' 内容 ')

    def test_case_search_can_find_records_beyond_table_display_limit(self):
        self.page.show()
        self.app.processEvents()
        rows = [case(case_id) for case_id in range(1, 502)]
        rows[-1].content = '唯一的发货查询线索'
        self.service.list_customer_service_with_disabled.return_value = rows
        self.page._refresh_cs_table()
        table = self.page.cs_table
        self.assertEqual(table.rowCount(), 500)
        self.assertIn('共 501 条', self.page.cs_hint_label.text())
        self.assertNotIn(501, [table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(500)])

        self.page.cs_search_edit.setText('唯一的发货查询线索')
        # 250ms debounce 在并行 CPU 竞争下可能晚于固定 qWait(360) 完成；
        # 条件等待过滤生效（行数收敛到 1）。
        deadline = __import__('time').time() + 3.0
        while table.rowCount() != 1 and __import__('time').time() < deadline:
            self.app.processEvents()
            __import__('time').sleep(0.02)
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 501)
        self.assertIn('匹配 1 条', self.page.cs_hint_label.text())

    def test_search_preserves_selected_case_id_then_clears_filtered_selection(self):
        self.page.show()
        self.app.processEvents()
        self.cases[10].content = '尺码问题'
        self.cases[11].content = '物流问题'
        self.page._refresh_cs_table()
        table = self.page.cs_table
        table.setCurrentCell(1, 1)
        search = self.page.cs_search_edit
        search.setText('物流')
        # 固定 qWait(360) 与 250ms debounce 存在时序竞争（后台进程繁忙时
        # 过滤回调未在 360ms 内完成 → 顺序耦合假失败）。改为条件等待。
        self.assertTrue(self._wait_filter_case(table, 11))
        self.assertEqual(table.currentRow(), 0)
        self.assertEqual(table.currentColumn(), 1)
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 11)
        self.assertTrue(table.selectionModel().selectedRows(0))

        search.setText('尺码')
        self.assertTrue(self._wait_filter_case(table, 10))
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 10)
        self.assertEqual(table.currentRow(), -1)
        self.assertFalse(table.selectionModel().selectedRows(0))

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
            self.app.processEvents()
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

    def test_delete_confirmation_rejects_same_id_case_changes(self):
        for field, value in (('title', '更新标题'), ('content', '更新内容'),
                             ('tags', '更新标签'), ('enabled', False),
                             ('created_at', 'replacement'), ('updated_at', 'updated')):
            with self.subTest(field=field):
                self.cases[10] = case(10)
                self.service.delete_customer_service.reset_mock()
                def confirm(*_args, **_kwargs):
                    setattr(self.cases[10], field, value)
                    return QMessageBox.StandardButton.Yes
                with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
                    self.page._delete_cs_identity(1, 10)
                self.service.delete_customer_service.assert_not_called()
                self.assertIn('本次未删除', self.page._show_message.call_args.args[1])

    def test_delete_confirmation_rejects_partial_read_or_shop_epoch_change(self):
        for outcome in ('partial', 'shop_epoch'):
            with self.subTest(outcome=outcome):
                self.cases[10] = case(10)
                self.service.delete_customer_service.reset_mock()
                def confirm(*_args, **_kwargs):
                    if outcome == 'partial':
                        del self.cases[10].content
                    else:
                        self.page._shop_view_epoch += 1
                    return QMessageBox.StandardButton.Yes
                with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
                    self.page._delete_cs_identity(1, 10)
                self.service.delete_customer_service.assert_not_called()

    def test_delete_rechecks_case_after_final_reentrant_identity_read(self):
        armed = []
        checks = []
        original_identity = self.page._verified_shop_identity
        def identity(shop_id):
            value = original_identity(shop_id)
            if armed:
                checks.append(True)
                if len(checks) == 2:
                    self.cases[10].content = '身份核验期间更新'
            return value
        def confirm(*_args, **_kwargs):
            armed.append(True)
            return QMessageBox.StandardButton.Yes
        with patch.object(self.page, '_verified_shop_identity', side_effect=identity), \
             patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
            self.page._delete_cs_identity(1, 10)
        self.assertEqual(len(checks), 2)
        self.service.delete_customer_service.assert_not_called()

    def test_delete_rechecks_shop_epoch_after_snapshot_property_read(self):
        armed = []
        page = self.page
        class ReentrantCase(Row):
            def __getattribute__(self, name):
                if name == 'content' and armed:
                    armed.clear()
                    page._shop_view_epoch += 1
                return super().__getattribute__(name)
        self.cases[10] = ReentrantCase(**vars(case(10)))
        def confirm(*_args, **_kwargs):
            armed.append(True)
            return QMessageBox.StandardButton.Yes
        with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
            self.page._delete_cs_identity(1, 10)
        self.assertFalse(armed)
        self.service.delete_customer_service.assert_not_called()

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

    def test_row_without_record_id_never_falls_back_to_a_duplicate_title(self):
        self.service.get_session.reset_mock()
        self.page.cs_table.item(0, 0).setData(Qt.ItemDataRole.UserRole, None)
        self.page._on_edit_cs(0)
        self.page._on_toggle_cs(0)
        self.page._on_delete_cs(0)
        self.service.get_session.assert_not_called()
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
        self.page._show_message.assert_any_call('error', '案例读取失败，请重试；本次未修改。')
        self.page._show_message.assert_called_with('warning', '店铺、案例内容或状态已变化，或读取失败；草稿已保留，请重新核对。')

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
        self.assertTrue(self.page.cs_table.updatesEnabled())
        self.assertEqual(self.page.cs_table.rowCount(), 0)
        self.assertIn('读取失败', self.page.cs_table.empty_hint.text())
        self.assertIn('重试', self.page.cs_table.empty_hint.text())
        self.assertIn('读取失败', self.page.cs_hint_label.text())
        self.assertFalse(self.page.cs_retry_btn.isHidden())
        self.page._show_message.assert_called_with('error', '案例读取失败，请刷新后重试')
        self.service.list_customer_service_with_disabled.side_effect = None
        self.service.list_customer_service_with_disabled.return_value = [case(20, 2)]
        self.page.cs_retry_btn.click()
        self.assertTrue(self.page.cs_table.updatesEnabled())
        self.assertEqual(self.page.cs_table.rowCount(), 1)
        self.assertEqual(self.page.cs_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 20)
        self.assertEqual(self.page.cs_hint_label.text(), '共 1 条')
        self.assertEqual(self.page.cs_table.empty_hint.text(), self.page._cs_empty_default)
        self.assertTrue(self.page.cs_table.empty_hint.isHidden())
        self.assertTrue(self.page.cs_retry_btn.isHidden())

    def test_empty_results_recover_normal_empty_hint_after_read_failure(self):
        self.service.get_all_tags.side_effect = RuntimeError('unavailable')
        self.page._refresh_cs_table()
        self.assertTrue(self.page.cs_table.updatesEnabled())
        self.assertIn('读取失败', self.page.cs_table.empty_hint.text())
        self.service.get_all_tags.side_effect = None
        self.service.list_customer_service_with_disabled.return_value = []
        self.page.cs_retry_btn.click()
        self.assertEqual(self.page.cs_table.rowCount(), 0)
        self.assertEqual(self.page.cs_table.empty_hint.text(), self.page._cs_empty_default)
        self.assertFalse(self.page.cs_table.empty_hint.isHidden())
        self.assertTrue(self.page.cs_retry_btn.isHidden())

    def test_shop_identity_load_failure_shows_case_retry_and_recovers(self):
        self.assertIs(self.page.stacked_widget.currentWidget(), self.page.cs_tab)
        for rows in ([], [case(99)]):
            with self.subTest(expected_rows=len(rows)):
                self.service.get_all_shops.side_effect = RuntimeError('identity read failed')
                self.page._load_shops()
                self.assertEqual(self.page.cs_table.rowCount(), 0)
                self.assertIn('读取失败', self.page.cs_table.empty_hint.text())
                self.assertFalse(self.page.cs_retry_btn.isHidden())
                self.service.get_all_shops.side_effect = None
                self.service.list_customer_service_with_disabled.return_value = rows
                self.page.cs_retry_btn.click()
                self.assertEqual(self.page.cs_table.rowCount(), len(rows))
                self.assertEqual(self.page.cs_table.empty_hint.text(), self.page._cs_empty_default)
                self.assertTrue(self.page.cs_retry_btn.isHidden())

    def test_old_shop_read_failure_does_not_clear_new_shop_results(self):
        def read(shop_id):
            if shop_id == 1:
                self.page.shop_combo.setCurrentIndex(1)
                raise RuntimeError('old shop failed')
            return [case(20, 2)]
        self.service.list_customer_service_with_disabled.side_effect = read
        self.page._refresh_cs_table()
        self.assertTrue(self.page.cs_table.updatesEnabled())
        self.assertEqual(self.page.cs_table.rowCount(), 1)
        self.assertEqual(self.page.cs_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 20)
        self.assertEqual(self.page.cs_hint_label.text(), '共 1 条')
        self.page._show_message.assert_not_called()

    def test_case_read_blocks_same_id_replacement_until_refresh(self):
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='new', channel_id=1, shop_id='new-platform')]
        self.service.list_customer_service_with_disabled.reset_mock()
        self.page._refresh_cs_table()
        self.service.list_customer_service_with_disabled.assert_not_called()
        self.assertEqual(self.page.cs_table.rowCount(), 0)
        self.assertFalse(self.page.cs_retry_btn.isHidden())
        self.service.list_customer_service_with_disabled.return_value = [case(99)]
        self.page.cs_retry_btn.click()
        self.assertEqual(self.page.cs_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 99)

    def test_old_case_read_result_cannot_overwrite_same_id_replacement(self):
        fired = False
        def read(_shop_id):
            nonlocal fired
            if not fired:
                fired = True
                self.service.get_all_shops.return_value = [Row(id=1, shop_name='new', channel_id=1, shop_id='new-platform')]
                self.page._load_shops()
                return [case(10)]
            return [case(99)]
        self.service.list_customer_service_with_disabled.side_effect = read
        self.page._refresh_cs_table()
        self.assertEqual(self.page.cs_table.rowCount(), 1)
        self.assertEqual(self.page.cs_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 99)

    def test_shop_change_hides_old_read_error_and_retry(self):
        self.service.list_customer_service_with_disabled.side_effect = RuntimeError('unavailable')
        self.page._refresh_cs_table()
        self.assertFalse(self.page.cs_retry_btn.isHidden())
        self.page.stacked_widget.setCurrentWidget(self.page.product_tab)
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual(self.page.current_shop_id, 2)
        self.assertTrue(self.page.cs_retry_btn.isHidden())
        self.assertEqual(self.page.cs_hint_label.text(), '')
        self.assertEqual(self.page.cs_table.empty_hint.text(), self.page._cs_empty_default)

    def test_case_toolbar_fits_narrow_embedded_widths_and_preserves_state(self):
        self.service.get_all_tags.return_value = ['尺码']
        self.service.filter_customer_service_by_tag.return_value = list(self.cases.values())
        self.page._refresh_cs_table()
        self.page.tag_combo.setCurrentIndex(1)
        self.page.cs_search_edit.setText('保留搜索')
        self.assertEqual(self.page.cs_hint_label.text(), "正在筛选案例…")
        self.assertEqual(self.page.cs_search_edit.accessibleName(), "搜索客服案例标题或内容")
        self.assertEqual(self.page.tag_combo.accessibleName(), "按案例标签筛选")
        self.assertIs(self.page.tag_label.buddy(), self.page.tag_combo)
        self.assertEqual(self.page._cs_search_timer.interval(), 300)
        self.assertTrue(self.page._cs_search_timer.isActive())
        host = QWidget()
        host_layout = QVBoxLayout(host)
        host_layout.setContentsMargins(0, 0, 0, 0)
        host_layout.addWidget(self.page)
        try:
            for width in (320, 480, 640, 800, 320):
                with self.subTest(width=width):
                    host.setFixedSize(width, 650)
                    host.show()
                    self.page.show()
                    self.app.processEvents()
                    self.assertEqual(self.page.width(), width)
                    bounds = []
                    controls = (self.page.add_cs_btn, self.page.batch_import_btn,
                                self.page.tag_label, self.page.tag_combo,
                                self.page.cs_search_edit, self.page.cs_drafts_btn)
                    for control in controls:
                        self.assertTrue(control.isVisible())
                        origin = control.mapTo(host, control.rect().topLeft())
                        rect = QRect(origin, control.size())
                        self.assertTrue(host.rect().contains(rect), control.objectName())
                        bounds.append(rect)
                    for index, rect in enumerate(bounds):
                        self.assertTrue(all(not rect.intersects(other) for other in bounds[index + 1:]))
                    for button in (self.page.add_cs_btn, self.page.batch_import_btn, self.page.cs_drafts_btn):
                        self.assertGreaterEqual(button.width(), button.sizeHint().width())
                    self.assertEqual(self.page.tag_combo.currentData(), '尺码')
                    self.assertEqual(self.page.cs_search_edit.text(), '保留搜索')
        finally:
            host.hide()
            self.page.setParent(None)
            host.deleteLater()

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

    def test_switching_shop_invalidates_open_draft_view_without_deleting_drafts(self):
        raw = dict(title='私有内容', content='正文', tags=[('物流', True)],
                   custom_tags=' 自定义 ', enabled=True)
        self.page._save_cs_draft(1, None, '结果未确认', raw)
        self.page._save_cs_draft(1, 10, '未提交', raw)
        viewer = self.page._create_cs_drafts_dialog(1)
        viewer.show()
        self.app.processEvents()
        self.assertTrue(viewer.isVisible())
        self.assertTrue(viewer.copy_button.isEnabled())
        self.assertIn('私有内容', viewer.draft_preview.toPlainText())
        self.page.shop_combo.setCurrentIndex(1)
        self.app.processEvents()
        self.assertFalse(viewer.isVisible())
        self.assertEqual(viewer.draft_preview.toPlainText(), '')
        self.assertEqual(viewer.draft_list.count(), 0)
        self.assertFalse(viewer.copy_button.isEnabled())
        self.assertEqual(len(self.page._cs_drafts), 2)
        self.assertEqual(self.page.cs_drafts_btn.text(), '查看本店草稿 (0)')
        self.page.shop_combo.setCurrentIndex(0)
        restored = self.page._create_cs_drafts_dialog(1)
        self.assertEqual(restored.draft_list.count(), 2)
        restored.close()

    def test_selection_also_invalidates_draft_if_identity_changes_without_signal(self):
        raw = dict(title='private', content='content', tags=[], custom_tags='', enabled=True)
        self.page._save_cs_draft(1, None, '未提交', raw)
        self.page._save_cs_draft(1, 10, '未提交', raw)
        viewer = self.page._create_cs_drafts_dialog(1)
        viewer.show()
        self.page.current_shop_id = 2
        viewer.draft_list.setCurrentRow(1)
        self.assertFalse(viewer.isVisible())
        self.assertEqual(viewer.draft_preview.toPlainText(), '')
        self.assertFalse(viewer.copy_button.isEnabled())

    def test_reused_database_id_invalidates_old_view_and_separates_drafts(self):
        raw = dict(title='old store draft', content='private', tags=[], custom_tags='', enabled=True)
        self.page._save_cs_draft(1, None, '未提交', raw)
        self.page._save_cs_draft(1, 10, '结果未确认', raw)
        viewer = self.page._create_cs_drafts_dialog(1)
        viewer.show()
        self.assertEqual(viewer.draft_list.count(), 2)
        self.page.stacked_widget.setCurrentWidget(self.page.product_tab)
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='新店', channel_id=1, shop_id='platform-new')]
        self.page._load_shops()
        self.assertFalse(viewer.isVisible())
        self.assertEqual(viewer.draft_preview.toPlainText(), '')
        self.assertFalse(viewer.copy_button.isEnabled())
        self.assertEqual(self.page.cs_table.rowCount(), 0)
        self.assertEqual(len(self.page._cs_drafts), 2)
        self.assertEqual(self.page.cs_drafts_btn.text(), '查看本店草稿 (0)')
        self.assertEqual(self.page._create_cs_drafts_dialog(1).draft_list.count(), 0)
        self.service.add_customer_service.assert_not_called()
        self.service.update_customer_service.assert_not_called()

    def test_copy_revalidates_reused_id_before_shop_refresh(self):
        raw = dict(title='private', content='secret', tags=[], custom_tags='', enabled=True)
        self.page._save_cs_draft(1, None, '未提交', raw)
        viewer = self.page._create_cs_drafts_dialog(1)
        viewer.show()
        self.assertTrue(viewer.copy_button.isEnabled())
        self.service.get_all_shops.return_value = [
            Row(id=1, shop_name='同名店', channel_id=1, shop_id='platform-new')]
        with patch('ui.Knowledge_ui.QApplication.clipboard') as clipboard:
            viewer.copy_button.click()
            clipboard.assert_not_called()
        self.assertFalse(viewer.isVisible())
        self.assertEqual(viewer.draft_preview.toPlainText(), '')
        self.assertFalse(viewer.copy_button.isEnabled())
        self.assertEqual(len(self.page._cs_drafts), 1)

    def test_name_change_preserves_identity_but_missing_duplicate_or_read_failure_blocks_drafts(self):
        raw = dict(title='draft', content='private', tags=[], custom_tags='', enabled=True)
        self.page._save_cs_draft(1, None, '未提交', raw)
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='改名', channel_id=1, shop_id='platform-1')]
        self.page._load_shops()
        self.assertEqual(self.page._create_cs_drafts_dialog(1).draft_list.count(), 1)
        bad_sets = (
            [Row(id=1, shop_name='x', channel_id=None, shop_id='platform-1')],
            [Row(id=1, shop_name='x', channel_id=1, shop_id='')],
            [Row(id=1, shop_name='x', channel_id=1, shop_id='platform-1'),
             Row(id=2, shop_name='y', channel_id=1, shop_id='platform-1')],
            [Row(id=1, shop_name='x', channel_id=1, shop_id='platform-1'),
             Row(id=1, shop_name='y', channel_id=1, shop_id='platform-2')],
        )
        for shops in bad_sets:
            with self.subTest(shops=shops):
                self.service.get_all_shops.return_value = shops
                self.assertEqual(self.page._create_cs_drafts_dialog(1).draft_list.count(), 0)
                with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
                    self.page._on_add_cs_clicked()
                    self.page._edit_cs_identity(1, 10)
                    dialog.assert_not_called()
        self.service.get_all_shops.side_effect = RuntimeError('identity read failed')
        self.assertEqual(self.page._create_cs_drafts_dialog(1).draft_list.count(), 0)
        self.page._on_add_cs_clicked()
        self.page._edit_cs_identity(1, 10)
        self.page._load_shops()
        self.assertIsNone(self.page._current_shop_identity)
        self.assertEqual(self.page.cs_table.rowCount(), 0)
        self.assertEqual(len(self.page._cs_drafts), 1)
        self.service.add_customer_service.assert_not_called()
        self.service.update_customer_service.assert_not_called()

    def test_shop_replaced_during_add_or_edit_never_writes_and_binds_original_identity(self):
        old = [Row(id=1, shop_name='原店', channel_id=1, shop_id='platform-1')]
        new = [Row(id=1, shop_name='新店', channel_id=1, shop_id='platform-new')]
        raw = dict(title='标题', content='内容', tags=[], custom_tags='', enabled=True)
        data = dict(title='标题', content='内容', tags=None, enabled=True)
        self.service.get_all_shops.return_value = old
        with patch('ui.Knowledge_ui.CsAddEditDialog') as dialog:
            def replace():
                self.service.get_all_shops.return_value = new
                return QDialog.DialogCode.Accepted
            dialog.return_value.exec.side_effect = replace
            dialog.return_value.get_data.return_value = data
            dialog.return_value.get_raw_snapshot.return_value = raw
            self.page._on_add_cs_clicked()
            self.service.get_all_shops.return_value = old
            self.page._edit_cs_identity(1, 10)
        self.service.add_customer_service.assert_not_called()
        self.service.update_customer_service.assert_not_called()
        self.assertEqual(len(self.page._cs_drafts), 2)
        self.assertTrue(all(d['shop_identity'] == (1, 'platform-1') for d in self.page._cs_drafts))
        self.assertTrue(all(d['state'] == '未提交' for d in self.page._cs_drafts))

    def test_shop_replaced_before_import_toggle_or_delete_never_writes(self):
        old = [Row(id=1, shop_name='原店', channel_id=1, shop_id='platform-1')]
        new = [Row(id=1, shop_name='新店', channel_id=1, shop_id='platform-new')]
        def choose(*args, **kwargs):
            self.service.get_all_shops.return_value = new
            return ('demo.xlsx', '')
        self.service.get_all_shops.return_value = old
        with patch('ui.Knowledge_ui.QFileDialog.getOpenFileName', side_effect=choose), \
             patch.object(self.page, '_parse_excel') as parse:
            self.page._on_batch_import_clicked()
            parse.assert_not_called()
        self.service.batch_import_customer_service.assert_not_called()

        self.service.get_all_shops.return_value = old
        def lookup(cid):
            self.service.get_all_shops.return_value = new
            return self.cases[cid]
        self.service.get_customer_service_by_id.side_effect = lookup
        self.page._toggle_cs_identity(1, 10)
        self.service.update_customer_service.assert_not_called()

        self.service.get_all_shops.return_value = old
        self.service.get_customer_service_by_id.side_effect = lambda cid: self.cases[cid]
        def confirm(*args, **kwargs):
            self.service.get_all_shops.return_value = new
            return QMessageBox.StandardButton.Yes
        with patch('ui.Knowledge_ui.QMessageBox.question', side_effect=confirm):
            self.page._delete_cs_identity(1, 10)
        self.service.delete_customer_service.assert_not_called()

    def test_switch_to_shop_without_tags_drops_previous_shop_tags(self):
        self.service.get_all_tags.side_effect = lambda shop_id: ['旧标签'] if shop_id == 1 else []
        self.page._refresh_cs_table()
        self.assertEqual(self.page.tag_combo.count(), 2)
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual(self.page.current_shop_id, 2)
        self.assertEqual(self.page.tag_combo.count(), 1)
        self.assertIsNone(self.page.tag_combo.currentData())

    def test_switch_shop_discards_pending_case_search_from_previous_shop(self):
        self.service.list_customer_service_with_disabled.side_effect = (
            lambda shop_id: list(self.cases.values()) if shop_id == 1 else [case(20, 2)]
        )
        self.page.cs_search_edit.setText('旧店专用关键词')
        self.assertTrue(self.page._cs_search_timer.isActive())
        self.page.shop_combo.setCurrentIndex(1)
        QTest.qWait(350)
        self.assertEqual(self.page.cs_search_edit.text(), '')
        self.assertEqual(self.page.cs_table.rowCount(), 1)
        self.assertEqual(self.page.cs_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 20)


if __name__ == '__main__':
    unittest.main()
