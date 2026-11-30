"""Actual UI/coordinator/fleet/adapters must separate close from operator pause."""
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from types import SimpleNamespace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from tests.test_reception_fleet_preference import Fixture
from tests.test_reception_fleet_ui import PureCoordinatorHarness
from ui.native_reception import NativeReceptionUI
import ui.reception_fleet as fleet_ui
import core.reception_fleet as fleet_core
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser


def running(platform):
    f=Fixture(platform)
    f.fleet.enable(['synthetic'])
    f.registry.changes.clear()
    c=PureCoordinatorHarness({'synthetic':f.registry.record})
    c.host=f.host
    c.fleet=f.fleet
    c.adapters={platform:f.fleet.adapters[platform]}
    c._targets={'synthetic'}
    c._ever_enabled={'synthetic'}
    c.pdd=SimpleNamespace(dispose=Mock(return_value=True))
    # Only visual plumbing is synthetic. Stop and preference calls below use
    # the real coordinator, real core fleet and the real platform adapter.
    c._publish=lambda: c.fleet.metadata()
    ui=SimpleNamespace(fleet=c,auto_controller=None,_pilot_guard_sid='',
        _cancel_pilot_once=Mock(),_fleet_start_timer=SimpleNamespace(stop=Mock()))
    return f,c,ui


class ShutdownPreferenceTests(unittest.TestCase):
    def test_real_qt_disposal_and_registry_reopen_keep_nine_shop_choices(self):
        from PyQt6.QtWidgets import QApplication
        app=QApplication.instance() or QApplication(['isolated-shutdown-preferences'])
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'sessions.json'
            registry=EmbeddedSessionRegistry(path)
            records=[]
            for i in range(9):
                platform='douyin' if i%2 else 'pinduoduo'
                s=registry.create(platform,f'Synthetic {i}')
                registry.bind_verified_identity(s['session_id'],{'success':True,'platform':platform,
                    'shop_id':f'synthetic-shop-{i}','user_id':f'synthetic-operator-{i}'})
                records.append(registry.get(s['session_id']))
            states={s['session_id']:{'enabled':False,'ready':False,'phase':'OFF','reason':'NOT_ENABLED'} for s in records}
            def enable(sid,enabled):
                states[sid].update(enabled=enabled,ready=enabled,phase='RUNNING' if enabled else 'OFF',
                    reason='BACKEND_READY' if enabled else 'NOT_ENABLED')
                return dict(states[sid])
            backend=SimpleNamespace(registry=registry,_disposed=False,
                browsers={s['session_id']:SimpleNamespace(_disposed=False,current_route_kind='chat_url') for s in records},
                account_states={s['session_id']:'verified' for s in records},
                page_states={s['session_id']:('ready','') for s in records},
                store_runtime=SimpleNamespace(_capable=lambda _:True,metadata=lambda sid:dict(states[sid])),
                auto_controller=SimpleNamespace(capability=lambda _:{'can_observe':True,'can_send':True},
                    has_unverified_dispatch=lambda _:False,core=SimpleNamespace(store_guarded=lambda *_:False)),
                _set_auto_enabled=enable)
            adapters={'douyin':fleet_ui.DouyinFleetAdapter(backend),'pinduoduo':fleet_ui.PinduoduoFleetAdapter(backend)}
            c=PureCoordinatorHarness({s['session_id']:s for s in records})
            c.host,c.registry,c.adapters=backend,registry,adapters
            c.fleet=fleet_core.ReceptionFleet(registry,adapters)
            ids=[s['session_id'] for s in records]
            c._targets=set(ids)
            c._publish=lambda: c.fleet.metadata()
            c.pdd=SimpleNamespace(dispose=Mock(return_value=True))
            c.fleet.enable(ids)
            self.assertTrue(all(s['enabled'] for s in states.values()))
            paused=ids[0]
            c.pause([paused])
            host=NativeReceptionUI(registry=registry,browser_factory=FakeBrowser,import_legacy=False,
                enable_auto_reply=False,enable_identity_probe=False)
            host.fleet=c
            try:
                host.pause_native_auto()
                self.assertTrue(host.dispose())
                reopened=EmbeddedSessionRegistry(path)
                self.assertEqual({s['session_id']:s['auto_reply_enabled'] for s in reopened.list_sessions()},
                                 {sid:sid!=paused for sid in ids})
                self.assertFalse(any(s['enabled'] for s in states.values()))
            finally:
                host.fleet=None
                host.close()
                host.deleteLater()
                app.processEvents()

    def test_main_window_temporary_pause_stops_both_platforms_without_saving_off(self):
        for platform in ('douyin','pinduoduo'):
            with self.subTest(platform=platform):
                f,c,ui=running(platform)
                NativeReceptionUI.pause_native_auto(ui)
                self.assertFalse(f.backend['enabled'])
                self.assertTrue(f.registry.record['auto_reply_enabled'])
                self.assertEqual(f.registry.changes,[])
                self.assertNotIn('synthetic',c._explicit_pause)

    def test_coordinator_direct_disposal_keeps_running_shop_preference(self):
        for platform in ('douyin','pinduoduo'):
            with self.subTest(platform=platform):
                f,c,_=running(platform)
                self.assertTrue(fleet_ui.ReceptionFleetCoordinator.dispose(c))
                self.assertFalse(f.backend['enabled'])
                self.assertTrue(f.registry.record['auto_reply_enabled'])
                self.assertEqual(f.registry.changes,[])

    def test_core_disposal_uses_nonpersistent_stop(self):
        f,_,_=running('douyin')
        fleet_core.ReceptionFleet.dispose(f.fleet)
        self.assertFalse(f.backend['enabled'])
        self.assertTrue(f.registry.record['auto_reply_enabled'])
        self.assertEqual(f.registry.changes,[])

    def test_unconfirmed_shutdown_remains_unknown_without_overwriting_preference(self):
        f,_,_=running('douyin')
        f.host._set_auto_enabled=Mock(side_effect=RuntimeError('synthetic stop uncertainty'))
        fleet_core.ReceptionFleet.dispose(f.fleet)
        state=f.fleet.metadata()['stores']['synthetic']
        self.assertEqual(state['phase'],'STOP_UNVERIFIED')
        self.assertFalse(state['cleanup_ok'])
        self.assertTrue(f.registry.record['auto_reply_enabled'])
        self.assertEqual(f.registry.changes,[])

    def test_operator_pause_still_saves_off_and_disposal_never_resumes_it(self):
        f,c,ui=running('douyin')
        NativeReceptionUI.pause_native_auto(ui,persist=True)
        self.assertFalse(f.backend['enabled'])
        self.assertFalse(f.registry.record['auto_reply_enabled'])
        self.assertIn('synthetic',c._explicit_pause)
        changes=list(f.registry.changes)
        self.assertTrue(fleet_ui.ReceptionFleetCoordinator.dispose(c))
        self.assertFalse(f.registry.record['auto_reply_enabled'])
        self.assertFalse(f.backend['enabled'])
        self.assertEqual(f.registry.changes,changes)


if __name__=='__main__':
    unittest.main()
