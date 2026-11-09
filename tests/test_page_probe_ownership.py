"""Offline tests for page-probe ownership and stale asynchronous callbacks."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import json
import unittest
from pathlib import Path
from types import MethodType, SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication, QStackedWidget, QWidget
from PyQt6 import sip
from ui.native_reception import NativeReceptionUI, _PAGE_PROBE_GUIDANCE


class Signal:
    def __init__(self):
        self.slots = []

    def connect(self, slot):
        self.slots.append(slot)

    def disconnect(self, slot):
        self.slots.remove(slot)

    def emit(self, *args):
        for slot in list(self.slots):
            slot(*args)


class Page:
    def __init__(self):
        self.address = "https://example.invalid/chat"

    def url(self):
        return SimpleNamespace(toString=lambda: self.address)


class Browser:
    def __init__(self):
        self._disposed = False
        self._page_loading = False
        self._zoom_generation = 4
        self.current_route_kind = "chat_url"
        self.page_state = Signal()
        self.location_observed = Signal()
        self.document = Page()
        self.view = SimpleNamespace(page=lambda: self.document)
        self.callbacks = []

    def run_page_script(self, _script, callback):
        self.callbacks.append(callback)
        return True


class QtSignals(QObject):
    selected = pyqtSignal(object, object)
    page_changed = pyqtSignal(int)
    page_state = pyqtSignal(str, str)
    location = pyqtSignal(str)


class PageProbeOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.browser = Browser()
        self.rows = {"A": {"platform": "douyin", "identity_verified": True,
                           "shop_id": "shop-a", "user_id": "agent-a", "profile_dir": "profile-a"},
                     "B": {"platform": "pinduoduo", "identity_verified": True,
                           "shop_id": "shop-b", "user_id": "agent-b", "profile_dir": "profile-b"}}
        self.ui = SimpleNamespace(
            _disposed=False, _host_lock_failed=False, _shop_switch_faulted=False,
            _deleting_sessions=set(), _identity_epochs={}, current_session_id="A",
            registry=SimpleNamespace(get=self.rows.get,
                platforms=lambda: {"douyin": {"name": "模拟平台"}}),
            browsers={"A": self.browser}, account_states={"A": "verified"},
            shop_list=SimpleNamespace(currentItemChanged=Signal()),
            pages=SimpleNamespace(currentChanged=Signal(), currentWidget=lambda: self.browser),
            status=Mock(), page_probe_button=Mock(), _shop_context_blocked=lambda: False,
        )
        for name in ("_discard_page_probe", "_page_probe_snapshot", "_page_probe_done"):
            setattr(self.ui, name, MethodType(getattr(NativeReceptionUI, name), self.ui))
        self.timers = []
        self.patches = [
            patch("core.reception_page_adapters.build_probe_script", return_value="fake-read-only"),
            patch("core.reception_page_adapters.parse_probe", return_value={"fake": True}),
            patch("core.reception_page_adapters.diagnose", return_value={"ok": True, "lines": [], "blockers": []}),
            patch("core.reception_page_adapters.suggest_profile", return_value={"notes": []}),
            patch("core.reception_page_adapters.save_probe", return_value=Path("fake-result.json")),
            patch("PyQt6.QtWidgets.QMessageBox"),
            patch("ui.native_reception.QTimer.singleShot", side_effect=lambda _ms, fn: self.timers.append(fn)),
        ]
        mocks = [p.start() for p in self.patches]
        self.builder, self.saved, self.dialog = mocks[0], mocks[4], mocks[5]

    def tearDown(self):
        self.ui._discard_page_probe()
        for p in reversed(self.patches):
            p.stop()

    def start(self):
        NativeReceptionUI.probe_page_structure(self.ui)
        self.assertTrue(self.browser.callbacks)
        return self.browser.callbacks[-1]

    def assert_ignored(self, callback):
        callback({"from": "original-page"})
        self.saved.assert_not_called()
        self.dialog.assert_not_called()

    def test_store_switch_and_return_drops_old_result(self):
        callback = self.start()
        self.ui.current_session_id = "B"
        self.ui.shop_list.currentItemChanged.emit(None, None)
        self.ui.current_session_id = "A"
        self.assert_ignored(callback)

    def test_programmatic_page_switch_and_return_drops_old_result(self):
        callback = self.start()
        self.ui.pages.currentChanged.emit(1)
        self.ui.pages.currentChanged.emit(0)
        self.assert_ignored(callback)

    def test_visible_page_must_match_store_before_and_after_probe(self):
        # A selected store alone is insufficient if its browser is not the
        # actual visible page, even if a currentChanged signal is missed.
        self.ui.pages.currentWidget = lambda: object()
        NativeReceptionUI.probe_page_structure(self.ui)
        self.assertFalse(self.browser.callbacks)
        self.saved.assert_not_called()
        self.dialog.assert_not_called()

        self.ui.pages.currentWidget = lambda: self.browser
        callback = self.start()
        self.ui.pages.currentWidget = lambda: object()
        self.assert_ignored(callback)

    def test_real_qt_stack_rejects_a_different_visible_page(self):
        app = QApplication.instance() or QApplication([])
        stack = QStackedWidget()
        browser = QWidget()
        other = QWidget()
        browser._disposed = False
        browser._page_loading = False
        browser._zoom_generation = 4
        browser.current_route_kind = "chat_url"
        browser.page_state = Signal()
        browser.location_observed = Signal()
        browser.document = Page()
        browser.view = SimpleNamespace(page=lambda: browser.document)
        browser.callbacks = []
        browser.run_page_script = lambda _script, fn: browser.callbacks.append(fn) or True
        stack.addWidget(browser)
        stack.addWidget(other)
        self.ui.pages = stack
        self.ui.browsers["A"] = browser
        try:
            stack.setCurrentWidget(other)
            NativeReceptionUI.probe_page_structure(self.ui)
            self.assertFalse(browser.callbacks)
            stack.setCurrentWidget(browser)
            NativeReceptionUI.probe_page_structure(self.ui)
            self.assertEqual(len(browser.callbacks), 1)
            # Suppress the change signal to exercise the snapshot itself.
            stack.blockSignals(True)
            stack.setCurrentWidget(other)
            stack.blockSignals(False)
            self.assert_ignored(browser.callbacks[-1])

            # A queued JavaScript callback can arrive after its Qt browser
            # has been destroyed; it must not persist or display a result.
            stack.setCurrentWidget(browser)
            NativeReceptionUI.probe_page_structure(self.ui)
            callback = browser.callbacks[-1]
            sip.delete(browser)
            self.assert_ignored(callback)
        finally:
            self.ui._discard_page_probe()
            stack.close()
            stack.deleteLater()
            app.processEvents()

    def test_navigation_or_reload_then_return_drops_old_result(self):
        callback = self.start()
        self.browser.location_observed.emit("https://example.invalid/other")
        self.browser.location_observed.emit("https://example.invalid/chat")
        self.assert_ignored(callback)
        callback = self.start()
        self.browser.page_state.emit("loading", "fake")
        self.browser.page_state.emit("ready", "fake")
        self.assert_ignored(callback)

    def test_replaced_document_and_binding_change_drop_result(self):
        callback = self.start()
        self.browser.document = Page()
        self.assert_ignored(callback)
        callback = self.start()
        self.rows["A"]["user_id"] = "different-agent"
        self.assert_ignored(callback)

    def test_live_account_state_changes_drop_result_without_writing_or_dialog(self):
        for initial, changed in (("verified", "mismatch"), ("unverified", "verified")):
            with self.subTest(initial=initial, changed=changed):
                self.ui.account_states["A"] = initial
                callback = self.start()
                self.builder.assert_called_with("douyin", session_verified=initial == "verified")
                self.ui.account_states["A"] = changed
                callback({"from": "original-page"})
                self.saved.assert_not_called()
                self.dialog.assert_not_called()
                self.assertIsNone(self.ui._page_probe_request)

    def test_disposed_deleted_or_generation_change_drop_result(self):
        for change in (lambda: self.ui._deleting_sessions.add("A"),
                       lambda: setattr(self.browser, "_disposed", True),
                       lambda: setattr(self.browser, "_zoom_generation", 5)):
            with self.subTest(change=change):
                self.ui._deleting_sessions.clear()
                self.browser._disposed = False
                self.browser._zoom_generation = 4
                callback = self.start()
                change()
                self.assert_ignored(callback)

    def test_current_result_is_rendered_once_without_claiming_delivery(self):
        callback = self.start()
        callback({"from": "original-page"})
        callback({"from": "duplicate"})
        self.saved.assert_called_once()
        box = self.dialog.return_value
        box.exec.assert_called_once()
        head = box.setText.call_args.args[0]
        self.assertIn("已检测到页面结构", head)
        self.assertIn("消息接收和发送仍需平台验收", head)
        tip = self.ui.page_probe_button.setToolTip.call_args.args[0]
        for word in ("只读", "不证明", "实时消息接收", "发送", "送达", "实际验收"):
            self.assertIn(word, _PAGE_PROBE_GUIDANCE)
            self.assertIn(word, tip)
        self.assertEqual(json.loads(box.setDetailedText.call_args.args[0])["probe"], {"fake": True})
        self.assertFalse(self.ui.shop_list.currentItemChanged.slots)
        self.assertFalse(self.browser.page_state.slots)

    def test_missing_navigation_signal_fails_closed_without_running_script(self):
        self.browser.location_observed = None
        NativeReceptionUI.probe_page_structure(self.ui)
        self.assertEqual(self.browser.callbacks, [])
        self.assertIn("无法核验", self.ui.status.setText.call_args.args[0])

    def test_failed_new_attempt_also_retires_previous_request(self):
        callback = self.start()
        # The second attempt cannot establish a trustworthy document snapshot.
        self.browser._page_loading = True
        NativeReceptionUI.probe_page_structure(self.ui)
        self.browser._page_loading = False
        self.assert_ignored(callback)
        self.assertIsNone(self.ui._page_probe_request)
        self.assertFalse(self.browser.page_state.slots)

    def test_real_qt_signal_disconnects_after_invalidation(self):
        signals = QtSignals()
        self.ui.shop_list.currentItemChanged = signals.selected
        self.ui.pages.currentChanged = signals.page_changed
        self.browser.page_state = signals.page_state
        self.browser.location_observed = signals.location
        callback = self.start()
        signals.selected.emit(None, None)
        self.assert_ignored(callback)
        self.assertIsNone(self.ui._page_probe_request)
        # Repeated emissions and late callbacks must remain harmless after disconnect.
        signals.selected.emit(None, None)
        signals.page_state.emit("ready", "fake")
        self.assert_ignored(callback)

    def test_timeout_and_scheduling_failure_disconnect(self):
        callback = self.start()
        self.timers[-1]()
        self.assertIn("超时", self.ui.status.setText.call_args.args[0])
        self.assert_ignored(callback)
        self.browser.run_page_script = Mock(return_value=False)
        NativeReceptionUI.probe_page_structure(self.ui)
        self.assertIsNone(getattr(self.ui, "_page_probe_request", None))
        self.assertFalse(self.ui.shop_list.currentItemChanged.slots)
        self.assertFalse(self.browser.page_state.slots)

    def test_scheduler_exception_does_not_leave_connected_slots(self):
        self.browser.run_page_script = Mock(side_effect=RuntimeError("fake"))
        NativeReceptionUI.probe_page_structure(self.ui)
        self.assertIsNone(getattr(self.ui, "_page_probe_request", None))
        self.assertFalse(self.ui.shop_list.currentItemChanged.slots)
        self.assertFalse(self.browser.location_observed.slots)
        self.assertIn("未能启动", self.ui.status.setText.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
