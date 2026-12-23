"""Background status bursts remain bounded without delaying explicit UI work."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QTimer, Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
import ui.native_reception as reception


class BackgroundRefreshBudgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication(['isolated-background-refresh'])

    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.registry=EmbeddedSessionRegistry(Path(self.folder.name)/'sessions.json')
        records=[self.registry.create('douyin' if i%2 else 'pinduoduo',f'Synthetic {i}') for i in range(9)]
        self.ui=reception.NativeReceptionUI(registry=self.registry,browser_factory=FakeBrowser,
            import_legacy=False,enable_auto_reply=False,enable_identity_probe=False)
        self.sid=records[0]['session_id']
        self.ui.open_session(self.sid)
        self.ui.draft_text.setPlainText('Unsent local draft')
        self.page=self.ui.pages.currentWidget()
        self.ui._refresh_timer.stop()
        self.ui._refresh_pending=False
        # Opening the fixture can already schedule and run a sidebar refresh.
        # Each case below starts a fresh observation window.
        self.ui._last_background_refresh.invalidate()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def card_tooltip(self):
        for i in range(self.ui.shop_list.count()):
            item=self.ui.shop_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole)==self.sid:
                return item.toolTip()
        self.fail('selected shop missing')

    def assert_operator_context(self):
        self.assertEqual(self.ui.current_session_id,self.sid)
        self.assertIs(self.ui.pages.currentWidget(),self.page)
        self.assertEqual(self.ui.draft_text.toPlainText(),'Unsent local draft')

    def test_continuous_status_stream_yields_to_reception_and_still_publishes_latest_state(self):
        stream=QTimer()
        stream.setInterval(40)
        def incoming_status():
            self.ui.page_states[self.sid]=('error','synthetic current failure')
            self.ui._schedule_refresh()
        stream.timeout.connect(incoming_status)
        try:
            with patch.object(self.ui,'refresh_sessions',wraps=self.ui.refresh_sessions) as refresh:
                stream.start()
                incoming_status()
                QTest.qWait(1750)
                stream.stop()
                # Continuous events must not keep pushing the first update out.
                self.assertGreaterEqual(refresh.call_count,1)
                # Retain at least half of the main-thread turns formerly spent
                # rebuilding nine shops in this fixed observation window.
                self.assertLessEqual(refresh.call_count,2)
                QTest.qWait(750)
            self.assertIn('页面异常',self.card_tooltip())
            self.assert_operator_context()
        finally:
            stream.stop()

    def test_explicit_refresh_reads_latest_state_while_background_update_is_pending(self):
        self.ui._schedule_refresh()
        self.ui.page_states[self.sid]=('error','synthetic explicit failure')
        self.ui.refresh_sessions()
        self.assertIn('页面异常',self.card_tooltip())
        self.assert_operator_context()

    def test_reentrant_status_update_keeps_spacing_after_first_quick_refresh(self):
        timer = self.ui._refresh_timer
        self.ui._schedule_refresh()
        self.assertLessEqual(timer.interval(), 1000)
        timer.stop()

        # A backend update can arrive while a background refresh is running.
        # It must observe the cooldown even before that refresh returns.
        with patch.object(self.ui, 'refresh_sessions', side_effect=self.ui._schedule_refresh):
            self.ui._flush_scheduled_refresh()
        self.assertTrue(timer.isActive())
        self.assertGreaterEqual(timer.interval(), 2300)
        self.assertLessEqual(timer.interval(), 2500)

        timer_id = timer.timerId()
        interval = timer.interval()
        self.ui._schedule_refresh()
        # Repeated reports of the same warning share the ordinary deadline.
        self.ui._displayed_receive_warnings[self.sid] = '现有接收提示'
        with patch.object(self.ui, '_receive_display_warning', return_value='现有接收提示'):
            self.ui._schedule_refresh(receive_session=self.sid)
        self.assertEqual(timer.timerId(), timer_id)
        self.assertEqual(timer.interval(), interval)
        self.assert_operator_context()


if __name__=='__main__':
    unittest.main()
