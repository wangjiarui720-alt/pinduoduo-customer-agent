"""Isolated UI-to-receipt pilot integration; all page/AI/platform data is synthetic."""
import copy
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QCoreApplication, QEvent, Qt
from PyQt6.QtWidgets import QPushButton

from core.reception_auto_reply import _message_key
from core.reception_ingress import OwnedIngressScope
from core.reception_store_dispatch import (StoreCohort, StorePendingCandidate,
    StoreDispatchScheduler, CDP_DUAL_DELIVERY_CONTRACT, PDD_NATIVE_DELIVERY_CONTRACT, PDD_NATIVE_EVENT_SOURCE)
from tests import test_reception_store_runtime as runtime_fixtures
from tests import test_reception_store_production as store_fixtures
from tests import test_reception_production as production_fixtures
from tests.test_native_reception import FakeBrowser as WidgetBrowser
from ui.native_reception import NativeReceptionUI
from ui.reception_fleet import ReceptionFleetCoordinator
from ui.reception_store_runtime import SOURCE_CAPABILITY_CDP_DUAL_V6, StoreReceptionRuntime
from ui.reception_store_production import StoreProductionNativeAutoReplyController


class PilotStoreFixture(store_fixtures.ReceptionStoreProductionTests):
    """Build an idle controller; only the actual UI permit may arm it."""
    def setUp(self):
        self._configure_reply_pacing()
        self.fixture = production_fixtures.ReceptionProductionTests(
            'test_verified_douyin_profile_is_independent_copy_without_mutating_readonly_default')
        self.fixture.setUp(configure_timing=False)
        self.addCleanup(self.fixture.tearDown)
        self.fixture.controller.dispose()
        self.scheduler = StoreDispatchScheduler(clock=lambda: self.fixture.now, max_event_age=120)
        record, browser, host = self.fixture.registry.get(self.fixture.sid), self.fixture.browser, self.fixture.host
        browser._disposed = False
        browser.profile = SimpleNamespace(persistentStoragePath=lambda: record['profile_dir'])
        browser.view.owned_page = SimpleNamespace(profile=lambda: browser.profile)
        browser.current_route_kind = 'chat_url'
        browser.view.url = lambda: SimpleNamespace(toString=lambda: self.scope.page_url)
        host.account_states = {self.fixture.sid: 'verified'}
        host._identity_epochs = {self.fixture.sid: 1}
        # The first actual UI authority binds this page at epoch 1. No arming or
        # baseline is performed here; the source computes subsequent epochs.
        self.scope = OwnedIngressScope(session_id=self.fixture.sid, shop_id=record['shop_id'],
            operator_id=record['user_id'], document_epoch='1:synthetic-document', connection_epoch='owned-connection',
            page_url='https://im.jinritemai.com/pc_seller_v2/main/workspace', session_exists=True,
            identity_verified=True, owned_page=True)
        self.current_scope, self.generation = self.scope, 1
        self.controller = StoreProductionNativeAutoReplyController(host, scheduler=self.scheduler,
            scope_provider=lambda sid: (self.current_scope, self.generation), core=self.fixture.core,
            transport=self.fixture.transport, clock=lambda: self.fixture.now, autostart=False)
        self.controller._scope_permits = lambda reservation: True  # synthetic policy only
        self.fixture.controller = self.controller


class PilotRuntimeFixture(runtime_fixtures.ReceptionStoreRuntimeTests):
    store_fixture_class = PilotStoreFixture

    def setUp(self):
        self.case = self.store_fixture_class('test_two_customers_use_same_real_core_jve_and_transport_serially')
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.fixture = self.case.fixture
        self.sid, self.scope = self.fixture.sid, self.case.scope
        self.controller, self.scheduler = self.case.controller, self.case.scheduler
        self.fixture.host._disposed = self.fixture.host._host_lock_failed = False
        self.fixture.host._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.source, self.focus = runtime_fixtures.SyntheticSource(self.case), runtime_fixtures.SyntheticFocus(self.case)
        self.controller.scope_provider = self.source.current_scope
        self.runtime = StoreReceptionRuntime(self.fixture.host, scheduler=self.scheduler,
            controller=self.controller, source=self.source, focus_adapter=self.focus,
            clock=lambda: self.fixture.now, autostart=False)
        self.addCleanup(self.runtime.dispose)


def make_pilot_runtime_fixture(fixture_class=PilotRuntimeFixture):
    return fixture_class('test_sdk_pending_scan_requires_baseline_and_uses_existing_dispatch')


# Fixture classes inherit many unrelated tests; they are helpers, not test suites.
del PilotStoreFixture, PilotRuntimeFixture


class PilotQtCdpIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        runtime_fixtures.ReceptionStoreRuntimeTests.setUpClass()

    def setUp(self):
        environment = patch.dict('os.environ', {'VUTIDE_DOUYIN_PILOT_ONLY': '1'})
        environment.start()
        self.addCleanup(environment.stop)
        self.case = make_pilot_runtime_fixture()
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.reception_settings = self.case.case.reception_settings
        f = self.fixture = self.case.fixture
        self.sid, self.runtime, self.controller = self.case.sid, self.case.runtime, self.case.controller
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertNotIn(self.sid, self.controller._epochs)
        f.registry.set_reply_policy(self.sid, auto_reply_enabled=False, ai_enabled=True)
        with f.core._ledger._connect() as db:
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', ?)", ('a' * 64, 1.0))
        self.original_host = f.host
        self.ui = NativeReceptionUI(registry=f.registry, enable_auto_reply=False, enable_identity_probe=False)
        self.ui._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.ui.current_session_id = self.sid
        self.ui.browsers = {self.sid: f.browser}
        self.ui.account_states = {self.sid: 'verified'}
        self.ui.page_states = {self.sid: ('ready', '')}
        self.ui._identity_epochs = {self.sid: 1}
        self.ui.auto_controller, self.ui.store_runtime = self.controller, self.runtime
        self.ui.store_source, self.ui.store_focus = self.case.source, self.case.focus
        self.runtime.status_changed.connect(self.ui._store_status_changed)
        self.controller.host = self.ui
        self.runtime.host = self.ui
        f.browser.open = Mock()
        self.case.source.dynamic_epochs.add(self.sid)
        self.case.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_CDP_DUAL_V6)
        self.case.source.on_start = self.emit_cut
        self.ui.fleet = ReceptionFleetCoordinator(self.ui, pdd_adapter=SimpleNamespace(
            backend_session_binding=lambda sid: None, dispose=lambda: True), clock=lambda: f.now, autostart=False)
        self.ui.fleet.changed.connect(self.ui._fleet_changed)
        self.addCleanup(self.cleanup_ui)

    def cleanup_ui(self):
        self.ui.fleet.pause([self.sid])
        self.ui.fleet.dispose()
        # All side effects in this process are synthetic. Retire the fixture's
        # own guard even when a test deliberately leaves a pending callback.
        from ui.auto_reply.manager import auto_reply_manager
        auto_reply_manager.release_reception_pilot_guard(self.ui._pilot_guard_token)
        self.runtime.host = self.original_host
        self.controller.host = self.original_host
        self.ui.fleet = self.ui.auto_controller = self.ui.store_runtime = None
        self.ui.store_source = self.ui.store_focus = None
        self.ui.browsers = {}
        self.ui._host_lock = None
        self.ui.dispose()
        # The tests construct and replace actual Qt card widgets; drain their
        # deferred destruction before tearing down the shared QApplication.
        self.ui.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.fixture.app.processEvents()

    def emit_cut(self, sid, token):
        scope, generation = self.case.source.current_scope(sid)
        self.case.source.baseline.emit(sid, token, StoreCohort(scope, generation, self.fixture.now,
            source='verified_nonreplaying_registration_cut', generation_verified=True,
            baseline_kind='nonreplaying_registration_cut', registration_sequence=10,
            delivery_contract=CDP_DUAL_DELIVERY_CONTRACT))

    def emit_event(self, **changes):
        token = self.case.source.started[-1][1]
        proof = dict(source='verified_cdp_dual_text_delivery', delivery_contract=CDP_DUAL_DELIVERY_CONTRACT,
            cdp_delivery_verified=True, cdp_binary_delivery_verified=False, sdk_delivery_verified=False,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True, realtime_verified=False,
            history=None, automated_source=None, suppressed=None, registration_sequence=11)
        self.case.source.emit_event(self.sid, token, **{**proof, **changes})

    def request_pilot(self):
        from ui.auto_reply.manager import auto_reply_manager
        from ui.reception_pilot_once import OneShotPilot, PilotLaunchIntent, binding_digest
        self.ui.store_source.metadata = lambda _sid: dict(cleanup_done=True, cleanup_confirmed=True)
        row = self.fixture.registry.get(self.sid)
        intent = PilotLaunchIntent(row['display_name'], binding_digest(row), frozenset({'a' * 64}))
        launch = OneShotPilot(self.ui, intent, auto_reply_manager, clock=lambda:10)
        self.ui._pilot_once = launch
        with patch.object(auto_reply_manager, '_pilot_only', True):
            return launch.step()

    def start_pilot(self):
        self.assertEqual(self.request_pilot(), 'REQUESTED', self.ui.status.text())
        for _ in range(5):
            self.ui.fleet.tick()
        self.assertTrue(self.fixture.core.pilot_active(self.sid), self.ui.status.text())
        self.assertTrue(self.runtime.metadata(self.sid)['ready'], self.ui.fleet.store_metadata(self.sid))

    def shop_card(self, sid, filter_index=1):
        self.ui.session_filter.setCurrentIndex(filter_index)
        self.ui.refresh_sessions()
        for index in range(self.ui.shop_list.count()):
            item = self.ui.shop_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == sid:
                card = self.ui.shop_list.itemWidget(item)
                self.assertIsNotNone(card)
                return card
        self.fail('synthetic store card not shown')

    def test_pilot_card_reports_real_running_and_stopped_state_without_writing_preference(self):
        self.start_pilot()
        card = self.shop_card(self.sid)
        self.assertEqual(card.findChild(QPushButton, 'receptionCardState').text(), '实时试运行')
        # The card now represents the persisted auto-reception preference,
        # independently of AI generation and the nonpersistent pilot.
        self.assertFalse(card.toggle.isChecked())
        self.assertFalse(card.toggle.isEnabled())
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        card.toggle.click()  # A disabled display cannot alter reception.
        self.assertTrue(self.fixture.core.pilot_active(self.sid))
        self.assertTrue(self.runtime.metadata(self.sid)['ready'])
        self.ui.pilot_button.click()
        for _ in range(5):
            self.ui.fleet.tick()
        card = self.shop_card(self.sid)
        self.assertEqual(card.findChild(QPushButton, 'receptionCardState').text(), '接待已暂停')
        self.assertFalse(card.toggle.isChecked())  # Auto reception remains off after the pilot.
        self.assertTrue(self.fixture.registry.get(self.sid)['ai_enabled'])
        self.assertTrue(card.toggle.isEnabled())  # Normal reception is available again.
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_pilot_card_distinguishes_preparing_paused_and_unverified(self):
        self.start_pilot()
        states = [
            ({'phase': 'PREPARING', 'enabled': False, 'ready': False}, '试运行准备中', False),
            ({'phase': 'PAUSED', 'enabled': False, 'ready': False}, '接待已暂停', False),
            ({'phase': 'BLOCKED', 'enabled': False, 'ready': False}, '试运行未启动', False),
            ({'phase': 'STOP_UNVERIFIED', 'enabled': False, 'ready': False,
              'stop_unverified': True}, '结果待核验', False),
            ({'phase': 'RUNNING', 'enabled': True, 'ready': True,
              'dispatch_pending': True}, '等待平台回执', False),
        ]
        for state, expected, checked in states:
            with self.subTest(phase=state['phase']), patch.object(self.ui.fleet, 'store_metadata', return_value=state):
                card = self.shop_card(self.sid)
                self.assertEqual(card.findChild(QPushButton, 'receptionCardState').text(), expected)
                self.assertFalse(card.toggle.isEnabled())
                self.assertEqual(card.toggle.isChecked(), checked)
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_pilot_card_does_not_change_other_store_preference_or_start_it(self):
        other = self.fixture.registry.create('douyin', 'Synthetic second store')
        other_id = other['session_id']
        self.fixture.registry.bind_verified_identity(other_id, {'success': True, 'platform': 'douyin',
            'shop_id': 'other-official-shop', 'user_id': 'other-official-operator'})
        self.fixture.registry.set_reply_policy(other_id, auto_reply_enabled=False, ai_enabled=True)
        self.start_pilot()
        # A saved binding alone is not evidence of a currently logged-in page.
        self.assertFalse(self.ui._session_flags(self.fixture.registry.get(other_id))['verified'])
        card = self.shop_card(other_id, filter_index=2)
        self.assertNotEqual(card.findChild(QPushButton, 'receptionCardState').text(), '实时试运行')
        self.assertFalse(card.toggle.isEnabled())
        self.assertFalse(card.toggle.isChecked())  # Its auto reception remains off; AI is separate.
        self.assertTrue(self.fixture.registry.get(other_id)['ai_enabled'])
        card.toggle.click()
        self.assertFalse(self.fixture.registry.get(other_id)['auto_reply_enabled'])
        self.assertFalse(self.fixture.core.pilot_active(other_id))
        self.assertTrue(self.fixture.core.pilot_active(self.sid))
        self.assertEqual(self.fixture.transport.sends, [])

    def test_stale_card_callback_cannot_promote_pilot_to_persistent_reception(self):
        self.start_pilot()
        self.ui._toggle_shop_auto_reply(self.sid, True)
        self.assertFalse(self.fixture.registry.get(self.sid)["auto_reply_enabled"])
        self.assertTrue(self.fixture.core.pilot_active(self.sid))
        self.assertTrue(self.runtime.metadata(self.sid)["ready"])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_stale_card_callback_rechecks_live_identity_before_starting(self):
        with patch.object(self.ui, "_session_flags", return_value={"verified": False}):
            self.ui._toggle_shop_auto_reply(self.sid, True)
        self.assertFalse(self.fixture.registry.get(self.sid)["auto_reply_enabled"])
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertEqual(self.fixture.transport.sends, [])

    def test_real_focus_uses_current_pilot_without_persisting_auto_preference(self):
        from ui.reception_store_focus import OwnedStoreFocusAdapter
        from tests.test_reception_store_focus import RecordingPage

        page = RecordingPage(self.fixture.browser.profile)
        self.fixture.browser.view.owned_page = page
        adapter = OwnedStoreFocusAdapter(self.ui, controller=self.controller,
            scope_provider=self.case.source.current_scope, clock=lambda: self.fixture.now, autostart=False)
        self.addCleanup(adapter.dispose)
        self.runtime.focus_adapter = self.ui.store_focus = adapter
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertFalse(adapter.set_enabled(self.sid, True))
        self.start_pilot()
        self.assertTrue(adapter.metadata(self.sid)['enabled'])
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.ui.pilot_button.click()
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(adapter.set_enabled(self.sid, True))
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_page_reload_reports_pilot_stopped_without_restarting_or_persisting(self):
        self.start_pilot()
        self.ui._page_state_changed(self.sid, 'loading', '页面加载中')
        for _ in range(5):
            self.fixture.app.processEvents()
            self.ui.fleet.tick()
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(self.runtime.metadata(self.sid)['enabled'])
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertIn('试运行', self.ui.pilot_notice.text())
        self.assertIn('重新开启', self.ui.pilot_notice.text())
        self.assertIn('试运行', self.ui.status.text())
        self.assertEqual(self.fixture.transport.sends, [])

    def test_page_reload_preserves_unknown_send_warning(self):
        self.start_pilot()
        uncertain = {'enabled': False, 'pending': False, 'in_flight': False, 'unverified_dispatch': True}
        with patch.object(self.controller, 'shutdown_state', return_value=uncertain):
            self.ui._page_state_changed(self.sid, 'loading', '页面加载中')
            self.assertIn('待核验', self.ui.pilot_notice.text())
            self.assertNotIn('已停止', self.ui.pilot_notice.text())
            self.assertIn('待核验', self.ui.status.text())
            self.assertIsNotNone(self.ui._pilot_guard_token)
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_page_reload_without_pilot_keeps_normal_loading_status(self):
        self.ui._page_state_changed(self.sid, 'loading', '页面加载中')
        self.assertEqual(self.ui.status.text(), '页面加载中')
        self.assertFalse(getattr(self.ui, '_pilot_failure', ''))
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertEqual(self.fixture.transport.sends, [])

    def test_route_loss_reports_stopped_pilot_without_page_state_signal(self):
        self.start_pilot()
        self.fixture.browser.current_route_kind = 'other'
        for _ in range(5):
            self.fixture.app.processEvents()
            self.runtime.tick()
            self.ui.fleet.tick()
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(self.runtime.metadata(self.sid)['enabled'])
        self.assertIn('试运行', self.ui.pilot_notice.text())
        self.assertIn('重新开启', self.ui.pilot_notice.text())
        self.assertIn('试运行', self.ui.status.text())
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_route_recovery_does_not_convert_revoked_pilot_to_formal_reception(self):
        self.start_pilot()
        self.fixture.browser.current_route_kind = 'other'
        for _ in range(5):
            self.fixture.app.processEvents()
            self.runtime.tick()
            self.ui.fleet.tick()
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(self.runtime.metadata(self.sid)['enabled'])

        self.fixture.browser.current_route_kind = 'chat_url'
        self.fixture.now += 180
        for _ in range(5):
            self.fixture.app.processEvents()
            self.runtime.tick()
            self.ui.fleet.tick()
        state = self.ui.fleet.fleet.metadata([self.sid])['stores'][self.sid]
        self.assertFalse(state['requested'])
        self.assertFalse(self.runtime.metadata(self.sid)['enabled'])
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertEqual(self.fixture.transport.sends, [])

    def test_route_loss_does_not_report_unverified_send_stopped(self):
        self.start_pilot()
        uncertain = {'enabled': False, 'pending': False, 'in_flight': False, 'unverified_dispatch': True}
        with patch.object(self.controller, 'shutdown_state', return_value=uncertain):
            self.fixture.browser.current_route_kind = 'other'
            for _ in range(5):
                self.fixture.app.processEvents()
                self.runtime.tick()
                self.ui.fleet.tick()
            self.assertIn('待核验', self.ui.pilot_notice.text())
            self.assertNotIn('已停止', self.ui.pilot_notice.text())
            self.assertIsNotNone(self.ui._pilot_guard_token)
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_explicit_pilot_stop_does_not_report_interruption(self):
        self.start_pilot()
        self.ui.pilot_button.click()
        for _ in range(5):
            self.fixture.app.processEvents()
            self.ui.fleet.tick()
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertNotIn('重新开启', self.ui.pilot_notice.text())
        self.assertEqual(self.ui.status.text(), '本店抖音实时试运行已停止')
        self.assertEqual(self.fixture.transport.sends, [])

    def test_unverified_probe_then_verified_never_revives_pilot(self):
        self.start_pilot()
        self.ui._identity_probe_enabled = True
        epoch = self.ui._identity_epochs[self.sid]
        session = self.fixture.registry.get(self.sid)
        def respond(_page, _script, callback, **_kwargs):
            callback({})
        reports = [
            {'verified': False},
            {'verified': True, 'shop_id': session['shop_id'], 'user_id': session['user_id']},
        ]
        with patch('ui.reception_native_input.run_owned_page_script', side_effect=respond), \
                patch('core.reception_dom.build_account_identity_script', return_value='null'), \
                patch('core.reception_dom.normalize_account_identity', side_effect=reports), \
                patch('ui.native_reception.QTimer.singleShot'):
            self.ui._probe_account_identity(self.sid, self.fixture.browser)
            self.assertEqual(self.ui.account_states[self.sid], 'unverified')
            self.assertFalse(self.fixture.core.pilot_active(self.sid))
            self.assertGreater(self.ui._identity_epochs[self.sid], epoch)
            self.ui._probe_account_identity(self.sid, self.fixture.browser)
        self.assertEqual(self.ui.account_states[self.sid], 'verified')
        self.assertFalse(self.fixture.core.pilot_binding_valid(
            self.sid, 'douyin', session['shop_id'], session['user_id']))
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_verified_probe_does_not_interrupt_running_pilot(self):
        self.start_pilot()
        self.ui._identity_probe_enabled = True
        session = self.fixture.registry.get(self.sid)
        epoch = self.ui._identity_epochs[self.sid]
        def respond(_page, _script, callback, **_kwargs):
            callback({})
        with patch('ui.reception_native_input.run_owned_page_script', side_effect=respond), \
                patch('core.reception_dom.build_account_identity_script', return_value='null'), \
                patch('core.reception_dom.normalize_account_identity', return_value={
                    'verified': True, 'shop_id': session['shop_id'], 'user_id': session['user_id']}), \
                patch('ui.native_reception.QTimer.singleShot'):
            self.ui._probe_account_identity(self.sid, self.fixture.browser)
        self.assertEqual(self.ui._identity_epochs[self.sid], epoch)
        self.assertTrue(self.fixture.core.pilot_active(self.sid))
        self.assertTrue(self.runtime.metadata(self.sid)['ready'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_unverified_probe_retains_unknown_dispatch_guard(self):
        self.start_pilot()
        self.ui._identity_probe_enabled = True
        def respond(_page, _script, callback, **_kwargs):
            callback({})
        with patch.object(self.controller, 'shutdown_state', return_value={
                'enabled': False, 'pending': False, 'in_flight': False,
                'unverified_dispatch': True}), \
                patch('ui.reception_native_input.run_owned_page_script', side_effect=respond), \
                patch('core.reception_dom.build_account_identity_script', return_value='null'), \
                patch('core.reception_dom.normalize_account_identity', return_value={'verified': False}), \
                patch('ui.native_reception.QTimer.singleShot'):
            self.ui._probe_account_identity(self.sid, self.fixture.browser)
            self.assertFalse(self.fixture.core.pilot_active(self.sid))
            self.assertIsNotNone(self.ui._pilot_guard_token)
            self.assertIn('待核验', self.ui.pilot_notice.text())
        self.assertEqual(self.fixture.transport.sends, [])

    def test_unverified_identity_during_submitted_send_retains_real_guard(self):
        # Real controller and ledger with a synthetic platform transport. A
        # committed but unconfirmed message must not become resendable.
        self.start_pilot()
        self.emit_event()
        self.runtime.tick()
        self.case.focus.respond()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.case.case.wait_prepared()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.assertEqual(len(self.fixture.transport.sends), 1)
        self.ui._probe_identity_unverified(self.sid)
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertTrue(self.controller.shutdown_state(self.sid)['unverified_dispatch'])
        self.assertIsNotNone(self.ui._pilot_guard_token)
        self.assertEqual(len(self.fixture.transport.sends), 1)

    def test_identity_probe_timeout_reports_stopped_pilot(self):
        self.start_pilot()
        self.ui._identity_probe_enabled = True

        def emit_late(_page, _script, callback, **_kwargs):
            callback({})

        with patch('ui.reception_native_input.run_owned_page_script', side_effect=emit_late), \
                patch('ui.native_reception.time.monotonic', side_effect=[100.0, 109.0]):
            self.ui._probe_account_identity(self.sid, self.fixture.browser)
        for _ in range(5):
            self.fixture.app.processEvents()
            self.ui.fleet.tick()
        self.assertEqual(self.ui.account_states[self.sid], 'unverified')
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertIn('试运行当前未运行', self.ui.pilot_notice.text())
        self.assertIn('账号', self.ui.status.text())
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_unreadable_shutdown_never_claims_stopped_or_releases_guard(self):
        self.start_pilot()
        self.fixture.core.disable_douyin_pilot(self.sid)
        with patch.object(self.controller, 'shutdown_state', side_effect=RuntimeError('unavailable')):
            self.ui._refresh_pilot_controls()
            self.assertIn('待核验', self.ui.pilot_notice.text())
            self.assertNotIn('已停止', self.ui.pilot_notice.text())
            self.assertIsNotNone(self.ui._pilot_guard_token)
        self.assertEqual(self.fixture.transport.sends, [])

    def test_start_failure_is_not_reported_as_a_stopped_run(self):
        with patch.object(self.ui.fleet, 'start', side_effect=RuntimeError('synthetic failure')) as start:
            self.assertEqual(self.request_pilot(), 'NOT_STARTED')
            start.assert_called_once_with([self.sid])
        self.assertIn('未启动', self.ui.status.text())
        self.assertNotIn('已停止', self.ui.status.text())
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_real_focus_rejects_old_pilot_after_store_switch(self):
        from ui.reception_store_focus import OwnedStoreFocusAdapter
        from tests.test_reception_store_focus import RecordingPage

        self.fixture.browser.view.owned_page = RecordingPage(self.fixture.browser.profile)
        adapter = OwnedStoreFocusAdapter(self.ui, controller=self.controller,
            scope_provider=self.case.source.current_scope, clock=lambda: self.fixture.now, autostart=False)
        self.addCleanup(adapter.dispose)
        self.runtime.focus_adapter = self.ui.store_focus = adapter
        other = self.fixture.registry.create('douyin', 'Synthetic other shop')
        browser = WidgetBrowser(other)
        self.ui.browsers[other['session_id']] = browser
        self.ui.pages.addWidget(browser)
        self.start_pilot()
        self.ui.open_session(other['session_id'])
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(adapter.set_enabled(self.sid, True))
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_real_button_coordinator_cdp_v6_to_fake_confirmed_receipt(self):
        self.reception_settings["reply_time"].update(first=2, normal=2)
        self.reception_settings["human_coop"]["enabled"] = True
        before = self.fixture.registry.get(self.sid)
        self.start_pilot()
        self.assertIn('重复回复', self.ui.pilot_notice.text())
        self.assertIn('拼多多', self.ui.pilot_notice.text())
        self.assertEqual(self.runtime._runs[self.sid].held[-2], CDP_DUAL_DELIVERY_CONTRACT)
        self.emit_event()
        self.runtime.tick()
        self.case.focus.respond()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.fixture.spin(lambda: self.sid in self.controller._prepared and self.sid in self.controller._pending)
        # Drive the actual observation loop through the 30-second human
        # handoff window and 2-second reply delay with a synthetic clock.
        for _ in range(8):
            self.assertEqual(self.controller._pending[self.sid]["kind"], "observe")
            self.assertEqual(self.fixture.transport.sends, [])
            self.fixture.now += 4.0
            self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
            self.runtime.tick()
            self.controller.tick()
        self.case.case.wait_prepared()
        self.assertEqual(self.fixture.transport.sends, [])
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.assertEqual(len(self.fixture.transport.sends), 1)
        self.fixture.transport.respond(self.sid, {'status': 'SENT_UNVERIFIED', 'submitted': True}, 'send')
        self.controller.tick()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw(outgoing='synthetic safe candidate'))
        self.case.case.wait_idle()
        self.assertFalse(self.case.scheduler.metadata(self.case.scope)['in_flight'])
        self.assertEqual(self.fixture.engine.await_count, 1)
        self.assertEqual(len(self.fixture.transport.sends), 1)
        after = self.fixture.registry.get(self.sid)
        self.assertEqual((after['ai_enabled'], after['auto_reply_enabled']),
                         (before['ai_enabled'], before['auto_reply_enabled']))

    def test_manual_reply_during_wait_discards_the_queued_candidate(self):
        self.reception_settings["human_coop"]["enabled"] = True
        self.reception_settings["reply_time"].update(first=2, normal=2)
        self.start_pilot()
        self.emit_event()
        self.runtime.tick()
        self.case.focus.respond()
        transport = self.fixture.transport
        transport.respond(self.sid, self.case.case.cut_raw())
        self.fixture.spin(lambda: self.sid in self.controller._prepared and self.sid in self.controller._pending)
        self.assertEqual(self.controller._pending[self.sid]["kind"], "observe")

        self.fixture.now += 4.0
        transport.respond(self.sid, self.case.case.cut_raw(outgoing="synthetic human response"))
        self.assertNotIn(self.sid, self.controller._prepared)
        self.assertNotIn(self.sid, self.controller._store_tickets)

        self.fixture.now += 28.0
        self.runtime.tick()
        self.controller.tick()
        self.assertEqual(transport.sends, [])
        self.assertTrue(self.runtime.metadata(self.sid)["ready"])

    def test_process_gate_rejects_normal_start_even_with_clean_ledger(self):
        with self.fixture.core._ledger._connect() as db:
            db.execute('DELETE FROM reception_messages')
        self.ui.fleet.start_on_launch()
        self.ui.fleet.start()
        self.ui.fleet.set_enabled(self.sid, True)
        self.controller.set_enabled(self.sid, True)
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertFalse(self.runtime.enable(self.sid, True)['enabled'])
        self.ui.start_native_auto()
        self.ui._auto_reply_toggled(True)
        self.ui.fleet.tick()
        self.assertEqual(self.case.source.started, [])
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(self.fixture.registry.get(self.sid)['auto_reply_enabled'])
        self.start_pilot()

    def test_pdd_and_pending_cannot_enter_pilot_scheduler(self):
        self.start_pilot()
        run = self.runtime._runs[self.sid]
        candidate = StorePendingCandidate(run.scope, run.generation, self.case.case.ref('old'), self.fixture.now,
            account_verified=True, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, latest_incoming_verified=True,
            pending_reply_verified=True, observation_complete=True)
        self.assertEqual(self.runtime.submit_pending(self.sid, run.token, candidate).status, 'REJECTED')
        self.emit_event(name='pdd-probe', source=PDD_NATIVE_EVENT_SOURCE,
            delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT, cdp_delivery_verified=False)
        self.runtime.tick()
        self.assertEqual(self.case.focus.requests, [])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_old_exact_message_id_is_not_reclaimed(self):
        self.start_pilot()
        self.emit_event()
        self.runtime.tick()
        self.case.focus.respond()
        snapshot = self.controller._snapshot(self.sid, self.case.case.cut_raw())[1]
        with self.fixture.core._ledger._connect() as db:
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', ?)",
                       (_message_key(snapshot), 1.0))
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.assertEqual(self.fixture.engine.await_count, 0)
        self.assertEqual(self.fixture.transport.sends, [])

    def test_click_stop_revokes_and_rejects_old_callbacks(self):
        self.start_pilot()
        self.emit_event()
        self.runtime.tick()
        request, callback = self.case.focus.requests[-1]
        self.ui.pilot_button.click()
        callback(self.case.focus.proof(request))
        self.runtime.tick()
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(self.runtime.metadata(self.sid)['enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_switch_store_revokes_pilot(self):
        other = self.fixture.registry.create('douyin', 'Synthetic other shop')
        other_id = other['session_id']
        browser = WidgetBrowser(other)
        self.ui.browsers[other_id] = browser
        self.ui.pages.addWidget(browser)
        self.start_pilot()
        self.ui.open_session(other_id)
        self.assertEqual(self.ui.current_session_id, other_id)
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(self.runtime.metadata(self.sid)['enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_preflight_failure_revokes_pilot(self):
        self.case.source.capabilities = copy.deepcopy(runtime_fixtures.SOURCE_CAPABILITY)
        with patch.object(self.ui.fleet, 'start', wraps=self.ui.fleet.start) as start:
            self.request_pilot()
            start.assert_called_once_with([self.sid])
        for _ in range(5):
            self.ui.fleet.tick()
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertEqual(self.case.source.started, [])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_delete_entry_stops_before_delegating_removal(self):
        self.start_pilot()
        delete = Mock()
        self.ui._shop_actions = SimpleNamespace(delete=delete)
        self.ui.delete_session(self.sid)
        delete.assert_called_once_with(self.sid)
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(self.runtime.metadata(self.sid)['enabled'])
        self.assertEqual(self.fixture.transport.sends, [])
        self.ui._shop_actions = None

    def test_identity_rebinding_invalidates_active_pilot(self):
        self.start_pilot()
        with self.assertRaises(ValueError):
            self.fixture.registry.bind_verified_identity(self.sid, {'success': True, 'platform': 'douyin',
                'shop_id': 'synthetic-other-shop', 'user_id': 'synthetic-other-operator'})
        self.ui.account_states[self.sid] = 'unverified'
        self.runtime.tick()
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertFalse(self.runtime.metadata(self.sid)['enabled'])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_jev_unavailable_does_not_itself_block_fake_delivery(self):
        self.fixture.engine.return_value = {'text': 'synthetic safe candidate', 'jev_available': False,
            'may_auto_send': True, 'reason': 'ready', 'verdict_summary': 'synthetic unavailable'}
        self.start_pilot()
        self.emit_event()
        self.runtime.tick()
        self.case.focus.respond()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.case.case.wait_prepared()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.assertEqual(len(self.fixture.transport.sends), 1)

    def test_stop_after_submission_keeps_in_flight_guard(self):
        self.start_pilot()
        self.emit_event()
        self.runtime.tick()
        self.case.focus.respond()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.case.case.wait_prepared()
        self.fixture.transport.respond(self.sid, self.case.case.cut_raw())
        self.assertEqual(len(self.fixture.transport.sends), 1)
        self.ui.pilot_button.click()
        self.assertFalse(self.fixture.core.pilot_active(self.sid))
        self.assertIsNotNone(self.ui._pilot_guard_token)
        self.assertIn('待核验', self.ui.status.text())
        self.assertEqual(len(self.fixture.transport.sends), 1)


if __name__ == '__main__':
    unittest.main()
