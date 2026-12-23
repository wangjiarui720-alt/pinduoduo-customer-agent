"""Native intent controls over temporary records and an injected fleet.

No WebEngine, original account database, HTTP or platform sender is created.
"""
import copy
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget, QPushButton, QMessageBox

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.native_reception import NativeReceptionUI


class IntentBrowser(QWidget):
    page_state = pyqtSignal(str, str)
    page_title = pyqtSignal(str)
    avatar_ready = pyqtSignal(str, str)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = dict(session)
        self.current_route_kind = "chat_url"
        self._disposed = False
        self.opens = 0
        self.login = Mock()

    def open(self):
        self.opens += 1
        self.page_state.emit("ready", "synthetic ready")

    def dispose(self):
        self._disposed = True


class IntentFleet:
    """Model explicit intent independently of the paused backend."""

    def __init__(self, sessions, calls):
        self.calls = calls
        self.rows = {row["session_id"]: {"requested": False, "enabled": False,
            "ready": False, "phase": "OFF", "reason": "OFF", "desired": False,
            "reconnecting": False, "recovery_phase": "OFF", "recovery_reason": "OFF",
            "dispatch_pending": False} for row in sessions}
        self.pdd = SimpleNamespace(metadata=lambda _sid: {}, backend_session_binding=lambda _sid: None)

    def reconnect(self, sid):
        self.rows[sid].update(requested=True, desired=True, reconnecting=True,
            phase="RECONNECTING", recovery_phase="WAIT_PROOF", reason="SOCKET_DISCONNECTED",
            recovery_reason="SOCKET_DISCONNECTED", retry_count=1, retry_in_seconds=2)

    def desired(self, sid):
        return self.rows[sid]["desired"]

    def store_metadata(self, sid):
        return copy.deepcopy(self.rows[sid])

    def set_enabled(self, sid, enabled):
        self.calls.append(("set_enabled", sid, enabled))
        if enabled:
            self.rows[sid].update(desired=True, requested=True, phase="PREPARING",
                recovery_phase="PREPARING", reason="EXPLICIT_START")
        else:
            self._cancel(sid)
        return self.store_metadata(sid)

    def _cancel(self, sid):
        self.rows[sid].update(desired=False, requested=False, enabled=False, ready=False,
            reconnecting=False, phase="PAUSED", recovery_phase="OFF", recovery_reason="OFF")

    def pause(self, ids=None, *, explicit=True):
        ids = list(self.rows) if ids is None else list(ids)
        self.calls.append(("pause", ids))
        for sid in ids:
            self._cancel(sid)

    def set_ai_enabled(self, sid, enabled):
        self.calls.append(("ai", sid, enabled))

    def identity_probe_verified(self, sid):
        self.calls.append(("identity_probe_verified", sid))

    def dispose(self):
        self.calls.append(("dispose",))
        return True


class ReconnectNativeIntentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["native-reconnect-ui-tests"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.dy = self.registry.create("douyin", "手工备注抖音")
        self.pdd = self.registry.create("pinduoduo", "手工备注拼多多")
        for session in (self.dy, self.pdd):
            self.registry.bind_verified_identity(session["session_id"], {"success": True,
                "platform": session["platform"], "shop_id": "shared-raw-shop", "user_id": "operator"})
        self.sid = self.dy["session_id"]
        self.other = self.pdd["session_id"]
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=IntentBrowser,
            enable_auto_reply=False, enable_identity_probe=False)
        self.ui.open_session(self.sid)
        self.ui.source_text.setPlainText("当前人工问题")
        self.ui.draft_text.setPlainText("尚未发送草稿")
        self.page = self.ui.pages.currentWidget()
        self.calls = []
        self.controller = SimpleNamespace(
            is_enabled=Mock(return_value=False),
            capability=Mock(return_value={"mode": "unavailable", "can_observe": False, "can_send": False}),
            has_unverified_dispatch=Mock(return_value=False),
            manual_intervention=Mock(side_effect=lambda sid: self.calls.append(("manual", sid))),
            set_enabled=Mock(), bind_browser=Mock())
        self.runtime_row = {"enabled": False, "ready": False, "phase": "OFF", "reason": "OFF"}
        self.runtime = SimpleNamespace(metadata=lambda _sid: copy.deepcopy(self.runtime_row),
            _capable=Mock(return_value=False),
            enable=Mock(side_effect=lambda sid, value: self.calls.append(("backend", sid, value))))
        self.fleet = IntentFleet((self.dy, self.pdd), self.calls)
        self.ui.auto_controller = self.controller
        self.ui.store_runtime = self.runtime
        self.ui.store_source = SimpleNamespace(metadata=lambda _sid: {})
        self.ui.fleet = self.fleet
        self.ui._store_factory_requested = True
        self.ui.account_states[self.sid] = "verified"

    def tearDown(self):
        # The injected backends own no resources; only dispose actual Qt widgets.
        self.ui.fleet = self.ui.auto_controller = self.ui.store_runtime = self.ui.store_source = None
        self.ui.shop_login = None
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def assert_surface_preserved(self):
        self.assertEqual(self.ui.current_session_id, self.sid)
        self.assertIs(self.ui.pages.currentWidget(), self.page)
        self.assertEqual(self.ui.source_text.toPlainText(), "当前人工问题")
        self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送草稿")
        self.assertEqual(self.page.opens, 1)

    def test_blocked_platform_and_unverified_identity_have_distinct_guidance(self):
        blocked = {"phase": "BLOCKED", "enabled": False, "ready": False}
        unsupported = self.ui._fleet_store_text({**blocked, "reason": "PLATFORM_UNSUPPORTED"})
        identity = self.ui._fleet_store_text({**blocked, "reason": "IDENTITY_UNVERIFIED"})
        self.assertIn("平台尚未接入自动接待", unsupported)
        self.assertIn("人工处理", unsupported)
        self.assertNotIn("扫码", unsupported)
        self.assertIn("账号尚未核验", identity)

    def test_unsupported_platform_disables_start_but_preserves_stop(self):
        state = self.fleet.rows[self.sid]
        state.update(phase="BLOCKED", reason="PLATFORM_UNSUPPORTED")
        with patch.object(self.ui, "_auto_capability", return_value={
            "mode": "auto", "can_observe": True, "can_send": True,
        }):
            self.ui._restore_auto_controls()
            self.assertFalse(self.ui.auto_reply_button.isEnabled())
            self.assertIn("平台尚未接入", self.ui.auto_reply_button.toolTip())
            state.update(desired=True, requested=True)
            self.ui._restore_auto_controls()
            self.assertTrue(self.ui.auto_reply_button.isEnabled())
            self.assertTrue(self.ui.auto_reply_button.isChecked())
            self.ui.auto_reply_button.click()
        self.assertEqual(self.calls, [("set_enabled", self.sid, False)])

    def test_reconnecting_intent_stays_checked_and_can_stop_without_capability(self):
        self.fleet.reconnect(self.sid)
        self.ui._restore_auto_controls()
        self.assertTrue(self.ui.auto_reply_button.isChecked())
        self.assertTrue(self.ui.auto_reply_button.isEnabled())
        self.assertIn("重连", self.ui.auto_status_label.text())
        self.assertNotIn("运行中", self.ui.auto_status_label.text())
        self.ui.auto_reply_button.click()
        self.assertEqual(self.calls, [("set_enabled", self.sid, False)])
        self.assertFalse(self.fleet.desired(self.sid))
        self.assertFalse(self.ui.auto_reply_button.isChecked())
        self.runtime.enable.assert_not_called()
        self.assert_surface_preserved()

    def test_explicit_start_uses_fleet_api_and_saved_preference_does_not_restore_intent(self):
        self.registry.set_reply_policy(self.sid, auto_reply_enabled=True)
        self.ui._restore_auto_controls()
        self.assertFalse(self.ui.auto_reply_button.isChecked())
        self.ui._auto_reply_toggled(True)
        self.assertEqual(self.calls, [("set_enabled", self.sid, True)])
        self.assertTrue(self.ui.auto_reply_button.isChecked())
        self.runtime.enable.assert_not_called()
        self.controller.set_enabled.assert_not_called()
        self.assert_surface_preserved()

    def test_loading_and_page_error_preserve_explicit_reconnect_intent(self):
        self.fleet.reconnect(self.sid)
        self.ui._auto_status_changed(self.sid, "UNAVAILABLE", "连接正在恢复")
        self.ui._auto_status_changed(self.sid, "PAUSED", "原连接已停")
        self.assertEqual(self.calls, [])
        self.ui._page_state_changed(self.sid, "loading", "普通重载")
        self.assertEqual(self.calls, [])
        self.assertTrue(self.fleet.desired(self.sid))
        self.assert_surface_preserved()

        self.ui._page_state_changed(self.sid, "error", "页面异常")
        self.assertEqual(self.calls, [("backend", self.sid, False)])
        self.assertTrue(self.fleet.desired(self.sid))
        self.assert_surface_preserved()

    def test_manual_edit_revokes_reconnecting_intent_before_backend_stop(self):
        self.fleet.reconnect(self.sid)
        self.registry.set_reply_policy(self.sid, auto_reply_enabled=True)
        self.ui._pause_for_manual_edit()
        self.assertEqual(self.calls, [("pause", [self.sid]), ("backend", self.sid, False), ("manual", self.sid)])
        self.assertFalse(self.fleet.desired(self.sid))
        self.assertFalse(self.registry.get(self.sid)["auto_reply_enabled"])
        self.assert_surface_preserved()

    def test_saved_policy_pause_cancels_only_exact_platform_shop(self):
        self.fleet.reconnect(self.sid)
        self.fleet.reconnect(self.other)
        self.ui.pause_native_scope("douyin", "shared-raw-shop")
        self.assertEqual(self.calls, [("pause", [self.sid]), ("backend", self.sid, False)])
        self.assertFalse(self.fleet.desired(self.sid))
        self.assertTrue(self.fleet.desired(self.other))
        self.assert_surface_preserved()

    def test_identity_mismatch_rebinds_to_scanned_account_and_keeps_intent(self):
        self.fleet.reconnect(self.sid)
        self.ui._identity_probe_enabled = True
        callbacks = []
        page = SimpleNamespace(runJavaScript=lambda _script, callback: callbacks.append(callback))
        self.page.view = SimpleNamespace(page=lambda: page)
        with patch("core.reception_dom.build_account_identity_script", return_value="readonly"), \
             patch("core.reception_dom.normalize_account_identity", return_value={"verified": True,
                   "shop_id": "another-official-shop", "user_id": "another-operator"}):
            self.ui._probe_account_identity(self.sid, self.page)
            self.assertEqual(len(callbacks), 1)
            callbacks[0]({})
        # 以扫码为准（32575fc）：换号直接重绑，不 pause 不判 mismatch，重连意图保留。
        self.assertEqual(self.calls, [("identity_probe_verified", self.sid)])
        self.assertTrue(self.fleet.desired(self.sid))
        self.assertEqual(self.ui.account_states[self.sid], "verified")
        self.assertEqual(self.registry.get(self.sid)["shop_id"], "another-official-shop")
        self.assert_surface_preserved()

    def test_identity_mismatch_does_not_claim_an_unconfirmed_stop(self):
        self.ui._identity_probe_enabled = True
        page = SimpleNamespace(runJavaScript=lambda *_args: None)
        self.page.view = SimpleNamespace(page=lambda: page)

        def uncertain_pause(ids, *, explicit=False):
            self.calls.append(("pause", list(ids), explicit))
            self.fleet.rows[self.sid].update(phase="STOP_UNVERIFIED", enabled=True, ready=False)
            return {"phase": "STOP_UNVERIFIED"}

        self.fleet.pause = Mock(side_effect=uncertain_pause)
        self.ui._set_auto_enabled = Mock(return_value=False)
        with patch("core.reception_dom.build_account_identity_script", return_value="readonly"), \
             patch("core.reception_dom.normalize_account_identity", return_value={"verified": True,
                   "shop_id": "another-official-shop", "user_id": "another-operator"}), \
             patch.object(self.registry, "rebind_identity", side_effect=ValueError("rebind failed")), \
             patch("ui.reception_native_input.run_owned_page_script",
                   side_effect=lambda _page, _script, callback, **_kw: callback({})):
            self.ui._probe_account_identity(self.sid, self.page)
        self.fleet.pause.assert_called_once_with([self.sid], explicit=False)
        self.ui._set_auto_enabled.assert_called_once_with(self.sid, False)
        self.assertEqual(self.ui.account_states[self.sid], "mismatch")
        self.assertIn("自动回复状态待核验", self.ui.status.text())
        self.assertIn("检查接待状态", self.ui.status.text())
        self.assertNotIn("已暂停", self.ui.status.text())
        self.assertEqual(self.registry.get(self.sid)["shop_id"], "shared-raw-shop")
        self.assert_surface_preserved()

    def test_identity_mismatch_without_controller_does_not_claim_stop_requested(self):
        self.ui._identity_probe_enabled = True
        self.ui.fleet = None
        self.ui.auto_controller = None
        page = SimpleNamespace(runJavaScript=lambda *_args: None)
        self.page.view = SimpleNamespace(page=lambda: page)
        self.ui._set_auto_enabled = Mock()
        with patch("core.reception_dom.build_account_identity_script", return_value="readonly"), \
             patch("core.reception_dom.normalize_account_identity", return_value={"verified": True,
                   "shop_id": "another-official-shop", "user_id": "another-operator"}), \
             patch.object(self.registry, "rebind_identity", side_effect=ValueError("rebind failed")), \
             patch("ui.reception_native_input.run_owned_page_script",
                   side_effect=lambda _page, _script, callback, **_kw: callback({})):
            self.ui._probe_account_identity(self.sid, self.page)
        self.ui._set_auto_enabled.assert_not_called()
        self.assertEqual(self.ui.account_states[self.sid], "mismatch")
        self.assertIn("自动回复状态待核验", self.ui.status.text())
        self.assertNotIn("已暂停", self.ui.status.text())
        self.assertNotIn("已请求暂停", self.ui.status.text())
        self.assert_surface_preserved()

    def test_login_revokes_intent_before_browser_navigation(self):
        self.fleet.reconnect(self.sid)
        self.page.login.side_effect = lambda: self.calls.append(("login", self.sid))
        self.ui._navigate_platform("login")
        self.assertEqual(self.calls, [("pause", [self.sid]), ("backend", self.sid, False), ("login", self.sid)])
        self.assertFalse(self.fleet.desired(self.sid))
        self.assert_surface_preserved()

    def test_ai_off_revokes_intent_before_policy_update(self):
        self.fleet.reconnect(self.sid)
        self.ui._ai_generation_toggled(False)
        self.assertEqual(self.calls, [("pause", [self.sid]), ("ai", self.sid, False)])
        self.assertFalse(self.fleet.desired(self.sid))
        self.assert_surface_preserved()

    def test_delete_revokes_intent_before_actions_without_selecting_another_shop(self):
        self.fleet.reconnect(self.sid)
        self.ui._shop_actions = SimpleNamespace(delete=lambda sid: self.calls.append(("delete", sid)))
        with patch('ui.native_reception._confirm_shop_delete', return_value=QMessageBox.StandardButton.Yes):
            self.ui.delete_shop()
        self.assertEqual(self.calls, [("pause", [self.sid]), ("delete", self.sid)])
        self.assertFalse(self.fleet.desired(self.sid))
        self.assert_surface_preserved()

    def test_dispose_cancels_intent_even_when_login_cleanup_defers_profile_destruction(self):
        self.fleet.reconnect(self.sid)
        self.ui.shop_login = SimpleNamespace(dispose=lambda: False)
        self.assertFalse(self.ui.dispose())
        self.assertEqual(self.calls, [("pause", [self.sid, self.other])])
        self.assertFalse(self.fleet.desired(self.sid))
        self.assertFalse(self.page._disposed)
        self.assertFalse(self.ui._resources_disposed)
        self.assert_surface_preserved()

    def test_pdd_requested_reconnecting_state_is_stoppable_without_claiming_running(self):
        self.fleet.reconnect(self.other)
        self.ui.open_session(self.other)
        self.ui._restore_auto_controls()
        self.assertTrue(self.ui.auto_reply_button.isChecked())
        self.assertTrue(self.ui.auto_reply_button.isEnabled())
        self.assertIn("重连", self.ui.auto_status_label.text())
        self.assertNotIn("运行中", self.ui.auto_status_label.text())
        self.ui.auto_reply_button.click()
        self.assertEqual(self.calls, [("set_enabled", self.other, False)])
        self.assertFalse(self.fleet.desired(self.other))
        self.runtime.enable.assert_not_called()

    def test_pending_confirmation_is_not_presented_as_terminal_unknown_or_delivered(self):
        self.fleet.rows[self.sid].update(desired=True, requested=True, enabled=True, ready=True,
            phase="RUNNING", reason="BACKEND_DELIVERY_PENDING", dispatch_pending=True,
            unverified_dispatch=True)
        self.controller.has_unverified_dispatch.return_value = True
        self.ui._restore_auto_controls()
        self.assertIn("本轮接待任务处理中", self.ui.auto_status_label.text())
        self.assertNotIn("等待平台回执", self.ui.auto_status_label.text())
        self.assertNotIn("已获平台确认", self.ui.auto_status_label.text())
        self.assertNotIn("无法保证撤回", self.ui.auto_status_label.text())
        self.assertTrue(self.ui.auto_reply_button.isEnabled())
        self.ui.session_filter.setCurrentIndex(1)  # 已登录; this fixture starts on 未登录 before account proof
        self.ui.refresh_sessions()
        from PyQt6.QtCore import Qt
        row = self.ui.shop_list.currentItem().data(Qt.ItemDataRole.AccessibleTextRole)
        self.assertIn("本轮接待任务处理中", row)
        self.assertIn("手工备注抖音", row)
        self.assertNotIn("已获平台确认", row)
        self.assertNotIn("结果待核验", row)
        card = self.ui.shop_list.itemWidget(self.ui.shop_list.currentItem())
        self.assertEqual(card.findChild(QPushButton, "receptionCardState").text(), "处理中")
        # 卡片 AI 开关只反映存储偏好（create() 现默认开启），与终端状态无关。
        self.assertEqual(card.toggle.isChecked(),
                         bool(self.registry.get(self.sid)["ai_enabled"]))
        self.assert_surface_preserved()

    def test_terminal_unknown_overrides_even_pending_or_reconnect_flags(self):
        self.fleet.reconnect(self.sid)
        self.fleet.rows[self.sid].update(dispatch_pending=True, unverified_dispatch=True,
            stop_unverified=True, phase="STOP_UNVERIFIED", reason="DELIVERY_UNVERIFIED")
        self.controller.has_unverified_dispatch.return_value = True
        self.ui._restore_auto_controls()
        self.assertIn("结果待核验", self.ui.auto_status_label.text())
        self.assertIn("核对平台，避免重复发送", self.ui.auto_status_label.text())
        self.assertNotIn("等待平台回执", self.ui.auto_status_label.text())
        self.assertNotIn("暂停后续接待", self.ui.auto_status_label.text())
        self.assertTrue(self.ui.auto_reply_button.isEnabled())
        self.assertEqual(self.calls, [])
        self.assertTrue(self.fleet.rows[self.sid]["stop_unverified"])
        self.ui.session_filter.setCurrentIndex(1)
        self.ui.refresh_sessions()
        from PyQt6.QtCore import Qt
        row = self.ui.shop_list.currentItem().data(Qt.ItemDataRole.AccessibleTextRole)
        self.assertIn("手工备注抖音", row)
        self.assertIn("结果待核验", row)
        self.assertNotIn("等待平台回执", row)
        self.assertNotIn("已获平台确认", row)
        card = self.ui.shop_list.itemWidget(self.ui.shop_list.currentItem())
        self.assertEqual(card.findChild(QPushButton, "receptionCardState").text(), "结果待核验")
        # 卡片 AI 开关只反映存储偏好（create() 现默认开启），与终端状态无关。
        self.assertEqual(card.toggle.isChecked(),
                         bool(self.registry.get(self.sid)["ai_enabled"]))
        self.assert_surface_preserved()

    def test_fleet_summary_counts_reconnecting_separately_from_ready(self):
        self.fleet.reconnect(self.sid)
        self.ui._fleet_changed({"ready": 0, "total": 2, "checked": 1, "preparing": 0,
            "checking": 0, "reconnecting": 1})
        self.assertIn("接待状态就绪 0 / 2 店", self.ui.fleet_summary.text())
        self.assertIn("消息源状态待核验", self.ui.fleet_summary.text())
        self.assertNotIn("消息源就绪 1 店", self.ui.fleet_summary.text())
        self.assertIn("重连中 1 店", self.ui.fleet_summary.text())
        self.assert_surface_preserved()

    def test_pdd_official_identity_failure_revokes_only_affected_session(self):
        self.fleet.reconnect(self.sid)
        self.fleet.reconnect(self.other)
        self.ui._shop_login_failed(self.other, "PDD_EXISTING_BINDING_MISMATCH")
        self.assertEqual(self.calls, [("pause", [self.other]), ("backend", self.other, False)])
        self.assertFalse(self.fleet.desired(self.other))
        self.assertTrue(self.fleet.desired(self.sid))
        self.assert_surface_preserved()


if __name__ == "__main__":
    unittest.main()
