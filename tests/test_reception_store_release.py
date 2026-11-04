"""Per-shop transport shutdown using synthetic pages/sockets only."""
import threading
import unittest
from unittest.mock import patch

from PyQt6.QtCore import QUrl

from tests import test_reception_store_cdp_transport as text_fixtures
from tests import test_reception_store_binary_transport as binary_fixtures


class StoreSessionReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        text_fixtures.StoreCdpTransportTests.setUpClass()

    def setUp(self):
        self.flow = text_fixtures.StoreCdpTransportTests("test_network_ack_precedes_original_login_once_and_never_arms")
        self.flow.setUp()

    def tearDown(self):
        self.flow.tearDown()

    def test_absent_session_is_idempotently_released_and_cannot_be_registered_later(self):
        f = self.flow
        self.assertTrue(f.manager.release_session(f.sid))
        self.assertTrue(f.manager.release_session(f.sid))
        self.assertTrue(f.manager.metadata(f.sid)["release_confirmed"])
        self.assertFalse(f.manager.start(f.sid, object()))
        with self.assertRaises(RuntimeError):
            f.host.browser_factory(f.record)
        self.assertEqual(f.sockets.sockets, [])

    def test_ready_but_unarmed_store_releases_observer_and_source_without_closing_browser(self):
        f = self.flow
        f.ready()
        socket = f.sockets.sockets[-1]
        self.assertTrue(f.manager.release_session(f.sid))
        self.assertNotIn(f.sid, f.manager._contexts)
        self.assertNotIn(f.sid, f.manager._transports)
        self.assertEqual(socket.closed, 1)
        self.assertFalse(f.browser._disposed)
        self.assertIsNone(f.manager.capability(f.sid))
        self.assertTrue(f.manager.metadata(f.sid)["session_released"])
        self.assertFalse(f.manager.metadata(f.sid)["release_pending"])
        self.assertFalse(f.manager._disposed)
        self.assertIsNotNone(f.host.browser_factory)

    def test_never_opened_observer_with_no_socket_is_released(self):
        f = self.flow
        browser = f.host.browser_factory(f.record)
        f.host.browsers[f.sid] = browser
        self.assertTrue(f.manager.release_session(f.sid))
        self.assertEqual(f.sockets.sockets, [])
        self.assertFalse(browser._disposed)

    def test_armed_source_waits_for_exact_stop_ack_before_profile_release(self):
        f = self.flow
        f.ready()
        f.manager.start(f.sid, object())
        f.respond("start")
        self.assertFalse(f.manager.release_session(f.sid))
        ctx = f.manager._contexts[f.sid]
        self.assertFalse(ctx.run.active)
        self.assertTrue(ctx.stopping)
        self.assertTrue(f.manager.metadata(f.sid)["release_pending"])
        self.assertTrue(f.manager._transports[f.sid].observer.metadata()["disposed"])
        self.assertFalse(f.manager.start(f.sid, object()))
        f.respond("stop")
        self.assertTrue(f.manager.release_session(f.sid))
        self.assertTrue(f.manager.metadata(f.sid)["cleanup_confirmed"])
        self.assertEqual(f.sockets.sockets[-1].closed, 1)

    def test_timed_out_cleanup_never_turns_into_confirmed_release(self):
        f = self.flow
        f.ready()
        f.manager.start(f.sid, object())
        f.respond("start")
        self.assertFalse(f.manager.release_session(f.sid))
        f.now += 9
        self.assertFalse(f.manager.release_session(f.sid))
        self.assertFalse(f.manager.metadata(f.sid)["cleanup_confirmed"])
        f.respond("stop")  # Its original request has expired and been revoked.
        self.assertFalse(f.manager.release_session(f.sid))
        self.assertIn(f.sid, f.manager._contexts)
        self.assertFalse(f.browser._disposed)

    def test_network_close_must_really_disconnect_not_merely_revoke_protocol(self):
        f = self.flow
        f.ready()
        socket = f.sockets.sockets[-1]
        with patch.object(socket, "close"), patch.object(socket, "deleteLater"):
            self.assertFalse(f.manager.release_session(f.sid))
            self.assertFalse(f.manager.metadata(f.sid)["release_confirmed"])
            self.assertTrue(f.manager._transports[f.sid].observer.metadata()["disposed"])
            socket.disconnected.emit()
            self.assertTrue(f.manager.release_session(f.sid))

    def test_socket_destroyed_signal_also_confirms_owned_network_resource_release(self):
        f = self.flow
        f.ready()
        socket = f.sockets.sockets[-1]
        with patch.object(socket, "close"), patch.object(socket, "deleteLater"):
            self.assertFalse(f.manager.release_session(f.sid))
            socket.destroyed.emit(socket)
            self.assertTrue(f.manager.release_session(f.sid))

    def test_old_preflight_callback_and_old_transport_signals_cannot_rebind_released_uuid(self):
        f = self.flow
        f.ready()
        ctx, item = f.manager._contexts[f.sid], f.manager._transports[f.sid]
        ctx.ready = False
        f.manager.tick()
        late = next(call for call in reversed(f.browser.view.page().calls) if call[0] == "preflight")
        self.assertTrue(f.manager.release_session(f.sid))
        late[2]({})
        f.manager._sync_transport(f.sid, item)
        f.manager._tick_transport(f.sid, item)
        f.manager.tick()
        self.assertNotIn(f.sid, f.manager._contexts)
        self.assertIsNone(f.manager.capability(f.sid))
        with self.assertRaises(ValueError):
            f.manager._register(f.sid, f.browser)
        self.assertEqual(f.events, [])

    def test_new_uuid_still_opens_after_old_shop_released(self):
        f = self.flow
        f.ready()
        self.assertTrue(f.manager.release_session(f.sid))
        record = f.registry.create("douyin", "new-synthetic-store")
        browser = f.open(record)
        self.assertIn(record["session_id"], f.manager._transports)
        self.assertFalse(browser._disposed)
        self.assertFalse(f.manager._closing)

    def test_retired_popup_transport_socket_must_also_finish_disconnect(self):
        f = self.flow
        f.ready()
        old_socket = f.sockets.sockets[-1]
        with patch.object(old_socket, "close"), patch.object(old_socket, "deleteLater"):
            replacement = text_fixtures.Page(f.browser.profile)
            replacement.address = text_fixtures.WORKSPACE
            f.browser.view.current_page = replacement
            f.manager.tick()
            self.assertTrue(f.manager._retired_transports[f.sid])
            self.assertFalse(f.manager.release_session(f.sid))
            old_socket.disconnected.emit()
            self.assertTrue(f.manager.release_session(f.sid))

    def test_reentrant_stop_ack_cannot_report_release_before_observer_dispose(self):
        f = self.flow
        f.ready()
        f.manager.start(f.sid, object())
        f.respond("start")
        page = f.browser.view.page()
        original = page.runJavaScript
        def synchronous_stop(script, callback):
            original(script, callback)
            if page.calls[-1][0] == "stop":
                f.respond("stop")
        reentered = []
        page.runJavaScript = synchronous_stop
        f.manager.cleanup_finished.connect(lambda sid: reentered.append(f.manager.release_session(sid)))
        self.assertTrue(f.manager.release_session(f.sid))
        self.assertTrue(reentered)
        self.assertTrue(all(result is False for result in reentered))
        self.assertEqual(f.sockets.sockets[-1].closed, 1)

    def test_releasing_one_armed_store_preserves_another_armed_source_and_network_observer(self):
        f = self.flow
        f.ready()
        a_browser = f.browser
        f.manager.start(f.sid, object())
        f.respond("start")
        other = f.registry.create("douyin", "other-synthetic-store")
        other_sid = other["session_id"]
        f.registry.bind_verified_identity(other_sid, {"success": True, "platform": "douyin",
            "shop_id": "other-official-shop", "user_id": "other-official-operator"})
        f.open(f.registry.get(other_sid))
        f.ack()
        f.app.processEvents()
        f.browser.view.load(QUrl(text_fixtures.WORKSPACE))
        f.browser.current_route_kind = "chat_url"
        f.host.page_states[other_sid], f.host.account_states[other_sid] = ("ready", ""), "verified"
        f.ack()
        f.manager.tick()
        f.respond("account")
        f.manager.tick()
        f.respond("preflight")
        self.assertTrue(f.manager.start(other_sid, object()))
        f.respond("start")
        other_ctx, other_item = f.manager._contexts[other_sid], f.manager._transports[other_sid]
        other_socket = f.sockets.sockets[-1]
        f.browser = a_browser
        self.assertFalse(f.manager.release_session(f.sid))
        f.respond("stop")
        self.assertTrue(f.manager.release_session(f.sid))
        self.assertIs(f.manager._contexts[other_sid], other_ctx)
        self.assertIs(f.manager._transports[other_sid], other_item)
        self.assertTrue(other_ctx.run.active)
        self.assertFalse(other_item.observer.metadata()["disposed"])
        self.assertEqual(other_socket.closed, 0)
        self.assertIsNotNone(f.manager.capability(other_sid))

    def test_observer_dispose_exception_is_never_misreported_as_confirmed_release(self):
        f = self.flow
        f.ready()
        observer = f.manager._transports[f.sid].observer
        with patch.object(observer, "dispose", side_effect=RuntimeError("synthetic shutdown failure")):
            self.assertFalse(f.manager.release_session(f.sid))
        self.assertFalse(f.manager.release_session(f.sid))
        self.assertFalse(f.manager.metadata(f.sid)["release_confirmed"])

    def test_release_requires_owner_thread_and_does_not_dispose_shared_manager(self):
        errors = []
        def foreign():
            try:
                self.flow.manager.release_session(self.flow.sid)
            except RuntimeError as exc:
                errors.append(str(exc))
        thread = threading.Thread(target=foreign)
        thread.start()
        thread.join()
        self.assertEqual(errors, ["cdp_source_owner_thread_required"])
        self.assertFalse(self.flow.manager._disposed)
        self.assertFalse(self.flow.manager.release_session(True))


class BinarySessionReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        binary_fixtures.BinaryTransportTests.setUpClass()

    def setUp(self):
        self.flow = binary_fixtures.BinaryTransportTests("test_normal_login_attaches_only_ready_owned_page_and_never_arms")
        self.flow.setUp()

    def tearDown(self):
        self.flow.tearDown()

    def test_binary_run_retires_pending_decodes_without_disposing_shared_decoder(self):
        f = self.flow
        socket = f.ready(start=True)
        f.wire(socket)
        f.respond("account")
        self.assertEqual(len(f.decoder.jobs), 1)
        self.assertTrue(f.manager._binary_pending)
        self.assertFalse(f.manager.release_session(f.sid))
        self.assertEqual(len(f.manager._binary_pending), 0)
        self.assertFalse(f.decoder.closed)
        f.decoder.complete(None)
        self.assertEqual(f.events, [])
        f.respond("stop")
        self.assertTrue(f.manager.release_session(f.sid))
        self.assertFalse(f.decoder.closed)
        self.assertFalse(f.decoder.is_finished)
        self.assertFalse(f.manager._disposed)

    def test_binary_unarmed_release_does_not_wait_for_or_close_shared_worker(self):
        f = self.flow
        f.ready()
        self.assertTrue(f.manager.release_session(f.sid))
        self.assertFalse(f.decoder.closed)
        self.assertFalse(f.decoder.is_finished)
        self.assertIsNone(f.manager.capability(f.sid))

    def test_binary_stop_timeout_remains_unconfirmed(self):
        f = self.flow
        f.ready(start=True)
        self.assertFalse(f.manager.release_session(f.sid))
        f.now += 9
        self.assertFalse(f.manager.release_session(f.sid))
        self.assertFalse(f.manager.metadata(f.sid)["release_confirmed"])
        self.assertFalse(f.decoder.closed)


if __name__ == "__main__":
    unittest.main()
