"""Real Qt UI and fleet one-shot hooks with synthetic data and transport."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from PyQt6.QtCore import pyqtSignal, QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication, QWidget
from core.embedded_sessions import EmbeddedSessionRegistry
from ui.native_reception import NativeReceptionUI
from ui.reception_pilot_once import OneShotPilot, PilotLaunchIntent, binding_digest


class SyntheticBrowser(QWidget):
    page_state = pyqtSignal(str, str)
    avatar_ready = pyqtSignal(str, str)
    page_title = pyqtSignal(str)
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self._disposed = False
        self.current_route_kind = 'chat_url'
    def open(self): pass
    def dispose(self): self._disposed = True


class RealUiCancellationExperiment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(['ui-cancel-tests'])

    def setUp(self):
        self.env = patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY':'1'})
        self.env.start(); self.addCleanup(self.env.stop)
        self.temp = tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        self.registry = EmbeddedSessionRegistry(Path(self.temp.name) / 'sessions.json')
        self.target = self.registry.create('douyin', 'Synthetic')
        self.other = self.registry.create('douyin', 'Other')
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=SyntheticBrowser,
                                    enable_auto_reply=False, enable_identity_probe=False)
        self.ui.shop_login = None
        self.ui.open_session(self.target['session_id'])
        self.assertEqual(self.ui.current_session_id, self.target['session_id'])
        row = {'platform':'douyin', 'session_id':'test-session', 'shop_id':'test-shop', 'user_id':'test-user'}
        intent = PilotLaunchIntent('Synthetic', binding_digest(row), frozenset())
        self.launch = OneShotPilot(self.ui, intent, SimpleNamespace(_pilot_only=True), clock=lambda:10)
        self.launch.host = self.ui
        self.launch.sid = self.target['session_id']
        self.launch.state = 'WAIT_READY'
        self.ui._pilot_once = self.launch
        self.addCleanup(self.cleanup_ui)

    def cleanup_ui(self):
        self.ui.dispose()
        self.ui.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_real_open_session_switch_away_and_back_cancels(self):
        self.ui.open_session(self.other['session_id'])
        self.assertEqual(self.ui.current_session_id, self.other['session_id'])
        self.ui.open_session(self.target['session_id'])
        self.assertEqual(self.ui.current_session_id, self.target['session_id'])
        self.assertEqual(self.launch.state, 'CANCELLED')
        self.assertEqual(self.launch.step(), 'CANCELLED')
        self.assertEqual(self.launch.attempts, 0)

    def test_real_user_pause_cancels(self):
        self.ui.pause_native_auto()
        self.assertEqual(self.launch.state, 'CANCELLED')
        self.assertEqual(self.launch.step(), 'CANCELLED')
        self.assertEqual(self.launch.attempts, 0)

    def test_real_host_dispose_cancels(self):
        self.ui.dispose()
        self.assertEqual(self.launch.state, 'CANCELLED')
        self.assertEqual(self.launch.step(), 'CANCELLED')
        self.assertEqual(self.launch.attempts, 0)


class RealFleetCancellationExperiment(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from tests import test_pilot_qt_cdp_integration as fixture
        fixture.PilotQtCdpIntegrationTests.setUpClass()

    def setUp(self):
        from tests import test_pilot_qt_cdp_integration as fixture
        self.case = fixture.PilotQtCdpIntegrationTests(
            'test_pilot_card_reports_real_running_and_stopped_state_without_writing_preference')
        self.case.setUp(); self.addCleanup(self.case.doCleanups)
        row = {'platform':'douyin', 'session_id':'test-session', 'shop_id':'test-shop', 'user_id':'test-user'}
        intent = PilotLaunchIntent('Synthetic', binding_digest(row), frozenset())
        self.launch = OneShotPilot(self.case.ui, intent, SimpleNamespace(_pilot_only=True), clock=lambda:10)
        self.launch.host = self.case.ui
        self.launch.sid = self.case.sid
        self.launch.state = 'WAIT_READY'
        self.case.ui._pilot_once = self.launch

    def test_direct_real_coordinator_pause_cancels_before_a_start(self):
        self.case.ui.fleet.pause([self.case.sid])
        self.assertEqual(self.launch.step(), 'CANCELLED')
        self.assertEqual(self.launch.attempts, 0)
        self.assertFalse(self.case.fixture.core.pilot_active(self.case.sid))
        self.assertEqual(self.case.fixture.transport.sends, [])

    def test_direct_real_ai_setting_change_cancels_before_a_start(self):
        self.case.ui.fleet.set_ai_enabled(self.case.sid, False)
        self.assertEqual(self.launch.step(), 'CANCELLED')
        self.assertEqual(self.launch.attempts, 0)
        self.assertFalse(self.case.fixture.core.pilot_active(self.case.sid))
        self.assertEqual(self.case.fixture.transport.sends, [])

    def test_actual_probe_unverified_then_verified_cancels_old_intent(self):
        ui, sid, f = self.case.ui, self.case.sid, self.case.fixture
        ui._identity_probe_enabled = True
        session = f.registry.get(sid)
        def respond(_page, _script, callback, **_kwargs): callback({})
        reports = [{'verified': False}, {'verified': True, 'shop_id': session['shop_id'], 'user_id': session['user_id']}]
        with patch('ui.reception_native_input.run_owned_page_script', side_effect=respond), \
                patch('core.reception_dom.build_account_identity_script', return_value='null'), \
                patch('core.reception_dom.normalize_account_identity', side_effect=reports), \
                patch('ui.native_reception.QTimer.singleShot'):
            ui._probe_account_identity(sid, f.browser)
            self.assertEqual(ui.account_states[sid], 'unverified')
            ui._probe_account_identity(sid, f.browser)
        self.assertEqual(ui.account_states[sid], 'verified')
        self.assertEqual(self.launch.step(), 'CANCELLED')
        self.assertEqual(self.launch.attempts, 0)
        self.assertEqual(f.transport.sends, [])

    def test_initial_unverified_probe_does_not_cancel_loading(self):
        ui, sid = self.case.ui, self.case.sid
        ui.account_states[sid] = 'unverified'
        ui._probe_identity_unverified(sid)
        self.assertEqual(self.launch.state, 'WAIT_READY')
        self.assertEqual(self.launch.attempts, 0)

    def test_actual_same_url_reload_after_verified_cancels(self):
        ui, sid = self.case.ui, self.case.sid
        self.assertEqual(ui.account_states[sid], 'verified')
        ui._page_state_changed(sid, 'loading', 'synthetic reload')
        ui._page_state_changed(sid, 'ready', 'synthetic ready')
        ui.account_states[sid] = 'verified'
        self.assertEqual(self.launch.step(), 'CANCELLED')
        self.assertEqual(self.launch.attempts, 0)

    def test_initial_unverified_page_load_does_not_cancel(self):
        ui, sid = self.case.ui, self.case.sid
        ui.account_states[sid] = 'unverified'
        ui._page_state_changed(sid, 'loading', 'synthetic initial load')
        self.assertEqual(self.launch.state, 'WAIT_READY')
        self.assertEqual(self.launch.attempts, 0)

    def test_actual_location_other_then_chat_cancels(self):
        ui, sid, browser = self.case.ui, self.case.sid, self.case.fixture.browser
        chat = 'https://im.jinritemai.com/pc_seller_v2/main/workspace'
        other = 'https://im.jinritemai.com/pc_seller_v2/main/task-order/pigeon'
        ui._pilot_location_observed(sid, browser, chat)
        self.assertEqual(self.launch.state, 'WAIT_READY')
        ui._pilot_location_observed(sid, browser, other)
        ui._pilot_location_observed(sid, browser, chat)
        self.assertEqual(self.launch.step(), 'CANCELLED')
        self.assertEqual(self.launch.attempts, 0)

    def test_actual_location_same_chat_is_ok_but_query_change_cancels(self):
        ui, sid, browser = self.case.ui, self.case.sid, self.case.fixture.browser
        chat = 'https://im.jinritemai.com/pc_seller_v2/main/workspace'
        ui._pilot_location_observed(sid, browser, chat)
        ui._pilot_location_observed(sid, browser, chat)
        self.assertEqual(self.launch.state, 'WAIT_READY')
        ui._pilot_location_observed(sid, browser, chat+'?different=1')
        ui._pilot_location_observed(sid, browser, chat)
        self.assertEqual(self.launch.step(), 'CANCELLED')

    def test_initial_merchant_then_chat_load_is_not_cancelled(self):
        ui, sid, browser = self.case.ui, self.case.sid, self.case.fixture.browser
        merchant = 'https://fxg.jinritemai.com/ffa/mshop/homepage/index'
        chat = 'https://im.jinritemai.com/pc_seller_v2/main/workspace'
        ui._pilot_location_observed(sid, browser, merchant)
        ui._pilot_location_observed(sid, browser, chat)
        self.assertEqual(self.launch.state, 'WAIT_READY')
        self.assertEqual(self.launch.attempts, 0)

    def test_manual_start_is_rejected_and_cancels_original_intent(self):
        ui, sid, f = self.case.ui, self.case.sid, self.case.fixture
        ui._refresh_pilot_controls()
        self.assertTrue(ui.pilot_button.isEnabled())
        ui.pilot_button.click()
        self.assertEqual(self.launch.state, 'CANCELLED')
        self.assertFalse(f.core.pilot_active(sid))
        self.assertIn('授权范围未核验', ui.status.text())
        self.assertEqual(self.launch.step(), 'CANCELLED')
        self.assertEqual(f.transport.sends, [])

    def test_actual_bootstrap_through_real_ui_with_hooks_starts_once(self):
        from ui.auto_reply.manager import auto_reply_manager
        ui, sid, f = self.case.ui, self.case.sid, self.case.fixture
        ui.store_source.metadata = lambda _sid: dict(cleanup_done=True, cleanup_confirmed=True)
        row = f.registry.get(sid)
        launch = OneShotPilot(ui, PilotLaunchIntent(row['display_name'], binding_digest(row), frozenset(['a' * 64])),
                              auto_reply_manager, clock=lambda:10)
        ui._pilot_once = launch
        with patch.object(auto_reply_manager, '_pilot_only', True):
            self.assertEqual(launch.step(), 'REQUESTED')
        for _ in range(5): ui.fleet.tick()
        self.assertTrue(f.core.pilot_active(sid))
        self.assertEqual(launch.attempts, 1)
        self.assertFalse(f.registry.get(sid)['auto_reply_enabled'])
        self.assertEqual(f.transport.sends, [])

    def test_show_event_triggers_once_using_real_production_hook(self):
        from PyQt6.QtGui import QShowEvent
        from ui.auto_reply.manager import auto_reply_manager
        ui, sid, f = self.case.ui, self.case.sid, self.case.fixture
        ui.store_source.metadata = lambda _sid: dict(cleanup_done=True, cleanup_confirmed=True)
        row = f.registry.get(sid)
        launch = OneShotPilot(ui, PilotLaunchIntent(row['display_name'], binding_digest(row),
                              frozenset(['a' * 64])), auto_reply_manager, clock=lambda:10)
        ui._pilot_once = launch
        ui._restored = False
        with patch.object(auto_reply_manager, '_pilot_only', True):
            ui.showEvent(QShowEvent())
        self.assertEqual(launch.state, 'REQUESTED')
        self.assertEqual(launch.attempts, 1)
        self.assertEqual(ui.current_session_id, sid)
        self.assertEqual(f.transport.sends, [])

    def test_pause_after_permit_creation_prevents_fleet_start(self):
        from ui.auto_reply.manager import auto_reply_manager
        ui, sid, f = self.case.ui, self.case.sid, self.case.fixture
        ui.store_source.metadata = lambda _sid: dict(cleanup_done=True, cleanup_confirmed=True)
        row = f.registry.get(sid)
        launch = OneShotPilot(ui, PilotLaunchIntent(row['display_name'], binding_digest(row),
                              frozenset(['a' * 64])), auto_reply_manager, clock=lambda:10)
        ui._pilot_once = launch
        enable = f.core.enable_bounded_douyin_pilot
        def pause_after_enable(*args, **kwargs):
            permit = enable(*args, **kwargs)
            ui.pause_native_auto()
            return permit
        with patch.object(auto_reply_manager, '_pilot_only', True), \
                patch.object(f.core, 'enable_bounded_douyin_pilot', side_effect=pause_after_enable), \
                patch.object(ui.fleet, 'start', wraps=ui.fleet.start) as start:
            self.assertEqual(launch.step(), 'CANCELLED')
            start.assert_not_called()
        self.assertFalse(f.core.pilot_active(sid))
        self.assertEqual(f.transport.sends, [])

    def test_reentrant_manual_stop_during_real_ui_start_never_restarts(self):
        from ui.auto_reply.manager import auto_reply_manager
        ui, sid, f = self.case.ui, self.case.sid, self.case.fixture
        ui.store_source.metadata = lambda _sid: dict(cleanup_done=True, cleanup_confirmed=True)
        row = f.registry.get(sid)
        launch = OneShotPilot(ui, PilotLaunchIntent(row['display_name'], binding_digest(row), frozenset(['a' * 64])),
                              auto_reply_manager, clock=lambda:10)
        ui._pilot_once = launch
        original_start = ui.fleet.start
        def stop_inside_start(*args, **kwargs):
            ui.pilot_button.click()  # nested explicit stop at a synchronous boundary
            return original_start(*args, **kwargs)
        with patch.object(auto_reply_manager, '_pilot_only', True), \
                patch.object(ui.fleet, 'start', side_effect=stop_inside_start):
            self.assertEqual(launch.step(), 'CANCELLED')
        self.assertFalse(f.core.pilot_active(sid))
        self.assertEqual(launch.step(), 'CANCELLED')
        self.assertEqual(f.transport.sends, [])


if __name__ == '__main__': unittest.main()


