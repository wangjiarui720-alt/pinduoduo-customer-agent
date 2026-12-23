"""Product icon actions preserve the existing identity and keyboard contract."""
import os
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog
from ui.Knowledge_ui import KnowledgeUI, ProductActionIconButton, ProductDetailDialog


class ProductActionVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        service = Mock()
        service.get_all_shops.return_value = [Row(id=1, shop_name='店铺', channel_id=1, shop_id='one')]
        service.list_base_rules.return_value = []
        service.list_products_by_shop.return_value = [
            Row(id=101, shop_id=1, goods_id='p101', goods_name='同名商品',
                extracted_content='商品知识', price='29', last_extracted_at=None),
            Row(id=102, shop_id=1, goods_id='p102', goods_name='同名商品',
                extracted_content='', price='29', last_extracted_at=None),
        ]
        service.get_product_by_goods_id.side_effect = lambda shop_id, goods_id: next(
            (product for product in service.list_products_by_shop.return_value
             if product.shop_id == shop_id and product.goods_id == goods_id), None)
        with patch('ui.Knowledge_ui.container.get', return_value=service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._shop_name_platform_map = Mock(return_value={1: ('店铺', 'pinduoduo')})
        self.page.resize(480, 650)
        self.page.show()
        self.app.processEvents()
        self.page._refresh_product_table()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_empty_shop_hint_points_to_available_product_entry(self):
        self.page.knowledge_service.list_products_by_shop.return_value = []
        self.page._refresh_product_table()
        self.assertEqual(self.page.product_table.rowCount(), 0)
        self.assertFalse(self.page.clear_btn.isEnabled())
        self.assertIn('同步产品知识', self.page.product_table.empty_hint.text())
        self.assertFalse(self.page.sync_btn.isHidden())
        self.page._shop_name_platform_map.return_value = {1: ('店铺', 'douyin')}
        self.page._refresh_product_table()
        self.assertEqual(self.page.product_table.empty_hint.text(),
                         '本店暂无商品记录，可点击「录入商品」并填写官方商品 ID。')
        self.assertTrue(self.page.sync_btn.isHidden())
        self.assertFalse(self.page.product_entry_btn.isHidden())
        self.page._shop_name_platform_map.return_value = {1: ('店铺', 'pinduoduo')}
        with patch.object(self.page.knowledge_service, 'list_products_by_shop', side_effect=OSError):
            self.page._refresh_product_table()
            self.assertTrue(self.page.sync_btn.isHidden())
            self.assertFalse(self.page.product_retry_btn.isHidden())
        self.page._refresh_product_table()
        self.assertFalse(self.page.sync_btn.isHidden())
        self.assertTrue(self.page.product_retry_btn.isHidden())

    def test_row_actions_use_stored_goods_identity_even_if_label_changes(self):
        item = self.page.product_table.item(0, 0)
        item.setText('商品展示编号')
        with (patch.object(self.page, '_view_product_identity') as view,
              patch.object(self.page, '_delete_product_identity') as delete):
            self.page._view_product(0)
            self.page._on_delete_product(0)
        view.assert_called_once_with(1, 'p101', 101)
        delete.assert_called_once_with(1, 'p101', 101)

    def test_enter_opens_selected_product_only_after_results_are_current(self):
        table = self.page.product_table
        QApplication.setActiveWindow(self.page)
        table.selectRow(1)
        table.setFocus()
        self.app.processEvents()
        self.page.knowledge_service.get_session.reset_mock()
        opened = []
        identity_labels = []

        def close_detail(dialog):
            opened.append((dialog.product.shop_id, dialog.product.goods_id, dialog.product.id))
            identity_labels.append(dialog.product_id_label.accessibleName())
            return QDialog.DialogCode.Rejected

        with (patch.object(ProductDetailDialog, "exec", close_detail),
              patch("sys.excepthook") as slot_error):
            QTest.keyClick(table, Qt.Key.Key_Return)
            if slot_error.called:
                _, error, trace = slot_error.call_args.args
                raise error.with_traceback(trace)
            self.assertEqual(opened, [(1, "p102", 102)])
            self.assertIn("p102", identity_labels[0])
            self.assertEqual(table.selectionModel().selectedRows(0)[0].data(Qt.ItemDataRole.UserRole), 102)
            self.page.product_name_search.setText("新筛选")
            self.assertTrue(self.page._product_search_timer.isActive())
            QTest.keyClick(table, Qt.Key.Key_Enter)
            self.assertEqual(opened, [(1, "p102", 102)])
        self.page.knowledge_service.get_session.assert_not_called()

    def test_compact_icons_keep_names_tooltips_and_keyboard_identity(self):
        table = self.page.product_table
        self.assertEqual(table.item(1, 0).data(Qt.ItemDataRole.UserRole), 102)
        actions = table.cellWidget(1, 5).findChildren(ProductActionIconButton)
        self.assertEqual([button.text() for button in actions], ['新增商品策略', '学习', '查看学习信息', '删除'])
        for button, expected in zip(actions, ('新增商品策略：同名商品（商品 ID：p102）',
                                              'AI 学习商品：同名商品（商品 ID：p102）',
                                              '查看学习信息：同名商品（商品 ID：p102）',
                                              '删除商品知识：同名商品（商品 ID：p102）')):
            self.assertEqual(button.accessibleName(), expected)
            document = QTextDocument()
            document.setHtml(button.toolTip())
            self.assertEqual(document.toPlainText(), expected)
            self.assertFalse(button._product_icon.isNull())
            self.assertEqual((button.width(), button.height()), (32, 28))
        with patch.object(self.page, '_learn_product_identity') as learn, \
             patch.object(self.page, '_view_product_identity') as view, \
             patch.object(self.page, '_delete_product_identity') as delete:
            for button in actions[1:]:
                button.setFocus()
                QTest.keyClick(button, Qt.Key.Key_Space)
            learn.assert_called_once_with(1, 'p102', 102, self.page._thumbnail_generation)
            view.assert_called_once_with(1, 'p102', 102)
            delete.assert_called_once_with(1, 'p102', 102)
        with patch.object(self.page, '_product_page_action') as action:
            actions[0].setFocus()
            QTest.keyClick(actions[0], Qt.Key.Key_Space)
            action.assert_called_once_with('strategy', 1, 'p102', 102, self.page._thumbnail_generation)

    def test_missing_reference_assets_keep_usable_fallback_icons(self):
        with patch('utils.runtime_path.get_resource_path', return_value=Path('missing-reference-icon.png')):
            self.page._refresh_product_table()
        actions = self.page.product_table.cellWidget(1, 5).findChildren(ProductActionIconButton)
        self.assertEqual([button.text() for button in actions], ['新增商品策略', '学习', '查看学习信息', '删除'])
        self.assertTrue(all(not button._product_icon.isNull() for button in actions))

    def test_wide_product_actions_all_fit_their_cell(self):
        self.page.resize(1200, 700)
        self.app.processEvents()
        cell = self.page.product_table.cellWidget(1, 5)
        for button in cell.findChildren(ProductActionIconButton):
            self.assertTrue(cell.rect().contains(button.geometry()), button.text())

    def test_product_time_is_labeled_as_local_record_time(self):
        self.page.knowledge_service.list_products_by_shop.return_value[0].last_extracted_at = datetime(2026, 4, 3, 12, 34)
        self.page._refresh_product_table()
        self.assertEqual(self.page.product_table.horizontalHeaderItem(3).text(), '记录时间')
        self.assertIn('不代表完成学习', self.page.product_table.horizontalHeaderItem(3).toolTip())
        self.assertEqual(self.page.product_table.item(0, 3).text(), '2026-04-03 12:34')
        self.assertIn('不代表完成学习', self.page.product_table.item(0, 1).toolTip())

    def test_product_button_opens_unsaved_rule_for_selected_product(self):
        from core.reception_reply_strategies import ReceptionReplyStrategyStore
        from ui.main_ui import MainWindow
        from ui.reception_strategy_editor import ReceptionStrategyEditorUI
        session = {'identity_verified': True, 'platform': 'douyin', 'shop_id': 'one', 'display_name': '店铺'}
        registry = Row(list_sessions=lambda: [session])
        with tempfile.TemporaryDirectory() as folder:
            store = ReceptionReplyStrategyStore(Path(folder) / 'rules.json')
            editor = ReceptionStrategyEditorUI(Row(registry=registry), store=store)
            host = Row(knowledge_view=self.page, reception_strategy_editor_view=editor, open_tool=Mock(),
                       _navigation_sequence=0, stackedWidget=Row(currentWidget=lambda: self.page))
            self.page.product_strategy_requested.connect(lambda request: MainWindow._open_product_strategy(host, request))
            self.page._show_message = Mock()
            sources = [{'internal_id': 1, 'platform': 'douyin', 'shop_id': 'one'}]
            try:
                with patch('core.reception_reply_engine.list_shared_knowledge_sources', return_value=sources), \
                     patch.object(editor, '_product_picker_source', return_value=(1, [('p102', '同名商品')])):
                    actions = self.page.product_table.cellWidget(1, 5).findChildren(ProductActionIconButton)
                    actions[0].click()
                self.page._show_message.assert_not_called()
                host.open_tool.assert_called_once_with('strategy')
                self.assertEqual(editor.scope_combo.currentData(), ('douyin', 'one'))
                self.assertEqual(editor.goods_edit.toPlainText(), 'p102')
                self.assertFalse(editor.enabled_check.isChecked())
                self.assertEqual(store.list_rules(), [])
            finally:
                self.page.product_strategy_requested.disconnect()
                editor.close()

    def test_stale_product_strategy_button_does_not_open_editor(self):
        cell = self.page.product_table.cellWidget(1, 5)
        button = next(button for button in cell.findChildren(ProductActionIconButton)
                      if button.text() == '新增商品策略')
        requested = Mock()
        self.page.product_strategy_requested.connect(requested)
        with patch.object(self.page, '_show_message') as warning:
            self.page._thumbnail_generation += 1
            button.click()
        requested.assert_not_called()
        warning.assert_called_once()

    def test_product_button_uses_real_database_with_same_shop_id_across_platforms(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from database.models import Base, Channel, Shop, ProductKnowledge
        from database.knowledge_service import KnowledgeService
        from core.reception_reply_engine import list_shared_knowledge_sources
        from core.reception_reply_strategies import ReceptionReplyStrategyStore
        from ui.main_ui import MainWindow
        from ui.reception_strategy_editor import ReceptionStrategyEditorUI
        with tempfile.TemporaryDirectory() as folder:
            engine = create_engine('sqlite:///' + str(Path(folder) / 'catalog.sqlite'))
            Base.metadata.create_all(engine)
            factory = sessionmaker(bind=engine)
            with factory.begin() as session:
                dy, pdd = Channel(channel_name='douyin'), Channel(channel_name='pinduoduo')
                session.add_all([dy, pdd]); session.flush()
                shops = [Shop(channel_id=dy.id, shop_id='same-id', shop_name='同名店'),
                         Shop(channel_id=pdd.id, shop_id='same-id', shop_name='同名店')]
                session.add_all(shops); session.flush()
                dy_id = shops[0].id
                session.add_all([ProductKnowledge(shop_id=shops[0].id, goods_id=101, goods_name='同名商品'),
                                 ProductKnowledge(shop_id=shops[1].id, goods_id=202, goods_name='同名商品')])
            service = KnowledgeService.__new__(KnowledgeService)
            service.session_factory = factory
            sessions = [dict(identity_verified=True, platform=p, shop_id='same-id', display_name='同名店')
                        for p in ('douyin', 'pinduoduo')]
            store = ReceptionReplyStrategyStore(Path(folder) / 'rules.json')
            with patch('ui.Knowledge_ui.container.get', return_value=service), \
                 patch('ui.Knowledge_ui.ProductSyncService'), \
                 patch('core.reception_reply_engine.list_shared_knowledge_sources',
                       side_effect=lambda: list_shared_knowledge_sources(session_factory=factory)):
                page = KnowledgeUI()
                editor = ReceptionStrategyEditorUI(Row(registry=Row(list_sessions=lambda: sessions)), store=store)
                # Simulate a newly verified store not yet present in the
                # editor's last scope snapshot; the entry refreshes it.
                editor._verified_scopes.clear()
                host = Row(knowledge_view=page, reception_strategy_editor_view=editor, open_tool=Mock(),
                           _navigation_sequence=0, stackedWidget=Row(currentWidget=lambda: page))
                active = page

                def switch_to(view):
                    nonlocal active
                    active = view
                    host._navigation_sequence += 1

                host.stackedWidget.currentWidget = lambda: active
                host.switchTo = switch_to
                def open_strategy(_tool):
                    switch_to(editor)
                    return True

                host.open_tool.side_effect = open_strategy
                editor.catalog_return_requested.connect(lambda: MainWindow._return_to_product_catalog(host))
                page.product_strategy_requested.connect(lambda request: MainWindow._open_product_strategy(host, request))
                page._show_message = Mock()
                try:
                    page.shop_combo.setCurrentIndex(page.shop_combo.findData(dy_id))
                    page.resize(1200, 700); page.show(); self.app.processEvents()
                    page.product_id_search.setText("101")
                    page._product_search_timer.stop()
                    page._finish_product_search()
                    self.assertEqual(page.product_table.rowCount(), 1)
                    buttons = page.product_table.cellWidget(0, 5).findChildren(ProductActionIconButton)
                    next(b for b in buttons if b.text() == '新增商品策略').click()
                    page._show_message.assert_not_called()
                    host.open_tool.assert_called_once_with('strategy')
                    self.assertEqual(editor.scope_combo.currentData(), ('douyin', 'same-id'))
                    self.assertEqual(editor.goods_edit.toPlainText(), '101')
                    self.assertEqual(store.list_rules(), [])
                    editor.name_edit.setText('测试商品策略')
                    editor.keywords_edit.setPlainText('尺码')
                    editor.reply_edit.setPlainText('请参考商品尺码表。')
                    editor.enabled_check.setChecked(True)
                    self.assertTrue(editor.save_rule())
                    from core.reception_reply_strategies import ReceptionReplyStrategyResolver
                    resolver = ReceptionReplyStrategyResolver(store)
                    def resolve(platform, goods):
                        snapshot = Row(identity_verified=True, platform=platform, shop_id='same-id',
                                       source_text='尺码', goods_id=goods, history=[])
                        return resolver.resolve(Row(snapshot=snapshot))
                    self.assertIsNotNone(resolve('douyin', '101'))
                    self.assertIsNone(resolve('douyin', '202'))
                    self.assertIsNone(resolve('pinduoduo', '101'))
                    editor.reply_edit.setPlainText('未保存的策略草稿')
                    saved_id = editor._current_id
                    self.assertEqual(editor.catalog_return_button.text(), '返回商品知识')
                    with patch.object(page, '_open_product_catalog') as reopen:
                        editor.catalog_return_button.click()
                    reopen.assert_not_called()
                    self.assertIs(active, page)
                    self.assertEqual(page.product_id_search.text(), "101")
                    self.assertEqual(page.current_shop_id, dy_id)
                    self.assertEqual(editor._drafts[saved_id]['reply'], '未保存的策略草稿')
                finally:
                    page.close(); editor.close(); page.deleteLater(); editor.deleteLater()
                    self.app.processEvents(); engine.dispose()

    def test_unreadable_reference_assets_keep_usable_fallback_icons(self):
        with tempfile.TemporaryDirectory() as folder:
            invalid = Path(folder) / 'broken.png'
            invalid.write_bytes(b'not an image')
            with patch('utils.runtime_path.get_resource_path', return_value=invalid):
                self.page._refresh_product_table()
            actions = self.page.product_table.cellWidget(1, 5).findChildren(ProductActionIconButton)
            self.assertEqual([button.text() for button in actions], ['新增商品策略', '学习', '查看学习信息', '删除'])
            self.assertTrue(all(not button._product_icon.isNull() for button in actions))


if __name__ == '__main__':
    unittest.main()
