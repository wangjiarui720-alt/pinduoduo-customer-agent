"""Actual bootstrap over fake owned pages/sockets; no QApplication or profile."""
import copy
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, PropertyMock, patch

from tests.test_reception_cdp_controller import (SID, WORKSPACE, OK, FakeHost, FakeConfig, FakeFactory, FakePage, wire)
from ui import reception_cdp_bootstrap as bootstrap
from ui import reception_cdp_ingress as parent


class PreloadedOwnedCdpTests(unittest.TestCase):
    def setUp(self):
        self.fixtures, self.scheduled = [], []
        self.patches = [patch.object(parent, "account_check_script", return_value="/* account-only synthetic */"),
            patch.object(bootstrap.QTimer, "singleShot", side_effect=lambda _, callback: self.scheduled.append(callback))]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.f = self.fixture()

    def fixture(self):
        host, config, factory = FakeHost(), FakeConfig(), FakeFactory()
        host.page.address = "about:blank"
        host.page_states[SID] = ("loading", "")
        host.browser.current_route_kind = "other"
        f = SimpleNamespace(host=host, config=config, factory=factory, now=100.0,
                            statuses=[], observations=[], navigate=Mock())
        f.observer = bootstrap.PreloadedOwnedPageCdpObserver(host, SID, config,
            start_navigation=f.navigate, socket_factory=factory, clock=lambda: f.now, timeout=5)
        f.observer.status_changed.connect(lambda metadata: f.statuses.append(copy.deepcopy(metadata)))
        f.observer.observation.connect(f.observations.append)
        self.fixtures.append(f)
        return f

    def tearDown(self):
        for f in self.fixtures:
            f.observer.dispose()
            self.assertEqual(f.host.sender.mock_calls, [])
            self.assertEqual(f.host.engine.mock_calls, [])
            self.assertEqual(f.host.auto_controller.mock_calls, [])
            text = json.dumps(f.statuses + [f.observer.metadata()])
            self.assertNotIn("PRIVATE_", text)
            self.assertNotIn("ws://", text)
            self.assertTrue(all(item["can_schedule"] is False for item in f.statuses))

    def open_blank(self, f=None, *, acknowledge=True):
        f = f or self.f
        f.observer.tick()
        self.assertEqual(len(f.factory.sockets), 1)
        socket = f.factory.sockets[0]
        socket.connected.emit()
        self.assertEqual(socket.sent[-1]["method"], "Network.enable")
        if acknowledge:
            self.ack(socket)
        return socket

    @staticmethod
    def ack(socket):
        socket.textMessageReceived.emit(json.dumps({"id": socket.sent[-1]["id"], "result": {}}))

    def loading(self, f=None):
        f = f or self.f
        f.host.page.address = WORKSPACE
        f.host.browser.current_route_kind = "chat_url"
        f.host.page_states[SID] = ("loading", "")
        f.host._identity_epochs[SID] += 1
        f.host.browser.view.loadStarted.emit()

    def ready(self, socket, f=None, *, bind=True):
        f = f or self.f
        self.loading(f)
        self.ack(socket)
        f.host.page_states[SID] = ("ready", "")
        if bind:
            f.observer.tick()
            self.assertTrue(f.host.page.requests)
            f.host.page.requests[-1][1](OK)
        return f.observer._context

    def loading_account_request(self, f=None):
        f = f or self.f
        socket = self.open_blank(f)
        self.loading(f)
        self.ack(socket)
        f.observer.tick()
        return socket, f.host.page.requests[-1][1]

    def test_network_ack_precedes_single_deferred_navigation_and_blank_frames_never_emit(self):
        socket = self.open_blank(acknowledge=False)
        self.f.navigate.assert_not_called()
        self.assertEqual(self.scheduled, [])
        self.assertEqual(self.f.host.page.requests, [])
        socket.textMessageReceived.emit(wire())
        self.assertEqual(self.f.observations, [])
        self.assertEqual(self.f.host.page.requests, [])
        self.ack(socket)
        self.assertEqual(len(self.scheduled), 1)
        self.f.navigate.assert_not_called()
        self.scheduled.pop()()
        self.f.navigate.assert_called_once()
        self.ack(socket)
        self.assertEqual(self.scheduled, [])

    def test_scope_proof_keeps_two_fresh_records_and_existing_local_guards(self):
        socket = self.open_blank()
        self.ready(socket)
        observer = self.f.observer
        with patch.object(self.f.host.registry, "get", wraps=self.f.host.registry.get) as records, \
                patch.object(observer, "_scope_owned", wraps=observer._scope_owned) as owned, \
                patch.object(observer, "_scope_local_current", wraps=observer._scope_local_current) as local, \
                patch.object(observer, "clock", wraps=observer.clock) as clock:
            scope, lease, sequence = observer.current_transport_scope()
        self.assertEqual(records.call_count, 2)
        self.assertEqual(owned.call_count, 2)
        self.assertEqual(local.call_count, 3)
        clock.assert_not_called()
        self.assertIs(lease, observer._context["lease"])
        self.assertEqual(scope.shop_id, "PRIVATE_SHOP")
        self.assertEqual(sequence, 0)

    def test_scope_failure_codes_project_existing_failures_without_private_exceptions(self):
        observer = self.f.observer
        with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_context_missing$"):
            observer.current_transport_scope()
        socket = self.open_blank()
        self.ready(socket)
        with patch.object(self.f.host.registry, "get", return_value=None):
            with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_owner_record_unverified$"):
                observer.current_transport_scope()
        with patch.object(self.f.host.browser.profile, "persistentStoragePath", return_value="C:/PRIVATE_OTHER_PROFILE"):
            with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_profile_path_unverified$"):
                observer.current_transport_scope()
        core = observer._context["core"]
        with patch.object(core, "metadata", return_value={"network_enabled": False}):
            with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_network_not_ack$"):
                observer.current_transport_scope()
        observer._account_bound = False
        with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_local_state_changed$"):
            observer.current_transport_scope()
        observer._account_bound = True
        with patch.object(type(core), "delivery_watermark", new_callable=PropertyMock, return_value=(object(), 0)):
            with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_watermark_unverified$"):
                observer.current_transport_scope()
        for error in (ValueError("PRIVATE_UNKNOWN_CODE"), RuntimeError("PRIVATE_EXCEPTION")):
            with patch.object(observer, "_scope_owned", side_effect=error):
                with self.assertRaisesRegex(ValueError, "^owned_cdp_business_stream_unverified$"):
                    observer.current_transport_scope()

    def test_scope_snapshot_change_keeps_fixed_code_and_never_returns_lease(self):
        socket = self.open_blank()
        self.ready(socket)
        observer = self.f.observer
        original = observer._scope_owned
        calls = []
        def changed(*args):
            result = original(*args)
            calls.append(result)
            return result if len(calls) == 1 else (result[0], result[1] + "_changed", result[2])
        with patch.object(observer, "_scope_owned", side_effect=changed):
            with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_snapshot_changed$"):
                observer.current_transport_scope()
        self.assertEqual(len(calls), 2)

    def test_load_rotates_doc_lease_clears_batches_and_keeps_the_exact_socket(self):
        socket = self.open_blank()
        context = self.f.observer._context
        old = context["lease"]
        self.ready(socket)
        self.assertIs(self.f.observer._context, context)
        self.assertNotEqual(context["lease"].document_epoch, old.document_epoch)
        self.assertGreater(context["lease"].generation, old.generation)
        self.assertEqual(len(self.f.factory.sockets), 1)
        self.assertEqual(socket.closed, 0)
        socket.textMessageReceived.emit(wire("PRIVATE_OLD_DOCUMENT"))
        old_callback = self.f.host.page.requests[-1][1]
        self.assertIsNotNone(self.f.observer._pending)
        self.loading()
        self.assertIsNone(self.f.observer._pending)
        self.assertEqual(context["core"].metadata()["queued_frames"], 0)
        old_callback(OK)
        socket.textMessageReceived.emit(wire("PRIVATE_LOADING"))
        self.assertEqual(self.f.observations, [])
        self.assertEqual(socket.closed, 0)

    def test_first_unverified_account_waits_but_verified_mismatch_or_later_loss_retires(self):
        socket = self.open_blank()
        self.ready(socket, bind=False)
        self.f.observer.tick()
        self.f.host.page.requests[-1][1]({"account_identity_verified": False, "binding_matches": False})
        self.assertEqual(self.f.observer.metadata()["reason"], "WAITING_FOR_ACCOUNT")
        self.assertIsNotNone(self.f.observer._context)
        self.assertEqual(socket.closed, 0)
        self.f.observer.tick()
        self.f.host.page.requests[-1][1](OK)
        self.assertTrue(self.f.observer._account_bound)
        socket.textMessageReceived.emit(wire())
        self.f.host.page.requests[-1][1]({"account_identity_verified": False, "binding_matches": False})
        self.assertIsNone(self.f.observer._context)
        self.assertEqual(self.f.observations, [])
        other = self.fixture()
        other_socket = self.open_blank(other)
        self.ready(other_socket, other, bind=False)
        other.observer.tick()
        other.host.page.requests[-1][1]({"account_identity_verified": True, "binding_matches": False})
        self.assertIsNone(other.observer._context)
        self.assertEqual(other_socket.closed, 1)

    def test_first_ready_frame_before_periodic_account_tick_uses_fresh_workspace_stamp(self):
        socket = self.open_blank()
        self.ready(socket, bind=False)
        socket.textMessageReceived.emit(wire())
        self.f.host.page.requests[-1][1](OK)
        self.assertEqual(len(self.f.observations), 1)
        self.assertIsNotNone(self.f.observer._context)
        self.assertEqual(socket.closed, 0)
        # A loadStarted signal need not be treated as proof that page.url()
        # has already changed to the destination. Both supported orders must
        # stamp the first ready batch from the actual fresh workspace.
        f = self.fixture()
        socket = self.open_blank(f)
        f.host._identity_epochs[SID] += 1
        f.host.browser.view.loadStarted.emit()  # Still about:blank here.
        self.ack(socket)
        f.host.page.address = WORKSPACE
        f.host.browser.current_route_kind = "chat_url"
        f.host.page_states[SID] = ("ready", "")
        socket.textMessageReceived.emit(wire())
        f.host.page.requests[-1][1](OK)
        self.assertEqual(len(f.observations), 1)
        self.assertIsNotNone(f.observer._context)

    def test_identity_epoch_change_during_check_and_reentrant_emit_stop_remaining_batch(self):
        socket = self.open_blank()
        self.ready(socket)
        socket.textMessageReceived.emit(wire())
        callback = self.f.host.page.requests[-1][1]
        self.f.host._identity_epochs[SID] += 1
        callback(OK)
        self.assertIsNone(self.f.observer._context)
        self.assertEqual(self.f.observations, [])
        f = self.fixture()
        socket = self.open_blank(f)
        self.ready(socket, f)
        f.observer.tick()
        prior = f.host.page.requests[-1][1]
        socket.textMessageReceived.emit(wire("PRIVATE_FIRST"))
        socket.textMessageReceived.emit(wire("PRIVATE_SECOND"))
        prior(OK)
        f.observer.observation.connect(lambda _: f.host._identity_epochs.update({SID: 999}))
        f.host.page.requests[-1][1](OK)
        self.assertEqual(len(f.observations), 1)
        self.assertIsNone(f.observer._context)

    def test_reentrant_page_not_ready_cannot_emit_the_rest_of_an_account_checked_batch(self):
        socket = self.open_blank()
        self.ready(socket)
        self.f.observer.tick()
        prior = self.f.host.page.requests[-1][1]
        socket.textMessageReceived.emit(wire("PRIVATE_FIRST"))
        socket.textMessageReceived.emit(wire("PRIVATE_SECOND"))
        prior(OK)
        self.f.observer.observation.connect(lambda _: self.f.host.page_states.update({SID: ("loading", "")}))
        self.f.host.page.requests[-1][1](OK)
        self.assertEqual(len(self.f.observations), 1)

    def test_navigation_failure_or_target_replacement_cannot_navigate_another_page(self):
        socket = self.open_blank()
        self.f.navigate.side_effect = RuntimeError("PRIVATE_NAVIGATION_ERROR")
        self.scheduled.pop(0)()
        self.assertIsNone(self.f.observer._context)
        self.assertEqual(self.f.observer.metadata()["reason"], "INITIAL_NAVIGATION_FAILED")
        self.assertEqual(socket.closed, 1)
        f = self.fixture()
        socket = self.open_blank(f)
        f.host.page.target_id = "PRIVATE_DIFFERENT_TARGET"
        self.scheduled.pop()()
        f.navigate.assert_not_called()
        f.observer.tick()
        self.assertIsNone(f.observer._context)
        self.assertEqual(socket.closed, 1)

    def test_invalid_binding_other_route_page_replacement_and_dispose_reject_old_callbacks(self):
        for change in (lambda f: f.host.registry.session.update(identity_verified=False),
                       lambda f: setattr(f.host.page, "address", "https://example.invalid/"),
                       lambda f: setattr(f.host.browser.view, "current_page", FakePage(f.host.browser.profile)),
                       lambda f: f.observer.dispose()):
            f = self.fixture()
            socket = self.open_blank(f)
            change(f)
            self.scheduled.pop()()
            f.navigate.assert_not_called()
            f.observer.tick()
            socket.connected.emit()
            self.ack(socket)
            socket.textMessageReceived.emit(wire())
            self.assertEqual(f.observations, [])
            self.assertIsNone(f.observer._context)

    def test_loading_without_document_proof_discards_frames_and_doc_false_cannot_bind(self):
        socket, callback = self.loading_account_request()
        socket.textMessageReceived.emit(wire("PRIVATE_UNPROVEN_LOADING"))
        self.assertEqual(self.f.observations, [])
        callback({**OK, "document_ready": False})
        self.assertIsNone(self.f.observer._renderer_stamp)
        self.assertFalse(self.f.observer._account_bound)
        self.assertEqual(self.f.observer.metadata()["reason"], "WAITING_FOR_DOCUMENT_AND_ACCOUNT")
        socket.textMessageReceived.emit(wire("PRIVATE_STILL_LOADING"))
        self.assertEqual(self.f.observations, [])

    def test_loading_proof_requires_three_exact_true_values_without_coercion(self):
        for key in ("account_identity_verified", "binding_matches", "document_ready"):
            for value in (False, 1, "true", None):
                with self.subTest(key=key, value=value):
                    f = self.fixture()
                    socket, callback = self.loading_account_request(f)
                    callback({**OK, "document_ready": True, key: value})
                    self.assertIsNone(f.observer._renderer_stamp)
                    self.assertFalse(f.observer._account_bound)
                    socket.textMessageReceived.emit(wire())
                    self.assertEqual(f.observations, [])
                    self.assertFalse(f.observer.metadata()["can_schedule"])

    def test_loading_verified_document_enables_only_fresh_account_checked_observations(self):
        socket, callback = self.loading_account_request()
        callback({**OK, "document_ready": True})
        self.assertIsNotNone(self.f.observer._renderer_stamp)
        self.assertTrue(self.f.observer._account_bound)
        self.assertTrue(self.f.observer.metadata()["renderer_ready_proven"])
        socket.textMessageReceived.emit(wire("PRIVATE_AFTER_RENDERER_PROOF"))
        self.assertEqual(self.f.observations, [])
        self.f.host.page.requests[-1][1]({**OK, "document_ready": True})
        self.assertEqual(len(self.f.observations), 1)
        self.assertFalse(self.f.observations[0].can_schedule)
        self.assertFalse(self.f.observations[0].association_verified)
        self.assertIsNone(self.f.observations[0].history)

    def test_loading_expired_callback_cannot_create_renderer_proof_or_revive_it_later(self):
        socket, callback = self.loading_account_request()
        self.f.now += 5
        callback({**OK, "document_ready": True})
        self.assertIsNone(self.f.observer._renderer_stamp)
        self.assertFalse(self.f.observer._account_bound)
        self.assertIsNone(self.f.observer._context)
        self.assertEqual(self.f.observer.metadata()["reason"], "ACCOUNT_CHECK_TIMEOUT")
        callback({**OK, "document_ready": True})
        socket.textMessageReceived.emit(wire())
        self.assertIsNone(self.f.observer._renderer_stamp)
        self.assertEqual(self.f.observations, [])

    def test_loading_load_and_retire_clear_proof_and_old_account_callback_cannot_restore_it(self):
        socket, callback = self.loading_account_request()
        callback({**OK, "document_ready": True})
        socket.textMessageReceived.emit(wire())
        old_callback = self.f.host.page.requests[-1][1]
        self.loading()
        self.assertIsNone(self.f.observer._renderer_stamp)
        self.assertFalse(self.f.observer._account_bound)
        old_callback({**OK, "document_ready": True})
        self.assertIsNone(self.f.observer._renderer_stamp)
        self.assertEqual(self.f.observations, [])
        self.ack(socket)
        self.f.observer.tick()
        self.f.host.page.requests[-1][1]({**OK, "document_ready": True})
        self.assertIsNotNone(self.f.observer._renderer_stamp)
        self.f.observer.dispose()
        self.assertIsNone(self.f.observer._renderer_stamp)
        self.assertFalse(self.f.observer.metadata()["renderer_ready_proven"])

    def test_loading_host_epoch_change_without_load_signal_invalidates_proof_before_any_new_frame(self):
        socket, callback = self.loading_account_request()
        callback({**OK, "document_ready": True})
        socket.textMessageReceived.emit(wire("PRIVATE_BEFORE_EPOCH_CHANGE"))
        old_callback = self.f.host.page.requests[-1][1]
        self.f.host._identity_epochs[SID] += 1
        socket.textMessageReceived.emit(wire("PRIVATE_AFTER_EPOCH_CHANGE"))
        self.assertIsNone(self.f.observer._renderer_stamp)
        self.assertIsNone(self.f.observer._context)
        old_callback({**OK, "document_ready": True})
        self.assertIsNone(self.f.observer._renderer_stamp)
        self.assertEqual(self.f.observations, [])

    def test_loading_old_renderer_proof_cannot_replace_new_frames_document_ready_check(self):
        socket, callback = self.loading_account_request()
        callback({**OK, "document_ready": True})
        socket.textMessageReceived.emit(wire("PRIVATE_NEW_FRAME"))
        self.f.host.page.requests[-1][1]({**OK, "document_ready": False})
        self.assertEqual(self.f.observations, [])
        self.assertFalse(self.f.observer._business_ready())

    def test_loading_first_verified_binding_mismatch_retires_without_renderer_proof(self):
        socket, callback = self.loading_account_request()
        callback({"account_identity_verified": True, "binding_matches": False, "document_ready": True})
        self.assertIsNone(self.f.observer._renderer_stamp)
        self.assertIsNone(self.f.observer._context)
        self.assertEqual(socket.closed, 1)
        self.assertEqual(self.f.observations, [])


if __name__ == "__main__":
    unittest.main()
