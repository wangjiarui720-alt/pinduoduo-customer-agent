import tempfile, unittest
import io
import os, time
import threading
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
from types import SimpleNamespace, MethodType
from unittest.mock import Mock, MagicMock, patch
from PyQt6.QtGui import QColor, QPixmap
from PyQt6.QtCore import QObject, QThread, pyqtSignal
from PyQt6.QtWidgets import QApplication
from ui.native_reception import NativeReceptionUI
from tests.test_pdd_shop_avatar_controller import PddAvatarControllerTests
from tests.test_douyin_shop_avatar import DouyinShopAvatarTests

class AvatarRefreshTest(unittest.TestCase):
 @classmethod
 def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])
 def setUp(self):
  binding_patch=patch('core.embedded_sessions._report_shop_binding'); binding_patch.start(); self.addCleanup(binding_patch.stop)
  self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
  self.url='https://cdn.pddpic.com/fixture.png'; self.key='pdd:'+self.url; self.path=Path(self.tmp.name)/'avatar.v2.img'
  red=QPixmap(4,4); red.fill(QColor('red')); self.assertTrue(red.save(str(self.path),'PNG'))
  blue=QPixmap(4,4); blue.fill(QColor('blue')); target=Path(self.tmp.name)/'blue.png'; self.assertTrue(blue.save(str(target),'PNG')); self.blue=target.read_bytes()
  self.state={'valid':True,'url':self.url}; self.sid='s1'; self.binding=('bound',)
  h=SimpleNamespace(_disposed=False,_avatar_refresh_due={self.key:0},_avatar_refresh_inflight={},_avatar_fetching=set(),_avatar_failed=set(),_avatar_pixmaps={self.key:red},browsers={self.sid:object()},registry=SimpleNamespace(get=lambda sid: {'session_id':sid,'platform':'pinduoduo'}))
  h._pdd_avatar_binding_current=lambda sid,b: self.state['valid'] and sid==self.sid and b==self.binding
  h._douyin_avatar_binding_current=lambda sid,b: False
  h._pdd_avatar_binding=lambda sid,browser:self.binding
  h._avatar_url_for=lambda record:self.state['url']; h._avatar_disk_path=lambda key:self.path
  h._schedule_refresh=Mock(); h._download_avatar_refresh=Mock(); h._avatar_image_complete=NativeReceptionUI._avatar_image_complete
  for name in ('_avatar_refresh_context_current','_maybe_refresh_avatar','_on_avatar_refreshed'):
   setattr(h,name,MethodType(getattr(NativeReceptionUI,name),h))
  self.h=h; self.context=(self.sid,self.url,'pinduoduo',self.binding)
 def install(self):
  token=object(); self.h._avatar_refresh_inflight[self.key]=(token,self.context); return token
 def pixel(self): return self.h._avatar_pixmaps[self.key].toImage().pixelColor(0,0)
 def test_same_url_refresh_updates_memory_preserves_offline_file(self):
  token=self.install(); self.h._on_avatar_refreshed((self.key,token,self.blue)); self.assertEqual(self.pixel(),QColor('blue')); self.assertEqual(QPixmap(str(self.path)).toImage().pixelColor(0,0),QColor('red')); self.h._schedule_refresh.assert_called_once()
 def test_stale_disk_on_restart_displays_old_and_requests_refresh(self):
  self.h._avatar_pixmaps.clear(); self.h._avatar_refresh_due.clear(); old=time.time()-601; os.utime(self.path,(old,old))
  with patch('threading.Thread') as thread:
   result=NativeReceptionUI._avatar_pixmap_for(self.h,self.url,pdd=True,session={'session_id':self.sid})
   self.assertEqual(result.toImage().pixelColor(0,0),QColor('red')); thread.assert_called_once(); thread.return_value.start.assert_called_once()
 def test_bad_content_preserves_last_good_and_defers_retry(self):
  token=self.install(); self.h._on_avatar_refreshed((self.key,token,b'bad image')); self.assertEqual(self.pixel(),QColor('red')); self.assertEqual(QPixmap(str(self.path)).toImage().pixelColor(0,0),QColor('red')); self.assertGreater(self.h._avatar_refresh_due[self.key],0); self.h._schedule_refresh.assert_not_called()
 def test_oversized_image_never_replaces_good_image(self):
  large=QPixmap(2049,1); large.fill(QColor('blue')); path=Path(self.tmp.name)/'large.png'; self.assertTrue(large.save(str(path),'PNG'))
  token=self.install(); self.h._on_avatar_refreshed((self.key,token,path.read_bytes())); self.assertEqual(self.pixel(),QColor('red')); self.assertEqual(QPixmap(str(self.path)).toImage().pixelColor(0,0),QColor('red'))
 def test_truncated_jpeg_never_replaces_valid_cache(self):
  jpeg=QPixmap(4,4); jpeg.fill(QColor('blue')); path=Path(self.tmp.name)/'image.jpg'; self.assertTrue(jpeg.save(str(path),'JPEG')); data=path.read_bytes(); self.assertTrue(data.endswith(b'\xff\xd9'))
  token=self.install(); self.h._on_avatar_refreshed((self.key,token,data[:-2])); self.assertEqual(self.pixel(),QColor('red')); self.assertEqual(QPixmap(str(self.path)).toImage().pixelColor(0,0),QColor('red'))
 def test_old_identity_callback_does_not_replace_good_disk_or_image(self):
  token=self.install(); self.state['valid']=False; self.h._on_avatar_refreshed((self.key,token,self.blue)); self.assertEqual(self.pixel(),QColor('red')); self.assertEqual(QPixmap(str(self.path)).toImage().pixelColor(0,0),QColor('red'))
 def test_url_change_callback_is_rejected(self):
  token=self.install(); self.state['url']='https://cdn.pddpic.com/new.png'; self.h._on_avatar_refreshed((self.key,token,self.blue)); self.assertEqual(self.pixel(),QColor('red'))
 def test_stale_generation_does_not_consume_new_request(self):
  stale=object(); token=self.install(); self.h._on_avatar_refreshed((self.key,stale,self.blue)); self.assertIs(self.h._avatar_refresh_inflight[self.key][0],token); self.assertEqual(self.pixel(),QColor('red'))
 def test_binding_change_before_commit_preserves_previous_file(self):
  token=self.install(); self.h._avatar_refresh_context_current=Mock(side_effect=[True,True,False])
  self.h._on_avatar_refreshed((self.key,token,self.blue)); self.assertEqual(self.pixel(),QColor('red')); self.assertEqual(QPixmap(str(self.path)).toImage().pixelColor(0,0),QColor('red'))
 def test_disposed_before_callback_never_writes(self):
  token=self.install(); self.h._disposed=True; self.h._on_avatar_refreshed((self.key,token,self.blue)); self.assertEqual(QPixmap(str(self.path)).toImage().pixelColor(0,0),QColor('red'))
 def test_clock_rollback_does_not_force_early_retry(self):
  self.h._avatar_refresh_due[self.key]=100
  with patch('threading.Thread') as thread, patch('ui.native_reception.time.monotonic',return_value=20):
   self.h._maybe_refresh_avatar(self.url,self.key,{'session_id':self.sid},True,False); thread.assert_not_called()
 def test_invalid_host_never_opens_network(self):
  with patch('urllib.request.build_opener') as opener:
   self.assertEqual(NativeReceptionUI._read_avatar_refresh_bytes('https://pddpic.com.attacker.invalid/x',True,False),b''); opener.assert_not_called()
 def test_refresh_response_size_and_length_checked(self):
  class Response:
   def __init__(self,data,length): self.stream=io.BytesIO(data); self.length=length
   def __enter__(self): return self
   def __exit__(self,*args): return False
   def read1(self,n): return self.stream.read(n)
   def getheader(self,key): return self.length if key=='Content-Length' else None
  for data,length,expected in ((self.blue,str(len(self.blue)),self.blue),(self.blue,'1',b''),(b'x'*(2*1024*1024+1),None,b'')):
   with self.subTest(length=length,size=len(data)), patch('urllib.request.build_opener') as factory:
    factory.return_value.open.return_value=Response(data,length)
    self.assertEqual(NativeReceptionUI._read_avatar_refresh_bytes(self.url,True,False),expected)
    self.assertEqual(factory.return_value.open.call_args.kwargs['timeout'],6)
 def test_refresh_read_honors_total_deadline(self):
  response=MagicMock(); response.__enter__.return_value=response; response.__exit__.return_value=False; response.getcode.return_value=200
  with patch('urllib.request.build_opener') as factory, patch('ui.native_reception.time.monotonic',side_effect=[0,16]):
   factory.return_value.open.return_value=response
   self.assertEqual(NativeReceptionUI._read_avatar_refresh_bytes(self.url,True,False),b''); response.read1.assert_not_called()
 def test_refresh_rejects_response_when_final_read_exceeds_deadline(self):
  response=MagicMock(); response.__enter__.return_value=response; response.__exit__.return_value=False; response.getcode.return_value=200
  response.read1.side_effect=[self.blue,b'']; response.getheader.return_value=str(len(self.blue))
  with patch('urllib.request.build_opener') as factory, patch('ui.native_reception.time.monotonic',side_effect=[0,0,1,1,16]):
   factory.return_value.open.return_value=response
   self.assertEqual(NativeReceptionUI._read_avatar_refresh_bytes(self.url,True,False),b'')
   self.assertEqual(response.read1.call_count,2)
 def test_refresh_rejects_response_when_data_read_exceeds_deadline(self):
  response=MagicMock(); response.__enter__.return_value=response; response.__exit__.return_value=False; response.getcode.return_value=200
  response.read1.return_value=self.blue
  with patch('urllib.request.build_opener') as factory, patch('ui.native_reception.time.monotonic',side_effect=[0,0,16]):
   factory.return_value.open.return_value=response
   self.assertEqual(NativeReceptionUI._read_avatar_refresh_bytes(self.url,True,False),b'')
   response.read1.assert_called_once()
 def test_worker_signal_is_delivered_on_gui_thread(self):
  class Relay(QObject):
   done=pyqtSignal(object)
   def __init__(self,data):
    super().__init__(); self.events=[]; self._read_avatar_refresh_bytes=lambda *_:data
    self.avatar_refresh_loaded=self.done; self.done.connect(self.receive)
   def receive(self,payload): self.events.append((QThread.currentThread() is self.thread(),payload))
  relay=Relay(self.blue); token=object()
  worker=threading.Thread(target=NativeReceptionUI._download_avatar_refresh,args=(relay,self.key,token,self.url,True,False)); worker.start(); worker.join(3)
  self.assertFalse(worker.is_alive()); self.assertEqual(relay.events,[])
  QApplication.instance().processEvents(); self.assertEqual(len(relay.events),1); self.assertTrue(relay.events[0][0]); self.assertIs(relay.events[0][1][1],token)
 def test_concurrent_same_url_only_one_download(self):
  with patch('threading.Thread') as thread:
   self.h._maybe_refresh_avatar(self.url,self.key,{'session_id':self.sid},True,False); self.h._maybe_refresh_avatar(self.url,self.key,{'session_id':self.sid},True,False)
   thread.assert_called_once(); thread.return_value.start.assert_called_once()
 def test_global_image_limit_defers_then_allows_another_url(self):
  self.h._avatar_refresh_inflight.update({'pdd:busy1':(object(),self.context),'pdd:busy2':(object(),self.context)})
  with patch('threading.Thread') as thread:
   self.h._maybe_refresh_avatar(self.url,self.key,{'session_id':self.sid},True,False)
   thread.assert_not_called(); self.assertEqual(self.h._avatar_refresh_due[self.key],0)
   self.h._avatar_refresh_inflight.pop('pdd:busy1')
   self.h._maybe_refresh_avatar(self.url,self.key,{'session_id':self.sid},True,False)
   thread.assert_called_once(); self.assertIn(self.key,self.h._avatar_refresh_inflight)
 def test_unverified_owner_never_starts_download(self):
  self.state['valid']=False
  with patch('threading.Thread') as thread:
   self.h._maybe_refresh_avatar(self.url,self.key,{'session_id':self.sid},True,False); thread.assert_not_called()
 def test_refresh_failure_retries_only_after_backoff(self):
  token=self.install()
  with patch('ui.native_reception.time.monotonic',return_value=100):
   self.h._on_avatar_refreshed((self.key,token,b''))
  with patch('threading.Thread') as thread, patch('ui.native_reception.time.monotonic',return_value=219):
   self.h._maybe_refresh_avatar(self.url,self.key,{'session_id':self.sid},True,False); thread.assert_not_called()
  with patch('threading.Thread') as thread, patch('ui.native_reception.time.monotonic',return_value=220):
   self.h._maybe_refresh_avatar(self.url,self.key,{'session_id':self.sid},True,False); thread.assert_called_once()
 def test_shared_url_owner_rebound_then_other_owner_can_refresh(self):
  token=self.install(); self.state['valid']=False; self.h._on_avatar_refreshed((self.key,token,self.blue))
  self.assertEqual(self.pixel(),QColor('red'))
  self.sid='s2'; self.h.browsers[self.sid]=object(); self.state['valid']=True
  with patch('threading.Thread') as thread:
   self.h._maybe_refresh_avatar(self.url,self.key,{'session_id':self.sid},True,False); thread.assert_called_once()
 def test_worker_start_failure_releases_token_and_backs_off(self):
  with patch('threading.Thread') as thread, patch('ui.native_reception.time.monotonic',return_value=100):
   thread.return_value.start.side_effect=RuntimeError('fake failure')
   self.h._maybe_refresh_avatar(self.url,self.key,{'session_id':self.sid},True,False)
  self.assertNotIn(self.key,self.h._avatar_refresh_inflight); self.assertEqual(self.h._avatar_refresh_due[self.key],220)
 def test_a_to_b_to_a_epoch_rejects_old_callback(self):
  token=self.install(); epoch=[1]
  self.h._pdd_avatar_binding_current=lambda sid,b: epoch[0]==1 and b==self.binding
  epoch[0]=3  # current identity again resembles A, but lifecycle epoch changed
  self.h._on_avatar_refreshed((self.key,token,self.blue)); self.assertEqual(self.pixel(),QColor('red'))
 def test_completed_pdd_metadata_rechecks_after_ttl(self):
  f=PddAvatarControllerTests('test_verified_result_only_once'); f.setUp()
  try:
   f.begin_read(); f.send_ready(); f.now[0]+=599; self.assertFalse(f.controller.probe(f.sid,f.browser)); f.now[0]+=1
   self.assertTrue(f.controller.probe(f.sid,f.browser)); f.page.reply('STARTED','STARTED'); f.controller._poll(f.controller._pending[f.sid]); f.send_ready(logo_url='https://cdn.pddpic.com/new.png'); self.assertEqual(len(f.received),2)
  finally:f.doCleanups()
 def test_identity_timer_path_rechecks_completed_metadata(self):
  f=PddAvatarControllerTests('test_verified_result_only_once'); f.setUp()
  try:
   f.begin_read(); f.send_ready(); f.now[0]+=600
   host=SimpleNamespace(_disposed=False,_identity_probe_enabled=True,_identity_pending={},browsers={f.sid:f.browser},page_states={},_probe_account_identity=lambda sid,browser:f.controller.probe(sid,browser))
   NativeReceptionUI._probe_open_accounts(host)
   self.assertIn(f.sid,f.controller._pending)
  finally:f.doCleanups()
 def test_pdd_metadata_saturation_is_deferred_and_later_progresses(self):
  f=PddAvatarControllerTests('test_verified_result_only_once'); f.setUp()
  try:
   f.begin_read(); f.send_ready(); f.now[0]+=600
   f.controller._pending.update({'busy1':object(),'busy2':object()})
   self.assertFalse(f.controller.probe(f.sid,f.browser)); self.assertNotIn(f.sid,f.controller._pending)
   f.controller._pending.pop('busy1'); f.controller._pending.pop('busy2')
   self.assertTrue(f.controller.probe(f.sid,f.browser))
  finally:f.doCleanups()
 def test_pdd_metadata_failure_after_success_retries_with_long_backoff(self):
  f=PddAvatarControllerTests('test_verified_result_only_once'); f.setUp()
  try:
   f.begin_read(); f.send_ready(); f.now[0]+=600; f.begin_read(); f.page.reply('BLOCKED','REQUEST')
   f.now[0]+=30; f.begin_read(); f.page.reply('BLOCKED','REQUEST')
   f.now[0]+=599; self.assertFalse(f.controller.probe(f.sid,f.browser))
   f.now[0]+=1; self.assertTrue(f.controller.probe(f.sid,f.browser))
  finally:f.doCleanups()
 def test_completed_douyin_metadata_rechecks_after_ttl(self):
  f=DouyinShopAvatarTests('test_bound_verified_url'); f.setUp()
  try:
   f.begin(); f.f.page.reply('READY','DY_AVATAR_OFFICIAL_VERIFIED',logo_url='https://img.ecombdimg.com/old.png'); f.f.f.now[0]+=600
   self.assertTrue(f.controller.probe(f.f.sid,f.f.browser)); f.f.page.reply('STARTED','DY_AVATAR_REQUEST_STARTED'); f.controller._poll(f.controller._pending[f.f.sid]); f.f.page.reply('READY','DY_AVATAR_OFFICIAL_VERIFIED',logo_url='https://img.ecombdimg.com/new.png'); self.assertEqual(len(f.results),2)
  finally:f.doCleanups()
 def test_douyin_metadata_saturation_is_deferred_and_later_progresses(self):
  f=DouyinShopAvatarTests('test_bound_verified_url'); f.setUp()
  try:
   f.begin(); f.f.page.reply('READY','DY_AVATAR_OFFICIAL_VERIFIED',logo_url='https://img.ecombdimg.com/old.png'); f.f.f.now[0]+=600
   f.controller._pending.update({'busy1':object(),'busy2':object()})
   self.assertFalse(f.controller.probe(f.f.sid,f.f.browser)); self.assertNotIn(f.f.sid,f.controller._pending)
   f.controller._pending.pop('busy1'); f.controller._pending.pop('busy2')
   self.assertTrue(f.controller.probe(f.f.sid,f.f.browser))
  finally:f.doCleanups()
