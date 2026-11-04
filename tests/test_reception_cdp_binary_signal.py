"""Real Qt observer, fake owned page/socket; no profile, model or sender."""
import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from tests.test_reception_cdp_controller import SID, OK, FakeHost, FakeConfig, FakeFactory, FakePage
from ui import reception_cdp_ingress as cdp
from ui import reception_cdp_bootstrap as bootstrap


def binary(data=b"PRIVATE_BINARY_BODY"):
    return json.dumps({"method": "Network.webSocketFrameReceived", "params": {"response": {
        "opcode": 2, "payloadData": base64.b64encode(data).decode("ascii")}}})


class OwnedCdpPrivateBinarySignalTests(unittest.TestCase):
    def setUp(self):
        self.fixtures = []
        self.script_patch = patch.object(cdp, "account_check_script", return_value="/* fixed account-only fixture */")
        self.script_patch.start()
        self.addCleanup(self.script_patch.stop)

    def fixture(self, retain=True, **changes):
        f = SimpleNamespace(host=FakeHost(), config=FakeConfig(), factory=FakeFactory(), now=100.,
                            frames=[], parsed=[], observations=[], statuses=[])
        cls = changes.pop("observer_class", cdp.OwnedPageCdpObserver)
        f.observer = cls(f.host, SID, f.config, socket_factory=f.factory, clock=lambda: f.now,
                         retain_binary_payload=retain, **changes)
        f.observer.private_binary_frame.connect(lambda frame, scope: f.frames.append((frame, scope)))
        f.observer.parsed_frame.connect(lambda *values: f.parsed.append(values))
        f.observer.observation.connect(f.observations.append)
        f.observer.status_changed.connect(f.statuses.append)
        self.fixtures.append(f)
        return f

    def open(self, f):
        f.observer.tick()
        f.host.page.requests[-1][1](OK)
        socket = f.factory.sockets[-1]
        socket.connected.emit()
        socket.textMessageReceived.emit(json.dumps({"id": socket.sent[-1]["id"], "result": {}}))
        self.assertTrue(f.observer.metadata()["protocol"]["network_enabled"])
        return socket

    def tearDown(self):
        for f in self.fixtures:
            f.observer.dispose()
            self.assertEqual(f.host.sender.mock_calls, [])
            self.assertEqual(f.host.engine.mock_calls, [])
            self.assertEqual(f.host.auto_controller.mock_calls, [])
            safe = json.dumps(f.statuses + [f.observer.metadata()])
            self.assertNotIn("PRIVATE", safe)
            self.assertNotIn("binary_payload", safe)
            self.assertTrue(all(row["can_schedule"] is False for row in f.statuses))

    def test_original_private_frame_follows_fresh_account_and_keeps_transport_scope(self):
        f = self.fixture(); socket = self.open(f)
        f.now = 101.25
        socket.textMessageReceived.emit(binary())
        frame = f.observer._pending[4][0]
        lease = f.observer._context["lease"]
        self.assertEqual(f.frames, [])
        self.assertEqual(f.observer.transport_watermark(), (lease, 1))
        f.now = 102
        f.host.page.requests[-1][1](OK)
        actual, scope = f.frames[0]
        self.assertIs(actual, frame)
        self.assertEqual((actual.binary_payload, actual.received_monotonic, actual.sequence), (b"PRIVATE_BINARY_BODY", 101.25, 1))
        self.assertIs(actual.lease, lease)
        self.assertEqual((scope.session_id, scope.document_epoch, scope.connection_epoch),
                         (SID, lease.document_epoch, lease.connection_epoch))
        self.assertEqual((scope.shop_id, scope.operator_id), ("PRIVATE_SHOP", "PRIVATE_OPERATOR"))
        self.assertEqual(f.parsed + f.observations, [])

    def test_default_observer_has_no_private_binary_signal(self):
        f = self.fixture(False); socket = self.open(f)
        socket.textMessageReceived.emit(binary())
        self.assertEqual(f.observer._pending[4][0].binary_payload, b"")
        f.host.page.requests[-1][1](OK)
        self.assertEqual(f.frames + f.parsed + f.observations, [])

    def test_during_check_new_frame_requires_its_own_detached_fresh_check(self):
        f = self.fixture(); socket = self.open(f)
        socket.textMessageReceived.emit(binary(b"PRIVATE_FIRST"))
        first = f.host.page.requests[-1][1]
        f.now += .2
        socket.textMessageReceived.emit(binary(b"PRIVATE_SECOND"))
        self.assertEqual(f.observer._context["core"].metadata()["queued_frames"], 1)
        first(OK)
        self.assertEqual([frame.binary_payload for frame, _ in f.frames], [b"PRIVATE_FIRST"])
        second = f.host.page.requests[-1][1]
        self.assertIsNot(first, second)
        second(OK)
        self.assertEqual([frame.sequence for frame, _ in f.frames], [1, 2])

    def test_failed_account_timeout_and_late_callback_never_emit(self):
        for failure in ("unverified", "binding", "timeout"):
            with self.subTest(failure=failure):
                f = self.fixture(); socket = self.open(f)
                socket.textMessageReceived.emit(binary())
                callback = f.host.page.requests[-1][1]
                if failure == "timeout":
                    f.now += 5
                    callback(OK)
                else:
                    callback({**OK, "account_identity_verified" if failure == "unverified" else "binding_matches": False})
                callback(OK)
                self.assertEqual(f.frames, [])
                self.assertIsNone(f.observer._context)

    def test_page_profile_binding_epoch_and_load_changes_revoke_pending_batch(self):
        for change in ("page", "profile", "binding", "epoch", "load"):
            with self.subTest(change=change):
                f = self.fixture(); socket = self.open(f)
                socket.textMessageReceived.emit(binary())
                callback = f.host.page.requests[-1][1]
                if change == "page": f.host.browser.view.current_page = FakePage(f.host.browser.profile)
                elif change == "profile": f.host.browser.profile = object()
                elif change == "binding": f.host.registry.session["identity_verified"] = False
                elif change == "epoch": f.host._identity_epochs[SID] += 1
                else: f.host.browser.view.loadStarted.emit()
                callback(OK)
                self.assertEqual(f.frames, [])
                self.assertIsNone(f.observer._context)

    def queued_batch(self):
        f = self.fixture(); socket = self.open(f)
        f.observer.tick()  # Empty account request; subsequent frames need a later check.
        empty_callback = f.host.page.requests[-1][1]
        socket.textMessageReceived.emit(binary(b"PRIVATE_FIRST"))
        socket.textMessageReceived.emit(binary(b"PRIVATE_SECOND"))
        empty_callback(OK)
        return f, socket, f.host.page.requests[-1][1]

    def test_synchronous_listener_revoke_blocks_later_frame_in_same_batch(self):
        f, socket, callback = self.queued_batch()
        f.observer.private_binary_frame.connect(lambda *_: setattr(f.host, "_disposed", True))
        callback(OK)
        self.assertEqual(len(f.frames), 1)
        self.assertIsNone(f.observer._context)
        self.assertGreaterEqual(socket.closed, 1)

    def test_scope_io_crossing_account_deadline_cannot_emit(self):
        f = self.fixture(); socket = self.open(f)
        socket.textMessageReceived.emit(binary())
        original = f.observer._owned
        def slow_owned():
            f.now += 6
            return original()
        f.observer._owned = slow_owned
        f.host.page.requests[-1][1](OK)
        self.assertEqual(f.frames, [])
        self.assertIsNone(f.observer._context)

    def test_synchronous_listener_time_crossing_deadline_blocks_later_frame(self):
        f, socket, callback = self.queued_batch()
        f.observer.private_binary_frame.connect(lambda *_: setattr(f, "now", f.now + 6))
        callback(OK)
        self.assertEqual(len(f.frames), 1)
        self.assertIsNone(f.observer._context)
        self.assertEqual(f.observer.metadata()["reason"], "ACCOUNT_CHECK_TIMEOUT")

    def test_changed_actual_core_lease_cannot_emit_old_detached_frame(self):
        f = self.fixture(); socket = self.open(f)
        socket.textMessageReceived.emit(binary())
        old = f.observer._pending[4][0]
        f.observer._context["core"].connect()
        f.host.page.requests[-1][1](OK)
        self.assertEqual(f.frames, [])
        self.assertEqual(old.binary_payload, b"PRIVATE_BINARY_BODY")
        self.assertIsNone(f.observer._context)

    def test_saturation_retires_opt_in_and_revokes_pending_callback(self):
        f = self.fixture(); socket = self.open(f)
        core = f.observer._context["core"]
        core.max_queue, core.max_queue_bytes = 1, 4
        socket.textMessageReceived.emit(binary(b"aaaa"))
        callback = f.host.page.requests[-1][1]
        socket.textMessageReceived.emit(binary(b"bbbb"))
        socket.textMessageReceived.emit(binary(b"cccc"))
        callback(OK)
        self.assertEqual(f.frames, [])
        self.assertIsNone(f.observer._context)
        self.assertEqual(core.metadata()["queued_payload_bytes"], 0)
        self.assertGreaterEqual(socket.closed, 1)

    def test_flag_is_strict_and_preloaded_options_reach_real_core(self):
        for value in (None, 0, 1, "true"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "^owned_cdp_binary_retention_must_be_bool$"):
                cdp.OwnedPageCdpObserver(FakeHost(), SID, FakeConfig(), retain_binary_payload=value)
        with patch.object(bootstrap.QTimer, "singleShot", side_effect=lambda *_: None):
            f = self.fixture(observer_class=bootstrap.PreloadedOwnedPageCdpObserver, start_navigation=Mock())
            f.observer._open(f.observer._owned())
            socket = f.factory.sockets[-1]
            socket.connected.emit()
            socket.textMessageReceived.emit(json.dumps({"id": socket.sent[-1]["id"], "result": {}}))
            context = f.observer._context
            lease = context["lease"]
            context["core"].receive(json.loads(binary()), generation=lease.generation, connection_epoch=lease.connection_epoch)
            self.assertEqual(context["core"].drain()[0].binary_payload, b"PRIVATE_BINARY_BODY")

    def postlogin_bound(self):
        f = self.fixture(observer_class=bootstrap.PreloadedOwnedPageCdpObserver,
                         start_navigation=Mock(), normal_login_transport=True)
        f.observer.tick()
        socket = f.factory.sockets[-1]
        socket.connected.emit()
        socket.textMessageReceived.emit(json.dumps({"id": socket.sent[-1]["id"], "result": {}}))
        f.observer.tick()
        f.host.page.requests[-1][1]({**OK, "document_ready": True})
        self.assertTrue(f.observer._account_bound)
        self.assertTrue(f.observer._ever_account_bound)
        self.assertIsNotNone(f.observer.current_transport_scope())
        return f, socket

    def test_actual_postlogin_preloaded_chain_delivers_original_binary_after_fresh_proof(self):
        with patch.object(bootstrap.QTimer, "singleShot", side_effect=lambda *_: None):
            f, socket = self.postlogin_bound()
            socket.textMessageReceived.emit(binary())
            frame = f.observer._pending[4][0]
            self.assertEqual(f.frames, [])
            f.host.page.requests[-1][1]({**OK, "document_ready": True})
            self.assertEqual(len(f.frames), 1)
            self.assertIs(f.frames[0][0], frame)
            self.assertEqual(frame.binary_payload, b"PRIVATE_BINARY_BODY")
            self.assertIsNone(f.observer._binary_batch_proof)

    def test_postlogin_owned_io_inside_real_drain_cannot_cross_original_account_deadline(self):
        with patch.object(bootstrap.QTimer, "singleShot", side_effect=lambda *_: None):
            f, socket = self.postlogin_bound()
            socket.textMessageReceived.emit(binary())
            original_drain, original_owned = f.observer._drain, f.observer._owned
            f.in_drain = f.delayed_once = False
            def slow_owned():
                value = original_owned()
                if f.in_drain and not f.delayed_once:
                    f.now += 6
                    f.delayed_once = True
                return value
            def actual_drain(context, frames):
                f.in_drain = True
                try:
                    return original_drain(context, frames)
                finally:
                    f.in_drain = False
            f.observer._owned, f.observer._drain = slow_owned, actual_drain
            f.host.page.requests[-1][1]({**OK, "document_ready": True})
            self.assertTrue(f.delayed_once)
            self.assertEqual(f.frames, [])
            self.assertIsNone(f.observer._context)
            self.assertIsNone(f.observer._binary_batch_proof)


if __name__ == "__main__":
    unittest.main()
