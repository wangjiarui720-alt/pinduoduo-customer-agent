"""V6 uses the real observer/core/manager chain with fake saved pages/socket."""
import json
import re
import unittest
from unittest.mock import patch

from core.reception_store_dispatch import CDP_DUAL_DELIVERY_CONTRACT, event_delivery_contract
from tests import test_reception_store_binary_transport as fixtures
from tests.test_reception_store_cdp_transport import View
from ui.reception_store_dual_transport import OwnedStoreDualTransportManager


class DualPage(fixtures.BinaryPage):
    def runJavaScript(self, script, callback):
        match = re.search(r"owned_cdp_dual_join:(\w+)", script)
        action = match.group(1) if match else "account"
        cfg = json.loads(re.search(r"const cfg=(\{.*?\});", script).group(1)) if match else {}
        self.calls.append((action, cfg, callback))


class DualBrowser(fixtures.BinaryBrowser):
    def __init__(self, session, parent=None):
        super().__init__(session, parent)
        self.view = View(DualPage(self.profile))


class DualTransportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.BinaryTransportTests.setUpClass()

    def setUp(self):
        self.f = fixtures.BinaryTransportTests("test_normal_login_attaches_only_ready_owned_page_and_never_arms")
        with patch.object(fixtures, "OwnedStoreBinaryTransportManager", OwnedStoreDualTransportManager), \
                patch.object(fixtures, "BinaryBrowser", DualBrowser):
            self.f.setUp()
        self.f.respond = self.respond
        self.addCleanup(self.f.tearDown)

    def respond(self, action, **changes):
        call = next(call for call in reversed(self.f.browser.view.page().calls) if call[0] == action)
        cfg = call[1]
        if action == "account":
            raw = {"account_identity_verified": True, "binding_matches": True, "document_ready": True}
        else:
            raw = {"schema_version": 1, "platform": "douyin", "source": "owned_cdp_mst_dual_join",
                "delivery_contract": CDP_DUAL_DELIVERY_CONTRACT, "private_payload": True, "readonly": True,
                "text_exported": False, "can_send": False, "action": action,
                "status": {"preflight": "READY", "start": "STARTED", "poll": "ACTIVE", "stop": "STOPPED", "join": "JOINED"}[action],
                "document_epoch": cfg["documentEpoch"] or "1234567.5", "account_verified": True,
                "source_verified": True, "document_matches": True, "active": action not in {"preflight", "stop"},
                "loaded_id_exclusion_verified": action != "preflight", "loaded_id_count": 0, "event": None, "diagnostics": []}
        raw.update(changes)
        call[2](raw)
        return call

    def text_wire(self, socket):
        text = json.dumps({"type": "Pigeon.Msg", "payload": {"serverId": "server-A", "conversationId": "conversation-A",
            "sender": "buyer-A", "content": "PRIVATE_BODY", "ext": {"shop_id": "official-shop", "sender_role": "1"}}})
        socket.textMessageReceived.emit(json.dumps({"method": "Network.webSocketFrameReceived",
            "params": {"response": {"opcode": 1, "payloadData": text}}}))

    def complete_join(self, frame_sequence, target="A"):
        self.f.manager.tick()
        self.respond("join", event={"shop_id": "official-shop", "buyer_id": "buyer-" + target,
            "conversation_id": "conversation-" + target, "message_id": "server-" + target, "sequence": frame_sequence})

    def test_public_observation_and_transport_proof_entry_points_remain_disabled(self):
        self.f.ready()
        self.assertFalse(self.f.manager.accept_frame(object(), object(), object()))
        self.assertFalse(self.f.manager.accept_binary_frame(object(), object()))
        self.assertFalse(self.f.manager.attach_transport(object()))
        self.assertEqual(self.f.events, [])
        self.assertEqual(self.f.baselines, [])
        self.f.controller.set_enabled.assert_not_called()

    def test_same_owned_observer_delivers_both_formats_with_mutually_exclusive_flags(self):
        socket = self.f.ready(start=True)
        self.text_wire(socket)
        self.assertEqual(self.f.decoder.jobs, [])
        self.respond("account")
        ctx = self.f.manager._contexts[self.f.sid]
        text_sequence = ctx.queue[0].frame.sequence
        self.complete_join(text_sequence)
        self.f.wire(socket)
        self.respond("account")
        frame, _, *_ = self.f.decoder.jobs[0]
        self.f.decoder.complete({"client_message_id": "PRIVATE_CLIENT_B", "shop_id": "official-shop", "sender_role": "1",
            "security_conversation_id": "conversation-B", "security_biz_conversation_id": "conversation-B",
            "wire_type": "text", "content": "PRIVATE_BODY"})
        self.complete_join(frame.sequence, "B")
        events = [row[2] for row in self.f.events]
        self.assertEqual([event_delivery_contract(event) for event in events], [CDP_DUAL_DELIVERY_CONTRACT] * 2)
        self.assertEqual([(event.cdp_delivery_verified, event.cdp_binary_delivery_verified) for event in events], [(True, False), (False, True)])
        self.assertEqual([event.registration_sequence for event in events], [text_sequence, frame.sequence])
        self.assertGreater(frame.sequence, text_sequence)
        self.assertEqual(len(self.f.manager._transports), 1)
        self.assertEqual(len(self.f.baselines), 1)
        self.assertEqual(self.f.baselines[0][2].delivery_contract, CDP_DUAL_DELIVERY_CONTRACT)

    def test_no_business_delivery_before_explicit_start_or_after_stop(self):
        socket = self.f.ready()
        self.text_wire(socket)
        self.respond("account")
        self.assertEqual(self.f.manager.metadata(self.f.sid)["buffered_frames"], 0)
        self.assertEqual(self.f.events, [])
        self.assertTrue(self.f.manager.start(self.f.sid, object()))
        self.respond("start")
        run = self.f.manager._contexts[self.f.sid].run
        self.f.manager.stop(self.f.sid, run.token)
        self.respond("stop")
        self.text_wire(socket)
        self.respond("account")
        self.assertEqual(self.f.events, [])
        self.assertEqual(self.f.decoder.jobs, [])
