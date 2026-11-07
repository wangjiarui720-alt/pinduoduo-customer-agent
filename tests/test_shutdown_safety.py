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

    def test_sync_start_during_close_confirmation_blocks_before_pausing_reception(self):
        knowledge = Mock()
        knowledge._sync_is_busy.side_effect = [False, True]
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
                                 knowledge_view=Mock(_sync_is_busy=Mock(return_value=False)),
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


if __name__ == "__main__":
    unittest.main()
