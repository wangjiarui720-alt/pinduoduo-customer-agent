"""Last unconfirmed outcome stays visible beside changed fleet states."""
import os, unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from tests.test_reception_visible_status import VisibleReceptionStatusTests

class PausedUnknownStatusTests(VisibleReceptionStatusTests):
 def test_latest_unverified_visible_after_pause_reconnect_and_receive_warning(self):
  ui=self.ui; sid=self.fx.b['session_id']; other=self.fx.a['session_id']
  store={'enabled':True,'ready':True,'phase':'RUNNING','in_flight':False}
  fleet={'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'}
  controller=SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
  source={'receive_result_unverified':False}
  with patch.object(ui,'_store_factory_requested',True),patch.object(ui,'fleet',SimpleNamespace(store_metadata=lambda _:fleet)),patch.object(ui,'store_runtime',SimpleNamespace(metadata=lambda _:store)),patch.object(ui,'store_source',SimpleNamespace(metadata=lambda _:source)),patch.object(ui,'auto_controller',controller),patch.object(ui,'_auto_capability',return_value={'mode':'send','can_observe':True,'can_send':True}):
   oldpage=ui.pages.currentWidget(); olddraft=ui.draft_text.toPlainText()
   ui._auto_status_changed(sid,'SENT_UNVERIFIED','fake')
   for phase in ('PAUSED','RECONNECTING','BLOCKED'):
    fleet.update(phase=phase,enabled=False,ready=False,reason='EXPLICIT_PAUSE' if phase=='PAUSED' else '')
    store.update(phase=phase,enabled=False,ready=False)
    ui._restore_auto_controls()
    text=ui.reception_status_detail.text()
    self.assertIn('最近一次发送或保护结果待核验',text,phase)
    self.assertNotIn('已获平台确认',text,phase)
    self.assertEqual(ui.current_session_id,sid);self.assertIs(ui.pages.currentWidget(),oldpage)
    self.assertEqual(ui.draft_text.toPlainText(),olddraft)
   source['receive_result_unverified']=True; ui._restore_auto_controls()
   self.assertIn('接收结果待核验',ui.reception_status_detail.text())
   self.assertIn('最近一次发送或保护结果待核验',ui.reception_status_detail.text())
   self.assertEqual(ui.reception_status_detail.toolTip(),ui.reception_status_detail.text())
   ui._auto_status_changed(other,'SENT','fake')
   self.assertIn('最近一次发送或保护结果待核验',ui.reception_status_detail.text())
   ui._auto_status_changed(sid,'SENT','fake confirmed')
   self.assertNotIn('最近一次发送或保护结果待核验',ui.reception_status_detail.text())
   self.assertEqual(ui.auto_outcomes[sid][0],'SENT')

if __name__=='__main__':unittest.main()
