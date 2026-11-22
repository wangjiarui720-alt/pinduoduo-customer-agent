import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import Qt, QTimer
from PyQt6.QtGui import QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QCheckBox, QDialog, QFrame, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QTextEdit
from ui.reply_quality_ui import ReplyQualityUI


class ReplyQualityPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.records = [dict(key=f'key-{i}', platform='douyin', shop_id='shop',
                             customer_uid=f'buyer-{i}', source_text='咨询', reply_text='您好',
                             sent_at=i, send_status='SENT_UNVERIFIED', status='pending')
                        for i in range(25)]
        class Store:
            def list_items(inner):
                return list(self.records)
        with patch.object(ReplyQualityUI, '_try_bind_store', lambda ui: setattr(ui, '_store', Store())), \
             patch.object(ReplyQualityUI, '_try_bind_registry', lambda ui: None):
            self.ui = ReplyQualityUI()
        self.ui._timer.stop()
        self.addCleanup(self.ui.deleteLater)

    def test_corrected_reply_identifies_text_and_original_send_status(self):
        self.records[-1].update(edited_reply=True, status="done", reply_text="人工复核内容")
        self.ui.reload()
        self.ui.status_filter.setCurrentText("已处理")
        self.ui.buyer_edit.setText("buyer-24")
        self.ui.search_button.click()
        reply = self.ui.table.item(0, 4)
        self.assertIn("人工修正：人工复核内容", reply.text())
        self.assertIn("状态对应原回复记录", reply.toolTip())
        self.assertEqual(self.ui.table.cellWidget(0, 5).text(), "已修正")

        def inspect_dialog(dialog):
            self.assertEqual(dialog.windowTitle(), "查看质检记录")
            source = dialog.findChild(QTextEdit, "qualityEditSource")
            corrected = dialog.findChild(QTextEdit, "qualityEditCurrentReply")
            self.assertEqual(source.toPlainText(), "咨询")
            self.assertEqual(corrected.toPlainText(), "人工复核内容")
            self.assertTrue(source.isReadOnly())
            self.assertTrue(corrected.isReadOnly())
            self.assertIsNone(dialog.findChild(QPlainTextEdit))
            return QDialog.DialogCode.Rejected

        with patch.object(QDialog, "exec", inspect_dialog):
            self.records[-1]["reply_text"] = "刷新前尚未展示的内容"
            self.ui.table.cellDoubleClicked.emit(0, 4)

    def test_hidden_quality_page_stops_refresh_and_reopens_with_filters(self):
        self.ui.show()
        self.assertTrue(self.ui._timer.isActive())
        self.ui.buyer_edit.setText("buyer-24")
        self.ui.search_button.click()
        self.ui.hide()
        self.assertFalse(self.ui._timer.isActive())
        self.records[-1]["reply_text"] = "Updated reply"
        self.ui.show()
        self.assertTrue(self.ui._timer.isActive())
        self.assertEqual(self.ui.buyer_edit.text(), "buyer-24")
        self.assertEqual([row["key"] for row in self.ui._filtered], ["key-24"])
        self.assertEqual(self.ui.table.item(0, 4).text(), "Updated reply")

    def test_record_time_column_does_not_claim_platform_message_time(self):
        header = self.ui.table.horizontalHeader()
        self.assertEqual(header.visualIndex(6), 3)
        self.assertEqual(self.ui.table.horizontalHeaderItem(6).text(), '记录时间')
        self.assertIn("本地记录时间", self.ui.table.horizontalHeaderItem(6).toolTip())
        first = self.ui.table.item(0, 6)
        self.assertEqual(first.toolTip(), self.ui.table.horizontalHeaderItem(6).toolTip())
        from ui.reply_quality_ui import _record_time
        for value in (None, 0, -1, True, float('nan'), float('inf')):
            self.assertEqual(_record_time(value), '未记录')

    def test_invalid_legacy_timestamps_do_not_hide_other_records(self):
        values = ('invalid', None, float('nan'), float('inf'), True)
        for record, value in zip(self.records, values):
            record['sent_at'] = value
        self.ui.reload()
        self.assertTrue(self.ui.table.isEnabled())
        self.assertEqual(len(self.ui._records), 25)
        self.assertEqual(self.ui._records[0]['sent_at'], 24)
        self.assertEqual({r['key'] for r in self.ui._records[-5:]},
                         {f'key-{i}' for i in range(5)})
        self.ui._turn_page(1)
        for row in range(5):
            self.assertEqual(self.ui.table.item(row, 6).text(), '未记录')

    def test_refresh_keeps_page_selection_and_exposes_actual_status(self):
        self.ui._turn_page(1)
        self.ui.table.selectRow(2)
        selected = self.ui.table.item(2, 0).data(Qt.ItemDataRole.UserRole)
        self.ui.reload()
        self.assertEqual(self.ui._page, 1)
        self.assertEqual(self.ui.table.item(self.ui.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), selected)
        self.assertEqual(self.ui.table.horizontalHeaderItem(2).text(), '买家')
        self.assertIn('SENT_UNVERIFIED', self.ui.table.item(2, 4).toolTip())
        self.assertIn('发送结果待核验', self.ui.table.item(2, 4).toolTip())
        self.assertIn('本地发送记录', self.ui.table.item(2, 4).toolTip())
        self.ui.search_edit.setText('buyer-0')
        self.ui.search_button.click()
        self.assertEqual(self.ui._page, 0)
        self.assertEqual(self.ui.table.rowCount(), 1)

    def test_refresh_follows_selected_record_across_page_boundary(self):
        self.ui.table.selectRow(19)
        selected = self.ui.table.item(19, 0).data(Qt.ItemDataRole.UserRole)
        self.records.append(dict(self.records[0], key="newer", sent_at=100))
        self.ui.reload()

        self.assertEqual(self.ui._page, 1)
        current = self.ui.table.item(self.ui.table.currentRow(), 0)
        self.assertEqual(current.data(Qt.ItemDataRole.UserRole), selected)

    def test_refresh_keeps_selected_record_visible_when_row_moves_within_page(self):
        self.ui.table.selectRow(5)
        key = self.ui.table.item(5, 0).data(Qt.ItemDataRole.UserRole)
        self.records.append(dict(self.records[0], key="newer", sent_at=100))
        with patch.object(self.ui.table, "scrollToItem", wraps=self.ui.table.scrollToItem) as scroll:
            self.ui.reload()
            self.assertEqual(self.ui._page, 0)
            self.assertEqual(self.ui.table.currentRow(), 6)
            scroll.assert_called_once()
            self.assertEqual(scroll.call_args.args[0].data(Qt.ItemDataRole.UserRole), key)

    def test_refresh_does_not_follow_a_cleared_selection(self):
        self.ui.table.selectRow(19)
        self.ui.table.clearSelection()
        self.assertEqual(self.ui.table.currentRow(), 19)
        self.records.append(dict(self.records[0], key="newer", sent_at=100))
        self.ui.reload()

        self.assertEqual(self.ui._page, 0)
        self.assertFalse(self.ui.table.selectedItems())

    def test_customer_text_and_flagged_reply_tooltips_are_literal(self):
        self.records[-1].update(customer_uid='<b>买家</b>',
                                source_text='<b>买家问题</b> &amp;\n第二行',
                                reply_text='<a href="https://example.invalid">回复</a>')
        issue = {'kind_label': '<b>提示</b>', 'term': '<img src="bad">'}
        with patch('core.reply_quality_check.check_reply', return_value=[issue]), \
             patch('core.reply_quality_check.dedupe_terms', return_value=[issue]):
            self.ui.reload()
        document = QTextDocument()
        for column, expected in ((2, self.records[-1]['customer_uid']),
                                 (3, self.records[-1]['source_text'])):
            document.setHtml(self.ui.table.item(0, column).toolTip())
            self.assertEqual(document.toPlainText(), expected)
        document.setHtml(self.ui.table.item(0, 4).toolTip())
        self.assertIn(self.records[-1]['reply_text'], document.toPlainText())
        self.assertIn('质检问题：<b>提示</b>「<img src="bad">」', document.toPlainText())
        self.assertIn('SENT_UNVERIFIED', document.toPlainText())

    def test_edit_quality_issue_details_use_plain_text(self):
        item = self.records[0]
        issue = {'kind_label': '<b>提示</b>', 'term': '<img src="bad">',
                 'advice': '<a href="https://example.invalid">建议</a>'}
        captured = {}
        def inspect_dialog(dialog):
            label = dialog.findChild(QLabel, 'qualityEditIssues')
            captured['format'] = label.textFormat()
            captured['text'] = label.text()
            return QDialog.DialogCode.Rejected
        with patch('core.reply_quality_check.check_reply', return_value=[issue]), \
             patch('core.reply_quality_check.dedupe_terms', return_value=[issue]), \
             patch.object(QDialog, 'exec', new=inspect_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['format'], Qt.TextFormat.PlainText)
        self.assertIn(issue['term'], captured['text'])

    def test_long_quality_details_scroll_without_hiding_editor(self):
        item = self.records[0]
        issue = {'kind_label': '提示', 'term': '示例', 'advice': '较长的质检说明' * 300}
        captured = {}
        def inspect_dialog(dialog):
            dialog.resize(560, 520)
            dialog.show()
            self.app.processEvents()
            area = dialog.findChild(QScrollArea, 'qualityEditIssuesArea')
            editor = dialog.findChild(QPlainTextEdit)
            save = next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存')
            captured['scroll_max'] = area.verticalScrollBar().maximum()
            captured['full_text'] = area.widget().text()
            captured['editor_height'] = editor.height()
            captured['save_visible'] = save.mapTo(dialog, save.rect().bottomRight()).y() < dialog.height()
            dialog.hide()
            return QDialog.DialogCode.Rejected
        with patch('core.reply_quality_check.check_reply', return_value=[issue]), \
             patch('core.reply_quality_check.dedupe_terms', return_value=[issue]), \
             patch.object(QDialog, 'exec', new=inspect_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertGreater(captured['scroll_max'], 0)
        self.assertIn(issue['advice'], captured['full_text'])
        self.assertGreaterEqual(captured['editor_height'], 50)
        self.assertTrue(captured['save_visible'])

    def test_long_shop_and_platform_names_keep_columns_usable(self):
        long_platform = '<b>' + '平台' * 100 + '</b>'
        long_shop = '<b>' + '店铺' * 100 + '</b>'
        self.records[-1].update(platform=long_platform, shop_id=long_shop)
        self.ui.resize(960, 600)
        self.ui.show()
        self.app.processEvents()
        self.ui.reload()
        self.app.processEvents()
        self.assertLessEqual(self.ui.table.columnWidth(0), 110)
        self.assertLessEqual(self.ui.table.columnWidth(1), 170)
        document = QTextDocument()
        for column, expected in ((0, long_platform), (1, long_shop)):
            document.setHtml(self.ui.table.item(0, column).toolTip())
            self.assertEqual(document.toPlainText(), expected)
        self.ui.table.setColumnWidth(1, 180)
        self.ui.reload()
        self.assertEqual(self.ui.table.columnWidth(1), 180)
        self.ui.close()

    def test_refresh_keeps_visible_row_widgets_and_scroll_when_unchanged(self):
        self.ui.resize(700, 400)
        self.ui.show()
        self.app.processEvents()
        bar = self.ui.table.verticalScrollBar()
        bar.setValue(min(5, bar.maximum()))
        self.assertGreater(bar.value(), 0)
        value = bar.value()
        cell = self.ui.table.cellWidget(5, 5)
        self.ui.reload()
        self.assertIs(self.ui.table.cellWidget(5, 5), cell)
        self.assertEqual(bar.value(), value)
        self.records[10]['reply_text'] = '更新后的回复'
        self.ui.reload()
        self.assertIsNot(self.ui.table.cellWidget(5, 5), cell)
        self.assertEqual(bar.value(), value)
        self.ui.close()

    def test_narrow_table_preserves_horizontal_position_after_rows_change(self):
        self.ui.resize(400, 620)
        self.ui.show()
        self.app.processEvents()
        bar = self.ui.table.horizontalScrollBar()
        bar.setValue(220)
        self.assertEqual(bar.value(), 220)
        self.records[-1]["reply_text"] = "Updated reply"
        self.ui.reload()
        self.app.processEvents()
        self.assertEqual(bar.value(), 220)
        self.assertEqual(self.ui.table.item(0, 4).text(), "Updated reply")
        self.ui.next_button.click()
        self.assertEqual(bar.value(), 220)

    def test_filter_change_during_table_rebuild_displays_latest_filter(self):
        self.records[-1]['reply_text'] = '需要刷新'
        invoked = []
        def filter_during_insert(*_args):
            if invoked:
                return
            invoked.append(True)
            self.ui.search_edit.setText('buyer-0')
            self.ui._search_clicked()
        self.ui.table.model().rowsInserted.connect(filter_during_insert)
        self.ui.reload()
        self.app.processEvents()
        self.assertEqual(len(invoked), 1)
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 2).text(), 'buyer-0')
        self.assertIn('共 1 条', self.ui.page_label.text())

    def test_older_refresh_result_cannot_replace_nested_newer_refresh(self):
        old = [dict(self.records[0], reply_text='旧记录')]
        new = [dict(self.records[1], reply_text='新记录')]
        calls = []
        def read():
            calls.append(True)
            if len(calls) == 1:
                self.ui.reload()
                return old
            return new
        with patch.object(self.ui._store, 'list_items', side_effect=read):
            self.ui.reload()
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 2).text(), 'buyer-1')
        self.assertIn('新记录', self.ui.table.item(0, 4).text())

    def test_older_refresh_error_cannot_disable_newer_success(self):
        new = [dict(self.records[1], reply_text='新记录')]
        calls = []
        def read():
            calls.append(True)
            if len(calls) == 1:
                self.ui.reload()
                raise RuntimeError('旧请求失败')
            return new
        with patch.object(self.ui._store, 'list_items', side_effect=read):
            self.ui.reload()
        self.assertTrue(self.ui.table.isEnabled())
        self.assertEqual(self.ui.table.item(0, 2).text(), 'buyer-1')
        self.assertNotIn('读取失败', self.ui.status_note.text())

    def test_refresh_defers_open_platform_menu_and_keeps_selection(self):
        combo = self.ui.platform_filter
        combo.setCurrentIndex(combo.findData('douyin'))
        self.records.append(dict(key='pdd', platform='pinduoduo', shop_id='shop',
                                 customer_uid='buyer', source_text='咨询', reply_text='您好',
                                 sent_at=30, send_status='SENT', status='pending'))
        with patch.object(combo, 'dropMenu', SimpleNamespace(isVisible=lambda: True)), \
             patch.object(combo, 'clear', wraps=combo.clear) as clear:
            self.ui.reload()
            clear.assert_not_called()
            self.assertEqual(combo.currentData(), 'douyin')
        self.ui.reload()
        self.assertEqual(combo.currentData(), 'douyin')
        self.assertGreater(combo.findData('pinduoduo'), 0)

    def test_refresh_clamps_page_if_records_disappear(self):
        self.ui._turn_page(1)
        self.records[:] = self.records[:3]
        self.ui.reload()
        self.assertEqual(self.ui._page, 0)
        self.assertEqual(self.ui.table.rowCount(), 3)

    def test_empty_source_reports_uncertainty_but_empty_filter_does_not(self):
        self.ui.search_edit.setText('没有匹配的买家')
        self.ui._search_clicked()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertEqual(self.ui.page_label.text(), "没有符合筛选条件的记录")
        self.assertNotIn('读取异常', self.ui.status_note.text())
        self.records.clear()
        self.ui.reload()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertIn('可能为空或读取异常', self.ui.status_note.text())
        self.assertFalse(self.ui.table.isEnabled())
        self.records.append(dict(key='new', platform='douyin', shop_id='shop',
                                 customer_uid='buyer', source_text='咨询', reply_text='您好',
                                 sent_at=30, send_status='SENT', status='pending'))
        self.ui.reload()
        self.assertNotIn('读取异常', self.ui.status_note.text())
        self.assertTrue(self.ui.table.isEnabled())

    def test_empty_source_preserves_stale_selection_but_disables_actions(self):
        self.ui.table.selectRow(2)
        key = self.ui.table.item(2, 0).data(Qt.ItemDataRole.UserRole)
        self.records.clear()
        self.ui.reload()
        self.assertFalse(self.ui.table.isEnabled())
        self.assertEqual(self.ui.table.rowCount(), 20)
        self.assertEqual(self.ui.table.item(self.ui.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), key)
        self.assertIn('保留上次显示', self.ui.status_note.text())
        self.assertIn('操作已暂停', self.ui.status_note.text())

    def test_queued_row_click_rejects_replacement_source_with_equal_record(self):
        buttons = self.ui.table.cellWidget(0, 5).findChildren(QPushButton)
        replacement = SimpleNamespace(list_items=lambda: list(self.records), mark_done=Mock())
        self.ui._store = replacement
        with patch.object(self.ui, "_edit_reply") as edit:
            for button in buttons:
                button.click()
        edit.assert_not_called()
        replacement.mark_done.assert_not_called()
        self.assertIn("质检数据源已变化", self.ui.status_note.text())

    def test_replacement_store_does_not_inherit_selection_for_an_equal_key(self):
        self.ui._turn_page(1)
        self.ui.table.selectRow(2)
        self.ui._store = SimpleNamespace(list_items=lambda: list(self.records))
        self.ui.reload()

        self.assertEqual(self.ui._page, 0)
        self.assertFalse(self.ui.table.selectedItems())

    def test_empty_replacement_store_does_not_show_previous_store_rows(self):
        self.ui._store = SimpleNamespace(list_items=lambda: [])
        self.ui.reload()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertEqual(self.ui.page_label.text(), "暂无可显示记录")
        self.assertTrue(self.ui.table.isEnabled())
        self.assertIn('可能为空或读取异常', self.ui.status_note.text())

    def test_refresh_and_status_filter_keep_unsubmitted_search_as_draft(self):
        self.ui._turn_page(1)
        self.ui.search_edit.setText('buyer-0')
        self.ui.reload()
        self.assertEqual(self.ui._page, 1)
        self.assertEqual(len(self.ui._filtered), 25)
        self.assertEqual(self.ui.search_edit.text(), 'buyer-0')
        self.ui.status_filter.setCurrentIndex(2)
        self.assertEqual(len(self.ui._filtered), 25)
        self.ui.search_button.click()
        self.assertEqual(len(self.ui._filtered), 1)
        self.ui.search_edit.setText('未提交')
        self.ui.reload()
        self.assertEqual(len(self.ui._filtered), 1)
        self.assertEqual(self.ui.search_edit.text(), '未提交')
        self.ui.reset_button.click()
        self.assertEqual(len(self.ui._filtered), 25)
        self.assertEqual(self.ui.search_edit.text(), '')
        self.ui.search_edit.setText('buyer-1')
        QTest.keyClick(self.ui.search_edit, Qt.Key.Key_Return)
        self.assertEqual(len(self.ui._filtered), 11)

    def test_periodic_reload_recovers_an_initially_unavailable_store(self):
        store = self.ui._store
        self.ui._store = None
        with patch.object(self.ui, "_try_bind_store") as bind:
            self.ui._timer.timeout.emit()
            bind.assert_called_once()
            self.assertFalse(self.ui.table.isEnabled())
            self.assertIn("自动重试", self.ui.status_note.text())
        with patch.object(self.ui, "_try_bind_store", side_effect=lambda: setattr(self.ui, "_store", store)):
            self.ui._timer.timeout.emit()
        self.assertTrue(self.ui.table.isEnabled())
        self.assertGreater(self.ui.table.rowCount(), 0)
        self.assertTrue(self.ui.retry_button.isHidden())

    def test_read_failure_preserves_page_and_disables_stale_actions_until_recovery(self):
        self.ui._turn_page(1)
        self.ui.table.selectRow(1)
        selected = self.ui.table.item(1, 0).data(Qt.ItemDataRole.UserRole)
        with patch.object(self.ui._store, 'list_items', side_effect=RuntimeError('unavailable')):
            self.ui.reload()
        self.assertEqual(self.ui._page, 1)
        self.assertEqual(self.ui.table.item(self.ui.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), selected)
        self.assertFalse(self.ui.table.isEnabled())
        self.assertIn('读取失败', self.ui.status_note.text())
        self.assertFalse(self.ui.retry_button.isHidden())
        self.ui.retry_button.click()
        self.assertTrue(self.ui.retry_button.isHidden())
        self.assertTrue(self.ui.table.isEnabled())
        self.assertEqual(self.ui._page, 1)
        self.assertEqual(self.ui.table.item(self.ui.table.currentRow(), 0).data(Qt.ItemDataRole.UserRole), selected)

    def test_reload_disables_actions_when_record_keys_are_missing_or_duplicate(self):
        store = self.ui._store
        first = self.records[0]
        original_count = self.ui.table.rowCount()
        for invalid in ([first, {}], [first, dict(first)]):
            with self.subTest(invalid=invalid), patch.object(store, "list_items", return_value=invalid):
                self.ui.reload()
                self.assertFalse(self.ui.table.isEnabled())
                self.assertEqual(self.ui.table.rowCount(), original_count)
                self.assertIn("读取失败", self.ui.status_note.text())
        self.ui.reload()
        self.assertTrue(self.ui.table.isEnabled())

    def test_replacement_source_read_failure_hides_previous_records(self):
        original_store = self.ui._store
        self.assertGreater(self.ui.table.rowCount(), 0)
        replacement = Mock()
        replacement.list_items.side_effect = RuntimeError("unavailable")
        self.ui._store = replacement
        self.ui.reload()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.assertFalse(self.ui.table.isEnabled())
        self.assertIn("读取失败", self.ui.status_note.text())
        self.ui._store = original_store
        self.ui.reload()
        self.assertGreater(self.ui.table.rowCount(), 0)
        self.assertTrue(self.ui.table.isEnabled())

    def test_edit_keeps_draft_when_record_changes_during_dialog(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        captured = {}
        def exec_dialog(dialog):
            edit = dialog.findChild(QPlainTextEdit)
            edit.setPlainText('人工草稿')
            item['source_text'] = '更新后的问题'
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            captured['draft'] = edit.toPlainText()
            captured['warning'] = dialog.findChild(QLabel, 'qualityEditValidation').text()
            return dialog.result()
        with patch.object(QDialog, 'exec', new=exec_dialog), \
             patch.object(self.ui, '_add_reply_to_strategy') as add:
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['draft'], '人工草稿')
        self.assertIn('记录已变化', captured['warning'])
        self.ui._store.update_reply.assert_not_called()
        add.assert_not_called()

    def test_edit_keeps_draft_if_record_changes_after_accept(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        captured = {}
        def exec_dialog(dialog):
            edit = dialog.findChild(QPlainTextEdit)
            if 'first' not in captured:
                captured['first'] = True
                edit.setPlainText('需要保留的人工草稿')
                next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
                self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
                item['source_text'] = '关闭弹窗时变化的消息'
                return QDialog.DialogCode.Accepted
            captured['draft'] = edit.toPlainText()
            captured['warning'] = dialog.findChild(QLabel, 'qualityEditValidation').text()
            return QDialog.DialogCode.Rejected
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['draft'], '需要保留的人工草稿')
        self.assertIn('记录已变化', captured['warning'])
        self.ui._store.update_reply.assert_not_called()

    def test_real_dialog_preserves_draft_if_record_changes_on_close(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        original_exec = QDialog.exec
        captured = {}
        def exec_dialog(dialog):
            edit = dialog.findChild(QPlainTextEdit)
            if 'opened' not in captured:
                captured['opened'] = True
                edit.setPlainText('真实弹窗中的草稿')
                dialog.finished.connect(lambda _result: item.update(source_text='关闭期间的新内容'))
                button = next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存')
                QTimer.singleShot(0, button.click)
            else:
                def inspect_and_close():
                    captured['draft'] = edit.toPlainText()
                    captured['warning'] = dialog.findChild(QLabel, 'qualityEditValidation').text()
                    dialog.reject()
                QTimer.singleShot(0, inspect_and_close)
            return original_exec(dialog)
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['draft'], '真实弹窗中的草稿')
        self.assertIn('记录已变化', captured['warning'])
        self.ui._store.update_reply.assert_not_called()

    def test_mark_done_rechecks_the_record_displayed_on_the_row(self):
        self.ui._store.mark_done = Mock(return_value=True)
        cell = self.ui.table.cellWidget(0, 5)
        button = next(b for b in cell.findChildren(QPushButton) if b.text() == '标记已处理')
        self.records[-1]['source_text'] = '新问题'
        button.click()
        self.ui._store.mark_done.assert_not_called()
        self.assertIn('记录已变化', self.ui.status_note.text())
        self.ui.reload()
        cell = self.ui.table.cellWidget(0, 5)
        next(b for b in cell.findChildren(QPushButton) if b.text() == '标记已处理').click()
        self.ui._store.mark_done.assert_called_once_with(self.records[-1]['key'])

    def test_mark_done_rejects_incomplete_source_data(self):
        item = self.records[0]
        store = self.ui._store
        store.list_items = Mock(return_value=[item, {}])
        store.mark_done = Mock(return_value=True)

        self.ui._mark_done(item["key"], item)

        store.mark_done.assert_not_called()
        self.assertIn("记录已变化", self.ui.status_note.text())

    def test_mark_done_distinguishes_write_and_refresh_results(self):
        item = self.records[0]
        self.ui._store.mark_done = Mock(side_effect=RuntimeError('uncertain write'))
        self.ui._mark_done(item['key'], item)
        self.assertIn('结果待核验', self.ui.status_note.text())
        self.ui._store.mark_done = Mock(return_value=True)
        with patch.object(self.ui, 'reload', side_effect=RuntimeError('refresh failed')):
            self.ui._mark_done(item['key'], item)
        self.assertIn('已标记为已处理', self.ui.status_note.text())
        self.assertIn('列表刷新失败', self.ui.status_note.text())
        self.ui._store.mark_done = Mock(return_value=False)
        self.ui._mark_done(item['key'], item)
        self.assertIn('未生效', self.ui.status_note.text())

    def test_edit_reports_success_when_record_reload_handles_a_read_error(self):
        item = self.records[0]

        def save(*_args, **_kwargs):
            self.ui._store.list_items = Mock(side_effect=RuntimeError("unavailable"))
            return True

        def exec_dialog(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText("人工草稿")
            next(button for button in dialog.findChildren(QPushButton) if button.text() == "保存").click()
            return dialog.result()

        self.ui._store.update_reply = Mock(side_effect=save)
        with patch.object(QDialog, "exec", new=exec_dialog):
            self.ui._edit_reply(item["key"], item)

        self.assertIn("修正已保存", self.ui.status_note.text())
        self.assertIn("读取失败", self.ui.status_note.text())
        self.assertFalse(self.ui.table.isEnabled())

    def test_edit_saves_when_same_record_is_still_current(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        def exec_dialog(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText('人工草稿')
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            return dialog.result()
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.ui._store.update_reply.assert_called_once_with(item['key'], '人工草稿', mark_done=True)

    def test_edit_rejects_oversized_reply_without_truncating_draft(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        captured = {}
        def exec_dialog(dialog):
            edit = dialog.findChild(QPlainTextEdit)
            edit.setPlainText('衣' * 4001)
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            captured['draft'] = edit.toPlainText()
            captured['warning'] = dialog.findChild(QLabel, 'qualityEditValidation').text()
            return dialog.result()
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['draft'], '衣' * 4001)
        self.assertIn('4000', captured['warning'])
        self.ui._store.update_reply.assert_not_called()

    def test_edit_accepts_reply_at_service_limit(self):
        item = self.records[0]
        self.ui._store.update_reply = Mock(return_value=True)
        def exec_dialog(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText('衣' * 4000)
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            return dialog.result()
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.ui._store.update_reply.assert_called_once_with(item['key'], '衣' * 4000, mark_done=True)

    def test_edit_reports_write_and_refresh_outcomes_separately(self):
        item = self.records[0]
        def exec_dialog(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText('人工草稿')
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            return dialog.result()
        self.ui._store.update_reply = Mock(side_effect=RuntimeError('synthetic write uncertainty'))
        with patch.object(QDialog, 'exec', new=exec_dialog), \
             patch.object(self.ui, '_add_reply_to_strategy') as add:
            self.ui._edit_reply(item['key'], item)
        self.assertIn('保存结果待核验', self.ui.status_note.text())
        add.assert_not_called()
        self.ui._store.update_reply = Mock(return_value=True)
        with patch.object(QDialog, 'exec', new=exec_dialog), \
             patch.object(self.ui, 'reload', side_effect=RuntimeError('synthetic refresh failure')):
            self.ui._edit_reply(item['key'], item)
        self.assertIn('修正已保存', self.ui.status_note.text())
        self.assertIn('列表刷新失败', self.ui.status_note.text())

    def test_edit_dialog_shows_source_and_reply_as_literal_text(self):
        item = dict(self.records[0], source_text='<b>买家原文</b>', reply_text='<i>原回复</i>')
        captured = {}
        def exec_dialog(dialog):
            captured['source'] = dialog.findChild(QTextEdit, 'qualityEditSource').toPlainText()
            captured['reply'] = dialog.findChild(QTextEdit, 'qualityEditCurrentReply').toPlainText()
            captured['hint'] = dialog.findChild(QCheckBox).toolTip()
            return QDialog.DialogCode.Rejected
        with patch.object(QDialog, 'exec', new=exec_dialog):
            self.ui._edit_reply(item['key'], item)
        self.assertEqual(captured['source'], '<b>买家原文</b>')
        self.assertEqual(captured['reply'], '<i>原回复</i>')
        self.assertIn('取决于', captured['hint'])

    def test_strategy_import_occurs_only_after_record_save_and_reports_result(self):
        item = self.records[0]
        def exec_dialog(dialog):
            dialog.findChild(QPlainTextEdit).setPlainText('人工草稿')
            dialog.findChild(QCheckBox).setChecked(True)
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '保存').click()
            return dialog.result()
        self.ui._store.update_reply = Mock(return_value=False)
        with patch.object(QDialog, 'exec', new=exec_dialog), \
             patch.object(self.ui, '_add_reply_to_strategy') as add:
            self.ui._edit_reply(item['key'], item)
        add.assert_not_called()
        self.ui._store.update_reply = Mock(return_value=True)
        with patch.object(QDialog, 'exec', new=exec_dialog), \
             patch.object(self.ui, '_add_reply_to_strategy', return_value='未加入知识库：店铺映射无法确认') as add:
            self.ui._edit_reply(item['key'], item)
        add.assert_called_once()
        self.assertIn('未加入知识库', self.ui.status_note.text())
        self.assertIn('修正已保存', self.ui.status_note.text())

    def test_strategy_service_is_obtained_from_container(self):
        from core.di_container import container
        from database.knowledge_service import KnowledgeService
        service = Mock()
        sources = [{'platform': 'douyin', 'shop_id': '123', 'internal_id': 8}]
        with patch.object(container, 'get', return_value=service) as get, \
             patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=sources):
            result = self.ui._add_reply_to_strategy(
                {'platform': 'douyin', 'shop_id': '123', 'source_text': '咨询'}, '人工回复')
        get.assert_called_once_with(KnowledgeService)
        service.add_customer_service.assert_called_once_with(
            shop_id=8, title='咨询', content='人工回复')
        self.assertEqual(result, '已加入策略知识库')

    def test_strategy_write_exception_or_unconfirmed_return_is_not_reported_as_absent(self):
        from core.di_container import container
        sources = [{'platform': 'douyin', 'shop_id': '123', 'internal_id': 8}]
        item = {'platform': 'douyin', 'shop_id': '123', 'source_text': '咨询'}
        for outcome in (None, RuntimeError('synthetic failure after commit')):
            service = Mock()
            if isinstance(outcome, Exception):
                service.add_customer_service.side_effect = outcome
            else:
                service.add_customer_service.return_value = outcome
            with self.subTest(outcome=outcome), patch.object(container, 'get', return_value=service), \
                 patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=sources):
                result = self.ui._add_reply_to_strategy(item, '人工回复')
            self.assertIn('结果待核验', result)
            self.assertIn('先检查知识库', result)
            self.assertNotIn('未加入', result)
            service.add_customer_service.assert_called_once()

    def test_ambiguous_or_other_platform_never_writes_strategy(self):
        from core.di_container import container
        source = {'platform': 'douyin', 'shop_id': '123', 'internal_id': 8}
        for sources in ([source, dict(source, internal_id=9)],
                        [dict(source, platform='pinduoduo')], []):
            with self.subTest(sources=sources), \
                 patch.object(container, 'get') as get, \
                 patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=sources):
                result = self.ui._add_reply_to_strategy(
                    {'platform': 'douyin', 'shop_id': '123', 'source_text': '咨询'}, '人工回复')
                self.assertIn('未加入知识库', result)
                get.assert_not_called()

    def test_shop_names_are_scoped_by_platform_and_ambiguous_names_fall_back(self):
        class Registry:
            def list_sessions(inner):
                return [dict(platform='douyin', shop_id='shop', display_name='抖音店'),
                        dict(platform='pinduoduo', shop_id='shop', display_name='拼多多店')]
        self.ui._registry = Registry()
        self.ui.reload()
        self.assertEqual(self.ui.table.item(0, 1).text(), '抖音店')
        self.assertEqual(self.ui._shop_name('pinduoduo', 'shop'), '拼多多店')
        with patch.object(self.ui._registry, 'list_sessions', return_value=[
            dict(platform='douyin', shop_id='shop', display_name='店 A'),
            dict(platform='douyin', shop_id='shop', display_name='店 B')]):
            self.ui.reload()
        self.assertEqual(self.ui.table.item(0, 1).text(), 'shop')

    def test_shop_name_cache_recovers_without_crossing_registry_boundary(self):
        first = Mock()
        first.list_sessions.return_value = [
            dict(platform="douyin", shop_id="shop", display_name="原店名")
        ]
        self.ui._registry = first
        self.ui.reload()
        self.ui.shop_filter.setCurrentIndex(self.ui.shop_filter.findData(("douyin", "shop")))

        first.list_sessions.side_effect = RuntimeError("unavailable")
        self.ui.reload()
        self.assertEqual(self.ui.table.item(0, 1).text(), "原店名")

        replacement = Mock()
        replacement.list_sessions.side_effect = RuntimeError("unavailable")
        self.ui._registry = replacement
        self.ui.reload()
        self.assertEqual(self.ui.table.item(0, 1).text(), "shop")

        replacement.list_sessions.side_effect = None
        replacement.list_sessions.return_value = [
            dict(platform="douyin", shop_id="shop", display_name="新店名")
        ]
        self.ui.reload()
        self.assertEqual(self.ui.table.item(0, 1).text(), "新店名")
        self.assertEqual(self.ui.shop_filter.currentData(), ("douyin", "shop"))

    def test_narrow_table_prioritizes_buyer_question_and_reply(self):
        self.ui.resize(400, 620)
        self.ui.show()
        self.app.processEvents()
        header = self.ui.table.horizontalHeader()
        self.assertEqual([header.logicalIndex(i) for i in range(3)], [3, 4, 5])
        self.assertLessEqual(
            header.sectionViewportPosition(4) + header.sectionSize(4),
            self.ui.table.viewport().width(),
        )
        self.ui.resize(720, 620)
        self.app.processEvents()
        self.assertEqual([header.logicalIndex(i) for i in range(3)], [3, 4, 5])
        self.assertLessEqual(
            header.sectionViewportPosition(5) + header.sectionSize(5),
            self.ui.table.viewport().width(),
        )
        self.ui.resize(1024, 620)
        self.app.processEvents()
        self.assertEqual([header.logicalIndex(i) for i in range(7)], [0, 1, 2, 6, 3, 4, 5])

    def test_filter_controls_fit_a_narrow_workspace(self):
        self.ui.resize(1600, 600)
        self.ui.show()
        self.app.processEvents()
        self.assertFalse(self.ui._filter_compact)
        self.ui.search_edit.setText('未提交搜索')
        self.ui.resize(640, 600)
        self.app.processEvents()
        self.assertLessEqual(self.ui.width(), 640)
        self.assertTrue(self.ui._filter_compact)
        self.assertEqual(self.ui.search_edit.text(), '未提交搜索')
        self.assertLessEqual(self.ui.minimumSizeHint().width(), 640)
        bar = self.ui.findChild(QFrame, 'qualityFilterBar')
        for control in (self.ui.platform_filter, self.ui.shop_filter, self.ui.status_filter, self.ui.buyer_edit, self.ui.search_edit,
                        self.ui.search_button, self.ui.reset_button):
            pos = control.mapTo(bar, control.rect().topLeft())
            self.assertTrue(bar.rect().contains(pos))
            self.assertTrue(bar.rect().contains(pos + control.rect().bottomRight()))
        self.ui.resize(400, 800)
        self.app.processEvents()
        self.assertEqual(self.ui.width(), 400)
        self.assertEqual(self.ui._filter_layout_mode, 'narrow')
        self.assertEqual(self.ui.search_edit.text(), '未提交搜索')
        narrow_controls = (self.ui.platform_filter, self.ui.shop_filter, self.ui.status_filter,
                           self.ui.buyer_edit, self.ui.search_edit, self.ui.search_button, self.ui.reset_button)
        for control in narrow_controls:
            pos = control.mapTo(bar, control.rect().topLeft())
            self.assertTrue(bar.rect().contains(pos + control.rect().bottomRight()))
            self.assertGreater(control.width(), 0)
        for index, first in enumerate(narrow_controls):
            for second in narrow_controls[index + 1:]:
                self.assertFalse(first.geometry().intersects(second.geometry()),
                                 f'{first.objectName()} {first.geometry()} overlaps {second.objectName()} {second.geometry()}')
        for control in (self.ui.prev_button, self.ui.page_label, self.ui.next_button):
            self.assertTrue(self.ui.rect().contains(control.geometry()))
        self.ui.resize(1600, 600)
        self.app.processEvents()
        self.assertFalse(self.ui._filter_compact)
        self.assertEqual(self.ui.search_edit.text(), '未提交搜索')

    def test_filter_reflow_preserves_selection_and_does_not_reload(self):
        self.ui.show()
        self.ui.buyer_edit.setText('buyer-draft')
        self.ui.search_edit.setText('keyword-draft')
        self.ui.status_filter.setCurrentText('已处理')
        before = (self.ui.platform_filter.currentData(), self.ui.shop_filter.currentData(),
                  self.ui.status_filter.currentText(), self.ui.buyer_edit.text(), self.ui.search_edit.text())
        with patch.object(self.ui, 'reload', wraps=self.ui.reload) as reload_mock:
            for width in (1600, 640, 400, 640, 1600):
                self.ui.resize(width, 800)
                self.app.processEvents()
            reload_mock.assert_not_called()
        after = (self.ui.platform_filter.currentData(), self.ui.shop_filter.currentData(),
                 self.ui.status_filter.currentText(), self.ui.buyer_edit.text(), self.ui.search_edit.text())
        self.assertEqual(after, before)

    def test_buyer_and_keyword_filters_combine_only_after_submission(self):
        self.ui.buyer_edit.setText('BUYER-1')
        self.ui.search_edit.setText('咨询')
        self.ui.reload()
        self.assertEqual(len(self.ui._filtered), 25)
        QTest.keyClick(self.ui.buyer_edit, Qt.Key.Key_Return)
        self.assertEqual(len(self.ui._filtered), 11)
        self.ui.search_edit.setText('无关文本')
        self.ui.reload()
        self.assertEqual(len(self.ui._filtered), 11)
        self.ui.reset_button.click()
        self.assertEqual(self.ui.buyer_edit.text(), '')
        self.assertEqual(len(self.ui._filtered), 25)

    def test_buyer_nickname_and_legacy_identifier_remain_searchable(self):
        self.records[-1]["buyer_nickname"] = "尺码咨询"
        self.ui.reload()
        for query in ("码咨询", "buyer-24"):
            self.ui.buyer_edit.setText(query)
            self.ui.search_button.click()
            self.assertEqual([row["key"] for row in self.ui._filtered], ["key-24"])
            self.assertEqual(self.ui.table.item(0, 2).text(), "尺码咨询")
        self.ui.buyer_edit.setText("buyer-23")
        self.ui.search_button.click()
        self.assertEqual(self.ui.table.item(0, 2).text(), "buyer-23")

    def test_nickname_search_keeps_distinct_buyers_and_honors_shop_scope(self):
        self.records[-2]["buyer_nickname"] = "同名买家"
        self.records[-1]["buyer_nickname"] = "同名买家"
        self.records.append(dict(self.records[-1], key="other-shop", shop_id="other"))
        self.ui.reload()
        self.ui.buyer_edit.setText("同名买家")
        self.ui.search_button.click()
        self.assertCountEqual(
            [row["key"] for row in self.ui._filtered],
            ["key-23", "key-24", "other-shop"],
        )
        for shop_id, expected in (("shop", ["key-23", "key-24"]), ("other", ["other-shop"])):
            index = self.ui.shop_filter.findData(("douyin", shop_id))
            self.assertGreater(index, 0)
            self.ui.shop_filter.setCurrentIndex(index)
            self.assertCountEqual([row["key"] for row in self.ui._filtered], expected)
        self.ui.reset_button.click()
        self.assertEqual(len(self.ui._filtered), 26)

    def test_conversation_search_matches_a_phrase_within_one_field(self):
        self.records[-1].update(source_text='询问 尺码', reply_text='查看 尺码表',
                                status='done', edited_reply=True)
        self.ui.status_filter.setCurrentText('全部')
        self.assertIn('含人工修正', self.ui.search_edit.accessibleDescription())
        self.ui.reload()
        for query in ('询问 尺码', '查看 尺码表'):
            self.ui.search_edit.setText(query)
            self.ui.search_button.click()
            self.assertEqual([row['key'] for row in self.ui._filtered], ['key-24'])
        self.ui.search_edit.setText('尺码 查看')
        self.ui.search_button.click()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.ui.reset_button.click()
        self.assertEqual(len(self.ui._filtered), 24)
        self.assertEqual(self.ui.status_filter.currentText(), "待复核")
        self.assertEqual(self.ui._page, 0)

    def test_shop_filter_distinguishes_platforms_and_keeps_selection_during_refresh(self):
        self.records.append(dict(key='pdd', platform='pinduoduo', shop_id='shop',
                                 customer_uid='pdd-buyer', source_text='咨询', reply_text='您好',
                                 sent_at=30, send_status='SENT', status='pending'))
        self.ui.reload()
        index = self.ui.shop_filter.findData(('pinduoduo', 'shop'))
        self.assertGreater(index, 0)
        self.ui.shop_filter.setCurrentIndex(index)
        self.assertEqual([row['key'] for row in self.ui._filtered], ['pdd'])
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('douyin'))
        self.assertIsNone(self.ui.shop_filter.currentData())
        self.assertEqual(len(self.ui._filtered), 25)
        self.ui.platform_filter.setCurrentIndex(0)
        self.ui.shop_filter.setCurrentIndex(self.ui.shop_filter.findData(('pinduoduo', 'shop')))
        self.records.pop()
        self.ui.reload()
        self.assertEqual(self.ui.shop_filter.currentData(), ('pinduoduo', 'shop'))
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.ui.reset_button.click()
        self.assertIsNone(self.ui.shop_filter.currentData())
        self.assertEqual(len(self.ui._filtered), 25)

    def test_shop_filter_distinguishes_same_named_shops_on_one_platform(self):
        self.records.append(dict(self.records[0], key="other-record", shop_id="other"))
        with patch.object(self.ui, "_shop_name", return_value="同名店铺"):
            self.ui.reload()
        combo = self.ui.shop_filter
        first = combo.findData(("douyin", "shop"))
        second = combo.findData(("douyin", "other"))
        self.assertGreater(first, 0)
        self.assertGreater(second, 0)
        self.assertNotEqual(combo.itemText(first), combo.itemText(second))
        combo.setCurrentIndex(second)
        self.assertEqual([row["key"] for row in self.ui._filtered], ["other-record"])

    def test_platform_change_defers_open_shop_menu_reset_without_losing_intent(self):
        self.records.append(dict(key='pdd', platform='pinduoduo', shop_id='shop',
                                 customer_uid='buyer', source_text='咨询', reply_text='您好',
                                 sent_at=30, send_status='SENT', status='pending'))
        self.ui.reload()
        self.ui.shop_filter.setCurrentIndex(self.ui.shop_filter.findData(('pinduoduo', 'shop')))
        with patch.object(self.ui.shop_filter, 'dropMenu', SimpleNamespace(isVisible=lambda: True)):
            self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('douyin'))
            self.assertTrue(self.ui._pending_shop_reset)
        self.ui.reload()
        self.assertIsNone(self.ui.shop_filter.currentData())
        self.assertFalse(self.ui._pending_shop_reset)

