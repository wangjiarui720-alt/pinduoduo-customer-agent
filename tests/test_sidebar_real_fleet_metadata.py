"""Offline UI integration using the real fleet coordinator and synthetic stores."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QPushButton
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI, _ShopElidedLabel
from ui.reception_fleet import ReceptionFleetCoordinator


class SidebarRealFleetMetadataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_coordinator_metadata_is_rendered_without_starting_reception(self):
        for platform in ('douyin', 'pinduoduo'):
            with self.subTest(platform=platform):
                self._check_platform(platform)

    def _check_platform(self, platform):
        with tempfile.TemporaryDirectory() as folder:
            registry = EmbeddedSessionRegistry(Path(folder) / 'sessions.json')
            sid = registry.create(platform, '虚构店铺')['session_id']
            pdd = SimpleNamespace(backend_session_binding=Mock(return_value=None),
                                  dispose=Mock())
            ui = NativeReceptionUI(registry=registry, browser_factory=FakeBrowser,
                                   enable_auto_reply=False, enable_identity_probe=False,
                                   import_legacy=False)
            coordinator = ReceptionFleetCoordinator(ui, pdd_adapter=pdd, autostart=False)
            ui.fleet = coordinator
            flags = {'all': True, 'verified': False, 'pending': True, 'duty': False,
                     'observing': False, 'login_required': False, '_status_read_failed': False}
            try:
                with patch.object(ui, '_session_flags', return_value=flags), \
                     patch.object(ui, '_receive_display_warning', return_value=''), \
                     patch.object(ui, '_refresh_human_intervention'):
                    def display():
                        ui.refresh_sessions()
                        item = next(ui.shop_list.item(i) for i in range(ui.shop_list.count())
                                    if ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == sid)
                        card = ui.shop_list.itemWidget(item)
                        label = next(x for x in card.findChildren(_ShopElidedLabel)
                                     if x.full_text.startswith('待核验'))
                        return card.findChild(QPushButton, 'receptionCardState').text(), label.full_text

                    self.assertEqual(display()[0], '自动回复未开')
                    coordinator._blocked[sid] = 'SOURCE_OR_PAGE_NOT_READY'
                    state, detail = display()
                    self.assertEqual(state, '接待受阻')
                    self.assertIn('接待页面或消息来源未就绪', detail)
                    coordinator._blocked[sid] = 'STOP_UNVERIFIED'
                    state, detail = display()
                    self.assertEqual(state, '结果待核验')
                    self.assertIn('停止状态待核验', detail)
                    base = coordinator.store_metadata(sid)
                    coordinator._blocked.pop(sid)
                    for phase, flag in (("RECONNECTING", False), ("OFF", True)):
                        with self.subTest(phase=phase, reconnecting=flag), \
                             patch.object(coordinator, "store_metadata", return_value={
                                 **base, "phase": phase, "reconnecting": flag, "reason": "",
                                 "stop_unverified": False,
                             }), \
                             patch.object(ui, "_receive_display_warning", return_value="收消息状态待核验"):
                            state, detail = display()
                            self.assertEqual(state, "重连中")
                            self.assertIn("收消息状态待核验", detail)
                            self.assertIn("正在重连", detail)
                    with patch.object(coordinator, "store_metadata", return_value={
                        **base, "reconnecting": True,
                    }), patch.object(ui, "_receive_display_warning", return_value="收消息状态待核验"):
                        state, detail = display()
                        self.assertEqual(state, "结果待核验")
                        self.assertIn("停止状态待核验", detail)
                        self.assertIn("收消息状态待核验", detail)
                    self.assertEqual(coordinator.fleet.metadata([sid])['requested'], 0)
            finally:
                ui.fleet = None
                coordinator.timer.stop()
                ui.dispose()
                ui.deleteLater()
                self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
