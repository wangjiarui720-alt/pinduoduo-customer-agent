import os
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QMessageBox, QFileDialog, QCheckBox, QPushButton
from core.reception_reply_strategies import ReceptionReplyStrategyStore, ReceptionReplyStrategyError
from ui.reception_strategy_editor import ReceptionStrategyEditorUI


class ReceptionStrategyEditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = ReceptionReplyStrategyStore(Path(self.temp.name) / "rules.json")
        sessions = [
            {"identity_verified": True, "platform": "douyin", "shop_id": "official-1", "display_name": "本店"},
            {"identity_verified": False, "platform": "douyin", "shop_id": "fake-id", "display_name": "未核验"},
            {"identity_verified": True, "platform": "pinduoduo", "shop_id": "official-1", "display_name": "同ID其他平台"},
        ]
        self.host = SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: sessions))
        self.ui = ReceptionStrategyEditorUI(self.host, store=self.store)
        self.changed = Mock()
        self.ui.rules_changed.connect(self.changed)
        self.addCleanup(self.ui.deleteLater)

    def fill_rule(self):
        self.ui.name_edit.setText("发货问答")
        self.ui.keywords_edit.setPlainText("发货\n物流")
        self.ui.reply_edit.setPlainText("请查看订单中的发货时间。")

    def test_compact_layout_preserves_draft_selection_and_explains_import(self):
        first, _ = self.saved_rules()
        self.ui.refresh_rules(select_id=first['id'])
        self.ui.reply_edit.setPlainText('未保存的演示草稿')
        original = self.ui._form()
        before = self.store.path.read_bytes()
        self.changed.reset_mock()
        self.ui.resize(480, 525)
        self.ui.show()
        self.ui._overview_edit(first['id'])
        self.app.processEvents()
        self.assertTrue(self.ui.editor_scroll.isVisible())
        self.assertEqual(self.ui.rule_splitter.orientation(), Qt.Orientation.Vertical)
        self.assertGreaterEqual(self.ui.editor_scroll.height(), 140)
        self.assertFalse(self.ui.details.isVisible())
        self.ui.details_button.click()
        self.assertTrue(self.ui.details.isVisible())
        self.assertIn('不含启用状态', self.ui.details.text())
        self.ui.details_button.click()
        self.ui.resize(1000, 700)
        self.app.processEvents()
        self.assertEqual(self.ui.rule_splitter.orientation(), Qt.Orientation.Horizontal)
        self.assertEqual(self.ui._current_id, first['id'])
        self.assertEqual(self.ui._form(), original)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.changed.assert_not_called()
        self.ui.hide()

    def test_overview_maps_duplicate_names_by_id_and_preserves_drafts(self):
        first = self.store.save_rule({'name': '同名策略', 'keywords': ['甲'], 'reply': '第一条'})
        second = self.store.save_rule({'name': '同名策略', 'keywords': ['乙'], 'reply': '第二条'})
        self.ui.refresh_rules(select_id=first['id'])
        table = self.ui.overview.table
        self.assertEqual(table.rowCount(), 2)
        rows = {table.item(i, 0).data(Qt.ItemDataRole.UserRole): i for i in range(table.rowCount())}
        self.assertEqual(set(rows), {first['id'], second['id']})
        before = self.store.path.read_bytes()
        self.changed.reset_mock()
        table.cellDoubleClicked.emit(rows[first['id']], 0)
        self.ui.reply_edit.setPlainText('第一条未保存草稿')
        self.ui.back_to_overview.click()
        table.cellDoubleClicked.emit(rows[second['id']], 0)
        self.assertEqual(self.ui._current_id, second['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), '第二条')
        self.ui.reply_edit.setPlainText('第二条未保存草稿')
        self.ui.back_to_overview.click()
        table.cellDoubleClicked.emit(rows[first['id']], 0)
        self.assertEqual(self.ui.reply_edit.toPlainText(), '第一条未保存草稿')
        self.ui.search.setText('乙')
        self.assertEqual(table.rowCount(), 1)
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), second['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), '第一条未保存草稿')
        self.ui.search.clear()
        self.assertEqual(self.store.path.read_bytes(), before)
        self.changed.assert_not_called()

    def test_overview_actions_preserve_identity_guards_and_confirmation(self):
        rule = self.store.save_rule({'name': '未核验店铺', 'keywords': ['A'], 'reply': 'A',
                                     'platform': 'douyin', 'shop_id': 'missing-shop'})
        self.ui.refresh_rules()
        table = self.ui.overview.table
        before = self.store.path.read_bytes()
        checkbox = table.cellWidget(0, 1).findChild(QCheckBox)
        checkbox.click()
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertFalse(table.cellWidget(0, 1).findChild(QCheckBox).isChecked())
        self.assertIn('未核验', self.ui.status.text())
        delete = next(button for button in table.cellWidget(0, 4).findChildren(QPushButton)
                      if button.text() == '删除')
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.No):
            delete.click()
        self.assertEqual(self.store.path.read_bytes(), before)
        self.changed.assert_not_called()

    def test_overview_toggle_and_confirmed_delete_target_exact_rule_id(self):
        first = self.store.save_rule({'name': '同名', 'keywords': ['甲'], 'reply': '甲'})
        second = self.store.save_rule({'name': '同名', 'keywords': ['乙'], 'reply': '乙'})
        self.ui.refresh_rules()
        table = self.ui.overview.table
        rows = {table.item(i, 0).data(Qt.ItemDataRole.UserRole): i for i in range(table.rowCount())}
        table.cellWidget(rows[second['id']], 1).findChild(QCheckBox).click()
        state = {r['id']: r for r in self.store.list_rules()}
        self.assertTrue(state[second['id']]['enabled'])
        self.assertFalse(state[first['id']]['enabled'])
        rows = {table.item(i, 0).data(Qt.ItemDataRole.UserRole): i for i in range(table.rowCount())}
        delete = next(button for button in table.cellWidget(rows[first['id']], 4).findChildren(QPushButton)
                      if button.text() == '删除')
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes):
            delete.click()
        self.assertEqual([r['id'] for r in self.store.list_rules()], [second['id']])
        self.assertEqual(self.changed.call_count, 2)

    def test_overview_actions_fit_compact_view(self):
        self.store.save_rule({'name': '演示规则', 'keywords': ['咨询'], 'reply': '演示回复'})
        self.ui.refresh_rules()
        self.ui.resize(480, 525)
        self.ui.show()
        self.app.processEvents()
        table = self.ui.overview.table
        self.assertTrue(table.isVisible())
        self.assertLessEqual(table.columnViewportPosition(4) + table.columnWidth(4), table.viewport().width())
        self.assertEqual(len(table.cellWidget(0, 4).findChildren(QPushButton)), 2)
        self.ui.hide()

    def test_overview_read_failure_is_not_presented_as_empty_list(self):
        with patch.object(self.store, 'list_rules', side_effect=ReceptionReplyStrategyError('模拟读取失败')):
            self.assertFalse(self.ui.refresh_rules())
        self.assertIn('读取失败', self.ui.overview.empty.text())
        self.assertEqual(self.ui.overview.table.rowCount(), 0)
        self.assertFalse(self.ui.new_button.isEnabled())
        self.assertTrue(self.ui.refresh_rules())
        self.assertIn('暂无可显示', self.ui.overview.empty.text())

    def test_toggle_write_then_read_failure_stays_visible_through_filter(self):
        rule = self.store.save_rule({'name': '演示规则', 'keywords': ['咨询'], 'reply': '演示回复'})
        self.ui.refresh_rules()
        checkbox = self.ui.overview.table.cellWidget(0, 1).findChild(QCheckBox)
        with patch.object(self.store, 'list_rules', side_effect=ReceptionReplyStrategyError('模拟读取失败')):
            checkbox.click()
            self.assertTrue(self.ui._read_error)
            self.assertEqual(self.ui.overview.table.rowCount(), 0)
            self.assertIn('读取失败', self.ui.overview.empty.text())
            self.assertIn('启停状态已写入', self.ui.status.text())
            self.assertIn('读取失败', self.ui.status.text())
            self.ui.search.setText('演示')
            self.assertIn('读取失败', self.ui.overview.empty.text())
            self.assertFalse(self.ui.new_button.isEnabled())
            self.assertFalse(self.ui.locate_shop_button.isEnabled())
            self.assertFalse(self.ui.local_shop_id_edit.isEnabled())
            status = self.ui.status.text()
            self.assertFalse(self.ui.locate_local_shop())
            self.assertEqual(self.ui.status.text(), status)
        self.assertTrue(self.store.list_rules()[0]['enabled'])
        self.assertTrue(self.ui.refresh_rules(select_id=rule['id']))
        self.assertTrue(self.ui.locate_shop_button.isEnabled())
        self.assertTrue(self.ui.local_shop_id_edit.isEnabled())
        self.assertTrue(self.ui.overview.table.cellWidget(0, 1).findChild(QCheckBox).isChecked())

    def test_handoff_explains_unconfirmed_risk_interaction_without_saving(self):
        before = self.store.path.exists()
        self.assertIn('JVE 提供建议', self.ui.details.text())
        self.assertIn('高风险信号同时命中', self.ui.handoff_note.text())
        self.assertIn('不能保证', self.ui.handoff_note.text())
        self.assertNotIn('不自动发送', self.ui.handoff_check.text())
        self.ui.handoff_check.setChecked(True)
        self.assertTrue(self.ui._form()['handoff'])
        self.assertEqual(self.store.path.exists(), before)
        self.changed.assert_not_called()

    def test_save_write_then_read_failure_reports_saved_and_requires_refresh(self):
        self.fill_rule()
        with patch.object(self.store, 'list_rules', side_effect=ReceptionReplyStrategyError('模拟读取失败')):
            self.assertFalse(self.ui.save_rule())
            self.assertIn('规则已写入', self.ui.status.text())
            self.assertIn('读取失败', self.ui.overview.empty.text())
        self.assertEqual(self.store.list_rules()[0]['name'], '发货问答')
        self.assertTrue(self.ui.refresh_rules())

    def test_delete_write_then_read_failure_reports_deletion(self):
        rule = self.store.save_rule({'name': '待删除', 'keywords': ['咨询'], 'reply': '回复'})
        self.ui.refresh_rules(select_id=rule['id'])
        before_delete = self.store.list_rules()
        with patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
                patch.object(self.store, 'list_rules', side_effect=[before_delete, ReceptionReplyStrategyError('模拟读取失败')]):
            self.assertFalse(self.ui.delete_rule())
            self.assertIn('规则已删除', self.ui.status.text())
            self.assertIn('读取失败', self.ui.overview.empty.text())
        self.assertEqual(self.store.list_rules(), [])
        self.assertTrue(self.ui.refresh_rules())

    def test_empty_is_read_only_and_scope_contains_only_verified_native_accounts(self):
        self.assertFalse(self.store.path.exists())
        self.assertFalse(self.ui.enabled_check.isChecked())
        self.assertFalse(self.ui.direct_check.isChecked())
        self.assertEqual(self.ui.scope_combo.count(), 3)
        self.assertEqual(self.ui.scope_combo.itemData(1), ("douyin", "official-1"))
        self.assertEqual(self.ui.scope_combo.itemData(2), ("pinduoduo", "official-1"))

    def test_shop_list_context_includes_global_rules_but_excludes_other_platform_and_keeps_draft(self):
        sessions = self.host.registry.list_sessions()
        for index, session in enumerate(sessions):
            session["session_id"] = str(index)
        a, b = self.saved_rules()
        other = self.store.save_rule({"name": "other", "keywords": ["hi"], "reply": "reply",
                                      "platform": "pinduoduo", "shop_id": "official-1"})
        self.ui.refresh_rules(select_id=other["id"])
        self.ui.reply_edit.setPlainText("keep unrelated unsaved draft")
        original = self.ui._form()
        before = self.store.path.read_bytes()
        self.ui.show_shop_rules("0")
        ids = {self.ui.rule_list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.ui.rule_list.count())}
        self.assertEqual(ids, {a["id"], b["id"]})
        self.assertEqual(self.ui._form(), original)
        self.ui.show_shop_rules("1")
        self.assertEqual(self.ui.rule_list.count(), 0)
        self.assertIn("尚未核验", self.ui.shop_filter_note.text())
        self.ui.clear_shop_filter()
        self.assertEqual(self.ui.rule_list.count(), 3)
        self.assertEqual(self.ui._form(), original)
        self.assertEqual(self.store.path.read_bytes(), before)
        self.changed.assert_not_called()

    def test_copied_local_id_resolves_to_exact_official_rule_scope_without_mutation(self):
        from core.embedded_sessions import EmbeddedSessionRegistry
        from core.reception_shop_directory import ReceptionShopDirectory
        registry = EmbeddedSessionRegistry(Path(self.temp.name) / "sessions.json")
        session = registry.create("douyin", "测试店")
        registry.bind_verified_identity(session["session_id"], {
            "success": True, "platform": "douyin", "shop_id": "official-1", "user_id": "operator",
        })
        self.host.registry = registry
        number = ReceptionShopDirectory(registry).synchronize(registry.list_sessions())[session["session_id"]]
        a, b = self.saved_rules()
        self.ui.reply_edit.setPlainText("原规则未保存内容")
        form = self.ui._form()
        original_rules = self.store.path.read_bytes()
        original_sessions = registry.path.read_bytes()
        self.ui.local_shop_id_edit.setText(str(number))
        self.assertTrue(self.ui.locate_local_shop())
        self.assertEqual(self.ui._list_shop_scope, ("douyin", "official-1"))
        self.assertEqual(self.ui.rule_list.count(), 2)
        self.assertEqual(self.ui._form(), form)
        self.assertEqual(registry.path.read_bytes(), original_sessions)
        registry.remove(session["session_id"])
        self.assertFalse(self.ui.locate_local_shop())
        self.assertIn("已删除", self.ui.status.text())
        self.assertEqual(self.store.path.read_bytes(), original_rules)
        self.changed.assert_not_called()

    def test_real_create_edit_toggle_search_delete_and_changed_signal(self):
        self.fill_rule()
        self.ui.scope_combo.setCurrentIndex(1)
        self.assertTrue(self.ui.save_rule())
        saved = self.store.list_rules()[0]
        self.assertEqual(saved["platform"], "douyin")
        self.assertEqual(saved["shop_id"], "official-1")
        self.assertFalse(saved["enabled"])
        self.changed.assert_called_once_with()
        self.ui.reply_edit.setPlainText("修改后的实际回复")
        self.assertTrue(self.ui.save_rule())
        self.assertEqual(self.store.list_rules()[0]["id"], saved["id"])
        self.assertEqual(self.store.list_rules()[0]["reply"], "修改后的实际回复")
        self.assertTrue(self.ui.toggle_rule())
        self.assertTrue(self.store.list_rules()[0]["enabled"])
        self.assertTrue(self.ui.enabled_check.isChecked())
        self.ui.search.setText("无匹配")
        self.assertEqual(self.ui.rule_list.count(), 0)
        self.ui.search.clear()
        self.assertEqual(self.ui.rule_list.count(), 1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No):
            self.assertFalse(self.ui.delete_rule())
        self.assertEqual(len(self.store.list_rules()), 1)
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(self.ui.delete_rule())
        self.assertEqual(self.store.list_rules(), [])
        self.assertEqual(self.changed.call_count, 4)

    def test_save_failure_preserves_form_and_does_not_emit_success(self):
        self.fill_rule()
        with patch.object(self.store, "save_rule", side_effect=ReceptionReplyStrategyError("磁盘不可写")):
            self.assertFalse(self.ui.save_rule())
        self.changed.assert_not_called()
        self.assertIn("保存失败", self.ui.status.text())
        self.assertEqual(self.ui.name_edit.text(), "发货问答")
        self.assertFalse(self.store.path.exists())

    def test_corrupt_file_disables_mutation_until_explicit_refresh(self):
        self.store.path.write_text("invalid json", encoding="utf-8")
        self.assertFalse(self.ui.refresh_rules())
        self.assertFalse(self.ui.save_button.isEnabled())
        self.assertFalse(self.ui.new_button.isEnabled())
        self.assertFalse(self.ui.save_rule())
        self.assertEqual(self.store.path.read_text(encoding="utf-8"), "invalid json")
        self.store.path.unlink()
        self.assertTrue(self.ui.refresh_rules())
        self.assertTrue(self.ui.save_button.isEnabled())
        self.assertFalse(self.store.path.exists())

    def test_saved_unavailable_shop_is_not_silently_global_and_cannot_be_enabled(self):
        saved = self.store.save_rule({"name": "原店规则", "keywords": ["发货"], "reply": "原店内容",
                                      "platform": "douyin", "shop_id": "not-verified-now"})
        self.ui.refresh_rules(select_id=saved["id"])
        self.assertEqual(self.ui.scope_combo.currentData(), ("douyin", "not-verified-now"))
        self.ui.enabled_check.setChecked(True)
        self.assertFalse(self.ui.save_rule())
        self.assertFalse(self.ui.toggle_rule())
        self.assertFalse(self.store.list_rules()[0]["enabled"])
        self.assertEqual(self.store.list_rules()[0]["shop_id"], "not-verified-now")

    def exchange_file(self):
        source = ReceptionReplyStrategyStore(Path(self.temp.name) / "source.json")
        source.save_rule({"name": "导入规则", "keywords": ["发货"], "reply": "导入的回复内容",
                          "enabled": True, "direct_reply": True, "platform": "douyin", "shop_id": "official-1"})
        path = Path(self.temp.name) / "exchange.json"
        source.export_rules(path)
        return path

    def test_import_uses_real_disabled_storage_refreshes_fields_and_emits_pause_signal_once(self):
        path = self.exchange_file()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")):
            self.assertTrue(self.ui.import_rules())
        imported = self.store.list_rules()[0]
        self.assertFalse(imported["enabled"])
        self.assertEqual((imported["platform"], imported["shop_id"]), ("douyin", "official-1"))
        self.assertEqual(self.ui.scope_combo.currentData(), ("douyin", "official-1"))
        self.assertFalse(self.ui.enabled_check.isChecked())
        self.assertIn("全部停用", self.ui.status.text())
        self.changed.assert_called_once_with()

    def test_import_collision_and_bad_file_preserve_saved_rules_and_current_edits(self):
        path = self.exchange_file()
        self.assertTrue(self.ui.import_rules(path=path))
        self.changed.reset_mock()
        self.ui.reply_edit.setPlainText("未保存的编辑")
        before = self.store.path.read_bytes()
        self.assertFalse(self.ui.import_rules(path=path))
        self.assertIn("UUID与现有规则冲突", self.ui.status.text())
        self.assertEqual(self.ui.reply_edit.toPlainText(), "未保存的编辑")
        path.write_text("broken JSON", encoding="utf-8")
        self.assertFalse(self.ui.import_rules(path=path))
        self.assertEqual(self.ui.reply_edit.toPlainText(), "未保存的编辑")
        self.assertEqual(self.store.path.read_bytes(), before)
        self.changed.assert_not_called()

    def test_export_contains_only_persisted_content_and_does_not_emit_or_change_rules(self):
        self.fill_rule()
        self.ui.enabled_check.setChecked(True)
        self.assertTrue(self.ui.save_rule())
        self.changed.reset_mock()
        before = self.store.path.read_bytes()
        self.ui.reply_edit.setPlainText("未保存，不能导出")
        path = Path(self.temp.name) / "export.json"
        with patch.object(QFileDialog, "getSaveFileName", return_value=(str(path), "")):
            self.assertTrue(self.ui.export_rules())
        payload = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(payload["rules"][0]["reply"], "请查看订单中的发货时间。")
        self.assertNotIn("enabled", payload["rules"][0])
        self.assertEqual(self.store.path.read_bytes(), before)
        self.assertEqual(self.ui.reply_edit.toPlainText(), "未保存，不能导出")
        self.changed.assert_not_called()

    def test_cancelled_dialogs_and_corrupt_storage_do_not_emit_or_create_transfer_files(self):
        with patch.object(QFileDialog, "getOpenFileName", return_value=("", "")), \
             patch.object(QFileDialog, "getSaveFileName", return_value=("", "")):
            self.assertFalse(self.ui.import_rules())
            self.assertFalse(self.ui.export_rules())
        self.assertFalse(self.store.path.exists())
        self.store.path.write_text("broken storage", encoding="utf-8")
        self.assertFalse(self.ui.refresh_rules())
        self.assertFalse(self.ui.import_button.isEnabled())
        self.assertFalse(self.ui.export_button.isEnabled())
        self.assertFalse(self.ui.import_rules(path=self.exchange_file()))
        target = Path(self.temp.name) / "must-not-exist.json"
        self.assertFalse(self.ui.export_rules(path=target))
        self.assertFalse(target.exists())
        self.changed.assert_not_called()

    def select_rule(self, rule_id):
        for index in range(self.ui.rule_list.count()):
            if self.ui.rule_list.item(index).data(Qt.ItemDataRole.UserRole) == rule_id:
                self.ui.rule_list.setCurrentRow(index)
                return
        self.fail("expected persisted rule in editor list")

    def saved_rules(self):
        a = self.store.save_rule({"name": "A", "keywords": ["A"], "reply": "A saved",
                                  "platform": "douyin", "shop_id": "official-1"})
        b = self.store.save_rule({"name": "B", "keywords": ["B"], "reply": "B saved"})
        self.ui.refresh_rules(select_id=a["id"])
        return a, b

    def test_switching_rules_and_new_rule_preserve_separate_unsaved_drafts(self):
        a, b = self.saved_rules()
        before = self.store.path.read_bytes()
        self.ui.reply_edit.setPlainText("A draft")
        self.select_rule(b["id"])
        self.ui.reply_edit.setPlainText("B draft")
        self.ui.new_rule()
        self.ui.name_edit.setText("new draft")
        self.ui.reply_edit.setPlainText("new reply")
        self.select_rule(a["id"])
        self.assertEqual(self.ui.reply_edit.toPlainText(), "A draft")
        self.assertEqual(self.ui.scope_combo.currentData(), ("douyin", "official-1"))
        self.assertIn("未保存", self.ui.status.text())
        self.select_rule(b["id"])
        self.assertEqual(self.ui.reply_edit.toPlainText(), "B draft")
        self.ui.new_rule()
        self.assertEqual(self.ui.name_edit.text(), "new draft")
        self.assertEqual(self.ui.reply_edit.toPlainText(), "new reply")
        self.assertEqual(self.store.path.read_bytes(), before)
        self.changed.assert_not_called()

    def test_refresh_and_import_preserve_unsaved_fields_and_exact_scope(self):
        a, _ = self.saved_rules()
        before = self.store.path.read_bytes()
        self.ui.reply_edit.setPlainText("A draft")
        self.assertTrue(self.ui.refresh_rules())
        self.assertEqual(self.ui.reply_edit.toPlainText(), "A draft")
        self.assertEqual(self.ui.scope_combo.currentData(), ("douyin", "official-1"))
        self.assertIn("未保存", self.ui.status.text())
        self.assertEqual(self.store.path.read_bytes(), before)
        self.changed.assert_not_called()
        self.assertTrue(self.ui.import_rules(path=self.exchange_file()))
        self.select_rule(a["id"])
        self.assertEqual(self.ui.reply_edit.toPlainText(), "A draft")
        self.assertEqual(self.ui.scope_combo.currentData(), ("douyin", "official-1"))
        self.changed.assert_called_once_with()

    def test_toggle_preserves_other_draft_fields_save_clears_and_delete_only_discards_its_own_draft(self):
        a, b = self.saved_rules()
        self.ui.reply_edit.setPlainText("A draft")
        self.assertTrue(self.ui.toggle_rule())
        persisted = next(item for item in self.store.list_rules() if item["id"] == a["id"])
        self.assertTrue(persisted["enabled"])
        self.assertEqual(persisted["reply"], "A saved")
        self.assertEqual(self.ui.reply_edit.toPlainText(), "A draft")
        self.assertTrue(self.ui.enabled_check.isChecked())
        self.assertIn("未保存", self.ui.status.text())
        self.assertTrue(self.ui.save_rule())
        self.assertEqual(next(item for item in self.store.list_rules() if item["id"] == a["id"])["reply"], "A draft")
        self.assertNotIn(a["id"], self.ui._drafts)
        self.assertTrue(self.ui.toggle_rule())
        self.assertNotIn("未保存", self.ui.status.text())
        self.ui.new_rule()
        self.ui.name_edit.setText("new survives deletion")
        self.select_rule(b["id"])
        self.ui.reply_edit.setPlainText("B survives deletion")
        self.select_rule(a["id"])
        self.ui.reply_edit.setPlainText("delete this draft")
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            self.assertTrue(self.ui.delete_rule())
        self.assertNotIn(a["id"], self.ui._drafts)
        self.assertEqual(self.ui.name_edit.text(), "new survives deletion")
        self.select_rule(b["id"])
        self.assertEqual(self.ui.reply_edit.toPlainText(), "B survives deletion")


if __name__ == "__main__":
    unittest.main()
