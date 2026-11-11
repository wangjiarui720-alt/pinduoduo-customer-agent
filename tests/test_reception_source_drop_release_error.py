import os,unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from tests import test_reception_store_source as fixtures
class ReleaseFailures(unittest.TestCase):
 @classmethod
 def setUpClass(cls):fixtures.OwnedNativeStorePinduoduoSourceTests.setUpClass()
 def setUp(self):
  self.f=fixtures.OwnedNativeStorePinduoduoSourceTests('test_preflight_is_readonly_and_exposes_pdd_capability');self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
 def ready(self):
  f=self.f;f.source.start_preflight();f.source.tick();f.respond('preflight');f.controller._epochs[f.sid]=1
 def started(self):
  self.ready();f=self.f;self.assertTrue(f.source.start(f.sid,f.token));f.respond('start')
 def test_poll_release_failure_fails_closed(self):
  self.started();f=self.f;release=Mock(side_effect=ValueError('synthetic'))
  with patch('ui.reception_native_input.hold_owned_page_active',return_value=release):
   f.source.tick();f.respond('poll');release.assert_called_once()
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified']);self.assertIsNone(f.source.capability(f.sid));self.assertEqual(f.events,[])
 def test_start_release_failure_fails_closed_without_baseline(self):
  self.ready();f=self.f;release=Mock(side_effect=ValueError('synthetic'))
  with patch('ui.reception_native_input.hold_owned_page_active',return_value=release):
   self.assertTrue(f.source.start(f.sid,f.token));f.respond('start');release.assert_called_once()
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified']);self.assertEqual(f.baselines,[]);self.assertEqual(f.events,[])
 def test_stop_release_failure_never_confirms_cleanup(self):
  self.started();f=self.f;release=Mock(side_effect=ValueError('synthetic'))
  with patch('ui.reception_native_input.hold_owned_page_active',return_value=release):
   self.assertTrue(f.source.stop(f.sid,f.token));f.respond('stop');release.assert_called_once()
  meta=f.source.metadata(f.sid);self.assertTrue(meta['receive_result_unverified']);self.assertFalse(meta['cleanup_confirmed'])
 def test_timeout_release_failure_fails_closed(self):
  self.started();f=self.f;release=Mock(side_effect=ValueError('synthetic'))
  with patch('ui.reception_native_input.hold_owned_page_active',return_value=release):
   f.source.tick();req=f.source._pending[f.sid];f.now=req.deadline+1;f.source._expire_request(f.sid,req);release.assert_called_once()
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified']);self.assertIsNone(f.source.capability(f.sid))
 def test_preflight_release_failure_does_not_claim_message_loss(self):
  f=self.f;release=Mock(side_effect=ValueError('synthetic'));f.source.start_preflight()
  with patch('ui.reception_native_input.hold_owned_page_active',return_value=release):
   f.source.tick();f.respond('preflight');release.assert_called_once()
  self.assertIsNone(f.source.capability(f.sid));self.assertNotIn('receive_result_unverified',f.source.metadata(f.sid))
def test_dirty_preflight_failure_triggers_one_controlled_reload(self):
 """预检证明页面上还挂着旧 ingress 时，重试永远撞墙（准入死循环=
 运营者看到的"策略待核验/自动回复未开"）。唯一解药=受控重载，
 10 分钟冷却。"""
 f=self.f;f.source.start_preflight();f.source.tick()
 request=f.source._pending[f.sid];request.context.preflight_dirty=True
 browser=Mock();f.host.browsers[f.sid]=browser;f.host.fleet=Mock()
 f.source._failed_request(f.sid,request)
 f.host.fleet.capture_page_resume.assert_called_once_with(f.sid,identity_timeout=True)
 browser.reload.assert_called_once()
 self.assertFalse(request.context.preflight_dirty)
 # 冷却期内不重复重载。
 f.source._request_pristine_reload(f.sid)
 browser.reload.assert_called_once()
 def test_release_exception_with_new_context_and_pending_preserves_new_work(self):
  self.started();f=self.f;old=f.source._contexts[f.sid];new=type(old)(old.owned,old.generation+1);sentinel=object()
  def release():
   f.source._contexts[f.sid]=new;f.source._pending[f.sid]=sentinel;raise ValueError('synthetic')
  try:
   with patch('ui.reception_native_input.hold_owned_page_active',return_value=release):
    f.source.tick();f.respond('poll')
   self.assertIs(f.source._contexts[f.sid],new);self.assertIs(f.source._pending[f.sid],sentinel);self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
  finally:f.source._pending.pop(f.sid,None);f.source._contexts[f.sid]=old
 def test_unknown_signal_reentry_preserves_new_pending(self):
  self.started();f=self.f;sentinel=object();release=Mock(side_effect=ValueError('synthetic'))
  def changed(sid):
   if f.source._receive_result_unverified(sid):f.source._pending[sid]=sentinel
  f.source.capability_changed.connect(changed)
  try:
   with patch('ui.reception_native_input.hold_owned_page_active',return_value=release):
    f.source.tick();f.respond('poll')
   self.assertIs(f.source._pending[f.sid],sentinel);self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
  finally:f.source.capability_changed.disconnect(changed);f.source._pending.pop(f.sid,None)
 def test_timer_cleanup_failure_still_releases_activity_and_fails_closed(self):
  self.started();f=self.f;release=Mock()
  with patch('ui.reception_native_input.hold_owned_page_active',return_value=release):
   f.source.tick();req=f.source._pending[f.sid]
   req.timer.stop()
   def fail(): raise ValueError('synthetic timer failure')
   req.timer=SimpleNamespace(stop=fail,deleteLater=Mock())
   timer=req.timer
   f.respond('poll');release.assert_called_once()
   timer.deleteLater.assert_called_once()
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
  self.assertEqual(f.events,[])
 def test_timer_stop_and_delete_failure_still_release_activity(self):
  self.started();f=self.f;release=Mock()
  with patch('ui.reception_native_input.hold_owned_page_active',return_value=release):
   f.source.tick();req=f.source._pending[f.sid];req.timer.stop()
   timer=SimpleNamespace(stop=Mock(side_effect=ValueError('synthetic stop')),
                         deleteLater=Mock(side_effect=ValueError('synthetic delete')))
   req.timer=timer;f.respond('poll')
  timer.stop.assert_called_once();timer.deleteLater.assert_called_once();release.assert_called_once()
  self.assertTrue(f.source.metadata(f.sid)['receive_result_unverified'])
  self.assertEqual(f.events,[])
if __name__=='__main__':unittest.main(verbosity=2)

