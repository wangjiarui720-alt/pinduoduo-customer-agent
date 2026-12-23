"""Production capability/arming regression with Qt and temporary fake stores.

No WebEngine profile is loaded; all preparation, page reads and sends are fake.
"""
import copy
import inspect
import os
from pathlib import Path
import sqlite3
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication, QWidget
from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_auto_reply import ReceptionAutoReply
from core.reception_dom import DEFAULT_PROFILES
from core.reception_profiles import production_profile
from ui.reception_auto_reply import NativeAutoReplyController, OwnedPageTransport
from ui.reception_production import ProductionNativeAutoReplyController
from tests.test_native_auto_reply import FakeBrowser, FakeTransport, configure_immediate_replies, snapshot
from tests import test_native_reception as ui_fixtures


class ProfileRecordingTransport(FakeTransport):
    def __init__(self):
        super().__init__()
        self.received_profiles = []

    def snapshot(self, page, session, profile, callback):
        self.received_profiles.append(copy.deepcopy(profile))
        return super().snapshot(page, session, profile, callback)


class ReceptionProductionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["production-controller-tests"])

    def setUp(self, *, configure_timing=True):
        self.temporary = tempfile.TemporaryDirectory()
        self.folder = Path(self.temporary.name)
        self.now = 1000.0
        self.registry = EmbeddedSessionRegistry(self.folder / "sessions.json")
        self.session = self.registry.create("douyin", "Synthetic local label")
        self.sid = self.session["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "official-" + self.sid, "user_id": "official-operator"})
        self.registry.set_reply_policy(self.sid, auto_reply_enabled=True, ai_enabled=True)
        self.session = self.registry.get(self.sid)
        self.host = QWidget()
        self.host.registry, self.host.workers = self.registry, []
        self.host.current_session_id = self.sid
        self.browser = FakeBrowser(self.session)
        self.host.browsers, self.host.page_states = {self.sid: self.browser}, {self.sid: ("ready", "")}
        self.engine = AsyncMock(return_value={"text": "synthetic safe candidate", "jev_available": True,
            "may_auto_send": True, "reason": "ready", "verdict_summary": "synthetic gate only"})
        self.core = ReceptionAutoReply(ledger_path=self.folder / "test-ledger.sqlite3", reply_engine=self.engine,
                                      clock=lambda: self.now)
        self.transport = FakeTransport()
        self.controller = ProductionNativeAutoReplyController(self.host, core=self.core, transport=self.transport,
            clock=lambda: self.now, autostart=False)
        # Scope policy is synthetic too; never load or write real configuration.
        self.scope_allowed = True
        self.controller._scope_permits = Mock(side_effect=lambda reservation: self.scope_allowed)
        if configure_timing:
            configure_immediate_replies(self)

    def tearDown(self):
        try:
            self.controller.dispose()
            self.assertTrue(self.controller.wait_for_workers(1000))
            self.spin(lambda: not self.host.workers)
            self.host.close()
            self.host.deleteLater()
            self.app.processEvents()
            self.temporary.cleanup()
        finally:
            self.doCleanups()

    def test_release_shop_keeps_other_shop_enabled_and_does_not_send(self):
        other = self.registry.create("douyin", "Another shop")
        bid = other["session_id"]
        self.registry.bind_verified_identity(bid, {"success": True, "platform": "douyin",
            "shop_id": "other-official-shop", "user_id": "other-official-operator"})
        self.registry.set_reply_policy(bid, auto_reply_enabled=True, ai_enabled=True)
        self.host.browsers[bid] = FakeBrowser(self.registry.get(bid))
        self.host.page_states[bid] = ("ready", "")
        self.controller.set_enabled(self.sid, True)
        self.controller.set_enabled(bid, True)
        self.assertTrue(self.controller.release_session(self.sid))
        self.assertEqual(self.controller.shutdown_state(self.sid),
            {"enabled": False, "pending": False, "in_flight": False, "unverified_dispatch": False})
        self.assertTrue(self.controller.is_enabled(bid))
        self.assertFalse(self.transport.sends)
        self.engine.assert_not_awaited()

    def test_release_shop_preserves_unconfirmed_dispatch_and_blocks_deletion(self):
        self.controller.set_enabled(self.sid, True)
        # 形状随 f05fea9 改为 {reservation_id: monotonic 时间戳}（TTL 老化账）；
        # 用当前时钟播种，避免刚写入即被判过期老化。
        self.controller._unverified_dispatches[self.sid] = {
            "synthetic-submitted-reservation": self.controller.clock()}
        self.assertFalse(self.controller.release_session(self.sid))
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertTrue(self.controller.shutdown_state(self.sid)["unverified_dispatch"])
        self.assertTrue(self.controller.has_unverified_dispatch(self.sid))
        self.assertFalse(self.transport.sends)
        self.engine.assert_not_awaited()

    def spin(self, predicate, seconds=3):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(0.005)
        self.fail("Synthetic asynchronous controller did not reach expected state")

    def raw(self, message_id="old-history", *, outgoing=None):
        raw = snapshot(self.registry.get(self.sid), message_id, "synthetic customer question", outgoing=outgoing)
        raw.update(account_identity_verified=True, account_state={"login_expired": False, "network_error": False},
                   attachments_present=False, render_pending=False)
        return raw

    def baseline(self):
        self.controller.set_enabled(self.sid, True)
        self.controller.tick()
        self.transport.respond(self.sid, self.raw())
        self.assertTrue(self.controller.is_enabled(self.sid))
        self.assertFalse(self.core._states[self.sid].baseline_needed)
        self.engine.assert_not_awaited()

    def prepare(self):
        self.baseline()
        self.controller.tick()
        fresh = self.raw("new-official-inbound")
        self.transport.respond(self.sid, fresh)
        self.spin(lambda: self.sid in self.controller._prepared and self.sid in self.controller._pending)
        self.assertEqual(self.controller._pending[self.sid]["kind"], "before_send")
        return fresh

    def test_pre_send_scope_revocation_settles_same_reservation_without_sending(self):
        fresh = self.prepare()
        candidate = self.controller._prepared[self.sid].job.snapshot
        self.scope_allowed = False
        emitted = []
        self.controller.status_changed.connect(lambda _sid, kind, _text: emitted.append(kind))
        self.transport.respond(self.sid, fresh)
        self.assertEqual(self.core.status_for(candidate), "CANCELLED")
        self.assertFalse(self.core.store_guarded(candidate.platform, candidate.shop_id))
        self.assertFalse(self.transport.sends)
        self.assertFalse(self.controller.has_unverified_dispatch(self.sid))
        self.assertEqual(emitted[-1], "CANCELLED")

    def test_pre_send_scope_revocation_failed_settlement_keeps_exact_guard(self):
        fresh = self.prepare()
        candidate = self.controller._prepared[self.sid].job.snapshot
        self.scope_allowed = False
        emitted = []
        self.controller.status_changed.connect(lambda _sid, kind, _text: emitted.append(kind))
        with patch.object(self.core._ledger, "complete_owned_store", side_effect=sqlite3.OperationalError("synthetic")):
            self.transport.respond(self.sid, fresh)
        self.assertEqual(self.core.status_for(candidate), "SENT_UNVERIFIED")
        self.assertTrue(self.core.store_guarded(candidate.platform, candidate.shop_id))
        self.assertFalse(self.transport.sends)
        self.assertTrue(self.controller.has_unverified_dispatch(self.sid))
        self.assertEqual(self.core.last_outcomes[self.sid].status, "SENT_UNVERIFIED")
        self.assertEqual(emitted[-1], "SENT_UNVERIFIED")

    def test_verified_douyin_profile_is_independent_copy_without_mutating_readonly_default(self):
        original = copy.deepcopy(DEFAULT_PROFILES)
        # The current native profile is flat. Add a scoped synthetic nested
        # field to exercise deep copying without changing the real defaults.
        with patch.dict(DEFAULT_PROFILES["douyin"], {"synthetic_nested": {"values": []}}):
            first, second = production_profile(self.session), production_profile(self.session)
            self.assertFalse(first["read_only"])
            self.assertTrue(first["allow_send"])
            self.assertEqual(first["send_protocol"], "native_sdk_v1")
            self.assertIsNot(first, second)
            first["synthetic_nested"]["values"].append("PRIVATE_MUTATION")
            first["read_only"] = True
            self.assertEqual(second, production_profile(self.session))
            self.assertEqual(DEFAULT_PROFILES["douyin"]["synthetic_nested"]["values"], [])
        self.assertEqual(DEFAULT_PROFILES, original)
        self.assertTrue(DEFAULT_PROFILES["douyin"]["read_only"])

    def test_invalid_official_scope_stays_readonly_for_supported_platforms(self):
        invalid = [{"identity_verified": False}, {"identity_verified": 1}, {"identity_verified": "true"}]
        invalid += [{field: value} for field in ("session_id", "shop_id", "user_id")
                    for value in ("", " ", None, True, {})]
        for platform in ("douyin", "pinduoduo"):
            for values in invalid:
                with self.subTest(platform=platform, values=values):
                    profile = production_profile({**self.session, "platform": platform, **values})
                    self.assertTrue(profile["read_only"])
                    self.assertFalse(profile.get("allow_send") is True)
        self.assertEqual(production_profile({**self.session, "platform": "pinduoduo"})["reader"],
                         "pdd_native_delivery")
        self.assertIsNone(production_profile({**self.session, "platform": "unknown"}))

    def test_native_ui_default_exposes_capability_but_saved_auto_preference_never_arms(self):
        from ui.native_reception import NativeReceptionUI
        with patch("core.reception_reply_engine.ReceptionReplyEngine", return_value=self.engine):
            ui = NativeReceptionUI(registry=self.registry, browser_factory=ui_fixtures.FakeBrowser,
                import_legacy=False, enable_identity_probe=False)
        try:
            ui.open_session(self.sid)
            self.assertIsInstance(ui.auto_controller, ProductionNativeAutoReplyController)
            self.assertEqual(ui.auto_controller.confirmation_timeout, 12.0)
            self.assertEqual(ui.auto_controller.pdd_confirmation_timeout, 45.0)
            self.assertEqual(ui.auto_controller.capability(self.sid)["mode"], "send")
            self.assertFalse(ui.auto_controller.is_enabled(self.sid))
            self.assertFalse(ui.auto_controller._armed)
            self.assertTrue(self.registry.get(self.sid)["auto_reply_enabled"])
            self.engine.assert_not_awaited()
            self.assertEqual(self.transport.calls, [])
            # open_session may touch MRU; it must not change the saved switches.
            self.assertTrue(self.registry.get(self.sid)["ai_enabled"])
        finally:
            self.assertTrue(ui.dispose())
            ui.deleteLater()
            self.app.processEvents()

        custom = Mock(side_effect=lambda host: NativeAutoReplyController(host, core=self.core,
            transport=FakeTransport(), autostart=False))
        other = NativeReceptionUI(registry=self.registry, browser_factory=ui_fixtures.FakeBrowser,
            import_legacy=False, enable_identity_probe=False, auto_controller_factory=custom)
        try:
            custom.assert_called_once_with(other)
            self.assertIs(type(other.auto_controller), NativeAutoReplyController)
            self.assertIsNone(other.auto_controller.profile_provider)
            self.assertFalse(other.auto_controller._armed)
        finally:
            self.assertTrue(other.dispose())
            other.deleteLater()
            self.app.processEvents()

    def test_readonly_observer_cannot_silently_upgrade_after_verified_binding(self):
        unbound = {**self.session, "identity_verified": False, "shop_id": "", "user_id": "", "verified_at": 0}
        with patch.object(self.registry, "get", return_value=unbound):
            self.assertEqual(self.controller.capability(self.sid)["mode"], "read_only")
            self.controller.set_enabled(self.sid, True)
            self.controller.tick()
            raw = self.raw()
            raw.update(diagnostics=["READ_ONLY_NATIVE_ADAPTER"], read_only=True)
            self.transport.respond(self.sid, raw)
            self.assertTrue(self.controller.is_enabled(self.sid))
        calls = len(self.transport.calls)
        self.controller.tick()  # The saved account is now verified, with send capability.
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(len(self.transport.calls), calls)
        self.assertFalse(self.transport.sends)
        self.engine.assert_not_awaited()
        self.baseline()  # Only a new explicit enable may adopt the new capability.
        self.assertFalse(self.transport.sends)

    def test_sdk_last_authorization_rejects_revoked_flag_even_when_official_ids_unchanged(self):
        fresh = self.prepare()
        checked, fake, registry, session, controller = [], self.transport, self.registry, self.session, self.controller

        class RevokeAtLastBoundary(OwnedPageTransport):
            def send(self, page, current_session, profile, expected, text, callback, *,
                     authorized=None, dispatch_nonce=None):
                with patch.object(registry, "get", return_value={**session, "identity_verified": False}):
                    allowed = authorized()
                checked.append(allowed)
                if allowed:
                    fake.send(page, current_session, profile, expected, text, callback)
                else:
                    callback({"status": "BLOCKED", "submitted": False, "diagnostics": ["authorization_revoked"]})

        self.controller.transport = RevokeAtLastBoundary()
        fake.respond(self.sid, fresh)
        self.assertEqual(checked, [False])
        self.assertFalse(controller.is_enabled(self.sid))
        self.assertFalse(fake.sends)
        self.engine.assert_awaited_once()
        self.assertTrue(controller.has_unverified_dispatch(self.sid))  # Crossed the transport queue boundary.

    def test_parent_ai_and_scope_guards_still_apply_to_the_same_sdk_pending_token(self):
        self.controller.set_enabled(self.sid, True)
        self.assertTrue(self.controller._request(self.sid, "observe"))
        pending = self.controller._pending[self.sid]
        pending.update(kind="send", payload={"reservation": object()})
        initial = self.registry.get(self.sid)
        token = pending["token"]
        self.assertTrue(self.controller._send_authorized(self.sid, pending, initial, token))
        self.registry.set_reply_policy(self.sid, ai_enabled=False)
        self.assertFalse(self.controller._send_authorized(self.sid, pending, initial, token))
        self.registry.set_reply_policy(self.sid, ai_enabled=True)
        self.scope_allowed = False
        self.assertFalse(self.controller._send_authorized(self.sid, pending, initial, token))
        self.scope_allowed = True
        self.assertTrue(self.controller._send_authorized(self.sid, pending, initial, token))
        self.registry.set_reply_policy(self.sid, auto_reply_enabled=False)
        self.assertFalse(self.controller._send_authorized(self.sid, pending, initial, token))
        self.assertFalse(self.transport.sends)
        self.engine.assert_not_awaited()

    def test_unchanged_profile_completes_normal_baseline_prepare_and_official_confirmation(self):
        fresh = self.prepare()
        self.transport.respond(self.sid, fresh)
        self.assertEqual(len(self.transport.sends), 1)
        self.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        latest = self.core._latest[self.sid]
        self.assertTrue(self.controller.is_enabled(self.sid))
        self.controller.tick()
        self.transport.respond(self.sid, self.raw("new-official-inbound", outgoing="synthetic safe candidate"))
        self.assertEqual(self.core.status_for(latest), "SENT")
        self.assertTrue(self.controller.is_enabled(self.sid))
        self.assertEqual(len(self.transport.sends), 1)
        self.engine.assert_awaited_once()

    def test_committed_unknown_stays_unknown_after_scope_revocation_and_late_callback_without_retry(self):
        fresh = self.prepare()
        self.transport.respond(self.sid, fresh)
        latest = self.core._latest[self.sid]
        self.assertEqual(len(self.transport.sends), 1)  # Accepted by fake transport; callback still queued.
        with patch.object(self.registry, "get", return_value={**self.session, "identity_verified": False}):
            self.controller.tick()
            self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(self.core.status_for(latest), "SENT_UNVERIFIED")
        self.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.now += 20
        self.controller.tick()
        self.controller.tick()
        self.assertEqual(self.core.status_for(latest), "SENT_UNVERIFIED")
        self.assertTrue(self.controller.has_unverified_dispatch(self.sid))
        self.assertEqual(len(self.transport.sends), 1)
        self.engine.assert_awaited_once()

    def test_explicit_test_profiles_or_provider_preserve_parent_injection_semantics(self):
        readonly = copy.deepcopy(DEFAULT_PROFILES["douyin"])
        cases = ({"profile_provider": lambda session: copy.deepcopy(readonly)},
                 {"profiles": {"douyin": readonly}}, {"profiles": None, "profile_provider": None})
        for options in cases:
            with self.subTest(options=tuple(options)):
                controller = ProductionNativeAutoReplyController(self.host, core=self.core, transport=self.transport,
                    clock=lambda: self.now, autostart=False, confirmation_timeout=3.0, **options)
                try:
                    self.assertEqual(controller.capability(self.sid)["mode"], "read_only")
                    self.assertEqual(controller.confirmation_timeout, 3.0)
                    self.assertFalse(controller._armed)
                    if options.get("profile_provider") is not None or options.get("profiles") is not None:
                        controller.set_enabled(self.sid, True)
                        self.assertTrue(controller.is_enabled(self.sid))
                        readonly["revision"] += "-changed-after-arm"
                        controller.tick()
                        self.assertFalse(controller.is_enabled(self.sid))
                        self.assertEqual(self.transport.calls, [])
                finally:
                    controller.dispose()

    def test_readonly_arm_never_passes_a_transient_send_profile_to_actual_transport(self):
        readonly = copy.deepcopy(DEFAULT_PROFILES["douyin"])
        transient_send = production_profile(self.session)

        def provider(session):
            # Return B specifically to the parent's actual request lookup, A
            # to all guard reads. This does not depend on the number/order of
            # scope rechecks, and never replaces _scope_valid with a mock.
            caller = inspect.currentframe().f_back.f_back.f_code
            return copy.deepcopy(transient_send if caller is NativeAutoReplyController._request.__code__ else readonly)

        self.controller.profile_provider = provider
        recording = ProfileRecordingTransport()
        self.controller.transport = recording
        self.assertEqual(self.controller.capability(self.sid)["mode"], "read_only")
        self.controller.set_enabled(self.sid, True)
        self.controller.tick()
        self.assertEqual(len(recording.received_profiles), 1)
        self.assertTrue(recording.received_profiles[0]["read_only"])
        self.assertFalse(recording.received_profiles[0].get("allow_send") is True)
        raw = self.raw()
        raw.update(read_only=True, diagnostics=["READ_ONLY_NATIVE_ADAPTER"])
        recording.respond(self.sid, raw)
        self.assertTrue(self.controller.is_enabled(self.sid))
        self.engine.assert_not_awaited()
        self.assertFalse(recording.sends)

    def test_sdk_transport_uses_arm_profile_and_fresh_profile_change_pauses_before_new_request(self):
        approved = production_profile(self.session)
        alternate = copy.deepcopy(approved)
        alternate["send_protocol"] = "two_phase_react"
        stable_change = False

        def provider(session):
            caller = inspect.currentframe().f_back.f_back.f_code
            return copy.deepcopy(alternate if stable_change or caller is NativeAutoReplyController._request.__code__ else approved)

        self.controller.profile_provider = provider
        recording = ProfileRecordingTransport()
        self.controller.transport = recording
        self.controller.set_enabled(self.sid, True)
        self.controller.tick()
        self.assertEqual(len(recording.received_profiles), 1)
        self.assertEqual(recording.received_profiles[0]["send_protocol"], "native_sdk_v1")
        self.assertFalse(recording.received_profiles[0]["read_only"])
        recording.respond(self.sid, self.raw())
        self.assertFalse(self.core._states[self.sid].baseline_needed)
        self.assertTrue(self.controller.is_enabled(self.sid))
        stable_change = True
        self.controller.tick()
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(len(recording.received_profiles), 1)
        self.assertFalse(recording.sends)
        self.engine.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
