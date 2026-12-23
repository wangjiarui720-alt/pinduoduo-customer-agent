"""Knowledge tab overflow uses simulated data, never a live shop."""
import os
import unittest
from types import SimpleNamespace as Row
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtGui import QFontDatabase
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from ui.Knowledge_ui import KnowledgeUI


class KnowledgeTabScrollTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')

    def setUp(self):
        self.service = Mock()
        self.service.get_all_shops.return_value = [
            Row(id=1, shop_name='模拟店', channel_id=1, shop_id='shop-a'),
            Row(id=2, shop_name='另一模拟店', channel_id=1, shop_id='shop-b'),
        ]
        self.service.get_all_tags.return_value = []
        self.service.list_products_by_shop.return_value = []
        self.service.get_products_by_shop.return_value = []
        self.service.list_customer_service_with_disabled.return_value = []
        self.service.list_base_rules.return_value = []
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), \
                patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page._load_shops = Mock()
        self.page.show()
        self.page.activateWindow()
        QTest.qWait(30)

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def set_width(self, width):
        # Product filters reflow on resize; a first request may use the old
        # wider layout minimum before the layout settles.
        for _ in range(3):
            self.page.resize(width, 650)
            QTest.qWait(40)
            if self.page.width() == width:
                break
        self.assertEqual(self.page.width(), width)

    def assert_visible(self, button):
        area = self.page.pivot_scroll
        left = button.mapTo(area.viewport(), button.rect().topLeft()).x()
        self.assertGreaterEqual(left, 0)
        self.assertLessEqual(left + button.width(), area.viewport().width())

    def test_width_and_selected_tab_remain_visible(self):
        page = self.page
        self.assertEqual(tuple(page.pivot.items), ('product', 'cs_knowledge', 'scene_knowledge', 'base_rules'))
        page.pivot.setCurrentItem('base_rules')
        for width in (680, 480, 400, 680, 400):
            with self.subTest(width=width):
                self.set_width(width)
                self.assertLessEqual(page.pivot_scroll.width(), width - 32)
                self.assertEqual(page.pivot.currentRouteKey(), 'base_rules')
                self.assert_visible(page.pivot.items['base_rules'])

    def test_keyboard_navigation_scrolls_and_activates_original_page(self):
        page = self.page
        for item in page.pivot.items.values():
            item.setStyleSheet(item.styleSheet() + '\nQPushButton { font-size: 22px; }')
        page.pivot.layout().invalidate()
        page.pivot.updateGeometry()
        self.set_width(400)
        self.assertGreater(page.pivot_scroll.horizontalScrollBar().maximum(), 0)
        self.assertTrue(page.pivot_scroll.horizontalScrollBar().isVisible())
        page.pivot.items['product'].setFocus(Qt.FocusReason.TabFocusReason)
        for key in ('cs_knowledge', 'scene_knowledge', 'base_rules'):
            QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
            QTest.qWait(10)
            self.assertIs(self.app.focusWidget(), page.pivot.items[key])
            self.assert_visible(page.pivot.items[key])
        QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Space)
        QTest.qWait(20)
        self.assertEqual(page.pivot.currentRouteKey(), 'base_rules')
        self.assertIs(page.stacked_widget.currentWidget(), page.base_rules_tab)
        self.assertEqual(self.service.list_base_rules.call_count, 1)

    def test_large_chinese_labels_keep_state_and_scroll(self):
        page = self.page
        for item in page.pivot.items.values():
            item.setStyleSheet(item.styleSheet() + '\nQPushButton { font-size: 22px; }')
        page.pivot.layout().invalidate()
        page.pivot.updateGeometry()
        page.cs_search_edit.setText('保留的搜索')
        page._cs_search_timer.stop()
        for width in (480, 400, 680):
            self.set_width(width)
            for key in page.pivot.items:
                page.pivot.setCurrentItem(key)
                QTest.qWait(10)
                self.assert_visible(page.pivot.items[key])
            self.assertEqual(page.cs_search_edit.text(), '保留的搜索')
            self.assertEqual(page.current_shop_id, 1)
            self.assertGreaterEqual(page.pivot_scroll.viewport().height(), page.pivot.minimumSizeHint().height())

    def test_each_route_keeps_its_page_after_resize(self):
        page = self.page
        page.cs_search_edit.setText('保留的搜索')
        page._cs_search_timer.stop()
        for key, expected in [('product', page.product_tab), ('cs_knowledge', page.cs_tab),
                              ('scene_knowledge', page.scene_tab), ('base_rules', page.base_rules_tab)]:
            page.pivot.items[key].click()
            QTest.qWait(10)
            self.assertIs(page.stacked_widget.currentWidget(), expected)
            self.set_width(400)
            self.set_width(680)
            self.assertEqual(page.pivot.currentRouteKey(), key)
            self.assertIs(page.stacked_widget.currentWidget(), expected)
            self.assertEqual(page.cs_search_edit.text(), '保留的搜索')
            self.assertEqual(page.current_shop_id, 1)

    def test_content_import_shop_selection_does_not_change_knowledge_shop(self):
        page = self.page
        page.content_import_button.click()
        tab = page.content_import_tab
        self.assertIs(page.stacked_widget.currentWidget(), tab)
        self.assertEqual(page.content_import_button.text(), '返回案例库')
        self.assertEqual(page.pivot.currentRouteKey(), 'cs_knowledge')
        self.assertFalse(page.shop_combo.isVisible())
        self.assertTrue(tab.shop_combo.isVisible())
        self.set_width(400)
        self.assertIs(page.stacked_widget.currentWidget(), tab)
        tab.shop_combo.setCurrentIndex(tab.shop_combo.findData(2))
        page.content_import_button.click()
        self.assertIs(page.stacked_widget.currentWidget(), page.cs_tab)
        self.assertTrue(page.shop_combo.isVisible())
        self.assertEqual(page.current_shop_id, 1)
        page.content_import_button.click()
        self.assertEqual(tab.current_shop_db_id(), 2)


if __name__ == '__main__':
    unittest.main()
