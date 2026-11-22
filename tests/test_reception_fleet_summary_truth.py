"""Runtime counts must not be presented as proven message delivery."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.native_reception import NativeReceptionUI
from ui.reception_shop_manager import ReceptionShopManagerUI
from ui.reception_visual import ReceptionSwitch


class FleetSummaryTruthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.label = QLabel()
        self.host = SimpleNamespace(fleet_summary=self.label)

    def tearDown(self):
        self.label.deleteLater()
        self.app.processEvents()

    def render(self, data):
        NativeReceptionUI._render_fleet_summary(self.host, data)
        return self.label.text()

    def test_zero_source_is_observed_not_delivery(self):
        text = self.render({"ready": 1, "total": 2, "source_ready": 0,
                            "checking": 0, "preparing": 0, "reconnecting": 0})
        self.assertIn("接待状态就绪 1 / 2 店", text)
        self.assertIn("已确认消息源就绪 0 店（未核验不计入）", text)
        self.assertIn("就绪不代表消息接收或回复送达", text)
        self.assertNotIn("接待中", text)

    def test_missing_or_invalid_source_never_uses_preflight_count(self):
        for source in (None, False, -1, "2", 3):
            with self.subTest(source=source):
                metadata = {"ready": 1, "total": 2, "checked": 2,
                            "checking": 0, "preparing": 0, "reconnecting": 0}
                if source is not None:
                    metadata["source_ready"] = source
                text = self.render(metadata)
                self.assertIn("消息源状态待核验", text)
                self.assertNotIn("消息源就绪 2 店", text)

    def test_inconsistent_or_invalid_counts_are_unknown(self):
        for ready, total in ((True, 2), (-1, 2), (3, 2), (1, None), ("1", 2)):
            with self.subTest(ready=ready, total=total):
                text = self.render({"ready": ready, "total": total})
                self.assertIn("接待状态待核验", text)
                self.assertIn("消息源状态待核验", text)

    def test_reconnect_and_checks_remain_separate(self):
        text = self.render({"ready": 0, "total": 2, "source_ready": 1,
                            "reconnecting": 1, "checking": 2, "preparing": 1})
        self.assertIn("接待状态就绪 0 / 2 店", text)
        self.assertIn("重连中 1 店", text)
        self.assertIn("检查中 2 店", text)
        self.assertIn("准备中 1 店", text)
        self.assertNotIn("检查中 3 店", text)

    def test_start_requests_are_distinct_from_ready_stores(self):
        metadata = {"ready": 1, "total": 2, "stores": {
            "a": {"requested": True, "desired": True},
            "b": {"requested": False, "desired": True},
        }}
        self.assertIn("接待状态就绪 1 / 2 店", self.render(metadata))
        self.assertIn("已请求接待 2 店", self.render(metadata))
        metadata["stores"]["b"]["requested"] = "True"
        self.assertNotIn("已请求接待", self.render(metadata))

    def test_invalid_or_missing_total_never_displays_any_runtime_counts(self):
        for total in (None, True, -1, "2"):
            with self.subTest(total=total):
                text = self.render({"ready": 1, "total": total, "source_ready": 1,
                                    "checking": 1, "preparing": 1, "reconnecting": 1})
                for unknown in ("接待状态待核验", "消息源状态待核验", "检查状态待核验",
                                "准备状态待核验", "重连状态待核验"):
                    self.assertIn(unknown, text)
                self.assertNotIn("1 店", text)

    def test_invalid_or_over_total_auxiliary_counts_are_unknown(self):
        for value in (True, -1, "1", 3):
            with self.subTest(value=value):
                text = self.render({"ready": 1, "total": 2, "source_ready": value,
                                    "checking": value, "preparing": value, "reconnecting": value})
                for unknown in ("消息源状态待核验", "检查状态待核验", "准备状态待核验", "重连状态待核验"):
                    self.assertIn(unknown, text)
                self.assertNotIn("3 店", text)


class ShopManagerSummaryTruthTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.session = self.registry.create("douyin", "模拟店铺")
        self.sid = self.session["session_id"]
        self.host = FakeNativeHost(self.registry)
        self.host._fleet_store_text = lambda _state: "接待状态待核验"
        self.host.fleet = Mock()
        self.host.fleet.store_metadata.return_value = {}
        self.host.fleet.metadata.return_value = {"ready": 1, "total": 1, "preparing": 0, "source_ready": 0}
        self.ui = ReceptionShopManagerUI(self.host)
        self.ui.table.selectRow(0)
        self.ui.table.item(0, 0).setCheckState(Qt.CheckState.Checked)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def test_counts_are_truthful_and_source_missing_is_unknown(self):
        text = self.ui.status_label.text()
        self.assertIn("接待状态就绪 1 店", text)
        self.assertIn("已确认消息源就绪 0 店（未核验不计入）", text)
        self.assertNotIn("正在接待", text)
        self.assertIn("就绪不代表消息接收或回复送达", text)
        for source in (None, -1, False, "1", 2):
            with self.subTest(source=source):
                report = {"ready": 1, "total": 1, "preparing": 0, "checked": 9}
                if source is not None:
                    report["source_ready"] = source
                self.host.fleet.metadata.return_value = report
                self.ui.refresh_sessions()
                self.assertIn("消息源状态待核验", self.ui.status_label.text())
                self.assertNotIn("消息源就绪 9", self.ui.status_label.text())
                self.assertFalse(self.ui._read_failed)
                self.assertEqual(self.ui._selected_sid(), self.sid)

    def test_manager_summary_counts_pending_request_separately(self):
        self.host.fleet.metadata.return_value = {
            "ready": 0, "total": 1, "preparing": 1, "source_ready": 0, "reconnecting": 1,
            "stores": {self.sid: {"requested": False, "desired": True}},
        }
        self.ui.refresh_sessions()
        self.assertIn("接待状态就绪 0 店 · 已请求接待 1 店", self.ui.status_label.text())
        self.assertIn("准备中 1 店 · 重连中 1 店", self.ui.status_label.text())
        self.host.fleet.metadata.return_value["reconnecting"] = None
        self.ui.refresh_sessions()
        self.assertNotIn("重连中 1 店", self.ui.status_label.text())
        self.assertIn("重连状态待核验", self.ui.status_label.text())
        self.assertFalse(self.ui._read_failed)

    def test_absent_or_invalid_total_does_not_invent_counts_or_disable_controls(self):
        for total in (None, True, -1, "1"):
            with self.subTest(total=total):
                report = {"ready": 1, "preparing": 0, "source_ready": 1}
                if total is not None:
                    report["total"] = total
                self.host.fleet.metadata.return_value = report
                self.ui.refresh_sessions()
                text = self.ui.status_label.text()
                self.assertIn("接待状态待核验", text)
                self.assertIn("消息源状态待核验", text)
                self.assertIn("准备状态待核验", text)
                self.assertNotIn("接待状态就绪 1", text)
                self.assertFalse(self.ui._read_failed)
                self.assertTrue(self.ui.add_button.isEnabled())

    def test_summary_failure_keeps_list_and_original_action_guards(self):
        for report in (RuntimeError("synthetic"), None, {},
                       {"ready": True, "preparing": 0}, {"ready": 3, "total": 1, "preparing": 0}):
            with self.subTest(report=report):
                if isinstance(report, Exception):
                    self.host.fleet.metadata.side_effect = report
                else:
                    self.host.fleet.metadata.side_effect = None
                    self.host.fleet.metadata.return_value = report
                self.ui.refresh_sessions()
                self.assertTrue(self.ui._read_failed)
                self.assertIn("接待状态读取失败，已保留店铺列表", self.ui.status_label.text())
                self.assertEqual(self.ui.table.rowCount(), 1)
                self.assertEqual(self.ui._selected_sid(), self.sid)
                self.assertFalse(self.ui.add_button.isEnabled())
                self.assertFalse(self.ui.open_button.isEnabled())
                for column in (1, 3, 4, 5, 7):
                    widget = self.ui.table.cellWidget(0, column)
                    self.assertIsNotNone(widget)
                    self.assertFalse(widget.isEnabled())

    def test_disabled_row_controls_never_show_a_false_switch_change_and_recover(self):
        auto = self.ui.table.cellWidget(0, 3).findChild(ReceptionSwitch)
        ai = self.ui.table.cellWidget(0, 5).findChild(ReceptionSwitch)
        old_auto, old_ai = auto.isChecked(), ai.isChecked()
        self.host.fleet.metadata.side_effect = RuntimeError("synthetic")
        self.ui.refresh_sessions()
        self.assertFalse(auto.isEnabled())
        self.assertFalse(ai.isEnabled())
        auto.click()
        ai.click()
        self.assertEqual((auto.isChecked(), ai.isChecked()), (old_auto, old_ai))
        self.host.fleet.set_enabled.assert_not_called()
        self.host.fleet.set_ai_enabled.assert_not_called()
        for column in (1, 4, 7):
            for button in self.ui.table.cellWidget(0, column).findChildren(QPushButton):
                self.assertFalse(button.isEnabled())
        self.host.fleet.metadata.side_effect = None
        self.host.fleet.metadata.return_value = {"ready": 0, "total": 1, "preparing": 0, "source_ready": 0}
        self.host.fleet.store_metadata.return_value = {"desired": True, "enabled": True, "ready": True}
        self.registry.set_reply_policy(self.sid, ai_enabled=False)
        self.ui.refresh_sessions()
        auto = self.ui.table.cellWidget(0, 3).findChild(ReceptionSwitch)
        ai = self.ui.table.cellWidget(0, 5).findChild(ReceptionSwitch)
        self.assertFalse(self.ui._read_failed)
        self.assertTrue(auto.isEnabled())
        self.assertTrue(ai.isEnabled())
        self.assertTrue(auto.isChecked())
        self.assertFalse(ai.isChecked())
        self.assertEqual(self.ui._selected_sid(), self.sid)

    def test_no_fleet_does_not_invent_reception_counts(self):
        self.host.fleet = None
        self.ui.refresh_sessions()
        self.assertFalse(self.ui._read_failed)
        self.assertIn("共 1 个店铺", self.ui.status_label.text())
        self.assertNotIn("接待状态就绪", self.ui.status_label.text())

    def test_recovery_respects_individually_unavailable_row_actions(self):
        self.host.fleet.metadata.side_effect = RuntimeError("synthetic")
        self.ui.refresh_sessions()
        self.host.fleet.set_enabled = None
        self.host.delete_session = None
        self.host.fleet.metadata.side_effect = None
        self.host.fleet.metadata.return_value = {"ready": 0, "total": 1, "preparing": 0}
        self.ui.refresh_sessions()
        auto = self.ui.table.cellWidget(0, 3).findChild(ReceptionSwitch)
        ai = self.ui.table.cellWidget(0, 5).findChild(ReceptionSwitch)
        actions = self.ui.table.cellWidget(0, 7).findChildren(QPushButton)
        delete = next(button for button in actions if button.text() == "删除")
        self.assertFalse(auto.isEnabled())
        self.assertTrue(ai.isEnabled())
        self.assertFalse(delete.isEnabled())
        self.assertEqual(self.ui._selected_sid(), self.sid)


if __name__ == "__main__":
    unittest.main()
