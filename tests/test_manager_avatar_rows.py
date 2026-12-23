import unittest
from unittest.mock import Mock,patch
from PyQt6.QtGui import QPixmap,QColor
from PyQt6.QtWidgets import QLabel,QCheckBox
from tests.test_shop_manager_compact_rows import ShopManagerCompactRowsTests

class ManagerAvatarRows(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ShopManagerCompactRowsTests.setUpClass(); cls.app=ShopManagerCompactRowsTests.app
    def setUp(self):
        self.fx=ShopManagerCompactRowsTests(methodName='runTest');self.fx.setUp()
        self.ui,self.host,self.registry=self.fx.ui,self.fx.host,self.fx.registry
        with patch('core.embedded_sessions._report_shop_binding'):
            self.registry.bind_verified_identity(self.fx.a['session_id'], {'success':True,'platform':'pinduoduo','shop_id':'fake-shop','user_id':'fake-user'})
        self.host.account_states[self.fx.a['session_id']]='verified'
        self.ui.resize(1300,650);self.app.processEvents();self.ui.refresh_sessions();self.app.processEvents()
        self.sid=self.fx.a['session_id'];self.host._identity_epochs={self.sid:0}
        self.image=QPixmap(8,8);self.image.fill(QColor('red'));self.version=object();self.host._manager_avatar_versions={self.sid:self.version,self.fx.b['session_id']:self.version}
    def tearDown(self): self.fx.tearDown()
    def label(self): return self.ui.table.cellWidget(self.fx.row(self.sid),1).findChild(QLabel,'managerShopAvatar')
    def test_late_image_updates_without_rebuilding_switch_or_selection(self):
        self.host._manager_avatar_for=Mock(return_value=None);self.ui.refresh_sessions();self.app.processEvents()
        index=self.fx.row(self.sid);self.ui.table.selectRow(index)
        switch=self.ui.table.cellWidget(index,3).findChild(QCheckBox)
        self.host._manager_avatar_for.return_value=(self.image,self.version)
        self.ui.refresh_sessions();self.app.processEvents()
        self.assertIn('店铺头像',self.label().accessibleName())
        self.assertIs(switch,self.ui.table.cellWidget(self.fx.row(self.sid),3).findChild(QCheckBox))
        self.assertEqual(self.ui._selected_sid(),self.sid);self.host.fleet.set_enabled.assert_not_called()
    def test_hidden_then_reopened_rechecks(self):
        self.host._manager_avatar_for=Mock(return_value=(self.image,self.version))
        self.ui.hide();self.ui.refresh_sessions();self.host._manager_avatar_for.assert_not_called()
        self.ui.show();self.ui.refresh_sessions();self.app.processEvents()
        self.assertIn('店铺头像',self.label().accessibleName())
    def test_existing_verified_image_remains_during_getter_refresh(self):
        self.host._manager_avatar_for=Mock(return_value=(self.image,self.version));self.ui.refresh_sessions()
        observed=[]
        def getter(row):
            if row['session_id']==self.sid: observed.append(self.label().accessibleName())
            return (self.image,self.version)
        self.host._manager_avatar_for.side_effect=getter;self.ui.refresh_sessions()
        self.assertEqual(len(observed),1);self.assertIn('店铺头像',observed[0])
    def test_registry_read_failure_clears_photo_and_recovery_restores_without_switch_action(self):
        self.host._manager_avatar_for=Mock(return_value=(self.image,self.version));self.ui.refresh_sessions()
        self.assertIn('店铺头像',self.label().accessibleName())
        switch=self.ui.table.cellWidget(self.fx.row(self.sid),3).findChild(QCheckBox)
        with patch.object(self.registry,'list_sessions',side_effect=RuntimeError('offline')):
            self.ui.refresh_sessions()
        self.assertIn('平台头像',self.label().accessibleName());self.host.fleet.set_enabled.assert_not_called()
        self.ui.refresh_sessions();self.assertIn('店铺头像',self.label().accessibleName())
    def test_filter_scope_invalid_clears_photo_until_new_snapshot(self):
        self.host._manager_avatar_for=Mock(return_value=(self.image,self.version));self.ui.refresh_sessions()
        self.assertIn('店铺头像',self.label().accessibleName())
        self.ui._invalidate_platform_scope()
        self.assertIn('平台头像',self.label().accessibleName());self.host.fleet.set_enabled.assert_not_called()
        self.ui.refresh_sessions();self.assertIn('店铺头像',self.label().accessibleName())
    def test_invalidation_clears_visible_label_before_timer(self):
        self.host._manager_avatar_for=Mock(return_value=(self.image,self.version));self.ui.refresh_sessions()
        self.assertIn('店铺头像',self.label().accessibleName())
        self.assertIn('店铺头像', self.label().toolTip())
        self.ui._clear_manager_avatar(self.sid)
        self.assertIn('平台头像',self.label().accessibleName())
        self.assertIn('平台头像', self.label().toolTip())
        self.assertIn('拼多多', self.label().toolTip())
        self.assertNotIn('店铺头像', self.label().toolTip())
    def test_invalidation_during_second_registry_read_does_not_draw(self):
        self.host._manager_avatar_for=Mock(return_value=(self.image,self.version));self.ui.refresh_sessions()
        original=self.registry.get; trigger=[False]
        def getter(row):
            if row['session_id']==self.sid: trigger[0]=True
            return (self.image,self.version)
        def get(sid):
            value=original(sid)
            if trigger[0] and sid==self.sid:
                trigger[0]=False;self.host._manager_avatar_versions[sid]=object();self.ui._clear_manager_avatar(sid)
            return value
        from unittest.mock import patch
        self.host._manager_avatar_for.side_effect=getter
        with patch.object(self.registry,'get',side_effect=get): self.ui.refresh_sessions()
        self.assertIn('平台头像',self.label().accessibleName())

    def test_profile_or_verification_change_after_getter_does_not_draw(self):
        for field,value in (('profile_dir','fake-other-profile'),('identity_verified',False)):
            with self.subTest(field=field):
                self.host._manager_avatar_for=Mock(return_value=(self.image,self.version)); self.ui.refresh_sessions()
                self.assertIn('店铺头像',self.label().accessibleName())
                original=self.registry.get; trigger=[False]
                def getter(row):
                    if row['session_id']==self.sid: trigger[0]=True
                    return self.image,self.version
                def get(sid):
                    row=original(sid)
                    if trigger[0] and sid == self.sid:
                        trigger[0]=False; return dict(row,**{field:value})
                    return row
                self.host._manager_avatar_for.side_effect=getter
                with patch.object(self.registry,'get',side_effect=get): self.ui.refresh_sessions()
                self.assertIn('平台头像',self.label().accessibleName())
                self.host.fleet.set_enabled.assert_not_called()

    def test_rebound_during_getter_does_not_show_old_image(self):
        self.host._manager_avatar_for=Mock(return_value=(self.image,self.version));self.ui.refresh_sessions()
        self.assertIn('店铺头像',self.label().accessibleName())
        def changed(row):
            if row['session_id']==self.sid: self.host._identity_epochs[self.sid]+=1
            return (self.image,self.version)
        self.host._manager_avatar_for.side_effect=changed;self.ui.refresh_sessions();self.app.processEvents()
        self.assertIn('平台头像',self.label().accessibleName())
        self.host.fleet.set_enabled.assert_not_called()

class ManagerAvatarViewport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])
    def test_tail_shops_beyond_cache_capacity_become_reachable_on_scroll(self):
        from types import SimpleNamespace
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QTableWidget,QTableWidgetItem,QWidget,QVBoxLayout
        from ui.reception_shop_manager import ReceptionShopManagerUI
        table=QTableWidget(300,2);table.resize(300,210)
        rows=[]; calls=[]
        for i in range(300):
            sid=str(i);session={'session_id':sid,'platform':'douyin'};rows.append(session)
            item=QTableWidgetItem(sid);item.setData(Qt.ItemDataRole.UserRole,sid);table.setItem(i,0,item)
            box=QWidget();layout=QVBoxLayout(box);label=QLabel();label.setObjectName('managerShopAvatar');layout.addWidget(label);table.setCellWidget(i,1,box);table.setRowHeight(i,28)
        table.show();self.app.processEvents()
        native=SimpleNamespace(_manager_avatar_for=lambda row:calls.append(row['session_id']),_identity_epochs={},_manager_avatar_versions={})
        clear_calls=[]
        fake=SimpleNamespace(table=table,native_reception=native,_platform_icons={},registry=SimpleNamespace(get=lambda sid:rows[int(sid)]),isVisible=lambda:True,_status_refresh_current=lambda epoch:True,_row_is_current=lambda index,sid: table.item(index,0).data(Qt.ItemDataRole.UserRole)==sid,_compact_binding=lambda row:row['session_id'],_clear_manager_avatar=lambda sid:clear_calls.append(sid))
        ReceptionShopManagerUI._sync_manager_avatars(fake,rows,1)
        self.assertLess(len(calls),20); self.assertNotIn('299',calls);self.assertLess(len(clear_calls),20)
        calls.clear();table.verticalScrollBar().setValue(table.verticalScrollBar().maximum());self.app.processEvents()
        ReceptionShopManagerUI._sync_manager_avatars(fake,rows,1)
        self.assertLess(len(calls),20);self.assertIn('299',calls)
        table.close();table.deleteLater();self.app.processEvents()

class ManagerAvatarRealScheduler(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])
    def test_300_stores_tail_reaches_real_bound_scheduler_after_scroll(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from PyQt6.QtCore import Qt
        from PyQt6.QtWidgets import QTableWidget,QTableWidgetItem,QWidget,QVBoxLayout
        from tests.test_manager_avatar_bound import ManagerAvatarBound
        from ui.reception_shop_manager import ReceptionShopManagerUI
        probe=ManagerAvatarBound(methodName='runTest');probe.setUp();host=probe.h;host._identity_epochs={}
        table=QTableWidget(300,2);table.resize(300,210);rows=[]
        for i in range(300):
            sid=str(i);row=dict(session_id=sid,platform='pinduoduo',identity_verified=True,shop_id=sid,user_id=sid,profile_dir=sid)
            rows.append(row);probe.rows[sid]=row;probe.bind[sid]=('identity',sid);host.browsers[sid]=object()
            item=QTableWidgetItem(sid);item.setData(Qt.ItemDataRole.UserRole,sid);table.setItem(i,0,item)
            box=QWidget();layout=QVBoxLayout(box);label=QLabel();label.setObjectName('managerShopAvatar');layout.addWidget(label);table.setCellWidget(i,1,box);table.setRowHeight(i,28)
        table.show();self.app.processEvents()
        fake=SimpleNamespace(table=table,native_reception=host,_platform_icons={},registry=SimpleNamespace(get=lambda sid:probe.rows[sid]),isVisible=lambda:True,_status_refresh_current=lambda _:True,_row_is_current=lambda index,sid:table.item(index,0).data(Qt.ItemDataRole.UserRole)==sid,_compact_binding=lambda row:(row['session_id'],row['shop_id']),_clear_manager_avatar=lambda sid:None)
        def pump():
            with patch('threading.Thread'):
                ReceptionShopManagerUI._sync_manager_avatars(fake,rows,1)
            for sid,(token,context,version) in list(host._manager_avatar_pending.items()):
                probe.finish(sid,token,'red')
        for _ in range(8): pump()
        self.assertLessEqual(len(host._manager_avatar_cache),256);self.assertNotIn('299',host._manager_avatar_cache)
        table.verticalScrollBar().setValue(table.verticalScrollBar().maximum());self.app.processEvents()
        for _ in range(8): pump()
        self.assertIn('299',host._manager_avatar_cache);self.assertLessEqual(len(host._manager_avatar_pending),2)
        table.close();table.deleteLater();self.app.processEvents()

class ManagerAvatarSignalChain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        import tempfile
        from pathlib import Path
        from types import SimpleNamespace,MethodType
        from PyQt6.QtCore import QObject,pyqtSignal
        from core.embedded_sessions import EmbeddedSessionRegistry
        from tests.test_reception_shop_manager import FakeNativeHost
        from ui.native_reception import NativeReceptionUI as N
        from ui.reception_shop_manager import ReceptionShopManagerUI
        class Source(QObject):
            invalidated=pyqtSignal(str)
            ready=pyqtSignal(str)
        self.source=Source(); self.folder=tempfile.TemporaryDirectory()
        self.registry=EmbeddedSessionRegistry(Path(self.folder.name)/'sessions.json')
        self.session=self.registry.create('douyin','假店');self.sid=self.session['session_id']
        with patch('core.embedded_sessions._report_shop_binding'):
            self.registry.bind_verified_identity(self.sid, {'success':True,'platform':'douyin','shop_id':'fake-shop','user_id':'fake-user'})
        self.host=FakeNativeHost(self.registry);self.host.manager_avatar_invalidated=self.source.invalidated;self.host.manager_avatar_ready=self.source.ready
        self.host._manager_avatar_cache={};self.host._manager_avatar_pending={};self.host._manager_avatar_retry={};self.host._manager_avatar_versions={self.sid:object()}
        self.host._identity_epochs={self.sid:0};self.host.account_states[self.sid]='verified';self.host._pilot_core=lambda:None
        self.host._invalidate_manager_avatar=MethodType(N._invalidate_manager_avatar,self.host)
        self.host._cancel_douyin_shop_avatar=MethodType(N._cancel_douyin_shop_avatar,self.host)
        self.host._cancel_pdd_shop_avatar=MethodType(N._cancel_pdd_shop_avatar,self.host)
        self.host._fleet_store_text=lambda _:'待核验'
        self.host.fleet=SimpleNamespace(store_metadata=lambda _: {'desired':False},metadata=lambda:{'ready':0,'preparing':0,'source_ready':0,'total':1},set_enabled=Mock(),set_ai_enabled=Mock(),pause=Mock())
        self.image=QPixmap(8,8);self.image.fill(QColor('red'))
        self.host._manager_avatar_for=lambda row:(self.image,self.host._manager_avatar_versions[row['session_id']])
        self.ui=ReceptionShopManagerUI(self.host);self.ui.refresh_timer.stop();self.ui.resize(1300,650);self.ui.show();self.app.processEvents();self.ui.refresh_sessions()
    def tearDown(self):
        from PyQt6 import sip
        if not sip.isdeleted(self.ui): self.ui.close();self.ui.deleteLater();self.app.processEvents()
        self.folder.cleanup()
    def label(self): return self.ui.table.cellWidget(0,1).findChild(QLabel,'managerShopAvatar')
    def test_probe_signal_clears_shown_avatar_without_timer(self):
        from ui.native_reception import NativeReceptionUI as N
        self.assertIn('店铺头像',self.label().accessibleName())
        self.host._manager_avatar_cache[self.sid]=('fake',self.image,object())
        self.host.account_states[self.sid]='verified'
        N._probe_identity_unverified(self.host,self.sid)
        self.assertEqual(self.host.account_states[self.sid],'unverified')
        self.app.processEvents()
        self.assertIn('平台头像',self.label().accessibleName())
    def test_old_queued_invalidation_cannot_erase_newer_verified_avatar(self):
        self.host._manager_avatar_cache[self.sid]=('fake',self.image,object())
        self.host._invalidate_manager_avatar(self.sid)
        self.image=QPixmap(8,8);self.image.fill(QColor('blue'))
        self.ui._sync_manager_avatars(self.ui._manager_avatar_sessions,self.ui._status_refresh_epoch)
        self.assertEqual(self.label().pixmap().toImage().pixelColor(14,14),QColor('blue'))
        self.app.processEvents()
        self.assertIn('店铺头像',self.label().accessibleName())
        self.assertEqual(self.label().pixmap().toImage().pixelColor(14,14),QColor('blue'))
        self.host.fleet.set_enabled.assert_not_called()

    def test_queued_invalidation_still_clears_old_avatar_while_new_image_pending(self):
        self.host._manager_avatar_cache[self.sid]=('fake',self.image,object())
        self.host._invalidate_manager_avatar(self.sid)
        self.app.processEvents()
        self.assertIn('平台头像',self.label().accessibleName())
        self.host.fleet.set_enabled.assert_not_called()

    def test_new_identity_drawn_during_queued_clear_is_preserved(self):
        self.host._manager_avatar_cache[self.sid]=('fake',self.image,object())
        self.host._invalidate_manager_avatar(self.sid)
        original=self.ui._row_is_current; entered=[]
        def reenter(row,sid):
            if sid==self.sid and not entered:
                entered.append(True)
                self.host._manager_avatar_versions[self.sid]=object()
                self.image=QPixmap(8,8);self.image.fill(QColor('blue'))
                self.ui._sync_manager_avatars(self.ui._manager_avatar_sessions,self.ui._status_refresh_epoch)
            return original(row,sid)
        with patch.object(self.ui,'_row_is_current',side_effect=reenter):
            self.app.processEvents()
        self.assertTrue(entered)
        self.assertEqual(self.label().pixmap().toImage().pixelColor(14,14),QColor('blue'))
        self.assertIn('店铺头像',self.label().accessibleName())
        self.host.fleet.set_enabled.assert_not_called()

    def test_epoch_changed_after_new_draw_before_old_queued_invalidation(self):
        # The old queued event must not preserve a newer image after the current
        # account epoch changes again without another invalidation emission.
        self.host._manager_avatar_cache[self.sid] = ('fake', self.image, object())
        self.host._invalidate_manager_avatar(self.sid)
        self.image=QPixmap(8,8); self.image.fill(QColor('blue'))
        self.ui._sync_manager_avatars(self.ui._manager_avatar_sessions, self.ui._status_refresh_epoch)
        self.assertIn('店铺头像', self.label().accessibleName())
        self.host._identity_epochs[self.sid] += 1
        self.host.account_states[self.sid] = 'unverified'
        self.app.processEvents()
        self.assertIn('平台头像', self.label().accessibleName())

    def test_rebound_registry_does_not_preserve_stale_avatar(self):
        self.host._manager_avatar_cache[self.sid] = ('fake', self.image, object())
        self.host._invalidate_manager_avatar(self.sid)
        self.ui._sync_manager_avatars(self.ui._manager_avatar_sessions, self.ui._status_refresh_epoch)
        original=self.registry.get
        def rebound(sid):
            row=original(sid)
            return dict(row, shop_id='different-shop') if sid == self.sid else row
        with patch.object(self.registry, 'get', side_effect=rebound):
            self.app.processEvents()
        self.assertIn('平台头像', self.label().accessibleName())

    def test_registry_failure_does_not_preserve_avatar(self):
        self.host._manager_avatar_cache[self.sid] = ('fake', self.image, object())
        self.host._invalidate_manager_avatar(self.sid)
        self.ui._sync_manager_avatars(self.ui._manager_avatar_sessions, self.ui._status_refresh_epoch)
        with patch.object(self.registry, 'get', side_effect=RuntimeError('fake read failure')):
            self.app.processEvents()
        self.assertIn('平台头像', self.label().accessibleName())

    def test_new_draw_during_registry_recheck_survives_old_signal(self):
        self.host._manager_avatar_cache[self.sid] = ('fake', self.image, object())
        self.host._invalidate_manager_avatar(self.sid)
        self.ui._sync_manager_avatars(self.ui._manager_avatar_sessions, self.ui._status_refresh_epoch)
        original=self.registry.get; entered=[]
        def reenter(sid):
            if sid == self.sid and not entered:
                entered.append(True)
                self.host._manager_avatar_versions[self.sid] = object()
                self.image=QPixmap(8,8); self.image.fill(QColor('green'))
                self.ui._sync_manager_avatars(self.ui._manager_avatar_sessions, self.ui._status_refresh_epoch)
            return original(sid)
        with patch.object(self.registry, 'get', side_effect=reenter):
            self.app.processEvents()
        self.assertTrue(entered)
        self.assertEqual(self.label().pixmap().toImage().pixelColor(14,14), QColor('green'))
        self.assertIn('店铺头像', self.label().accessibleName())

    def test_revoked_verification_before_old_signal_must_clear(self):
        self.host._manager_avatar_cache[self.sid]=('fake',self.image,object())
        self.host._invalidate_manager_avatar(self.sid)
        self.ui._sync_manager_avatars(self.ui._manager_avatar_sessions,self.ui._status_refresh_epoch)
        original=self.registry.get
        def revoked(sid):
            row=original(sid)
            return dict(row, identity_verified=False) if sid == self.sid else row
        with patch.object(self.registry,'get',side_effect=revoked): self.app.processEvents()
        self.assertIn('平台头像',self.label().accessibleName())

    def test_profile_change_before_old_signal_must_clear(self):
        self.host._manager_avatar_cache[self.sid]=('fake',self.image,object())
        self.host._invalidate_manager_avatar(self.sid)
        self.ui._sync_manager_avatars(self.ui._manager_avatar_sessions,self.ui._status_refresh_epoch)
        original=self.registry.get
        def changed(sid):
            row=original(sid)
            return dict(row, profile_dir='fake-other-profile') if sid == self.sid else row
        with patch.object(self.registry,'get',side_effect=changed): self.app.processEvents()
        self.assertIn('平台头像',self.label().accessibleName())

    def test_profile_changes_during_row_recheck_before_old_signal_finishes(self):
        self.host._manager_avatar_cache[self.sid]=('fake',self.image,object())
        self.host._invalidate_manager_avatar(self.sid)
        self.ui._sync_manager_avatars(self.ui._manager_avatar_sessions,self.ui._status_refresh_epoch)
        self.ui._avatar_update_timer.stop(); self.ui.source_refresh_timer.stop()
        original_get=self.registry.get; original_row=self.ui._row_is_current
        row_calls=[]; changed=[]
        def row_check(row,sid):
            row_calls.append((row,sid))
            if sid == self.sid and len(row_calls) == 2: changed.append(True)
            return original_row(row,sid)
        def get(sid):
            row=original_get(sid)
            return dict(row,profile_dir='fake-other-profile') if sid == self.sid and changed else row
        with patch.object(self.registry,'get',side_effect=get), patch.object(self.ui,'_row_is_current',side_effect=row_check):
            self.app.processEvents()
        self.assertTrue(changed)
        self.assertIn('平台头像',self.label().accessibleName())

    def test_failed_or_cancelled_worker_wakes_lightweight_manager_without_directory_sync(self):
        from types import MethodType
        from ui.native_reception import NativeReceptionUI
        token=object(); self.host._disposed=False
        self.host._manager_avatar_pending[self.sid]=(token,None,object())
        self.host._on_manager_avatar_loaded=MethodType(NativeReceptionUI._on_manager_avatar_loaded,self.host)
        self.ui._avatar_update_timer.stop(); self.ui.source_refresh_timer.stop()
        with patch('core.reception_shop_directory.ReceptionShopDirectory.synchronize') as sync:
            self.host._on_manager_avatar_loaded((self.sid,token,b''))
            self.assertTrue(self.ui._avatar_update_timer.isActive())
            self.assertFalse(self.ui.source_refresh_timer.isActive())
            self.ui._avatar_update_timer.stop(); self.ui._avatar_update_timer.timeout.emit()
            sync.assert_not_called()
            self.host.fleet.set_enabled.assert_not_called()

    def test_ready_signal_schedules_visible_manager_refresh(self):
        self.ui._avatar_update_timer.stop();self.source.ready.emit(self.sid)
        self.assertTrue(self.ui._avatar_update_timer.isActive())
        self.ui._avatar_update_timer.stop()
    def test_avatar_ready_and_scroll_do_not_run_directory_sync(self):
        with patch('core.reception_shop_directory.ReceptionShopDirectory.synchronize') as sync:
            self.ui._schedule_avatar_scroll();self.assertTrue(self.ui._avatar_update_timer.isActive())
            self.ui._avatar_update_timer.stop();self.ui._avatar_update_timer.timeout.emit()
            self.source.ready.emit(self.sid);self.ui._avatar_update_timer.stop();self.ui._avatar_update_timer.timeout.emit()
            sync.assert_not_called()
    def test_invalidation_after_manager_destruction_is_harmless(self):
        from PyQt6.QtCore import QCoreApplication,QEvent
        from PyQt6 import sip
        self.ui.close();self.ui.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);self.app.processEvents()
        self.assertTrue(sip.isdeleted(self.ui))
        self.host._manager_avatar_cache[self.sid]=('fake',self.image,object())
        self.host._invalidate_manager_avatar(self.sid)
        self.assertNotIn(self.sid,self.host._manager_avatar_cache)

class ManagerAvatarRendering(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PyQt6.QtWidgets import QApplication
        cls.app=QApplication.instance() or QApplication([])
    def test_nonsquare_source_has_transparent_corners_and_red_center(self):
        from ui.reception_shop_manager import _rounded_manager_avatar
        source=QPixmap(160,20);source.fill(QColor('red'))
        image=_rounded_manager_avatar(source).toImage()
        self.assertEqual((image.width(),image.height()),(28,28))
        self.assertEqual(image.pixelColor(0,0).alpha(),0)
        self.assertEqual(image.pixelColor(14,14),QColor('red'))
