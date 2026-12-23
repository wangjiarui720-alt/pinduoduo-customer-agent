import os
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QInputMethodEvent
from PyQt6.QtTest import QTest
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

    def test_binding_entry_refreshes_saved_rows_without_replacing_editor_draft(self):
        self.store.save_rule({"name": "发货策略", "keywords": ["发货"], "reply": "请查看订单"})
        session = dict(self.host.registry.list_sessions()[0], session_id="sid")
        self.host.registry.list_sessions = lambda: [session]
        self.ui.name_edit.setText("未保存草稿")
        from ui.shop_strategy_binding import ShopReplyStrategyDialog

        def save_binding(dialog):
            dialog._checkboxes[0][1].setChecked(True)
            dialog._on_confirm()
            return dialog.result()

        with patch.object(ShopReplyStrategyDialog, "exec", new=save_binding):
            self.ui.open_shop_binding_dialog("sid")
        self.assertTrue(any(row["shop_id"] == "official-1" for row in self.ui._rules))
        self.assertEqual(self.ui.name_edit.text(), "未保存草稿")
        self.assertIn("已为 1 条普通策略创建店铺绑定", self.ui.status.text())

    def test_binding_entry_rechecks_unique_shop_identity_before_writing(self):
        session = dict(self.host.registry.list_sessions()[0], session_id="sid", user_id="seller-a")
        sessions = [session]
        self.host.registry.list_sessions = lambda: sessions
        from ui.shop_strategy_binding import ShopReplyStrategyDialog

        def identity_changes(dialog):
            self.assertIsNotNone(dialog)
            sessions.append(dict(session, user_id="seller-b"))
            self.assertFalse(dialog._scope_is_current())
            return 0

        with patch.object(ShopReplyStrategyDialog, "exec", new=identity_changes):
            self.ui.open_shop_binding_dialog("sid")
        self.assertEqual(len(sessions), 2)
        self.assertIsNone(self.ui._resolve_strategy_session("sid"))
        self.assertIs(self.ui._list_shop_scope, False)
        self.assertIn("暂不能确定适用规则", self.ui.shop_filter_note.text())

    def test_binding_entry_never_reports_previous_shop_write_under_rebound_session(self):
        self.store.save_rule({"name": "发货策略", "keywords": ["发货"], "reply": "请查看订单"})
        session = dict(self.host.registry.list_sessions()[0], session_id="sid", shop_id="old-shop")
        self.host.registry.list_sessions = lambda: [dict(session)]
        self.ui.name_edit.setText("旧规则草稿")
        from ui.shop_strategy_binding import ShopReplyStrategyDialog

        def bind_then_change_shop(dialog):
            dialog._checkboxes[0][1].setChecked(True)
            dialog._on_confirm()
            session["shop_id"] = "new-shop"
            return dialog.result()

        with patch.object(ShopReplyStrategyDialog, "exec", new=bind_then_change_shop):
            self.ui.open_shop_binding_dialog("sid")
        self.assertIs(self.ui._list_shop_scope, False)
        self.assertIn("店铺身份已变化", self.ui.status.text())
        self.assertEqual(self.ui.name_edit.text(), "旧规则草稿")
        self.assertEqual([row["shop_id"] for row in self.store.list_rules() if row["shop_id"]], ["old-shop"])
        self.changed.assert_not_called()

    def test_binding_entry_shows_partial_result_and_recovers_the_rule_list(self):
        self.store.save_rule({"name": "第一条", "keywords": ["发货"], "reply": "请查看订单"})
        self.store.save_rule({"name": "第二条", "keywords": ["物流"], "reply": "请查看物流"})
        session = dict(self.host.registry.list_sessions()[0], session_id="sid")
        self.host.registry.list_sessions = lambda: [session]
        self.ui._read_error = True
        self.ui.name_edit.setText("编辑区草稿")
        from ui.shop_strategy_binding import ShopReplyStrategyDialog

        def save_first_then_close(dialog):
            for _, checkbox in dialog._checkboxes:
                checkbox.setChecked(True)
            original = self.store.save_rule

            def save_one(payload):
                if payload["name"] == "第二条":
                    raise OSError("synthetic disk write error")
                return original(payload)

            with patch.object(self.store, "save_rule", side_effect=save_one):
                dialog._on_confirm()
            dialog.reject()
            return dialog.result()

        with patch.object(ShopReplyStrategyDialog, "exec", new=save_first_then_close):
            self.ui.open_shop_binding_dialog("sid")
        self.assertFalse(self.ui._read_error)
        self.assertIn("已核验 1 条", self.ui.status.text())
        self.assertIn("未查到「第二条」", self.ui.status.text())
        self.assertEqual(self.ui.name_edit.text(), "编辑区草稿")
        self.assertEqual([row["name"] for row in self.ui._rules if row["shop_id"]], ["第一条"])
        self.changed.assert_not_called()

    def test_name_counter_tracks_input_limit_and_preserves_draft(self):
        self.ui.new_rule()
        self.ui.name_edit.setText("尺码😀")
        self.assertEqual(self.ui.name_count.text(), "4/80")
        self.ui.name_edit.setText("甲" * 81)
        self.assertEqual(self.ui.name_count.text(), "80/80")
        self.ui._stash_draft()
        self.ui.new_rule()
        self.assertEqual(self.ui.name_edit.text(), "甲" * 80)
        self.assertEqual(self.ui.name_count.text(), "80/80")

    def test_keyword_entry_adds_and_removes_terms_and_saves_typed_draft(self):
        self.ui.new_rule()
        keywords = self.ui.keyword_input
        self.assertEqual(keywords.count_label.text(), "0/100")
        keywords.entry_edit.setText("发货")
        QTest.keyClick(keywords.entry_edit, Qt.Key.Key_Space)
        keywords.entry_edit.setText("size 10")
        QTest.keyClick(keywords.entry_edit, Qt.Key.Key_Return)
        self.assertEqual(keywords.entry_edit.text(), "")
        self.assertEqual([keywords.terms_list.item(i).text() for i in range(2)], ["发货", "size 10"])
        self.assertEqual(keywords.count_label.text(), "2/100")
        keywords.terms_list.setCurrentRow(0)
        keywords.terms_list.clearSelection()
        self.assertFalse(keywords.remove_button.isEnabled())
        keywords.remove_button.click()
        self.assertEqual(keywords.count_label.text(), "2/100")
        keywords.terms_list.setCurrentRow(0)
        keywords.remove_button.click()
        self.assertEqual(keywords.count_label.text(), "1/100")
        keywords.entry_edit.setText("偏大")
        self.ui.name_edit.setText("尺码说明")
        self.ui.reply_edit.setPlainText("请查看商品尺码表。")
        self.assertEqual(self.store.list_rules(), [])
        self.assertTrue(self.ui.save_rule())
        self.assertEqual(self.store.list_rules()[0]["keywords"], ["size 10", "偏大"])

    def test_keyword_modes_keep_phrases_and_pending_text_in_the_right_draft(self):
        original = self.store.save_rule({"name": "原策略", "keywords": ["原词"], "reply": "原答复"})
        self.assertTrue(self.ui.refresh_rules(select_id=original["id"]))
        keywords = self.ui.keyword_input
        keywords.entry_edit.setText("new phrase")
        self.ui.new_rule()
        self.assertEqual(keywords.toPlainText(), "")
        self.assertTrue(self.ui.refresh_rules(select_id=original["id"]))
        self.assertEqual(keywords.toPlainText(), "原词\nnew phrase")
        keywords.mode_button.click()
        self.assertFalse(self.ui.keywords_edit.isHidden())
        self.assertEqual(self.ui.keywords_edit.toPlainText(), "原词\nnew phrase")
        keywords.mode_button.click()
        self.ui.match_combo.setCurrentIndex(self.ui.match_combo.findData("regex"))
        self.assertTrue(keywords.mode_button.isHidden())
        self.ui.keywords_edit.setPlainText(r"shoe\s+size [0-9]+")
        self.assertTrue(self.ui.save_rule())
        self.assertEqual(self.store.list_rules()[0]["keywords"], [r"shoe\s+size [0-9]+"])

    def test_keyword_entry_respects_input_composition_and_keeps_over_limit_text(self):
        self.ui.new_rule()
        keywords = self.ui.keyword_input
        keywords.entry_edit.setText("尺码")
        self.app.sendEvent(keywords.entry_edit, QInputMethodEvent("shangyi", []))
        QTest.keyClick(keywords.entry_edit, Qt.Key.Key_Space)
        self.assertEqual(keywords.terms_list.count(), 0)
        committed = QInputMethodEvent()
        committed.setCommitString("上衣")
        self.app.sendEvent(keywords.entry_edit, committed)
        QTest.keyClick(keywords.entry_edit, Qt.Key.Key_Space)
        self.assertEqual(keywords.terms_list.count(), 1)

        text = "\n".join(f"尺码{i}" for i in range(101))
        self.ui.keywords_edit.setPlainText(text)
        self.assertEqual(keywords.count_label.text(), "101/100")
        self.assertEqual(keywords.terms_list.count(), 100)
        self.ui.name_edit.setText("测试上限")
        self.ui.reply_edit.setPlainText("请查看尺码表。")
        self.assertFalse(self.ui.save_rule())
        self.assertEqual(keywords.toPlainText(), text)
        self.assertEqual(self.store.list_rules(), [])

    def test_product_rule_prepares_only_verified_scope_and_keeps_new_draft(self):
        scope = ('douyin', 'official-1')
        with patch.object(self.ui, '_product_picker_source', return_value=(12, [('goods-1', '样品')])):
            self.assertTrue(self.ui.prepare_product_rule(scope, 12, 'goods-1'))
            self.assertEqual(self.ui.scope_combo.currentData(), scope)
            self.assertEqual(self.ui.goods_edit.toPlainText(), 'goods-1')
            self.assertFalse(self.ui.enabled_check.isChecked())
            self.assertEqual(self.store.list_rules(), [])
            self.ui.name_edit.setText('未保存草稿')
            self.assertFalse(self.ui.prepare_product_rule(scope, 12, 'goods-1'))
            self.assertEqual(self.ui.name_edit.text(), '未保存草稿')

    def test_product_draft_keeps_text_and_refuses_save_after_origin_changes(self):
        scope = ('douyin', 'official-1')
        with patch.object(self.ui, '_product_picker_source', return_value=(12, [('goods-1', '样品')])):
            self.assertTrue(self.ui.prepare_product_rule(scope, 12, 'goods-1', verify_product=lambda: False))
        self.ui.name_edit.setText('商品咨询')
        self.ui.keywords_edit.setPlainText('商品')
        self.ui.reply_edit.setPlainText('请查看商品详情。')
        self.assertFalse(self.ui.save_rule())
        self.assertEqual(self.store.list_rules(), [])
        self.assertIn('原商品记录已变化', self.ui.status.text())
        self.assertEqual(self.ui.reply_edit.toPlainText(), '请查看商品详情。')
        self.ui.goods_edit.setPlainText('goods-2')
        self.assertTrue(self.ui.save_rule())
        self.assertEqual(self.store.list_rules()[0]['goods_ids'], ['goods-2'])

    def test_reopening_replacement_product_rebinds_existing_draft(self):
        scope = ('douyin', 'official-1')
        rows = (12, [('goods-1', '样品')])
        with patch.object(self.ui, '_product_picker_source', return_value=rows):
            self.assertTrue(self.ui.prepare_product_rule(scope, 12, 'goods-1', verify_product=lambda: False))
            self.ui.name_edit.setText('原草稿')
            self.ui.keywords_edit.setPlainText('商品')
            self.ui.reply_edit.setPlainText('请查看商品详情。')
            self.assertFalse(self.ui.save_rule())
            draft = self.ui._form()
            origin = self.ui._new_product_origin
            self.assertFalse(self.ui.prepare_product_rule(scope, 12, 'goods-1', verify_product=lambda: False))
            other_platform = ('pinduoduo', 'official-1')
            self.assertFalse(self.ui.prepare_product_rule(other_platform, 12, 'goods-1', verify_product=lambda: True))
            self.assertEqual(self.ui._form(), draft)
            self.assertIs(self.ui._new_product_origin, origin)
            self.assertEqual(self.store.list_rules(), [])
            self.assertTrue(self.ui.prepare_product_rule(scope, 12, 'goods-1', verify_product=lambda: True))
            self.assertEqual(self.ui.name_edit.text(), '原草稿')
            self.assertEqual(self.ui.reply_edit.toPlainText(), '请查看商品详情。')
            self.assertTrue(self.ui.save_rule())
            self.assertEqual(self.store.list_rules()[0]['goods_ids'], ['goods-1'])

    def test_product_rule_refuses_incorrect_mapping(self):
        with patch.object(self.ui, '_product_picker_source', return_value=(99, [('goods-1', '样品')])):
            self.assertFalse(self.ui.prepare_product_rule(('douyin', 'official-1'), 12, 'goods-1'))
        self.assertEqual(self.store.list_rules(), [])

    def test_product_rule_preserves_edit_made_during_product_read(self):
        def read_with_edit(_scope):
            self.ui.name_edit.setText('读取期间的草稿')
            return 12, [('goods-1', '样品')]

        with patch.object(self.ui, '_product_picker_source', side_effect=read_with_edit):
            self.assertFalse(self.ui.prepare_product_rule(('douyin', 'official-1'), 12, 'goods-1'))
        self.assertEqual(self.ui.name_edit.text(), '读取期间的草稿')
        self.assertEqual(self.ui.goods_edit.toPlainText(), '')
        self.assertEqual(self.store.list_rules(), [])

    def test_product_rule_rechecks_store_and_product_before_preparing(self):
        first = (12, [('goods-1', '样品')])
        for second in ((99, [('goods-1', '样品')]), (12, []), (12, [('goods-1', '已变更')])):
            with self.subTest(second=second), patch.object(self.ui, '_product_picker_source', side_effect=[first, second]):
                self.assertFalse(self.ui.prepare_product_rule(('douyin', 'official-1'), 12, 'goods-1'))
                self.assertEqual(self.ui.goods_edit.toPlainText(), '')
                self.assertEqual(self.store.list_rules(), [])

    def test_product_rule_cancels_when_origin_changes_during_read(self):
        active = [True]
        def read_and_change(_scope):
            active[0] = False
            return 12, [('goods-1', '样品')]
        with patch.object(self.ui, '_product_picker_source', side_effect=read_and_change):
            self.assertFalse(self.ui.prepare_product_rule(('douyin', 'official-1'), 12, 'goods-1',
                                                          request_current=lambda: active[0]))
        self.assertEqual(self.ui.goods_edit.toPlainText(), '')
        self.assertEqual(self.store.list_rules(), [])

    def test_product_rule_refuses_unverified_shop_and_missing_product(self):
        with patch.object(self.ui, '_product_picker_source', return_value=(12, [('goods-2', '样品')])):
            self.assertFalse(self.ui.prepare_product_rule(('douyin', 'fake-id'), 12, 'goods-2'))
            self.assertFalse(self.ui.prepare_product_rule(('douyin', 'official-1'), 12, 'goods-1'))
        self.assertEqual(self.store.list_rules(), [])

    def test_product_rule_preserves_edit_made_while_selecting_shop(self):
        def edit_when_selected(_index):
            if self.ui.scope_combo.currentData() == ('douyin', 'official-1'):
                self.ui.name_edit.setText('切店时的草稿')

        self.ui.scope_combo.currentIndexChanged.connect(edit_when_selected)
        with patch.object(self.ui, '_product_picker_source', return_value=(12, [('goods-1', '样品')])):
            self.assertFalse(self.ui.prepare_product_rule(('douyin', 'official-1'), 12, 'goods-1'))
        self.assertEqual(self.ui.name_edit.text(), '切店时的草稿')
        self.assertEqual(self.ui.goods_edit.toPlainText(), '')
        self.assertEqual(self.store.list_rules(), [])

    def test_product_rule_preserves_scope_change_during_product_assignment(self):
        def switch_scope():
            if self.ui.goods_edit.toPlainText() == 'goods-1':
                self.ui.scope_combo.setCurrentIndex(2)

        self.ui.goods_edit.textChanged.connect(switch_scope)
        with patch.object(self.ui, '_product_picker_source', return_value=(12, [('goods-1', '样品')])):
            self.assertFalse(self.ui.prepare_product_rule(('douyin', 'official-1'), 12, 'goods-1'))
        self.assertEqual(self.ui.scope_combo.currentData(), ('pinduoduo', 'official-1'))
        self.assertEqual(self.ui._drafts[None]['goods_ids'], '')
        self.assertEqual(self.store.list_rules(), [])

    def test_product_rule_preserves_user_changed_goods_during_assignment(self):
        def edit_goods():
            if self.ui.goods_edit.toPlainText() == 'goods-1':
                self.ui.scope_combo.setCurrentIndex(2)
                self.ui.goods_edit.setPlainText('手动商品')

        self.ui.goods_edit.textChanged.connect(edit_goods)
        with patch.object(self.ui, '_product_picker_source', return_value=(12, [('goods-1', '样品')])):
            self.assertFalse(self.ui.prepare_product_rule(('douyin', 'official-1'), 12, 'goods-1'))
        self.assertEqual(self.ui._drafts[None]['goods_ids'], '手动商品')
        self.assertEqual(self.store.list_rules(), [])

    def test_product_navigation_refresh_keeps_existing_rule_draft(self):
        from ui.main_ui import MainWindow
        rule = self.store.save_rule({'name': '旧规则', 'keywords': ['物流'], 'reply': '原回复'})
        self.assertTrue(self.ui.refresh_rules(select_id=rule['id']))
        self.ui.reply_edit.setPlainText('尚未保存的回复')
        self.ui._verified_scopes.clear()
        knowledge = SimpleNamespace(_shop_view_epoch=3, _thumbnail_generation=7,
                                    current_shop_id=12, _current_shop_identity=(1, 'official-1'),
                                    _product_search_timer=SimpleNamespace(isActive=lambda: False),
                                    _product_for_identity=Mock(return_value=object()), _show_message=Mock())
        host = SimpleNamespace(knowledge_view=knowledge, reception_strategy_editor_view=self.ui,
                               _navigation_sequence=0, stackedWidget=SimpleNamespace(currentWidget=lambda: knowledge),
                               open_tool=Mock())
        sources = [{'internal_id': 12, 'platform': 'douyin', 'shop_id': 'official-1'}]
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=sources), \
             patch.object(self.ui, '_product_picker_source', return_value=(12, [('goods-1', '测试')])):
            self.assertTrue(MainWindow._open_product_strategy(host, (12, 'goods-1', 31, (1, 'official-1'), 3, 7)))
        self.assertEqual(self.ui._drafts[rule['id']]['reply'], '尚未保存的回复')
        self.assertEqual(self.ui.goods_edit.toPlainText(), 'goods-1')
        self.assertEqual(self.store.list_rules()[0]['reply'], '原回复')

    def test_saved_target_hidden_by_search_keeps_identity_and_other_draft(self):
        rule = self.store.save_rule({'name': 'Alpha', 'keywords': ['x'], 'reply': 'original'})
        self.ui.refresh_rules(select_id=rule['id'])
        self.ui._new_rule_from_overview()
        self.ui.name_edit.setText('unsaved new')
        self.ui.keywords_edit.setPlainText('draft-key')
        self.ui.reply_edit.setPlainText('draft-reply')
        self.ui._show_overview()
        self.ui.search.setText('Alpha')
        self.ui._overview_edit(rule['id'])
        self.ui.name_edit.setText('Beta')
        with patch.object(self.store, 'save_rule', wraps=self.store.save_rule) as save:
            self.assertTrue(self.ui.save_rule())
            save.assert_called_once()
        self.assertEqual(self.ui._current_id, rule['id'])
        self.assertEqual(self.ui.name_edit.text(), 'Beta')
        self.assertIsNone(self.ui.rule_list.currentItem())
        self.assertEqual(self.ui.search.text(), 'Alpha')
        self.assertEqual(self.ui.overview.table.rowCount(), 0)
        self.assertIn('筛选隐藏', self.ui.status.text())
        self.assertEqual(self.ui._drafts[None]['name'], 'unsaved new')

        other_rule = self.store.save_rule({'name': 'Alpha other', 'keywords': ['y'], 'reply': 'other'})
        self.ui.reply_edit.setPlainText('pending Beta reply')
        self.ui.refresh_button.click()
        self.assertEqual(self.ui.search.text(), 'Alpha')
        self.assertEqual(self.ui.overview.table.rowCount(), 1)
        self.assertIsNone(self.ui.rule_list.currentItem())
        self.assertEqual(self.ui._current_id, rule['id'])
        self.assertEqual(self.ui.name_edit.text(), 'Beta')
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'pending Beta reply')
        self.assertIn('筛选隐藏', self.ui.status.text())
        self.assertIn('草稿仍保留', self.ui.status.text())
        self.assertTrue(self.ui.save_rule())
        persisted = {entry['id']: entry for entry in self.store.list_rules()}
        self.assertEqual(set(persisted), {rule['id'], other_rule['id']})
        self.assertEqual(persisted[rule['id']]['reply'], 'pending Beta reply')
        self.assertEqual(persisted[other_rule['id']], other_rule)

        self.ui.search.clear()
        self.assertEqual(self.ui.rule_list.currentItem().data(Qt.ItemDataRole.UserRole), rule['id'])
        self.ui.new_rule()
        self.assertEqual(self.ui.name_edit.text(), 'unsaved new')

    def test_saved_target_missing_after_write_keeps_form_and_requires_refresh(self):
        a = self.store.save_rule({'name': 'Alpha', 'keywords': ['x'], 'reply': 'original'})
        b = self.store.save_rule({'name': 'Other', 'keywords': ['y'], 'reply': 'other'})
        self.ui.refresh_rules(select_id=a['id'])
        self.ui.name_edit.setText('updated Alpha')
        real_list = self.store.list_rules
        with patch.object(self.store, 'list_rules', side_effect=lambda: [r for r in real_list() if r['id'] == b['id']]), \
                patch.object(self.store, 'save_rule', wraps=self.store.save_rule) as save:
            self.assertFalse(self.ui.save_rule())
            save.assert_called_once()
        self.assertEqual(self.ui._current_id, a['id'])
        self.assertEqual(self.ui.name_edit.text(), 'updated Alpha')
        self.assertTrue(self.ui._read_error)
        self.assertFalse(self.ui.save_button.isEnabled())
        self.assertIn('规则已写入', self.ui.status.text())
        self.assertIn('未能唯一核验', self.ui.status.text())
        self.assertIn('请勿重复操作', self.ui.status.text())
        self.assertTrue(self.ui.refresh_rules())
        self.assertEqual(self.ui._current_id, a['id'])
        self.assertEqual(self.ui.name_edit.text(), 'updated Alpha')
        self.assertTrue(self.ui.save_button.isEnabled())

    def test_stale_shop_route_leaves_filter_and_draft_untouched(self):
        self.ui.search.setText("原搜索")
        self.ui.reply_edit.setPlainText("原草稿")
        original_scope = self.ui._list_shop_scope
        with patch.object(self.ui, "_resolve_strategy_session", return_value={
                "identity_verified": True, "platform": "douyin", "shop_id": "official-1"}):
            with patch.object(self.ui, "_filter_rules") as apply_filter:
                request_current = Mock(side_effect=[True, False])
                self.assertFalse(self.ui.show_shop_rules("old-target", request_current=request_current))
                apply_filter.assert_not_called()
        self.assertEqual(self.ui._list_shop_scope, original_scope)
        self.assertEqual(self.ui.search.text(), "原搜索")
        self.assertEqual(self.ui.reply_edit.toPlainText(), "原草稿")

    def test_import_hidden_by_shop_scope_keeps_target_and_prior_rule_draft(self):
        a = self.store.save_rule({'name': 'Visible A', 'keywords': ['x'], 'reply': 'A', 'platform': 'pinduoduo'})
        path = self.exchange_file()
        fake_shop = {'session_id': 'pdd-fake', 'identity_verified': True, 'platform': 'pinduoduo',
                     'shop_id': 'official-1', 'display_name': 'fake pdd'}
        with patch.object(self.host.registry, 'list_sessions', return_value=[fake_shop]):
            self.ui.refresh_rules(select_id=a['id'])
            self.ui.show_shop_rules('pdd-fake')
            self.ui._overview_edit(a['id'])
            self.ui.reply_edit.setPlainText('A unsaved draft')
            self.assertTrue(self.ui.import_rules(path=path))
        imported = next(rule for rule in self.store.list_rules() if rule['id'] != a['id'])
        self.assertEqual(self.ui._current_id, imported['id'])
        self.assertIsNone(self.ui.rule_list.currentItem())
        self.assertEqual(self.ui._list_shop_scope, ('pinduoduo', 'official-1'))
        self.assertEqual(self.ui._drafts[a['id']]['reply'], 'A unsaved draft')
        self.assertIn('筛选隐藏', self.ui.status.text())
        self.ui.clear_shop_filter()
        self.ui._overview_edit(a['id'])
        self.assertEqual(self.ui.reply_edit.toPlainText(), 'A unsaved draft')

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
        self.assertTrue(self.ui.save_button.isVisible())
        self.assertFalse(self.ui.editor_scroll.isAncestorOf(self.ui.save_button))
        self.assertEqual(self.ui.rule_splitter.orientation(), Qt.Orientation.Vertical)
        self.assertGreaterEqual(self.ui.editor_scroll.height(), 140)
        self.assertTrue(self.ui.rule_list.isHidden())
        self.assertTrue(self.ui.toolbar.isVisible())
        self.assertEqual(self.ui.excel_template_button.text(), "Excel 模板")
        self.assertEqual(self.ui.template_button.text(), "JSON 模板")
        self.assertFalse(self.ui.details.isVisible())
        self.ui.details_button.click()
        self.assertTrue(self.ui.details.isVisible())
        self.assertIn('不含启用状态', self.ui.details.text())
        self.ui.details_button.click()
        self.ui.resize(1000, 700)
        self.app.processEvents()
        self.assertEqual(self.ui.rule_splitter.orientation(), Qt.Orientation.Horizontal)
        self.assertTrue(self.ui.rule_list.isVisible())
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

    def test_import_button_confirms_before_writing_and_cancel_preserves_the_draft(self):
        path = self.exchange_file()
        self.fill_rule()
        reviewed = []

        def cancel(dialog):
            self.assertEqual(self.store.list_rules(), [])
            reviewed.append(dialog.text() + dialog.informativeText())
            self.assertIs(dialog.defaultButton(), dialog.button(QMessageBox.StandardButton.Cancel))
            return QMessageBox.StandardButton.Cancel

        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")), \
             patch.object(QMessageBox, "exec", new=cancel):
            self.ui.import_button.click()

        self.assertEqual(len(reviewed), 1)
        self.assertIn(path.name, reviewed[0])
        self.assertIn("停用", reviewed[0])
        self.assertEqual(self.store.list_rules(), [])
        self.assertEqual(self.ui.reply_edit.toPlainText(), "请查看订单中的发货时间。")
        self.changed.assert_not_called()

    def test_import_button_commits_the_reviewed_excel_with_the_displayed_activation_and_scope(self):
        from openpyxl import Workbook
        from core.reception_reply_strategies import TABULAR_HEADERS

        path = Path(self.temp.name) / "rules.xlsx"
        book = Workbook()
        self.addCleanup(book.close)
        sheet = book.active
        sheet.append(TABULAR_HEADERS)
        sheet.append(["飞鸽发货", "是", "发货", "请查订单时间", "抖音", "official-1",
                      "1234567890123456789", "否"])
        sheet.append(["拼多多运费", "否", "运费", "以页面为准", "拼多多", "", "", "是"])
        book.save(path)

        def approve(dialog):
            note = dialog.informativeText()
            self.assertIn("启用 1 条，停用 1 条", note)
            self.assertIn("抖音 1 条", note)
            self.assertIn("拼多多 1 条", note)
            self.assertIn("1 条指定店铺", note)
            self.assertEqual(self.store.list_rules(), [])
            sheet["A2"] = "待另行核对的规则"
            sheet["B2"] = "否"
            book.save(path)
            return QMessageBox.StandardButton.Ok

        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")), \
             patch.object(QMessageBox, "exec", new=approve):
            self.ui.import_button.click()

        rules = {rule["name"]: rule for rule in self.store.list_rules()}
        self.assertEqual(set(rules), {"飞鸽发货", "拼多多运费"})
        dy = rules["飞鸽发货"]
        self.assertEqual((dy["enabled"], dy["platform"], dy["shop_id"], dy["goods_ids"]),
                         (True, "douyin", "official-1", ["1234567890123456789"]))
        pdd = rules["拼多多运费"]
        self.assertEqual((pdd["enabled"], pdd["platform"], pdd["shop_id"]),
                         (False, "pinduoduo", ""))
        self.changed.assert_called_once_with()

    def test_import_button_preserves_edits_made_during_confirmation(self):
        path = self.exchange_file()
        self.fill_rule()

        def approve_after_edit(_dialog):
            self.ui.reply_edit.setPlainText("确认期间的编辑")
            return QMessageBox.StandardButton.Ok

        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")), \
             patch.object(QMessageBox, "exec", new=approve_after_edit):
            self.ui.import_button.click()

        self.assertIn("编辑内容或选择已变化", self.ui.status.text())
        self.assertEqual(self.ui.reply_edit.toPlainText(), "确认期间的编辑")
        self.assertEqual(self.store.list_rules(), [])
        self.changed.assert_not_called()

    def test_import_uses_real_disabled_storage_refreshes_fields_and_emits_pause_signal_once(self):
        path = self.exchange_file()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(path), "")), \
             patch.object(QMessageBox, "exec", return_value=QMessageBox.StandardButton.Ok):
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
