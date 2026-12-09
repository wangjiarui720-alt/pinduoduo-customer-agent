"""Actual adapter + fake host/backend, no real stores or sender."""
import unittest
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch
from core.embedded_sessions import EmbeddedSessionRegistry
from tests import test_reception_fleet_preference as f
from ui.reception_fleet import DouyinFleetAdapter, PinduoduoFleetAdapter, ReceptionFleetCoordinator
from tests import test_reception_store_runtime as runtime_fixtures


class FailureTests(unittest.TestCase):
    def adapter(self,platform):
        fixture=f.Fixture(platform)
        cls=DouyinFleetAdapter if platform=='douyin' else PinduoduoFleetAdapter
        return fixture,cls(fixture.host)

    def test_unknown_registry_fails_closed_without_unowned_fallback(self):
        for platform in ('douyin','pinduoduo'):
            with self.subTest(platform=platform):
                fixture,adapter=self.adapter(platform)
                fixture.enable('synthetic',True)
                fixture.registry.set_reply_policy=Mock(side_effect=OSError('synthetic'))
                with self.assertRaises(OSError):adapter.set_enabled('synthetic',False)
                self.assertTrue(fixture.backend['enabled'])
                self.assertTrue(fixture.registry.record['auto_reply_enabled'])

    def test_true_write_failure_does_not_start_backend(self):
        fixture,adapter=self.adapter('douyin')
        fixture.registry.set_reply_policy=Mock(side_effect=OSError('synthetic'))
        with self.assertRaises(OSError):adapter.set_enabled('synthetic',True)
        self.assertFalse(fixture.backend['enabled'])

    def test_pilot_does_not_write_preference(self):
        fixture,adapter=self.adapter('douyin')
        fixture.host._pilot_guard_sid='synthetic'
        fixture.host._pilot_guard_token=object()
        fixture.registry.set_reply_policy=Mock(side_effect=AssertionError('must not write'))
        fixture.enable('synthetic',True)
        adapter.set_enabled('synthetic',False)
        fixture.registry.set_reply_policy.assert_not_called()
        self.assertFalse(fixture.backend['enabled'])

    def test_runtime_stop_failure_preserves_error_and_unknown(self):
        with tempfile.TemporaryDirectory() as folder:
            registry=EmbeddedSessionRegistry(Path(folder)/'sessions.json')
            row=registry.create('douyin','synthetic store')
            sid=row['session_id']
            registry.bind_verified_identity(sid, {'success':True,'platform':'douyin',
                'shop_id':'synthetic-shop','user_id':'synthetic-operator'})
            registry.set_reply_policy(sid,auto_reply_enabled=True)
            stop=Mock(side_effect=RuntimeError('synthetic runtime fail'))
            host=SimpleNamespace(registry=registry,_set_auto_enabled=stop,
                auto_controller=SimpleNamespace(core=SimpleNamespace(store_guarded=lambda *_:False)))
            subject=SimpleNamespace(host=host,adapters={'douyin':DouyinFleetAdapter(host)},_blocked={})
            with patch.object(registry,'_write',side_effect=OSError('synthetic filesystem failure')):
                ReceptionFleetCoordinator._stop_pending(subject,sid)
            self.assertEqual(subject._blocked[sid],'STOP_UNVERIFIED')
            stop.assert_called_once_with(sid,False)

    def test_unknown_registry_inside_stop_pending_stops_without_preference_write(self):
        fixture,adapter=self.adapter('douyin')
        fixture.enable('synthetic',True)
        fixture.registry.set_reply_policy=Mock(side_effect=OSError('synthetic'))
        subject=SimpleNamespace(host=fixture.host,adapters={'douyin':adapter},_blocked={})
        ReceptionFleetCoordinator._stop_pending(subject,'synthetic')
        # stop_runtime never consults the registry, so a failing preference
        # writer cannot wedge the teardown: the backend is revoked and the
        # stop is verifiable (no STOP_UNVERIFIED residue).
        fixture.registry.set_reply_policy.assert_not_called()
        self.assertFalse(fixture.backend['enabled'])
        self.assertNotIn('synthetic', subject._blocked)

    def test_newer_start_reentered_during_failed_write_must_not_be_stopped(self):
        fixture,adapter=self.adapter('douyin')
        fixture.enable('synthetic',True)
        events=[]
        def write(sid, **kw):
            events.append('new-user-start')
            fixture.enable(sid,True)
            raise OSError('synthetic after newer start')
        fixture.registry.set_reply_policy=write
        with self.assertRaises(OSError):adapter.set_enabled('synthetic',False)
        self.assertEqual(events,['new-user-start'])
        self.assertTrue(fixture.backend['enabled'], 'old failure fallback stopped a newer start')

    def test_real_temporary_registry_write_error_still_stops_for_both_platforms(self):
        for platform in ('douyin','pinduoduo'):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as folder:
                registry=EmbeddedSessionRegistry(Path(folder)/'sessions.json')
                row=registry.create(platform,'synthetic store')
                sid=row['session_id']
                registry.bind_verified_identity(sid, {'success':True,'platform':platform,
                    'shop_id':'synthetic-shop','user_id':'synthetic-operator'})
                registry.set_reply_policy(sid,auto_reply_enabled=True,ai_enabled=True)
                stop=Mock(return_value=None)
                host=SimpleNamespace(registry=registry,_set_auto_enabled=stop,
                    auto_controller=SimpleNamespace(core=SimpleNamespace(store_guarded=lambda *_:False)))
                adapter=(DouyinFleetAdapter if platform=='douyin' else PinduoduoFleetAdapter)(host)
                with patch.object(registry,'_write',side_effect=OSError('synthetic filesystem failure')):
                    with self.assertRaises(OSError): adapter.set_enabled(sid,False)
                stop.assert_called_once_with(sid,False)
                self.assertTrue(EmbeddedSessionRegistry(registry.path).get(sid)['auto_reply_enabled'])

    def test_real_temporary_registry_enable_write_error_does_not_start(self):
        with tempfile.TemporaryDirectory() as folder:
            registry=EmbeddedSessionRegistry(Path(folder)/'sessions.json')
            row=registry.create('douyin','synthetic store')
            sid=row['session_id']
            registry.bind_verified_identity(sid, {'success':True,'platform':'douyin',
                'shop_id':'synthetic-shop','user_id':'synthetic-operator'})
            start=Mock(return_value=None)
            host=SimpleNamespace(registry=registry,_set_auto_enabled=start,
                auto_controller=SimpleNamespace(core=SimpleNamespace(store_guarded=lambda *_:False)))
            adapter=DouyinFleetAdapter(host)
            # create() now defaults auto_reply_enabled=True; park it off so
            # the assertion still proves a failed enable-write cannot persist.
            registry.set_reply_policy(sid,auto_reply_enabled=False)
            with patch.object(registry,'_write',side_effect=OSError('synthetic filesystem failure')):
                with self.assertRaises(OSError): adapter.set_enabled(sid,True)
            start.assert_not_called()
            self.assertFalse(EmbeddedSessionRegistry(registry.path).get(sid)['auto_reply_enabled'])

    def test_exact_registry_atomic_replace_failure_triggers_stop_pending_fallback(self):
        for platform in ('douyin','pinduoduo'):
            with self.subTest(platform=platform), tempfile.TemporaryDirectory() as folder:
                registry=EmbeddedSessionRegistry(Path(folder)/'sessions.json')
                sid=registry.create(platform,'synthetic store')['session_id']
                registry.bind_verified_identity(sid, {'success':True,'platform':platform,
                    'shop_id':'synthetic-shop','user_id':'synthetic-operator'})
                registry.set_reply_policy(sid,auto_reply_enabled=True)
                stop=Mock(return_value=None)
                host=SimpleNamespace(registry=registry,_set_auto_enabled=stop,
                    auto_controller=SimpleNamespace(core=SimpleNamespace(store_guarded=lambda *_:False)))
                cls=DouyinFleetAdapter if platform=='douyin' else PinduoduoFleetAdapter
                subject=SimpleNamespace(host=host,adapters={platform:cls(host)},_blocked={})
                with patch('core.embedded_sessions.os.replace',side_effect=OSError('synthetic replace failed')):
                    ReceptionFleetCoordinator._stop_pending(subject,sid)
                self.assertEqual(subject._blocked[sid],'STOP_UNVERIFIED')
                stop.assert_called_once_with(sid,False)
                self.assertTrue(EmbeddedSessionRegistry(registry.path).get(sid)['auto_reply_enabled'])

    def test_exact_registry_pilot_never_writes(self):
        with tempfile.TemporaryDirectory() as folder:
            registry=EmbeddedSessionRegistry(Path(folder)/'sessions.json')
            sid=registry.create('douyin','synthetic store')['session_id']
            stop=Mock(return_value=None)
            host=SimpleNamespace(registry=registry,_set_auto_enabled=stop,
                _pilot_guard_sid=sid,_pilot_guard_token=object(),
                auto_controller=SimpleNamespace(core=SimpleNamespace()))
            with patch.object(registry,'_write',side_effect=AssertionError('pilot must not write')):
                DouyinFleetAdapter(host).set_enabled(sid,False)
            stop.assert_called_once_with(sid,False)

    def test_stop_and_preference_write_both_fail_preserves_original_error(self):
        with tempfile.TemporaryDirectory() as folder:
            registry=EmbeddedSessionRegistry(Path(folder)/'sessions.json')
            sid=registry.create('douyin','synthetic store')['session_id']
            stop=Mock(side_effect=RuntimeError('synthetic runtime failure'))
            host=SimpleNamespace(registry=registry,_set_auto_enabled=stop,
                auto_controller=SimpleNamespace(core=SimpleNamespace()))
            with patch.object(registry,'_write',side_effect=OSError('synthetic preference failure')):
                with self.assertRaisesRegex(OSError,'synthetic preference failure'):
                    DouyinFleetAdapter(host).set_enabled(sid,False)
            stop.assert_called_once_with(sid,False)


class StopUnverifiedSettlementTests(unittest.TestCase):
    """A stop that was never confirmed used to block the shop for good."""

    def subject(self, sid, metadata):
        host = SimpleNamespace(registry=SimpleNamespace(get=lambda _s: {"platform": "douyin"}))
        adapter = Mock()
        adapter.metadata = Mock(return_value=metadata)
        return SimpleNamespace(host=host, adapters={"douyin": adapter},
                               _blocked={sid: "STOP_UNVERIFIED"})

    def test_confirmed_stop_clears_the_block(self):
        sid = "synthetic"
        subject = self.subject(sid, {"enabled": False, "cleanup_ok": True})
        self.assertTrue(ReceptionFleetCoordinator._settle_pending_stop(subject, sid))
        self.assertNotIn(sid, subject._blocked)

    def test_still_unsettled_stop_keeps_the_block(self):
        for name, metadata in (("enabled", {"enabled": True, "cleanup_ok": True}),
                               ("unverified_dispatch", {"enabled": False, "unverified_dispatch": True}),
                               ("stop_unverified", {"enabled": False, "stop_unverified": True}),
                               ("cleanup", {"enabled": False, "cleanup_ok": False})):
            with self.subTest(state=name):
                sid = "synthetic-" + name
                subject = self.subject(sid, metadata)
                self.assertFalse(ReceptionFleetCoordinator._settle_pending_stop(subject, sid))
                self.assertEqual(subject._blocked[sid], "STOP_UNVERIFIED")

    def test_self_heal_scan_settles_before_skipping_a_blocked_store(self):
        sid = "synthetic"
        settle = Mock(return_value=False)
        subject = SimpleNamespace(host=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _s: {"platform": "douyin"})),
            adapters={"douyin": Mock()}, _blocked={sid: "STOP_UNVERIFIED"}, _targets={sid},
            _page_resumes={}, _pending={}, _pending_tokens={}, _preflights={}, _intents={}, _pdd_intents={},
            _explicit_pause=set(), _pilot_only=set(), _ever_enabled={sid}, _restore_at={}, _parked=set(), _stopping={}, clock=lambda: 0.0,
            _settle_pending_stop=settle, fleet=Mock())
        ReceptionFleetCoordinator._tick_restore(subject)
        settle.assert_called_once_with(sid)

    def test_self_heal_rechecks_an_expired_delivery_guard(self):
        """A STORE_DELIVERY_UNVERIFIED guard row settles only while an
        admission re-runs the guard check; the scan must re-run it so an
        expired TTL lifts the block without a restart."""
        sid = "synthetic"
        guards = []
        def guard(_sid):
            guards.append(1)
            return ""
        fleet = Mock()
        fleet.metadata.return_value = {"stores": {sid: {"requested": False, "enabled": False}}}
        fleet._inspect.return_value = (None, None, "")
        subject = SimpleNamespace(host=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _s: {"platform": "douyin"})),
            adapters={"douyin": Mock()}, _blocked={sid: "STORE_DELIVERY_UNVERIFIED"}, _targets={sid},
            _page_resumes={}, _pending={}, _preflights={}, _intents={}, _pdd_intents={},
            _pending_tokens={}, _explicit_pause=set(), _pilot_only=set(), _ever_enabled={sid}, _restore_at={}, _parked=set(), _stopping={},
            clock=lambda: 0.0, _restore_launch_policy=Mock(), _store_guard=guard, fleet=fleet,
            _binding=lambda _s: None, _desired_conflict=lambda _s, _b: "",
            _new_intent=Mock(return_value={"desired": True}), _prepare_admission=Mock())
        ReceptionFleetCoordinator._tick_restore(subject)
        self.assertTrue(guards)
        self.assertNotIn(sid, subject._blocked)
        subject._prepare_admission.assert_called_once_with(sid, subject.adapters["douyin"],
            subject._new_intent.return_value, already_prepared=True, retry=True)

    def test_self_heal_keeps_a_fresh_delivery_guard_blocked(self):
        sid = "synthetic"
        subject = SimpleNamespace(host=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _s: {"platform": "douyin"})),
            adapters={"douyin": Mock()}, _blocked={sid: "STORE_DELIVERY_UNVERIFIED"}, _targets={sid},
            _page_resumes={}, _pending={}, _preflights={}, _intents={}, _pdd_intents={},
            _pending_tokens={}, _explicit_pause=set(), _pilot_only=set(), _ever_enabled={sid}, _restore_at={}, _parked=set(), _stopping={},
            clock=lambda: 0.0, _restore_launch_policy=Mock(),
            _store_guard=lambda _sid: "STORE_DELIVERY_UNVERIFIED", fleet=Mock())
        subject._open_guarded_receipt_page = (
            lambda sid: ReceptionFleetCoordinator._open_guarded_receipt_page(subject, sid)
        )
        ReceptionFleetCoordinator._tick_restore(subject)
        self.assertEqual(subject._blocked[sid], "STORE_DELIVERY_UNVERIFIED")

    def test_restore_tick_settles_aged_sends_every_five_minutes(self):
        """过期守卫的结算不能依赖“该店恰好再走一次准入”——预检一直失败就
        永远轮不到守卫检查，运营者的开关会一直禁用。恢复扫描承担周期结算。"""
        settles = []
        core = SimpleNamespace(settle_stale_sends=lambda: settles.append(1))
        subject = SimpleNamespace(host=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _s: {"platform": "douyin"}),
                auto_controller=SimpleNamespace(core=core)),
            adapters={"douyin": Mock()}, _blocked={}, _targets=set(),
            _page_resumes={}, _pending={}, _preflights={}, _intents={}, _pdd_intents={},
            _pending_tokens={}, _explicit_pause=set(), _pilot_only=set(), _ever_enabled=set(), _restore_at={}, _parked=set(), _stopping={},
            clock=lambda: 0.0, _restore_launch_policy=Mock(), _store_guard=lambda _sid: "",
            fleet=Mock())
        ReceptionFleetCoordinator._tick_restore(subject)
        ReceptionFleetCoordinator._tick_restore(subject)
        self.assertEqual(len(settles), 1)  # 5 分钟冷却内只结一次
        subject.clock = lambda: 301.0
        ReceptionFleetCoordinator._tick_restore(subject)
        self.assertEqual(len(settles), 2)

    def test_restore_tick_survives_a_core_without_settlement(self):
        subject = SimpleNamespace(host=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _s: {"platform": "douyin"})),
            adapters={"douyin": Mock()}, _blocked={}, _targets=set(),
            _page_resumes={}, _pending={}, _preflights={}, _intents={}, _pdd_intents={},
            _pending_tokens={}, _explicit_pause=set(), _pilot_only=set(), _ever_enabled=set(), _restore_at={}, _parked=set(), _stopping={},
            clock=lambda: 0.0, _restore_launch_policy=Mock(), _store_guard=lambda _sid: "",
            fleet=Mock())
        ReceptionFleetCoordinator._tick_restore(subject)  # 无 core/无方法时不抛

    def test_backend_baseline_wait_is_bounded(self):
        """A runtime that never reports ready must not hold the recovery
        intent in PREPARING for the rest of the process; the wait is bounded
        and the intent is rejected so the store re-admits fresh."""
        sid = "synthetic"
        now = [0.0]
        intent = {"desired": True, "admitted": True, "binding": None, "owner": None,
                  "phase": "WAIT_CLEANUP", "attempts": 1}
        fleet = Mock()
        fleet.metadata.return_value = {"stores": {sid: {"requested": True, "stop_unverified": False}}}
        reject = Mock()
        subject = SimpleNamespace(_disposed=False, host=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _s: {"platform": "douyin", "ai_enabled": True}),
                _disposed=False),
            adapters={"douyin": SimpleNamespace(metadata=Mock(return_value={"enabled": True, "ready": False}))},
            _blocked={}, _targets={sid}, _intents={sid: intent}, _pending={}, _pending_tokens={},
            clock=lambda: now[0], fleet=fleet, _reject_intent=reject,
            _recheck_intent=lambda s, i: ReceptionFleetCoordinator._recheck_intent(subject, s, i),
            _intent_valid=lambda s, i: ReceptionFleetCoordinator._intent_valid(subject, s, i))
        ReceptionFleetCoordinator._tick_recovery(subject)
        self.assertEqual(intent["phase"], "PREPARING")
        self.assertEqual(intent["reason"], "BACKEND_BASELINE_PENDING")
        now[0] = 400.0
        ReceptionFleetCoordinator._tick_recovery(subject)
        reject.assert_called_once_with(sid, "RECOVERY_BACKEND_STALLED")

    def test_self_heal_ignores_a_cancelled_recovery_intent(self):
        """A finished PAGE_RELOADING recovery keeps its intent row; it must not
        lock the store out of the self-heal scan until the next restart."""
        sid = "synthetic"
        fleet = Mock()
        fleet.metadata.return_value = {"stores": {sid: {"requested": False, "enabled": False}}}
        fleet._inspect.return_value = (None, None, "")
        new_intent = Mock(return_value={"desired": True, "phase": "ACTIVE"})
        subject = SimpleNamespace(host=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _s: {"platform": "douyin"})),
            adapters={"douyin": Mock()}, _blocked={}, _targets={sid},
            _page_resumes={}, _pending={}, _preflights={},
            _intents={sid: {"desired": False, "phase": "PREPARING"}}, _pdd_intents={},
            _pending_tokens={},
            _explicit_pause=set(), _pilot_only=set(), _ever_enabled={sid}, _restore_at={}, _parked=set(), _stopping={}, clock=lambda: 0.0,
            _restore_launch_policy=Mock(), fleet=fleet,
            _binding=lambda _s: ("douyin", "shop", "user"), _desired_conflict=lambda _s, _b: "",
            _new_intent=new_intent, _prepare_admission=Mock())
        ReceptionFleetCoordinator._tick_restore(subject)
        new_intent.assert_called_once_with(sid, ("douyin", "shop", "user"))
        subject._prepare_admission.assert_called_once_with(sid, subject.adapters["douyin"],
            new_intent.return_value, already_prepared=True, retry=True)

    def test_self_heal_readmits_with_a_fresh_intent_after_a_page_reload(self):
        """用户报「自动回复老是掉线」：页面重载后旧 intent 仍带 admitted=True
        与旧 owner（旧 page/epoch），tick() 的 _intent_valid 把每一轮重试判成
        RECOVERY_BINDING_CHANGED，_reject_intent 再 disable 运行时，30 秒循环
        永远起不来。自愈扫描必须换一行干净 intent 才可能恢复。

        这里复现该循环：旧 intent 的 owner 与当前 owner 不同，_intent_valid
        判定失效；若扫描不重置 intent，重准入永远失败。
        """
        sid = "synthetic"
        fleet = Mock()
        fleet.metadata.return_value = {"stores": {sid: {"requested": False, "enabled": False}}}
        fleet._inspect.return_value = (None, None, "")
        stale_owner = (object(), object(), object(), 0, 0)
        old_intent = {"desired": False, "admitted": True, "binding": ("douyin", "shop", "user"),
                      "owner": stale_owner, "phase": "BLOCKED", "reason": "RECOVERY_BINDING_CHANGED",
                      "attempts": 0, "next_retry": 0.0, "recovering": False}
        new_intent = Mock(return_value={"desired": True, "admitted": False,
                                        "owner": None, "phase": "ACTIVE"})
        subject = SimpleNamespace(host=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _s: {
                    "platform": "douyin", "session_id": sid, "identity_verified": True,
                    "shop_id": "shop", "user_id": "user", "profile_dir": "profile"})),
            adapters={"douyin": Mock()}, _blocked={}, _targets={sid},
            _page_resumes={}, _pending={}, _preflights={},
            _intents={sid: old_intent}, _pdd_intents={}, _pending_tokens={},
            _explicit_pause=set(), _pilot_only=set(), _ever_enabled={sid}, _restore_at={}, _parked=set(), _stopping={}, clock=lambda: 0.0,
            _restore_launch_policy=Mock(), fleet=fleet,
            _binding=lambda _s: ("douyin", "shop", "user"), _desired_conflict=lambda _s, _b: "",
            _new_intent=new_intent, _prepare_admission=Mock())
        ReceptionFleetCoordinator._tick_restore(subject)
        new_intent.assert_called_once_with(sid, ("douyin", "shop", "user"))
        subject._prepare_admission.assert_called_once_with(sid, subject.adapters["douyin"],
            new_intent.return_value, already_prepared=True, retry=True)

    def test_self_heal_does_not_readmit_a_conflicting_binding(self):
        sid = "synthetic"
        fleet = Mock()
        fleet.metadata.return_value = {"stores": {sid: {"requested": False, "enabled": False}}}
        fleet._inspect.return_value = (None, None, "")
        new_intent = Mock()
        subject = SimpleNamespace(host=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _s: {"platform": "douyin"})),
            adapters={"douyin": Mock()}, _blocked={}, _targets={sid},
            _page_resumes={}, _pending={}, _preflights={}, _intents={}, _pdd_intents={},
            _pending_tokens={}, _explicit_pause=set(), _pilot_only=set(), _ever_enabled={sid}, _restore_at={}, _parked=set(), _stopping={},
            clock=lambda: 0.0, _restore_launch_policy=Mock(), fleet=fleet,
            _binding=lambda _s: ("douyin", "shop", "user"),
            _desired_conflict=lambda _s, _b: "DUPLICATE_ACCOUNT", _new_intent=new_intent)
        ReceptionFleetCoordinator._tick_restore(subject)
        self.assertNotIn(sid, subject._pending)
        new_intent.assert_not_called()

    def test_self_heal_still_yields_to_a_live_recovery(self):
        sid = "synthetic"
        fleet = Mock()
        subject = SimpleNamespace(host=SimpleNamespace(
                registry=SimpleNamespace(get=lambda _s: {"platform": "douyin"})),
            adapters={"douyin": Mock()}, _blocked={}, _targets={sid},
            _page_resumes={}, _pending={}, _pending_tokens={}, _preflights={},
            _intents={sid: {"desired": True, "phase": "WAIT_CLEANUP"}}, _pdd_intents={},
            _explicit_pause=set(), _pilot_only=set(), _ever_enabled={sid}, _restore_at={}, _parked=set(), _stopping={}, clock=lambda: 0.0,
            _restore_launch_policy=Mock(), fleet=fleet)
        ReceptionFleetCoordinator._tick_restore(subject)
        self.assertNotIn(sid, subject._pending)
        fleet.metadata.assert_not_called()


class ActualRuntimeFailureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime_fixtures.ReceptionStoreRuntimeTests.setUpClass()

    def test_real_runtime_revoked_on_registry_failure_even_when_stop_reenters(self):
        fixture=runtime_fixtures.ReceptionStoreRuntimeTests('test_recheck_records_fixed_failure_without_exception_payload')
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.assertTrue(fixture.runtime.enable(fixture.sid,True)['ready'])
        host=fixture.fixture.host
        host.store_runtime=fixture.runtime
        host.auto_controller=fixture.controller
        host._set_auto_enabled=fixture.runtime.enable
        adapter=DouyinFleetAdapter(host)
        old_stop=fixture.source.stop
        seen=[]
        def stop_and_reenable(sid,token):
            old_stop(sid,token)
            seen.append(fixture.runtime.enable(sid,True)['enabled'])
        with patch.object(fixture.fixture.registry,'_write',side_effect=OSError('synthetic filesystem failure')), \
             patch.object(fixture.source,'stop',side_effect=stop_and_reenable):
            with self.assertRaises(OSError):adapter.set_enabled(fixture.sid,False)
        self.assertEqual(seen,[False])
        self.assertFalse(fixture.runtime.metadata(fixture.sid)['enabled'])
        self.assertFalse(fixture.controller.is_enabled(fixture.sid))
        self.assertEqual(fixture.fixture.transport.calls,[])
        self.assertTrue(fixture.fixture.registry.get(fixture.sid)['auto_reply_enabled'])


if __name__=='__main__':unittest.main()
