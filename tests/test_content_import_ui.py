"""Exercise import and case controls against isolated data in the real Qt tab."""
import os
import unittest
from itertools import combinations
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox

from ui.Knowledge_ui import ContentImportTab


class ContentImportTabTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.shops = [
            SimpleNamespace(id=1, channel_id=8, shop_id="shop-a", shop_name="测试甲店"),
            SimpleNamespace(id=2, channel_id=8, shop_id="shop-b", shop_name="测试乙店"),
        ]
        self.cases = [
            SimpleNamespace(id=21, shop_id=2, title="发货时间", content="下单后两天发出。",
                            enabled=True, tags=None, created_at=None, updated_at=None),
            SimpleNamespace(id=22, shop_id=2, title="发货时间", content="下单后一天发出。",
                            enabled=False, tags=None, created_at=None, updated_at=None),
        ]
        self.service = Mock()
        self.service.get_all_shops.side_effect = lambda: self.shops[:]
        self.service.list_customer_service_with_disabled.side_effect = (
            lambda shop_id: self.cases[:] if shop_id == 2 else [])
        self.service.get_customer_service_by_id.side_effect = (
            lambda case_id: next((row for row in self.cases if row.id == case_id), None))
        self.service.batch_import_customer_service.return_value = (1, 0)
        self.service.update_customer_service.return_value = True
        self.service.delete_customer_service.return_value = True
        with patch("ui.Knowledge_ui.container.get", return_value=self.service):
            self.tab = ContentImportTab()
            self.tab.load_shops()
        self.addCleanup(self.tab.deleteLater)
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = Path(folder.name) / "问答.txt"
        self.file.write_text("买家：什么时候发货\n客服：付款后48小时内发出。\n", encoding="utf-8")
        self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(2))

    def choose_file(self, path):
        with patch("ui.Knowledge_ui.QFileDialog.getOpenFileName", return_value=(str(path), "")):
            self.tab.pick_btn.click()

    def test_refresh_preserves_the_previewed_shop_and_batch_uses_preview(self):
        cases_changed = Mock()
        self.tab.cases_changed.connect(cases_changed)
        self.choose_file(self.file)
        self.assertTrue(self.tab.import_btn.isEnabled())
        self.assertEqual(self.tab.preview_table.rowCount(), 1)
        self.assertIn(self.file.name, self.tab.status.text())
        self.assertIn("「测试乙店」的案例库", self.tab.status.text())
        self.tab.load_shops()
        self.assertEqual(self.tab.current_shop_db_id(), 2)
        self.assertTrue(self.tab.import_btn.isEnabled())
        self.file.write_text("买家：这款什么面料的\n客服：涤纶面料，挺括不易变形。\n", encoding="utf-8")
        self.tab.import_btn.click()
        self.service.batch_import_customer_service.assert_called_once_with(2, [{
            "title": "什么时候发货", "content": "付款后48小时内发出。", "tags": "售中,内容导入",
        }])
        self.assertFalse(self.tab.import_btn.isEnabled())
        self.assertIn("写入 1 条", self.tab.status.text())
        self.tab.refresh_btn.click()
        self.assertIn("写入 1 条", self.tab.status.text())
        self.assertIn("「测试乙店」", self.tab.status.text())
        cases_changed.assert_called_once_with((2, (8, "shop-b")))

    def test_preview_exposes_full_question_and_answer_as_plain_text(self):
        question = "<b>这款什么时候发货？</b>" * 30
        answer = "请核对付款时间。\n  下单后两天内发货。"
        parsed = SimpleNamespace(source=self.file.name, pairs=[{"title": question, "content": answer}], rejected={})
        with patch("core.content_import._parse_file", return_value=parsed):
            self.choose_file(self.file)
        document = QTextDocument()
        for column, original in enumerate((question, answer)):
            item = self.tab.preview_table.item(0, column)
            document.setHtml(item.toolTip())
            self.assertEqual(document.toPlainText(), original)
            self.assertEqual(item.data(Qt.ItemDataRole.AccessibleTextRole), original)

    def test_failed_new_file_clears_previous_preview_and_disarms_import(self):
        self.choose_file(self.file)
        self.assertEqual(self.tab.preview_table.rowCount(), 1)
        self.choose_file(self.file.with_name("missing.txt"))
        self.assertEqual(self.tab.preview_table.rowCount(), 0)
        self.assertFalse(self.tab.import_btn.isEnabled())
        self.tab.do_import()
        self.service.batch_import_customer_service.assert_not_called()

    def test_reassigned_shop_record_cannot_receive_an_older_preview(self):
        self.choose_file(self.file)
        self.shops[1].shop_id = "shop-rebound"
        self.tab.import_btn.click()
        self.service.batch_import_customer_service.assert_not_called()
        self.assertFalse(self.tab.import_btn.isEnabled())
        self.assertIn("店铺", self.tab.status.text())

    def test_old_parse_error_does_not_overwrite_preview_after_switching_shops(self):
        from core.content_import import _parse_file

        def parse_after_switch(path):
            self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(1))
            with patch('core.content_import._parse_file', wraps=_parse_file):
                self.choose_file(self.file)
            raise OSError("old shop parse failed")

        with patch('core.content_import._parse_file', side_effect=parse_after_switch):
            self.choose_file(self.file)
        self.assertEqual(self.tab.current_shop_db_id(), 1)
        self.assertTrue(self.tab.import_btn.isEnabled())
        self.assertIn("提取 1 组问答", self.tab.status.text())

    def test_shop_refresh_respects_selection_made_during_read(self):
        def read_shops():
            self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(1))
            return self.shops[:]

        self.service.get_all_shops.side_effect = read_shops
        self.assertTrue(self.tab.load_shops())
        self.assertEqual(self.tab.current_shop_db_id(), 1)
        self.assertEqual(self.tab.case_table.rowCount(), 0)

    def test_rebound_target_requires_explicit_selection_even_after_another_refresh(self):
        self.choose_file(self.file)
        self.shops[1].shop_id = "shop-b-rebound"
        for _ in range(2):
            self.assertTrue(self.tab.load_shops())
            self.assertIsNone(self.tab.current_shop_db_id())
            self.assertTrue(self.tab.shop_combo.isEnabled())
            self.assertFalse(self.tab.pick_btn.isEnabled())
            self.assertFalse(self.tab.import_btn.isEnabled())
            self.assertEqual(self.tab.preview_table.rowCount(), 0)
        self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(1))
        self.assertTrue(self.tab.pick_btn.isEnabled())
        self.assertFalse(self.tab.import_btn.isEnabled())

    def test_shop_read_failure_can_be_retried_without_losing_a_current_preview(self):
        self.choose_file(self.file)
        with patch.object(self.service, "get_all_shops", side_effect=RuntimeError("offline fixture")):
            self.tab.refresh_btn.click()
            self.assertFalse(self.tab.import_btn.isEnabled())
            self.assertIn("读取失败", self.tab.status.text())
            self.tab.do_import()
            self.service.batch_import_customer_service.assert_not_called()
        self.tab.refresh_btn.click()
        self.assertEqual(self.tab.current_shop_db_id(), 2)
        self.assertEqual(self.tab.preview_table.rowCount(), 1)
        self.assertTrue(self.tab.import_btn.isEnabled())

    def test_import_completion_keeps_new_shop_preview_and_reports_original_scope(self):
        self.choose_file(self.file)
        original_scope = self.tab._shop_scope()
        received = []
        self.tab.cases_changed.connect(received.append)

        def write_then_switch(shop_id, pairs):
            self.assertEqual(shop_id, 2)
            self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(1))
            self.choose_file(self.file)
            return 1, 0

        self.service.batch_import_customer_service.side_effect = write_then_switch
        self.tab.do_import()
        self.assertEqual(received, [original_scope])
        self.assertEqual(self.tab.current_shop_db_id(), 1)
        self.assertTrue(self.tab.import_btn.isEnabled())
        self.assertIn("提取 1 组问答", self.tab.status.text())
        self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(2))
        self.assertIn("「测试乙店」", self.tab.status.text())
        self.assertIn("写入 1 条", self.tab.status.text())
        self.assertFalse(self.tab.import_btn.isEnabled())

    def test_unknown_import_result_keeps_the_preview_visible_and_blocks_a_retry(self):
        self.choose_file(self.file)
        self.service.batch_import_customer_service.side_effect = RuntimeError("uncertain fixture")
        self.tab.import_btn.click()
        self.assertIn("导入结果待核验", self.tab.status.text())
        self.assertEqual(self.tab.preview_table.rowCount(), 1)
        self.assertFalse(self.tab.import_btn.isEnabled())
        self.tab.refresh_btn.click()
        self.assertIn("导入结果待核验", self.tab.status.text())
        self.assertFalse(self.tab.import_btn.isEnabled())
        self.tab.do_import()
        self.service.batch_import_customer_service.assert_called_once()
        self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(1))
        self.assertNotIn("导入结果待核验", self.tab.status.text())
        self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(2))
        self.assertIn("导入结果待核验", self.tab.status.text())
        self.assertFalse(self.tab.import_btn.isEnabled())
        self.shops[1].shop_id = "replacement-shop"
        self.tab.refresh_btn.click()
        self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(2))
        self.assertNotIn("导入结果待核验", self.tab.status.text())

    def test_delete_requires_confirmation_and_keeps_original_case_scope(self):
        self.tab.case_table.selectRow(1)
        with patch("ui.Knowledge_ui.QMessageBox.question", return_value=QMessageBox.StandardButton.No) as ask:
            self.tab.delete_btn.click()
        ask.assert_called_once()
        self.service.delete_customer_service.assert_not_called()

        def switch_shop(*_args):
            self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(1))
            return QMessageBox.StandardButton.Yes

        with patch("ui.Knowledge_ui.QMessageBox.question", side_effect=switch_shop):
            self.tab.delete_btn.click()
        self.service.delete_customer_service.assert_not_called()

    def test_case_toggle_result_does_not_replace_new_shop_status(self):
        self.tab.case_table.selectRow(0)
        original_scope = self.tab._shop_scope()
        received = []
        self.tab.cases_changed.connect(received.append)

        def write_then_switch(*args, **kwargs):
            self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(1))
            self.choose_file(self.file)
            return True

        self.service.update_customer_service.side_effect = write_then_switch
        self.tab.toggle_selected_case()
        self.assertEqual(received, [original_scope])
        self.assertIn("提取 1 组问答", self.tab.status.text())

    def test_case_controls_use_row_identity_even_with_duplicate_titles(self):
        self.tab.case_table.selectRow(1)
        self.assertEqual(self.tab.toggle_btn.text(), "启用")
        self.tab.toggle_btn.click()
        self.service.update_customer_service.assert_called_once_with(22, enabled=True)
        self.tab.case_table.selectRow(1)
        with patch("ui.Knowledge_ui.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes):
            self.tab.delete_btn.click()
        self.service.delete_customer_service.assert_called_once_with(22)

    def test_older_read_failure_does_not_replace_new_shop_case_count(self):
        def read_cases(shop_id):
            if shop_id == 2:
                self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(1))
                raise OSError("previous shop read failed")
            return []

        self.service.list_customer_service_with_disabled.side_effect = read_cases
        self.tab.load_cases()
        self.assertEqual(self.tab.current_shop_db_id(), 1)
        self.assertEqual(self.tab.case_count.text(), "本店暂无已入库案例。")
        self.assertEqual(self.tab.case_table.rowCount(), 0)
        self.assertTrue(self.tab.case_table.isEnabled())

    def test_case_refresh_preserves_selection_by_id_after_reordering(self):
        self.tab.case_table.selectRow(0)
        self.cases.reverse()
        self.tab.load_cases()
        self.assertEqual(self.tab.case_table.currentRow(), 1)
        self.assertEqual(self.tab._selected_case_id(), 21)
        self.cases.pop()
        self.tab.load_cases()
        self.assertIsNone(self.tab._selected_case_id())
        self.assertFalse(self.tab.delete_btn.isEnabled())

    def test_case_refresh_preserves_scroll_only_for_current_shop(self):
        fixture = vars(self.cases[0])
        self.cases[:] = [SimpleNamespace(**{**fixture, 'id': index + 100}) for index in range(60)]
        self.tab.resize(500, 500)
        self.tab.show()
        self.tab.load_cases()
        QTest.qWait(20)
        scroll = self.tab.case_table.verticalScrollBar()
        self.assertGreater(scroll.maximum(), 12)
        scroll.setValue(12)
        self.tab.load_cases()
        self.assertEqual(scroll.value(), 12)
        self.tab.shop_combo.setCurrentIndex(self.tab.shop_combo.findData(1))
        self.assertEqual(scroll.value(), 0)

    def test_case_count_does_not_count_unknown_status_as_enabled(self):
        self.cases[1].enabled = "unknown"
        self.tab.load_cases()
        self.assertEqual(self.tab.case_count.text(), "共 2 条（启用 1，待核验 1）")
        self.assertEqual(self.tab.case_table.item(1, 2).text(), "待核验")

    def test_same_name_shops_have_distinct_labels_and_keep_the_selected_id(self):
        self.shops[0].shop_name = self.shops[1].shop_name = "<b>同名店</b>"
        self.tab.load_shops()
        combo = self.tab.shop_combo
        self.assertIn("shop-a", combo.itemText(combo.findData(1)))
        self.assertIn("shop-b", combo.itemText(combo.findData(2)))
        self.assertEqual(self.tab.current_shop_db_id(), 2)
        document = QTextDocument()
        for shop_id in (2, 1):
            combo.setCurrentIndex(combo.findData(shop_id))
            document.setHtml(combo.toolTip())
            self.assertEqual(document.toPlainText(), combo.currentText())
            self.assertEqual(combo.accessibleDescription(), combo.currentText())

    def test_narrow_toolbar_keeps_all_actions_in_the_view(self):
        self.tab.setFixedSize(320, 560)
        self.tab.show()
        QTest.qWait(20)
        controls = (self.tab.shop_combo, self.tab.pick_btn, self.tab.import_btn, self.tab.refresh_btn)
        for button in controls:
            self.assertTrue(button.isVisible())
            self.assertTrue(self.tab.rect().contains(button.geometry()))
        for left, right in combinations(controls, 2):
            self.assertFalse(left.geometry().intersects(right.geometry()))
        count = self.tab.case_count
        self.assertGreaterEqual(count.width(), self.tab.width() - 8)
        self.assertGreater(count.y(), self.tab.delete_btn.geometry().bottom())


if __name__ == "__main__":
    unittest.main()
