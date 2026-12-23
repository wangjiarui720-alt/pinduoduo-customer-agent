import unittest, weakref
from types import SimpleNamespace, MethodType
from unittest.mock import Mock, patch
from tests.test_manager_avatar_rows import ManagerAvatarSignalChain
from ui.native_reception import NativeReceptionUI as N

class Page:
    def url(self): return SimpleNamespace(toString=lambda:self.url_value)

class SameUrlPagePromotion(ManagerAvatarSignalChain):
    def prepare(self, swapped=True):
        host=self.host; sid=self.sid; url="https://im.jinritemai.com/pc_seller_v2/main/workspace"
        old_page=Page(); new_page=Page() if swapped else old_page
        old_page.url_value=url; new_page.url_value=url
        browser=SimpleNamespace(_disposed=False,view=SimpleNamespace(page=lambda:new_page))
        host._disposed=False; host.browsers[sid]=browser
        host.douyin_avatar_probe=SimpleNamespace(_pending={},cancel=Mock())
        binding=(None,weakref.ref(old_page),None,0,"fake-shop","fake-user","fake-profile",url)
        host._douyin_page_avatars={sid:(binding,"https://fake.invalid/logo.png")}
        host._pdd_avatar_bindings={};host._pdd_page_avatars={};host._pilot_once=None
        host._invalidate_pilot_navigation=MethodType(N._invalidate_pilot_navigation,host)
        host._manager_avatar_cache[sid]=((sid,"https://fake.invalid/logo.png","douyin",binding), self.image, host._manager_avatar_versions[sid])
        self.assertIn("店铺头像",self.label().accessibleName())
        return host,sid,url,browser,old_page,new_page

    def test_same_url_page_replacement_invalidates_current_avatar(self):
        host,sid,url,browser,old,new=self.prepare()
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertIsNot(host._manager_avatar_versions[sid],original)
        self.assertIn("平台头像",self.label().accessibleName())
        self.assertNotIn(sid,host._douyin_page_avatars)
        host.fleet.set_enabled.assert_not_called()

    def test_same_page_and_url_preserves_avatar(self):
        host,sid,url,browser,old,new=self.prepare(False)
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertIs(host._manager_avatar_versions[sid],original)
        self.assertIn("店铺头像",self.label().accessibleName())

    def test_page_unavailable_invalidates_old_credential(self):
        host,sid,url,browser,old,new=self.prepare()
        browser.view.page=Mock(side_effect=RuntimeError("page destroyed"))
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertIsNot(host._manager_avatar_versions[sid],original)
        self.assertIn("平台头像",self.label().accessibleName())

    def test_delayed_download_cannot_restore_old_page_after_swap(self):
        host,sid,url,browser,old,new=self.prepare()
        token=object();version=host._manager_avatar_versions[sid]
        context=host._manager_avatar_cache[sid][0]
        host._manager_avatar_pending[sid]=(token,context,version)
        host._on_manager_avatar_loaded=MethodType(N._on_manager_avatar_loaded,host)
        N._pilot_location_observed(host,sid,browser,url)
        host._on_manager_avatar_loaded((sid,token,b"stale fake bytes"));self.app.processEvents()
        self.assertNotIn(sid,host._manager_avatar_cache)
        self.assertNotIn(sid,host._manager_avatar_pending)
        self.assertIn("平台头像",self.label().accessibleName())

    def test_reentrant_replacement_does_not_cancel_newer_browser(self):
        host,sid,url,browser,old,new=self.prepare()
        other=SimpleNamespace(_disposed=False)
        def swap():
            host.browsers[sid]=other
            return new
        browser.view.page=swap
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertIs(host._manager_avatar_versions[sid],original)
        host.douyin_avatar_probe.cancel.assert_not_called()

    def test_new_page_controller_pending_must_not_be_cancelled(self):
        host,sid,url,browser,old,new=self.prepare()
        newer=SimpleNamespace(url=url,page=new)
        host.douyin_avatar_probe._pending[sid]=newer
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertIs(host.douyin_avatar_probe._pending[sid],newer)
        host.douyin_avatar_probe.cancel.assert_not_called()
        self.assertNotIn(sid,host._douyin_page_avatars)
        self.assertIn("平台头像",self.label().accessibleName())

    def test_pdd_manager_only_stale_cache_is_invalidated(self):
        host,sid,url,browser,old,new=self.prepare()
        old_binding=host._douyin_page_avatars[sid][0]
        host._douyin_page_avatars={}
        host._manager_avatar_cache[sid]=((sid,"https://fake.invalid/pdd.png","pinduoduo",old_binding),self.image,host._manager_avatar_versions[sid])
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertIsNot(host._manager_avatar_versions[sid],original)
        self.assertIn("平台头像",self.label().accessibleName())

    def test_pdd_manager_only_old_url_is_invalidated_after_confirmed_navigation(self):
        host,sid,url,browser,old,new=self.prepare()
        old_binding=host._douyin_page_avatars[sid][0]
        host._douyin_page_avatars={}
        host._manager_avatar_cache[sid]=((sid,"https://fake.invalid/pdd.png","pinduoduo",old_binding),self.image,host._manager_avatar_versions[sid])
        new.url_value=url+"?next=1";browser.view.url=lambda:new.url()
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,new.url_value);self.app.processEvents()
        self.assertIsNot(host._manager_avatar_versions[sid],original)
        self.assertNotIn(sid,host._manager_avatar_cache)
        self.assertIn("平台头像",self.label().accessibleName())

    def test_late_old_url_event_does_not_invalidate_current_manager_avatar(self):
        host,sid,url,browser,old,new=self.prepare()
        new.url_value=url+"?next=1";browser.view.url=lambda:new.url()
        new_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",new.url_value)
        host._douyin_page_avatars={}
        host._manager_avatar_cache[sid]=((sid,"https://fake.invalid/pdd.png","pinduoduo",new_binding),self.image,host._manager_avatar_versions[sid])
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertIs(host._manager_avatar_versions[sid],original)
        self.assertIn(sid,host._manager_avatar_cache)
        self.assertIn("店铺头像",self.label().accessibleName())

    def test_pdd_cross_url_retains_newer_pending_image(self):
        host,sid,url,browser,old,new=self.prepare()
        old_binding=host._douyin_page_avatars[sid][0];host._douyin_page_avatars={}
        host._manager_avatar_cache[sid]=((sid,"https://fake.invalid/old.png","pinduoduo",old_binding),self.image,host._manager_avatar_versions[sid])
        new.url_value=url+"?next=1";browser.view.url=lambda:new.url()
        new_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",new.url_value)
        token=object();context=(sid,"https://fake.invalid/new.png","pinduoduo",new_binding)
        host._manager_avatar_pending[sid]=(token,context,host._manager_avatar_versions[sid])
        N._pilot_location_observed(host,sid,browser,new.url_value);self.app.processEvents()
        pending=host._manager_avatar_pending[sid]
        self.assertIs(pending[0],token);self.assertIs(pending[1],context)
        self.assertIs(pending[2],host._manager_avatar_versions[sid])
        self.assertIn("平台头像",self.label().accessibleName())

    def test_pdd_cross_url_unreadable_view_preserves_existing_image(self):
        host,sid,url,browser,old,new=self.prepare()
        old_binding=host._douyin_page_avatars[sid][0];host._douyin_page_avatars={}
        host._manager_avatar_cache[sid]=((sid,"https://fake.invalid/old.png","pinduoduo",old_binding),self.image,host._manager_avatar_versions[sid])
        new.url_value=url+"?next=1";browser.view.url=Mock(side_effect=RuntimeError("unavailable"))
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,new.url_value);self.app.processEvents()
        self.assertIs(host._manager_avatar_versions[sid],original)
        self.assertIn(sid,host._manager_avatar_cache)

    def test_pdd_cross_url_reentrant_cache_replacement_is_not_cleared(self):
        host,sid,url,browser,old,new=self.prepare()
        old_binding=host._douyin_page_avatars[sid][0];host._douyin_page_avatars={}
        host._manager_avatar_cache[sid]=((sid,"https://fake.invalid/old.png","pinduoduo",old_binding),self.image,host._manager_avatar_versions[sid])
        new.url_value=url+"?next=1"
        new_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",new.url_value)
        newer=((sid,"https://fake.invalid/new.png","pinduoduo",new_binding),self.image,host._manager_avatar_versions[sid])
        def read_url():
            host._manager_avatar_cache[sid]=newer
            return new.url()
        browser.view.url=read_url
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,new.url_value);self.app.processEvents()
        self.assertIs(host._manager_avatar_versions[sid],original)
        self.assertIs(host._manager_avatar_cache[sid],newer)

    def test_pdd_cross_url_address_changes_during_validation(self):
        host,sid,url,browser,old,new=self.prepare()
        old_binding=host._douyin_page_avatars[sid][0];host._douyin_page_avatars={}
        host._manager_avatar_cache[sid]=((sid,"https://fake.invalid/old.png","pinduoduo",old_binding),self.image,host._manager_avatar_versions[sid])
        new.url_value=url+"?next=1";calls=[]
        def read_url():
            calls.append(True)
            return new.url() if len(calls)==1 else SimpleNamespace(toString=lambda:url+"?next=2")
        browser.view.url=read_url
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,new.url_value);self.app.processEvents()
        self.assertGreaterEqual(len(calls),2)
        self.assertIs(host._manager_avatar_versions[sid],original)
        self.assertIn(sid,host._manager_avatar_cache)

    def test_old_url_event_after_cache_eviction_does_not_clear_rendered_avatar(self):
        host,sid,url,browser,old,new=self.prepare()
        host._douyin_page_avatars={};host._manager_avatar_cache.pop(sid)
        new.url_value=url+"?next=1";browser.view.url=lambda:new.url()
        original=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertIs(host._manager_avatar_versions[sid],original)
        self.assertIn("店铺头像",self.label().accessibleName())

    def test_pdd_manager_only_stale_pending_is_invalidated(self):
        host,sid,url,browser,old,new=self.prepare()
        old_binding=host._douyin_page_avatars[sid][0]
        host._douyin_page_avatars={};host._manager_avatar_cache.pop(sid)
        token=object();version=host._manager_avatar_versions[sid]
        host._manager_avatar_pending[sid]=(token,(sid,"https://fake.invalid/pdd.png","pinduoduo",old_binding),version)
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertIsNone(host._manager_avatar_pending[sid][1])

    def test_new_manager_pending_survives_stale_cache_cleanup(self):
        host,sid,url,browser,old,new=self.prepare()
        old_binding=host._douyin_page_avatars[sid][0]
        new_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",url)
        token=object(); version=host._manager_avatar_versions[sid]
        new_context=(sid,"https://fake.invalid/logo.png","douyin",new_binding)
        host._manager_avatar_pending[sid]=(token,new_context,version)
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        active=host._manager_avatar_pending[sid]
        self.assertIs(active[0],token)
        self.assertIs(active[1],new_context)
        self.assertIs(active[2],host._manager_avatar_versions[sid])
        self.assertIsNot(active[2],version)
        self.assertIn("平台头像",self.label().accessibleName())

    def test_cancel_reentry_must_preserve_newer_page_results(self):
        host,sid,url,browser,old,new=self.prepare()
        old_probe=SimpleNamespace(url=url,page=old)
        host.douyin_avatar_probe._pending[sid]=old_probe
        new_probe=SimpleNamespace(url=url,page=new)
        new_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",url)
        new_entry=(new_binding,"https://fake.invalid/new.png")
        new_token=object();new_version=object()
        def replace(*args,**kwargs):
            host.douyin_avatar_probe._pending[sid]=new_probe
            host._douyin_page_avatars[sid]=new_entry
            host._manager_avatar_versions[sid]=new_version
            host._manager_avatar_cache[sid]=((sid,"https://fake.invalid/new.png","douyin",new_binding),self.image,new_version)
            host._manager_avatar_pending[sid]=(new_token,(sid,"https://fake.invalid/new.png","douyin",new_binding),new_version)
        host.douyin_avatar_probe.cancel.side_effect=replace
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertIs(host.douyin_avatar_probe._pending[sid],new_probe)
        self.assertIs(host._douyin_page_avatars[sid],new_entry)
        self.assertIs(host._manager_avatar_versions[sid],new_version)
        self.assertIs(host._manager_avatar_pending[sid][0],new_token)
        self.assertIsNotNone(host._manager_avatar_pending[sid][1])


    def test_pilot_observes_before_reentrant_avatar_cleanup(self):
        host,sid,url,browser,old,new=self.prepare()
        host.douyin_avatar_probe._pending[sid]=SimpleNamespace(url=url,page=old)
        host._pilot_once=SimpleNamespace(observed_location=Mock())
        def replace(*args,**kwargs):
            host._pilot_once.observed_location.assert_called_once_with(sid,browser,url)
            host.browsers[sid]=SimpleNamespace(_disposed=False)
        host.douyin_avatar_probe.cancel.side_effect=replace
        N._pilot_location_observed(host,sid,browser,url)
        host._pilot_once.observed_location.assert_called_once_with(sid,browser,url)


    def test_page_read_reentry_does_not_cancel_newer_page(self):
        host,sid,url,browser,old,new=self.prepare()
        latest=Page(); latest.url_value=url
        current=[new]; calls=[]
        def read_page():
            calls.append(True)
            result=current[0]
            if len(calls)==1: current[0]=latest
            return result
        browser.view.page=read_page
        latest_binding=(None,weakref.ref(latest),None,0,"fake-shop","fake-user","fake-profile",url)
        host._douyin_page_avatars[sid]=(latest_binding,"https://fake.invalid/new.png")
        host._manager_avatar_cache[sid]=((sid,"https://fake.invalid/new.png","douyin",latest_binding),self.image,host._manager_avatar_versions[sid])
        newer=SimpleNamespace(url=url,page=latest);host.douyin_avatar_probe._pending[sid]=newer
        version=host._manager_avatar_versions[sid]
        N._pilot_location_observed(host,sid,browser,url);self.app.processEvents()
        self.assertGreaterEqual(len(calls),2)
        self.assertIs(host._manager_avatar_versions[sid],version)
        self.assertIs(host.douyin_avatar_probe._pending[sid],newer)
        host.douyin_avatar_probe.cancel.assert_not_called()

    def test_pilot_logic_runs_before_added_avatar_page_reads(self):
        host,sid,url,browser,old,new=self.prepare()
        events=[]
        host._pilot_once=SimpleNamespace(observed_location=lambda *a:events.append("once"))
        host._invalidate_pilot_navigation=lambda *a:events.append("pilot") or False
        browser.view.page=lambda:events.append("avatar_page_read") or new
        N._pilot_location_observed(host,sid,browser,url)
        self.assertEqual(events[:3],["once","pilot","avatar_page_read"])

    def test_new_page_worker_reentry_frees_slot_and_wakes_retry(self):
        import time
        host,sid,url,browser,old,new=self.prepare()
        new_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",url)
        token=object(); version=host._manager_avatar_versions[sid]
        new_context=(sid,"https://fake.invalid/new.png","douyin",new_binding)
        host._manager_avatar_pending[sid]=(token,new_context,version)
        host._on_manager_avatar_loaded=MethodType(N._on_manager_avatar_loaded,host)
        host._manager_avatar_close_depth=0;host._manager_avatar_retry={}
        entered=[]
        def current(context):
            if not entered:
                entered.append(True)
                N._pilot_location_observed(host,sid,browser,url)
            return True
        host._avatar_refresh_context_current=current
        self.ui._avatar_update_timer.stop()
        from PyQt6.QtCore import QBuffer, QIODevice
        from PyQt6.QtGui import QImage, QColor
        image=QImage(8,8,QImage.Format.Format_ARGB32);image.fill(QColor('blue'))
        buffer=QBuffer();buffer.open(QIODevice.OpenModeFlag.ReadWrite);image.save(buffer,'PNG')
        host._avatar_image_complete=N._avatar_image_complete
        host._on_manager_avatar_loaded((sid,token,bytes(buffer.data())))
        self.assertTrue(entered)
        self.assertNotIn(sid,host._manager_avatar_pending)
        self.assertIs(host._manager_avatar_cache[sid][0],new_context)
        self.assertIs(host._manager_avatar_cache[sid][2],host._manager_avatar_versions[sid])
        self.assertEqual(host._manager_avatar_cache[sid][1].toImage().pixelColor(0,0),QColor('blue'))
        self.assertGreater(host._manager_avatar_retry[sid][1],time.monotonic()+500)
        self.assertTrue(self.ui._avatar_update_timer.isActive())

    def test_true_invalidation_during_worker_cannot_be_revived(self):
        host,sid,url,browser,old,new=self.prepare()
        new_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",url)
        token=object(); version=host._manager_avatar_versions[sid]
        context=(sid,"https://fake.invalid/new.png","douyin",new_binding)
        host._manager_avatar_pending[sid]=(token,context,version)
        host._on_manager_avatar_loaded=MethodType(N._on_manager_avatar_loaded,host)
        host._manager_avatar_close_depth=0;host._manager_avatar_retry={}
        entered=[]
        def check(_):
            if not entered:
                entered.append(True);host._invalidate_manager_avatar(sid)
                host.account_states[sid]='verified'
            return True
        host._avatar_refresh_context_current=check
        host._on_manager_avatar_loaded((sid,token,b"fake"))
        self.assertTrue(entered);self.assertNotIn(sid,host._manager_avatar_pending)
        self.assertNotIn(sid,host._manager_avatar_cache)

    def test_replaced_token_during_worker_is_never_cleared(self):
        host,sid,url,browser,old,new=self.prepare()
        new_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",url)
        token=object();replacement=object();version=host._manager_avatar_versions[sid]
        context=(sid,"https://fake.invalid/new.png","douyin",new_binding)
        host._manager_avatar_pending[sid]=(token,context,version)
        host._on_manager_avatar_loaded=MethodType(N._on_manager_avatar_loaded,host)
        host._manager_avatar_close_depth=0;entered=[]
        old_entry=host._manager_avatar_cache[sid]
        def check(_):
            if not entered:
                entered.append(True);host._manager_avatar_pending[sid]=(replacement,context,version)
            return True
        host._avatar_refresh_context_current=check
        host._on_manager_avatar_loaded((sid,token,b"fake"))
        self.assertIs(host._manager_avatar_pending[sid][0],replacement)
        self.assertIs(host._manager_avatar_cache[sid],old_entry)

    def test_evicted_version_is_not_resurrected_during_worker(self):
        host,sid,url,browser,old,new=self.prepare()
        new_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",url)
        token=object();version=host._manager_avatar_versions[sid]
        context=(sid,"https://fake.invalid/new.png","douyin",new_binding)
        host._manager_avatar_pending[sid]=(token,context,version)
        host._on_manager_avatar_loaded=MethodType(N._on_manager_avatar_loaded,host)
        host._manager_avatar_close_depth=0;entered=[]
        def check(_):
            if not entered:
                entered.append(True);host._manager_avatar_versions.pop(sid);host._manager_avatar_versions[sid]=object()
            return True
        host._avatar_refresh_context_current=check
        host._on_manager_avatar_loaded((sid,token,b"fake"))
        self.assertNotIn(sid,host._manager_avatar_pending)
        self.assertIsNot(host._manager_avatar_versions[sid],version)

    def test_two_consecutive_page_swaps_reject_intermediate_worker(self):
        host,sid,url,browser,old,new=self.prepare()
        current=[new];browser.view.page=lambda:current[0]
        middle_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",url)
        token=object();version=host._manager_avatar_versions[sid]
        context=(sid,"https://fake.invalid/middle.png","douyin",middle_binding)
        host._manager_avatar_pending[sid]=(token,context,version)
        N._pilot_location_observed(host,sid,browser,url)
        self.assertIsNotNone(host._manager_avatar_pending[sid][1])
        last=Page();last.url_value=url;current[0]=last
        N._pilot_location_observed(host,sid,browser,url)
        self.assertIsNone(host._manager_avatar_pending[sid][1])
        host._on_manager_avatar_loaded=MethodType(N._on_manager_avatar_loaded,host)
        host._on_manager_avatar_loaded((sid,token,b"fake"))
        self.assertNotIn(sid,host._manager_avatar_cache)

    def test_platform_browser_promotion_same_url_clears_old_page_avatar(self):
        from ui.platform_browser import PlatformBrowser
        host,sid,url,browser,old,new=self.prepare()
        current=[old]
        browser.view=SimpleNamespace(page=lambda:current[0],setPage=lambda page:current.__setitem__(0,page))
        browser.session={'platform':'douyin','entry_url':url}
        browser._page=old; browser._page_loading=False
        browser._popup_pages={new:(SimpleNamespace(close=Mock()),object())}
        browser._popup_loading={new:False};browser._popup_login_pages=set()
        browser._handoff=SimpleNamespace(cancel=Mock(),observe=Mock(return_value=None))
        browser._fullscreen=Mock();browser.page_title=SimpleNamespace(emit=Mock())
        browser.page_state=SimpleNamespace(emit=Mock())
        browser.location_observed=SimpleNamespace(emit=lambda observed:N._pilot_location_observed(host,sid,browser,observed))
        browser._observe_main_location=MethodType(PlatformBrowser._observe_main_location,browser)
        old.deleteLater=Mock();new.setParent=Mock();new.title=lambda:'fake'
        new.fullScreenRequested=SimpleNamespace(connect=Mock())
        new.loadingChanged = SimpleNamespace(connect=Mock())
        browser._track_login_load = Mock()
        browser._failed_login_load = (old, url)
        original=host._manager_avatar_versions[sid]
        with patch.object(PlatformBrowser,'_watch_page_zoom'), patch.object(PlatformBrowser,'_schedule_page_zoom'):
            PlatformBrowser._promote_popup_page(browser,new)
        self.app.processEvents()
        self.assertIs(current[0],new)
        self.assertIsNone(browser._failed_login_load)
        new.loadingChanged.connect.assert_called_once_with(browser._track_login_load)
        self.assertIsNot(host._manager_avatar_versions[sid],original)
        self.assertIn('平台头像',self.label().accessibleName())
        host.fleet.set_enabled.assert_not_called()

    def test_new_worker_rebase_during_second_binding_check_still_publishes(self):
        from PyQt6.QtCore import QBuffer, QIODevice
        from PyQt6.QtGui import QImage, QColor
        host,sid,url,browser,old,new=self.prepare()
        new_binding=(None,weakref.ref(new),None,0,"fake-shop","fake-user","fake-profile",url)
        token=object();version=host._manager_avatar_versions[sid]
        context=(sid,"https://fake.invalid/new.png","douyin",new_binding)
        host._manager_avatar_pending[sid]=(token,context,version)
        host._on_manager_avatar_loaded=MethodType(N._on_manager_avatar_loaded,host)
        host._manager_avatar_close_depth=0;host._manager_avatar_retry={};checks=[]
        def current(_):
            checks.append(True)
            if len(checks)==2: N._pilot_location_observed(host,sid,browser,url)
            return True
        host._avatar_refresh_context_current=current
        image=QImage(8,8,QImage.Format.Format_ARGB32);image.fill(QColor('blue'))
        buf=QBuffer();buf.open(QIODevice.OpenModeFlag.ReadWrite);image.save(buf,'PNG')
        host._avatar_image_complete=N._avatar_image_complete
        host._on_manager_avatar_loaded((sid,token,bytes(buf.data())))
        self.assertGreaterEqual(len(checks),2)
        self.assertNotIn(sid,host._manager_avatar_pending)
        self.assertIs(host._manager_avatar_cache[sid][0],context)
        self.assertIs(host._manager_avatar_cache[sid][2],host._manager_avatar_versions[sid])
        self.assertEqual(host._manager_avatar_cache[sid][1].toImage().pixelColor(0,0),QColor('blue'))

class RealBindingRebase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests.test_douyin_avatar_probe import DouyinProbeTests
        DouyinProbeTests.setUpClass()

    def test_real_page_binding_allows_only_new_page_worker_rebase(self):
        from tests.test_douyin_avatar_probe import DouyinProbeTests, URL
        from tests.test_pdd_shop_avatar_controller import FakePage
        from PyQt6.QtCore import QBuffer, QIODevice
        from PyQt6.QtGui import QImage, QPixmap, QColor
        from unittest.mock import patch
        fixture=DouyinProbeTests('test_only_fixed_category_emitted')
        with patch('core.embedded_sessions._report_shop_binding'):
            fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        host=fixture.f.host;sid=fixture.sid;old_page=fixture.page;profile=fixture.profile
        class Browser: pass
        browser=Browser();browser._disposed=False;browser.session=fixture.browser.session
        browser.profile=profile;browser.current_route_kind='chat_url';page=[old_page]
        browser.view=SimpleNamespace(page=lambda:page[0],url=lambda:page[0].url())
        host.browsers[sid]=browser;host._pilot_core=lambda:None;host._pilot_once=None
        host._invalidate_pilot_navigation=lambda *a:False
        host.douyin_avatar_probe=SimpleNamespace(_pending={})
        host._douyin_page_avatars={};host._douyin_avatar_bindings={}
        host._pdd_page_avatars={};host._pdd_avatar_bindings={}
        host._manager_avatar_cache={};host._manager_avatar_pending={}
        host._manager_avatar_versions={sid:object()};host._manager_avatar_retry={}
        host._manager_avatar_close_depth=0
        host.manager_avatar_invalidated=SimpleNamespace(emit=Mock())
        host.manager_avatar_ready=SimpleNamespace(emit=Mock())
        for name in ('_douyin_avatar_binding','_douyin_avatar_binding_current',
                     '_avatar_url_for','_avatar_refresh_context_current','_on_manager_avatar_loaded'):
            setattr(host,name,MethodType(getattr(N,name),host))
        host._avatar_image_complete=N._avatar_image_complete
        old_binding=host._douyin_avatar_binding(sid,browser);self.assertIsNotNone(old_binding)
        logo='https://img.ecombdimg.com/fixture.png';version=host._manager_avatar_versions[sid]
        red=QPixmap(8,8);red.fill(QColor('red'))
        host._manager_avatar_cache[sid]=((sid,logo,'douyin',old_binding),red,version)
        new_page=FakePage(profile);new_page.current_url=URL;page[0]=new_page
        new_binding=host._douyin_avatar_binding(sid,browser);self.assertIsNotNone(new_binding)
        host._douyin_page_avatars[sid]=(new_binding,logo)
        token=object();context=(sid,logo,'douyin',new_binding)
        host._manager_avatar_pending[sid]=(token,context,version)
        original_get=host.registry.get;entered=[]
        def get(key):
            if key==sid and not entered:
                entered.append(True)
                N._pilot_location_observed(host,sid,browser,URL)
            return original_get(key)
        image=QImage(8,8,QImage.Format.Format_ARGB32);image.fill(QColor('blue'))
        buf=QBuffer();buf.open(QIODevice.OpenModeFlag.ReadWrite);image.save(buf,'PNG')
        with patch.object(host.registry,'get',side_effect=get):
            host._on_manager_avatar_loaded((sid,token,bytes(buf.data())))
        self.assertTrue(entered)
        self.assertNotIn(sid,host._manager_avatar_pending)
        self.assertIs(host._manager_avatar_cache[sid][0],context)
        self.assertEqual(host._manager_avatar_cache[sid][1].toImage().pixelColor(0,0),QColor('blue'))
        self.assertIs(host._manager_avatar_cache[sid][2],host._manager_avatar_versions[sid])
        host.manager_avatar_invalidated.emit.assert_called_once_with(sid)

if __name__ == "__main__": unittest.main()
