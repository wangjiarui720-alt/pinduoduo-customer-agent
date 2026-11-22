"""Last known unconfirmed dispatch remains distinct after a guard expires."""
import os, unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from tests.test_reception_answer_present_ui import AnswerPresentUiTests

class LastUnverifiedStatusTests(AnswerPresentUiTests):
    def test_unscoped_unverified_event_remains_historical_after_pause_and_other_send(self):
        a, b = self.a['session_id'], self.b['session_id']
        runtime = {'enabled': True, 'ready': True, 'phase': 'RUNNING', 'in_flight': False}
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False), bind_browser=Mock())
        with patch.object(self.ui, 'store_runtime', SimpleNamespace(metadata=lambda _: runtime)), \
             patch.object(self.ui, 'store_source', SimpleNamespace(metadata=lambda _: {})), \
             patch.object(self.ui, 'auto_controller', controller), \
             patch.object(self.ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}):
            page = self.ui.pages.currentWidget()
            draft = self.ui.draft_text.toPlainText()
            self.assertTrue(self.ui.reception_review_button.isHidden())
            routes = []
            self.ui.tool_requested.connect(routes.append)
            self.ui._auto_status_changed(b, 'SENT_UNVERIFIED', 'synthetic unknown')
            self.assertFalse(self.ui.reception_review_button.isHidden())
            self.ui.reception_review_button.click()
            self.assertEqual(routes, ["pending_reviews"])
            warning = self.ui.reception_run_send_warning
            self.assertFalse(warning.isHidden())
            self.assertIn('不限定当前店铺', warning.toolTip())
            self.ui._auto_status_changed(b, 'PAUSED', 'synthetic paused')
            self.ui._auto_status_changed(a, 'SENT', 'synthetic confirmed')
            self.assertFalse(warning.isHidden())
            self.assertEqual(self.ui.current_session_id, a)
            self.assertIs(self.ui.pages.currentWidget(), page)
            self.assertEqual(self.ui.draft_text.toPlainText(), draft)

    def test_unverified_history_survives_guard_expiry_and_is_shop_scoped(self):
        a, b = self.a['session_id'], self.b['session_id']
        runtime = {'enabled':True, 'ready':True, 'phase':'RUNNING', 'in_flight':False}
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False), bind_browser=Mock())
        source_values = {'receive_result_unverified':False}
        source = SimpleNamespace(metadata=lambda _: source_values)
        capability = {'mode':'send','can_observe':True,'can_send':True}
        with patch.object(self.ui, 'store_runtime', SimpleNamespace(metadata=lambda _: runtime)), \
             patch.object(self.ui, 'store_source', source), \
             patch.object(self.ui, 'auto_controller', controller), \
             patch.object(self.ui, '_auto_capability', return_value=capability):
            old_source=self.ui.source_text.toPlainText()
            old_draft=self.ui.draft_text.toPlainText()
            page=self.ui.pages.currentWidget()
            self.ui._auto_status_changed(a, 'SENT_UNVERIFIED', 'synthetic unknown')
            text=self.ui.auto_status_label.text()
            self.assertIn('最近一次发送或保护结果待核验',text)
            self.assertNotIn('已获平台确认',text)
            self.assertIs(self.ui.pages.currentWidget(),page)
            self.assertEqual(self.ui.current_session_id,a)
            self.assertEqual(self.ui.source_text.toPlainText(),old_source)
            self.assertEqual(self.ui.draft_text.toPlainText(),old_draft)
            # Receive warnings must not mask the still-unverified outcome.
            source_values['receive_result_unverified']=True; self.ui._restore_auto_controls()
            self.assertIn('实时消息接收结果待核验',self.ui.auto_status_label.text())
            self.assertIn('最近一次发送或保护结果待核验',self.ui.auto_status_label.text())
            source_values['receive_result_unverified']=False; self.ui._restore_auto_controls()
            # Other stores and an unscoped late receipt cannot erase this outcome.
            self.ui._auto_status_changed(b,'SENT','synthetic confirmed')
            self.ui._auto_status_changed(a,'RECEIPT_CONFIRMED','synthetic old receipt')
            for state in ('PAUSED', 'ARMED', 'BASELINE'):
                self.ui._auto_status_changed(a, state, 'synthetic listener state')
                self.assertIn('最近一次发送或保护结果待核验', self.ui.auto_status_label.text())
                self.assertEqual(self.ui.auto_outcomes[a][0], 'SENT_UNVERIFIED')
            self.assertIn('最近一次发送或保护结果待核验',self.ui.auto_status_label.text())
            self.assertEqual(self.ui.auto_outcomes[a][0],'SENT_UNVERIFIED')
            runtime['in_flight']=True; self.ui._restore_auto_controls()
            self.assertIn('消息处理中',self.ui.auto_status_label.text())
            self.assertNotIn('已获平台确认',self.ui.auto_status_label.text())
            runtime['in_flight']=False; self.ui._restore_auto_controls()
            self.assertIn('最近一次发送或保护结果待核验',self.ui.auto_status_label.text())
            self.assertTrue(self.ui._has_recent_unverified_outcome(a))
            self.ui._identity_epochs[a] = self.ui._identity_epochs.get(a, 0) + 1
            self.assertFalse(self.ui._has_recent_unverified_outcome(a))
            self.ui._restore_auto_controls()
            self.assertNotIn('最近一次发送或保护结果待核验', self.ui.auto_status_label.text())
            # An actual new confirmed send replaces the last event.
            self.ui._auto_status_changed(a,'SENT','synthetic confirmed')
            self.assertIn('最近一次回复已获平台确认',self.ui.auto_status_label.text())
            self.assertNotIn('最近一次发送或保护结果待核验',self.ui.auto_status_label.text())
            # Active uncertainty retains its stronger existing guard warning.
            controller.has_unverified_dispatch.return_value=True
            self.ui._auto_status_changed(a,'SENT_UNVERIFIED','synthetic unknown')
            self.assertIn('避免重复发送',self.ui.auto_status_label.text())
            self.assertNotIn('已获平台确认',self.ui.auto_status_label.text())

if __name__ == '__main__': unittest.main()
