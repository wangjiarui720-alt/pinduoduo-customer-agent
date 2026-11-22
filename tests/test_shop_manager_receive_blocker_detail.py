"""Offline checks for combined receive warnings and per-shop blockers."""
import os
import tempfile
import unittest
from pathlib import Path
from types import MethodType
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.native_reception import NativeReceptionUI
from ui.reception_shop_manager import ReceptionShopManagerUI
from ui.reception_visual import ReceptionSwitch


class ManagerReceiveBlockerDetailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.shops = {name: self.registry.create(platform, name)["session_id"] for name, platform in (
            ("source", "pinduoduo"), ("stop", "douyin"), ("delivery", "douyin"),
            ("paused", "pinduoduo"), ("inflight", "pinduoduo"), ("running", "douyin"),
            ("auth", "pinduoduo"), ("guard", "douyin"),
        )}
        self.states = {
            "source": {"phase": "PAUSED", "reason": "SOURCE_OR_PAGE_NOT_READY", "enabled": False},
            "stop": {"phase": "STOP_UNVERIFIED", "reason": "EXPLICIT_PAUSE", "enabled": False},
            "delivery": {"phase": "BLOCKED", "reason": "STORE_DELIVERY_UNVERIFIED", "enabled": False},
            "paused": {"phase": "PAUSED", "reason": "EXPLICIT_PAUSE", "enabled": False,
                       "preflight_ready": True},
            "inflight": {"phase": "RUNNING", "enabled": True, "ready": True, "in_flight": True},
            "running": {"phase": "RUNNING", "enabled": True, "ready": True},
            "auth": {"phase": "BLOCKED", "reason": "PDD_AUTH_EXPIRED", "enabled": False},
            "guard": {"phase": "BLOCKED", "reason": "STORE_GUARD_UNAVAILABLE", "enabled": False},
        }
        self.names = {sid: name for name, sid in self.shops.items()}
        self.host = FakeNativeHost(self.registry)
        self.host.fleet = Mock()
        self.host.fleet.metadata.return_value = {"ready": 0, "total": 8, "preparing": 0,
                                                 "checking": 0, "checked": 0, "source_ready": 0}
        self.host.fleet.store_metadata.side_effect = lambda sid: dict(self.states[self.names[sid]])
        self.host.store_source = Mock()
        self.forced_unknown = set()
        def source_metadata(sid):
            name = self.names[sid]
            if name == "auth":
                raise OSError("synthetic source read failure")
            return {"receive_result_unverified": name != "delivery" or name in self.forced_unknown}
        self.host.store_source.metadata.side_effect = source_metadata
        self.host.store_runtime = Mock()
        self.host.store_runtime.metadata.return_value = {}
        self.host._fleet_store_text = NativeReceptionUI._fleet_store_text
        self.host._preserve_delivery_status = NativeReceptionUI._preserve_delivery_status
        self.host._receive_display_warning = MethodType(NativeReceptionUI._receive_display_warning, self.host)
        self.host._receive_display_text = MethodType(NativeReceptionUI._receive_display_text, self.host)
        self.ui = ReceptionShopManagerUI(self.host)
        self.host.fleet.reset_mock()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def row(self, name):
        sid = self.shops[name]
        return next(i for i in range(self.ui.table.rowCount())
                    if self.ui.table.item(i, 0).data(Qt.ItemDataRole.UserRole) == sid)

    def status(self, name):
        item = self.ui.table.item(self.row(name), 3)
        rendered = QTextDocument()
        rendered.setHtml(item.toolTip())
        self.assertEqual(rendered.toPlainText(), item.text())
        switch = self.ui.table.cellWidget(self.row(name), 3).findChild(ReceptionSwitch)
        self.assertEqual(switch.toolTip(), item.text())
        return item.text()

    def test_source_warning_preserves_page_not_ready_cause(self):
        text = self.status("source")
        self.assertIn("接收结果待核验", text)
        self.assertIn("接待页面或消息来源未就绪", text)
        self.assertNotIn("已获平台确认", text)

    def test_unsupported_platform_preserves_manual_guidance_when_receive_is_unknown(self):
        self.states["source"].update(phase="BLOCKED", reason="PLATFORM_UNSUPPORTED")
        self.ui.refresh_sessions()
        text = self.status("source")
        self.assertIn("接收结果待核验", text)
        self.assertIn("平台尚未接入自动接待，可在平台页面人工处理", text)
        self.assertNotIn("扫码", text)
        row = self.row("source")
        self.assertFalse(self.ui.table.cellWidget(row, 3).findChild(ReceptionSwitch).isEnabled())
        panel = self.ui.table.cellWidget(row, 1)._compact_panel
        self.assertFalse(panel.findChild(ReceptionSwitch, "compact-shop-auto").isEnabled())
        self.states["source"].update(phase="OFF", reason="NOT_ENABLED")
        self.ui.refresh_sessions()
        row = self.row("source")
        self.assertTrue(self.ui.table.cellWidget(row, 3).findChild(ReceptionSwitch).isEnabled())
        panel = self.ui.table.cellWidget(row, 1)._compact_panel
        self.assertTrue(panel.findChild(ReceptionSwitch, "compact-shop-auto").isEnabled())

    def test_unknown_send_and_guard_keep_distinct_not_resend_warnings(self):
        text = self.status("stop")
        self.assertIn("接收结果待核验", text)
        self.assertIn("停止状态待核验", text)
        self.assertIn("核对平台，避免重复发送", text)
        text = self.status("guard")
        self.assertIn("接收结果待核验", text)
        self.assertIn("发送保护状态暂不可读取", text)
        self.assertIn("发送结果待核验", self.status("delivery"))

    def test_inflight_is_not_hidden_by_receive_uncertainty(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                self.states["inflight"]["enabled"] = enabled
                self.ui.refresh_sessions()
                text = self.status("inflight")
                self.assertIn("接收结果待核验", text)
                self.assertIn("消息处理", text)
                self.assertIn("核对平台，避免重复发送", text)
                self.assertNotIn("已获平台确认", text)

    def test_pending_receipt_retains_stronger_no_resend_warning(self):
        self.states["running"].update(dispatch_pending=True, in_flight=True)
        self.ui.refresh_sessions()
        text = self.status("running")
        self.assertIn("接收结果待核验", text)
        self.assertIn("等待平台回执", text)
        self.assertIn("尚未确认送达", text)
        self.assertIn("核对平台，避免重复发送", text)
        self.assertNotIn("已获平台确认", text)

    def test_stale_enabled_snapshot_does_not_hide_delivery_blocker(self):
        self.states["delivery"].update(enabled=True, ready=True)
        self.forced_unknown.add("delivery")
        sid = self.shops["delivery"]
        self.ui.table.selectRow(self.row("delivery"))
        self.ui.refresh_sessions()
        text = self.status("delivery")
        self.assertEqual(self.ui._selected_sid(), sid)
        self.assertIn("接收结果待核验", text)
        self.assertIn("发送结果待核验", text)
        self.assertNotIn("本店接待运行中", text)
        self.assertNotIn("已获平台确认", text)
        for name in ("start", "pause", "set_enabled", "set_ai_enabled", "preflight"):
            getattr(self.host.fleet, name).assert_not_called()

    def test_paused_preflight_does_not_claim_ready_when_receive_unknown(self):
        text = self.status("paused")
        self.assertIn("接收结果待核验", text)
        self.assertIn("已暂停", text)
        self.assertNotIn("可开启", text)
        self.assertNotIn("需要核对账号和消息源", text)
        self.states["paused"].update(recovery_phase="BLOCKED", recovery_reason="RECOVERY_RETRY_FAILED")
        self.ui.refresh_sessions()
        self.assertNotIn("可开启", self.status("paused"))

    def test_paused_shop_keeps_specific_failed_preflight_or_recovery(self):
        state = self.states["paused"]
        state.update(preflight_ready=False, preflight_phase="FAILED", preflight_reason="PDD_AUTH_EXPIRED")
        self.ui.refresh_sessions()
        self.assertIn("登录已过期", self.status("paused"))
        state.pop("preflight_phase")
        state.pop("preflight_reason")
        state.update(recovery_phase="BLOCKED", recovery_reason="RECOVERY_STOP_UNVERIFIED")
        self.ui.refresh_sessions()
        self.assertIn("原接待停止状态待核验", self.status("paused"))

    def test_recovery_blocker_outranks_stale_ready_and_pause(self):
        state = self.states["paused"]
        state.update(preflight_ready=True, recovery_phase="BLOCKED",
                     recovery_reason="RECOVERY_STOP_UNVERIFIED")
        sid = self.shops["paused"]
        self.ui.table.selectRow(self.row("paused"))
        for preflight_phase in (None, "CHECKING", "FAILED"):
            with self.subTest(preflight_phase=preflight_phase):
                state.update(preflight_phase=preflight_phase, preflight_reason="PDD_AUTH_EXPIRED")
                self.ui.refresh_sessions()
                text = self.status("paused")
                self.assertEqual(self.ui._selected_sid(), sid)
                self.assertIn("接收结果待核验", text)
                self.assertIn("原接待停止状态待核验", text)
                self.assertNotIn("可开启", text)
                self.assertNotIn("已获平台确认", text)
        for name in ("start", "pause", "set_enabled", "set_ai_enabled", "preflight"):
            getattr(self.host.fleet, name).assert_not_called()

    def test_off_store_keeps_recovery_blocker_over_stale_preflight(self):
        state = self.states["paused"]
        state.update(phase="OFF", reason="NOT_ENABLED", enabled=False,
                     preflight_ready=True, recovery_phase="BLOCKED",
                     recovery_reason="RECOVERY_STOP_UNVERIFIED")
        sid = self.shops["paused"]
        self.ui.table.selectRow(self.row("paused"))
        for preflight_phase in (None, "CHECKING", "FAILED"):
            with self.subTest(preflight_phase=preflight_phase):
                state.update(preflight_phase=preflight_phase, preflight_reason="PDD_AUTH_EXPIRED")
                self.ui.refresh_sessions()
                text = self.status("paused")
                self.assertEqual(self.ui._selected_sid(), sid)
                self.assertIn("接收结果待核验", text)
                self.assertIn("原接待停止状态待核验", text)
                self.assertNotIn("可开启", text)
                self.assertNotIn("已获平台确认", text)
        for name in ("start", "pause", "set_enabled", "set_ai_enabled", "preflight"):
            getattr(self.host.fleet, name).assert_not_called()

    def test_off_recovery_does_not_mask_send_or_inflight(self):
        state = self.states["paused"]
        state.update(phase="OFF", reason="NOT_ENABLED", enabled=False,
                     preflight_ready=True, recovery_phase="BLOCKED",
                     recovery_reason="RECOVERY_STOP_UNVERIFIED")
        for extra, expected in (({"dispatch_pending": True}, "等待平台回执"),
                                ({"in_flight": True}, "消息处理状态仍在核对")):
            with self.subTest(extra=extra):
                state.update(extra)
                self.ui.refresh_sessions()
                text = self.status("paused")
                self.assertIn("接收结果待核验", text)
                self.assertIn(expected, text)
                self.assertIn("核对平台，避免重复发送", text)
                for key in extra:
                    state.pop(key)

    def test_running_snapshot_does_not_claim_coverage_when_receive_unknown(self):
        for recovery_phase in (None, "BLOCKED"):
            with self.subTest(recovery_phase=recovery_phase):
                self.states["running"].update(recovery_phase=recovery_phase,
                                              recovery_reason="RECOVERY_RETRY_FAILED")
                self.ui.refresh_sessions()
                text = self.status("running")
                self.assertIn("接收结果待核验", text)
                self.assertNotIn("本店接待运行中", text)

    def test_source_exception_preserves_specific_auth_blocker(self):
        text = self.status("auth")
        self.assertIn("消息接收状态暂不可读取", text)
        self.assertIn("登录已过期", text)

    def test_account_mismatch_remains_separate_from_receive_and_blocker(self):
        sid = self.shops["source"]
        self.host.account_states[sid] = "mismatch"
        self.ui.refresh_sessions()
        self.assertIn("账号不匹配", self.ui.table.item(self.row("source"), 6).text())
        self.assertIn("接收结果待核验", self.status("source"))
        self.assertIn("接待页面或消息来源未就绪", self.status("source"))

    def test_refresh_keeps_selected_shop_and_does_not_operate_fleet(self):
        sid = self.shops["source"]
        self.ui.table.selectRow(self.row("source"))
        self.host.current_session_id = sid
        self.ui.refresh_sessions()
        self.assertEqual(self.ui._selected_sid(), sid)
        self.assertEqual(self.host.current_session_id, sid)
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.host.navigation_calls, [])
        for name in ("start", "pause", "set_enabled", "set_ai_enabled", "preflight"):
            getattr(self.host.fleet, name).assert_not_called()

    def test_target_lookup_does_not_put_old_error_on_new_selection(self):
        first = self.shops["source"]
        second = self.shops["delivery"]
        self.ui.table.selectRow(self.row("source"))
        original = self.registry.get
        def reenter(sid):
            if sid == first:
                self.ui.table.selectRow(self.row("delivery"))
                self.ui.status_label.setText("新店状态")
                return None
            return original(sid)
        with patch.object(self.registry, "get", side_effect=reenter):
            result = self.ui._target()
        self.assertIsNone(result)
        self.assertEqual(self.ui._selected_sid(), second)
        self.assertEqual(self.ui.status_label.text(), "新店状态")

    def test_target_lookup_rejects_same_id_after_selection_round_trip(self):
        first = self.shops["source"]
        self.ui.table.selectRow(self.row("source"))
        original = self.registry.get
        def reenter(sid):
            if sid == first:
                record = original(sid)
                self.ui.table.selectRow(self.row("delivery"))
                self.ui.table.selectRow(self.row("source"))
                return record
            return original(sid)
        with patch.object(self.registry, "get", side_effect=reenter):
            self.assertIsNone(self.ui._target())
        self.assertEqual(self.ui._selected_sid(), first)
        self.assertEqual(self.ui._target()["session_id"], first)


    def test_getter_round_trip_cannot_execute_settings_or_rename(self):
        self.host.tool_requested = Mock()
        original_getter = self.ui._selected_sid
        row_a, row_b = self.row("source"), self.row("delivery")
        for method in ("settings_selected", "rename_selected"):
            for trigger in (1, 2):
                with self.subTest(method=method, trigger=trigger):
                    self.ui.table.selectRow(row_a)
                    self.host.tool_requested.reset_mock()
                    if hasattr(self.host, "settings_session_id"):
                        del self.host.settings_session_id
                    calls = 0
                    in_reentry = False
                    def getter():
                        nonlocal calls, in_reentry
                        if not in_reentry:
                            calls += 1
                            if calls == trigger:
                                in_reentry = True
                                self.ui.table.selectRow(row_b)
                                self.ui.table.selectRow(row_a)
                                in_reentry = False
                        return original_getter()
                    with patch.object(self.ui, "_selected_sid", side_effect=getter), \
                            patch("ui.reception_shop_manager.QInputDialog.getText", return_value=("", False)) as dialog:
                        getattr(self.ui, method)()
                        dialog.assert_not_called()
                    self.host.tool_requested.emit.assert_not_called()
                    self.assertFalse(hasattr(self.host, "settings_session_id"))



if __name__ == "__main__":
    unittest.main()
