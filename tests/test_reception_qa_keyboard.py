"""Real Qt shortcut events with a fake page and temporary official binding.

No NativeReceptionUI, WebEngine profile, live account, permit or main loop.
"""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeySequence, QShortcut
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QPushButton, QWidget

from scripts import run_reception_auto_reply_test as qa
from tests import test_run_reception_auto_reply_test as fixtures


class QaKeyboardShortcutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.QaSdkPinnedConversationTests.setUpClass()
        cls.app = fixtures.QaSdkPinnedConversationTests.app

    def setUp(self):
        self.case = fixtures.QaSdkPinnedConversationTests(
            "test_sdk_panel_disables_native_persistent_toggle_and_exposes_only_explicit_pin_and_stop")
        self.case.setUp()
        self.addCleanup(self.case.tearDown)
        self.consume_patch = patch.object(qa, "consume_permit", wraps=qa.consume_permit)
        self.consume = self.consume_patch.start()
        self.addCleanup(self.consume_patch.stop)
        self.host, self.controller = self.case.host, self.case.controller
        qa.add_qa_review(self.host, fixtures.CANDIDATE, send_protocol="native_sdk_v1")
        self.start = self.host.findChild(QPushButton, "qa-lock-current-test-conversation")
        self.host.resize(1000, 700)
        self.host.show()
        self.activate(self.host)

    def activate(self, window):
        window.activateWindow()
        window.setFocus()
        self.app.processEvents()
        QTest.qWait(10)
        self.assertIs(self.app.activeWindow(), window)

    def press_lock(self, widget=None):
        QTest.keyClick(widget or self.host, Qt.Key.Key_L,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
        self.app.processEvents()

    def assert_read_only(self):
        self.case.assert_no_attempt()
        self.consume.assert_not_called()
        self.assertTrue(all(call[0] == "snapshot" for call in self.case.transport.calls))

    def test_shortcut_only_requests_read_then_valid_frame_baselines_and_cannot_relock(self):
        shortcuts = [shortcut for shortcut in self.host.findChildren(QShortcut)
                     if shortcut.key().toString(QKeySequence.SequenceFormat.PortableText) == "Ctrl+Alt+L"]
        self.assertEqual(len(shortcuts), 1)
        self.assertEqual(shortcuts[0].context(), Qt.ShortcutContext.WindowShortcut)
        self.assertFalse(self.controller.is_enabled(self.case.sid))
        self.press_lock()
        self.assertEqual(self.controller.qa_pin_requests, 1)
        self.assertEqual(len(self.case.transport.calls), 1)
        self.assertEqual(self.case.transport.calls[0],
                         ("snapshot", self.case.sid, self.case.browser.view.page()))
        self.assertIsNotNone(self.controller._qa_pin_pending)
        self.assertFalse(self.start.isEnabled())
        self.assertFalse(self.controller.is_enabled(self.case.sid))
        self.assertIsNone(self.case.engine._context_pin)
        self.assert_read_only()
        self.press_lock()  # The existing disabled button must absorb this request.
        self.assertEqual(self.controller.qa_pin_requests, 1)
        self.assertEqual(len(self.case.transport.calls), 1)

        self.case.transport.respond(self.case.sid, self.case.raw())
        self.assertTrue(self.controller.is_enabled(self.case.sid))
        self.assertFalse(self.controller.core._states[self.case.sid].baseline_needed)
        self.assertIsNotNone(self.case.engine._context_pin)
        self.assertFalse(self.start.isEnabled())
        self.assert_read_only()  # The old exact marker is baseline, never replayed.
        requests, calls = self.controller.qa_pin_requests, len(self.case.transport.calls)
        self.press_lock()
        self.assertEqual(self.controller.qa_pin_requests, requests)
        self.assertEqual(len(self.case.transport.calls), calls)
        self.assert_read_only()

    def test_invalid_frames_remain_unarmed_with_zero_permit_model_and_send_actions(self):
        for invalid in ({"at_latest": False}, {"render_pending": True}, {"account_identity_verified": False}):
            with self.subTest(invalid=invalid):
                before = self.controller.qa_pin_requests
                self.press_lock()
                self.assertEqual(self.controller.qa_pin_requests, before + 1)
                raw = self.case.raw()
                raw.update(invalid)
                self.case.transport.respond(self.case.sid, raw)
                self.assertFalse(self.controller.is_enabled(self.case.sid))
                self.assertIsNone(self.case.engine._context_pin)
                self.assertEqual(self.controller.qa_pin_phase, "rejected")
                self.assertTrue(self.start.isEnabled())
                self.assert_read_only()

    def test_window_shortcut_does_not_lock_from_another_active_window(self):
        other = QWidget()
        self.addCleanup(other.deleteLater)
        self.addCleanup(other.close)
        other.resize(300, 200)
        other.show()
        self.activate(other)
        self.press_lock(other)
        self.assertEqual(self.controller.qa_pin_requests, 0)
        self.assertEqual(self.case.transport.calls, [])
        self.assert_read_only()
        self.activate(self.host)
        self.press_lock()
        self.assertEqual(self.controller.qa_pin_requests, 1)
        self.assertFalse(self.controller.is_enabled(self.case.sid))
        self.assert_read_only()


if __name__ == "__main__":
    unittest.main()
