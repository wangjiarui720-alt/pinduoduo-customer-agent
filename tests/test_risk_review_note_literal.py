"""Risk-review notes must be displayed as literal text using fake records."""
import os
import unittest
from unittest.mock import MagicMock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QLabel, QListWidget, QWidget
from ui.native_reception import NativeReceptionUI


class _Host(QWidget):
    _build_risk_review_dialog = NativeReceptionUI._build_risk_review_dialog

    def _refresh_risk_review_badge(self):
        pass


class RiskReviewLiteralNoteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_special_characters_and_newlines_remain_literal(self):
        note = '<b>处理提示</b> &amp; 原文\n请核对 <img src="x">'
        store = MagicMock()
        store.list_items.return_value = [{
            "key": "fake-note", "platform": "douyin", "sent_at": 1,
            "source_text": "假消息", "reply_text": "假回复",
            "send_status": "SENT_UNVERIFIED", "note": note,
        }]
        host = _Host()
        self.addCleanup(host.close)
        with patch("core.reception_risk_review.RiskReviewStore", return_value=store):
            dialog = host._build_risk_review_dialog()
        self.addCleanup(dialog.close)
        dialog.resize(520, 420)
        dialog.show()
        self.app.processEvents()
        listing = dialog.findChild(QListWidget)
        self.assertEqual(listing.count(), 1)
        note_labels = [label for label in dialog.findChildren(QLabel) if label.text() == note]
        self.assertEqual(len(note_labels), 1)
        self.assertTrue(note_labels[0].isVisible())
        self.assertEqual(note_labels[0].textFormat(), Qt.TextFormat.PlainText)
        self.assertIn("待核验", dialog.findChild(QLabel, "riskReviewSendStatus").text())
        store.mark_done.assert_not_called()


if __name__ == "__main__":
    unittest.main()
