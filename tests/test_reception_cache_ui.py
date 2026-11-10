"""Real native shell wiring with a passive fake observer; no WebEngine."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI


class PassiveObserver(QObject):
    status_changed = pyqtSignal(str, object)

    def __init__(self, host, *, autostart=False):
        super().__init__(host)
        self.states, self.invalidated, self.disposed = {}, [], False
        self.autostart = autostart

    def invalidate(self, sid):
        self.invalidated.append(sid)
        self.states.pop(sid, None)
        self.status_changed.emit(sid, {})

    def dispose(self):
        self.disposed = True


class ReceptionCacheUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["cache-ui-tests"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.dy = self.registry.create("douyin", "synthetic")
        self.pdd = self.registry.create("pinduoduo", "synthetic")
        self.ui = None

    def tearDown(self):
        if self.ui:
            self.ui.close()
            self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def create(self, enabled=False):
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
            import_legacy=False, enable_auto_reply=False, enable_identity_probe=False,
            enable_cache_observer=enabled)
        return self.ui

    def test_default_diagnostic_shell_does_not_start_cache_observer(self):
        with patch("ui.reception_cache_observer.ReadonlyCacheObserver", side_effect=AssertionError("must not start")):
            self.create()
            self.assertIsNone(self.ui.cache_observer)
            self.assertTrue(self.ui.cache_scope_label.isHidden())

    def test_empty_or_removed_current_shop_does_not_raise_in_observer_signal(self):
        with patch("ui.reception_cache_observer.ReadonlyCacheObserver", PassiveObserver):
            self.create(True)
        self.ui._restore_cache_status()
        self.assertIn("选择店铺", self.ui.cache_scope_label.text())
        self.ui.current_session_id = self.dy["session_id"]
        with patch.object(self.registry, "get", return_value=None):
            self.ui.cache_observer.status_changed.emit(self.ui.current_session_id, {})
        self.assertIn("选择店铺", self.ui.cache_scope_label.text())

    def test_continuation_displays_scan_progress_without_claiming_new_messages(self):
        with patch("ui.reception_cache_observer.ReadonlyCacheObserver", PassiveObserver):
            self.create(True)
        sid = self.dy["session_id"]
        self.ui.open_session(sid)
        state = {"status": "CACHE_PARTIAL", "can_schedule": False,
            "sampled_messages": 0, "cache_scan": {"persistent": True,
                "groups_target": 40, "groups_finished": 32, "finished": False}}
        self.ui.cache_observer.states[sid] = state
        self.ui.cache_observer.status_changed.emit(sid, state)
        self.assertIn("32/40", self.ui.cache_scope_label.text())
        self.assertIn("续读中", self.ui.cache_scope_label.text())
        self.assertFalse(self.ui.auto_reply_button.isChecked())
        state["cache_scan"].update(groups_finished=40, finished=True)
        state["truncated"] = True
        self.ui.cache_observer.status_changed.emit(sid, state)
        self.assertIn("40/40", self.ui.cache_scope_label.text())
        self.assertIn("本轮结束", self.ui.cache_scope_label.text())
        self.assertIn("部分读取", self.ui.cache_scope_label.text())
        self.assertNotIn("新消息", self.ui.cache_scope_label.text())
        self.assertNotIn("实时", self.ui.cache_scope_label.text())

    def test_opt_in_observes_without_arming_and_preserves_each_shop_draft(self):
        with patch("ui.reception_cache_observer.ReadonlyCacheObserver", PassiveObserver):
            self.create(True)
        observer = self.ui.cache_observer
        self.assertTrue(observer.autostart)
        sid = self.dy["session_id"]
        self.ui.open_session(sid)
        self.ui.source_text.setPlainText("synthetic draft remains")
        observer.states[sid] = {"status": "CACHE_PARTIAL", "total_groups": 21, "sampled_groups": 4, "sampled_messages": 16,
            "truncated": True, "can_schedule": False}
        observer.status_changed.emit(sid, observer.states[sid])
        self.assertIn("4/21", self.ui.cache_scope_label.text())
        self.assertIn("只读", self.ui.cache_scope_label.text())
        self.assertFalse(self.ui.auto_reply_button.isChecked())
        self.ui.open_session(self.pdd["session_id"])
        self.assertIn("此平台待接入", self.ui.cache_scope_label.text())
        self.ui.open_session(sid)
        self.assertEqual(self.ui.source_text.toPlainText(), "synthetic draft remains")
        self.assertIn("4/21", self.ui.cache_scope_label.text())
        # Native navigation may update MRU; observation itself never changes a
        # reply policy (create() defaults to True since 2026-11-10, so the
        # assertion proves the value was left untouched).
        self.assertTrue(self.registry.get(sid)["auto_reply_enabled"])
        self.assertTrue(self.registry.get(self.pdd["session_id"])["auto_reply_enabled"])
        self.ui._page_state_changed(sid, "loading", "synthetic loading")
        self.assertIn(sid, observer.invalidated)
        self.assertNotIn("4/21", self.ui.cache_scope_label.text())
        self.assertIsNone(self.ui.auto_controller)
        self.ui.dispose()
        self.assertTrue(observer.disposed)
        self.assertFalse(list(Path(self.folder.name).glob("*.sqlite3")))

