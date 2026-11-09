"""Red/green tests through real PlatformBrowser and NativeReceptionUI entry points.
Only fake Qt browser/profile/transport/registry. No real user data or platform.
"""
import time
import unittest
from types import SimpleNamespace
from unittest.mock import patch
from PyQt6.QtCore import QObject,pyqtSignal
from tests import test_pilot_qt_cdp_integration as pilot_fixture
from ui.platform_browser import PlatformBrowser

class Emissions(QObject):
    page_state=pyqtSignal(str,str)
    location_observed=pyqtSignal(str)

class ActualSpaRouteGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):pilot_fixture.PilotQtCdpIntegrationTests.setUpClass()

    def setUp(self):
        self.t=pilot_fixture.PilotQtCdpIntegrationTests('test_pilot_card_reports_real_running_and_stopped_state_without_writing_preference')
        self.t.setUp();self.addCleanup(self.t.doCleanups);self.t.start_pilot()
        t=self.t;b=t.fixture.browser
        b.session=t.fixture.registry.get(t.sid)
        b._page_loading=False;b._page=b.view.page()
        b._handoff=SimpleNamespace(observe=lambda *a,**k:None)
        self.emitter=Emissions();b.page_state=self.emitter.page_state
        b.location_observed=self.emitter.location_observed
        self.emitter.location_observed.connect(lambda url:t.ui._pilot_location_observed(t.sid,b,url))
        self.emitter.page_state.connect(lambda kind,text:t.ui._owned_page_state_changed(t.sid,b,kind,text))
        self.browser=b
        self.url=["https://im.jinritemai.com/pc_seller_v2/main/workspace"]
        b.view.url=lambda:SimpleNamespace(toString=lambda:self.url[0])

    def navigate(self,url):
        self.url[0]=url
        with patch.object(PlatformBrowser,'_schedule_page_zoom'):
            PlatformBrowser._observe_main_location(self.browser,url)

    def test_actual_spa_work_order_navigation_stops_synchronously_and_does_not_resume(self):
        t=self.t; before=t.ui._identity_epochs[t.sid]
        other='https://im.jinritemai.com/pc_seller_v2/main/task-order/pigeon'
        chat='https://im.jinritemai.com/pc_seller_v2/main/workspace'
        self.navigate(other)
        self.assertEqual(self.browser.current_route_kind,'other')
        self.assertGreater(t.ui._identity_epochs[t.sid],before)
        self.assertFalse(t.fixture.core.pilot_active(t.sid))
        self.assertFalse(t.runtime.metadata(t.sid)['enabled'])
        self.assertIn('重新开启',t.ui.pilot_notice.text())
        self.assertFalse(t.fixture.registry.get(t.sid)['auto_reply_enabled'])
        self.assertEqual(t.fixture.transport.sends,[])
        self.navigate(chat)
        self.assertFalse(t.fixture.core.pilot_active(t.sid))
        self.assertFalse(t.runtime.metadata(t.sid)['enabled'])
        self.assertEqual(t.fixture.transport.sends,[])

    def test_chat_query_change_revokes_and_return_cannot_revive(self):
        t=self.t;before=t.ui._identity_epochs[t.sid]
        chat='https://im.jinritemai.com/pc_seller_v2/main/workspace'
        self.navigate(chat+'?synthetic=changed')
        self.assertEqual(self.browser.current_route_kind,'chat_url')
        self.assertGreater(t.ui._identity_epochs[t.sid],before)
        self.assertFalse(t.fixture.core.pilot_active(t.sid))
        self.assertFalse(t.runtime.metadata(t.sid)['enabled'])
        self.navigate(chat)
        self.assertFalse(t.fixture.core.pilot_active(t.sid))
        self.assertEqual(t.fixture.transport.sends,[])

    def test_stale_url_event_is_not_hidden_by_current_view_url(self):
        t=self.t; before=t.ui._identity_epochs[t.sid]
        chat='https://im.jinritemai.com/pc_seller_v2/main/workspace'
        # Event reports an earlier changed URL while view.url() has already
        # returned to the original URL. Both are real UI code entry points.
        self.url[0]=chat
        with patch.object(PlatformBrowser,'_schedule_page_zoom'):
            PlatformBrowser._observe_main_location(self.browser,chat+'?synthetic=changed')
        self.assertGreater(t.ui._identity_epochs[t.sid],before)
        self.assertFalse(t.fixture.core.pilot_active(t.sid))
        self.assertFalse(t.runtime.metadata(t.sid)['enabled'])
        self.assertEqual(t.fixture.transport.sends,[])

    def test_stale_browser_and_other_store_navigation_do_not_revoke_current_pilot(self):
        t=self.t;before=t.ui._identity_epochs[t.sid]
        old_browser=SimpleNamespace(_disposed=False)
        changed='https://im.jinritemai.com/pc_seller_v2/main/task-order/pigeon'
        t.ui._pilot_location_observed(t.sid,old_browser,changed)
        t.ui._pilot_location_observed('another-session',self.browser,changed)
        self.assertEqual(t.ui._identity_epochs[t.sid],before)
        self.assertTrue(t.fixture.core.pilot_active(t.sid))
        self.assertTrue(t.runtime.metadata(t.sid)['enabled'])
        self.assertEqual(t.fixture.transport.sends,[])

    def test_replaced_browser_ready_and_loading_signals_are_ignored(self):
        t=self.t;before=t.ui._identity_epochs[t.sid]
        old=SimpleNamespace(_disposed=False)
        old_emitter=Emissions()
        old_emitter.page_state.connect(lambda kind,text:t.ui._owned_page_state_changed(t.sid,old,kind,text))
        old_emitter.location_observed.connect(lambda url:t.ui._pilot_location_observed(t.sid,old,url))
        old_emitter.page_state.emit('loading','stale loading')
        old_emitter.page_state.emit('ready','stale ready')
        old_emitter.location_observed.emit('https://im.jinritemai.com/pc_seller_v2/main/task-order/pigeon')
        t.ui._owned_page_state_changed('another-session',self.browser,'loading','other')
        self.assertEqual(t.ui._identity_epochs[t.sid],before)
        self.assertTrue(t.fixture.core.pilot_active(t.sid))
        self.assertTrue(t.runtime.metadata(t.sid)['enabled'])
        self.assertEqual(t.fixture.transport.sends,[])

    def test_duplicate_same_chat_url_ready_does_not_stop(self):
        t=self.t;before=t.ui._identity_epochs[t.sid]
        self.navigate('https://im.jinritemai.com/pc_seller_v2/main/workspace')
        self.assertEqual(t.ui._identity_epochs[t.sid],before)
        self.assertTrue(t.fixture.core.pilot_active(t.sid))
        self.assertTrue(t.runtime.metadata(t.sid)['enabled'])
        self.assertFalse(t.fixture.registry.get(t.sid)['auto_reply_enabled'])

    def test_actual_spa_route_loss_preserves_unknown_send_guard(self):
        t=self.t
        # dispatch-guard entries are dicts keyed by reservation_id with a
        # marked_at timestamp (TTL pruning); a fresh entry must survive.
        t.controller._unverified_dispatches[t.sid]={'synthetic-unknown': time.time()}
        before=t.ui._identity_epochs[t.sid]
        self.navigate('https://im.jinritemai.com/pc_seller_v2/main/task-order/pigeon')
        self.assertGreater(t.ui._identity_epochs[t.sid],before)
        self.assertFalse(t.fixture.core.pilot_active(t.sid))
        self.assertTrue(t.controller.has_unverified_dispatch(t.sid))
        self.assertIsNotNone(t.ui._pilot_guard_token)
        self.assertIn('待核验',t.ui.pilot_notice.text())
        self.assertEqual(t.fixture.transport.sends,[])

if __name__=='__main__':unittest.main()
