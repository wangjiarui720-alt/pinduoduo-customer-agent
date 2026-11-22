import os
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QLineEdit, QPushButton, QSpinBox, QTableWidget, QWidget
from qfluentwidgets import ComboBox
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from database.models import Channel, ProductKnowledge, Shop
from ui.Knowledge_ui import KnowledgeUI, ProductDetailDialog

_app = None


class ProductCatalogTests(unittest.TestCase):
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
            dialog.resize(560, 420)
            dialog.show()
            app.processEvents()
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
            self.assertEqual(table.rowCount(), 0)
            self.assertFalse(retry.isHidden())
            retry.click()
            self.assertTrue(retry.isHidden())
            sessions.side_effect = lambda: Session(engine)
            self.assertEqual(table.rowCount(), 50)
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
