"""Narrow knowledge tabs within the actual shell with isolated fake services."""
import os
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QCoreApplication, QEvent, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFrame

from ui.Knowledge_ui import KnowledgeUI
from ui.main_ui import MainWindow
from tests.test_main_navigation import _FAKES, _Reception, _View


class FakeReception(_Reception):
    def mount_shared_shop_sidebar(self, parent):
        sidebar = QFrame(parent)
        sidebar.setFixedWidth(280)
        return sidebar


class FakeHelp(_View):
    return_requested = pyqtSignal()


class KnowledgeTabHostTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.old_font = cls.app.font()
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
        cls.app.setFont(QFont('Microsoft YaHei', 10))

    @classmethod
    def tearDownClass(cls):
        cls.app.setFont(cls.old_font)

    def test_scoped_knowledge_shortcuts_require_identity_and_load_the_intended_tab(self):
        service = Mock()
        rows = [
            SimpleNamespace(id=11, shop_name="同名店铺", channel_id=1, shop_id="same-id"),
            SimpleNamespace(id=12, shop_name="同名店铺", channel_id=2, shop_id="same-id"),
        ]
        service.get_all_shops.return_value = rows
        service.list_base_rules.return_value = []
        service.list_products_by_shop.return_value = []
        service.list_customer_service_with_disabled.return_value = []
        with patch("ui.Knowledge_ui.container.get", return_value=service), patch("ui.Knowledge_ui.ProductSyncService"):
            page = KnowledgeUI()
        try:
            self.assertEqual(page.current_shop_id, 11)
            with (
                patch.object(page, "_shop_name_platform_map", return_value={12: ("同名店铺", "pinduoduo")}),
                patch.object(page, "_refresh_product_table") as products,
                patch.object(page, "_refresh_cs_table") as cases,
            ):
                page.content_import_button.click()
                self.assertIs(page.stacked_widget.currentWidget(), page.content_import_tab)
                self.assertFalse(page.show_source_cases((12, "douyin", "same-id"), request_current=lambda: True))
                self.assertEqual(page.current_shop_id, 11)
                self.assertIs(page.stacked_widget.currentWidget(), page.content_import_tab)
                cases.assert_not_called()
                self.assertTrue(page.show_source_cases((12, "pinduoduo", "same-id"), request_current=lambda: True))
                self.assertEqual(page.current_shop_id, 12)
                self.assertEqual(page.pivot.currentRouteKey(), "cs_knowledge")
                self.assertIs(page.stacked_widget.currentWidget(), page.cs_tab)
                self.assertFalse(page.knowledge_shop_controls.isHidden())
                self.assertEqual(page.content_import_button.text(), "内容导入")
                cases.assert_called_once_with()
                products.assert_not_called()
                rows.append(SimpleNamespace(id=13, shop_name="重复记录", channel_id=2, shop_id="same-id"))
                self.assertFalse(page.show_source_cases((12, "pinduoduo", "same-id"), request_current=lambda: True))
                self.assertFalse(page.show_shop_products((12, "pinduoduo", "same-id"), request_current=lambda: True))
                self.assertEqual(page.current_shop_id, 12)
                cases.assert_called_once_with()
                self.assertFalse(page.show_shop_products((11, "douyin", "same-id"), request_current=lambda: False))
                page._shop_name_platform_map.return_value = {11: ("同名店铺", "douyin")}
                self.assertTrue(page.show_shop_products((11, "douyin", "same-id"), request_current=lambda: True))
                self.assertEqual(page.current_shop_id, 11)
                self.assertEqual(page.pivot.currentRouteKey(), "product")
                self.assertIs(page.stacked_widget.currentWidget(), page.product_tab)
                products.assert_called_once_with()
                cases.assert_called_once_with()
        finally:
            page.close()
            page.deleteLater()
            self.app.processEvents()

    def test_narrow_actual_shell_navigation(self):
        modules = {}
        for name, (classname, cls) in _FAKES.items():
            if name == 'ui.Knowledge_ui':
                continue
            module = types.ModuleType(name)
            for class_name in classname.split(','):
                setattr(module, class_name, FakeReception if name == 'ui.native_reception' else (cls or type(class_name, (_View,), {})))
            modules[name] = module
        for name, classname, cls in [('ui.reception_help', 'ReceptionHelpUI', FakeHelp),
                                    ('ui.reception_pacing_ui', 'ReceptionPacingUI', _View)]:
            module = types.ModuleType(name)
            setattr(module, classname, cls)
            modules[name] = module
        module = types.ModuleType('ui.reception_store_factory')
        module.create_store_reception_bundle = lambda *args, **kwargs: None
        modules[module.__name__] = module
        service = Mock()
        service.get_all_shops.return_value = []
        service.list_base_rules.return_value = []
        screen = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, 600, 700))
        with patch.dict(sys.modules, modules), patch('ui.Knowledge_ui.container.get', return_value=service), \
                patch('ui.Knowledge_ui.ProductSyncService'), patch('ui.main_ui.QTimer.singleShot'), \
                patch.object(MainWindow, 'screen', return_value=screen):
            window = MainWindow()
            try:
                window._startup_timer.stop()
                window.lazy_load_views()
                self.assertTrue(window._views_loaded, '主窗口页面初始化未完成')
                window.show()
                window.switchTo(window.knowledge_view)
                window.resize(600, 700)
                window.activateWindow()
                QTest.qWait(100)
                page = window.knowledge_view
                self.assertIsInstance(page, KnowledgeUI)
                self.assertEqual(window.width(), 600)
                self.assertEqual(page.width(), 320)
                selector = window._compact_ai_selector
                self.assertTrue(selector.isVisible())
                self.assertTrue(window.navigationInterface.isHidden())
                self.assertTrue(window.titleBar.more_button.isHidden())
                self.assertEqual(selector.currentData(), page.objectName())
                for target in (window.reception_shop_settings_view,
                               window.reception_dashboard_view,
                               window.reception_shop_manager_view,
                               window.reception_strategy_editor_view,
                               window.reply_quality_view,
                               window.membership_plans_view,
                               window.membership_orders_view,
                               window.auto_reply_policy_view,
                               window.reception_pacing_view,
                               window.chat_learning_view,
                               window.learning_workspace_view, page):
                    route = selector.findData(target.objectName())
                    self.assertGreaterEqual(route, 0)
                    selector.activated.emit(route)
                    self.assertIs(window.stackedWidget.currentWidget(), target)
                    self.assertEqual(selector.currentData(), target.objectName())
                selector.activated.emit(-1)
                self.assertIs(window.stackedWidget.currentWidget(), page)
                area = page.pivot_scroll
                self.assertGreater(area.horizontalScrollBar().maximum(), 0)
                self.assertTrue(area.horizontalScrollBar().isVisible())
                page.pivot.items['product'].setFocus(Qt.FocusReason.TabFocusReason)
                for key in ('cs_knowledge', 'scene_knowledge', 'base_rules'):
                    QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
                    QTest.qWait(15)
                    item = page.pivot.items[key]
                    self.assertIs(self.app.focusWidget(), item)
                    left = item.mapTo(area.viewport(), item.rect().topLeft()).x()
                    self.assertGreaterEqual(left, 0)
                    self.assertLessEqual(left + item.width(), area.viewport().width())
                QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Space)
                QTest.qWait(30)
                self.assertEqual(page.pivot.currentRouteKey(), 'base_rules')
                self.assertIs(page.stacked_widget.currentWidget(), page.base_rules_tab)
                window.resize(900, 700)
                QTest.qWait(50)
                self.assertGreaterEqual(window.width(), window._MIN_AI_RAIL_WIDTH)
                self.assertFalse(selector.isVisible())
                self.assertTrue(window.navigationInterface.isVisible())
                self.assertEqual(page.pivot.currentRouteKey(), 'base_rules')
                window.resize(600, 700)
                QTest.qWait(50)
                self.assertEqual(selector.currentData(), page.objectName())
                selector.setFocus()
                QTest.keyClick(selector, Qt.Key.Key_Home)
                self.assertIs(window.stackedWidget.currentWidget(), window.reception_shop_settings_view)
            finally:
                window._startup_timer.stop()
                window.hide()
                window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
