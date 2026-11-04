"""Pure protocol fixtures: no socket, debug port, page, model or database."""
import base64
from dataclasses import FrozenInstanceError, replace
import json
import unittest

from core.reception_cdp_ingress import (MAX_FRAME_BYTES, MAX_WIRE_BYTES, CdpNetworkCommand,
    OwnedCdpPage, OwnedPageCdpIngress, validate_owned_endpoint)


def page(**changes):
    values = dict(endpoint="ws://127.0.0.1:23456/devtools/page/PRIVATE_PAGE_ID",
        devtools_id="PRIVATE_PAGE_ID", owner_epoch="PRIVATE_OWNER", document_epoch="PRIVATE_DOCUMENT")
    values.update(changes)
    return OwnedCdpPage(**values)


def event(text="PRIVATE_CUSTOMER_BODY", *, opcode=1, **changes):
    response = {"opcode": opcode, "payloadData": text}
    response.update(changes)
    return {"method": "Network.webSocketFrameReceived", "params": {
        "requestId": "PRIVATE_REQUEST_ID", "timestamp": 1234.0, "response": response}}


class FakeTransport:
    def __init__(self, fail=False):
        self.messages, self.closed, self.fail = [], 0, fail

    def send_text(self, value):
        if self.fail:
            raise RuntimeError("PRIVATE_EXCEPTION_URL_TOKEN")
        self.messages.append(json.loads(value))

    def close(self):
        self.closed += 1


class OwnedCdpIngressTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.core = OwnedPageCdpIngress(page(), clock=lambda: self.now)
        self.lease = self.core.connect()

    def feed(self, raw, *, core=None, lease=None):
        core = self.core if core is None else core
        lease = self.lease if lease is None else lease
        return core.receive(raw, generation=lease.generation, connection_epoch=lease.connection_epoch)

    def ack_enable(self):
        command = self.core.outbound_network_commands()[0]
        self.assertEqual(command.method, "Network.enable")
        self.feed({"id": command.command_id, "result": {}})
        return command

    def test_endpoint_requires_exact_loopback_port_and_held_devtools_id(self):
        self.assertTrue(validate_owned_endpoint(page().endpoint, page().devtools_id))
        invalid = ("ws://localhost:23456/devtools/page/PRIVATE_PAGE_ID",
            "ws://127.0.0.2:23456/devtools/page/PRIVATE_PAGE_ID",
            "wss://127.0.0.1:23456/devtools/page/PRIVATE_PAGE_ID",
            "http://127.0.0.1:23456/json", "ws://127.0.0.1:23456/devtools/browser/PRIVATE_PAGE_ID",
            "ws://127.0.0.1:23456/devtools/page/OTHER_PAGE",
            "ws://127.0.0.1:23456/devtools/page/PRIVATE_PAGE_ID?token=PRIVATE_TOKEN",
            "ws://127.0.0.1:23456/devtools/page/PRIVATE_PAGE_ID#PRIVATE_FRAGMENT",
            "ws://user:password@127.0.0.1:23456/devtools/page/PRIVATE_PAGE_ID",
            "ws://127.0.0.1:0/devtools/page/PRIVATE_PAGE_ID",
            "ws://127.0.0.1:65536/devtools/page/PRIVATE_PAGE_ID",
            "ws://127.0.0.1:023456/devtools/page/PRIVATE_PAGE_ID",
            " ws://127.0.0.1:23456/devtools/page/PRIVATE_PAGE_ID")
        for value in invalid:
            with self.subTest(endpoint=value):
                self.assertFalse(validate_owned_endpoint(value, "PRIVATE_PAGE_ID"))
                with self.assertRaisesRegex(ValueError, "^owned_cdp_endpoint_invalid$"):
                    page(endpoint=value)
        for opaque in ("", " ", "PRIVATE\nSCOPE", "x" * 257, True):
            with self.assertRaisesRegex(ValueError, "^owned_cdp_scope_invalid$"):
                page(owner_epoch=opaque)
        self.assertFalse(validate_owned_endpoint(page().endpoint, "PRIVATE_PAGE_ID/OTHER"))

    def test_commands_and_events_interleave_without_a_blocking_response_reader(self):
        enable = self.core.outbound_network_commands()[0]
        self.assertEqual(enable.to_wire(), {"id": enable.command_id, "method": "Network.enable", "params": {}})
        self.assertEqual(self.feed(event("PRIVATE_FIRST")), "TEXT_OBSERVED")
        self.assertEqual(self.feed({"id": enable.command_id, "result": {}}), "COMMAND_OK")
        self.assertEqual(self.feed(event("PRIVATE_SECOND")), "TEXT_OBSERVED")
        frames = self.core.drain()
        self.assertEqual([frame.payload for frame in frames], ["PRIVATE_FIRST", "PRIVATE_SECOND"])
        self.assertEqual([frame.sequence for frame in frames], [1, 2])
        self.assertEqual(self.core.command_result(enable.command_id).status, "SUCCEEDED")
        self.assertTrue(self.core.metadata()["network_enabled"])
        self.assertEqual(self.core.pending_commands, ())

    def test_only_payload_data_text_is_observed_and_binary_never_returns_payload(self):
        self.ack_enable()
        old_field = event()
        old_field["params"]["response"] = {"opcode": 1, "data": "PRIVATE_LEGACY_BODY"}
        self.assertEqual(self.feed(old_field), "FRAME_INVALID")
        self.assertEqual(self.feed(event(base64.b64encode(b"PRIVATE_BINARY_BODY").decode(), opcode=2)), "BINARY_UNVERIFIED")
        self.assertEqual(self.feed(event("not base64", opcode=2)), "BINARY_INVALID")
        self.assertEqual(self.feed(event("", opcode=9)), "BINARY_UNVERIFIED")
        self.assertEqual(self.feed(event("PRIVATE_TEXT")), "TEXT_OBSERVED")
        frames = self.core.drain()
        self.assertTrue(all(frame.payload == "" for frame in frames[:-1]))
        self.assertEqual(frames[-1].payload, "PRIVATE_TEXT")
        self.assertTrue(all(frame.history is None and frame.can_schedule is False and frame.live_proven is False for frame in frames))

    def test_frame_utf8_and_decoded_binary_limits_cannot_be_bypassed_by_unicode(self):
        self.ack_enable()
        self.assertEqual(self.feed(event("a" * MAX_FRAME_BYTES)), "TEXT_OBSERVED")
        self.core.drain()
        self.assertEqual(self.feed(event("😀" * (MAX_FRAME_BYTES // 4 + 1))), "FRAME_OVERSIZE")
        self.assertEqual(self.feed(event("\ud800")), "MESSAGE_INVALID")
        exact = base64.b64encode(b"x" * MAX_FRAME_BYTES).decode()
        self.assertEqual(self.feed(event(exact, opcode=2)), "BINARY_UNVERIFIED")
        self.assertEqual(self.core.drain()[-1].payload_bytes, MAX_FRAME_BYTES)
        oversized = base64.b64encode(b"x" * (MAX_FRAME_BYTES + 1)).decode()
        self.assertEqual(self.feed(event(oversized, opcode=2)), "FRAME_OVERSIZE")

    def test_queue_has_count_and_byte_limits_and_drops_never_become_new_messages(self):
        core = OwnedPageCdpIngress(page(), max_queue=2, max_queue_bytes=5, clock=lambda: self.now)
        lease = core.connect()
        self.assertEqual(self.feed(event("abc"), core=core, lease=lease), "TEXT_OBSERVED")
        self.assertEqual(self.feed(event("def"), core=core, lease=lease), "QUEUE_SATURATED")
        self.assertEqual(self.feed(event("de"), core=core, lease=lease), "TEXT_OBSERVED")
        self.assertEqual(self.feed(event(""), core=core, lease=lease), "QUEUE_SATURATED")
        metadata = core.metadata()
        self.assertEqual((metadata["queued_frames"], metadata["queued_payload_bytes"], metadata["dropped_frames"]), (2, 5, 2))
        self.assertFalse(metadata["live_proven"])
        self.assertEqual([value.payload for value in core.drain()], ["abc", "de"])
        self.assertEqual(core.metadata()["queued_payload_bytes"], 0)
        self.assertEqual(self.feed(event("abc"), core=core, lease=lease), "TEXT_OBSERVED")
        self.assertFalse(core.drain()[0].can_schedule)

    def test_disconnect_reconnect_and_rebind_replace_all_epochs_and_cancel_pending(self):
        first_command = self.core.outbound_network_commands()[0]
        self.feed(event())
        self.core.disconnect()
        self.assertIsNone(self.core.lease)
        self.assertEqual(self.core.drain(), ())
        self.assertEqual(self.core.command_result(first_command.command_id).status, "CANCELLED")
        second = self.core.connect()
        second_command = self.core.outbound_network_commands()[0]
        self.assertGreater(second.generation, self.lease.generation)
        self.assertNotEqual(second.connection_epoch, self.lease.connection_epoch)
        self.assertNotEqual(first_command.command_id, second_command.command_id)
        self.assertEqual(self.feed(event()), "STALE_CONNECTION")
        self.assertEqual(self.feed({"id": first_command.command_id, "result": {}}), "STALE_CONNECTION")
        self.assertIsNone(self.core.command_result(second_command.command_id))
        self.assertEqual(self.core.drain(), ())
        self.core.rebind(page(document_epoch="PRIVATE_NEW_DOCUMENT"))
        third = self.core.connect()
        self.assertEqual(third.document_epoch, "PRIVATE_NEW_DOCUMENT")
        self.assertGreater(third.generation, second.generation)
        self.assertEqual(self.feed(event(), lease=second), "STALE_CONNECTION")
        self.assertEqual(self.feed(event(), lease=third), "TEXT_OBSERVED")

    def test_command_timeout_error_unknown_reply_and_pending_limits_are_fixed(self):
        command = self.core.outbound_network_commands()[0]
        self.now += 5
        self.assertEqual(self.core.expire_commands()[0].status, "TIMED_OUT")
        self.assertEqual(self.feed({"id": command.command_id, "result": {}}), "COMMAND_UNMATCHED")
        self.assertEqual(self.feed(event()), "NETWORK_DISABLED")
        next_id = self.core.enable_network()
        self.assertEqual(self.feed({"id": next_id, "error": {"code": -32000, "message": "PRIVATE_CREDENTIAL_URL"}}), "COMMAND_ERROR")
        result = self.core.command_result(next_id)
        self.assertEqual((result.status, result.error_code), ("FAILED", -32000))
        self.assertNotIn("PRIVATE_", repr(result))
        self.assertEqual(self.feed(event()), "NETWORK_DISABLED")
        core = OwnedPageCdpIngress(page(), max_pending=1)
        lease = core.connect()
        with self.assertRaisesRegex(RuntimeError, "^owned_cdp_command_limit$"):
            core.disable_network()
        self.assertEqual(len(core.pending_commands), 1)
        self.assertEqual(self.feed(event(), core=core, lease=lease), "NETWORK_DISABLED")
        self.assertEqual(self.feed({"id": 1, "result": {}}, core=core, lease=lease), "COMMAND_OK")
        self.assertFalse(core.metadata()["network_enabled"])
        self.assertEqual(self.feed(event(), core=core, lease=lease), "NETWORK_DISABLED")

    def test_out_of_order_control_replies_cannot_undo_the_latest_disable(self):
        old_enable = self.core.outbound_network_commands()[0]
        disable_id = self.core.disable_network()
        self.assertEqual(self.feed({"id": disable_id, "result": {}}), "COMMAND_OK")
        self.assertEqual(self.feed({"id": old_enable.command_id, "result": {}}), "COMMAND_OK")
        self.assertFalse(self.core.metadata()["network_enabled"])
        self.assertEqual(self.feed(event()), "NETWORK_DISABLED")
        old_disable = self.core.disable_network()
        latest_enable = self.core.enable_network()
        self.feed({"id": old_disable, "result": {}})
        self.assertEqual(self.feed(event()), "TEXT_OBSERVED")
        self.feed({"id": latest_enable, "result": {}})
        self.assertTrue(self.core.metadata()["network_enabled"])

    def test_malformed_duplicate_json_and_unrelated_network_metadata_are_not_exported(self):
        self.ack_enable()
        for value in (None, [], b"PRIVATE_BINARY_JSON", {"id": True, "result": {}},
                      {"id": 1, "method": "Network.webSocketFrameReceived"},
                      {"method": True}, '{"method":"x","method":"PRIVATE_METHOD"}',
                      {"method": "Network.webSocketFrameReceived", "params": {"response": {"opcode": True, "payloadData": "x"}}}):
            with self.subTest(kind=type(value).__name__):
                self.assertIn(self.feed(value), {"MESSAGE_INVALID", "FRAME_INVALID"})
        self.assertEqual(self.feed(" " * (MAX_WIRE_BYTES + 1)), "MESSAGE_OVERSIZE")
        self.assertEqual(self.feed({"method": "Network.webSocketHandshakeResponseReceived", "params": {
            "url": "PRIVATE_URL", "headers": {"Cookie": "PRIVATE_COOKIE"}}}), "EVENT_IGNORED")
        for frame in self.core.drain():
            self.assertEqual(frame.payload, "")
        self.assertNotIn("PRIVATE_", json.dumps(self.core.metadata()))

    def test_transport_is_explicit_injected_only_and_dispatch_failure_retires_connection(self):
        transport = FakeTransport()
        core = OwnedPageCdpIngress(page(), transport=transport)
        lease = core.connect()
        self.assertEqual(transport.messages, [])
        self.assertEqual(core.flush_commands(), 1)
        self.assertEqual(transport.messages, [{"id": 1, "method": "Network.enable", "params": {}}])
        core.receive({"id": 1, "result": {}}, generation=lease.generation, connection_epoch=lease.connection_epoch)
        core.disable_network()
        self.assertEqual(core.flush_commands(), 1)
        self.assertEqual(transport.messages[-1]["method"], "Network.disable")
        core.disconnect()
        self.assertEqual(transport.closed, 1)
        broken = OwnedPageCdpIngress(page(), transport=FakeTransport(fail=True))
        broken.connect()
        self.assertEqual(broken.flush_commands(), 0)
        self.assertFalse(broken.metadata()["connected"])
        self.assertEqual(broken.metadata()["reason"], "TRANSPORT_SEND_FAILED")
        self.assertFalse(broken.metadata()["can_schedule"])

    def test_envelopes_are_immutable_and_repr_metadata_never_export_payload_or_scope(self):
        self.ack_enable()
        self.feed(json.dumps(event()))
        envelope = self.core.drain()[0]
        self.assertEqual(envelope.payload, "PRIVATE_CUSTOMER_BODY")
        with self.assertRaises(FrozenInstanceError):
            envelope.payload = "OTHER"
        with self.assertRaises(FrozenInstanceError):
            envelope.lease.owner_epoch = "OTHER"
        text = repr(page()) + repr(self.lease) + repr(self.core) + repr(envelope)
        text += json.dumps(envelope.metadata()) + json.dumps(self.core.metadata())
        self.assertNotIn("PRIVATE_", text)
        self.assertNotIn("ws://", text)
        self.assertEqual(envelope.metadata()["payload_bytes"], len("PRIVATE_CUSTOMER_BODY".encode()))
        self.assertFalse(envelope.metadata()["history_known"])
        with self.assertRaisesRegex(ValueError, "^cdp_command_invalid$"):
            CdpNetworkCommand(1, "Network.getCookies", self.lease).to_wire()
        with self.assertRaisesRegex(ValueError, "^cdp_command_invalid$"):
            CdpNetworkCommand(1, {}, self.lease).to_wire()

    def test_invalid_limits_and_stale_or_forged_callbacks_never_mutate_queued_events(self):
        for changes in ({"max_queue": True}, {"max_queue": 1025}, {"max_queue_bytes": 0},
                        {"max_pending": 65}, {"command_timeout": True}, {"command_timeout": float("nan")}):
            with self.assertRaisesRegex(ValueError, "^owned_cdp_limits_invalid$"):
                OwnedPageCdpIngress(page(), **changes)
        self.feed(event("PRIVATE_FIRST"))
        for lease in (replace(self.lease, generation=True), replace(self.lease, connection_epoch="PRIVATE_WRONG_EPOCH")):
            self.assertEqual(self.feed(event("PRIVATE_STALE"), lease=lease), "STALE_CONNECTION")
        self.assertEqual([frame.payload for frame in self.core.drain()], ["PRIVATE_FIRST"])
        self.assertEqual(self.core.metadata()["stale_messages"], 2)


if __name__ == "__main__":
    unittest.main()
