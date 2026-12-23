"""Regression checks for store-management snapshot and recovery controls."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.native_reception import NativeReceptionUI
from ui.reception_shop_manager import ReceptionShopManagerUI
from ui.reception_visual import ReceptionSwitch


class ShopManagerSnapshotRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.registry.create("douyin", "模拟店 A")
        self.registry.create("douyin", "模拟店 B")
        self.host = FakeNativeHost(self.registry)
        self.host._fleet_store_text = NativeReceptionUI._fleet_store_text
        self.host.fleet = Mock()
        self.host.fleet.metadata.return_value = {
            "ready": 0, "total": 2, "preparing": 0, "source_ready": 0,
        }
        self.state = {"desired": True, "enabled": False, "ready": False,
                      "phase": "BLOCKED", "reason": "STORE_DELIVERY_UNVERIFIED"}
        self.calls = 0
        self.fail_at = None

        def store_metadata(_sid):
            self.calls += 1
            if self.calls == self.fail_at:
                raise RuntimeError("simulated store read failure")
            return dict(self.state)

        self.host.fleet.store_metadata.side_effect = store_metadata
        self.ui = ReceptionShopManagerUI(self.host)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def switch(self, row):
        return self.ui.table.cellWidget(row, 3).findChild(ReceptionSwitch)

    def test_desired_change_refreshes_switch_even_when_status_text_is_unchanged(self):
        before = self.ui.table.item(0, 3).text()
        self.assertTrue(self.switch(0).isChecked())
        self.state["desired"] = False
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.table.item(0, 3).text(), before)
        self.assertFalse(self.switch(0).isChecked())
        self.assertFalse(self.ui._read_failed)
        self.host.fleet.set_enabled.assert_not_called()

    def test_partial_rebuild_failure_forces_full_rebuild_after_recovery(self):
        original = [self.ui.table.item(i, 3).text() for i in range(2)]
        self.state.update(phase="OFF", reason="NOT_ENABLED", desired=False)
        self.calls = 0
        # Both rows are read to create the snapshot; then the second row's
        # control binding fails after the table has already been mutated.
        self.fail_at = 4
        self.ui.refresh_sessions()
        self.assertTrue(self.ui._read_failed)
        self.assertIsNone(self.ui._row_snapshot)
        self.assertIn("显示可能不完整", self.ui.status_label.text())
        self.assertIn("操作已禁用", self.ui.status_label.text())
        self.assertIn("请点击「搜索」重新读取", self.ui.status_label.text())
        self.assertFalse(self.ui.add_button.isEnabled())
        self.assertIn("搜索", self.ui.login_button.accessibleDescription())
        self.assertIn("搜索", self.ui.open_button.accessibleDescription())
        for row in range(2):
            for column in (1, 3, 4, 5, 7):
                widget = self.ui.table.cellWidget(row, column)
                if widget is not None:
                    self.assertFalse(widget.isEnabled())

        self.state.update(phase="BLOCKED", reason="STORE_DELIVERY_UNVERIFIED", desired=True)
        self.fail_at = None
        self.ui.refresh_sessions()
        self.assertFalse(self.ui._read_failed)
        self.assertTrue(self.ui.add_button.isEnabled())
        self.assertEqual([self.ui.table.item(i, 3).text() for i in range(2)], original)
        self.assertTrue(all(self.switch(i).isChecked() for i in range(2)))
        self.host.fleet.set_enabled.assert_not_called()


if __name__ == "__main__":
    unittest.main()
