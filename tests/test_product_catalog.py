import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QEvent, QPoint, QRect, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (QApplication, QDialog, QLabel, QLineEdit, QPushButton, QSpinBox,
                             QStackedWidget, QTableWidget, QWidget)
from qfluentwidgets import ComboBox
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from database.models import Channel, ProductKnowledge, Shop
from ui.Knowledge_ui import KnowledgeUI, ProductDetailDialog

_app = None


class ProductCatalogTests(unittest.TestCase):
    def test_catalog_creates_an_exact_product_strategy_without_switching_shops(self):
        from core.reception_reply_engine import list_shared_knowledge_sources
        from core.reception_reply_strategies import ReceptionReplyStrategyResolver, ReceptionReplyStrategyStore
        from database.knowledge_service import KnowledgeService
        from database.models import Base
        from ui.main_ui import MainWindow
        from ui.reception_strategy_editor import ReceptionStrategyEditorUI

        global _app
        _app = QApplication.instance() or QApplication([])
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        factory = sessionmaker(bind=engine)
        shared_goods = 1812345678901234567
        platforms = ('douyin', 'pinduoduo')
        with factory.begin() as session:
            for local_id, platform in enumerate(platforms, 1):
                session.add_all([
                    Channel(id=local_id, channel_name=platform),
                    Shop(id=local_id, channel_id=local_id, shop_id='shared-shop', shop_name='同名店'),
                    ProductKnowledge(id=local_id, shop_id=local_id, goods_id=shared_goods, goods_name='同名商品'),
                ])
        service = KnowledgeService.__new__(KnowledgeService)
        service.session_factory = factory
        registry = SimpleNamespace(list_sessions=lambda: [
            {'identity_verified': True, 'platform': platform, 'shop_id': 'shared-shop', 'display_name': '同名店'}
            for platform in platforms
        ])
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        store = ReceptionReplyStrategyStore(Path(temp.name) / 'rules.json')
        original = store.save_rule({'name': '原有策略', 'keywords': ['物流'], 'reply': '原有内容'})
        with patch('ui.Knowledge_ui.container.get', return_value=service), \
             patch('ui.Knowledge_ui.ProductSyncService'), \
             patch('core.reception_reply_engine.list_shared_knowledge_sources',
                   side_effect=lambda: list_shared_knowledge_sources(session_factory=factory)):
            page = KnowledgeUI()
            editor = ReceptionStrategyEditorUI(SimpleNamespace(registry=registry), store=store)
            stack = QStackedWidget()
            stack.addWidget(page)
            stack.addWidget(editor)
            try:
                app_host = SimpleNamespace(knowledge_view=page, reception_strategy_editor_view=editor,
                                           _navigation_sequence=0, stackedWidget=stack)

                def switch_to(view):
                    app_host._navigation_sequence += 1
                    stack.setCurrentWidget(view)

                def open_strategy(_tool):
                    switch_to(editor)
                    return True

                app_host.switchTo = switch_to
                app_host.open_tool = Mock(side_effect=open_strategy)
                page.product_strategy_requested.connect(lambda request: MainWindow._open_product_strategy(app_host, request))
                page.shop_combo.setCurrentIndex(page.shop_combo.findData(1))
                self.assertTrue(editor.refresh_rules(select_id=original['id']))
                editor.reply_edit.setPlainText('原有策略的待保存草稿')
                page._show_message = Mock()

                def choose_product(dialog, *, replace_selected=False):
                    table = dialog.findChild(QTableWidget)
                    action = next((button for button in dialog.findChildren(QPushButton)
                                   if button.text() == '新增商品策略'), None)
                    self.assertIsNotNone(action, '跨店商品总览应提供新增商品策略')
                    self.assertFalse(action.isEnabled())
                    row = next(i for i in range(table.rowCount()) if table.item(i, 2).text() == '拼多多')
                    table.selectRow(row)
                    dialog.resize(440, 520)
                    dialog.show()
                    _app.processEvents()
                    self.assertTrue(action.isEnabled())
                    self.assertTrue(table.isColumnHidden(2))
                    self.assertTrue(table.isColumnHidden(3))
                    self.assertIn('同名商品\n拼多多 · 同名店', table.item(row, 1).text())
                    self.assertGreaterEqual(table.rowHeight(row), 2 * table.fontMetrics().lineSpacing())
                    original_request = table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                    dialog.resize(650, 520)
                    _app.processEvents()
                    self.assertFalse(table.isColumnHidden(2))
                    self.assertFalse(table.isColumnHidden(3))
                    self.assertEqual(table.item(row, 1).text(), '同名商品')
                    dialog.resize(440, 520)
                    _app.processEvents()
                    selected = table.selectionModel().selectedRows(0)
                    self.assertEqual([item.data(Qt.ItemDataRole.UserRole) for item in selected], [original_request])
                    selection_note = dialog.findChild(QLabel, 'productCatalogSelection')
                    self.assertIn('拼多多 · 同名店', selection_note.text())
                    self.assertIn('官方店铺 ID shared-shop', selection_note.text())
                    self.assertIn(str(shared_goods), selection_note.text())
                    self.assertEqual(action.accessibleDescription(), selection_note.text())
                    self.assertLess(dialog.width(), 540)
                    self.assertGreaterEqual(selection_note.height(), selection_note.heightForWidth(selection_note.width()))
                    bounds = selection_note.rect().translated(selection_note.mapTo(dialog, QPoint()))
                    self.assertTrue(dialog.rect().contains(bounds))
                    action.click()
                    if replace_selected:
                        with factory.begin() as session:
                            session.delete(session.get(ProductKnowledge, 2))
                            session.flush()
                            session.add(ProductKnowledge(id=3, shop_id=2, goods_id=shared_goods, goods_name='同名商品'))
                    return dialog.result()

                with patch.object(QDialog, 'exec', lambda dialog: choose_product(dialog, replace_selected=True)):
                    page._open_product_catalog()
                app_host.open_tool.assert_not_called()
                page._show_message.assert_called_once_with('warning', '店铺或商品身份已变化，请重新打开跨店商品总览。')
                self.assertEqual(editor.reply_edit.toPlainText(), '原有策略的待保存草稿')
                self.assertEqual(store.list_rules(), [original])
                page._show_message.reset_mock()

                with patch.object(QDialog, 'exec', choose_product):
                    page._open_product_catalog()

                app_host.open_tool.assert_called_once_with('strategy')
                page._show_message.assert_not_called()
                self.assertEqual(page.current_shop_id, 1)
                self.assertEqual(editor.scope_combo.currentData(), ('pinduoduo', 'shared-shop'))
                self.assertEqual(editor.goods_edit.toPlainText(), str(shared_goods))
                self.assertFalse(editor.enabled_check.isChecked())
                self.assertEqual(store.list_rules(), [original])
                back = editor.catalog_return_button
                self.assertFalse(back.isHidden())
                editor.catalog_return_requested.connect(lambda: MainWindow._return_to_product_catalog(app_host))
                editor.name_edit.setText('精确商品策略')
                editor.keywords_edit.setPlainText('尺码')
                editor.reply_edit.setPlainText('请看商品尺码表。')
                draft = editor._form()
                stack.resize(1000, 610)
                stack.show()
                _app.processEvents()
                self.assertTrue(editor.toolbar.isVisible())
                self.assertTrue(editor.rule_list.isVisible())
                editor.search.setFocus()
                stack.resize(470, 610)
                _app.processEvents()
                self.assertFalse(editor.toolbar.isVisible())
                self.assertIs(_app.focusWidget(), editor.save_button)
                self.assertFalse(editor.local_shop_id_edit.isVisible())
                self.assertFalse(editor.rule_list.isVisible())
                self.assertGreaterEqual(editor.editor_scroll.viewport().height(), 360)
                bound_shop = '拼多多 · 同名店 · shared-shop'
                self.assertEqual(editor.scope_combo.toolTip(), bound_shop)
                self.assertEqual(editor.scope_combo.accessibleDescription(), bound_shop)
                self.assertTrue(back.isVisible())
                self.assertTrue(editor.save_button.isVisible())
                editor.back_to_overview.click()
                self.assertTrue(editor.toolbar.isVisible())
                self.assertTrue(editor.local_shop_id_edit.isVisible())
                editor.new_button.click()
                self.assertFalse(editor.toolbar.isVisible())
                self.assertEqual(editor._form(), draft)

                def resume_product_draft(dialog):
                    table = dialog.findChild(QTableWidget)
                    selected = table.selectionModel().selectedRows(2)
                    self.assertEqual([item.data() for item in selected], ['拼多多'])
                    action = next(button for button in dialog.findChildren(QPushButton)
                                  if button.text() == '新增商品策略')
                    action.click()
                    return dialog.result()

                with patch.object(QDialog, 'exec', resume_product_draft):
                    back.click()
                self.assertIs(stack.currentWidget(), editor)
                self.assertEqual(app_host.open_tool.call_count, 2)
                page._show_message.assert_not_called()
                self.assertEqual(editor.name_edit.text(), '精确商品策略')
                self.assertEqual(editor.keywords_edit.toPlainText(), '尺码')
                self.assertEqual(editor.reply_edit.toPlainText(), '请看商品尺码表。')
                self.assertEqual(editor.scope_combo.currentData(), ('pinduoduo', 'shared-shop'))
                self.assertEqual(editor.goods_edit.toPlainText(), str(shared_goods))
                self.assertFalse(editor.enabled_check.isChecked())
                self.assertEqual(store.list_rules(), [original])
                editor.enabled_check.setChecked(True)
                self.assertTrue(editor.save_rule())
                resolver = ReceptionReplyStrategyResolver(store)
                for platform, expected in [('pinduoduo', True), ('douyin', False)]:
                    snapshot = SimpleNamespace(identity_verified=True, platform=platform, shop_id='shared-shop',
                                               source_text='尺码', goods_id=str(shared_goods), history=[])
                    self.assertEqual(resolver.resolve(SimpleNamespace(snapshot=snapshot)) is not None, expected)
                self.assertIs(stack.currentWidget(), editor)
                self.assertEqual(back.text(), '返回跨店总览')
                self.assertFalse(back.isHidden())
                editor.reply_edit.setPlainText('策略保存之后的草稿')
                saved_rules = store.list_rules()
                saved_id = editor._current_id
                reopened = []

                def check_reopened_catalog(dialog):
                    table = dialog.findChild(QTableWidget)
                    rows = table.selectionModel().selectedRows(2)
                    reopened.append([row.data() for row in rows])
                    dialog.reject()
                    return dialog.result()

                with patch.object(QDialog, 'exec', check_reopened_catalog):
                    editor._mutation_in_flight = True
                    back.click()
                    self.assertIn("请完成后再返回", editor.status.text())
                    self.assertEqual(editor.reply_edit.toPlainText(), '策略保存之后的草稿')
                    editor._mutation_in_flight = False
                    self.assertIs(stack.currentWidget(), editor)
                    self.assertEqual(reopened, [])
                    back.click()
                self.assertEqual(reopened, [['拼多多']])
                self.assertIs(stack.currentWidget(), page)
                self.assertEqual(page.current_shop_id, 1)
                self.assertEqual(editor._drafts[saved_id]['reply'], '策略保存之后的草稿')
                self.assertEqual(store.list_rules(), saved_rules)
                self.assertTrue(editor.refresh_rules(select_id=original['id']))
                self.assertEqual(editor.reply_edit.toPlainText(), '原有策略的待保存草稿')
                with factory.begin() as session:
                    session.get(Shop, 2).shop_id = ''

                def check_missing_official_id(dialog):
                    table = dialog.findChild(QTableWidget)
                    table.selectRow(next(row for row in range(table.rowCount()) if table.item(row, 2).text() == '拼多多'))
                    actions = {button.text(): button for button in dialog.findChildren(QPushButton)}
                    self.assertTrue(actions['打开商品'].isEnabled())
                    self.assertFalse(actions['新增商品策略'].isEnabled())
                    note = dialog.findChild(QLabel, 'productCatalogSelection').text()
                    self.assertIn('官方店铺 ID —', note)
                    self.assertIn('请先核对官方店铺 ID 和商品 ID', note)
                    self.assertIn(str(shared_goods), note)
                    dialog.reject()
                    return dialog.result()

                with patch.object(QDialog, 'exec', check_missing_official_id):
                    page._open_product_catalog()
                self.assertEqual(store.list_rules(), saved_rules)
            finally:
                stack.close()
                stack.deleteLater()
                _app.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_catalog_reopens_filtered_page_and_rechecks_the_selected_record(self):
        global _app
        _app = QApplication.instance() or QApplication([])
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        for model in (Channel, Shop, ProductKnowledge):
            model.__table__.create(engine)
        factory = sessionmaker(bind=engine)
        with factory.begin() as session:
            session.add(Channel(id=1, channel_name='pinduoduo'))
            session.add(Shop(id=1, channel_id=1, shop_id='example-shop', shop_name='目标店铺'))
            session.add_all(ProductKnowledge(id=i + 1, shop_id=1, goods_id=1000 + i,
                                             goods_name='同款商品', learn_status='learned') for i in range(53))
            session.add(ProductKnowledge(id=54, shop_id=1, goods_id=9000, goods_name='其他商品',
                                         learn_status='pending'))
        host = QWidget()
        host._shop_view_epoch = host._knowledge_view_epoch = 0
        host.knowledge_service = SimpleNamespace(get_session=factory)

        def parts(dialog):
            table = dialog.findChild(QTableWidget)
            search = next(field for field in dialog.findChildren(QLineEdit)
                          if field.placeholderText() == '商品名称或完整商品 ID')
            shop = next(field for field in dialog.findChildren(QLineEdit)
                        if field.accessibleName() == '按店铺名称筛选')
            platform = next(box for box in dialog.findChildren(ComboBox) if box.findData('pinduoduo') >= 0)
            state = next(box for box in dialog.findChildren(ComboBox) if box.findData('learned') >= 0)
            return table, search, shop, platform, state

        def select_second_page(dialog):
            table, search, shop, platform, state = parts(dialog)
            platform.setCurrentIndex(platform.findData('pinduoduo'))
            state.setCurrentIndex(state.findData('learned'))
            search.setText('同款')
            shop.setText('目标')
            search.returnPressed.emit()
            table.horizontalHeader().sectionClicked.emit(0)
            next(button for button in dialog.findChildren(QPushButton) if button.text() == '下一页').click()
            self.assertEqual(table.item(1, 0).text(), '1051')
            table.selectRow(1)
            buttons = {button.text(): button for button in dialog.findChildren(QPushButton)}
            shop.setText('尚未搜索的其他店铺')
            note = dialog.findChild(QLabel, 'productCatalogSelection')
            self.assertIn('请点击搜索更新结果', note.text())
            self.assertEqual([row.data() for row in table.selectionModel().selectedRows(0)], ['1051'])
            for action in ('打开商品', '新增商品策略', '上一页', '下一页', '跳页'):
                self.assertFalse(buttons[action].isEnabled(), action)
            table.itemActivated.emit(table.item(1, 0))
            self.assertNotEqual(dialog.result(), QDialog.DialogCode.Accepted)
            shop.setText('目标')
            self.assertTrue(buttons['打开商品'].isEnabled())
            self.assertTrue(buttons['新增商品策略'].isEnabled())
            self.assertTrue(buttons['上一页'].isEnabled())
            self.assertEqual([row.data() for row in table.selectionModel().selectedRows(0)], ['1051'])
            close_button = buttons['关闭总览']
            dialog.layout().activate()
            self.assertLessEqual(dialog.minimumSizeHint().width(), dialog.screen().availableGeometry().width())
            self.assertLessEqual(dialog.minimumSizeHint().height(), dialog.screen().availableGeometry().height())
            close_button.click()
            return dialog.result()

        def check_restored_view(dialog, *, selected, page_number=2):
            table, search, shop, platform, state = parts(dialog)
            self.assertEqual((platform.currentData(), search.text(), shop.text(), state.currentData()),
                             ('pinduoduo', '同款', '目标', 'learned'))
            header = table.horizontalHeader()
            self.assertTrue(header.isSortIndicatorShown())
            self.assertEqual((header.sortIndicatorSection(), header.sortIndicatorOrder()),
                             (0, Qt.SortOrder.AscendingOrder))
            self.assertEqual(dialog.findChild(QSpinBox).value(), page_number)
            rows = table.selectionModel().selectedRows(0)
            self.assertEqual([row.data() for row in rows], [selected] if selected is not None else [])
            dialog.reject()
            return dialog.result()

        try:
            with patch.object(QDialog, 'exec', select_second_page):
                KnowledgeUI._open_product_catalog(host)
            with patch.object(QDialog, 'exec', lambda dialog: check_restored_view(dialog, selected='1051')):
                KnowledgeUI._open_product_catalog(host)
            with factory.begin() as session:
                session.delete(session.get(ProductKnowledge, 52))
                session.flush()
                session.add(ProductKnowledge(id=99, shop_id=1, goods_id=1051, goods_name='同款商品',
                                             learn_status='learned'))
            with patch.object(QDialog, 'exec', lambda dialog: check_restored_view(dialog, selected=None)):
                KnowledgeUI._open_product_catalog(host)
            with factory.begin() as session:
                session.query(ProductKnowledge).filter(ProductKnowledge.goods_id >= 1020).delete()
            with patch.object(QDialog, 'exec', lambda dialog: check_restored_view(dialog, selected=None,
                                                                                 page_number=1)):
                KnowledgeUI._open_product_catalog(host)

            def close_after_read_failure(dialog):
                table, search, *_ = parts(dialog)
                with patch.object(host.knowledge_service, 'get_session', side_effect=OSError('offline')):
                    search.setText('offline-filter')
                    search.returnPressed.emit()
                self.assertFalse(table.isEnabled())
                dialog.reject()
                return dialog.result()

            def check_failed_filter_restored(dialog):
                table, search, *_ = parts(dialog)
                self.assertEqual(search.text(), 'offline-filter')
                self.assertTrue(table.isEnabled())
                self.assertEqual(table.rowCount(), 0)
                dialog.reject()
                return dialog.result()

            with patch.object(QDialog, 'exec', close_after_read_failure):
                KnowledgeUI._open_product_catalog(host)
            with patch.object(QDialog, 'exec', check_failed_filter_restored):
                KnowledgeUI._open_product_catalog(host)
        finally:
            host.close()
            host.deleteLater()
            _app.processEvents()

    def test_deleted_product_leaves_current_shop_selected(self):
        host = Mock()
        host.shop_combo.findData.return_value = 1
        host._shop_identities = {2: (2, 'shared')}
        host._identity_map.return_value = host._shop_identities
        host.knowledge_service.get_product_by_goods_id.return_value = None

        KnowledgeUI._open_catalog_product(host, 2, (2, 'shared'), 100, 5)

        host.shop_combo.setCurrentIndex.assert_not_called()
        host._view_product_identity.assert_not_called()
        host._show_message.assert_called_once()

    def test_duplicate_official_ids_open_selected_platform_record(self):
        global _app
        _app = QApplication.instance() or QApplication([])
        app = _app
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        for model in (Channel, Shop, ProductKnowledge):
            model.__table__.create(engine)
        with Session(engine) as session:
            for key, platform in enumerate(('douyin', 'pinduoduo'), 1):
                session.add_all([
                    Channel(id=key, channel_name=platform),
                    Shop(id=key, channel_id=key, shop_id='shared', shop_name=platform),
                    ProductKnowledge(id=key, shop_id=key, goods_id=100, goods_name=platform,
                                     learn_status='failed' if key == 2 else 'legacy'),
                ])
            session.add(Channel(id=3, channel_name='taobao'))
            session.add(Shop(id=3, channel_id=3, shop_id='third', shop_name='淘宝店'))
            session.add_all(ProductKnowledge(id=n, shop_id=3, goods_id=n, goods_name='分页样例')
                            for n in range(3, 52))
            session.commit()

        host = QWidget()
        sessions = Mock(side_effect=[RuntimeError('database temporarily unavailable'), Session(engine)])
        host.knowledge_service = SimpleNamespace(get_session=sessions)
        host.shop_combo = Mock()
        host.shop_combo.findData.return_value = 1
        host.shop_combo.itemData.return_value = 2
        host._shop_identities = {1: (1, 'shared'), 2: (2, 'shared')}
        host._identity_map = KnowledgeUI._identity_map
        host._shop_view_epoch = host._thumbnail_generation = 0
        host._knowledge_view_epoch = 0
        host._shop_cache = {2: 'pinduoduo'}
        host._product_detail_thumbnail = Mock(return_value=None)
        host.shop_combo.setCurrentIndex.side_effect = lambda _: setattr(host, 'current_shop_id', 2)
        host._current_shop_identity = (2, 'shared')
        host._verified_shop_identity = lambda shop_id: KnowledgeUI._verified_shop_identity(host, shop_id)
        host._product_for_identity = lambda *args: KnowledgeUI._product_for_identity(host, *args)
        host._view_product_identity = lambda *args: KnowledgeUI._view_product_identity(host, *args)
        opened_details = []

        def read_shops():
            with Session(engine) as session:
                return session.query(Shop).all()

        def read_product(shop_id, goods_id):
            with Session(engine) as session:
                return session.query(ProductKnowledge).filter_by(shop_id=shop_id, goods_id=goods_id).one()

        host.knowledge_service.get_all_shops = read_shops
        host.knowledge_service.get_product_by_goods_id = read_product
        host._open_catalog_product = lambda *args: KnowledgeUI._open_catalog_product(host, *args)

        def choose(dialog):
            if isinstance(dialog, ProductDetailDialog):
                opened_details.append((dialog.product.id, dialog.name_edit.text()))
                return QDialog.DialogCode.Rejected
            available = dialog.screen().availableGeometry()
            self.assertLessEqual(dialog.width(), available.width())
            self.assertLessEqual(dialog.height(), available.height())
            dialog.resize(420, 420)
            dialog.show()
            app.processEvents()
            self.assertEqual(dialog.width(), 420)
            fields = dialog.findChildren(QLineEdit, options=Qt.FindChildOption.FindDirectChildrenOnly)
            fields += dialog.findChildren(ComboBox)
            fields += [b for b in dialog.findChildren(QPushButton) if b.text() in ('搜索', '重置')]
            self.assertEqual(len(fields), 6)
            bounds = [QRect(field.mapTo(dialog, QPoint()), field.size()) for field in fields]
            for i, rect in enumerate(bounds):
                self.assertTrue(dialog.rect().contains(rect))
                self.assertFalse(any(rect.intersects(other) for other in bounds[:i]))
            table = dialog.findChild(QTableWidget)
            status = dialog.findChild(QLabel, 'productCatalogStatus')
            retry = next(b for b in dialog.findChildren(QPushButton) if b.text() == '重试')
            footer_controls = [status, dialog.findChild(QSpinBox)] + [
                button for button in dialog.findChildren(QPushButton)
                if button.text() in ('上一页', '下一页', '跳页', '重试', '打开商品', '新增商品策略', '关闭总览')
            ]
            footer_bounds = [QRect(control.mapTo(dialog, QPoint()), control.size()) for control in footer_controls]
            for i, rect in enumerate(footer_bounds):
                self.assertTrue(dialog.rect().contains(rect))
                self.assertFalse(any(rect.intersects(other) for other in footer_bounds[:i]))
            self.assertEqual(table.rowCount(), 0)
            self.assertFalse(retry.isHidden())
            retry.click()
            self.assertTrue(retry.isHidden())
            sessions.side_effect = lambda: Session(engine)
            self.assertEqual(table.rowCount(), 50)
            app.processEvents()
            self.assertLessEqual(table.horizontalHeader().length(), table.viewport().width())
            self.assertIn('1 / 2 页 · 共 51 条', status.text())
            page_number = dialog.findChild(QSpinBox)
            jump = next(b for b in dialog.findChildren(QPushButton) if b.text() == '跳页')
            page_number.setValue(2)
            table.selectRow(0)
            with patch.object(host.knowledge_service, 'get_session', side_effect=OSError('offline')):
                jump.click()
            self.assertEqual(table.rowCount(), 50)
            self.assertFalse(table.isEnabled())
            self.assertFalse(jump.isEnabled())
            self.assertFalse(page_number.isEnabled())
            self.assertFalse(next(b for b in dialog.findChildren(QPushButton)
                                  if b.text() == '打开商品').isEnabled())
            retry.click()
            self.assertTrue(table.isEnabled())
            self.assertIn('2 / 2 页 · 共 51 条', status.text())
            self.assertEqual(table.rowCount(), 1)
            page_number.setValue(1)
            jump.click()
            self.assertEqual(table.rowCount(), 50)
            table.horizontalHeader().sectionClicked.emit(0)
            self.assertEqual(table.item(0, 0).text(), '3')
            table.horizontalHeader().sectionClicked.emit(0)
            self.assertEqual(table.item(0, 0).text(), '100')
            platform = next(box for box in dialog.findChildren(ComboBox) if box.findData('taobao') >= 0)
            platform.setCurrentIndex(platform.findData('taobao'))
            self.assertEqual(table.rowCount(), 49)
            self.assertIn('1 / 1 页 · 共 49 条', status.text())
            self.assertEqual(platform.currentText(), '淘宝')
            self.assertEqual(table.item(0, 2).text(), '淘宝')
            table.selectRow(0)
            strategy = next(b for b in dialog.findChildren(QPushButton) if b.text() == '新增商品策略')
            self.assertFalse(strategy.isEnabled())
            self.assertIn('该平台暂未接入商品策略', strategy.accessibleDescription())
            self.assertIn('该平台暂未接入商品策略', dialog.findChild(QLabel, 'productCatalogSelection').text())
            platform.setCurrentIndex(0)
            following = next(b for b in dialog.findChildren(QPushButton) if b.text() == '下一页')
            self.assertTrue(following.isEnabled())
            with Session(engine) as session:
                from sqlalchemy import delete
                session.execute(delete(ProductKnowledge).where(ProductKnowledge.id > 2))
                session.commit()
            following.click()
            self.assertEqual(table.rowCount(), 2)
            self.assertFalse(following.isEnabled())
            self.assertIn('1 / 1 页 · 共 2 条', status.text())
            button = next(b for b in dialog.findChildren(QPushButton) if b.text() == '打开商品')
            self.assertFalse(button.isEnabled())
            shop_search = next(field for field in dialog.findChildren(QLineEdit)
                               if field.accessibleName() == '按店铺名称筛选')
            def superseded_read():
                sessions.side_effect = lambda: Session(engine)
                shop_search.setText('pinduoduo')
                shop_search.returnPressed.emit()
                raise OSError('old request failed')

            sessions.side_effect = superseded_read
            shop_search.returnPressed.emit()
            self.assertTrue(table.isEnabled())
            self.assertTrue(retry.isHidden())
            self.assertEqual(table.item(0, 3).text(), 'pinduoduo')

            shop_search.setText('pinduoduo')
            shop_search.returnPressed.emit()
            self.assertEqual(table.rowCount(), 1)
            self.assertEqual(table.item(0, 3).text(), 'pinduoduo')
            state = next(field for field in dialog.findChildren(ComboBox)
                         if field.accessibleName() == '按学习状态筛选')
            state.setCurrentIndex(state.findData('learned'))
            self.assertEqual(table.rowCount(), 0)
            self.assertEqual(status.text(), '暂无匹配商品')
            shop_search.clear()
            state.setCurrentIndex(state.findData('unknown'))
            self.assertEqual(table.rowCount(), 1)
            self.assertEqual(table.item(0, 4).text(), '状态待核验')
            shop_search.setText('pinduoduo')
            state.setCurrentIndex(state.findData('failed'))
            self.assertEqual(table.rowCount(), 1)
            self.assertEqual(table.item(0, 4).text(), '学习失败')
            reset = next(b for b in dialog.findChildren(QPushButton) if b.text() == '重置')
            reset.click()
            self.assertEqual(table.rowCount(), 2)
            self.assertEqual(shop_search.text(), '')
            self.assertEqual(state.currentIndex(), 0)
            table.selectRow(0)
            table.setFocus()
            QTest.keyClick(table, Qt.Key.Key_Return)
            return dialog.result()

        with patch.object(QDialog, 'exec', choose):
            KnowledgeUI._open_product_catalog(host)
        host.shop_combo.setCurrentIndex.assert_called_once_with(1)
        self.assertEqual(opened_details, [(2, 'pinduoduo')])
        app.processEvents()
