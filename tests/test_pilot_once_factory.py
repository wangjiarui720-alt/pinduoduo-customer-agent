"""Factory integration uses only temporary registry and a fake decoder; no page is opened."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from tests import test_reception_store_dual_factory as fixture
from ui.reception_pilot_once import OneShotPilot, PilotLaunchIntent, binding_digest

class RealBundleIdleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): fixture.DualFactoryTests.setUpClass()
    def test_fresh_browser_with_empty_url_waits_before_first_navigation(self):
        from tests.test_pilot_once_ui import SyntheticBrowser
        class InitialEmptyBrowser(SyntheticBrowser):
            def __init__(self, session, parent=None):
                super().__init__(session, parent)
                self.current_route_kind = 'other'
                self.view = SimpleNamespace(url=lambda: SimpleNamespace(toString=lambda: ''), page=lambda: None)
            def open(self):
                self.page_state.emit('loading', 'synthetic initial load')
        case=fixture.DualFactoryTests('test_one_dual_source_original_controller_scheduler_and_default_off')
        case.setUp(); self.addCleanup(case.tearDown)
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY':'1'}):
            case.build(); ui=case.ui
            ui.browser_factory = InitialEmptyBrowser
            ui.shop_login = None
            row=case.registry.get(case.sid)
            launch=OneShotPilot(ui, PilotLaunchIntent('Synthetic',binding_digest(row),frozenset()),
                               SimpleNamespace(_pilot_only=True),clock=lambda:10)
            ui._pilot_once=launch
            with patch.object(ui, '_host_lock_failed', False), patch.object(ui, '_host_lock', SimpleNamespace(isLocked=lambda: True)):
                self.assertEqual(launch.step(), 'WAIT_READY')
                browser=ui.browsers[case.sid]
                ui._pilot_location_observed(case.sid,browser,'about:blank')
                self.assertEqual(launch.state, 'WAIT_READY')
                self.assertEqual(launch.attempts, 0)
                self.assertFalse(case.ui.auto_controller.core.pilot_active(case.sid))

    def test_unopened_douyin_and_pdd_are_known_clean_not_unknown(self):
        case=fixture.DualFactoryTests('test_one_dual_source_original_controller_scheduler_and_default_off')
        case.setUp(); self.addCleanup(case.tearDown)
        other=case.registry.create('pinduoduo','Synthetic other')
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY':'1'}):
            case.build(); ui=case.ui
            self.assertEqual(ui.browsers,{})
            for sid in (case.sid,other['session_id']):
                self.assertIs(ui.store_source._pick(sid),ui.store_source.native)
                metadata=ui.store_source.metadata(sid)
                self.assertIs(metadata['cleanup_done'],True)
                self.assertIs(metadata['cleanup_confirmed'],True)
            record=case.registry.get(case.sid)
            launch=OneShotPilot(ui, PilotLaunchIntent('Synthetic',binding_digest(record),frozenset()),
                                SimpleNamespace(_pilot_only=True),clock=lambda:10)
            self.assertTrue(launch._idle(ui.auto_controller.core))
            # Select only the target through the actual UI using an inert page.
            # The other platform must stay unopened and remain provably idle.
            from tests.test_pilot_once_ui import SyntheticBrowser
            ui.browser_factory = SyntheticBrowser
            ui.shop_login = None
            ui._pilot_once = launch
            with patch.object(ui, '_host_lock_failed', False), patch.object(ui, '_host_lock', SimpleNamespace(isLocked=lambda: True)):
                self.assertEqual(launch.step(), 'WAIT_READY')
            self.assertEqual(ui.current_session_id, case.sid)
            self.assertEqual(set(ui.browsers), {case.sid})
            self.assertTrue(launch._idle(ui.auto_controller.core))
            self.assertIs(ui.store_source.metadata(other['session_id'])['cleanup_confirmed'], True)

if __name__ == '__main__': unittest.main()
