"""Real core/observer/manager/V5 actor with synthetic saved pages and process."""
import base64
import json
from pathlib import Path
import re
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_debugging import OwnedDebuggingConfig
from core.reception_store_dispatch import CDP_BINARY_DELIVERY_CONTRACT, event_delivery_contract
from tests.test_reception_cdp_controller import FakeFactory
from tests.test_reception_store_binary_factory import FakeDecoder
from tests.test_reception_store_cdp_transport import Browser, Page, View, WORKSPACE
from ui.reception_store_binary_transport import OwnedStoreBinaryTransportManager


class BinaryPage(Page):
    def runJavaScript(self, script, callback):
        match = re.search(r"owned_cdp_binary_join:(\w+)", script)
        action = match.group(1) if match else "account"
        cfg = json.loads(re.search(r"const cfg=(\{.*?\});", script).group(1)) if match else {}
        self.calls.append((action, cfg, callback))


class BinaryBrowser(Browser):
    def __init__(self, session, parent=None):
        super().__init__(session, parent)
        self.view = View(BinaryPage(self.profile))


class BinaryTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["binary-transport-fixtures"])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.sid = self.registry.create("douyin", "Synthetic")["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "official-shop", "user_id": "official-operator"})
        self.record = self.registry.get(self.sid)
        self.host = QWidget()
        self.host.registry, self.host.browsers, self.host.browser_factory = self.registry, {}, None
        self.host._disposed = self.host._host_lock_failed = False
        self.host._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.host._identity_epochs, self.host.page_states, self.host.account_states = {}, {}, {}
        self.controller = SimpleNamespace(host=self.host, _epochs={}, set_enabled=Mock())
        self.now, self.sockets = 100.0, FakeFactory()
        self.sockets.open_behavior = "connected"
        self.decoder = FakeDecoder(self.host)
        self.manager = OwnedStoreBinaryTransportManager(self.host,
            OwnedDebuggingConfig(23456, "http://127.0.0.1:23456"), decoder=self.decoder,
            browser_class=BinaryBrowser, observer_options={"socket_factory": self.sockets},
            clock=lambda: self.now, reader_source="function(){return null}", account_script="({})")
        self.manager.bind_controller(self.controller)
        self.events, self.baselines = [], []
        self.manager.event.connect(lambda *a: self.events.append(a))
        self.manager.baseline.connect(lambda *a: self.baselines.append(a))
        self.browser = None

    def tearDown(self):
        self.manager.dispose()
        if self.browser is not None and any(c[0] == "stop" for c in self.browser.view.page().calls):
            self.respond("stop")
        self.now += 20
        self.assertTrue(self.manager.dispose())
        self.assertTrue(self.decoder.is_finished)
        self.host._disposed = True
        for browser in self.host.browsers.values(): browser.dispose()
        self.host.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def respond(self, action, **changes):
        call = next(c for c in reversed(self.browser.view.page().calls) if c[0] == action)
        cfg = call[1]
        if action == "account":
            result = {"account_identity_verified": True, "binding_matches": True, "document_ready": True}
        else:
            result = {"schema_version": 1, "platform": "douyin", "source": "owned_cdp_mst_binary_join",
                "delivery_contract": CDP_BINARY_DELIVERY_CONTRACT, "private_payload": True, "readonly": True,
                "text_exported": False, "can_send": False, "action": action,
                "status": {"preflight": "READY", "start": "STARTED", "poll": "ACTIVE", "stop": "STOPPED",
                    "join": "JOINED"}[action], "document_epoch": cfg["documentEpoch"] or "1234567.5",
                "account_verified": True, "source_verified": True, "document_matches": True,
                "active": action not in {"preflight", "stop"}, "loaded_id_exclusion_verified": action != "preflight",
                "loaded_id_count": 0, "event": None, "diagnostics": []}
        result.update(changes)
        call[2](result)
        return call

    def ready(self, start=False):
        self.browser = self.host.browser_factory(self.record)
        self.host.browsers[self.sid] = self.browser
        self.host._identity_epochs[self.sid], self.controller._epochs[self.sid] = 1, 1
        self.browser.open()
        self.browser.view.current_page.address = WORKSPACE
        self.browser.current_route_kind = "chat_url"
        self.host.page_states[self.sid], self.host.account_states[self.sid] = ("ready", ""), "verified"
        self.manager.start_preflight()
        self.manager.tick()
        socket = self.sockets.sockets[-1]
        socket.textMessageReceived.emit(json.dumps({"id": socket.sent[-1]["id"], "result": {}}))
        self.manager.tick()
        self.respond("account")
        self.manager.tick()
        self.respond("preflight")
        self.assertIsNotNone(self.manager.capability(self.sid))
        if start:
            self.assertTrue(self.manager.start(self.sid, object()))
            self.respond("start")
        return socket

    def wire(self, socket, payload=b"SYNTHETIC_BINARY", opcode=2):
        socket.textMessageReceived.emit(json.dumps({"method": "Network.webSocketFrameReceived",
            "params": {"response": {"opcode": opcode, "payloadData": base64.b64encode(payload).decode()}}}))

    def test_normal_login_attaches_only_ready_owned_page_and_never_arms(self):
        self.ready()
        self.assertFalse(self.manager.preload_transport)
        self.assertEqual(self.baselines, [])
        self.assertEqual(self.events, [])
        self.assertEqual(self.decoder.jobs, [])
        self.assertFalse(self.manager.accept_binary_frame(object(), object()))
        self.assertFalse(self.manager.attach_transport(object()))
        self.controller.set_enabled.assert_not_called()

    def test_fresh_account_binary_signal_reaches_single_v5_actor_with_original_core_sequence(self):
        socket = self.ready(start=True)
        self.wire(socket)
        self.assertEqual(self.decoder.jobs, [])
        self.respond("account")
        self.assertEqual(len(self.decoder.jobs), 1)
        frame, scope, *_ = self.decoder.jobs[0]
        self.assertEqual(frame.sequence, 1)
        self.assertEqual(frame.binary_payload, b"SYNTHETIC_BINARY")
        self.assertEqual(scope.shop_id, "official-shop")
        self.decoder.complete({"client_message_id": "CLIENT_DIFFERENT_FROM_SERVER", "shop_id": "official-shop",
            "sender_role": "1", "security_conversation_id": "synthetic-conversation",
            "security_biz_conversation_id": "synthetic-conversation", "wire_type": "text", "content": "synthetic-body"})
        self.manager.tick()
        self.respond("join", event={"shop_id": "official-shop", "buyer_id": "synthetic-buyer",
            "conversation_id": "synthetic-conversation", "message_id": "OFFICIAL_SERVER", "sequence": 1})
        self.assertEqual(len(self.events), 1)
        event = self.events[0][2]
        self.assertEqual(event.message.message_id, "OFFICIAL_SERVER")
        self.assertEqual(event.registration_sequence, 1)
        self.assertEqual(event_delivery_contract(event), CDP_BINARY_DELIVERY_CONTRACT)
        self.assertTrue(event.cdp_binary_delivery_verified)
        self.assertFalse(event.cdp_delivery_verified)
        self.assertNotIn("synthetic-body", json.dumps(self.manager.metadata(self.sid)))

    def test_account_failure_discards_detached_frame_before_decoder(self):
        socket = self.ready(start=True)
        self.wire(socket)
        self.respond("account", binding_matches=False)
        self.assertEqual(self.decoder.jobs, [])
        self.assertEqual(self.events, [])

    def test_burst_uses_bounded_actor_backpressure_without_dropping_unknown_frames(self):
        socket = self.ready(start=True)
        for _ in range(6): self.wire(socket)
        self.assertEqual(self.decoder.jobs, [])
        self.respond("account")  # First detached frame, not the five arriving later.
        self.assertEqual(len(self.decoder.jobs), 1)
        self.respond("account")
        self.assertEqual(len(self.decoder.jobs), 4)
        self.assertEqual(len(self.manager._binary_pending), 6)
        for _ in range(6): self.decoder.complete(None)
        self.assertEqual(self.decoder.jobs, [])
        self.assertEqual(len(self.manager._binary_pending), 0)
        self.assertEqual(self.events, [])
        self.assertEqual(self.manager.metadata(self.sid)["phase"], "ACTIVE")

    def test_text_diagnostic_does_not_enter_binary_actor(self):
        socket = self.ready(start=True)
        self.wire(socket, b"short text", opcode=1)
        self.respond("account")
        self.assertEqual(self.decoder.jobs, [])
        self.assertEqual(self.events, [])


if __name__ == "__main__": unittest.main()
