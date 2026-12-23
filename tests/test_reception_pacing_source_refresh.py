"""Shop-source refresh uses isolated shops and never writes on its own."""
import copy
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.reception_reply_timing import DEFAULT_TIMING, ReceptionReplyTimingError
from ui.reception_pacing_ui import ReceptionPacingUI


class PacingSourceRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.a, self.b, self.c = ('douyin', '101'), ('pinduoduo', '102'), ('douyin', '103')
        self.rows = [self.row(self.a, 'A'), self.row(self.b, 'B')]
        self.values = {scope: dict(DEFAULT_TIMING, fallback_text=f'{scope[1]} 已保存')
                       for scope in (self.a, self.b, self.c)}
        self.store = Mock()
        self.store.get.side_effect = lambda p, s: copy.deepcopy(self.values[(p, s)])
        self.store.save.side_effect = lambda p, s, values: copy.deepcopy(values)
        self.lister = Mock(side_effect=lambda: copy.deepcopy(self.rows))
        self.load = patch('ui.reception_pacing_ui.load_handoff_policy',
                          return_value={'risk_handoff': True, 'risk_words': []})
        self.write = patch('ui.reception_pacing_ui.save_handoff_policy')
        self.load.start()
        self.global_save = self.write.start()
        self.page = ReceptionPacingUI(timing_store=self.store, shop_lister=self.lister)

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        self.write.stop()
        self.load.stop()

    @staticmethod
    def row(scope, name):
        return {'platform': scope[0], 'shop_id': scope[1], 'display_name': name}

    def index(self, scope):
        return next(i for i in range(self.page.shop_combo.count())
                    if self.page.shop_combo.itemData(i) == scope)

    def test_reopen_refreshes_new_shop_without_disturbing_draft_or_focus(self):
        page = self.page
        page.show()
        self.app.processEvents()
        self.assertEqual(self.lister.call_count, 2)  # first visit refreshes startup data
        page.fallback_text.setPlainText('  原始草稿  ')
        page.risk_words.setPlainText('全局草稿')
        page.fallback_text.setFocus()
        cursor = page.fallback_text.textCursor()
        cursor.setPosition(2)
        cursor.setPosition(5, cursor.MoveMode.KeepAnchor)
        page.fallback_text.setTextCursor(cursor)
        self.app.processEvents()
        self.assertTrue(page.fallback_text.hasFocus())
        self.rows.append(self.row(self.c, 'C'))
        self.assertTrue(page._load_shops())
        self.assertTrue(page.fallback_text.hasFocus())
        page.hide()
        page.show()
        self.app.processEvents()
        self.assertEqual(self.lister.call_count, 4)
        self.assertEqual(self.index(self.c), 2)
        self.assertEqual(page._current_shop(), self.a)
        self.assertEqual(page.fallback_text.toPlainText(), '  原始草稿  ')
        self.assertEqual(page.risk_words.toPlainText(), '全局草稿')
        self.assertEqual(page.fallback_text.textCursor().selectedText(), '原始草')
        self.store.save.assert_not_called()
        self.global_save.assert_not_called()

    def test_shop_added_after_construction_is_visible_on_first_visit(self):
        page = self.page
        page.fallback_text.setPlainText('A 草稿')
        self.rows.append(self.row(self.c, 'C'))
        page.show()
        self.app.processEvents()
        self.assertEqual(self.index(self.c), 2)
        self.assertEqual(page._current_shop(), self.a)
        self.assertEqual(page.fallback_text.toPlainText(), 'A 草稿')
        self.store.save.assert_not_called()
        self.global_save.assert_not_called()

    def test_failed_refresh_retains_scope_and_allows_only_explicit_global_save(self):
        page = self.page
        page.fallback_text.setPlainText('A 未保存')
        self.lister.side_effect = RuntimeError('offline')
        page.refresh_shops_button.click()
        self.assertEqual(page._current_shop(), self.a)
        self.assertEqual(page.shop_combo.count(), 2)
        self.assertEqual(page.fallback_text.toPlainText(), 'A 未保存')
        self.assertIn('读取失败', page.shop_source_status.text())
        self.assertEqual(page.save_button.text(), '仅保存高风险设置')
        self.assertIn("仅保存全局高风险设置", page.save_button.accessibleDescription())
        self.assertFalse(page.save())
        self.global_save.assert_called_once()
        self.store.save.assert_not_called()
        self.assertIn('节奏设置未改动', page.status.text())
        self.assertIn('请刷新店铺列表', page.status.text())
        self.lister.side_effect = lambda: copy.deepcopy(self.rows)
        self.assertTrue(page._load_shops())
        self.assertEqual(page.save_button.text(), '保存设置')
        self.assertEqual(page.fallback_text.toPlainText(), 'A 未保存')

    def test_footer_retries_a_failed_shop_list_without_discarding_either_draft(self):
        page = self.page
        page.resize(320, 600)
        page.show()
        page.fallback_text.setPlainText('A 未保存')
        page.risk_words.setPlainText('全局未保存')
        self.lister.side_effect = RuntimeError('offline')
        page.refresh_shops_button.click()
        self.app.processEvents()
        self.assertTrue(page.reload_button.isVisible())
        self.assertEqual(page.reload_button.text(), '刷新店铺列表')
        self.assertIn('保留全局与本店草稿', page.reload_button.accessibleDescription())
        self.assertIn('店铺来源读取失败', page.timing_read_notice.text())
        self.assertEqual(page.save_button.text(), '仅保存高风险设置')

        self.rows.append(self.row(self.c, 'C'))
        self.lister.side_effect = lambda: copy.deepcopy(self.rows)
        page.reload_button.click()
        self.assertEqual(page._current_shop(), self.a)
        self.assertEqual(page.shop_combo.count(), 3)
        self.assertEqual(page.fallback_text.toPlainText(), 'A 未保存')
        self.assertEqual(page.risk_words.toPlainText(), '全局未保存')
        self.assertFalse(page.reload_button.isVisible())
        self.assertEqual(page.save_button.text(), '保存设置')
        self.store.save.assert_not_called()
        self.global_save.assert_not_called()

    def test_removed_shop_is_not_silently_replaced_and_draft_can_return(self):
        page = self.page
        page.fallback_text.setPlainText('A 草稿')
        self.rows = [self.row(self.b, 'B')]
        self.assertTrue(page._load_shops())
        self.assertEqual(page._current_shop(), self.a)
        self.assertIn('来源已移除', page.shop_combo.currentText())
        self.assertIn('草稿仍保留', page.shop_source_status.text())
        self.assertEqual(page.save_button.text(), '仅保存高风险设置')
        self.assertTrue(page._load_shops())
        self.assertEqual(page.shop_combo.currentText().count('来源已移除'), 1)
        page.shop_combo.setCurrentIndex(self.index(self.b))
        self.assertEqual(page.fallback_text.toPlainText(), '102 已保存')
        self.rows.append(self.row(self.a, 'A'))
        self.assertTrue(page._load_shops())
        page.shop_combo.setCurrentIndex(self.index(self.a))
        self.assertEqual(page.fallback_text.toPlainText(), 'A 草稿')
        self.store.save.assert_not_called()
        self.global_save.assert_not_called()

    def test_reentrant_selection_invalidates_result_without_losing_drafts(self):
        page = self.page
        page.fallback_text.setPlainText('A 草稿')
        def reenter():
            page.shop_combo.setCurrentIndex(1)
            page.fallback_text.setPlainText('B 草稿')
            page.shop_combo.setCurrentIndex(0)
            return [self.row(self.c, 'C')]
        self.lister.side_effect = reenter
        self.assertFalse(page._load_shops())
        self.assertEqual(page._current_shop(), self.a)
        self.assertEqual(page.fallback_text.toPlainText(), 'A 草稿')
        self.assertEqual(page.shop_combo.count(), 2)
        self.assertIn('选择已变化', page.shop_source_status.text())
        self.assertEqual(page.save_button.text(), '仅保存高风险设置')
        self.store.save.assert_not_called()
        self.global_save.assert_not_called()

    def test_invalid_recognized_row_is_read_failure_not_empty(self):
        page = self.page
        page.fallback_text.setPlainText('原草稿')
        self.rows = [{'platform': 'douyin', 'shop_id': '', 'display_name': 'bad'}]
        self.assertFalse(page._load_shops())
        self.assertEqual(page.shop_combo.count(), 2)
        self.assertEqual(page.fallback_text.toPlainText(), '原草稿')
        self.assertIn('读取失败', page.shop_source_status.text())

    def test_source_failure_allows_global_even_if_shop_timing_failed(self):
        page = self.page
        page.fallback_text.setPlainText('A 草稿')
        self.store.get.side_effect = ReceptionReplyTimingError('timing unavailable')
        self.assertFalse(page.load_timing())
        self.lister.side_effect = RuntimeError('source unavailable')
        self.assertFalse(page._load_shops())
        self.assertTrue(page.save_button.isEnabled())
        self.assertEqual(page.save_button.text(), '仅保存高风险设置')
        self.assertFalse(page.save())
        self.global_save.assert_called_once()
        self.store.save.assert_not_called()
        self.assertEqual(page.fallback_text.toPlainText(), 'A 草稿')

    def test_duplicate_sources_are_deduplicated_by_platform_and_id(self):
        page = self.page
        page.fallback_text.setPlainText('A 草稿')
        self.rows = [self.row(self.b, 'B'), self.row(self.a, 'A'), self.row(self.a, 'A duplicate')]
        self.assertTrue(page._load_shops())
        self.assertEqual(page.shop_combo.count(), 2)
        self.assertEqual(page._current_shop(), self.a)
        self.assertEqual(page.fallback_text.toPlainText(), 'A 草稿')
        self.store.save.assert_not_called()
        self.global_save.assert_not_called()

    def test_lister_reentrant_save_is_rejected_while_refreshing(self):
        page = self.page
        page.fallback_text.setPlainText('A 草稿')
        def reenter():
            self.assertFalse(page.save())
            return copy.deepcopy(self.rows)
        self.lister.side_effect = reenter
        self.assertTrue(page._load_shops())
        self.assertEqual(page.fallback_text.toPlainText(), 'A 草稿')
        self.store.save.assert_not_called()
        self.global_save.assert_not_called()

    def test_no_shop_disables_unscoped_timing_input_but_not_global_risk(self):
        lister = Mock(return_value=[])
        page = ReceptionPacingUI(timing_store=self.store, shop_lister=lister)
        self.addCleanup(page.deleteLater)
        page.show()
        self.app.processEvents()
        self.assertIsNone(page._current_shop())
        self.assertFalse(page.fallback_text.isEnabled())
        self.assertFalse(page.human_wait.isEnabled())
        self.assertTrue(page.risk_words.isEnabled())
        page.risk_words.setPlainText('全局未保存风险词')
        lister.return_value = [self.row(self.a, 'A')]
        self.assertTrue(page._load_shops())
        self.assertEqual(page._current_shop(), self.a)
        self.assertTrue(page.fallback_text.isEnabled())
        self.assertEqual(page.fallback_text.toPlainText(), '101 已保存')
        self.assertEqual(page.risk_words.toPlainText(), '全局未保存风险词')
        self.store.save.assert_not_called()
        self.global_save.assert_not_called()
        page.close()

    def test_refresh_during_save_preflight_does_not_write(self):
        page = self.page
        page.fallback_text.setPlainText('A 草稿')
        original = self.store.get.side_effect
        def reenter(p, s):
            page._load_shops()
            return original(p, s)
        self.store.get.side_effect = reenter
        self.assertFalse(page.save())
        self.assertEqual(page.fallback_text.toPlainText(), 'A 草稿')
        self.global_save.assert_not_called()
        self.store.save.assert_not_called()

    def test_refresh_after_global_save_reports_partial_without_shop_write(self):
        page = self.page
        page.fallback_text.setPlainText('A 草稿')
        self.global_save.side_effect = lambda **_: page._load_shops()
        self.assertFalse(page.save())
        self.global_save.assert_called_once()
        self.store.save.assert_not_called()
        self.assertIn('节奏设置未改动', page.status.text())
        self.assertEqual(page.fallback_text.toPlainText(), 'A 草稿')


if __name__ == '__main__':
    unittest.main()
