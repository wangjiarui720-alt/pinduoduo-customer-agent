"""Offline coverage for the shop tools menu at the active display scale."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QObject, QPoint, QRect, pyqtSignal
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI


class FleetMenuViewportTests(unittest.TestCase):
    def test_fleet_controls_start_in_view_and_login_remains_reachable(self):
        app = QApplication.instance() or QApplication([])
        if os.environ.get("CODEX_FLEET_MENU_SCREENSHOT"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/msyh.ttc")
            app.setFont(QFont("Microsoft YaHei", 9))
        with tempfile.TemporaryDirectory() as directory:
            registry = EmbeddedSessionRegistry(Path(directory) / "sessions.json")
            fleet = Mock()
            fleet.dispose.return_value = True
            bundle = SimpleNamespace(controller=Mock(), runtime=Mock(), source=Mock(),
                                     focus=Mock(), fleet_factory=lambda host: fleet)
            bundle.controller.dispose.return_value = True
            bundle.source.dispose.return_value = True
            host = NativeReceptionUI(registry=registry, browser_factory=FakeBrowser,
                import_legacy=False, enable_identity_probe=False, enable_cache_observer=False,
                store_runtime_factory=lambda _: bundle)
            try:
                host.resize(1480, 693)
                host.show()
                app.processEvents()
                host.shop_tools_menu.popup(host.shop_tools_button.mapToGlobal(QPoint(0, 0)))
                app.processEvents()
                scroll = host._shop_tools_action.defaultWidget()
                viewport = scroll.viewport()
                for button in (host.fleet_check_button, host.fleet_start_button, host.fleet_pause_button):
                    actual = QRect(button.mapTo(viewport, QPoint(0, 0)), button.size())
                    self.assertTrue(viewport.rect().contains(actual), (button.text(), actual, viewport.rect()))
                host.fleet_check_button.click()
                host.fleet_start_button.click()
                host.fleet_pause_button.click()
                fleet.preflight.assert_called_once_with()
                fleet.start.assert_called_once_with()
                fleet.pause.assert_called_once_with(persist=True)
                scroll.ensureWidgetVisible(host.logout_button)
                app.processEvents()
                actual = QRect(host.logout_button.mapTo(viewport, QPoint(0, 0)), host.logout_button.size())
                self.assertTrue(viewport.rect().contains(actual))
                self.assertGreaterEqual(host.logout_button.width(),
                    host.logout_button.fontMetrics().horizontalAdvance(host.logout_button.text()) + 12)
                screenshot = os.environ.get("CODEX_FLEET_MENU_SCREENSHOT")
                if screenshot:
                    scroll.verticalScrollBar().setValue(0)
                    app.processEvents()
                    self.assertTrue(host.shop_tools_menu.grab().save(screenshot))
            finally:
                host.dispose()
                host.close()
                host.deleteLater()
                app.processEvents()


class _FakeScreen(QObject):
    availableGeometryChanged = pyqtSignal(QRect)

    def __init__(self, area):
        super().__init__()
        self.area = area

    def availableGeometry(self):
        return self.area

    def resize_available(self, area):
        self.area = area
        self.availableGeometryChanged.emit(area)


class FleetMenuDisplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / 'sessions.json')
        self.fleet = Mock()
        self.fleet.dispose.return_value = True
        bundle = SimpleNamespace(controller=Mock(), runtime=Mock(), source=Mock(),
                                 focus=Mock(), fleet_factory=lambda _: self.fleet)
        bundle.controller.dispose.return_value = True
        bundle.source.dispose.return_value = True
        self.host = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
            import_legacy=False, enable_identity_probe=False, enable_cache_observer=False,
            store_runtime_factory=lambda _: bundle)
        self.host.resize(1100, 700)
        self.host.show()
        self.app.processEvents()
        self.menu = self.host.shop_tools_menu
        self.scroll = self.host._shop_tools_action.defaultWidget()

    def tearDown(self):
        self.menu.hide()
        self.host.dispose()
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def show_menu(self):
        self.menu.popup(self.host.shop_tools_button.mapToGlobal(QPoint(0, 0)))
        self.app.processEvents()

    def test_screen_is_rechecked_on_each_show_and_geometry_change(self):
        large = _FakeScreen(QRect(0, 0, 1280, 720))
        small = _FakeScreen(QRect(-533, 0, 533, 533))
        with patch.object(self.scroll, '_screen_for_button', return_value=large) as screen:
            self.show_menu()
            self.assertEqual((self.scroll.width(), self.scroll.height()), (374, 560))
            self.menu.hide()
            screen.return_value = small
            self.show_menu()
            self.assertEqual((self.scroll.width(), self.scroll.height()), (374, 517))
            small.resize_available(QRect(-400, 0, 400, 350))
            self.assertEqual((self.scroll.width(), self.scroll.height()), (374, 334))
            self.menu.hide()
            small.resize_available(QRect(-350, 0, 350, 300))
            self.assertEqual((self.scroll.width(), self.scroll.height()), (374, 334))
        self.fleet.start.assert_not_called()
        self.fleet.pause.assert_not_called()

    def test_small_screen_exposes_both_scrollbars_and_focused_controls(self):
        screen = _FakeScreen(QRect(0, 0, 300, 260))
        with patch.object(self.scroll, '_screen_for_button', return_value=screen):
            self.show_menu()
            self.assertEqual((self.scroll.width(), self.scroll.height()), (284, 244))
            self.app.processEvents()
            self.assertGreater(self.scroll.horizontalScrollBar().maximum(), 0)
            self.assertGreater(self.scroll.verticalScrollBar().maximum(), 0)
            button = self.host.fleet_pause_button
            self.assertTrue(button.isEnabled())
            button.setFocus()
            self.app.processEvents()
            rect = QRect(button.mapTo(self.scroll.viewport(), QPoint()), button.size())
            self.assertTrue(self.scroll.viewport().rect().contains(rect),
                            (rect, self.scroll.viewport().rect()))
        self.fleet.start.assert_not_called()
        self.fleet.pause.assert_not_called()

    def test_resizing_open_menu_does_not_reset_manual_scroll(self):
        screen = _FakeScreen(QRect(0, 0, 500, 360))
        with patch.object(self.scroll, '_screen_for_button', return_value=screen):
            self.show_menu()
            bar = self.scroll.verticalScrollBar()
            self.assertGreater(bar.maximum(), 60)
            bar.setValue(60)
            self.assertEqual(bar.value(), 60)
            screen.resize_available(QRect(0, 0, 490, 350))
            self.app.processEvents()
            self.assertEqual(bar.value(), 60)

    def test_open_menu_frame_shrinks_with_available_geometry(self):
        screen = _FakeScreen(QRect(0, 0, 500, 500))
        with patch.object(self.scroll, '_screen_for_button', return_value=screen):
            self.show_menu()
            screen.resize_available(QRect(0, 0, 300, 260))
            self.app.processEvents()
            self.assertEqual((self.scroll.width(), self.scroll.height()), (284, 244))
            self.assertTrue(screen.area.contains(self.menu.frameGeometry()),
                            (screen.area, self.menu.frameGeometry()))

    def test_screen_at_button_is_preferred_over_primary(self):
        button_screen = _FakeScreen(QRect(-533, 0, 533, 533))
        primary = _FakeScreen(QRect(0, 0, 1280, 720))
        with patch.object(QApplication, 'screenAt', return_value=button_screen) as screen_at, \
                patch.object(QApplication, 'primaryScreen', return_value=primary) as primary_screen:
            self.assertIs(self.scroll._screen_for_button(), button_screen)
            screen_at.assert_called_once()
            primary_screen.assert_not_called()


if __name__ == "__main__":
    unittest.main()
