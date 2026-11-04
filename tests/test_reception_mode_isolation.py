"""Exercise default-mode/start/stop boundaries without Qt, DB or services."""
import ast
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock


ROOT = Path(__file__).resolve().parents[1]
TREE = ast.parse((ROOT / "ui/auto_reply/ui.py").read_text(encoding="utf-8-sig"))
UI_CLASS = next(node for node in TREE.body if isinstance(node, ast.ClassDef) and node.name == "AutoReplyUI")


def method(name, **namespace):
    node = next(node for node in UI_CLASS.body if isinstance(node, ast.FunctionDef) and node.name == name)
    exec(compile(ast.Module(body=[node], type_ignores=[]), "<auto-reply-mode>", "exec"), namespace)
    return namespace[name]


class FakeTimer:
    singleShot = Mock()

    def __init__(self, *_):
        self.timeout = SimpleNamespace(connect=Mock())
        self.start = Mock()


class ReceptionModeIsolationTests(unittest.TestCase):
    def test_default_watchdog_is_not_armed(self):
        ui = SimpleNamespace(**{name: Mock() for name in (
            "setupUI", "_maybeLoadOnShow", "updateStats", "_sync_auto_reply_status",
            "_refresh_heartbeat_summary", "_log_runtime_health_snapshot",
            "start_all_silent", "_refresh_manual_review_badge",
        )})
        init = method("__init__", QTimer=FakeTimer, get_logger=Mock(),
                      super=lambda: SimpleNamespace(__init__=Mock()))
        init(ui)
        self.assertFalse(ui._automatic_restore_enabled)
        ui.auto_reply_watchdog.start.assert_not_called()

    def test_legacy_recovery_requires_explicit_opt_in(self):
        ui = SimpleNamespace(**{name: Mock() for name in (
            "setupUI", "_maybeLoadOnShow", "updateStats", "_sync_auto_reply_status",
            "_refresh_heartbeat_summary", "_log_runtime_health_snapshot",
            "start_all_silent", "_refresh_manual_review_badge",
        )})
        init = method("__init__", QTimer=FakeTimer, get_logger=Mock(),
                      super=lambda: SimpleNamespace(__init__=Mock()))
        init(ui, automatic_restore=True)
        ui.auto_reply_watchdog.start.assert_called_once_with(180000)

    def test_silent_callbacks_do_not_read_accounts_or_start_senders_by_default(self):
        db = Mock()
        manager = Mock()
        silent = method("start_all_silent", db_manager=db, auto_reply_manager=manager)
        ui = SimpleNamespace(_automatic_restore_enabled=False,
                             accounts_data=[{"status": 1}], logger=Mock())
        for _ in range(3):
            self.assertEqual(silent(ui), 0)
        db.get_all_accounts_with_details.assert_not_called()
        manager.start_auto_reply.assert_not_called()

    def test_manual_single_start_remains_available(self):
        manager = Mock()
        manager.start_auto_reply.return_value = True
        start = method("_start_auto_reply", auto_reply_manager=manager, QMessageBox=Mock())
        ui = SimpleNamespace(_automatic_restore_enabled=False, logger=Mock(),
                             _connect_auto_reply_signals=Mock())
        card = Mock()
        account = {"status": 1, "username": "测试客服"}
        start(ui, account, card)
        manager.start_auto_reply.assert_called_once_with(account)
        card.setAutoReplyStatus.assert_called_once_with(True)

    def test_manual_stop_is_not_revived_by_silent_callback(self):
        manager = Mock()
        manager.stop_auto_reply.return_value = True
        stop = method("_stop_auto_reply", auto_reply_manager=manager, QMessageBox=Mock())
        silent = method("start_all_silent", auto_reply_manager=manager, db_manager=Mock())
        ui = SimpleNamespace(_automatic_restore_enabled=False, logger=Mock(), updateStats=Mock())
        account, card = {"status": 1, "username": "测试客服"}, Mock()
        stop(ui, account, card)
        self.assertEqual(silent(ui), 0)
        manager.stop_auto_reply.assert_called_once_with(account)
        manager.start_auto_reply.assert_not_called()
        card.setAutoReplyStatus.assert_called_once_with(False)

    def test_manual_confirmed_start_all_remains_available(self):
        manager = Mock()
        manager.is_running.return_value = False
        manager.start_auto_reply.return_value = True
        messages = Mock()
        messages.StandardButton = SimpleNamespace(Yes=1, No=0)
        messages.question.return_value = 1
        start = method("onStartAllAutoReply", auto_reply_manager=manager, QMessageBox=messages)
        account = {"status": 1, "username": "测试客服"}
        ui = SimpleNamespace(_automatic_restore_enabled=False, accounts_data=[account], logger=Mock(),
                             _shipping_policy_ready=lambda: True, _connect_auto_reply_signals=Mock(),
                             _update_all_cards_auto_reply_status=Mock(), updateStats=Mock())
        start(ui)
        messages.question.assert_called_once()
        manager.start_auto_reply.assert_called_once_with(account)

    def test_manual_confirmed_stop_all_remains_stopped(self):
        manager = Mock()
        manager.get_running_count.return_value = 1
        messages = Mock()
        messages.StandardButton = SimpleNamespace(Yes=1, No=0)
        messages.question.return_value = 1
        stop = method("stopAllAutoReply", auto_reply_manager=manager, QMessageBox=messages)
        silent = method("start_all_silent", auto_reply_manager=manager, db_manager=Mock())
        ui = SimpleNamespace(_automatic_restore_enabled=False, logger=Mock(),
                             _update_all_cards_auto_reply_status=Mock(), updateStats=Mock())
        stop(ui)
        self.assertEqual(silent(ui), 0)
        manager.stop_all.assert_called_once_with()
        manager.start_auto_reply.assert_not_called()

    def test_main_window_selects_native_mode_without_scheduling_legacy_sender(self):
        main = ast.parse((ROOT / "ui/main_ui.py").read_text(encoding="utf-8-sig"))
        lazy = next(node for node in ast.walk(main)
                    if isinstance(node, ast.FunctionDef) and node.name == "lazy_load_views")
        loader = next(node for node in ast.walk(main)
                      if isinstance(node, ast.FunctionDef) and node.name == "_load_views")
        self.assertTrue(any(isinstance(node, ast.Call) and
                            isinstance(node.func, ast.Attribute) and node.func.attr == "_load_views"
                            for node in ast.walk(lazy)))
        initializers = [node for node in ast.walk(loader) if isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Name) and node.func.id == "AutoReplyUI"]
        self.assertEqual(len(initializers), 1)
        self.assertTrue(any(keyword.arg == "automatic_restore" and
                            isinstance(keyword.value, ast.Constant) and keyword.value.value is False
                            for keyword in initializers[0].keywords))
        self.assertFalse(any(isinstance(node, ast.Attribute) and node.attr == "start_all_silent"
                             for method in (lazy, loader) for node in ast.walk(method)))


if __name__ == "__main__":
    unittest.main()
