import os
from pathlib import Path
import subprocess
import sys
from textwrap import dedent
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ui.auto_reply.manager import AutoReplyManager
from ui.main_ui import MainWindow


class _FakeThread:
    def __init__(self):
        self.stopped = False
        self.waited = 0
        self.finished = False

    def is_running(self):
        return True

    def stop(self):
        self.stopped = True

    def wait(self, timeout):
        self.waited = timeout
        self.finished = True

    def isRunning(self):
        return not self.finished

    def isFinished(self):
        return self.finished


class ShutdownSafetyTests(unittest.TestCase):
    def test_stop_all_uses_snapshot_and_waits_for_threads(self):
        manager = AutoReplyManager()
        first, second = _FakeThread(), _FakeThread()
        manager.running_accounts = {"one": first, "two": second}

        manager.stop_all()

        self.assertTrue(first.stopped)
        self.assertTrue(second.stopped)
        self.assertEqual(first.waited, 5000)
        self.assertEqual(second.waited, 5000)
        self.assertEqual(manager.running_accounts, {})

    def test_main_window_close_stops_reply_manager_before_accepting(self):
        target = SimpleNamespace(logger=Mock(), _startup_timer=Mock())
        event = Mock()
        with patch("ui.auto_reply.manager.auto_reply_manager") as manager:
            manager.stop_all.side_effect = lambda: self.assertFalse(event.accept.called)
            MainWindow.closeEvent(target, event)

        target._startup_timer.stop.assert_called_once_with()
        self.assertTrue(target._closing)
        manager.stop_all.assert_called_once_with()
        event.accept.assert_called_once_with()

    def test_application_close_finishes_qt_loop_with_an_auxiliary_window(self):
        program = dedent("""
            from types import SimpleNamespace
            from unittest.mock import Mock, patch
            from PyQt6.QtCore import QTimer
            from PyQt6.QtWidgets import QApplication, QWidget
            from ui.main_ui import MainWindow

            class Root(QWidget):
                closeEvent = MainWindow.closeEvent

            app = QApplication([])
            root = Root()
            root.logger = Mock()
            root._startup_timer = Mock()
            root.native_reception_view = SimpleNamespace(workers=[],
                _confirm_embedded_setup_close=lambda: True,
                pause_native_auto=lambda: None, dispose=lambda: True)
            auxiliary = QWidget()
            app.main_window = root
            root.show()
            auxiliary.show()
            with patch("ui.auto_reply.manager.auto_reply_manager") as manager:
                manager.get_running_count.return_value = 0
                QTimer.singleShot(0, root.close)
                QTimer.singleShot(800, lambda: app.exit(23))
                result = app.exec()
                manager.stop_all.assert_called_once_with()
            assert result == 0, (result, auxiliary.isVisible())
            assert not root.isVisible()
        """)
        result = subprocess.run([sys.executable, "-X", "utf8", "-c", program],
            cwd=Path(__file__).resolve().parents[1],
            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
            timeout=45, capture_output=True, text=True, encoding="utf-8", errors="replace")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_incomplete_legacy_shutdown_does_not_request_application_quit(self):
        target = SimpleNamespace(logger=Mock(), _startup_timer=Mock())
        app = SimpleNamespace(main_window=target, quit=Mock())
        event = Mock()
        with (patch("ui.auto_reply.manager.auto_reply_manager") as manager,
              patch("ui.main_ui.QApplication.instance", return_value=app),
              patch("ui.main_ui.QTimer.singleShot") as defer):
            manager.get_running_count.return_value = 1
            MainWindow.closeEvent(target, event)
        event.accept.assert_called_once_with()
        defer.assert_not_called()

    def test_sync_start_during_close_confirmation_blocks_before_pausing_reception(self):
        knowledge = Mock()
        knowledge._sync_is_busy.side_effect = [False, True]
        knowledge._learning_is_busy.return_value = False
        reception = Mock(workers=[])
        reception._confirm_embedded_setup_close.return_value = True
        target = SimpleNamespace(logger=Mock(), _startup_timer=Mock(),
                                 knowledge_view=knowledge, native_reception_view=reception,
                                 _closing=False)
        event = Mock()
        with patch('ui.main_ui.InfoBar.warning') as warning:
            MainWindow.closeEvent(target, event)
        event.ignore.assert_called_once_with()
        event.accept.assert_not_called()
        reception.pause_native_auto.assert_not_called()
        target._startup_timer.stop.assert_not_called()
        self.assertFalse(target._closing)
        warning.assert_called_once()

    def test_nested_close_during_confirmation_does_not_pause_reception(self):
        target = SimpleNamespace(logger=Mock(), _startup_timer=Mock(),
                                 knowledge_view=Mock(_sync_is_busy=Mock(return_value=False),
                                                     _learning_is_busy=Mock(return_value=False)),
                                 _closing=False)
        reception = Mock(workers=[])
        target.native_reception_view = reception
        nested = Mock()
        def confirm():
            MainWindow.closeEvent(target, nested)
            return False
        reception._confirm_embedded_setup_close.side_effect = confirm
        event = Mock()
        MainWindow.closeEvent(target, event)
        nested.ignore.assert_called_once()
        event.ignore.assert_called_once()
        reception.pause_native_auto.assert_not_called()
        self.assertFalse(target._closing)

    def test_unknown_sync_state_blocks_and_expired_notice_can_reappear(self):
        target = SimpleNamespace(logger=Mock(), _startup_timer=Mock(), _closing=False,
                                 knowledge_view=Mock(_sync_is_busy=Mock(return_value=None)))
        event = Mock()
        with patch('ui.main_ui.InfoBar.warning') as warning:
            warning.return_value.isVisible.return_value = True
            MainWindow.closeEvent(target, event)
            MainWindow.closeEvent(target, event)
            warning.assert_called_once()
            warning.return_value.isVisible.return_value = False
            MainWindow.closeEvent(target, event)
            self.assertEqual(warning.call_count, 2)
        self.assertEqual(event.ignore.call_count, 3)
        self.assertFalse(target._closing)

    def test_running_draft_cancels_close_state_without_disposing(self):
        worker = Mock(isRunning=Mock(return_value=True))
        reception = Mock(workers=[worker])
        reception._confirm_embedded_setup_close.return_value = True
        target = SimpleNamespace(logger=Mock(), _startup_timer=Mock(), _closing=False,
                                 knowledge_view=Mock(_sync_is_busy=Mock(return_value=False),
                                                     _learning_is_busy=Mock(return_value=False)),
                                 native_reception_view=reception)
        event = Mock()
        with patch('ui.main_ui.InfoBar.warning') as warning:
            MainWindow.closeEvent(target, event)
        event.ignore.assert_called_once_with()
        event.accept.assert_not_called()
        self.assertFalse(target._closing)
        reception.pause_native_auto.assert_not_called()
        target._startup_timer.stop.assert_not_called()
        reception.dispose.assert_not_called()
        self.assertIn('稍后关闭', reception.status.setText.call_args.args[0])
        self.assertIn('草稿', warning.call_args.kwargs['content'])

    def test_draft_close_notice_is_not_duplicated_and_can_reappear(self):
        reception = Mock(workers=[Mock(isRunning=Mock(return_value=True))])
        reception._confirm_embedded_setup_close.return_value = True
        target = SimpleNamespace(logger=Mock(), _startup_timer=Mock(), _closing=False,
                                 knowledge_view=Mock(_sync_is_busy=Mock(return_value=False),
                                                     _learning_is_busy=Mock(return_value=False)),
                                 native_reception_view=reception)
        event = Mock()
        with patch('ui.main_ui.InfoBar.warning') as warning:
            warning.return_value.isVisible.return_value = True
            MainWindow.closeEvent(target, event)
            MainWindow.closeEvent(target, event)
            warning.assert_called_once()
            warning.return_value.isVisible.return_value = False
            MainWindow.closeEvent(target, event)
            self.assertEqual(warning.call_count, 2)
        reception.pause_native_auto.assert_not_called()

    def test_draft_started_during_pause_still_defers_shutdown(self):
        worker = Mock(isRunning=Mock(side_effect=[False, True]))
        reception = Mock(workers=[worker])
        reception._confirm_embedded_setup_close.return_value = True
        target = SimpleNamespace(logger=Mock(), _startup_timer=Mock(), _closing=False,
                                 knowledge_view=Mock(_sync_is_busy=Mock(return_value=False),
                                                     _learning_is_busy=Mock(return_value=False)),
                                 native_reception_view=reception)
        event = Mock()
        with patch('ui.main_ui.InfoBar.warning') as warning:
            MainWindow.closeEvent(target, event)
        event.ignore.assert_called_once_with()
        reception.pause_native_auto.assert_called_once_with()
        reception.dispose.assert_not_called()
        self.assertFalse(target._closing)
        self.assertIn('接待状态', reception.status.setText.call_args.args[0])
        self.assertIn('核对', warning.call_args.kwargs['content'])

    def test_running_product_learning_blocks_before_reception_pause(self):
        knowledge = SimpleNamespace(_sync_is_busy=Mock(return_value=False),
                                    _learning_is_busy=Mock(return_value=True))
        reception = Mock(workers=[])
        target = SimpleNamespace(logger=Mock(), _startup_timer=Mock(), _closing=False,
                                 knowledge_view=knowledge, native_reception_view=reception)
        event = Mock()
        with patch('ui.main_ui.InfoBar.warning') as warning:
            MainWindow.closeEvent(target, event)
        event.ignore.assert_called_once_with()
        reception.pause_native_auto.assert_not_called()
        target._startup_timer.stop.assert_not_called()
        self.assertIn('学习', warning.call_args.kwargs['content'])

    def test_pause_exception_keeps_window_open_and_reports_unknown(self):
        reception = Mock(workers=[])
        reception._confirm_embedded_setup_close.return_value = True
        reception.pause_native_auto.side_effect = RuntimeError('simulated error')
        target = SimpleNamespace(logger=Mock(), _startup_timer=Mock(), _closing=False,
                                 knowledge_view=Mock(_sync_is_busy=Mock(return_value=False),
                                                     _learning_is_busy=Mock(return_value=False)),
                                 native_reception_view=reception)
        event = Mock()
        with patch('ui.main_ui.InfoBar.warning') as warning:
            MainWindow.closeEvent(target, event)
        event.ignore.assert_called_once_with()
        event.accept.assert_not_called()
        reception.dispose.assert_not_called()
        self.assertFalse(target._closing)
        self.assertIn('核对', warning.call_args.kwargs['content'])


if __name__ == "__main__":
    unittest.main()
