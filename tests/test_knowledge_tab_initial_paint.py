"""Check initial tab paint and narrow-host navigation using fake services."""
import os
import sys
import types
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QRect, Qt
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from ui.main_ui import MainWindow
from tests.test_main_navigation import _FAKES, _View
from tests.test_knowledge_tab_scroll_host import FakeReception, FakeHelp


class PaintRecorder(QObject):
    def __init__(self, area):
        super().__init__()
        self.area = area
        self.heights = []

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint:
            self.heights.append(self.area.height())
        return False


class KnowledgeFirstPaintTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.old_font = cls.app.font()
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
        cls.app.setFont(QFont('Microsoft YaHei', 10))

    @classmethod
    def tearDownClass(cls):
        cls.app.setFont(cls.old_font)

    def setUp(self):
        self.modules = {}
        for name, (classname, cls) in _FAKES.items():
            if name == 'ui.Knowledge_ui':
                continue
            module = types.ModuleType(name)
            for class_name in classname.split(','):
                setattr(module, class_name, FakeReception if name == 'ui.native_reception'
                        else (cls or type(class_name, (_View,), {})))
            self.modules[name] = module
        for name, classname, cls in (
            ('ui.reception_help', 'ReceptionHelpUI', FakeHelp),
            ('ui.reception_pacing_ui', 'ReceptionPacingUI', _View),
        ):
            module = types.ModuleType(name)
            setattr(module, classname, cls)
            self.modules[name] = module
        module = types.ModuleType('ui.reception_store_factory')
        module.create_store_reception_bundle = lambda *args, **kwargs: None
        self.modules[module.__name__] = module
        self.service = Mock()
        self.service.get_all_shops.return_value = []
        self.service.list_base_rules.return_value = []

    def _make_host(self, width):
        screen = SimpleNamespace(availableGeometry=lambda: QRect(0, 0, width, 700))
        self.patchers = [
            patch.dict(sys.modules, self.modules),
            patch('ui.Knowledge_ui.container.get', return_value=self.service),
            patch('ui.Knowledge_ui.ProductSyncService'),
            patch('ui.main_ui.QTimer.singleShot'),
            patch.object(MainWindow, 'screen', return_value=screen),
        ]
        for p in self.patchers:
            p.start()
            self.addCleanup(p.stop)
        window = MainWindow()
        self.addCleanup(self._dispose, window)
        window._startup_timer.stop()
        window.lazy_load_views()
        window.resize(width, 700)
        window.show()
        QTest.qWait(100)
        page = window.knowledge_view
        recorder = PaintRecorder(page.pivot_scroll)
        page.pivot_scroll.viewport().installEventFilter(recorder)
        return window, page, recorder

    @staticmethod
    def _dispose(window):
        window._startup_timer.stop()
        window.hide()
        window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        QApplication.processEvents()

    def test_wide_first_paint_and_stable_layout(self):
        window, page, recorder = self._make_host(1280)
        window.switchTo(page)
        QTest.qWait(200)
        area = page.pivot_scroll
        self.assertGreater(len(recorder.heights), 0, 'No Qt paint observed')
        expected = page.pivot.minimumSizeHint().height()
        print('WIDE first_paint=', recorder.heights[0], 'expected=', expected,
              'stable=', area.height(), 'samples=', recorder.heights[:4], flush=True)
        self.assertLessEqual(recorder.heights[0], expected + 2,
                             'First frame has an oversized tab strip')
        self.assertEqual(area.height(), expected)
        self.assertEqual(area.horizontalScrollBar().maximum(), 0)

    def test_narrow_scroll_remains_available_and_selected_tab_visible(self):
        # The configuration rail is hidden on this page; 600px host leaves
        # the same 320px content width after the shared shop sidebar.
        window, page, recorder = self._make_host(600)
        window.switchTo(page)
        QTest.qWait(200)
        area = page.pivot_scroll
        self.assertEqual(page.width(), 320)
        self.assertGreater(area.horizontalScrollBar().maximum(), 0)
        self.assertTrue(area.horizontalScrollBar().isVisible())
        page.cs_search_edit.setText('保留的搜索')
        selected_shop = page.current_shop_id
        page.pivot.items['product'].setFocus(Qt.FocusReason.TabFocusReason)
        for key in ('cs_knowledge', 'scene_knowledge', 'base_rules'):
            QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Tab)
            QTest.qWait(20)
            self.assertIs(self.app.focusWidget(), page.pivot.items[key])
        QTest.keyClick(self.app.focusWidget(), Qt.Key.Key_Space)
        QTest.qWait(50)
        item = page.pivot.items['base_rules']
        left = item.mapTo(area.viewport(), item.rect().topLeft()).x()
        print('NARROW page=', page.width(), 'range=', area.horizontalScrollBar().maximum(),
              'first_paint=', recorder.heights[0] if recorder.heights else None,
              'stable=', area.height(), flush=True)
        self.assertEqual(page.pivot.currentRouteKey(), 'base_rules')
        self.assertGreaterEqual(left, 0)
        self.assertLessEqual(left + item.width(), area.viewport().width())
        page.setFont(QFont('Microsoft YaHei', 16))
        QTest.qWait(80)
        self.assertGreaterEqual(area.height(), page.pivot.minimumSizeHint().height())
        window.resize(1280, 700)
        QTest.qWait(80)
        self.assertEqual(area.horizontalScrollBar().maximum(), 0)
        window.resize(600, 700)
        QTest.qWait(80)
        self.assertGreater(area.horizontalScrollBar().maximum(), 0)
        self.assertEqual(page.pivot.currentRouteKey(), 'base_rules')
        self.assertIs(page.stacked_widget.currentWidget(), page.base_rules_tab)
        self.assertEqual(page.current_shop_id, selected_shop)
        self.assertEqual(page.cs_search_edit.text(), '保留的搜索')
        left = item.mapTo(area.viewport(), item.rect().topLeft()).x()
        self.assertGreaterEqual(left, 0)
        self.assertLessEqual(left + item.width(), area.viewport().width())


if __name__ == '__main__':
    unittest.main(verbosity=2)
