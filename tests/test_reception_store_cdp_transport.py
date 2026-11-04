"""Real observer/core and V4 actor; fake saved pages/sockets, no live profile."""
import json
import os
from dataclasses import replace
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QObject, QUrl, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_debugging import OwnedDebuggingConfig
from core.reception_store_dispatch import CDP_DELIVERY_CONTRACT
from tests.test_reception_cdp_controller import FakeFactory
from ui.reception_store_cdp_transport import OwnedStoreCdpTransportManager, preloaded_browser_class

WORKSPACE = "https://im.jinritemai.com/pc_seller_v2/main/workspace"


class Page:
    def __init__(self, profile):
        self.held_profile, self.address, self.calls = profile, "", []

    def profile(self): return self.held_profile
    def url(self): return QUrl(self.address)
    def devToolsId(self): return "OWNED_SYNTHETIC_TARGET"
    def runJavaScript(self, script, callback):
        match = re.search(r"owned_cdp_store_join:(\w+)", script)
        action = match.group(1) if match else "account"
        cfg = json.loads(re.search(r"const cfg=(\{.*?\});", script).group(1)) if match else {}
        self.calls.append((action, cfg, callback))


class View(QObject):
    loadStarted = pyqtSignal()
    def __init__(self, page):
        super().__init__()
        self.current_page, self.loads = page, []
    def page(self): return self.current_page
    def url(self): return self.current_page.url()
    def load(self, url):
        self.loads.append(url.toString())
        self.current_page.address = url.toString()
        self.loadStarted.emit()


class Browser(QWidget):
    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session, self._disposed = dict(session), False
        self._initial_url = session.get("login_url") or session["entry_url"]
        self.profile = SimpleNamespace(persistentStoragePath=lambda: session["profile_dir"])
        self.view = View(Page(self.profile))
        self.current_route_kind = "other"
    def open(self):
        if self.view.url().isEmpty(): self.view.load(QUrl(self._initial_url))
    def dispose(self): self._disposed = True


class StoreCdpTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["owned-cdp-bundle-fixtures"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        record = self.registry.create("douyin", "Synthetic")
        self.sid = record["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin", "shop_id": "official-shop", "user_id": "official-operator"})
        self.record = self.registry.get(self.sid)
        self.host = QWidget()
        self.host.registry, self.host.browsers, self.host.browser_factory = self.registry, {}, None
        self.host._disposed = self.host._host_lock_failed = False
        self.host._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.host._identity_epochs, self.host.page_states, self.host.account_states = {}, {}, {}
        self.controller = SimpleNamespace(host=self.host, _epochs={}, set_enabled=Mock())
        self.now, self.sockets = 100., FakeFactory()
        self.sockets.open_behavior = "connected"
        self.manager = OwnedStoreCdpTransportManager(self.host, OwnedDebuggingConfig(23456, "http://127.0.0.1:23456"),
            browser_class=preloaded_browser_class(Browser), observer_options={"socket_factory": self.sockets},
            clock=lambda: self.now, reader_source="function(){return null}", account_script="({})")
        self.manager.bind_controller(self.controller)
        self.events, self.baselines = [], []
        self.manager.event.connect(lambda *a: self.events.append(a))
        self.manager.baseline.connect(lambda *a: self.baselines.append(a))

    def tearDown(self):
        self.manager.dispose()
        self.now += 20
        self.assertTrue(self.manager.dispose())
        for browser in self.host.browsers.values(): browser.dispose()
        self.host._disposed = True
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def open(self, record=None):
        self.browser = self.host.browser_factory(record or self.record)
        sid = self.browser.session["session_id"]
        self.host.browsers[sid] = self.browser
        self.host._identity_epochs[sid], self.controller._epochs[sid] = 1, 1
        self.host.page_states[sid], self.host.account_states[sid] = ("loading", ""), "unknown"
        self.browser.open()
        self.manager.start_preflight()
        self.manager.tick()
        return self.browser

    def use_post_login_attachment(self):
        self.assertTrue(self.manager.dispose())
        self.manager = OwnedStoreCdpTransportManager(self.host, self.manager.config,
            preload_transport=False, browser_class=Browser, observer_options={"socket_factory": self.sockets},
            clock=lambda: self.now, reader_source="function(){return null}", account_script="({})")
        self.manager.bind_controller(self.controller)
        self.manager.event.connect(lambda *a: self.events.append(a))
        self.manager.baseline.connect(lambda *a: self.baselines.append(a))

    def ack(self):
        socket = self.sockets.sockets[-1]
        command = socket.sent[-1]
        socket.textMessageReceived.emit(json.dumps({"id": command["id"], "result": {}}))

    def respond(self, action, **changes):
        call = next(c for c in reversed(self.browser.view.page().calls) if c[0] == action)
        cfg = call[1]
        if action == "account":
            result = {"account_identity_verified": True, "binding_matches": True, "document_ready": True}
        else:
            result = {"schema_version": 1, "platform": "douyin", "source": "owned_cdp_mst_join", "delivery_contract": CDP_DELIVERY_CONTRACT,
                "private_payload": True, "readonly": True, "text_exported": False, "can_send": False, "action": action,
                "status": {"preflight": "READY", "start": "STARTED", "poll": "ACTIVE", "stop": "STOPPED"}[action],
                "document_epoch": cfg["documentEpoch"] or "1234567.5", "account_verified": True, "source_verified": True,
                "document_matches": True, "active": action not in {"preflight", "stop"}, "loaded_id_exclusion_verified": action != "preflight",
                "loaded_id_count": 0, "event": None, "diagnostics": []}
        result.update(changes)
        call[2](result)
        return call

    def ready(self):
        self.open()
        self.ack()
        self.app.processEvents()
        self.assertEqual(self.browser.view.loads[:2], ["about:blank", self.browser._initial_url])
        self.browser.view.load(QUrl(WORKSPACE))
        self.browser.current_route_kind = "chat_url"
        self.host.page_states[self.sid], self.host.account_states[self.sid] = ("ready", ""), "verified"
        self.ack()
        self.manager.tick()
        self.respond("account")
        self.manager.tick()
        self.respond("preflight")
        self.assertIsNotNone(self.manager.capability(self.sid))

    def test_network_ack_precedes_original_login_once_and_never_arms(self):
        browser = self.open()
        self.assertEqual(browser.view.loads, ["about:blank"])
        self.assertEqual(self.baselines, [])
        self.ack()
        self.app.processEvents()
        self.assertEqual(browser.view.loads, ["about:blank", browser._initial_url])
        browser.release_initial_open()
        browser.open()
        self.assertEqual(len(browser.view.loads), 2)
        self.assertIsNone(self.manager.capability(self.sid))
        self.controller.set_enabled.assert_not_called()

    def test_existing_factory_or_open_browser_is_never_replaced(self):
        self.assertRaises(ValueError, OwnedStoreCdpTransportManager, self.host, self.manager.config)
        old = self.host.browser_factory
        self.host.browser_factory = None
        self.host.browsers["foreign"] = object()
        self.assertRaises(ValueError, OwnedStoreCdpTransportManager, self.host, self.manager.config)
        self.host.browsers.clear()
        self.host.browser_factory = old

    def test_unverified_new_store_can_load_login_but_cannot_attach_actor(self):
        other = self.registry.create("douyin", "Unverified")
        self.open(other)
        self.ack()
        self.app.processEvents()
        self.assertEqual(self.browser.view.loads, ["about:blank", self.browser._initial_url])
        self.assertEqual(self.manager._contexts, {})
        self.assertIsNone(self.manager.capability(other["session_id"]))
        self.assertEqual(self.browser.view.page().calls, [])

    def test_pinduoduo_keeps_normal_browser_open_without_cdp(self):
        record = self.registry.create("pinduoduo", "Synthetic PDD")
        self.open(record)
        self.assertEqual(self.browser.view.loads, [self.browser._initial_url])
        self.assertEqual(self.sockets.sockets, [])

    def test_bound_observer_supplies_scope_actual_watermark_and_default_off(self):
        self.ready()
        item = self.manager._transports[self.sid]
        scope, generation = self.manager.current_scope(self.sid)
        self.assertEqual(scope.document_epoch, "1:1234567.5")
        self.assertGreater(generation, 0)
        self.assertIs(self.manager._contexts[self.sid].lease, item.observer.transport_watermark()[0])
        self.assertFalse(self.manager.attach_transport(self.sid, None, None))
        self.assertFalse(self.manager.accept_frame(None, None, None))
        self.assertEqual(self.baselines, [])
        self.assertEqual(self.events, [])

    def test_valid_uses_one_fresh_proof_without_redundant_watermark_provider(self):
        self.ready()
        ctx = self.manager._contexts[self.sid]
        observer = self.manager._transports[self.sid].observer
        provider = Mock(side_effect=AssertionError("redundant_watermark_read"))
        with patch.object(ctx, "watermark_provider", provider), \
                patch.object(self.manager, "_proof", wraps=self.manager._proof) as proof, \
                patch.object(observer, "current_transport_scope", wraps=observer.current_transport_scope) as current:
            self.assertTrue(self.manager._valid(self.sid, ctx))
            self.assertEqual(proof.call_count, 1)
            self.assertEqual(current.call_count, 1)
            provider.assert_not_called()
            # No proof is cached across calls, even on the same page/lease.
            observer._account_bound = False
            self.assertFalse(self.manager._valid(self.sid, ctx))
            self.assertEqual(proof.call_count, 2)
            self.assertEqual(current.call_count, 2)
            provider.assert_not_called()

    def test_proof_failure_projects_only_fixed_codes_without_extra_scope_calls(self):
        self.ready()
        item = self.manager._transports[self.sid]
        for error, expected in ((ValueError("owned_cdp_scope_network_not_ack"), "NETWORK_NOT_ACK"),
                (ValueError("PRIVATE_UNKNOWN_CODE"), "OBSERVER_UNKNOWN_ERROR"),
                (RuntimeError("PRIVATE_EXCEPTION"), "OBSERVER_UNKNOWN_ERROR")):
            with self.subTest(expected=expected), \
                    patch.object(item.observer, "current_transport_scope", side_effect=error) as current, \
                    patch.object(self.manager, "_physical_owned", wraps=self.manager._physical_owned) as physical:
                self.assertIsNone(self.manager._proof(self.sid, item))
            current.assert_called_once_with()
            physical.assert_called_once_with(self.sid, item)
            data = self.manager.metadata(self.sid)["ownership_diagnostics"]
            self.assertEqual(data["last_scope_failure"], expected)
            self.assertEqual(data["last_proof_result"], expected)
            self.assertNotIn("PRIVATE", json.dumps(data))
            self.assertEqual(data["first_retire"], [])

    def test_sync_missing_proof_keeps_unknown_differences_and_preserves_active_failure(self):
        self.ready()
        self.assertTrue(self.manager.start(self.sid, object()))
        self.respond("start")
        item, ctx = self.manager._transports[self.sid], self.manager._contexts[self.sid]
        with patch.object(item.observer, "current_transport_scope",
                side_effect=ValueError("owned_cdp_scope_local_state_changed")) as current, \
                patch.object(self.manager, "_owned", side_effect=AssertionError("unexpected_owned_io")) as owned:
            self.manager._sync_transport(self.sid, item)
        current.assert_called_once_with()
        owned.assert_not_called()
        data = self.manager.metadata(self.sid)["ownership_diagnostics"]
        row = data["last_active_retire"]
        self.assertEqual(row["proof_failure"], "LOCAL_STATE_CHANGED")
        self.assertIs(row["proof_present"], False)
        self.assertEqual((row["run_present"], row["run_active"], row["run_acknowledged"]), (True, True, True))
        self.assertIs(row["owned_evaluated"], False)
        for field in ("owned_present", "owned_equal", "scope_equal", "lease_equal", "identity_epoch_same",
                "scope_binding_same", "watermark_nonregressing"):
            self.assertIsNone(row[field])
        self.assertFalse(ctx.run.active)
        # Later healthy scope discovery never erases the active retirement or arms a run.
        self.assertIsNotNone(self.manager._proof(self.sid, item))
        later = self.manager.metadata(self.sid)["ownership_diagnostics"]
        self.assertEqual(later["last_proof_result"], "NONE")
        self.assertEqual(later["last_scope_failure"], "LOCAL_STATE_CHANGED")
        self.assertEqual(later["last_active_retire"], row)
        self.assertFalse(ctx.run.active)

    def test_sync_comparisons_keep_original_short_circuit_and_capture_only_observed_values(self):
        self.ready()
        self.assertTrue(self.manager.start(self.sid, object()))
        self.respond("start")
        item, ctx = self.manager._transports[self.sid], self.manager._contexts[self.sid]
        original = item.observer.current_transport_scope()
        changed_scope = (replace(original[0], document_epoch="DIFFERENT_DOCUMENT"), original[1], original[2])
        changed_lease = (original[0], replace(original[1], generation=original[1].generation + 1), original[2])
        for proof, lease_calls in ((changed_scope, 0), (changed_lease, 1)):
            with self.subTest(lease_calls=lease_calls), patch.object(self.manager, "_proof", return_value=proof) as current, \
                    patch.object(self.manager, "_owned", side_effect=AssertionError("unexpected_owned_io")) as owned, \
                    patch.object(self.manager, "_same_lease", wraps=self.manager._same_lease) as same_lease:
                self.manager._sync_transport(self.sid, item)
            current.assert_called_once_with(self.sid, item)
            owned.assert_not_called()
            self.assertEqual(same_lease.call_count, lease_calls)
            row = self.manager.metadata(self.sid)["ownership_diagnostics"]["last_retire"]
            self.assertIs(row["owned_evaluated"], False)
            self.assertIsNone(row["owned_equal"])
            self.assertIs(row["watermark_valid"], True)
        changed_owned = (*ctx.owned[:3], ctx.owned[3] + 1, *ctx.owned[4:])
        with patch.object(self.manager, "_proof", return_value=original) as current, \
                patch.object(self.manager, "_owned", return_value=changed_owned) as owned, \
                patch.object(self.manager, "_same_lease", wraps=self.manager._same_lease) as same_lease, \
                patch.object(self.manager, "_same", wraps=self.manager._same) as same:
            self.manager._sync_transport(self.sid, item)
        current.assert_called_once_with(self.sid, item)
        owned.assert_called_once_with(self.sid)
        self.assertEqual(same_lease.call_count, 1)
        self.assertEqual(same.call_count, 1)
        row = self.manager.metadata(self.sid)["ownership_diagnostics"]["last_retire"]
        self.assertIs(row["owned_evaluated"], True)
        self.assertIs(row["identity_epoch_same"], False)
        self.assertIs(row["binding_same"], True)
        self.assertIs(row["controller_epoch_same"], True)
        self.assertIs(row["browser_same"], True)
        self.assertIs(row["scope_equal"], True)
        self.assertIs(row["lease_equal"], True)

    def test_retirement_diagnostics_are_bounded_detached_and_retain_first_active_failure(self):
        self.ready()
        self.assertTrue(self.manager.start(self.sid, object()))
        self.respond("start")
        item, ctx = self.manager._transports[self.sid], self.manager._contexts[self.sid]
        proof = item.observer.current_transport_scope()
        changed = (*ctx.owned[:3], ctx.owned[3] + 1, *ctx.owned[4:])
        with patch.object(self.manager, "_proof", return_value=proof), \
                patch.object(self.manager, "_owned", return_value=changed):
            for _ in range(11):
                self.manager._sync_transport(self.sid, item)
        data = self.manager.metadata(self.sid)["ownership_diagnostics"]
        self.assertEqual(len(data["first_retire"]), 8)
        self.assertEqual(data["retire_dropped"], 3)
        self.assertIs(data["last_active_retire"]["run_active"], True)
        self.assertIs(data["last_retire"]["run_active"], False)
        self.assertFalse(ctx.run.active)
        for private in (self.sid, "official-shop", "official-operator", "OWNED_SYNTHETIC_TARGET", WORKSPACE):
            self.assertNotIn(private, json.dumps(data))
        data["first_retire"][0]["proof_present"] = "CHANGED"
        data["last_active_retire"]["run_active"] = "CHANGED"
        data["last_retire"]["run_active"] = "CHANGED"
        fresh = self.manager.metadata(self.sid)["ownership_diagnostics"]
        self.assertIs(fresh["first_retire"][0]["proof_present"], True)
        self.assertIs(fresh["last_active_retire"]["run_active"], True)
        self.assertIs(fresh["last_retire"]["run_active"], False)
    def test_valid_rejects_owned_io_reentry_and_post_proof_context_change(self):
        self.ready()
        ctx, item = self.manager._contexts[self.sid], self.manager._transports[self.sid]
        held = ctx.owned, ctx.transport_scope, ctx.lease, ctx.last_sequence
        page = self.browser.view.page()
        original_owned = self.manager._owned
        changes = {
            "context": lambda: self.manager._contexts.__setitem__(self.sid, object()),
            "lease": lambda: setattr(ctx, "lease", replace(held[2], generation=held[2].generation + 1)),
            "page": lambda: setattr(self.browser.view, "current_page", Page(self.browser.profile)),
            "closed": lambda: setattr(self.manager, "_closing", True),
            "sequence": lambda: setattr(ctx, "last_sequence", held[3] + 1),
        }
        for name, change in changes.items():
            with self.subTest(name=name):
                def reentered(sid):
                    owned = original_owned(sid)
                    change()
                    return owned
                try:
                    with patch.object(self.manager, "_owned", side_effect=reentered):
                        self.assertFalse(self.manager._valid(self.sid, ctx))
                finally:
                    self.manager._contexts[self.sid] = ctx
                    ctx.owned, ctx.transport_scope, ctx.lease, ctx.last_sequence = held
                    self.browser.view.current_page = page
                    self.manager._closing = False
        original_proof = self.manager._proof
        def changed_after_proof(sid, transport):
            result = original_proof(sid, transport)
            self.manager._transports[sid] = object()
            return result
        try:
            with patch.object(self.manager, "_proof", side_effect=changed_after_proof):
                self.assertFalse(self.manager._valid(self.sid, ctx))
        finally:
            self.manager._transports[self.sid] = item

    def test_valid_requires_exact_scope_lease_and_nonregressing_integer_hwm(self):
        self.ready()
        ctx = self.manager._contexts[self.sid]
        proof = self.manager._proof(self.sid, self.manager._transports[self.sid])
        variants = [None, (proof[0], proof[1], True), (proof[0], proof[1], -1),
            (proof[0], proof[1], 2147483648),
            (replace(proof[0], identity_verified=1), proof[1], proof[2]),
            (replace(proof[0], operator_id="different-operator"), proof[1], proof[2]),
            (proof[0], replace(proof[1], generation=True), proof[2])]
        for value in variants:
            with self.subTest(proof_type=type(value).__name__):
                with patch.object(self.manager, "_proof", return_value=value):
                    self.assertFalse(self.manager._valid(self.sid, ctx))
        ctx.last_sequence = proof[2] + 1
        with patch.object(self.manager, "_proof", return_value=proof):
            self.assertFalse(self.manager._valid(self.sid, ctx))

    def test_pre_cut_frame_delayed_by_account_callback_is_not_post_cut(self):
        self.ready()
        token = object()
        self.assertTrue(self.manager.start(self.sid, token))
        observer = self.manager._transports[self.sid].observer
        socket = self.sockets.sockets[-1]
        body = {"type": "Pigeon.Msg", "payload": {"serverId": "official-new", "conversationId": "official-conversation", "content": "PRIVATE_BODY",
            "ext": {"shop_id": "official-shop", "sender_role": "1"}}}
        socket.textMessageReceived.emit(json.dumps({"method": "Network.webSocketFrameReceived", "params": {"response": {"opcode": 1, "payloadData": json.dumps(body)}}}))
        self.assertEqual(observer.transport_watermark()[1], 1)
        self.respond("start")
        self.assertEqual(self.baselines[0][2].registration_sequence, 1)
        self.respond("account")
        self.assertEqual(self.events, [])
        self.assertEqual(len(self.manager._contexts[self.sid].queue), 0)

    def test_stop_keeps_transport_and_new_explicit_run_needs_new_cut(self):
        self.ready()
        first, second = object(), object()
        self.assertTrue(self.manager.start(self.sid, first))
        self.respond("start")
        socket = self.sockets.sockets[-1]
        self.manager.stop(self.sid, first)
        self.respond("stop")
        self.assertEqual(socket.closed, 0)
        self.assertFalse(self.manager.start(self.sid, second))
        self.manager.tick()
        self.respond("preflight")
        self.assertTrue(self.manager.start(self.sid, second))
        self.respond("start")
        self.assertEqual(len(self.baselines), 2)
        self.assertEqual(self.controller.set_enabled.mock_calls, [])

    def test_page_or_saved_profile_change_revokes_business_before_new_transport(self):
        self.ready()
        token = object()
        self.manager.start(self.sid, token)
        late = self.respond("start")
        old = self.manager._transports[self.sid]
        self.browser.profile.persistentStoragePath = lambda: str(Path(self.folder.name) / "foreign")
        self.manager.tick()
        self.assertTrue(old.observer.metadata()["disposed"])
        self.assertIsNone(self.manager.capability(self.sid))
        self.assertFalse(self.manager._contexts[self.sid].run.active)
        late[2]({})
        self.assertEqual(len(self.baselines), 1)

    def test_dispose_waits_for_ack_then_releases_factory_and_socket_once(self):
        self.ready()
        self.manager.start(self.sid, object())
        self.respond("start")
        self.assertFalse(self.manager.dispose())
        socket = self.sockets.sockets[-1]
        self.assertEqual(socket.closed, 1)
        self.assertIsNone(self.host.browser_factory)
        self.assertFalse(self.manager.dispose())
        self.respond("stop")
        self.assertTrue(self.manager.dispose())
        self.assertTrue(self.manager.metadata(self.sid)["cleanup_confirmed"])
        self.assertEqual(socket.closed, 1)

    def test_cleanup_timeout_is_done_unconfirmed_and_cannot_restart(self):
        self.ready()
        self.manager.start(self.sid, object())
        self.respond("start")
        self.assertFalse(self.manager.dispose())
        late = next(c for c in reversed(self.browser.view.page().calls) if c[0] == "stop")
        self.now += 9
        self.assertTrue(self.manager.dispose())
        self.assertFalse(self.manager.metadata(self.sid)["cleanup_confirmed"])
        late[2]({})
        self.assertTrue(self.manager.metadata(self.sid)["cleanup_done"])
        self.assertFalse(self.manager.start(self.sid, object()))

    def test_normal_off_timeout_then_dispose_cannot_wait_forever(self):
        self.ready()
        token = object()
        self.manager.start(self.sid, token)
        self.respond("start")
        self.manager.stop(self.sid, token)
        self.now += 9
        self.manager.tick()  # The base actor clears its expired stop request.
        self.assertIsNone(self.manager._contexts[self.sid].request)
        self.assertTrue(self.manager.dispose())
        self.assertTrue(self.manager.metadata(self.sid)["cleanup_done"])
        self.assertFalse(self.manager.metadata(self.sid)["cleanup_confirmed"])

    def test_sync_cleanup_callback_cannot_release_host_before_observer_disposal(self):
        self.ready()
        self.manager.start(self.sid, object())
        self.respond("start")
        page = self.browser.view.page()
        original = page.runJavaScript
        def synchronous_stop(script, callback):
            original(script, callback)
            if page.calls[-1][0] == "stop": self.respond("stop")
        page.runJavaScript = synchronous_stop
        reentered = []
        self.manager.cleanup_finished.connect(lambda _: reentered.append(self.manager.dispose()))
        self.assertTrue(self.manager.dispose())
        self.assertEqual(reentered, [False])
        self.assertEqual(self.sockets.sockets[-1].closed, 1)
        self.assertIsNone(self.host.browser_factory)

    def test_post_login_attachment_waits_for_exact_ready_verified_workspace(self):
        self.use_post_login_attachment()
        self.open()
        self.app.processEvents()
        self.assertEqual(self.browser.view.loads, [self.browser._initial_url])
        self.assertEqual(self.sockets.sockets, [])
        self.assertFalse(self.manager.metadata(self.sid)["transport_started"])
        self.assertEqual(self.browser.view.page().calls, [])
        self.assertEqual(self.controller.set_enabled.mock_calls, [])
        self.browser.view.load(QUrl(WORKSPACE))
        self.browser.current_route_kind = "chat_url"
        self.manager.tick()
        self.assertEqual(self.sockets.sockets, [])  # Loading, no host account proof.
        self.host.page_states[self.sid] = ("ready", "")
        self.manager.tick()
        self.assertEqual(self.sockets.sockets, [])  # Ready alone is insufficient.
        self.host.account_states[self.sid] = "verified"
        self.manager.tick()
        self.assertEqual(len(self.sockets.sockets), 1)
        expected_loads = list(self.browser.view.loads)
        self.ack()
        self.app.processEvents()
        self.manager.tick()
        self.respond("account")
        self.manager.tick()
        self.respond("preflight")
        self.assertEqual(self.browser.view.loads, expected_loads)
        self.assertIsNotNone(self.manager.capability(self.sid))
        self.assertEqual(self.events, [])
        self.assertEqual(self.baselines, [])
        self.controller.set_enabled.assert_not_called()

    def test_post_login_replaced_page_requires_its_own_first_attachment_gate(self):
        self.use_post_login_attachment()
        self.open()
        self.browser.view.load(QUrl(WORKSPACE))
        self.browser.current_route_kind = "chat_url"
        self.host.page_states[self.sid], self.host.account_states[self.sid] = ("ready", ""), "verified"
        self.manager.tick()
        self.ack()
        self.app.processEvents()
        old = self.manager._transports[self.sid]
        new_page = Page(self.browser.profile)
        new_page.address = WORKSPACE
        self.browser.view.current_page = new_page
        self.host.page_states[self.sid], self.host.account_states[self.sid] = ("loading", ""), "unknown"
        self.manager.tick()
        self.app.processEvents()
        self.assertTrue(old.observer.metadata()["disposed"])
        self.assertEqual(self.sockets.sockets[0].closed, 1)
        self.assertEqual(len(self.sockets.sockets), 1)
        new = self.manager._transports[self.sid]
        self.assertIsNot(new, old)
        self.assertFalse(new.started)
        self.host.page_states[self.sid] = ("ready", "")
        self.manager.tick()
        self.assertEqual(len(self.sockets.sockets), 1)
        self.host.account_states[self.sid] = "verified"
        self.manager.tick()
        self.assertTrue(new.started)
        self.assertEqual(len(self.sockets.sockets), 2)
        self.assertEqual(self.baselines, [])

    def test_preload_option_is_strict_boolean_and_default_remains_preloaded(self):
        self.assertIs(self.manager.preload_transport, True)
        for value in (0, 1, None, "false", []):
            with self.assertRaisesRegex(ValueError, "owned_cdp_preload_flag_must_be_bool"):
                OwnedStoreCdpTransportManager(self.host, self.manager.config, preload_transport=value)
        self.open()
        self.assertEqual(self.browser.view.loads, ["about:blank"])
