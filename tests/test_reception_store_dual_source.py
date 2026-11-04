"""V6 real core receipts and original source lifecycle; fake Qt page/decoder."""
from dataclasses import replace
import json
import re
import unittest
from unittest.mock import patch

from core.reception_ingress import normalize_douyin_ingress
from core.reception_store_dispatch import CDP_DUAL_DELIVERY_CONTRACT, event_delivery_contract
from tests import test_reception_store_binary_source as fixtures
from ui.reception_store_dual_source import OwnedStoreDualSource, build_dual_join_script
from ui.reception_store_runtime import SOURCE_CAPABILITY_CDP_DUAL_V6


class DualPage(fixtures.BinaryPage):
    def runJavaScript(self, code, callback):
        action = re.search(r"owned_cdp_dual_join:(\w+)", code).group(1)
        cfg = json.loads(re.search(r"const cfg=(\{.*?\});", code).group(1))
        self.calls.append((action, cfg, callback, code))


class StoreDualSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.StoreBinarySourceTests.setUpClass()

    def setUp(self):
        self.f = fixtures.StoreBinarySourceTests("test_default_off_v5_capability_and_full_renderer_scope")
        with patch.object(fixtures, "BinaryPage", DualPage), \
                patch.object(fixtures.binary_source, "OwnedStoreBinarySource", OwnedStoreDualSource):
            self.f.setUp()
        original = self.f.raw

        def raw(call, **changes):
            value = original(call, **changes)
            value.update(source="owned_cdp_mst_dual_join", delivery_contract=CDP_DUAL_DELIVERY_CONTRACT)
            return value

        self.f.raw = raw
        self.addCleanup(self.f.tearDown)
        self.source = self.f.source

    def text_frame(self, message="server-A", **changes):
        root = {"serverId": message, "conversationId": "conversation-A", "sender": "buyer-A", "content": "PRIVATE_BODY",
            "ext": {"shop_id": "official-shop", "sender_role": "1"}}
        root.update(changes)
        payload = json.dumps({"type": "Pigeon.Msg", "payload": root})
        self.f.core.receive({"method": "Network.webSocketFrameReceived", "params": {"response": {
            "opcode": 1, "payloadData": payload}}}, generation=self.f.lease.generation, connection_epoch=self.f.lease.connection_epoch)
        frame = self.f.core.drain()[0]
        return frame, normalize_douyin_ingress(frame.payload, self.f.scope)

    def feed_text(self, *args, **kwargs):
        frame, observation = self.text_frame(*args, **kwargs)
        return frame, self.source.accept_frame(frame, observation, self.f.scope)

    def test_default_off_and_shared_capability_do_not_arm_or_start_a_decoder(self):
        self.assertIsNone(self.source.capability(self.f.sid))
        self.assertEqual(self.f.page.calls, [])
        self.f.ready()
        self.assertEqual(self.source.capability(self.f.sid), SOURCE_CAPABILITY_CDP_DUAL_V6)
        self.assertEqual(self.f.baselines, [])
        self.assertEqual(self.f.decoder.all_work, [])

    def test_text_never_enters_binary_decoder_and_requires_fresh_mst_join(self):
        self.f.start()
        frame, accepted = self.feed_text()
        self.assertTrue(accepted)
        self.assertEqual(self.f.decoder.all_work, [])
        self.assertEqual(self.f.events, [])
        self.source.tick()
        code = self.f.page.calls[-1][3]
        self.assertIn('"format": "text"', code)
        self.assertNotIn("owned_cdp_binary_join:", code)
        self.f.respond("join", status="PENDING")
        self.assertEqual(self.f.events, [])
        self.f.joined(frame)
        event = self.f.events[0][2]
        self.assertEqual(event_delivery_contract(event), CDP_DUAL_DELIVERY_CONTRACT)
        self.assertEqual(event.source, "verified_cdp_dual_text_delivery")
        self.assertTrue(event.cdp_delivery_verified)
        self.assertFalse(event.cdp_binary_delivery_verified or event.sdk_delivery_verified or event.realtime_verified)
        self.assertEqual((event.history, event.automated_source, event.suppressed), (None, None, None))
        self.assertEqual((event.registration_sequence, event.observed_at), (frame.sequence, frame.received_monotonic))

    def test_binary_keeps_original_decoder_and_explicit_binary_only_proof(self):
        self.f.start()
        frame, accepted = self.f.feed()
        self.assertTrue(accepted)
        self.f.decoder.complete(candidate=fixtures.candidate())
        self.source.tick()
        self.assertIn('"format": "binary"', self.f.page.calls[-1][3])
        self.f.respond("join", status="JOINED", event={"shop_id": "official-shop", "buyer_id": "buyer-A",
            "conversation_id": "conversation-A", "message_id": "server-A", "sequence": frame.sequence})
        event = self.f.events[0][2]
        self.assertEqual(event_delivery_contract(event), CDP_DUAL_DELIVERY_CONTRACT)
        self.assertEqual(event.source, "verified_cdp_dual_binary_delivery")
        self.assertTrue(event.cdp_binary_delivery_verified)
        self.assertFalse(event.cdp_delivery_verified)

    def test_one_registration_cut_excludes_delayed_text_and_binary_frames(self):
        self.f.ready()
        self.assertTrue(self.source.start(self.f.sid, self.f.token))
        binary = self.f.frame()
        text, observation = self.text_frame()
        self.f.respond("start")
        self.assertEqual(len(self.f.baselines), 1)
        cohort = self.f.baselines[0][2]
        self.assertEqual(cohort.delivery_contract, CDP_DUAL_DELIVERY_CONTRACT)
        self.assertEqual(cohort.registration_sequence, text.sequence)
        self.assertFalse(self.source.accept_binary_frame(binary, self.f.scope))
        self.assertFalse(self.source.accept_frame(text, observation, self.f.scope))
        self.assertEqual(self.f.decoder.all_work, [])
        self.assertEqual(self.f.events, [])

    def test_cross_format_duplicate_server_id_emits_at_most_one_event(self):
        self.f.start()
        text, _ = self.feed_text()
        self.f.joined(text)
        binary, _ = self.f.feed()
        self.f.decoder.complete(candidate=fixtures.candidate())
        # Even a malformed actor that reports JOINED twice cannot duplicate the
        # Python account/server-id ledger. The genuine actor returns EXCLUDED.
        self.f.joined(binary)
        self.assertEqual(len(self.f.events), 1)
        self.assertEqual(self.source.metadata(self.f.sid)["buffered_frames"], 0)

    def test_binary_then_text_duplicate_uses_the_same_official_ledger(self):
        self.f.start()
        binary, _ = self.f.feed()
        self.f.decoder.complete(candidate=fixtures.candidate())
        self.f.joined(binary)
        text, _ = self.feed_text()
        self.f.joined(text)
        self.assertEqual(len(self.f.events), 1)
        self.assertEqual(self.f.events[0][2].source, "verified_cdp_dual_binary_delivery")

    def test_out_of_order_binary_decode_and_text_join_keep_original_sequences(self):
        self.f.start()
        binary, _ = self.f.feed()
        text, _ = self.feed_text(message="server-B", conversationId="conversation-B", sender="buyer-B")
        self.f.joined(text, "B")
        self.f.decoder.complete(candidate=fixtures.candidate())
        self.f.joined(binary)
        self.assertEqual([args[2].registration_sequence for args in self.f.events], [text.sequence, binary.sequence])
        self.assertEqual([args[2].source for args in self.f.events], ["verified_cdp_dual_text_delivery", "verified_cdp_dual_binary_delivery"])

    def test_forged_observation_and_frame_fields_never_create_pending_work(self):
        self.f.start()
        frame, observation = self.text_frame()
        self.assertFalse(self.source.accept_frame(frame, replace(observation, source_text="PRIVATE_FORGED"), self.f.scope))
        for field in ({"opcode": 2}, {"data_type": "binary"}, {"binary_payload": b"x"}, {"payload_bytes": 1},
                      {"lease": replace(self.f.lease)}, {"sequence": True}):
            with self.subTest(fields=tuple(field)):
                frame, observation = self.text_frame()
                self.assertFalse(self.source.accept_frame(replace(frame, **field), observation, self.f.scope))
        self.assertEqual(self.source.metadata(self.f.sid)["buffered_frames"], 0)
        self.assertEqual(self.f.decoder.all_work, [])
        self.assertEqual(self.f.events, [])

    def test_merchant_system_suppressed_and_conflicting_wire_metadata_are_not_joined(self):
        self.f.start()
        for change in ({"ext": {"shop_id": "other-shop", "sender_role": "1"}},
                       {"ext": {"shop_id": "official-shop", "sender_role": "2"}},
                       {"isAutomatedSenderMessage": True}, {"isHistorySnapshot": True}, {"suppressAutoReply": True},
                       {"conversationId": "conversation-A", "bizConversationId": "different-conversation"}):
            with self.subTest(fields=tuple(change)):
                self.assertFalse(self.feed_text(**change)[1])
        self.assertEqual(self.source.metadata(self.f.sid)["buffered_frames"], 0)

    def test_text_join_cannot_change_official_server_conversation_or_wire_buyer(self):
        self.f.start()
        frame, _ = self.feed_text()
        self.f.joined(frame, message_id="different-official-server")
        self.assertFalse(self.source._contexts[self.f.sid].run.active)
        self.assertEqual(self.f.events, [])

    def test_text_without_wire_buyer_uses_only_independent_current_mst_result(self):
        self.f.start()
        frame, accepted = self.feed_text(sender=None)
        self.assertTrue(accepted)
        self.assertEqual(self.f.events, [])
        self.f.joined(frame)
        self.assertEqual(self.f.events[0][2].message.buyer_id, "buyer-A")

    def test_text_and_binary_share_buffer_capacity_and_receipt_byte_budget(self):
        self.f.start()
        self.f.decoder.limit = 0
        for _ in range(16):
            self.assertTrue(self.f.feed()[1])
            self.assertTrue(self.feed_text()[1])
        self.assertEqual(len(self.source._binary_pending), 32)
        self.assertFalse(self.feed_text()[1])
        self.assertFalse(self.source._contexts[self.f.sid].run.active)
        self.assertEqual(self.f.events, [])

    def test_text_cannot_exceed_the_byte_budget_already_held_by_binary(self):
        self.f.start()
        for _ in range(4):
            self.assertTrue(self.f.feed(b"x" * 262144)[1])
        self.assertEqual(self.source.metadata(self.f.sid)["buffered_bytes"], 1048576)
        self.assertFalse(self.feed_text()[1])
        self.assertFalse(self.source._contexts[self.f.sid].run.active)
        self.assertEqual(self.f.events, [])

    def test_text_join_original_eight_second_deadline_rejects_late_callback(self):
        self.f.start()
        frame, _ = self.feed_text()
        self.source.tick()
        call = self.f.page.calls[-1]
        self.f.now = frame.received_monotonic + 8
        self.f.respond("join", status="JOINED", event={"shop_id": "official-shop", "buyer_id": "buyer-A",
            "conversation_id": "conversation-A", "message_id": "server-A", "sequence": frame.sequence})
        self.assertEqual(self.f.events, [])
        self.assertEqual(self.source.metadata(self.f.sid)["buffered_frames"], 0)
        self.assertTrue(self.source._contexts[self.f.sid].run.active)
        call[2](self.f.raw(call, status="JOINED"))
        self.assertEqual(self.f.events, [])

    def test_scope_revocation_and_stop_cancel_both_formats_without_late_delivery(self):
        self.f.start()
        binary, _ = self.f.feed()
        self.feed_text()
        work = next(iter(self.f.decoder.work.values()))
        self.source.stop(self.f.sid, self.f.token)
        work.callback(binary, self.f.scope, fixtures.candidate())
        self.assertEqual(self.f.events, [])
        self.assertEqual(self.source.metadata(self.f.sid)["buffered_frames"], 0)
        self.f.respond("stop")
        self.assertTrue(self.source.metadata(self.f.sid)["binary_cleanup_confirmed"])

    def test_expired_text_callback_cannot_consume_a_fresh_queue_head(self):
        self.f.start()
        old, _ = self.feed_text()
        self.source.tick()
        old_call = self.f.page.calls[-1]
        self.f.now += 2
        fresh, _ = self.feed_text(message="server-B", conversationId="conversation-B", sender="buyer-B")
        self.f.now = old.received_monotonic + 8.1
        self.source.tick()
        old_call[2](self.f.raw(old_call, status="JOINED", event={"shop_id": "official-shop", "buyer_id": "buyer-A",
            "conversation_id": "conversation-A", "message_id": "server-A", "sequence": old.sequence}))
        self.assertEqual(self.f.events, [])
        self.f.respond("join", status="JOINED", event={"shop_id": "official-shop", "buyer_id": "buyer-B",
            "conversation_id": "conversation-B", "message_id": "server-B", "sequence": fresh.sequence})
        self.assertEqual([row[2].message.message_id for row in self.f.events], ["server-B"])

    def test_different_session_or_connection_scope_cannot_feed_the_owned_text_source(self):
        self.f.start()
        frame, observation = self.text_frame()
        for scope in (replace(self.f.scope, session_id="different-session"),
                      replace(self.f.scope, connection_epoch="different-connection")):
            self.assertFalse(self.source.accept_frame(frame, observation, scope))
        self.assertEqual(self.source.metadata(self.f.sid)["buffered_frames"], 0)
        self.assertEqual(self.f.events, [])

    def test_decoder_cannot_return_a_text_candidate_or_a_different_original_frame(self):
        self.f.start()
        self.f.feed()
        self.f.decoder.complete(candidate={"format": "text", "message_id": "server-A", "content": "PRIVATE_BODY"})
        self.assertFalse(self.source._contexts[self.f.sid].run.active)
        self.assertEqual(self.f.events, [])

    def test_dual_builder_rejects_implicit_format_and_cross_namespace_fields(self):
        cfg = {"shopId": "official-shop", "operatorId": "official-operator", "ownerToken": "a" * 32,
            "documentEpoch": "1234567.5", "leaseMs": 30000}
        binary = {**fixtures.candidate(), "sequence": 11}
        with self.assertRaises(ValueError):
            build_dual_join_script("join", cfg, binary)
        self.assertIn('"format": "binary"', build_dual_join_script("join", cfg, {"format": "binary", **binary}))
