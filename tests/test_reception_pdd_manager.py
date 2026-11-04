import unittest
from unittest.mock import patch

from ui.auto_reply.manager import AutoReplyManager


class Signal:
    def __init__(self):
        self.callbacks = []
    def connect(self, callback):
        self.callbacks.append(callback)
    def emit(self, *args):
        for callback in self.callbacks:
            callback(*args)


class Thread:
    def __init__(self, account, *, channel_factory=None):
        self.account_data = account
        self.channel_factory = channel_factory
        self.connection_success, self.connection_failed, self.finished = Signal(), Signal(), Signal()
        self.running = False
        self.stop_succeeds = True
    def start(self):
        self.running = True
    def stop(self):
        if self.stop_succeeds:
            self.running = False
    def isRunning(self):
        return self.running
    def wait(self, timeout):
        return not self.running


class ManagerIdentityTests(unittest.TestCase):
    def setUp(self):
        self.manager = AutoReplyManager()
        self.a = {"channel_name": "pinduoduo", "shop_id": "shop-A", "user_id": "operator-A", "username": "same name"}
        self.patch = patch("ui.auto_reply.manager.AutoReplyThread", Thread)
        self.patch.start()
        self.addCleanup(self.patch.stop)

    def test_same_display_name_two_accounts_have_independent_workers(self):
        b = dict(self.a, user_id="operator-B")
        self.assertTrue(self.manager.start_auto_reply(self.a))
        self.assertTrue(self.manager.start_auto_reply(b))
        self.assertIsNot(self.manager.get_thread(self.a), self.manager.get_thread(b))

    def test_renaming_cannot_duplicate_same_official_account(self):
        self.assertTrue(self.manager.start_auto_reply(self.a))
        self.assertFalse(self.manager.start_auto_reply(dict(self.a, username="renamed")))
        self.assertEqual(len(self.manager.running_accounts), 1)

    def test_legacy_and_strict_modes_cannot_coexist_for_one_account(self):
        self.assertTrue(self.manager.start_auto_reply(self.a))
        self.assertFalse(self.manager.start_auto_reply(self.a, channel_factory=lambda: None, mode="pdd_native_strict_v1"))
        self.assertEqual(self.manager.get_thread(self.a).reception_mode, "legacy")

    def test_strict_channel_factory_is_injected_without_changing_old_default(self):
        factory = lambda: None
        self.assertTrue(self.manager.start_auto_reply(self.a, channel_factory=factory, mode="pdd_native_strict_v1"))
        thread = self.manager.get_thread(self.a)
        self.assertIs(thread.channel_factory, factory)
        self.assertEqual(thread.reception_mode, "pdd_native_strict_v1")

    def test_old_generation_finished_signal_cannot_remove_replacement(self):
        self.manager.start_auto_reply(self.a)
        old = self.manager.get_thread(self.a)
        self.manager.stop_auto_reply(self.a)
        self.manager.start_auto_reply(self.a)
        current = self.manager.get_thread(self.a)
        old.finished.emit()
        self.assertIs(self.manager.get_thread(self.a), current)

    def test_stop_timeout_retains_worker_ownership_and_blocks_restart(self):
        self.manager.start_auto_reply(self.a)
        current = self.manager.get_thread(self.a)
        current.stop_succeeds = False
        self.assertFalse(self.manager.stop_auto_reply(self.a))
        self.assertIs(self.manager.get_thread(self.a), current)
        self.assertFalse(self.manager.start_auto_reply(self.a))


if __name__ == "__main__":
    unittest.main()
