"""Case read failure notices, using real Qt widgets and mocked services."""
import os
import unittest
from types import SimpleNamespace as Row
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication
from qfluentwidgets import InfoBar

from ui.Knowledge_ui import KnowledgeUI


class KnowledgeCaseNoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        from unittest.mock import Mock
        self.service = Mock()
        self.service.get_all_shops.return_value = [
            Row(id=1, shop_name='模拟店一', channel_id=1, shop_id='mock-1'),
            Row(id=2, shop_name='模拟店二', channel_id=1, shop_id='mock-2'),
        ]
        self.service.get_all_tags.return_value = []
        self.service.list_customer_service_with_disabled.return_value = []
        self.service.list_products_by_shop.return_value = []
        self.service.list_base_rules.return_value = []
        with patch('ui.Knowledge_ui.container.get', return_value=self.service), patch('ui.Knowledge_ui.ProductSyncService'):
            self.page = KnowledgeUI()
        self.page.show()
        self.page._switch_to_cs_tab()
        self.service.get_all_tags.side_effect = RuntimeError('mock read failure')

    def tearDown(self):
        self.page._close_case_read_notice()
        self.page.close()
        self.page.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def trigger_case_read_failure(self):
        self.page._refresh_cs_table()
        self.assertIn('读取失败', self.page.cs_hint_label.text())
        self.assertFalse(self.page.cs_retry_btn.isHidden())
        self.assertEqual(self.page.cs_table.rowCount(), 0)

    def test_repeated_failure_and_hidden_page_do_not_duplicate(self):
        with patch.object(InfoBar, 'error', wraps=InfoBar.error) as error:
            self.trigger_case_read_failure()
            first = self.page._case_read_notice[2]
            self.page.hide()
            self.trigger_case_read_failure()
            self.trigger_case_read_failure()
            self.assertIs(self.page._case_read_notice[2], first)
            self.assertEqual(error.call_count, 1)

    def test_close_or_timeout_allows_a_new_notice(self):
        with patch.object(InfoBar, 'error', wraps=InfoBar.error) as error:
            self.trigger_case_read_failure()
            first = self.page._case_read_notice[2]
            first.close()
            self.assertIsNone(self.page._case_read_notice)
            self.trigger_case_read_failure()
            self.assertEqual(error.call_count, 2)
            expired = QSignalSpy(self.page._case_read_notice[2].closedSignal)
            self.assertTrue(expired.wait(5000), "The repeated notice did not close on its timer")
            self.assertIsNone(self.page._case_read_notice)
            self.trigger_case_read_failure()
            self.assertEqual(error.call_count, 3)

    def test_successful_retry_clears_notice_and_preserves_retry_flow(self):
        self.trigger_case_read_failure()
        self.service.get_all_tags.side_effect = None
        self.page.cs_retry_btn.click()
        self.assertIsNone(self.page._case_read_notice)
        self.assertTrue(self.page.cs_retry_btn.isHidden())
        self.assertEqual(self.page.cs_table.empty_hint.text(), self.page._cs_empty_default)

    def test_switch_shop_closes_old_notice_without_late_cleanup_of_new_one(self):
        self.trigger_case_read_failure()
        old_key, old_token, old_notice = self.page._case_read_notice
        self.page.shop_combo.setCurrentIndex(1)
        new_key, new_token, new_notice = self.page._case_read_notice
        self.assertNotEqual(old_key, new_key)
        self.assertIsNot(old_notice, new_notice)
        self.page._forget_case_read_notice(old_token)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertIs(self.page._case_read_notice[1], new_token)
        self.trigger_case_read_failure()
        self.assertIs(self.page._case_read_notice[1], new_token)

    def test_other_warning_is_not_suppressed_and_mock_none_is_safe(self):
        self.trigger_case_read_failure()
        with patch.object(InfoBar, 'warning', wraps=InfoBar.warning) as warning:
            self.page._show_message('warning', '另一条模拟告警')
            warning.assert_called_once()
        self.page._close_case_read_notice()
        with patch.object(InfoBar, 'error', return_value=None) as error:
            self.trigger_case_read_failure()
            self.trigger_case_read_failure()
            self.assertEqual(error.call_count, 2)
            self.assertIsNone(self.page._case_read_notice)


if __name__ == '__main__':
    unittest.main()
