"""Isolated layout checks for the chat-learning toolbar."""
import os
import unittest
from datetime import datetime
from types import SimpleNamespace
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
            ("ui.chat_learning_ui.container.is_registered", {"return_value": True}),
            ("ui.chat_learning_ui.container.get", {}),
            ("ui.chat_learning_ui.ChatLearningUI._load_auto_pref", {"return_value": False}),
            ("ui.chat_learning_ui.ChatLearningUI._save_auto_pref", {"return_value": True}),
            ("ui.chat_learning_ui.ChatLearningUI.learn_from_records", {}),
            ("ui.chat_learning_ui.ChatLearningUI.clear_records", {}),
        ):
            active = patch(name, **kwargs)
            mocked = active.start()
            self.addCleanup(active.stop)
            if name.endswith("container.get"): self.knowledge = mocked
            if name.endswith("_save_auto_pref"): self.save_pref = mocked
            if name.endswith("learn_from_records"): self.learn = mocked
            if name.endswith("clear_records"): self.clear = mocked
        self.host = QWidget()
        self.host.setFixedSize(480, 400)
        self.page = ChatLearningUI(self.host)
        self.assertIs(self.page.knowledge_service, self.knowledge.return_value)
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
        self.assertEqual(self.page.shop_combo.itemText(1), "同名演示店 · one")
        self.assertEqual(self.page.shop_combo.itemText(2), "同名演示店 · two")
        self.assertEqual(self.page.shop_combo.itemData(1), "one")
        self.assertEqual(self.page.shop_combo.itemData(2), "two")
        self.assertEqual(self.page.current_shop_key, "one")
        self.records.list_records.assert_called_with(limit=1000, shop_key="one", strict=True)
        self.page.shop_combo.setCurrentIndex(2)
        self.assertEqual(self.page.current_shop_key, "two")
        self.assertEqual(self.page.shop_combo.toolTip(), "同名演示店 · two")
        self.records.list_records.assert_called_with(limit=1000, shop_key="two", strict=True)
        self.page.learn_btn.click()
        self.page.clear_btn.click()
        self.learn.assert_called_once()
        self.clear.assert_called_once()
        self.page.shop_combo.setCurrentIndex(0)
        self.assertIsNone(self.page.current_shop_key)
        self.assertFalse(self.page.clear_btn.isEnabled())
        self.assertIn("唯一标识", self.page.clear_btn.toolTip())
        self.page.clear_btn.click()
        self.clear.assert_called_once()
        self.page.auto_learn_switch.setChecked(True)
        self.save_pref.assert_called_once_with(True)

    def test_narrow_record_columns_prioritize_message_and_preserve_selection(self):
        table = self.page.table
        table.setRowCount(1)
        table.setItem(0, 4, QTableWidgetItem("示例咨询"))
        table.selectRow(0)
        before = self.records.list_records.call_count
        for width, first_three in ((320, (3, 4, 5)), (800, (0, 1, 2)), (320, (3, 4, 5))):
            with self.subTest(width=width):
                self.host.setFixedSize(width, 430)
                self.page.setGeometry(0, 0, width, 430)
                self.app.processEvents()
                header = table.horizontalHeader()
                self.assertEqual(tuple(header.logicalIndex(i) for i in range(3)), first_three)
                self.assertFalse(any(header.isSectionHidden(i) for i in range(6)))
                self.assertIn(table.item(0, 4), table.selectedItems())
                if width == 320:
                    self.assertLess(table.columnViewportPosition(4), table.viewport().width())
                    bar = table.horizontalScrollBar()
                    self.assertGreater(bar.maximum(), 0)
                    self.assertGreaterEqual(table.columnWidth(4), 120)
                    self.assertIn("横向滚动", table.accessibleDescription())
                    bar.setValue(bar.maximum())
                    self.assertGreaterEqual(table.columnViewportPosition(1), 0)
                    self.assertLess(table.columnViewportPosition(1), table.viewport().width())
                else:
                    self.assertEqual(table.accessibleDescription(), "")
        self.assertEqual(self.records.list_records.call_count, before)

    def test_narrow_all_shop_records_show_shop_before_message(self):
        self.host.setFixedSize(320, 430)
        self.page.setGeometry(0, 0, 320, 430)
        self.page.shop_combo.setCurrentIndex(0)
        self.app.processEvents()
        table = self.page.table
        header = table.horizontalHeader()
        self.assertEqual([header.logicalIndex(i) for i in range(2)], [1, 4])
        for column in (1, 4):
            self.assertLessEqual(table.columnViewportPosition(column) + table.columnWidth(column),
                                 table.viewport().width())
        self.page.shop_combo.setCurrentIndex(1)
        self.assertEqual([header.logicalIndex(i) for i in range(2)], [3, 4])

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
        self.assertIn("店铺列表读取失败", self.page.clear_btn.accessibleDescription())
        self.records.get_shop_keys.side_effect = None
        self.page.refresh_btn.click()
        self.assertTrue(self.page.shop_combo.isEnabled())
        self.assertTrue(self.page.learn_btn.isEnabled())
        self.assertIn("本店知识库", self.page.learn_btn.accessibleDescription())
        self.page.shop_combo.setCurrentIndex(2)
        self.assertEqual(self.page.current_shop_key, "two")
        self.records.list_records.assert_called_with(limit=1000, shop_key="two", strict=True)
        self.learn.assert_not_called()
        self.clear.assert_not_called()

    def test_chat_record_processing_marker_does_not_claim_knowledge_import(self):
        self.records.list_records.return_value = [
            SimpleNamespace(id=index, created_at=datetime(2026, 1, 1), shop_name="演示店",
                            shop_key="one", customer_uid="fixture", role=role,
                            content="演示回复", is_learned=flag)
            for index, (flag, role) in enumerate(((True, "assistant"), (False, "human"), (None, "unknown")), 1)
        ]
        self.page.load_records()
        marker = self.page.table.horizontalHeaderItem(5)
        self.assertEqual(marker.text(), "处理标记")
        self.assertIn("是否入库请在案例库中核对", marker.toolTip())
        self.assertEqual([self.page.table.item(i, 5).text() for i in range(3)],
                         ["已标记", "未标记", "待核验"])
        self.assertEqual([self.page.table.item(i, 3).text() for i in range(3)],
                         ["客服", "人工", "待核验"])

        self.page.table.setCurrentCell(0, 0)
        self.records.list_records.return_value.reverse()
        self.page.load_records()
        self.assertEqual(self.page.table.currentRow(), 2)

    def test_all_shops_and_ambiguous_store_keys_disable_manual_learning(self):
        self.page.shop_combo.setCurrentIndex(0)
        self.assertFalse(self.page.learn_btn.isEnabled())
        self.assertIn('唯一标识', self.page.learn_btn.accessibleDescription())
        self.page.shop_combo.setCurrentIndex(1)
        self.assertTrue(self.page.learn_btn.isEnabled())
        self.page.shop_combo.addItem('另一平台同编号', userData=self.page.current_shop_key)
        self.page.load_records()
        self.assertIn("编号重复", self.page.clear_btn.toolTip())
        self.assertFalse(self.page.learn_btn.isEnabled())
        self.learn.assert_not_called()

    def test_refresh_preserves_shop_selection_and_never_falls_into_another_shop(self):
        self.page.shop_combo.setCurrentIndex(2)
        self.records.get_shop_keys.return_value = [('two', '重新命名'), ('one', '另一个店')]
        self.records.list_records.reset_mock()
        self.page.refresh_btn.click()
        self.assertEqual(self.page.shop_combo.currentText(), '重新命名')
        self.assertEqual(self.page.current_shop_key, 'two')
        self.records.list_records.assert_called_once_with(limit=1000, shop_key='two', strict=True)

        self.records.get_shop_keys.side_effect = OSError('offline')
        self.page.refresh_btn.click()
        self.assertFalse(self.page.learn_btn.isEnabled())
        self.records.get_shop_keys.side_effect = None
        self.page.refresh_btn.click()
        self.assertEqual(self.page.current_shop_key, 'two')

        self.records.get_shop_keys.return_value = [('one', '只剩另一家店')]
        self.page.refresh_btn.click()
        self.assertIsNone(self.page.current_shop_key)
        self.assertEqual(self.page.shop_combo.currentText(), '全部店铺')
        self.assertFalse(self.page.learn_btn.isEnabled())
        self.records.list_records.assert_called_with(limit=1000, shop_key=None, strict=True)

    def test_record_load_failure_never_keeps_previous_shop_rows(self):
        self.assertEqual(self.page.load_status.text(), "当前范围暂无聊天记录。")
        self.page.table.setRowCount(1)
        self.page.table.setItem(0, 4, QTableWidgetItem("旧店记录"))
        self.records.list_records.side_effect = RuntimeError("模拟读取失败")
        self.page.shop_combo.setCurrentIndex(2)
        self.assertEqual(self.page.current_shop_key, "two")
        self.assertEqual(self.page.table.rowCount(), 0)
        self.assertIn("聊天记录读取失败", self.page.load_status.text())
        self.assertIn("聊天记录读取失败", self.page.learn_btn.accessibleDescription())
        self.assertFalse(self.page.learn_btn.isEnabled())
        self.assertFalse(self.page.clear_btn.isEnabled())
        self.records.list_records.side_effect = None
        self.page.refresh_btn.click()
        self.assertEqual(self.page.load_status.text(), "当前范围暂无聊天记录。")
        self.assertTrue(self.page.load_status.isVisible())
        self.assertTrue(self.page.learn_btn.isEnabled())
        self.assertTrue(self.page.clear_btn.isEnabled())


if __name__ == "__main__":
    unittest.main()
