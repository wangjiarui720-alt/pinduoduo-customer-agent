"""Automatic management refreshes stop competing with hidden live reception."""
import unittest
from unittest.mock import patch

from tests import test_shop_manager_wide_reception_status as fixture


class BackgroundManagerRefreshTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.WideReceptionStatusTests.setUpClass()

    def setUp(self):
        self.fixture = fixture.WideReceptionStatusTests('test_each_shop_status_is_visible_with_complete_tooltip')
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.ui = self.fixture.ui

    def test_hidden_manager_does_not_read_or_rebuild_on_automatic_ticks(self):
        self.ui.hide()
        self.fixture.app.processEvents()
        with patch.object(self.ui, '_refresh_sessions_impl', wraps=self.ui._refresh_sessions_impl) as refresh:
            self.ui.refresh_timer.timeout.emit()
            self.ui.source_refresh_timer.timeout.emit()
        refresh.assert_not_called()
        self.ui.source_refresh_timer.stop()
        self.ui._source_changed(self.fixture.a['session_id'])
        self.assertFalse(self.ui.source_refresh_timer.isActive())

    def test_visible_manager_keeps_both_automatic_refresh_paths(self):
        with patch.object(self.ui, '_refresh_sessions_impl', wraps=self.ui._refresh_sessions_impl) as refresh:
            self.ui.refresh_timer.timeout.emit()
            self.ui.source_refresh_timer.timeout.emit()
        self.assertEqual(refresh.call_count, 2)
        self.ui._source_changed(self.fixture.a['session_id'])
        self.assertTrue(self.ui.source_refresh_timer.isActive())

    def test_hidden_explicit_refresh_and_show_both_read_current_state(self):
        self.ui.hide()
        self.fixture.app.processEvents()
        with patch.object(self.ui, '_refresh_sessions_impl', wraps=self.ui._refresh_sessions_impl) as refresh:
            self.ui.refresh_sessions()
            self.assertEqual(refresh.call_count, 1)
            sid = self.fixture.a['session_id']
            self.fixture.warnings[sid] = '新的接待核验状态'
            self.ui.show()
            self.fixture.app.processEvents()
            self.assertGreaterEqual(refresh.call_count, 2)
        self.assertIn('新的接待核验状态', self.fixture.label(sid).toolTip())


if __name__ == '__main__':
    unittest.main()
