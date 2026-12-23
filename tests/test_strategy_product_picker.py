import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QDialog
from PyQt6.QtTest import QTest
from ui.strategy_product_picker import StrategyProductPicker
from tests import test_reception_strategy_editor as strategy_fixtures


class ProductPickerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_pagination_search_preserves_selected_and_unknown_ids(self):
        dialog = StrategyProductPicker([(str(i), f'商品{i}') for i in range(80)], ['legacy'])
        self.addCleanup(dialog.deleteLater)
        self.assertEqual(dialog.items.count(), 50)
        dialog.items.item(0).setCheckState(Qt.CheckState.Checked)
        dialog.next.click()
        self.assertEqual(dialog.items.count(), 31)
        dialog.items.item(0).setCheckState(Qt.CheckState.Checked)
        dialog.search.setText('商品0')
        self.assertEqual(dialog.items.count(), 1)
        self.assertEqual(dialog.selected_ids(), ['0', '50', 'legacy'])
        self.assertIn('1 项未在本店知识库找到', dialog.counter.text())
        dialog.search.clear()
        self.assertEqual(dialog.items.item(0).checkState(), Qt.CheckState.Checked)

    def test_unmatched_filter_preserves_existing_selection(self):
        dialog = StrategyProductPicker([("101", "商品")], ["101", "legacy"])
        self.addCleanup(dialog.deleteLater)
        dialog.only_unmatched.setChecked(True)
        self.assertEqual(dialog.items.count(), 1)
        self.assertEqual(dialog.items.item(0).data(Qt.ItemDataRole.UserRole), "legacy")
        self.assertEqual(dialog.selected_ids(), ["101", "legacy"])
        dialog.items.item(0).setCheckState(Qt.CheckState.Unchecked)
        dialog.only_unmatched.setChecked(False)
        self.assertEqual(dialog.items.count(), 2)
        self.assertEqual(dialog.selected_ids(), ["101"])

    def test_selection_limit_prevents_101st_and_allows_correction(self):
        products = [(str(i), f'商品{i}') for i in range(101)]
        dialog = StrategyProductPicker(products, [str(i) for i in range(100)])
        self.addCleanup(dialog.deleteLater)
        dialog.next.click()
        dialog.next.click()
        item = dialog.items.item(0)
        item.setCheckState(Qt.CheckState.Checked)
        self.assertEqual(item.checkState(), Qt.CheckState.Unchecked)
        self.assertEqual(len(dialog.selected_ids()), 100)
        self.assertIn('最多选择 100', dialog.selection_notice.text())
        dialog.previous.click()
        dialog.items.item(0).setCheckState(Qt.CheckState.Unchecked)
        dialog.next.click()
        dialog.items.item(0).setCheckState(Qt.CheckState.Checked)
        self.assertIn('100', dialog.selected_ids())
        self.assertEqual(len(dialog.selected_ids()), 100)

    def test_over_limit_existing_draft_requires_reducing_selection(self):
        dialog = StrategyProductPicker([(str(i), f'商品{i}') for i in range(101)],
                                       [str(i) for i in range(101)])
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.items.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_select_all_uses_all_pages_not_search_and_preserves_existing_ids(self):
        dialog = StrategyProductPicker([(str(i), f'商品{i}') for i in range(60)], ['legacy'])
        self.addCleanup(dialog.deleteLater)
        dialog.search.setText('商品0')
        self.assertEqual(dialog.items.count(), 1)
        dialog.select_all.click()
        self.assertEqual(len(dialog.selected_ids()), 61)
        self.assertIn('legacy', dialog.selected_ids())
        self.assertIn('59', dialog.selected_ids())
        self.assertIn('新增商品不会自动加入', dialog.selection_notice.text())

    def test_select_all_over_limit_leaves_selection_unchanged(self):
        dialog = StrategyProductPicker([(str(i), f'商品{i}') for i in range(101)], ['0'])
        self.addCleanup(dialog.deleteLater)
        dialog.select_all.click()
        self.assertEqual(dialog.selected_ids(), ['0'])
        self.assertIn('超过 100', dialog.selection_notice.text())

    def test_select_all_empty_catalog_does_not_change_existing_ids(self):
        dialog = StrategyProductPicker([], ['legacy'])
        self.addCleanup(dialog.deleteLater)
        dialog.select_all.click()
        self.assertEqual(dialog.selected_ids(), ['legacy'])
        self.assertIn('没有可选择', dialog.selection_notice.text())

    def test_no_search_matches_explains_empty_and_preserves_selection(self):
        dialog = StrategyProductPicker([('101', '示例商品')], ['101'])
        self.addCleanup(dialog.deleteLater)
        dialog.search.setText('不存在的商品')
        self.assertEqual(dialog.items.count(), 0)
        self.assertFalse(dialog.empty_hint.isHidden())
        self.assertIn('已选商品仍然保留', dialog.empty_hint.text())
        self.assertEqual(dialog.selected_ids(), ['101'])
        dialog.search.clear()
        self.assertTrue(dialog.empty_hint.isHidden())
        self.assertEqual(dialog.items.item(0).checkState(), Qt.CheckState.Checked)

    def test_clear_requires_explicit_full_shop_scope(self):
        products = [(str(i), f'商品{i}') for i in range(60)]
        dialog = StrategyProductPicker(products, ['0', '55', 'legacy'])
        self.addCleanup(dialog.deleteLater)
        dialog.search.setText('商品0')
        dialog.clear_selection.click()
        self.assertEqual(dialog.selected_ids(), [])
        self.assertFalse(dialog.all_products.isChecked())
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn('匹配本店全部商品', dialog.selection_notice.text())
        dialog.all_products.setChecked(True)
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.selection_notice.text(), '')
        dialog.items.item(0).setCheckState(Qt.CheckState.Checked)
        self.assertFalse(dialog.all_products.isChecked())
        self.assertEqual(dialog.selected_ids(), ['0'])
        self.assertTrue(dialog.confirm_button.isEnabled())

    def test_unrestricted_toggle_clears_prior_specific_selection(self):
        dialog = StrategyProductPicker([('101', '商品一'), ('202', '商品二')], ['101', 'legacy'])
        self.addCleanup(dialog.deleteLater)
        dialog.all_products.setChecked(True)
        self.assertEqual(dialog.selected_ids(), [])
        dialog.all_products.setChecked(False)
        self.assertEqual(dialog.selected_ids(), [])
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn('重新选择', dialog.all_products.toolTip())

    def test_clear_discards_temporary_specific_selection(self):
        dialog = StrategyProductPicker([('101', '商品一')], ['101'])
        self.addCleanup(dialog.deleteLater)
        dialog.all_products.setChecked(True)
        dialog.clear_selection.click()
        self.assertFalse(dialog.all_products.isChecked())
        self.assertEqual(dialog.selected_ids(), [])
        self.assertFalse(dialog.confirm_button.isEnabled())

    def test_unrestricted_toggle_clears_over_limit_selection(self):
        products = [(str(i), f'商品{i}') for i in range(101)]
        dialog = StrategyProductPicker(products, [str(i) for i in range(101)])
        self.addCleanup(dialog.deleteLater)
        dialog.all_products.setChecked(True)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.all_products.setChecked(False)
        self.assertEqual(dialog.selected_ids(), [])
        self.assertFalse(dialog.confirm_button.isEnabled())

    def test_picker_controls_fit_small_dialog(self):
        dialog = StrategyProductPicker([('101', '模拟商品')], ['101', 'legacy'])
        self.addCleanup(dialog.deleteLater)
        dialog.resize(420, 400)
        dialog.show()
        self.app.processEvents()
        self.assertEqual(dialog.width(), 420)
        for widget in (dialog.search, dialog.manual_input, dialog.manual_add,
                       dialog.all_products, dialog.select_all, dialog.clear_selection,
                       dialog.only_unmatched, dialog.items, dialog.previous, dialog.counter,
                       dialog.next, dialog.confirm_button):
            point = widget.mapTo(dialog, widget.rect().topLeft())
            self.assertTrue(dialog.rect().contains(point))
            self.assertTrue(dialog.rect().contains(point + widget.rect().bottomRight()))

    def test_product_name_and_id_are_separate_and_tooltip_is_literal(self):
        dialog = StrategyProductPicker([('101', '<b>模拟商品</b>')], [])
        self.addCleanup(dialog.deleteLater)
        item = dialog.items.item(0)
        self.assertEqual(item.text(), '<b>模拟商品</b>\n商品 ID：101')
        self.assertIn('&lt;b&gt;模拟商品&lt;/b&gt;', item.toolTip())
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), '101')

    def test_multiline_name_does_not_displace_product_id(self):
        dialog = StrategyProductPicker([('101', '春秋\n\t长袖\r\n衬衫')], [])
        self.addCleanup(dialog.deleteLater)
        item = dialog.items.item(0)
        self.assertEqual(item.text(), '春秋 长袖 衬衫\n商品 ID：101')
        self.assertIn('春秋', item.toolTip())
        self.assertIn('长袖', item.toolTip())
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), '101')

    def test_accept_rejects_empty_scope_and_unsubmitted_manual_input(self):
        dialog = StrategyProductPicker([("101", "商品")], [])
        self.addCleanup(dialog.deleteLater)
        accepted = []
        dialog.accepted.connect(lambda: accepted.append(True))
        dialog.all_products.setChecked(False)
        dialog.accept()
        self.assertEqual(accepted, [])
        dialog.all_products.setChecked(True)
        dialog.manual_input.setPlainText("202")
        dialog.accept()
        self.assertEqual(accepted, [])
        dialog.manual_input.clear()
        dialog.accept()
        self.assertEqual(accepted, [True])

    def test_manual_ids_accept_multiple_separators_and_preserve_selection(self):
        dialog = StrategyProductPicker([('101', '商品')], ['101'])
        self.addCleanup(dialog.deleteLater)
        dialog.manual_input.setPlainText('101 202，303\n202')
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.manual_add.click()
        self.assertEqual(dialog.selected_ids(), ['101', '202', '303'])
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertIn('未核验商品归属', dialog.selection_notice.text())

    def test_manually_entered_known_id_does_not_warn_about_missing_match(self):
        dialog = StrategyProductPicker([('101', '商品')], [])
        self.addCleanup(dialog.deleteLater)
        dialog.manual_input.setPlainText('101')
        dialog.manual_add.click()
        self.assertEqual(dialog.selected_ids(), ['101'])
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertTrue(dialog.selection_notice.isHidden())

    def test_invalid_or_excess_manual_ids_do_not_partially_apply(self):
        dialog = StrategyProductPicker([('101', '商品')], ['101'])
        self.addCleanup(dialog.deleteLater)
        dialog.manual_input.setPlainText('202,unknown')
        dialog.manual_add.click()
        self.assertEqual(dialog.selected_ids(), ['101'])
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.manual_input.setPlainText(' '.join(str(i) for i in range(1, 102)))
        dialog.manual_add.click()
        self.assertEqual(dialog.selected_ids(), ['101'])
        self.assertIn('最多 100', dialog.manual_hint.text())

    def test_manual_unknown_warning_tracks_selection_after_other_changes(self):
        dialog = StrategyProductPicker([('101', '商品')], [])
        self.addCleanup(dialog.deleteLater)
        dialog.manual_input.setPlainText('202')
        dialog.manual_add.click()
        known = dialog.items.item(0)
        known.setCheckState(Qt.CheckState.Checked)
        self.assertIn('未核验商品归属', dialog.selection_notice.text())
        unknown = dialog.items.item(1)
        unknown.setCheckState(Qt.CheckState.Unchecked)
        self.assertNotIn('未核验商品归属', dialog.selection_notice.text())
        unknown.setCheckState(Qt.CheckState.Checked)
        self.assertIn('未核验商品归属', dialog.selection_notice.text())

    def test_optional_notices_only_take_space_when_needed(self):
        dialog = StrategyProductPicker([('101', '商品')], ['101'])
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        self.app.processEvents()
        self.assertTrue(dialog.manual_hint.isHidden())
        self.assertTrue(dialog.selection_notice.isHidden())
        dialog.manual_input.setPlainText('202')
        self.assertFalse(dialog.manual_hint.isHidden())
        dialog.manual_add.click()
        self.assertTrue(dialog.manual_hint.isHidden())
        self.assertFalse(dialog.selection_notice.isHidden())

    def test_enter_in_search_does_not_accept_draft(self):
        dialog = StrategyProductPicker([('101', '测试商品')], [])
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        dialog.search.setFocus()
        QTest.keyClicks(dialog.search, '101')
        QTest.keyClick(dialog.search, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.result(), 0)
        self.assertEqual(dialog.items.count(), 1)
        dialog.confirm_button.setFocus()
        QTest.keyClick(dialog.confirm_button, Qt.Key.Key_Space)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_enter_in_pending_manual_ids_does_not_accept_draft(self):
        dialog = StrategyProductPicker([('101', '测试商品')], ['101'])
        self.addCleanup(dialog.deleteLater)
        dialog.show()
        dialog.manual_input.setFocus()
        QTest.keyClicks(dialog.manual_input, '202')
        QTest.keyClick(dialog.manual_input, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.result(), 0)
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.selected_ids(), ['101'])
        self.assertEqual(dialog.manual_input.toPlainText(), '202\n')
        dialog.manual_add.click()
        self.assertEqual(dialog.selected_ids(), ['101', '202'])
        self.assertTrue(dialog.confirm_button.isEnabled())


class StrategyProductIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        strategy_fixtures.ReceptionStrategyEditorTests.setUpClass()

    def setUp(self):
        self.fixture = strategy_fixtures.ReceptionStrategyEditorTests('runTest')
        self.fixture.setUp()
        self.ui = self.fixture.ui
        self.addCleanup(self.fixture.doCleanups)
        self.ui.refresh_rules()
        self.assertEqual(self.ui.scope_combo.itemData(1), ('douyin', 'official-1'))
        self.ui.scope_combo.setCurrentIndex(1)

    def test_picker_adds_only_draft_and_preserves_unknown_ids(self):
        self.ui.goods_edit.setPlainText('existing')
        with patch.object(self.ui, '_product_picker_source', return_value=(7, [('123', '测试商品')])), \
             patch('ui.strategy_product_picker.StrategyProductPicker.exec', return_value=QDialog.DialogCode.Accepted), \
             patch('ui.strategy_product_picker.StrategyProductPicker.selected_ids', return_value=['123', 'existing']), \
             patch.object(self.ui.store, 'save_rule') as save:
            self.ui._choose_products()
        self.assertEqual(self.ui.goods_edit.toPlainText(), '123\nexisting')
        save.assert_not_called()

    def test_changed_editor_during_dialog_keeps_original_goods(self):
        self.ui.goods_edit.setPlainText('existing')
        def change(_dialog):
            self.ui.name_edit.setText('新草稿')
            return QDialog.DialogCode.Accepted
        with patch.object(self.ui, '_product_picker_source', return_value=(7, [('123', '测试商品')])), \
             patch('ui.strategy_product_picker.StrategyProductPicker.exec', new=change), \
             patch('ui.strategy_product_picker.StrategyProductPicker.selected_ids', return_value=['123']):
            self.ui._choose_products()
        self.assertEqual(self.ui.goods_edit.toPlainText(), 'existing')
        self.assertEqual(self.ui.name_edit.text(), '新草稿')

    def test_switching_shop_during_dialog_keeps_new_shop_draft(self):
        self.ui.goods_edit.setPlainText('original')
        def switch_shop(_dialog):
            self.ui.scope_combo.setCurrentIndex(2)
            self.ui.goods_edit.setPlainText('new-shop-draft')
            return QDialog.DialogCode.Accepted
        with patch.object(self.ui, '_product_picker_source', return_value=(7, [('123', '测试商品')])), \
             patch('ui.strategy_product_picker.StrategyProductPicker.exec', new=switch_shop), \
             patch('ui.strategy_product_picker.StrategyProductPicker.selected_ids', return_value=['123']), \
             patch.object(self.ui.store, 'save_rule') as save:
            self.ui._choose_products()
        self.assertEqual(self.ui.scope_combo.currentData(), ('pinduoduo', 'official-1'))
        self.assertEqual(self.ui.goods_edit.toPlainText(), 'new-shop-draft')
        save.assert_not_called()

    def test_switch_away_and_back_invalidates_open_picker(self):
        self.ui.goods_edit.setPlainText('original')
        def switch_away_and_back(_dialog):
            self.ui.scope_combo.setCurrentIndex(2)
            self.ui.scope_combo.setCurrentIndex(1)
            return QDialog.DialogCode.Accepted
        with patch.object(self.ui, '_product_picker_source', return_value=(7, [('123', '测试商品')])), \
             patch('ui.strategy_product_picker.StrategyProductPicker.exec', new=switch_away_and_back), \
             patch('ui.strategy_product_picker.StrategyProductPicker.selected_ids', return_value=['123']), \
             patch.object(self.ui.store, 'save_rule') as save:
            self.ui._choose_products()
        self.assertEqual(self.ui.scope_combo.currentData(), ('douyin', 'official-1'))
        self.assertEqual(self.ui.goods_edit.toPlainText(), 'original')
        self.assertIn('草稿已保留', self.ui.status.text())
        save.assert_not_called()

    def test_changed_mapping_or_missing_product_keeps_draft(self):
        self.ui.goods_edit.setPlainText('existing')
        for latest in ((8, [('123', '测试商品')]), (7, [])):
            with self.subTest(latest=latest), \
                 patch.object(self.ui, '_product_picker_source', side_effect=[(7, [('123', '测试商品')]), latest]), \
                 patch('ui.strategy_product_picker.StrategyProductPicker.exec', return_value=QDialog.DialogCode.Accepted), \
                 patch('ui.strategy_product_picker.StrategyProductPicker.selected_ids', return_value=['123']):
                self.ui._choose_products()
            self.assertEqual(self.ui.goods_edit.toPlainText(), 'existing')
            self.assertIn('草稿已保留', self.ui.status.text())

    def test_cancel_leaves_draft_unchanged(self):
        self.ui.goods_edit.setPlainText('existing')
        with patch.object(self.ui, '_product_picker_source', return_value=(7, [('123', '测试商品')])), \
             patch('ui.strategy_product_picker.StrategyProductPicker.exec', return_value=QDialog.DialogCode.Rejected):
            self.ui._choose_products()
        self.assertEqual(self.ui.goods_edit.toPlainText(), 'existing')

    def test_unmatched_filter_returns_full_scope_to_strategy_draft(self):
        self.ui.goods_edit.setPlainText("101\n202")

        def choose(dialog):
            dialog.only_unmatched.setChecked(True)
            self.assertEqual(dialog.items.count(), 1)
            self.assertEqual(dialog.items.item(0).data(Qt.ItemDataRole.UserRole), "202")
            dialog.confirm_button.click()
            return dialog.result()

        with patch.object(self.ui, "_product_picker_source", return_value=(7, [("101", "测试商品")])), \
             patch.object(StrategyProductPicker, "exec", new=choose), \
             patch.object(self.ui.store, "save_rule") as save:
            self.ui._choose_products()
        self.assertEqual(self.ui.goods_edit.toPlainText().splitlines(), ["101", "202"])
        self.assertIn("1 项未在本店知识库找到", self.ui.status.text())
        save.assert_not_called()

    def test_manual_id_can_be_added_to_draft_without_fabricated_catalog_match(self):
        def choose(dialog):
            dialog.manual_input.setPlainText('202')
            dialog.manual_add.click()
            return QDialog.DialogCode.Accepted
        with patch.object(self.ui, '_product_picker_source', return_value=(7, [('101', '测试商品')])), \
             patch('ui.strategy_product_picker.StrategyProductPicker.exec', new=choose), \
             patch.object(self.ui.store, 'save_rule') as save:
            self.ui._choose_products()
        self.assertEqual(self.ui.goods_edit.toPlainText(), '202')
        self.assertIn('未核验商品归属', self.ui.status.text())
        save.assert_not_called()

    def test_manual_id_that_appears_in_catalog_during_picker_requires_review(self):
        def choose(dialog):
            dialog.manual_input.setPlainText('202')
            dialog.manual_add.click()
            return QDialog.DialogCode.Accepted

        before = (7, [('101', '原商品')])
        after = (7, [('101', '原商品'), ('202', '新同步商品')])
        self.ui.goods_edit.setPlainText('101')
        with patch.object(self.ui, '_product_picker_source', side_effect=[before, after]), patch.object(
                StrategyProductPicker, 'exec', new=choose):
            self.ui._choose_products()
        self.assertEqual(self.ui.goods_edit.toPlainText(), '101')
        self.assertIn('原草稿已保留', self.ui.status.text())

    def test_picker_disabled_for_unverified_scope_and_failed_rule_read(self):
        self.assertTrue(self.ui.goods_picker_button.isEnabled())
        self.ui.scope_combo.setCurrentIndex(0)
        self.assertFalse(self.ui.goods_picker_button.isEnabled())
        self.assertIn('单个店铺', self.ui.goods_picker_button.toolTip())
        self.ui.scope_combo.setCurrentIndex(1)
        self.assertTrue(self.ui.goods_picker_button.isEnabled())
        from core.reception_reply_strategies import ReceptionReplyStrategyError
        with patch.object(self.ui.store, 'list_rules', side_effect=ReceptionReplyStrategyError('不可读取')):
            self.assertFalse(self.ui.refresh_rules())
        self.assertFalse(self.ui.goods_picker_button.isEnabled())
        self.assertIn('刷新', self.ui.goods_picker_button.toolTip())
        with patch.object(self.ui, '_product_picker_source') as source:
            self.ui._choose_products()
            source.assert_not_called()
        self.assertTrue(self.ui.refresh_rules())
        self.assertTrue(self.ui.goods_picker_button.isEnabled())

    def test_mapping_requires_exact_platform_shop_and_one_source(self):
        service = Mock()
        service.list_products_by_shop.return_value = [SimpleNamespace(goods_id='g1', goods_name='商品'),
                                                      SimpleNamespace(goods_id=0, goods_name='无效商品')]
        sources = [{'platform': 'douyin', 'shop_id': 'official-1', 'internal_id': 7},
                   {'platform': 'pinduoduo', 'shop_id': 'official-1', 'internal_id': 8}]
        with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=sources), \
             patch('core.di_container.container.get', return_value=service):
            self.assertEqual(self.ui._product_picker_source(('douyin', 'official-1')), (7, [('g1', '商品')]))
            service.list_products_by_shop.assert_called_once_with(7)
            sources.append(dict(sources[0]))
            with self.assertRaises(ValueError):
                self.ui._product_picker_source(('douyin', 'official-1'))

    def test_real_knowledge_service_uses_scoped_temporary_database(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from database.models import Base, Channel, Shop, ProductKnowledge
        from database.knowledge_service import KnowledgeService
        from core.reception_reply_engine import list_shared_knowledge_sources
        with tempfile.TemporaryDirectory() as folder:
            engine = create_engine('sqlite:///' + str(Path(folder) / 'fixture.sqlite'))
            try:
                Base.metadata.create_all(engine)
                factory = sessionmaker(bind=engine)
                with factory.begin() as session:
                    dy = Channel(channel_name='douyin')
                    pdd = Channel(channel_name='pinduoduo')
                    session.add_all([dy, pdd]); session.flush()
                    first = Shop(channel_id=dy.id, shop_id='official-1', shop_name='示例抖音')
                    second = Shop(channel_id=pdd.id, shop_id='official-1', shop_name='示例拼多多')
                    session.add_all([first, second]); session.flush()
                    first_id = first.id
                    session.add_all([ProductKnowledge(shop_id=first.id, goods_id=101, goods_name='抖音商品'),
                                     ProductKnowledge(shop_id=second.id, goods_id=202, goods_name='拼多多商品')])
                service = KnowledgeService.__new__(KnowledgeService)
                service.session_factory = factory
                with patch('core.reception_reply_engine.list_shared_knowledge_sources',
                           side_effect=lambda: list_shared_knowledge_sources(session_factory=factory)), \
                     patch('core.di_container.container.get', return_value=service):
                    self.assertEqual(self.ui._product_picker_source(('douyin', 'official-1')),
                                     (first_id, [('101', '抖音商品')]))
                    with patch('ui.strategy_product_picker.StrategyProductPicker.exec', return_value=QDialog.DialogCode.Accepted), \
                         patch('ui.strategy_product_picker.StrategyProductPicker.selected_ids', return_value=['101']):
                        self.ui._choose_products()
                self.assertEqual(self.ui.goods_edit.toPlainText(), '101')
                self.fixture.fill_rule()
                self.ui.enabled_check.setChecked(True)
                self.assertTrue(self.ui.save_rule())
                from core.reception_reply_strategies import ReceptionReplyStrategyResolver
                resolver = ReceptionReplyStrategyResolver(self.fixture.store)
                def resolve(platform, goods):
                    snapshot = SimpleNamespace(identity_verified=True, platform=platform, shop_id='official-1',
                                               source_text='请问发货', goods_id=goods, history=[])
                    return resolver.resolve(SimpleNamespace(snapshot=snapshot))
                self.assertIsNotNone(resolve('douyin', '101'))
                self.assertIsNone(resolve('douyin', '202'))
                self.assertIsNone(resolve('pinduoduo', '101'))
                unrestricted = self.fixture.store.list_rules()[0]
                unrestricted['goods_ids'] = []
                self.fixture.store.save_rule(unrestricted)
                self.assertIsNotNone(resolve('douyin', ''))
            finally:
                engine.dispose()

    def test_product_entry_prepares_rule_using_real_scoped_database(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from database.models import Base, Channel, Shop, ProductKnowledge
        from database.knowledge_service import KnowledgeService
        from core.reception_reply_engine import list_shared_knowledge_sources
        self.ui.scope_combo.setCurrentIndex(0)
        self.ui.platform_combo.setCurrentIndex(self.ui.platform_combo.findData('all'))
        with tempfile.TemporaryDirectory() as folder:
            engine = create_engine('sqlite:///' + str(Path(folder) / 'fixture.sqlite'))
            try:
                Base.metadata.create_all(engine)
                factory = sessionmaker(bind=engine)
                with factory.begin() as session:
                    channel = Channel(channel_name='douyin')
                    session.add(channel)
                    session.flush()
                    shop = Shop(channel_id=channel.id, shop_id='official-1', shop_name='测试店')
                    session.add(shop)
                    session.flush()
                    shop_id = shop.id
                    session.add(ProductKnowledge(shop_id=shop_id, goods_id=101, goods_name='测试商品'))
                service = KnowledgeService.__new__(KnowledgeService)
                service.session_factory = factory
                with patch('core.reception_reply_engine.list_shared_knowledge_sources',
                           side_effect=lambda: list_shared_knowledge_sources(session_factory=factory)), \
                     patch('core.di_container.container.get', return_value=service):
                    prepared = self.ui.prepare_product_rule(('douyin', 'official-1'), shop_id, 101)
                    self.assertTrue(prepared, self.ui.status.text())
                self.assertEqual(self.ui.scope_combo.currentData(), ('douyin', 'official-1'))
                self.assertEqual(self.ui.goods_edit.toPlainText(), '101')
                self.assertFalse(self.ui.enabled_check.isChecked())
                self.assertEqual(self.fixture.store.list_rules(), [])
            finally:
                engine.dispose()
