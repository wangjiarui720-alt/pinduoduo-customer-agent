"""Isolated layout checks for the chat-learning toolbar."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QPoint, QRect
from PyQt6.QtWidgets import QApplication, QWidget, QTableWidgetItem
from ui.chat_learning_ui import ChatLearningUI


class ChatLearningCompactTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.records_patch = patch("ui.chat_learning_ui.ChatRecordService")
        self.records = self.records_patch.start().return_value
        self.records.get_shop_keys.return_value = [("one", "同名演示店"), ("two", "同名演示店")]
        self.records.list_records.return_value = []
        self.addCleanup(self.records_patch.stop)
        for name, kwargs in (
            ("ui.chat_learning_ui.KnowledgeService", {}),
            ("ui.chat_learning_ui.ChatLearningUI._load_auto_pref", {"return_value": False}),
            ("ui.chat_learning_ui.ChatLearningUI._save_auto_pref", {}),
            ("ui.chat_learning_ui.ChatLearningUI.learn_from_records", {}),
            ("ui.chat_learning_ui.ChatLearningUI.clear_records", {}),
        ):
            active = patch(name, **kwargs)
            mocked = active.start()
            self.addCleanup(active.stop)
            if name.endswith("_save_auto_pref"): self.save_pref = mocked
            if name.endswith("learn_from_records"): self.learn = mocked
            if name.endswith("clear_records"): self.clear = mocked
        self.host = QWidget()
        self.host.setFixedSize(480, 400)
        self.page = ChatLearningUI(self.host)
        self.page.setGeometry(0, 0, 480, 400)
        self.host.show()
        self.app.processEvents()

    def tearDown(self):
        self.page.auto_learn_timer.stop()
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()

    def test_buttons_do_not_overlap_or_leave_page_in_small_and_wide_viewports(self):
        for width, height in ((320, 400), (480, 400), (800, 600), (320, 400)):
            with self.subTest(width=width):
                self.host.setFixedSize(width, height)
                self.page.setGeometry(0, 0, width, height)
                self.app.processEvents()
                widgets = (self.page.shop_combo, self.page.refresh_btn, self.page.learn_btn,
                           self.page.auto_learn_switch, self.page.clear_btn)
                rects = [QRect(widget.mapTo(self.host, QPoint()), widget.size()) for widget in widgets]
                for widget, rect in zip(widgets, rects):
                    self.assertTrue(widget.isVisible())
                    self.assertTrue(self.host.rect().contains(rect))
                    self.assertGreaterEqual(widget.width(), widget.sizeHint().width() - 3)
                for i, first in enumerate(rects):
                    for second in rects[i + 1:]:
                        self.assertFalse(first.intersects(second))
                self.assertGreaterEqual(self.page.table.height(), 70)
        self.save_pref.assert_not_called()
        self.learn.assert_not_called()
        self.clear.assert_not_called()

    def test_shop_selection_and_existing_action_signals_are_preserved(self):
        self.assertEqual(self.page.shop_combo.itemText(1), self.page.shop_combo.itemText(2))
        self.assertEqual(self.page.shop_combo.itemData(1), "one")
        self.assertEqual(self.page.shop_combo.itemData(2), "two")
        self.assertEqual(self.page.current_shop_key, "one")
        self.records.list_records.assert_called_with(limit=1000, shop_key="one", strict=True)
        self.page.shop_combo.setCurrentIndex(2)
        self.assertEqual(self.page.current_shop_key, "two")
        self.assertEqual(self.page.shop_combo.toolTip(), "同名演示店")
        self.records.list_records.assert_called_with(limit=1000, shop_key="two", strict=True)
        self.page.learn_btn.click()
        self.page.clear_btn.click()
        self.learn.assert_called_once()
        self.clear.assert_called_once()
        self.page.auto_learn_switch.setChecked(True)
        self.save_pref.assert_called_once_with(True)

    def test_shop_list_error_resets_identity_and_refresh_recovers(self):
        self.page.table.setRowCount(1)
        self.page.table.setItem(0, 4, QTableWidgetItem("旧店记录"))
        self.records.get_shop_keys.side_effect = RuntimeError("模拟读取失败")
        self.assertFalse(self.page.load_shops())
        self.assertFalse(self.page.shop_combo.signalsBlocked())
        self.assertIsNone(self.page.current_shop_key)
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertFalse(self.page.learn_btn.isEnabled())
        self.assertFalse(self.page.clear_btn.isEnabled())
        self.assertIn("读取失败", self.page.load_status.text())
        self.records.get_shop_keys.side_effect = None
        self.page.refresh_btn.click()
        self.assertTrue(self.page.shop_combo.isEnabled())
        self.assertTrue(self.page.learn_btn.isEnabled())
        self.page.shop_combo.setCurrentIndex(2)
        self.assertEqual(self.page.current_shop_key, "two")
        self.records.list_records.assert_called_with(limit=1000, shop_key="two", strict=True)
        self.learn.assert_not_called()
        self.clear.assert_not_called()

    def test_record_load_failure_never_keeps_previous_shop_rows(self):
        self.page.table.setRowCount(1)
        self.page.table.setItem(0, 4, QTableWidgetItem("旧店记录"))
        self.records.list_records.side_effect = RuntimeError("模拟读取失败")
        self.page.shop_combo.setCurrentIndex(2)
        self.assertEqual(self.page.current_shop_key, "two")
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertIn("聊天记录读取失败", self.page.load_status.text())
        self.assertFalse(self.page.learn_btn.isEnabled())
        self.assertFalse(self.page.clear_btn.isEnabled())
        self.records.list_records.side_effect = None
        self.page.refresh_btn.click()
        self.assertTrue(self.page.learn_btn.isEnabled())
        self.assertTrue(self.page.clear_btn.isEnabled())


if __name__ == "__main__":
    unittest.main()
