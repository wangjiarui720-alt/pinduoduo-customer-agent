"""Responsive product rows with isolated shops, clipboard and images."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt, QPoint, QRect, QItemSelectionModel
from PyQt6.QtGui import QColor, QIcon, QPixmap, QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QVBoxLayout, QWidget
from qfluentwidgets import PushButton

from ui.Knowledge_ui import KnowledgeUI, ProductElidedLabel
from tests.test_knowledge_product_pagination import product


def tooltip_text(widget):
    document = QTextDocument()
    document.setHtml(widget.toolTip())
    return document.toPlainText()


class ProductCompactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.products = {1: [product(i) for i in range(1, 53)], 2: [product(1, 2)]}
        self.products[1][0].goods_id = 123456789123456789
        self.products[1][0].goods_name = '非常长的示例商品名称需要在窄屏省略但可以查看完整信息'
        self.service = Mock()
        self.service.get_all_shops.return_value = [Row(id=1, shop_name='店铺 A', channel_id=1, shop_id='a'),
                                                   Row(id=2, shop_name='店铺 B', channel_id=1, shop_id='b')]
        self.service.list_base_rules.return_value = []
        self.service.list_products_by_shop.side_effect = lambda shop: list(self.products[shop])
        self.service.get_product_by_goods_id.side_effect = lambda shop, goods: next(
            (p for p in self.products[shop] if p.goods_id == goods), None)
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
             patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._shop_name_platform_map = Mock(return_value={1: ('店铺 A', 'pinduoduo'), 2: ('店铺 B', 'pinduoduo')})
        self.page._show_message = Mock()
        self.host = QWidget()
        layout = QVBoxLayout(self.host)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.page)
        self.host.setFixedSize(320, 700)
        self.host.show()
        self.app.processEvents()
        self.page._refresh_product_table()

    def tearDown(self):
        self.page._product_search_timer.stop()
        self.host.close()
        self.page.deleteLater()
        self.host.deleteLater()
        self.app.processEvents()

    def button(self, cell, text):
        return next(x for x in cell.findChildren(PushButton) if x.text() == text)

    def test_compact_320_400_and_wide_geometry_and_access(self):
        page = self.page
        for width in (320, 400, 650, 849):
            self.host.setFixedWidth(width)
            self.app.processEvents()
            table = page.product_table
            cell = table.cellWidget(0, 1)
            self.assertTrue(cell.isVisible())
            self.assertEqual(table.horizontalScrollBar().maximum(), 0)
            self.assertEqual(cell.geometry(), table.visualItemRect(table.item(0, 1)))
            for name in ('compact-product-image', 'compact-product-name', 'compact-product-id',
                         'compact-product-status'):
                child = cell.findChild(QLabel, name)
                self.assertTrue(child.isVisible(), name)
                self.assertTrue(cell.rect().contains(QRect(child.mapTo(cell, QPoint()), child.size())), name)
            for text in ('复制商品', '学习', '新增商品策略', '查看学习信息', '删除'):
                button = self.button(cell, text)
                self.assertTrue(button.isVisible())
                self.assertTrue(cell.rect().contains(QRect(button.mapTo(cell, QPoint()), button.size())), text)
            self.assertEqual(tooltip_text(cell.findChild(QLabel, 'compact-product-id')), '123456789123456789')
            self.assertEqual(tooltip_text(cell.findChild(QLabel, 'compact-product-name')).splitlines(),
                             [self.products[1][0].goods_name, '平台：拼多多', '店铺：店铺 A'])
            self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 1001)
        self.host.setFixedWidth(850)
        self.app.processEvents()
        self.assertFalse(page.product_table._compact_products)
        cell = page.product_table.cellWidget(0, 1)
        self.assertTrue(cell._compact_content.isVisible())
        self.assertTrue(page.product_table.isColumnHidden(0))
        self.assertTrue(cell.findChild(QLabel, 'compact-product-id').isVisible())
        self.assertFalse(cell._compact_status.isVisible())
        self.assertTrue(self.button(cell, '复制商品').isVisible())
        self.assertTrue(all(not action.isVisible() for action in cell._compact_actions))
        self.assertTrue(page.product_table.cellWidget(0, 5).isVisible())
        self.assertEqual(page.product_table.item(0, 0).text(), '123456789123456789')

    def test_product_actions_share_a_row_when_space_allows_and_wrap_without_overlap(self):
        page = self.page
        controls = (page.sync_btn, page.product_entry_btn, page.clear_btn,
                    page.task_progress_btn, page.product_catalog_btn)
        for width, one_row in ((560, True), (320, False), (560, True)):
            with self.subTest(width=width):
                self.host.setFixedWidth(width)
                self.app.processEvents()
                bounds = [QRect(button.mapTo(page, QPoint()), button.size()) for button in controls]
                for button, rect in zip(controls, bounds):
                    self.assertTrue(button.isVisible())
                    self.assertTrue(page.rect().contains(rect), button.text())
                for index, rect in enumerate(bounds):
                    self.assertFalse(any(rect.intersects(other) for other in bounds[index + 1:]))
                self.assertEqual(len({rect.y() for rect in bounds}) == 1, one_row)

    def test_compact_keyboard_copy_and_old_rows_reject_actions(self):
        page = self.page
        cell = page.product_table.cellWidget(0, 1)
        old_copy = self.button(cell, '复制商品')
        clipboard = Mock()
        clipboard.text.return_value = '123456789123456789'
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=clipboard):
            QTest.keyClick(old_copy, Qt.Key.Key_Space)
            clipboard.setText.assert_called_once_with('123456789123456789')
            page.product_next_page_button.click()
            old_copy.click()
            self.assertEqual(clipboard.setText.call_count, 1)
            page.shop_combo.setCurrentIndex(1)
            old_copy.click()
            self.assertEqual(clipboard.setText.call_count, 1)

    def test_compact_learning_uses_existing_scoped_action_and_tracks_busy_state(self):
        page = self.page
        cell = page.product_table.cellWidget(0, 1)
        learn = self.button(cell, '学习')
        product = self.products[1][0]
        with patch.object(page, '_product_page_action') as dispatch:
            learn.click()
            dispatch.assert_called_once_with('learn', page.current_shop_id,
                                             product.goods_id, product.id,
                                             page._thumbnail_generation)
        page._learning_product_keys.add((product.shop_id, product.goods_id))
        page._render_product_table()
        self.app.processEvents()
        busy = self.button(page.product_table.cellWidget(0, 1), '学习中')
        self.assertFalse(busy.isEnabled())
        status = page.product_table.cellWidget(0, 1).findChild(QLabel, 'compact-product-status')
        self.assertEqual(status.text(), busy.text())

    def test_compact_strategy_is_keyboard_accessible_and_keeps_product_scope(self):
        page = self.page
        product = self.products[1][0]
        cell = page.product_table.cellWidget(0, 1)
        strategy = self.button(cell, '新增商品策略')
        strategy.setFocus()
        self.assertTrue(strategy.hasFocus())
        with patch.object(page, '_product_page_action') as dispatch:
            QTest.keyClick(strategy, Qt.Key.Key_Space)
        dispatch.assert_called_once_with('strategy', page.current_shop_id, product.goods_id,
                                         product.id, page._thumbnail_generation)

    def test_compact_old_learning_button_does_not_target_a_new_page(self):
        page = self.page
        learn = self.button(page.product_table.cellWidget(0, 1), '学习')
        with patch.object(page, '_learn_product_identity') as start:
            page.product_next_page_button.click()
            learn.click()
            start.assert_not_called()

    def test_learning_rejects_rebound_shop_before_starting(self):
        page = self.page
        learn = self.button(page.product_table.cellWidget(0, 1), '学习')
        with patch.object(page, '_verified_shop_identity', return_value=('different-platform', 'other-shop')), \
             patch.object(page, '_learn_product_identity') as start:
            learn.click()
            start.assert_not_called()
        self.assertTrue(page._show_message.called)

    def test_learning_accepts_current_verified_product(self):
        page = self.page
        product = self.products[1][0]
        learn = self.button(page.product_table.cellWidget(0, 1), '学习')
        with patch.object(page, '_learn_product_identity') as start:
            learn.click()
            start.assert_called_once_with(page.current_shop_id, product.goods_id,
                                          product.id, page._thumbnail_generation)

    def test_wide_learning_also_rejects_rebound_shop(self):
        page = self.page
        self.host.setFixedWidth(1100)
        self.app.processEvents()
        learn = self.button(page.product_table.cellWidget(0, 5), '学习')
        with patch.object(page, '_verified_shop_identity', return_value=('different-platform', 'other-shop')), \
             patch.object(page, '_learn_product_identity') as start:
            learn.click()
            start.assert_not_called()

    def test_learning_rejects_shop_switch_during_product_check(self):
        page = self.page
        learn = self.button(page.product_table.cellWidget(0, 1), '学习')
        product = self.products[1][0]
        def changed(*_args):
            page._shop_view_epoch += 1
            return product
        with patch.object(page, '_product_for_identity', side_effect=changed), \
             patch.object(page, '_learn_product_identity') as start:
            learn.click()
            start.assert_not_called()

    def test_unknown_learning_status_is_visible_in_compact_row(self):
        self.products[1][0].learn_status = 'future-unknown'
        self.page._refresh_product_table()
        self.app.processEvents()
        cell = self.page.product_table.cellWidget(0, 1)
        badge = cell.findChild(QLabel, 'compact-product-status')
        self.assertEqual(badge.text(), '状态待核验')
        self.assertIn('无法识别', badge.toolTip())
        self.assertTrue(cell.rect().contains(badge.geometry()))

    def test_same_product_number_in_other_shop_is_not_marked_busy(self):
        page = self.page
        self.products[2][0].goods_id = self.products[1][1].goods_id
        page._learning_product_keys.add((1, self.products[1][1].goods_id))
        page.shop_combo.setCurrentIndex(1)
        self.app.processEvents()
        for width in (320, 1100):
            self.host.setFixedWidth(width)
            self.app.processEvents()
            cell = page.product_table.cellWidget(0, 1 if width == 320 else 5)
            button = self.button(cell, '学习')
            self.assertTrue(button.isEnabled())

    def test_wide_product_information_mouse_selection_and_bound_copy(self):
        page = self.page
        self.host.setFixedWidth(1100)
        self.app.processEvents()
        table = page.product_table
        self.assertTrue(table.isColumnHidden(0))
        self.assertEqual(table.horizontalHeaderItem(1).text(), '产品信息')
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), 1001)
        cell = table.cellWidget(0, 1)
        name = cell.findChild(QLabel, 'compact-product-name')
        image = cell.findChild(QLabel, 'compact-product-image')
        identifier = cell.findChild(QLabel, 'compact-product-id')
        self.assertTrue(all(child.isVisible() for child in (name, image, identifier)))
        self.assertEqual(identifier.accessibleName(), '123456789123456789')
        self.assertEqual(tooltip_text(identifier), '123456789123456789')
        self.assertEqual(table.item(0, 4).text(), '已学习')
        self.assertEqual(table.item(0, 2).text(), self.products[1][0].price)
        short_cell = table.cellWidget(1, 1)
        short_id = short_cell.findChild(QLabel, 'compact-product-id')
        short_copy = self.button(short_cell, '复制商品')
        right = short_id.mapTo(short_cell, short_id.rect().topRight()).x()
        left = short_copy.mapTo(short_cell, short_copy.rect().topLeft()).x()
        self.assertGreaterEqual(left - right, 0)
        self.assertLessEqual(left - right, 8)
        table.selectRow(1)
        QTest.mouseClick(name, Qt.MouseButton.LeftButton)
        self.assertEqual(table.currentRow(), 0)
        QTest.mouseDClick(image, Qt.MouseButton.LeftButton)
        self.assertEqual(table.currentRow(), 0)
        copy = self.button(cell, '复制商品')
        clipboard = Mock()
        clipboard.text.return_value = '123456789123456789'
        with patch('ui.Knowledge_ui.QApplication.clipboard', return_value=clipboard):
            copy.click()
            clipboard.setText.assert_called_once_with('123456789123456789')
            page.product_next_page_button.click()
            copy.click()
            self.assertEqual(clipboard.setText.call_count, 1)

    def test_product_markup_is_literal_and_actions_remain_bound(self):
        self.page._shop_name_platform_map.return_value = {}
        names = ('同前缀<b>样式</b>&amp;<img src="https://invalid.example/1">甲',
                 '同前缀<b>样式</b>&amp;<img src="https://invalid.example/2">乙')
        self.products[1][0].goods_name, self.products[1][1].goods_name = names
        self.products[1][0].goods_id = '<b>123</b>  &amp;'
        self.page._refresh_product_table()
        self.app.processEvents()
        table = self.page.product_table
        doc = QTextDocument()
        doc.setHtml(table.item(0, 1).toolTip())
        self.assertIn('商品 ID：<b>123</b>  &amp;', doc.toPlainText())
        self.assertEqual(table.cellWidget(0, 0).findChild(QLabel, 'product-id-label').textFormat(),
                         Qt.TextFormat.PlainText)
        for row, name in enumerate(names):
            cell = table.cellWidget(row, 1)
            label = cell.findChild(QLabel, 'compact-product-name')
            self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)
            self.assertEqual(label.accessibleName(), name)
            self.assertEqual(tooltip_text(label).splitlines(), [name, '平台：待核验', '店铺：待核验'])
            for action in ('查看学习信息', '删除'):
                button = self.button(cell, action)
                self.assertEqual(tooltip_text(button), button.accessibleName())
                self.assertIn(name, button.accessibleName())
        identifier = ProductElidedLabel('<b>123</b>  &amp;\n456')
        self.addCleanup(identifier.deleteLater)
        self.assertEqual(identifier.textFormat(), Qt.TextFormat.PlainText)
        self.assertEqual(tooltip_text(identifier), '<b>123</b>  &amp;\n456')
        with patch.object(self.page, '_view_product_identity') as view, \
             patch.object(self.page, '_delete_product_identity') as delete:
            cell = table.cellWidget(1, 1)
            self.button(cell, '查看学习信息').click()
            self.button(cell, '删除').click()
            view.assert_called_once_with(1, self.products[1][1].goods_id, self.products[1][1].id)
            delete.assert_called_once_with(1, self.products[1][1].goods_id, self.products[1][1].id)

    def test_wide_hidden_id_is_not_left_as_current_column(self):
        table = self.page.product_table
        self.host.setFixedWidth(1100)
        self.app.processEvents()
        table.selectionModel().setCurrentIndex(table.model().index(3, 0),
                                               QItemSelectionModel.SelectionFlag.NoUpdate)
        self.page._arrange_product_table()
        self.assertEqual((table.currentRow(), table.currentColumn()), (3, 1))
        QTest.keyClick(table, Qt.Key.Key_Down)
        self.assertEqual(table.currentRow(), 4)

    def test_width_transition_preserves_selection_and_keyboard_navigation(self):
        page = self.page
        table = page.product_table
        self.host.setFixedWidth(900)
        self.app.processEvents()
        table.selectRow(2)
        table.selectionModel().setCurrentIndex(table.model().index(2, 4),
                                               QItemSelectionModel.SelectionFlag.NoUpdate)
        reads = self.service.list_products_by_shop.call_count
        page._product_search_timer.start(300)
        self.host.setFixedWidth(320)
        self.app.processEvents()
        self.assertEqual((table.currentRow(), table.currentColumn()), (2, 1))
        self.assertTrue(table.item(2, 0).isSelected())
        self.assertTrue(table.item(2, 4).isSelected())
        self.assertTrue(page._product_search_timer.isActive())
        self.assertEqual(self.service.list_products_by_shop.call_count, reads)
        QTest.keyClick(table, Qt.Key.Key_Down)
        self.assertEqual(table.currentRow(), 3)
        self.host.setFixedWidth(900)
        self.app.processEvents()
        QTest.keyClick(table, Qt.Key.Key_Up)
        self.assertEqual(table.currentRow(), 2)
        self.assertEqual(self.service.list_products_by_shop.call_count, reads)

    def test_thumbnail_updates_only_bound_row_and_survives_width_changes(self):
        page = self.page
        identity = page._thumbnail_rows[0]
        page._thumbnail_requested.add(identity)
        pixmap = QPixmap(38, 38)
        pixmap.fill(QColor('red'))
        page._apply_product_thumbnail(0, identity, QIcon(pixmap))
        image = page.product_table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image')
        self.assertEqual(image.pixmap().toImage().pixelColor(10, 10).name(), '#ff0000')
        self.host.setFixedWidth(900)
        self.app.processEvents()
        self.host.setFixedWidth(320)
        self.app.processEvents()
        self.assertEqual(image.pixmap().toImage().pixelColor(10, 10).name(), '#ff0000')
        page.product_next_page_button.click()
        new_image = page.product_table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image')
        before = new_image.pixmap().cacheKey()
        page._thumbnail_requested.add(identity)
        page._apply_product_thumbnail(0, identity, QIcon(pixmap))
        self.assertEqual(new_image.pixmap().cacheKey(), before)

    def test_width_transition_preserves_scroll_anchor_and_selected_row(self):
        page = self.page
        table = page.product_table
        self.host.setFixedWidth(900)
        self.app.processEvents()
        table.selectRow(0)
        table.verticalScrollBar().setValue(table.verticalScrollBar().maximum() // 2)
        self.app.processEvents()
        first = table.rowAt(0)
        offset = -table.rowViewportPosition(first)
        self.assertGreater(first, 0)
        reads = self.service.list_products_by_shop.call_count
        self.host.setFixedWidth(320)
        self.app.processEvents()
        self.assertEqual(table.rowAt(0), first)
        self.assertEqual(-table.rowViewportPosition(first), offset)
        self.assertEqual(table.currentRow(), 0)
        self.assertTrue(table.item(0, 0).isSelected())
        self.host.setFixedWidth(900)
        self.app.processEvents()
        self.assertEqual(table.rowAt(0), first)
        self.assertEqual(-table.rowViewportPosition(first), offset)
        self.assertEqual(self.service.list_products_by_shop.call_count, reads)

    def test_image_accessibility_reports_missing_and_failed_images(self):
        page = self.page
        image = page.product_table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image')
        self.assertIn('不可用', image.accessibleName())
        identity = list(page._thumbnail_rows[0])
        identity[4] = 'https://img.pddpic.com/test.png'
        identity = tuple(identity)
        page._thumbnail_rows[0] = identity
        page._thumbnail_requested.add(identity)
        page._product_thumbnail_loaded(identity[4], b'not an image')
        self.assertEqual(image.accessibleName(), '商品图片暂不可用')
        self.assertEqual(image.toolTip(), '商品图片暂不可用')



    def test_wide_thumbnail_scales_and_switches_without_stale_identity(self):
        page = self.page
        table = page.product_table
        row = 0
        identity = page._thumbnail_rows[row]
        page._thumbnail_requested.add(identity)
        source = QPixmap(76, 40); source.fill(QColor('red'))
        page._apply_product_thumbnail(row, identity, QIcon(source))
        image = table.cellWidget(row, 1).findChild(QLabel, 'compact-product-image')
        self.assertEqual((image.width(), image.height()), (38, 38))
        reads = self.service.list_products_by_shop.call_count
        self.host.setFixedWidth(1100); self.app.processEvents()
        self.assertEqual((image.width(), image.height()), (52, 52))
        cache_key = image.pixmap().cacheKey()
        page._arrange_product_table()
        self.assertEqual(image.pixmap().cacheKey(), cache_key)
        self.assertEqual(image.pixmap().toImage().pixelColor(10, 10).name(), '#ff0000')
        self.assertLessEqual(image.pixmap().height(), image.pixmap().width())
        self.assertEqual(table.item(row, 0).data(Qt.ItemDataRole.UserRole), identity[2])
        self.assertEqual(page._thumbnail_rows[row], identity)
        self.assertEqual(self.service.list_products_by_shop.call_count, reads)
        self.host.setFixedWidth(320); self.app.processEvents()
        self.assertEqual((image.width(), image.height()), (38, 38))
        self.assertEqual(image.pixmap().toImage().pixelColor(10, 10).name(), '#ff0000')
        page.product_next_page_button.click()
        new_image = table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image')
        before = new_image.pixmap().cacheKey()
        page._thumbnail_requested.add(identity)
        page._apply_product_thumbnail(0, identity, QIcon(source))
        self.assertEqual(new_image.pixmap().cacheKey(), before)

    def test_resize_reentry_switches_shop_without_touching_old_item(self):
        page = self.page
        table = page.product_table
        old_image = table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image')
        original_resize = old_image.setFixedSize
        calls = []

        def resize_then_switch(*args):
            original_resize(*args)
            if not calls:
                calls.append(True)
                page.shop_combo.setCurrentIndex(1)

        with patch.object(old_image, 'setFixedSize', side_effect=resize_then_switch), \
             patch.object(page, 'width', return_value=1000):
            page._arrange_product_table()
        self.assertEqual(calls, [True])
        self.assertEqual(page.current_shop_id, 2)
        self.assertEqual(page._thumbnail_rows[0][0], 2)
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), self.products[2][0].id)
        self.assertEqual(table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image').width(), 52)

    def test_thumbnail_item_changed_reentry_cannot_write_new_shop_row(self):
        page = self.page
        table = page.product_table
        identity = page._thumbnail_rows[0]
        page._thumbnail_requested.add(identity)
        old_name = table.item(0, 1)
        calls = []

        def switch_after_icon(item):
            if item is old_name and not calls:
                calls.append(True)
                page.shop_combo.setCurrentIndex(1)

        table.itemChanged.connect(switch_after_icon)
        try:
            source = QPixmap(38, 38)
            source.fill(QColor('red'))
            page._apply_product_thumbnail(0, identity, QIcon(source))
        finally:
            table.itemChanged.disconnect(switch_after_icon)
        self.assertEqual(calls, [True])
        self.assertEqual(page.current_shop_id, 2)
        self.assertEqual(page._thumbnail_rows[0][0], 2)
        self.assertEqual(table.item(0, 0).data(Qt.ItemDataRole.UserRole), self.products[2][0].id)
        image = table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image')
        self.assertNotEqual(image.pixmap().toImage().pixelColor(10, 10).name(), '#ff0000')

    def test_resize_reentry_keeps_new_selection_and_scroll(self):
        page = self.page
        table = page.product_table
        image = table.cellWidget(0, 1).findChild(QLabel, 'compact-product-image')
        original_resize = image.setFixedSize
        positions = []

        def resize_then_select(*args):
            original_resize(*args)
            if not positions:
                table.selectRow(10)
                table.verticalScrollBar().setValue(table.verticalScrollBar().maximum())
                positions.append(table.verticalScrollBar().value())

        with patch.object(image, 'setFixedSize', side_effect=resize_then_select), \
             patch.object(page, 'width', return_value=1000):
            page._arrange_product_table()
        self.assertTrue(positions)
        self.assertEqual(table.currentRow(), 10)
        self.assertEqual(table.verticalScrollBar().value(), positions[0])

if __name__ == '__main__':
    unittest.main()
