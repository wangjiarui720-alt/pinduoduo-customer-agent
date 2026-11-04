import unittest

from core.reply_guard import ReplyFrequencyGuard


class ReplyGuardTests(unittest.TestCase):
    def test_duplicate_is_blocked(self):
        guard = ReplyFrequencyGuard(60)
        self.assertTrue(guard.allow("shop", "buyer", "你好"))
        self.assertFalse(guard.allow("shop", "buyer", "你好"))
        self.assertTrue(guard.allow("shop", "buyer", "另一条"))
        self.assertTrue(guard.allow("other", "buyer", "你好"))

    def test_clear(self):
        guard = ReplyFrequencyGuard(60)
        guard.allow("shop", "buyer", "你好")
        guard.clear()
        self.assertTrue(guard.allow("shop", "buyer", "你好"))

    def test_zero_interval_allows_repeated_messages(self):
        guard = ReplyFrequencyGuard(0)
        self.assertTrue(guard.allow("shop", "buyer", "你好"))
        self.assertTrue(guard.allow("shop", "buyer", "你好"))

    def test_forget_releases_failed_send_reservation(self):
        guard = ReplyFrequencyGuard(60)
        self.assertTrue(guard.allow("shop", "buyer", "你好"))
        guard.forget("shop", "buyer", "你好")
        self.assertTrue(guard.allow("shop", "buyer", "你好"))


if __name__ == "__main__":
    unittest.main()
