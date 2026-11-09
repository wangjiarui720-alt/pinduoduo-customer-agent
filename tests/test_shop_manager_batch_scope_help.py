"""The all-shop buttons disclose their scope without changing dispatch."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class BatchScopeHelpTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_filter_and_checks_do_not_narrow_start_or_pause(self):
        with tempfile.TemporaryDirectory() as folder, patch('core.embedded_sessions._report_shop_binding'), \
             patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '0'}):
            registry = EmbeddedSessionRegistry(Path(folder) / 'sessions.json')
            registry.create('pinduoduo', 'Store A')
            registry.create('douyin', 'Store B')
            host = FakeNativeHost(registry)
            ui = ReceptionShopManagerUI(host)
            try:
                ui.show(); self.app.processEvents()
                ui.platform_filter.setCurrentIndex(ui.platform_filter.findData('douyin'))
                ui.select_all_check.click()
                self.assertEqual(ui.table.rowCount(), 1)
                self.assertEqual(len(ui._checked_sessions & ui._visible_sessions()), 1)
                host.fleet = SimpleNamespace(start=Mock(), pause=Mock())
                host.start_native_auto = Mock()
                host.pause_native_auto = Mock()
                ui.refresh_sessions = Mock()
                ui._update_controls()
                for button in (ui.start_all_button, ui.pause_all_button):
                    tip = button.toolTip()
                    self.assertIn('不受当前筛选或勾选限制', tip)
                    self.assertIn('逐店核验', tip)
                    self.assertTrue(button.isEnabled())
                ui.start_all_button.click()
                ui.pause_all_button.click()
                host.start_native_auto.assert_called_once_with()
                host.pause_native_auto.assert_called_once_with()
                self.assertEqual(len(registry.list_sessions()), 2)
            finally:
                ui.close(); ui.deleteLater(); self.app.processEvents()

    def test_pilot_mode_discloses_unavailable_all_start_and_preserves_pause(self):
        with tempfile.TemporaryDirectory() as folder, patch('core.embedded_sessions._report_shop_binding'), \
             patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '1'}):
            registry = EmbeddedSessionRegistry(Path(folder) / 'sessions.json')
            registry.create('douyin', 'Store A')
            host = FakeNativeHost(registry)
            host._fleet_store_text = lambda _state: '状态待核验'
            host.fleet = SimpleNamespace(start=Mock(), pause=Mock(),
                store_metadata=lambda _sid: {'desired': False},
                metadata=lambda: {'ready': 0, 'preparing': 0, 'source_ready': 0, 'total': 1})
            host.start_native_auto = Mock()
            host.pause_native_auto = Mock()
            ui = ReceptionShopManagerUI(host)
            try:
                ui.refresh_timer.stop()
                ui.show(); self.app.processEvents()
                ui._update_controls()
                self.assertFalse(ui.start_all_button.isEnabled())
                self.assertIn('全部接待不可用', ui.start_all_button.toolTip())
                self.assertIn('历史待回复和拼多多未开放', ui.start_all_button.accessibleDescription())
                self.assertTrue(ui.pause_all_button.isEnabled())
                ui.search_edit.setText('Store')
                ui.refresh_sessions()
                self.assertFalse(ui.start_all_button.isEnabled())
                self.assertTrue(ui.pause_all_button.isEnabled())
                for clause in ('当前多店接待目标', '已打开页面', '不受当前筛选或勾选限制', '逐店核验'):
                    self.assertIn(clause, ui.pause_all_button.toolTip())
                ui._start_all()
                host.start_native_auto.assert_not_called()
                self.assertIn('全部接待不可用', ui.status_label.text())
                ui.pause_all_button.click()
                host.pause_native_auto.assert_called_once_with()
                os.environ['VUTIDE_DOUYIN_PILOT_ONLY'] = '0'
                ui._update_controls()
                self.assertTrue(ui.start_all_button.isEnabled())
                self.assertIn('所有本地店铺', ui.start_all_button.toolTip())
                host.start_native_auto.assert_not_called()
            finally:
                ui.close(); ui.deleteLater(); self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
