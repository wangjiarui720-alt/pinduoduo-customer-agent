"""Real offscreen Qt stack visibility with isolated production UI handlers.

Only the modified methods are compiled from the actual classes. Business
constructors, DBs, platform pages, workers and account services are not loaded.
"""
import ast
import copy
import os
from pathlib import Path
import unittest
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6 import sip
from PyQt6.QtCore import QCoreApplication, QEvent, QTimer
from PyQt6.QtWidgets import QApplication, QFrame, QLineEdit, QListWidget, QStackedWidget, QVBoxLayout


ROOT = Path(__file__).resolve().parents[1]


def production_handlers(path, class_name, names):
    tree = ast.parse((ROOT / path).read_text(encoding="utf-8-sig"))
    original = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == class_name)
    methods = [copy.deepcopy(node) for node in original.body if isinstance(node, ast.FunctionDef) and node.name in names]
    if {node.name for node in methods} != set(names):
        raise AssertionError("production_refresh_handler_missing")
    fixture = ast.ClassDef(name=class_name, bases=[ast.Name(id="QFrame", ctx=ast.Load())],
        keywords=[], body=methods, decorator_list=[])
    namespace = {"QFrame": QFrame}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[fixture], type_ignores=[])), str(path), "exec"), namespace)
    return namespace[class_name]


Dashboard = production_handlers("ui/auto_reply/ui.py", "AutoReplyUI",
    ("showEvent", "_maybeLoadOnShow", "_refresh_ui_if_visible"))
Workspace = production_handlers("ui/customer_workspace.py", "CustomerWorkspaceUI",
    ("showEvent", "_refresh_records_if_visible"))


class HiddenReceptionRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.widgets = []
        self.timers = []

    def tearDown(self):
        self.cleanup_owned_qt_objects()

    def cleanup_owned_qt_objects(self):
        # processEvents alone does not guarantee delivery of DeferredDelete.
        # Keep the Python slots/views alive until their Qt senders are stopped,
        # disconnected and actually destroyed before another test pumps Qt.
        for timer, callback in self.timers:
            if not sip.isdeleted(timer):
                timer.stop()
                timer.timeout.disconnect(callback)
                timer.deleteLater()
        for widget in reversed(self.widgets):
            if not sip.isdeleted(widget):
                widget.hide()
                widget.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        for timer, _ in self.timers:
            self.assertTrue(sip.isdeleted(timer))
        for widget in self.widgets:
            self.assertTrue(sip.isdeleted(widget))
        self.timers.clear()
        self.widgets.clear()

    def periodic_timer(self, view, callback):
        timer = QTimer(view)
        timer.setInterval(5000)
        timer.timeout.connect(callback)
        self.timers.append((timer, callback))
        timer.start()
        return timer

    def dashboard(self, loaded=True):
        view = Dashboard()
        view._loaded_once = loaded
        for name in ("loadAccountsFromDB", "updateStats", "_sync_auto_reply_status",
                     "_refresh_heartbeat_summary", "_refresh_manual_review_badge"):
            setattr(view, name, Mock())
        self.widgets.append(view)
        return view

    def workspace(self):
        view = Workspace()
        view._load_recent_records = Mock()
        self.widgets.append(view)
        return view

    def stack(self, view):
        stack = QStackedWidget()
        stack.resize(480, 320)
        other = QFrame()
        stack.addWidget(other)
        stack.addWidget(view)
        self.widgets.append(stack)
        stack.show()
        self.app.processEvents()
        self.assertFalse(view.isVisible())
        return stack, other

    def test_hidden_dashboard_periodic_ui_reads_skip_then_show_catches_up_once(self):
        view = self.dashboard()
        stack, other = self.stack(view)
        timer = self.periodic_timer(view, lambda: view._refresh_ui_if_visible("stats"))
        for kind in ("stats", "status", "heartbeat", "review"):
            self.assertFalse(view._refresh_ui_if_visible(kind))
        timer.timeout.emit()
        view.updateStats.assert_not_called()
        stack.setCurrentWidget(view)
        self.app.processEvents()
        view.updateStats.assert_called_once_with()
        view._sync_auto_reply_status.assert_called_once_with()
        view._refresh_heartbeat_summary.assert_called_once_with()
        self.assertTrue(timer.isActive())
        self.assertEqual(timer.interval(), 5000)
        stack.setCurrentWidget(other)
        self.app.processEvents()
        timer.timeout.emit()
        view.updateStats.assert_called_once_with()
        self.assertTrue(timer.isActive())

    def test_first_dashboard_show_keeps_existing_one_time_account_loading(self):
        view = self.dashboard(loaded=False)
        stack, other = self.stack(view)
        stack.setCurrentWidget(view)
        self.app.processEvents()
        view.loadAccountsFromDB.assert_called_once_with()
        view.updateStats.assert_not_called()  # Original loading owns initial stats.
        stack.setCurrentWidget(other)
        stack.setCurrentWidget(view)
        self.app.processEvents()
        view.loadAccountsFromDB.assert_called_once_with()
        view.updateStats.assert_called_once_with()

    def test_workspace_hidden_polling_and_show_preserve_selection_scroll_and_draft(self):
        view = self.workspace()
        layout = QVBoxLayout(view)
        listing, draft = QListWidget(), QLineEdit("unsent draft")
        for i in range(60): listing.addItem(f"conversation-{i}")
        layout.addWidget(listing); layout.addWidget(draft)
        listing.setCurrentRow(24)
        stack, other = self.stack(view)
        timer = self.periodic_timer(view, view._refresh_records_if_visible)
        timer.timeout.emit()
        view._load_recent_records.assert_not_called()
        stack.setCurrentWidget(view)
        self.app.processEvents()
        view._load_recent_records.assert_called_once_with()
        listing.verticalScrollBar().setValue(17)
        scroll = listing.verticalScrollBar().value()
        snapshot = (listing.currentRow(), scroll, draft.text())
        stack.setCurrentWidget(other)
        self.app.processEvents()
        timer.timeout.emit()
        self.assertEqual((listing.currentRow(), listing.verticalScrollBar().value(), draft.text()), snapshot)
        stack.setCurrentWidget(view)
        self.app.processEvents()
        self.assertEqual(view._load_recent_records.call_count, 2)
        self.assertEqual((listing.currentRow(), listing.verticalScrollBar().value(), draft.text()), snapshot)
        self.assertTrue(timer.isActive())
        timer.timeout.emit()
        self.assertEqual(view._load_recent_records.call_count, 3)

    def test_deleted_qt_pages_and_unknown_visibility_do_not_start_refresh(self):
        for view, callback in ((self.dashboard(), lambda v: v._refresh_ui_if_visible("stats")),
                               (self.workspace(), lambda v: v._refresh_records_if_visible())):
            sip.delete(view)
            self.assertFalse(callback(view))
        target = type("NoVisibility", (), {"_load_recent_records": Mock()})()
        self.assertFalse(Workspace._refresh_records_if_visible(target))
        target._load_recent_records.assert_not_called()

    def test_explicit_refresh_functions_remain_available_while_hidden(self):
        view = self.workspace()
        self.assertFalse(view.isVisible())
        view._load_recent_records()
        view._load_recent_records.assert_called_once_with()
        dashboard = self.dashboard()
        dashboard.updateStats()
        dashboard.updateStats.assert_called_once_with()

    def test_fixture_cleanup_destroys_owned_timer_and_view_before_next_event_pump(self):
        view = self.dashboard()
        stack, _ = self.stack(view)
        calls = Mock()
        callback = lambda: (calls(), view._refresh_ui_if_visible("stats"))
        timer = self.periodic_timer(view, callback)
        timer.timeout.emit()
        calls.assert_called_once_with()
        self.cleanup_owned_qt_objects()
        self.assertTrue(sip.isdeleted(timer))
        self.assertTrue(sip.isdeleted(view))
        self.assertTrue(sip.isdeleted(stack))
        # The exact callable is still alive here; no sender survives to invoke
        # it during a later test's processEvents(). Cleanup is idempotent too.
        self.app.processEvents()
        self.cleanup_owned_qt_objects()
        calls.assert_called_once_with()

    def test_actual_timer_wiring_changes_only_ui_callbacks_not_worker_lifecycle(self):
        dashboard = (ROOT / "ui/auto_reply/ui.py").read_text(encoding="utf-8-sig")
        workspace = (ROOT / "ui/customer_workspace.py").read_text(encoding="utf-8-sig")
        for kind in ("stats", "status", "heartbeat"):
            self.assertIn(f'timeout.connect(lambda: self._refresh_ui_if_visible("{kind}"))', dashboard)
        self.assertIn("self._refresh_timer.timeout.connect(self._refresh_records_if_visible)", workspace)
        self.assertIn("self.health_timer.timeout.connect(self._log_runtime_health_snapshot)", dashboard)
        self.assertIn("self.auto_reply_watchdog.timeout.connect(self.start_all_silent)", dashboard)
        for path in ("ui/auto_reply/ui.py", "ui/customer_workspace.py"):
            tree = ast.parse((ROOT / path).read_text(encoding="utf-8-sig"))
            cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name in ("AutoReplyUI", "CustomerWorkspaceUI"))
            self.assertFalse(any(isinstance(n, ast.FunctionDef) and n.name == "hideEvent" for n in cls.body))


if __name__ == "__main__": unittest.main()
