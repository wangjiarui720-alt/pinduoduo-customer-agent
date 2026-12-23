"""Product-list pagination with mock data; never accesses live stores or a database."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6.QtCore import QRect, Qt
from PyQt6.QtGui import QColor, QIcon, QPixmap
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QLabel, QMessageBox, QVBoxLayout, QWidget
from qfluentwidgets import PushButton

from ui.Knowledge_ui import KnowledgeUI


def product(number, shop=1):
    return Row(id=shop * 1000 + number, shop_id=shop, goods_id=number,
               goods_name=f'同名商品 {number:03d}', extracted_content='有内容' if number % 2 else '',
               learn_status='learned' if number % 2 else 'pending',
               price='¥29', price_min=None, price_max=None, sold_quantity=None,
               specifications=None, created_at=None, updated_at=None, last_extracted_at=None, thumb_url=None)


class ProductPaginationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [
            Row(id=1, shop_name='店铺 A', channel_id=1, shop_id='shop-a'),
            Row(id=2, shop_name='店铺 B', channel_id=1, shop_id='shop-b')]
        self.service.list_base_rules.return_value = []
        self.products = {1: [product(i) for i in range(1, 124)],
                         2: [product(i, 2) for i in range(1, 53)]}
        self.service.list_products_by_shop.side_effect = lambda shop: list(self.products[shop])
        self.service.get_product_by_goods_id.side_effect = lambda shop, goods: next(
            (p for p in self.products[shop] if p.goods_id == goods), None)
        def delete(record_id):
            self.products[1] = [p for p in self.products[1] if p.id != record_id]
            return True
        self.service.delete_product.side_effect = delete
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._show_message = Mock()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_pages_use_cached_filtered_total_and_preserve_record_identity(self):
        p = self.page
        reads = self.service.list_products_by_shop.call_count
        self.assertEqual(p.product_table.rowCount(), 50)
        self.assertEqual(p.product_page_label.text(), '第 1 / 3 页 · 共 123 条')
        self.assertIn('已是第一页', p.product_previous_page_button.accessibleDescription())
        self.assertEqual(p.product_hint_label.text(), '匹配 123 / 123 条')
        self.assertIn('缓存', p.product_page_label.toolTip())
        p.product_next_page_button.click()
        self.assertEqual(p.product_table.item(0, 0).text(), '51')
        self.assertEqual(p.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 1051)
        p.product_next_page_button.click()
        self.assertEqual(p.product_table.rowCount(), 23)
        self.assertEqual(p.product_page_label.text(), '第 3 / 3 页 · 共 123 条')
        self.assertIn('已是最后一页', p.product_next_page_button.accessibleDescription())
        self.assertFalse(p.product_next_page_button.isEnabled())
        p.product_previous_page_button.click()
        self.assertEqual(p.product_table.item(0, 0).text(), '51')
        self.assertEqual(self.service.list_products_by_shop.call_count, reads)

    def test_filter_searches_whole_cache_and_shop_changes_reset_page(self):
        p = self.page
        p.product_next_page_button.click()
        p.product_name_search.setText('123')
        self.assertIn('搜索结果更新中', p.product_next_page_button.accessibleDescription())
        self.assertFalse(p.product_next_page_button.isEnabled())
        self.assertEqual(p._product_search_timer.interval(), 300)
        signal = QSignalSpy(p._product_search_timer.timeout)
        self.assertTrue(signal.wait(1500))
        self.assertEqual(p.product_table.rowCount(), 1)
        self.assertEqual(p.product_table.item(0, 0).text(), '123')
        self.assertEqual(p.product_page_label.text(), '第 1 / 1 页 · 共 1 条')
        p.product_name_search.setText('no-matching-product')
        self.assertFalse(p.product_next_page_button.isEnabled())
        self.assertTrue(QSignalSpy(p._product_search_timer.timeout).wait(1500))
        self.assertEqual(p.product_table.rowCount(), 0)
        self.assertEqual(p.product_page_label.text(), '没有匹配商品')
        self.assertIn('筛选无匹配', p.product_table.empty_hint.text())
        p.product_name_search.clear()
        p._product_search_timer.stop()
        p._render_product_table()
        p.product_content_filter.setCurrentIndex(1)
        self.assertEqual(p.product_page_label.text(), '第 1 / 2 页 · 共 62 条')
        p.product_next_page_button.click()
        p.shop_combo.setCurrentIndex(1)
        self.assertEqual(p.product_page_label.text(), '第 1 / 1 页 · 共 26 条')
        self.assertEqual(p.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 2001)

    def test_wide_shop_columns_follow_current_shop_and_unknown_mapping(self):
        p = self.page
        with patch.object(p, '_shop_name_platform_map', return_value={
                1: ('店铺 A', 'douyin'), 2: ('店铺 B', 'pinduoduo')}) as lookup:
            p.resize(1200, 700)
            p._refresh_product_table()
            self.assertEqual(p.product_table.item(0, 6).text(), '抖音飞鸽')
            self.assertEqual(p.product_table.item(0, 7).text(), '店铺 A')
            self.assertFalse(p.product_table.isColumnHidden(6))
            p.shop_combo.setCurrentIndex(1)
            self.assertEqual(p.product_table.item(0, 6).text(), '拼多多')
            self.assertEqual(p.product_table.item(0, 7).text(), '店铺 B')
            lookup.return_value = {}
            p._refresh_product_table()
            self.assertEqual(p.product_table.item(0, 6).text(), '待核验')
            self.assertEqual(p.product_table.item(0, 7).text(), '待核验')
            p.resize(900, 700)
            p._arrange_product_table()
            self.assertTrue(p.product_table.isColumnHidden(6))
            self.assertTrue(p.product_table.isColumnHidden(7))
            name = p.product_table.cellWidget(0, 1).findChild(QLabel, 'compact-product-name')
            self.assertIn('店铺：待核验', name.accessibleDescription())
            self.assertNotIn('店铺 B', name.toolTip())
            lookup.return_value = {2: ('店铺 B', 'pinduoduo')}
            p._refresh_product_table()
            name = p.product_table.cellWidget(0, 1).findChild(QLabel, 'compact-product-name')
            self.assertIn('平台：拼多多', name.toolTip())
            self.assertIn('店铺：店铺 B', name.accessibleDescription())

    def test_shop_change_during_mapping_does_not_apply_old_columns(self):
        p = self.page
        calls = []
        def lookup(*, shop_id, identity):
            self.assertEqual(identity, (1, {1: 'shop-a', 2: 'shop-b'}[shop_id]))
            if not calls:
                calls.append(True)
                p.shop_combo.setCurrentIndex(1)
            return {1: ('店铺 A', 'douyin'), 2: ('店铺 B', 'pinduoduo')}
        with patch.object(p, '_shop_name_platform_map', side_effect=lookup):
            p.resize(1200, 700)
            p._refresh_product_table()
        self.assertEqual(p.current_shop_id, 2)
        self.assertEqual(p.product_table.item(0, 6).text(), '拼多多')
        self.assertEqual(p.product_table.item(0, 7).text(), '店铺 B')
        self.assertEqual(p.product_table.item(0, 0).data(Qt.ItemDataRole.UserRole), 2001)

    def test_metadata_query_matches_platform_and_official_identity(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from database.models import Channel, Shop

        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        Channel.__table__.create(engine)
        Shop.__table__.create(engine)
        with Session(engine) as session:
            session.add_all([Channel(id=1, channel_name='douyin'),
                             Channel(id=2, channel_name='pinduoduo')])
            session.add(Shop(id=12, channel_id=1, shop_id='old', shop_name='店铺 A'))
            session.commit()
        self.service.get_session.side_effect = lambda: Session(engine)
        lookup = self.page._shop_name_platform_map
        self.assertEqual(lookup(shop_id=12, identity=(1, 'old')), {12: ('店铺 A', 'douyin')})
        self.assertEqual(lookup(shop_id=12, identity=(2, 'old')), {})
        with Session(engine) as session:
            session.get(Shop, 12).shop_id = 'new'
            session.commit()
        self.assertEqual(lookup(shop_id=12, identity=(1, 'old')), {})
        self.assertEqual(lookup(shop_id=12, identity=(1, 'new')), lookup())

    def test_page_change_does_not_reset_new_shop_scroll_after_selection_callback(self):
        p = self.page
        p.resize(700, 380)
        p.show()
        self.app.processEvents()
        p.product_table.selectRow(0)
        observed = []
        def switch_shop(*_args):
            if observed:
                return
            observed.append(None)
            p.shop_combo.setCurrentIndex(1)
            self.app.processEvents()
            bar = p.product_table.verticalScrollBar()
            bar.setValue(bar.maximum())
            observed[0] = bar.value()
        p.product_table.selectionModel().selectionChanged.connect(switch_shop)
        p.product_next_page_button.click()
        self.assertGreater(observed[0], 0)
        self.assertEqual(p.current_shop_id, 2)
        self.assertEqual(p.product_page_label.text(), '第 1 / 2 页 · 共 52 条')
        self.assertEqual(p.product_table.verticalScrollBar().value(), observed[0])

    def test_last_page_delete_clamps_and_empty_and_error_states_are_honest(self):
        p = self.page
        self.products[1] = self.products[1][:101]
        p._refresh_product_table()
        p.product_next_page_button.click()
        p.product_next_page_button.click()
        self.assertEqual(p.product_page_label.text(), '第 3 / 3 页 · 共 101 条')
        with patch('ui.Knowledge_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            buttons = p.product_table.cellWidget(0, 5).findChildren(PushButton)
            next(b for b in buttons if b.text() == '删除').click()
        self.service.delete_product.assert_called_once_with(1101)
        self.assertEqual(p.product_page_label.text(), '第 2 / 2 页 · 共 100 条')
        self.assertEqual(p.product_table.item(0, 0).text(), '51')
        self.products[1] = []
        p._refresh_product_table()
        self.assertEqual(p.product_page_label.text(), '暂无商品')
        self.assertFalse(p.product_previous_page_button.isEnabled())
        with patch.object(p, '_shop_name_platform_map') as shop_map:
            for mapping, hint, sync_visible in (
                ({1: ('示例店', 'pinduoduo')}, '同步产品知识', True),
                ({1: ('示例店', 'douyin')}, '官方商品 ID', False),
                ({}, '先核对店铺平台', False),
            ):
                shop_map.return_value = mapping
                p._refresh_product_table()
                self.assertIn(hint, p.product_table.empty_hint.text())
                self.assertEqual(not p.sync_btn.isHidden(), sync_visible)
        p._product_scene_read_error('product')
        self.assertEqual(p.product_page_label.text(), '商品数量待核验')
        self.assertFalse(p.product_next_page_button.isEnabled())

    def test_late_thumbnail_and_queued_old_actions_are_rejected(self):
        p = self.page
        old_identity = p._thumbnail_rows[0]
        buttons = p.product_table.cellWidget(0, 5).findChildren(PushButton)
        old_detail = next(b for b in buttons if b.text() == '查看学习信息')
        old_delete = next(b for b in buttons if b.text() == '删除')
        p.product_next_page_button.click()
        before = p.product_table.item(0, 1).icon().cacheKey()
        image = QPixmap(10, 10)
        image.fill(QColor('red'))
        p._thumbnail_requested.add(old_identity)
        p._apply_product_thumbnail(0, old_identity, QIcon(image))
        self.assertEqual(p.product_table.item(0, 1).icon().cacheKey(), before)
        with patch.object(p, '_view_product_identity') as view, patch.object(p, '_delete_product_identity') as delete:
            old_detail.click()
            old_delete.click()
        view.assert_not_called()
        delete.assert_not_called()
        self.assertEqual(p._show_message.call_count, 2)
        self.assertIn('重新选择', p._show_message.call_args.args[1])

    def test_keyboard_and_narrow_window_leave_controls_reachable(self):
        host = QWidget()
        layout = QVBoxLayout(host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.page)
        try:
            host.setFixedSize(320, 700)
            host.show()
            self.app.processEvents()
            for widget in (self.page.product_page_label, self.page.product_previous_page_button,
                           self.page.product_next_page_button):
                self.assertTrue(widget.isVisible())
                rect = QRect(widget.mapTo(host, widget.rect().topLeft()), widget.size())
                self.assertTrue(host.rect().contains(rect), str(rect))
            QTest.keyClick(self.page.product_next_page_button, Qt.Key.Key_Space)
            self.assertEqual(self.page.product_table.item(0, 0).text(), '51')
            QTest.keyClick(self.page.product_previous_page_button, Qt.Key.Key_Space)
            self.assertEqual(self.page.product_table.item(0, 0).text(), '1')
        finally:
            layout.removeWidget(self.page)
            self.page.setParent(None)
            host.close()


if __name__ == '__main__':
    unittest.main()
