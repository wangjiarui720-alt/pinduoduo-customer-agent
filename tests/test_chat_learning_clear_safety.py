"""Verify the UI never clears a different shop after a confirmation prompt."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch
from PyQt6.QtWidgets import QMessageBox
from ui.chat_learning_ui import ChatLearningUI


class ChatLearningClearSafetyTests(unittest.TestCase):
    def setUp(self):
        self.combo = Mock()
        self.combo.currentData.return_value = "shop-one"
        self.combo.currentText.return_value = "同名店铺"
        self.combo.count.return_value = 2
        self.combo.itemData.side_effect = [None, "shop-one"] * 10
        self.page = SimpleNamespace(current_shop_key="shop-one", shop_combo=self.combo,
                                    service=Mock(), load_records=Mock())
        self.page._has_unique_shop_key = lambda key: ChatLearningUI._has_unique_shop_key(self.page, key)

    def test_switch_during_confirmation_cancels_without_clearing(self):
        def switch(*args):
            self.page.current_shop_key = "shop-two"
            self.combo.currentData.return_value = "shop-two"
            return QMessageBox.StandardButton.Yes
        with patch("ui.chat_learning_ui.QMessageBox.question", side_effect=switch) as question, \
                patch("ui.chat_learning_ui.QMessageBox.warning") as warning:
            ChatLearningUI.clear_records(self.page)
        self.assertIn("shop-one", question.call_args.args[2])
        warning.assert_called_once()
        self.page.service.clear_records.assert_not_called()
        self.page.load_records.assert_not_called()

    def test_combo_identity_change_is_also_rejected(self):
        def change(*args):
            self.combo.currentData.return_value = "shop-two"
            return QMessageBox.StandardButton.Yes
        with patch("ui.chat_learning_ui.QMessageBox.question", side_effect=change), \
                patch("ui.chat_learning_ui.QMessageBox.warning"):
            ChatLearningUI.clear_records(self.page)
        self.page.service.clear_records.assert_not_called()

    def test_confirmation_shows_literal_shop_label_and_rejects_renamed_target(self):
        self.combo.currentText.return_value = "<b>演示店</b>"

        def rename(*args):
            self.assertIn("&lt;b&gt;演示店&lt;/b&gt;", args[2])
            self.combo.currentText.return_value = "已更名的店铺"
            return QMessageBox.StandardButton.Yes

        with patch("ui.chat_learning_ui.QMessageBox.question", side_effect=rename), \
                patch("ui.chat_learning_ui.QMessageBox.warning") as warning:
            ChatLearningUI.clear_records(self.page)
        warning.assert_called_once()
        self.page.service.clear_records.assert_not_called()

    def test_confirmed_unchanged_target_uses_captured_key(self):
        self.page.service.clear_records.return_value = 3
        with patch("ui.chat_learning_ui.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
                patch("ui.chat_learning_ui.QMessageBox.information"):
            ChatLearningUI.clear_records(self.page)
        self.page.service.clear_records.assert_called_once_with("shop-one")
        self.page.load_records.assert_called_once()

    def test_cancel_or_initial_mismatch_never_clears(self):
        with patch("ui.chat_learning_ui.QMessageBox.question", return_value=QMessageBox.StandardButton.No):
            ChatLearningUI.clear_records(self.page)
        self.combo.currentData.return_value = "shop-two"
        with patch("ui.chat_learning_ui.QMessageBox.question") as question:
            ChatLearningUI.clear_records(self.page)
        question.assert_not_called()
        self.page.service.clear_records.assert_not_called()

    def test_duplicate_shop_key_never_clears_ambiguous_records(self):
        self.combo.count.return_value = 3
        self.combo.itemData.side_effect = [None, "shop-one", "shop-one"]
        with patch("ui.chat_learning_ui.QMessageBox.question") as question, \
                patch("ui.chat_learning_ui.QMessageBox.warning") as warning:
            ChatLearningUI.clear_records(self.page)
        question.assert_not_called()
        warning.assert_called_once()
        self.page.service.clear_records.assert_not_called()

    def test_zero_or_unknown_clear_result_is_not_reported_as_success(self):
        for result in (0, None):
            with self.subTest(result=result):
                self.page.service.clear_records.return_value = result
                with patch("ui.chat_learning_ui.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
                        patch("ui.chat_learning_ui.QMessageBox.information") as success, \
                        patch("ui.chat_learning_ui.QMessageBox.warning") as warning:
                    ChatLearningUI.clear_records(self.page)
                success.assert_not_called()
                self.assertIn("结果待核实", warning.call_args.args[1])


if __name__ == "__main__":
    unittest.main()
