import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace, MethodType
from unittest.mock import Mock,patch
from PyQt6.QtCore import QBuffer, QIODevice, QTimer
from PyQt6.QtGui import QImage, QColor
from PyQt6.QtWidgets import QApplication
from ui.native_reception import NativeReceptionUI as N

class ManagerAvatarBound(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app = QApplication.instance() or QApplication([])
    def setUp(self):
        self.rows={k:dict(session_id=k,platform='pinduoduo',identity_verified=True,shop_id=k,user_id=k,profile_dir=k) for k in ('a','b','c')}
        self.bind={k:('identity',k) for k in self.rows}; self.url='https://fake.invalid/avatar.png'
        self.h=SimpleNamespace(_disposed=False,_manager_avatar_cache={},_manager_avatar_pending={},_manager_avatar_retry={},_manager_avatar_versions={},browsers={k:object() for k in self.rows},registry=SimpleNamespace(get=lambda k:self.rows[k]))
        self.h._idle_prewarm_timer = QTimer()
        self.h._avatar_url_for=lambda row:self.url
        self.h._pdd_avatar_binding=lambda sid,b:self.bind.get(sid)
        self.h._douyin_avatar_binding=lambda sid,b:self.bind.get(sid)
        self.h._avatar_refresh_context_current=lambda ctx: bool(ctx and self.rows[ctx[0]]['identity_verified'] and self.bind.get(ctx[0]) == ctx[3] and ctx[1]==self.url)
        self.h._avatar_image_complete=N._avatar_image_complete
        self.h.manager_avatar_ready=SimpleNamespace(emit=Mock())
        for name in ('_invalidate_manager_avatar','_clear_manager_avatar_state','_manager_avatar_for','_download_manager_avatar','_on_manager_avatar_loaded'):
            setattr(self.h,name,MethodType(getattr(N,name),self.h))
    def data(self,color):
        image=QImage(8,8,QImage.Format.Format_ARGB32); image.fill(QColor(color)); b=QBuffer(); b.open(QIODevice.OpenModeFlag.ReadWrite); image.save(b,'PNG'); return bytes(b.data())
    def request(self,sid):
        with patch('threading.Thread') as thread:
            self.assertIsNone(self.h._manager_avatar_for(self.rows[sid]))
            thread.return_value.start.assert_called_once()
        return self.h._manager_avatar_pending[sid][0]
    def finish(self,sid,token,color): self.h._on_manager_avatar_loaded((sid,token,self.data(color)))

    def test_temporary_logo_restores_pixels_without_url_or_cross_account_reuse(self):
        self.rows['a']['platform'] = 'douyin'
        self.bind['a'] = (None, None, None, 1, 'a', 'a', None, None)
        self.url += '?temporary=value'
        with TemporaryDirectory() as directory, patch.object(
                N, '_avatar_disk_path', side_effect=lambda key: Path(directory) / (key.replace(':', '_') + '.img')):
            self.finish('a', self.request('a'), 'red')
            self.assertEqual(len(list(Path(directory).glob('*.png'))), 1)
            self.h._clear_manager_avatar_state()
            self.url = ''
            with patch('threading.Thread') as thread:
                pixmap, _ = self.h._manager_avatar_for(self.rows['a'])
                self.assertEqual(pixmap.toImage().pixelColor(0, 0), QColor('red'))
                self.rows['a']['user_id'] = 'other'
                self.bind['a'] = (None, None, None, 2, 'a', 'other', None, None)
                self.assertIsNone(self.h._manager_avatar_for(self.rows['a']))
                thread.assert_not_called()
            self.rows['a']['user_id'] = 'a'
            self.bind['a'] = (None, None, None, 3, 'a', 'a', None, None)
            self.url = 'https://fake.invalid/avatar.png?temporary=next'
            with patch('threading.Thread') as thread:
                pixmap, _ = self.h._manager_avatar_for(self.rows['a'])
                self.assertEqual(pixmap.toImage().pixelColor(0, 0), QColor('red'))
                thread.return_value.start.assert_called_once()
            self.finish('a', self.h._manager_avatar_pending['a'][0], 'blue')
            self.assertEqual(self.h._manager_avatar_for(self.rows['a'])[0].toImage().pixelColor(0, 0), QColor('blue'))

    def test_loaded_avatar_preserves_hidpi_detail_and_identity(self):
        from ui.reception_shop_manager import _rounded_manager_avatar
        image=QImage(224,224,QImage.Format.Format_ARGB32)
        for y in range(224):
            for x in range(224):
                image.setPixelColor(x,y,QColor('white') if (x//2+y//2)%2 else QColor('black'))
        buffer=QBuffer();buffer.open(QIODevice.OpenModeFlag.ReadWrite);image.save(buffer,'PNG')
        token=self.request('a'); version=self.h._manager_avatar_versions['a']
        self.h._on_manager_avatar_loaded(('a',token,bytes(buffer.data())))
        entry=self.h._manager_avatar_cache['a'];pixmap=entry[1]
        self.assertIs(entry[2],version)
        self.assertEqual((pixmap.width(),pixmap.height()),(112,112))
        from PyQt6.QtGui import QPixmap
        full=QPixmap.fromImage(image)
        for ratio in (2.5,3,4):
            actual=_rounded_manager_avatar(pixmap,device_pixel_ratio=ratio).toImage()
            direct=_rounded_manager_avatar(full,device_pixel_ratio=ratio).toImage()
            n=actual.width(); start=n//4;end=n*3//4
            differences=[abs(actual.pixelColor(x,y).red()-direct.pixelColor(x,y).red()) for x in range(start,end) for y in range(start,end)]
            self.assertLess(sum(differences)/len(differences), 30, str(ratio))
        self.h._invalidate_manager_avatar('a');self.assertNotIn('a',self.h._manager_avatar_cache)

    def test_same_url_independent_and_fair(self):
        a=self.request('a'); b=self.request('b')
        with patch('threading.Thread') as thread:
            self.assertIsNone(self.h._manager_avatar_for(self.rows['c']));thread.assert_not_called()
        self.finish('a',a,'red');self.finish('b',b,'blue')
        self.assertEqual(self.h._manager_avatar_for(self.rows['a'])[0].toImage().pixelColor(0,0),QColor('red'))
        self.assertEqual(self.h._manager_avatar_for(self.rows['b'])[0].toImage().pixelColor(0,0),QColor('blue'))
        c=self.request('c');self.finish('c',c,'green');self.assertIsNotNone(self.h._manager_avatar_for(self.rows['c']))
    def test_unverified_reverified_late_callback_rejected(self):
        token=self.request('a'); self.rows['a']['identity_verified']=False; self.h._invalidate_manager_avatar('a');self.rows['a']['identity_verified']=True
        self.finish('a',token,'red');self.assertNotIn('a',self.h._manager_avatar_cache)
        new=self.request('a');self.finish('a',new,'blue');self.assertEqual(self.h._manager_avatar_for(self.rows['a'])[0].toImage().pixelColor(0,0),QColor('blue'))
    def test_real_probe_unverified_hooks_cancel_late_callback(self):
        token=self.request('a')
        self.h.account_states={'a':'verified'};self.h._pilot_core=lambda:None
        self.h._cancel_douyin_shop_avatar=MethodType(N._cancel_douyin_shop_avatar,self.h)
        self.h._cancel_pdd_shop_avatar=MethodType(N._cancel_pdd_shop_avatar,self.h)
        N._probe_identity_unverified(self.h,'a')
        self.assertEqual(self.h.account_states['a'],'unverified')
        self.h.account_states['a']='verified'
        self.finish('a',token,'red');self.assertNotIn('a',self.h._manager_avatar_cache)
    def test_invalidated_worker_still_occupies_slot(self):
        token=self.request('a'); self.request('b');self.h._invalidate_manager_avatar('a')
        with patch('threading.Thread') as thread:
            self.assertIsNone(self.h._manager_avatar_for(self.rows['c']));thread.assert_not_called()
        self.finish('a',token,'red');self.request('c')
    def test_invalidation_during_callback_cannot_revive_after_reverify(self):
        token=self.request('a'); base=self.h._avatar_refresh_context_current; calls=0
        def check(ctx):
            nonlocal calls
            calls+=1
            if calls == 2:
                self.h._invalidate_manager_avatar('a')
            return base(ctx)
        self.h._avatar_refresh_context_current=check
        self.finish('a',token,'red')
        self.assertNotIn('a',self.h._manager_avatar_cache)
    def test_invalidation_during_registry_read_does_not_start_old_request(self):
        original=self.h.registry.get
        def get(sid):
            self.h._invalidate_manager_avatar(sid)
            return original(sid)
        self.h.registry.get=get
        with patch('threading.Thread') as thread:
            self.assertIsNone(self.h._manager_avatar_for(self.rows['a']));thread.assert_not_called()
    def test_same_url_refresh_updates_image_without_dropping_old(self):
        with patch('ui.native_reception.time.monotonic',return_value=100):
            first=self.request('a');self.finish('a',first,'red')
        with patch('ui.native_reception.time.monotonic',return_value=699), patch('threading.Thread') as thread:
            self.assertEqual(self.h._manager_avatar_for(self.rows['a'])[0].toImage().pixelColor(0,0),QColor('red'));thread.assert_not_called()
        with patch('ui.native_reception.time.monotonic',return_value=700), patch('threading.Thread') as thread:
            self.assertEqual(self.h._manager_avatar_for(self.rows['a'])[0].toImage().pixelColor(0,0),QColor('red'));thread.return_value.start.assert_called_once()
            token=self.h._manager_avatar_pending['a'][0];self.finish('a',token,'blue')
        with patch('ui.native_reception.time.monotonic',return_value=701):
            self.assertEqual(self.h._manager_avatar_for(self.rows['a'])[0].toImage().pixelColor(0,0),QColor('blue'))
    def test_failed_refresh_keeps_old_image_and_uses_retry_delay(self):
        with patch('ui.native_reception.time.monotonic',return_value=100):
            token=self.request('a');self.finish('a',token,'red')
        with patch('ui.native_reception.time.monotonic',return_value=700), patch('threading.Thread'):
            self.h._manager_avatar_for(self.rows['a']);token=self.h._manager_avatar_pending['a'][0]
            self.h._on_manager_avatar_loaded(('a',token,b''))
        with patch('ui.native_reception.time.monotonic',return_value=729), patch('threading.Thread') as thread:
            self.assertEqual(self.h._manager_avatar_for(self.rows['a'])[0].toImage().pixelColor(0,0),QColor('red'));thread.assert_not_called()
        with patch('ui.native_reception.time.monotonic',return_value=730), patch('threading.Thread') as thread:
            self.assertIsNotNone(self.h._manager_avatar_for(self.rows['a']));thread.return_value.start.assert_called_once()
    def test_expired_refresh_invalidation_discards_late_bytes(self):
        with patch('ui.native_reception.time.monotonic',return_value=100):
            token=self.request('a');self.finish('a',token,'red')
        with patch('ui.native_reception.time.monotonic',return_value=700), patch('threading.Thread'):
            self.h._manager_avatar_for(self.rows['a']);token=self.h._manager_avatar_pending['a'][0]
            self.h._invalidate_manager_avatar('a');self.finish('a',token,'blue')
            self.assertNotIn('a',self.h._manager_avatar_cache)
    def test_expired_refresh_dispose_discards_late_bytes(self):
        with patch('ui.native_reception.time.monotonic',return_value=100):
            token=self.request('a');self.finish('a',token,'red')
        with patch('ui.native_reception.time.monotonic',return_value=700), patch('threading.Thread'):
            self.h._manager_avatar_for(self.rows['a']);token=self.h._manager_avatar_pending['a'][0]
            self.h._disposed=True;self.h._clear_manager_avatar_state();self.finish('a',token,'blue')
            self.assertNotIn('a',self.h._manager_avatar_cache)
    def test_extreme_aspect_ratios_keep_native_resolution(self):
        for width,height in ((2048,1),(1,2048)):
            image=QImage(width,height,QImage.Format.Format_ARGB32);image.fill(QColor('red'))
            buffer=QBuffer();buffer.open(QIODevice.OpenModeFlag.ReadWrite);image.save(buffer,'PNG')
            token=self.request('a');self.h._on_manager_avatar_loaded(('a',token,bytes(buffer.data())))
            pixmap=self.h._manager_avatar_cache['a'][1]
            self.assertEqual((pixmap.width(),pixmap.height()),(1,1))
            self.h._invalidate_manager_avatar('a')
    def test_dispose_helper_clears_images_and_rejects_pending_callback(self):
        token=self.request('a'); b=self.request('b');self.finish('b',b,'blue')
        self.h._disposed=True;self.h._clear_manager_avatar_state()
        self.assertEqual(self.h._manager_avatar_cache,{});self.assertEqual(self.h._manager_avatar_versions,{})
        self.assertIn('a',self.h._manager_avatar_pending)
        self.finish('a',token,'red');self.assertEqual(self.h._manager_avatar_cache,{})
        self.assertNotIn('a',self.h._manager_avatar_pending)
    def test_success_emits_ready_for_original_store(self):
        token=self.request('a');self.finish('a',token,'red')
        self.h.manager_avatar_ready.emit.assert_called_once_with('a')
    def test_failed_slot_wakes_other_visible_store_after_release(self):
        a=self.request('a'); self.request('b')
        scheduled=[]
        def refresh(sid):
            scheduled.append((sid, len(self.h._manager_avatar_pending)))
            with patch('threading.Thread') as thread:
                self.h._manager_avatar_for(self.rows['a'])
                thread.assert_not_called() # failure is still in backoff
                self.h._manager_avatar_for(self.rows['c'])
                thread.return_value.start.assert_called_once()
        self.h.manager_avatar_ready.emit.side_effect=refresh
        self.h._on_manager_avatar_loaded(('a',a,b''))
        self.assertEqual(scheduled,[('a',1)])
        self.assertIn('c',self.h._manager_avatar_pending)
        self.assertLessEqual(len(self.h._manager_avatar_pending),2)

    def test_invalidated_matching_worker_wakes_but_stale_or_disposed_does_not(self):
        token=self.request('a'); self.h._invalidate_manager_avatar('a')
        self.h._on_manager_avatar_loaded(('a',object(),b''))
        self.h.manager_avatar_ready.emit.assert_not_called()
        self.h._on_manager_avatar_loaded(('a',token,b''))
        self.h.manager_avatar_ready.emit.assert_called_once_with('a')
        self.h.manager_avatar_ready.emit.reset_mock()
        token=self.request('a');self.h._disposed=True
        self.h._on_manager_avatar_loaded(('a',token,b''))
        self.h.manager_avatar_ready.emit.assert_not_called()

    def test_success_wakes_only_after_slot_released(self):
        token=self.request('a'); observed=[]
        self.h.manager_avatar_ready.emit.side_effect=lambda sid:observed.append((sid,sid in self.h._manager_avatar_pending))
        self.finish('a',token,'red')
        self.assertEqual(observed,[('a',False)])
    def test_nested_fleet_pause_blocks_wake_and_new_download_until_failed_close_returns(self):
        from PyQt6.QtCore import QEventLoop
        token=self.request('a');self.h._invalidate_manager_avatar('a')
        self.h._cancel_pilot_once=Mock()
        self.h._fleet_start_timer=SimpleNamespace(stop=Mock())
        self.h._refresh_timer=SimpleNamespace(stop=Mock())
        self.h._idle_prewarm_timer.start(60_000)
        self.assertTrue(self.h._idle_prewarm_timer.isActive())
        self.h.shop_tools_menu=SimpleNamespace(hide=Mock())
        self.h._resources_disposed=False
        observed=[]
        class StopClose(Exception): pass
        def pause(*args,**kwargs):
            self.assertFalse(self.h._idle_prewarm_timer.isActive())
            loop=QEventLoop()
            def nested():
                self.h._on_manager_avatar_loaded(('a',token,b''))
                with patch('threading.Thread') as thread:
                    self.h._manager_avatar_for(self.rows['c'])
                    observed.append((self.h.manager_avatar_ready.emit.call_count,thread.call_count))
                loop.quit()
            QTimer.singleShot(0,nested);loop.exec()
            raise StopClose()
        self.h.fleet=SimpleNamespace(pause=pause)
        with self.assertRaises(StopClose): N.dispose(self.h)
        self.assertEqual(observed,[(0,0)])
        # A failed close must not strand the still-running UI in closing mode.
        with patch('threading.Thread') as thread:
            self.h._manager_avatar_for(self.rows['c'])
            thread.return_value.start.assert_called_once()

    def test_reentrant_dispose_keeps_outer_avatar_close_guard(self):
        self.h._fleet_start_timer=SimpleNamespace(stop=Mock())
        self.h._refresh_timer=SimpleNamespace(stop=Mock())
        self.h.shop_tools_menu=SimpleNamespace(hide=Mock())
        self.h._resources_disposed=False
        observations=[]
        class StopClose(Exception): pass
        def cancel():
            if self.h._manager_avatar_close_depth == 1:
                self.h._resources_disposed=True
                observations.append(N.dispose(self.h))
                self.h._resources_disposed=False
                with patch('threading.Thread') as thread:
                    self.h._manager_avatar_for(self.rows['c'])
                    observations.append((self.h._manager_avatar_close_depth,thread.call_count))
        self.h._cancel_pilot_once=cancel
        self.h.fleet=SimpleNamespace(pause=Mock(side_effect=StopClose()))
        with self.assertRaises(StopClose): N.dispose(self.h)
        self.assertEqual(observations,[True,(1,0)])
        self.assertEqual(self.h._manager_avatar_close_depth,0)
        with patch('threading.Thread') as thread:
            self.h._manager_avatar_for(self.rows['c'])
            thread.return_value.start.assert_called_once()

    def test_wake_receiver_error_does_not_leak_slot_or_escape(self):
        token=self.request('a')
        self.h.manager_avatar_ready.emit.side_effect=RuntimeError('fake receiver error')
        self.h._on_manager_avatar_loaded(('a',token,b''))
        self.assertNotIn('a',self.h._manager_avatar_pending)
        self.assertIn('a',self.h._manager_avatar_retry)

    def test_transient_context_failure_does_not_start_100ms_retry_loop(self):
        with patch('ui.native_reception.time.monotonic',return_value=100):
            token=self.request('a')
            original=self.h._avatar_refresh_context_current
            self.h._avatar_refresh_context_current=lambda _context:False
            started=[]
            def refresh(_sid):
                self.h._avatar_refresh_context_current=original
                with patch('threading.Thread') as thread:
                    self.h._manager_avatar_for(self.rows['a'])
                    started.append(thread.call_count)
            self.h.manager_avatar_ready.emit.side_effect=refresh
            self.h._on_manager_avatar_loaded(('a',token,b''))
            self.assertEqual(started,[0])
            self.assertEqual(self.h._manager_avatar_retry['a'][1],130)

    def test_nested_pause_reentrant_dispose_preserves_pause_calls_and_blocks_avatar(self):
        from PyQt6.QtCore import QEventLoop,QTimer
        token=self.request('a');self.h._invalidate_manager_avatar('a')
        self.h._cancel_pilot_once=Mock();self.h._fleet_start_timer=SimpleNamespace(stop=Mock())
        self.h._refresh_timer=SimpleNamespace(stop=Mock());self.h.shop_tools_menu=SimpleNamespace(hide=Mock())
        self.h._resources_disposed=False;calls=[];observed=[]
        class StopClose(Exception): pass
        def pause(*args,**kwargs):
            calls.append((args,kwargs))
            if len(calls)==1:
                try: N.dispose(self.h)
                except StopClose: pass
                self.assertEqual(self.h._manager_avatar_close_depth,1)
                raise StopClose()
            loop=QEventLoop()
            def nested():
                self.h._on_manager_avatar_loaded(('a',token,b''))
                with patch('threading.Thread') as thread:
                    self.h._manager_avatar_for(self.rows['c'])
                    observed.append((self.h.manager_avatar_ready.emit.call_count,thread.call_count,self.h._manager_avatar_close_depth))
                loop.quit()
            QTimer.singleShot(0,nested);loop.exec();raise StopClose()
        self.h.fleet=SimpleNamespace(pause=pause)
        with self.assertRaises(StopClose): N.dispose(self.h)
        self.assertEqual(calls,[((),{'explicit':False}),((),{'explicit':False})])
        self.assertEqual(observed,[(0,0,2)]);self.assertEqual(self.h._manager_avatar_close_depth,0)

    def test_stale_version_does_not_back_off_new_identity_or_clear_its_new_worker(self):
        token=self.request('a');self.h._manager_avatar_versions['a']=object()
        created=[]
        def refresh(_sid): created.append(self.request('a'))
        self.h.manager_avatar_ready.emit.side_effect=refresh
        self.h._on_manager_avatar_loaded(('a',token,b''))
        self.assertEqual(len(created),1)
        self.assertIs(self.h._manager_avatar_pending['a'][0],created[0])
        self.assertNotIn('a',self.h._manager_avatar_retry)

    def test_changed_binding_does_not_inherit_old_context_backoff(self):
        token=self.request('a');self.bind['a']=('identity','rebound')
        started=[]
        def refresh(_sid):
            with patch('threading.Thread') as thread:
                self.h._manager_avatar_for(self.rows['a'])
                started.append(thread.call_count)
        self.h.manager_avatar_ready.emit.side_effect=refresh
        self.h._on_manager_avatar_loaded(('a',token,b''))
        self.assertEqual(started,[1])
        self.assertEqual(self.h._manager_avatar_pending['a'][1][3],('identity','rebound'))
        self.assertNotIn('a',self.h._manager_avatar_retry)

    def test_lru_capacity_and_small_scaled_images(self):
        for i in range(260):
            sid=str(i);self.rows[sid]=dict(session_id=sid,platform='pinduoduo',identity_verified=True,shop_id=sid,user_id=sid,profile_dir=sid);self.bind[sid]=('identity',sid);self.h.browsers[sid]=object();t=object();v=object();self.h._manager_avatar_versions[sid]=v;self.h._manager_avatar_pending[sid]=(t,(sid,self.url,'pinduoduo',self.bind[sid]),v);self.finish(sid,t,'red')
        self.assertEqual(len(self.h._manager_avatar_cache),256);self.assertNotIn('0',self.h._manager_avatar_cache);self.assertEqual(self.h._manager_avatar_cache['259'][1].width(),8)
