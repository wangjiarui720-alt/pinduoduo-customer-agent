"""The absence of a fleet is not evidence that reception has stopped."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class MissingFleetReceptionStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.temp.name) / "sessions.json")
        self.record = self.registry.create("douyin", "测试店")
        self.host = FakeNativeHost(self.registry)
        self.host.auto_controller = SimpleNamespace(
            is_enabled=Mock(return_value=True),
            has_unverified_dispatch=Mock(return_value=True),
        )
        self.ui = ReceptionShopManagerUI(self.host)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def test_absent_fleet_never_claims_controller_stopped(self):
        row = self.ui._row(self.record)
        self.assertIn("待核验", row[4])
        self.assertNotIn("未运行", row[4])
        self.assertIn("发送结果待核验", row[4])

    def test_armed_controller_is_not_reported_as_running(self):
        self.host.auto_controller.has_unverified_dispatch.return_value = False
        text = self.ui._row(self.record)[4]
        self.assertIn("控制器已启用", text)
        self.assertIn("接待状态待核验", text)
        self.assertNotIn("运行中", text)

    def test_disarmed_controller_does_not_claim_reception_stopped(self):
        self.host.auto_controller.has_unverified_dispatch.return_value = False
        self.host.auto_controller.is_enabled.return_value = False
        text = self.ui._row(self.record)[4]
        self.assertIn("控制器未启用", text)
        self.assertIn("接待状态待核验", text)

    def test_controller_state_read_rebind_does_not_display_stale_status(self):
        sid = self.record["session_id"]
        def rebind(_sid):
            self.registry.bind_verified_identity(sid, {
                "success": True, "platform": "douyin", "shop_id": "official-new", "user_id": "new-user",
            })
            return True
        self.host.auto_controller.has_unverified_dispatch.side_effect = rebind
        text = self.ui._row(self.record)[4]
        self.assertEqual(text, "接待状态待核验")

    def test_new_fleet_during_read_invalidates_controller_sample(self):
        def initialize_fleet(_sid):
            self.host.fleet = SimpleNamespace()
            return True
        self.host.auto_controller.has_unverified_dispatch.side_effect = initialize_fleet
        self.assertEqual(self.ui._row(self.record)[4], "接待状态待核验")

    def test_non_boolean_controller_values_are_not_treated_as_facts(self):
        self.host.auto_controller.has_unverified_dispatch.return_value = False
        self.host.auto_controller.is_enabled.return_value = 1
        self.assertEqual(self.ui._row(self.record)[4], "接待状态待核验")

    def test_unreadable_controller_never_claims_stopped(self):
        self.host.auto_controller.is_enabled.side_effect = RuntimeError("unavailable")
        self.host.auto_controller.has_unverified_dispatch.side_effect = RuntimeError("unavailable")
        row = self.ui._row(self.record)
        self.assertIn("待核验", row[4])
        self.assertNotIn("未运行", row[4])

    def test_verified_fleet_stop_remains_visible(self):
        self.host.fleet = SimpleNamespace(store_metadata=lambda sid: {
            "phase": "OFF", "enabled": False, "ready": False, "desired": False,
        })
        self.host._fleet_store_text = lambda state: "本店接待未运行" if state["phase"] == "OFF" else "待核验"
        row = self.ui._row(self.record)
        self.assertIn("未运行", row[4])


if __name__ == "__main__":
    unittest.main()
