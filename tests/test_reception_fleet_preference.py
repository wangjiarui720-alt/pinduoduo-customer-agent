"""Actual fleet + actual adapter, with fake host and no real accounts."""
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from core.reception_fleet import ReceptionFleet
from tests import test_reception_fleet as fleet_fixtures
from tests import test_reception_fleet_ui as ui_fixtures
from tests import test_reception_page_resume as page_fixtures
from ui.reception_fleet import DouyinFleetAdapter, PinduoduoFleetAdapter


class Registry:
    def __init__(self, platform):
        self.record = {'session_id':'synthetic', 'platform':platform, 'shop_id':'synthetic-shop',
                       'user_id':'synthetic-operator', 'identity_verified':True,
                       'auto_reply_enabled':True, 'ai_enabled':True}
        self.changes=[]
    def get(self, sid):
        return self.record if sid == 'synthetic' else None
    def set_reply_policy(self, sid, **changes):
        self.changes.append(dict(changes))
        self.record.update(changes)


class Fixture:
    def __init__(self, platform):
        self.registry=Registry(platform)
        self.browser=SimpleNamespace(_disposed=False, current_route_kind='chat_url')
        self.backend={'enabled':False, 'ready':False, 'phase':'OFF', 'reason':'NOT_ENABLED'}
        self.runtime=SimpleNamespace(_capable=Mock(return_value=True), metadata=lambda _:dict(self.backend))
        self.controller=SimpleNamespace(capability=Mock(return_value={'can_observe':True, 'can_send':True}),
            has_unverified_dispatch=Mock(return_value=False),
            core=SimpleNamespace(store_guarded=Mock(return_value=False)))
        self.host=SimpleNamespace(registry=self.registry, _disposed=False, browsers={'synthetic':self.browser},
            account_states={'synthetic':'verified'}, page_states={'synthetic':('ready','')},
            store_runtime=self.runtime, auto_controller=self.controller, _set_auto_enabled=self.enable)
        adapter=(DouyinFleetAdapter if platform=='douyin' else PinduoduoFleetAdapter)(self.host)
        self.fleet=ReceptionFleet(self.registry, {platform:adapter})
    def enable(self, sid, enabled):
        self.backend.update(enabled=enabled, ready=enabled, phase='RUNNING' if enabled else 'OFF',
                            reason='BACKEND_READY' if enabled else 'NOT_ENABLED')
        return dict(self.backend)


class FleetPreferenceTests(unittest.TestCase):
    def test_page_failure_stops_runtime_but_preserves_preference_both_platforms(self):
        for platform in ('douyin','pinduoduo'):
            with self.subTest(platform=platform):
                f=Fixture(platform)
                f.fleet.enable(['synthetic'])
                # 页面真崩（error）是离散 Failed 状态：立即停，不防抖。
                f.host.page_states['synthetic']=('error','')
                f.fleet.reconcile()
                state=f.fleet.metadata()['stores']['synthetic']
                self.assertEqual((state['phase'],state['reason']),('PAUSED','PAGE_LOAD_FAILED'))
                self.assertFalse(f.backend['enabled'])
                self.assertTrue(f.registry.record['auto_reply_enabled'])
                f.host.page_states['synthetic']=('ready','')
                f.fleet.reconcile()
                self.assertFalse(f.fleet.metadata()['stores']['synthetic']['enabled'])

    def test_delivery_unknown_still_stops_and_preserves_preference(self):
        f=Fixture('douyin')
        f.fleet.enable(['synthetic'])
        f.controller.has_unverified_dispatch.return_value=True
        f.fleet.reconcile()
        self.assertFalse(f.backend['enabled'])
        self.assertTrue(f.registry.record['auto_reply_enabled'])
        self.assertEqual(f.fleet.metadata()['stores']['synthetic']['phase'],'STOP_UNVERIFIED')

    def test_active_user_pause_still_writes_false(self):
        f=Fixture('douyin')
        f.fleet.enable(['synthetic'])
        f.fleet.disable(['synthetic'])
        self.assertFalse(f.registry.record['auto_reply_enabled'])
        self.assertEqual(f.fleet.metadata()['stores']['synthetic']['reason'],'EXPLICIT_PAUSE')

    def test_user_pause_after_fault_saves_false(self):
        record=ui_fixtures.coordinator_record('a')
        record['auto_reply_enabled']=True
        c=ui_fixtures.PureCoordinatorHarness({'a':record})
        c.pause(['a'])
        self.assertFalse(record['auto_reply_enabled'])
        self.assertIn('a',c._explicit_pause)

    def test_dispose_keeps_existing_behavior_for_inactive_entry(self):
        record=ui_fixtures.coordinator_record('a')
        record['auto_reply_enabled']=True
        c=ui_fixtures.PureCoordinatorHarness({'a':record})
        c._disposed=True
        c.pause(['a'])
        self.assertTrue(record['auto_reply_enabled'])

    def test_pilot_pause_never_changes_saved_preference(self):
        record=ui_fixtures.coordinator_record('a')
        record['auto_reply_enabled']=True
        c=ui_fixtures.PureCoordinatorHarness({'a':record})
        c.host._pilot_guard_token=object()
        c.host._pilot_guard_sid='a'
        c.pause(['a'])
        self.assertTrue(record['auto_reply_enabled'])

    def test_old_adapter_without_runtime_method_still_stops(self):
        f=fleet_fixtures.ReceptionFleetTests()
        f.setUp()
        f.fleet.enable(['douyin-a'])
        f.douyin.views['douyin-a']['ready']=False
        f.fleet.reconcile()
        # 防抖：瞬时未就绪不立即停。
        self.assertNotIn(('douyin-a',False),f.douyin.calls)
        f.now = 121.0
        f.fleet.reconcile()
        self.assertIn(('douyin-a',False),f.douyin.calls)

    def test_runtime_stop_failure_stays_unverified_and_preserves_preference(self):
        f=Fixture('douyin')
        f.fleet.enable(['synthetic'])
        f.host._set_auto_enabled=Mock(side_effect=RuntimeError('synthetic stop failed'))
        f.host.page_states['synthetic']=('error','')
        f.fleet.reconcile()
        self.assertEqual(f.fleet.metadata()['stores']['synthetic']['phase'],'STOP_UNVERIFIED')
        self.assertTrue(f.registry.record['auto_reply_enabled'])

    def test_user_pause_during_runtime_stop_persists_false(self):
        record=ui_fixtures.coordinator_record('a')
        record['auto_reply_enabled']=True
        c=ui_fixtures.PureCoordinatorHarness({'a':record})
        c.start(['a'])
        # In actual UI adapters this callback can synchronously enter pause.
        old=c.adapter.set_enabled
        def stop_and_user_pause(sid, enabled):
            if not enabled:
                c.adapter.set_enabled=old
                c.pause([sid])
            return old(sid, enabled)
        c.adapter.set_enabled=stop_and_user_pause
        c.adapter.ready=False
        c.fleet.reconcile()
        # 防抖：瞬时未就绪不立即停，重入暂停也暂不触发。
        self.assertTrue(record['auto_reply_enabled'])
        c.now = 121.0
        c.fleet.reconcile()
        self.assertFalse(record['auto_reply_enabled'])
        self.assertIn('a',c._explicit_pause)

    def test_user_pause_write_failure_is_visible_and_keeps_runtime_off(self):
        record=ui_fixtures.coordinator_record('a')
        record['auto_reply_enabled']=True
        c=ui_fixtures.PureCoordinatorHarness({'a':record})
        c.registry.set_reply_policy.side_effect=RuntimeError('write failed')
        c.pause(['a'])
        state=c.store_metadata('a')
        self.assertFalse(state['enabled'])
        self.assertEqual(state['phase'],'STOP_UNVERIFIED')
        self.assertTrue(record['auto_reply_enabled'])

    def test_new_explicit_start_reentered_during_pause_wins_over_old_preference_write(self):
        record=ui_fixtures.coordinator_record('a')
        c=ui_fixtures.PureCoordinatorHarness({'a':record})
        c.start(['a'])
        old=c.adapter.set_enabled
        def restart_during_stop(sid, enabled):
            if not enabled:
                c.adapter.set_enabled=old
                c.start([sid])
            return old(sid, enabled)
        c.adapter.set_enabled=restart_during_stop
        c.pause(['a'])
        self.assertNotIn('a',c._explicit_pause)
        self.assertTrue(record['auto_reply_enabled'])

    def test_page_reload_suspends_without_clearing_preference_then_revalidates(self):
        f=page_fixtures.PageResumeTests()
        h=f.harness()
        def runtime_stop(sid):
            h.adapter.states[sid].update(enabled=False,ready=False,phase='PAUSED',
                                         reason='SOURCE_OR_PAGE_NOT_READY',in_flight=0)
        h.adapter.stop_runtime=runtime_stop
        self.assertTrue(h.c.capture_page_resume('a'))
        self.assertTrue(h.registry.records['a']['auto_reply_enabled'])
        self.assertFalse(h.adapter.states['a']['enabled'])
        self.assertEqual(h.c.fleet.metadata(['a'])['stores']['a']['reason'],'SOURCE_OR_PAGE_NOT_READY')
        h.host._identity_epochs['a']+=1
        h.host.auto_controller._epochs['a']+=1
        h.document='2:2000'
        h.host.page_states['a']=('ready','')
        h.host.account_states['a']='verified'
        h.source['a']['ready']=True
        h.c._tick_page_resumes()
        h.c.tick()
        self.assertTrue(h.c.store_metadata('a')['ready'])
        self.assertTrue(h.registry.records['a']['auto_reply_enabled'])

    def test_user_pause_during_page_reload_cancels_permit_and_writes_false(self):
        f=page_fixtures.PageResumeTests()
        h=f.harness()
        def runtime_stop(sid):
            h.adapter.states[sid].update(enabled=False,ready=False,phase='PAUSED',
                                         reason='SOURCE_OR_PAGE_NOT_READY',in_flight=0)
        h.adapter.stop_runtime=runtime_stop
        self.assertTrue(h.c.capture_page_resume('a'))
        h.c.pause(['a'])
        self.assertFalse(h.registry.records['a']['auto_reply_enabled'])
        self.assertNotIn('a',h.c._page_resumes)
        before=h.adapter.runs['a']
        h.host._identity_epochs['a']+=1
        h.host.auto_controller._epochs['a']+=1
        h.document='2:2000'
        h.c._tick_page_resumes()
        self.assertEqual(h.adapter.runs['a'],before)

    def test_unknown_stop_during_page_reload_never_rearms(self):
        f=page_fixtures.PageResumeTests()
        h=f.harness()
        def runtime_stop(sid):
            h.unknown[sid]=True
            h.adapter.states[sid].update(enabled=False,ready=False,phase='PAUSED',
                                         reason='SOURCE_OR_PAGE_NOT_READY',in_flight=0)
        h.adapter.stop_runtime=runtime_stop
        h.c.capture_page_resume('a')
        self.assertTrue(h.registry.records['a']['auto_reply_enabled'])
        self.assertEqual(h.c.fleet.metadata(['a'])['stores']['a']['phase'],'STOP_UNVERIFIED')
        before=h.adapter.runs['a']
        h.c._tick_page_resumes()
        self.assertEqual(h.adapter.runs['a'],before)

    def test_page_reload_with_actual_douyin_adapter_preserves_policy(self):
        f=page_fixtures.PageResumeTests()
        h=f.harness()
        h.host.browsers['a']._disposed=False
        h.host.browsers['a'].current_route_kind='chat_url'
        h.host.auto_controller.capability=Mock(return_value={'can_observe':True,'can_send':True})
        h.host.store_runtime=type('Runtime',(),{'_capable':lambda self,sid:True,
            'metadata':lambda self,sid:h.adapter.metadata(sid)})()
        def stop_backend(sid,enabled):
            h.adapter.states[sid].update(enabled=enabled,ready=enabled,
                phase='RUNNING' if enabled else 'PAUSED',
                reason='BACKEND_READY' if enabled else 'SOURCE_OR_PAGE_NOT_READY',in_flight=0)
            return h.adapter.metadata(sid)
        h.host._set_auto_enabled=stop_backend
        adapter=DouyinFleetAdapter(h.host)
        h.c.adapters['douyin']=adapter
        h.c.fleet.adapters['douyin']=adapter
        self.assertTrue(h.c.capture_page_resume('a'))
        self.assertFalse(h.adapter.states['a']['enabled'])
        self.assertTrue(h.registry.records['a']['auto_reply_enabled'])
        self.assertEqual(h.c.fleet.metadata(['a'])['stores']['a']['reason'],'SOURCE_OR_PAGE_NOT_READY')


if __name__ == '__main__': unittest.main()
