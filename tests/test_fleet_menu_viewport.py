"""Offline coverage for the shop tools menu at the active display scale."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import QPoint, QRect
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
                fleet.pause.assert_called_once_with()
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


if __name__ == "__main__":
    unittest.main()
