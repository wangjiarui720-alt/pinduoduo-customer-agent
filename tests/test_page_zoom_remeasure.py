"""No profiles or WebEngine: fake pages exercise explicit fit remeasurement."""
from types import MethodType, SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from tests.test_platform_browser_zoom import browser, geometry
from PyQt6.QtCore import QPoint, QPointF, Qt
from PyQt6.QtGui import QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QWidget
from ui.native_reception import NativeReceptionUI, _WorkspaceZoomComboBox, _ZOOM_REMEASURE
from ui.platform_browser import PlatformBrowser


def fake_browser():
    result = browser()
    result.remeasure_page_zoom = MethodType(PlatformBrowser.remeasure_page_zoom, result)
    return result


def measure(target, content):
    client = target.view.width() / target.view.zoomFactor()
    target._refresh_page_zoom()
    target._page.answer(geometry(max(content, client), client, client))
    return target.page_zoom_factor()


class RemeasureBrowserTests(TestCase):
    def test_shrunk_and_unshrunk_content_settle_without_oscillation(self):
        for content, expected in ((900, 1.0), (1250, .8)):
            with self.subTest(content=content):
                target = fake_browser()
                self.assertAlmostEqual(measure(target, 1250), .8)
                self.assertAlmostEqual(measure(target, content), .8)
                self.assertTrue(target.remeasure_page_zoom())
                self.assertIsNone(target._zoom_min_css_width)
                self.assertEqual(target.page_zoom_factor(), 1.0)
                for _ in range(5):
                    self.assertAlmostEqual(measure(target, content), expected)

    def test_repeat_and_old_callbacks_cannot_restore_old_cache(self):
        target = fake_browser()
        target._refresh_page_zoom()
        old_callback = target._page.requests[-1][1]
        target.remeasure_page_zoom()
        target._refresh_page_zoom()
        intermediate_callback = target._page.requests[-1][1]
        target.remeasure_page_zoom()
        old_callback(geometry(3000, 1000, 1000))
        intermediate_callback(geometry(2000, 1000, 1000))
        self.assertIsNone(target._zoom_min_css_width)
        self.assertEqual(target.page_zoom_factor(), 1.0)
        self.assertAlmostEqual(measure(target, 1250), .8)

    def test_resize_and_manual_mode_invalidate_probe_result(self):
        target = fake_browser()
        target.remeasure_page_zoom()
        target._refresh_page_zoom()
        old_callback = target._page.requests[-1][1]
        target.view.width_value = 1200
        target._schedule_page_zoom()
        old_callback(geometry(1250, 1000, 1000))
        self.assertIsNone(target._zoom_min_css_width)
        self.assertAlmostEqual(measure(target, 1250), .96)
        target.remeasure_page_zoom()
        target._refresh_page_zoom()
        old_callback = target._page.requests[-1][1]
        target.set_page_zoom(.75)
        old_callback(geometry(1250, 1200, 1200))
        self.assertEqual(target.page_zoom_mode(), .75)
        self.assertEqual(target.page_zoom_factor(), .75)

    def test_loading_and_disposed_guards(self):
        target = fake_browser()
        target._page_loading = True
        self.assertTrue(target.remeasure_page_zoom())
        target._refresh_page_zoom()
        self.assertEqual(target._page.requests, [])
        target._page_loading = False
        target._schedule_page_zoom()
        self.assertAlmostEqual(measure(target, 1250), .8)
        target._disposed = True
        self.assertFalse(target.remeasure_page_zoom())

    def test_synchronous_manual_mode_reentry_cannot_publish_obsolete_factor(self):
        target = fake_browser()
        measure(target, 1250)
        original = target.view.setZoomFactor
        entered = False
        def reenter(value):
            nonlocal entered
            original(value)
            if not entered:
                entered = True
                target.set_page_zoom(.75)
        target.view.setZoomFactor = reenter
        target.remeasure_page_zoom()
        self.assertEqual(target.page_zoom_mode(), .75)
        self.assertEqual(target.view.zoomFactor(), .75)
        self.assertEqual(target.page_zoom_factor(), .75)
        self.assertEqual(target.events[-1], .75)

    def test_synchronous_navigation_reentry_cannot_publish_old_page_factor(self):
        target = fake_browser()
        measure(target, 1250)
        original = target.view.setZoomFactor
        def navigate(value):
            original(value)
            target._schedule_page_zoom(reset=True, location='new-route')
        target.view.setZoomFactor = navigate
        target.remeasure_page_zoom()
        self.assertEqual(target.view.zoomFactor(), 1.0)
        self.assertEqual(target.page_zoom_factor(), 1.0)
        self.assertEqual(target.events, [.8, 1.0])


class RemeasureActionTests(TestCase):
    def fixture(self, *, supported=True, enabled=True, action_enabled=True, blocked=False, stale=False):
        page = SimpleNamespace()
        if supported:
            page.remeasure_page_zoom = Mock()
        scope = ('shop', 'identity', page, 'epoch')
        combo = SimpleNamespace(itemData=lambda index: _ZOOM_REMEASURE,
                                count=lambda: 2,
                                isEnabled=lambda: enabled,
                                navigation_only=False,
                                model=lambda: SimpleNamespace(item=lambda index:
                                    SimpleNamespace(isEnabled=lambda: action_enabled)),
                                interaction_scope=('other',) if stale else scope)
        owner = SimpleNamespace(page_zoom=combo, _disposed=False,
            _shop_context_blocked=lambda: blocked, _workspace_zoom_scope=lambda: scope,
            _restore_page_zoom=Mock())
        return owner, page

    def test_selection_alone_does_not_trigger_probe(self):
        owner, page = self.fixture()
        NativeReceptionUI._page_zoom_selected(owner, 1)
        page.remeasure_page_zoom.assert_not_called()
        NativeReceptionUI._page_zoom_activated(owner, 1)
        page.remeasure_page_zoom.assert_called_once()
        owner._restore_page_zoom.assert_called_once()

    def test_stale_disabled_blocked_and_old_browser_do_not_probe(self):
        for kwargs in ({'stale': True}, {'enabled': False}, {'action_enabled': False},
                       {'blocked': True}, {'supported': False}):
            with self.subTest(**kwargs):
                owner, page = self.fixture(**kwargs)
                NativeReceptionUI._page_zoom_activated(owner, 1)
                if hasattr(page, 'remeasure_page_zoom'):
                    page.remeasure_page_zoom.assert_not_called()
                owner._restore_page_zoom.assert_called_once()

    def test_real_combobox_activation_runs_only_on_explicit_activation(self):
        app = QApplication.instance() or QApplication([])
        owner = QWidget()
        page = SimpleNamespace(remeasure_page_zoom=Mock())
        scope = ('shop', 'identity', page, 'epoch')
        owner._workspace_zoom_scope = lambda: scope
        owner._shop_context_blocked = lambda: False
        owner._disposed = False
        owner._restore_page_zoom = Mock()
        combo = _WorkspaceZoomComboBox(owner)
        owner.page_zoom = combo
        combo.addItem('适应宽度', None)
        combo.addItem('重新适应宽度', _ZOOM_REMEASURE)
        combo.currentIndexChanged.connect(lambda index: NativeReceptionUI._page_zoom_selected(owner, index))
        combo.activated.connect(lambda index: NativeReceptionUI._page_zoom_activated(owner, index))
        combo._capture_scope()
        combo.setCurrentIndex(1)
        page.remeasure_page_zoom.assert_not_called()
        combo.activated.emit(1)
        page.remeasure_page_zoom.assert_called_once()
        owner.deleteLater()
        app.processEvents()

    def test_keyboard_navigation_alone_does_not_run_action(self):
        app = QApplication.instance() or QApplication([])
        owner = QWidget()
        page = SimpleNamespace(remeasure_page_zoom=Mock())
        scope = ('shop', 'identity', page, 'epoch')
        owner._workspace_zoom_scope = lambda: scope
        owner._shop_context_blocked = lambda: False
        owner._disposed = False
        combo = _WorkspaceZoomComboBox(owner)
        owner.page_zoom = combo
        combo.addItem('适应宽度', None)
        combo.addItem('重新适应宽度', _ZOOM_REMEASURE)
        owner._restore_page_zoom = Mock(side_effect=lambda: combo.setCurrentIndex(0))
        combo.currentIndexChanged.connect(lambda index: NativeReceptionUI._page_zoom_selected(owner, index))
        combo.activated.connect(lambda index: NativeReceptionUI._page_zoom_activated(owner, index))
        owner.show()
        combo.setFocus()
        QTest.keyClick(combo, Qt.Key.Key_End)
        page.remeasure_page_zoom.assert_not_called()
        self.assertEqual(combo.currentIndex(), 0)
        event = QWheelEvent(QPointF(3, 3), QPointF(3, 3), QPoint(), QPoint(0, -120),
                            Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                            Qt.ScrollPhase.NoScrollPhase, False)
        QApplication.sendEvent(combo, event)
        page.remeasure_page_zoom.assert_not_called()
        self.assertEqual(combo.currentIndex(), 0)
        combo.showPopup()
        app.processEvents()
        QTest.keyClick(combo.view(), Qt.Key.Key_End)
        QTest.keyClick(combo.view(), Qt.Key.Key_Escape)
        page.remeasure_page_zoom.assert_not_called()
        self.assertEqual(combo.currentIndex(), 0)
        combo.showPopup()
        app.processEvents()
        QTest.keyClick(combo.view(), Qt.Key.Key_End)
        QTest.keyClick(combo.view(), Qt.Key.Key_Return)
        page.remeasure_page_zoom.assert_called_once()
        page.remeasure_page_zoom.reset_mock()
        combo.showPopup()
        app.processEvents()
        view = combo.view()
        action_rect = view.visualRect(view.model().index(1, 0))
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=action_rect.center())
        page.remeasure_page_zoom.assert_called_once()
        owner.deleteLater()
        app.processEvents()
