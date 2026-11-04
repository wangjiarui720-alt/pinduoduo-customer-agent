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


if __name__ == "__main__":
    unittest.main()
