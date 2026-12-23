"""Read-only, isolated Qt tests; no account, database, network, or platform."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication, QDialog, QLabel, QListWidget, QPlainTextEdit, QPushButton, QScrollArea, QWidget
from ui.native_reception import NativeReceptionUI


def entry(key, timestamp, send_status="SENT", note=""):
    return {"key": key, "platform": "douyin", "sent_at": timestamp,
            "source_text": "买家 " + key, "reply_text": "回复 " + key,
            "send_status": send_status, "note": note}


class Host(QWidget):
    _build_risk_review_dialog = NativeReceptionUI._build_risk_review_dialog
    _suggest_review_keywords = staticmethod(NativeReceptionUI._suggest_review_keywords)

    def _refresh_risk_review_badge(self):
        pass

    def _open_review_rule_form(self, item, store):
        raise AssertionError("review dialog must never open the rule form")


class RiskReviewDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.records = [entry("a", 2), entry("b", 1, "SENT_UNVERIFIED", "赔付")]
        self.store = MagicMock()
        self.store.list_items.side_effect = lambda _: list(self.records)
        self.engine = MagicMock()
        self.engine.daily_stats.return_value = dict(count=0, total_cents=0, remaining_cents=0,
                                                    week_total_cents=0, pending_execute=0)
        self.patches = [patch("core.reception_risk_review.RiskReviewStore", return_value=self.store),
                        patch("core.reception_compensation.ReceptionCompensationEngine", return_value=self.engine)]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)
        self.host = Host()
        self.dialog = self.host._build_risk_review_dialog()
        self.addCleanup(self.dialog.close)
        self.addCleanup(self.host.close)
        self.listing = self.dialog.findChild(QListWidget)
        self.views = self.dialog.findChildren(QPlainTextEdit)
        self.status = self.dialog.findChild(QLabel, "riskReviewStatus")
        self.send_status = self.dialog.findChild(QLabel, "riskReviewSendStatus")
        self.done = self.dialog.findChild(QPushButton, "riskReviewDone")
        self.payout = self.dialog.findChild(QPushButton, "riskReviewPayout")
        self.rule = self.dialog.findChild(QPushButton, "riskReviewRule")
        self.refresh = self.dialog.findChild(QPushButton, "riskReviewRefresh")

    def test_closed_review_dialog_is_removed_before_next_open(self):
        for _ in range(2):
            with patch.object(QDialog, "exec", return_value=QDialog.DialogCode.Rejected):
                NativeReceptionUI._show_risk_reviews(self.host)
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            self.assertEqual(self.host.findChildren(QDialog, "riskReviewDialog"), [self.dialog])

    def test_statuses_and_empty_selection(self):
        for status, text in [("SENT", "记录为已发送"), ("SENT_UNVERIFIED", "待核验"),
                             ("ANSWER_PRESENT", "已有回复"), ("OTHER", "未知"), ("", "未知")]:
            self.records[0]["send_status"] = status
            self.refresh.click()
            self.assertIn(text, self.send_status.text())
        self.records.clear()
        self.refresh.click()
        self.assertEqual(self.views[0].toPlainText(), "")
        self.assertEqual(self.views[1].toPlainText(), "")
        self.assertIn("待核验", self.status.text())
        for button in (self.done, self.payout, self.rule):
            self.assertFalse(button.isEnabled())

    def test_open_from_reminder_selects_exact_record_and_clears_if_removed(self):
        dialog = self.host._build_risk_review_dialog(review_key="b")
        self.addCleanup(dialog.close)
        listing = dialog.findChild(QListWidget)
        views = dialog.findChildren(QPlainTextEdit)
        self.assertEqual(listing.currentRow(), 1)
        self.assertEqual(views[0].toPlainText(), "买家 b")
        self.records.pop()
        dialog.findChild(QPushButton, "riskReviewRefresh").click()
        self.assertEqual(listing.currentRow(), -1)
        self.assertEqual(views[0].toPlainText(), "")
        self.assertIn("记录已变化", dialog.findChild(QLabel, "riskReviewStatus").text())

    def test_all_review_actions_disabled_and_never_write(self):
        for row in range(self.listing.count()):
            self.listing.setCurrentRow(row)
            self.assertIn("服务待核验", self.status.text())
            for button in (self.done, self.payout, self.rule):
                self.assertFalse(button.isEnabled())
                button.click()
                # A programmatic signal emission is harmless too.
                button.clicked.emit()
        self.store.mark_done.assert_not_called()
        self.engine.mark_executed.assert_not_called()
        self.engine.daily_stats.assert_not_called()
        self.assertTrue(any("赔付统计待核验" in label.text() for label in self.dialog.findChildren(QLabel)))

    def test_refresh_selection_tracks_record_key(self):
        self.listing.setCurrentRow(1)
        self.records.insert(0, entry("c", 3))
        self.refresh.click()
        self.assertEqual(self.views[0].toPlainText(), "买家 b")
        self.assertEqual(self.views[1].toPlainText(), "回复 b")
        self.records[:] = [x for x in self.records if x["key"] != "b"]
        self.refresh.click()
        self.assertEqual(self.views[0].toPlainText(), "买家 c")
        self.assertEqual(self.views[1].toPlainText(), "回复 c")
        self.store.mark_done.assert_not_called()

    def test_load_exception_does_not_clear_or_claim_completion(self):
        self.store.list_items.side_effect = RuntimeError("read failed")
        self.refresh.click()
        self.assertIn("读取待复核记录失败", self.status.text())
        self.assertEqual(self.views[0].toPlainText(), "买家 a")
        self.assertEqual(self.listing.count(), 2)
        self.store.mark_done.assert_not_called()

    def test_duplicate_key_is_not_actionable(self):
        self.records.append(entry("a", 3, note="赔付"))
        self.refresh.click()
        self.assertIn("标识重复", self.status.text())
        for button in (self.done, self.payout, self.rule):
            self.assertFalse(button.isEnabled())
        self.store.mark_done.assert_not_called()

    def test_rule_form_callback_handles_unknown_save_exception(self):
        strategy = MagicMock()
        strategy.save_rule.side_effect = RuntimeError("write outcome unknown")

        def interact(form):
            save = form.findChild(QPushButton, "riskReviewRuleSave")
            save.click()
            self.assertFalse(save.isEnabled())
            self.assertTrue(any("未确认" in label.text() for label in form.findChildren(QLabel)))
            save.click()
            return 0

        with patch("core.reception_reply_strategies.ReceptionReplyStrategyStore", return_value=strategy), \
                patch.object(QDialog, "exec", interact):
            result = NativeReceptionUI._open_review_rule_form(self.host, self.records[0], self.store)
        self.assertIsNone(result)
        self.assertEqual(strategy.save_rule.call_count, 1)

    def test_screenshot_renders(self):
        self.dialog.show()
        self.app.processEvents()
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "risk_review.png"
            self.assertTrue(self.dialog.grab().save(str(image)))
            self.assertGreater(image.stat().st_size, 1000)

    def test_long_note_scrolls_without_displacing_status_or_refresh(self):
        self.records[0]["note"] = "等平台核对。\n" * 40
        self.dialog.resize(self.dialog.minimumSize())
        self.refresh.click()
        self.dialog.show()
        self.app.processEvents()
        note = self.dialog.findChild(QScrollArea)
        self.assertTrue(note.isVisible())
        self.assertGreater(note.verticalScrollBar().maximum(), 0)
        self.assertEqual(self.views[0].accessibleName(), "客户消息")
        self.assertEqual(self.views[1].accessibleName(), "回复内容")
        self.assertTrue(self.send_status.isVisible())
        self.assertTrue(self.dialog.rect().contains(self.refresh.geometry()))


if __name__ == "__main__":
    unittest.main()
