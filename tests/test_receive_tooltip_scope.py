"""The unverified-send hint must not assert other stores' readiness."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests import test_reception_reconnect_ui as fixtures


class ReceiveTooltipScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ReconnectNativeIntentTests.setUpClass()

    def setUp(self):
        self.fixture = fixtures.ReconnectNativeIntentTests(
            "test_pending_confirmation_is_not_presented_as_terminal_unknown_or_delivered")
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()

    def test_other_store_readiness_is_not_claimed_on_unverified_send(self):
        f = self.fixture
        f.controller.has_unverified_dispatch.return_value = True
        for other_phase in ("OFF", "BLOCKED"):
            with self.subTest(other_phase=other_phase):
                f.fleet.rows[f.other].update(phase=other_phase, enabled=False, ready=False)
                f.ui._restore_auto_controls()
                self.assertFalse(f.ui.auto_reply_button.isEnabled())
                self.assertEqual(f.ui.auto_reply_button.text(), "本店待核验")
                hint = f.ui.auto_reply_button.toolTip()
                self.assertIn("其他店铺", hint)
                self.assertIn("分别核对", hint)
                self.assertNotIn("正常启动", hint)
                self.assertIn("核对平台，避免重复发送", hint)
                self.assertNotIn("不会重发", hint)
                self.assertEqual(f.calls, [])
                self.assertEqual(f.ui.current_session_id, f.sid)
                self.assertEqual(f.ui.draft_text.toPlainText(), "尚未发送草稿")


if __name__ == "__main__":
    unittest.main()
