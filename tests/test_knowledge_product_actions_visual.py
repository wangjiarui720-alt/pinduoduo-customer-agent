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
from PyQt6.QtWidgets import QApplication
from ui.Knowledge_ui import KnowledgeUI, ProductActionIconButton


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
        self.page.resize(480, 650)
        self.page.show()
        self.app.processEvents()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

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
                page.product_strategy_requested.connect(lambda request: MainWindow._open_product_strategy(host, request))
                page._show_message = Mock()
                try:
                    page.shop_combo.setCurrentIndex(page.shop_combo.findData(dy_id))
                    page.resize(1200, 700); page.show(); self.app.processEvents()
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
