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
            finally:
                window._startup_timer.stop()
                window.hide()
                window.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
