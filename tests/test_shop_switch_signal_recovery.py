"""Offline checks for editor signal state after a failed shop switch."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication
from tests import test_native_reception as fixtures


class ShopSwitchSignalRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.NativeReceptionTests.setUp(self)
        self.aid = self.a["session_id"]
        self.bid = self.b["session_id"]
        self.ui.open_session(self.aid)
        self.ui.source_text.setPlainText("old buyer question")
        self.ui.draft_text.setPlainText("old draft")
        self.ui.draft_states[self.bid] = {
            "revision": 0, "source": "other question", "draft": "other draft"
        }

    def tearDown(self):
        fixtures.NativeReceptionTests.tearDown(self)

    def _fail_one_restore(self, editor):
        original = editor.setPlainText
        calls = 0

        def fail_once(value):
            nonlocal calls
            calls += 1
            if calls == 1:
                raise RuntimeError("simulated editor restoration failure")
            return original(value)

        with patch.object(editor, "setPlainText", side_effect=fail_once):
            self.ui.open_session(self.bid)
        self.assertEqual(self.ui.current_session_id, self.aid)
        self.assertIs(self.ui.pages.currentWidget(), self.ui.browsers[self.aid])
        self.assertFalse(self.ui.source_text.signalsBlocked())
        self.assertFalse(self.ui.draft_text.signalsBlocked())

    def test_source_restore_error_does_not_silence_later_edits(self):
        self._fail_one_restore(self.ui.source_text)
        state = self.ui.draft_states[self.aid]
        revision = state["revision"]
        self.ui.source_text.setPlainText("new buyer question")
        self.assertEqual(state["revision"], revision + 1)
        self.assertEqual(state["source"], "new buyer question")
        self.assertTrue(state["draft_stale"])
        self.assertFalse(self.ui.copy_button.isEnabled())
        self.ui.open_session(self.bid)
        self.assertEqual(self.ui.draft_text.toPlainText(), "other draft")
        self.ui.open_session(self.aid)
        self.assertEqual(self.ui.source_text.toPlainText(), "new buyer question")
        self.assertFalse(self.ui.copy_button.isEnabled())

    def test_draft_restore_error_does_not_silence_later_edits(self):
        self._fail_one_restore(self.ui.draft_text)
        state = self.ui.draft_states[self.aid]
        revision = state["revision"]
        self.ui.draft_text.setPlainText("manually corrected draft")
        self.assertEqual(state["revision"], revision + 1)
        self.assertEqual(state["draft"], "manually corrected draft")
        self.assertFalse(state["draft_stale"])
        self.ui.open_session(self.bid)
        self.ui.open_session(self.aid)
        self.assertEqual(self.ui.draft_text.toPlainText(), "manually corrected draft")

    def test_restore_preserves_signal_states_that_were_already_blocked(self):
        self.ui.source_text.blockSignals(True)
        self.ui.draft_text.blockSignals(True)
        try:
            self.ui._restore_ai_state()
            self.assertTrue(self.ui.source_text.signalsBlocked())
            self.assertTrue(self.ui.draft_text.signalsBlocked())
            with patch.object(self.ui.source_text, "setPlainText", side_effect=RuntimeError("simulated")):
                with self.assertRaises(RuntimeError):
                    self.ui._restore_ai_state()
            self.assertTrue(self.ui.source_text.signalsBlocked())
            self.assertTrue(self.ui.draft_text.signalsBlocked())
            with patch.object(self.ui.draft_text, "setPlainText", side_effect=RuntimeError("simulated")):
                with self.assertRaises(RuntimeError):
                    self.ui._restore_ai_state()
            self.assertTrue(self.ui.source_text.signalsBlocked())
            self.assertTrue(self.ui.draft_text.signalsBlocked())
        finally:
            self.ui.source_text.blockSignals(False)
            self.ui.draft_text.blockSignals(False)


if __name__ == "__main__":
    unittest.main()
