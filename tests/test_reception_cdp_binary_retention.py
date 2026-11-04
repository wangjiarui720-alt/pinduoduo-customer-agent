"""Pure opt-in CDP byte retention; synthetic input, no socket or business IO."""
import base64
from dataclasses import FrozenInstanceError
import json
import unittest

from core.reception_cdp_ingress import MAX_FRAME_BYTES, OwnedPageCdpIngress
from tests.test_reception_cdp_ingress import page, event


def binary(data=b"PRIVATE_BINARY_BODY", opcode=2):
    return event(base64.b64encode(data).decode("ascii"), opcode=opcode)


class OwnedCdpBinaryRetentionTests(unittest.TestCase):
    def make_core(self, **options):
        self.now = 100.0
        core = OwnedPageCdpIngress(page(), clock=lambda: self.now, **options)
        lease = core.connect()
        command = core.outbound_network_commands()[0]
        core.receive({"id": command.command_id, "result": {}}, generation=lease.generation,
                     connection_epoch=lease.connection_epoch)
        return core, lease

    def feed(self, core, lease, raw):
        return core.receive(raw, generation=lease.generation, connection_epoch=lease.connection_epoch)

    def test_private_bytes_keep_original_lease_sequence_and_receipt_time_without_public_values(self):
        core, lease = self.make_core(retain_binary_payload=True)
        self.feed(core, lease, event("PRIVATE_TEXT"))
        self.now = 101.25
        self.assertEqual(self.feed(core, lease, binary()), "BINARY_UNVERIFIED")
        self.now = 104
        text, frame = core.drain()
        self.assertIs(frame.lease, lease)
        self.assertEqual((text.sequence, frame.sequence, frame.received_monotonic), (1, 2, 101.25))
        self.assertEqual(core.delivery_watermark, (lease, 2))
        self.assertEqual((frame.status, frame.reason, frame.binary_payload, frame.payload),
                         ("DIAGNOSTIC", "BINARY_UNVERIFIED", b"PRIVATE_BINARY_BODY", ""))
        self.assertEqual(text.binary_payload, b"")
        self.assertIs(frame.can_schedule, False)
        self.assertIs(frame.live_proven, False)
        self.assertIsNone(frame.history)
        self.assertNotIn("PRIVATE", repr(frame))
        self.assertNotIn("PRIVATE", json.dumps(frame.metadata()))
        self.assertNotIn("binary_payload", frame.metadata())
        with self.assertRaises(FrozenInstanceError):
            frame.binary_payload = b"changed"

    def test_default_discards_binary_and_flag_is_strict_boolean(self):
        core, lease = self.make_core()
        self.assertEqual(self.feed(core, lease, binary()), "BINARY_UNVERIFIED")
        frame = core.drain()[0]
        self.assertEqual((frame.binary_payload, frame.payload, frame.payload_bytes), (b"", "", 19))
        for value in (None, 0, 1, "true", [], {}):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "^owned_cdp_binary_retention_must_be_bool$"):
                self.make_core(retain_binary_payload=value)

    def test_only_opcode_two_retains_bytes_and_invalid_or_oversize_never_does(self):
        core, lease = self.make_core(retain_binary_payload=True)
        for opcode in (0, 8, 9, 10, 15):
            self.feed(core, lease, binary(opcode=opcode))
        self.feed(core, lease, event("not base64", opcode=2))
        self.feed(core, lease, binary(b"x" * (MAX_FRAME_BYTES + 1)))
        self.feed(core, lease, event("YWJj", opcode=True))
        self.assertTrue(all(frame.binary_payload == b"" for frame in core.drain()))
        self.feed(core, lease, binary(b"x" * MAX_FRAME_BYTES))
        frame = core.drain()[0]
        self.assertEqual(len(frame.binary_payload), MAX_FRAME_BYTES)
        self.assertEqual(frame.payload_bytes, MAX_FRAME_BYTES)

    def test_same_count_and_decoded_byte_budgets_include_private_payload(self):
        core, lease = self.make_core(retain_binary_payload=True, max_queue=2, max_queue_bytes=5)
        self.assertEqual(self.feed(core, lease, binary(b"abc")), "BINARY_UNVERIFIED")
        self.assertEqual(self.feed(core, lease, binary(b"def")), "QUEUE_SATURATED")
        self.assertEqual(self.feed(core, lease, binary(b"de")), "BINARY_UNVERIFIED")
        self.assertEqual(self.feed(core, lease, binary(b"")), "QUEUE_SATURATED")
        self.assertEqual((core.metadata()["queued_frames"], core.metadata()["queued_payload_bytes"]), (2, 5))
        self.assertEqual([frame.binary_payload for frame in core.drain()], [b"abc", b"de"])
        self.assertEqual(core.metadata()["queued_payload_bytes"], 0)
        self.assertEqual(core.delivery_watermark, (lease, 4))

    def test_reconnect_and_disabled_network_cannot_retain_under_old_lease(self):
        core, old = self.make_core(retain_binary_payload=True)
        self.feed(core, old, binary())
        core.disconnect()
        lease = core.connect()
        self.assertEqual(self.feed(core, old, binary()), "STALE_CONNECTION")
        self.assertEqual(core.drain(), ())
        self.assertEqual(core.delivery_watermark, (lease, 0))
        core.disable_network()
        self.assertEqual(self.feed(core, lease, binary()), "NETWORK_DISABLED")
        self.assertEqual(core.drain(), ())

    def test_child_session_frames_and_acks_never_enter_parent_private_stream(self):
        core, lease = self.make_core(retain_binary_payload=True)
        for session_id in ("PRIVATE_CHILD", "", False, [], {}):
            raw = binary()
            raw["sessionId"] = session_id
            self.assertEqual(self.feed(core, lease, raw), "EVENT_IGNORED")
        core.disconnect()
        lease = core.connect()
        command = core.outbound_network_commands()[0]
        self.assertEqual(self.feed(core, lease, {"id": command.command_id, "result": {}, "sessionId": "PRIVATE_CHILD"}), "EVENT_IGNORED")
        self.assertIn(command.command_id, core.pending_commands)
        self.assertFalse(core.metadata()["network_enabled"])
        self.assertEqual(core.delivery_watermark, (lease, 0))

    def test_expired_enable_ack_or_frame_does_not_retain_payload(self):
        core, lease = self.make_core(retain_binary_payload=True)
        core.disconnect()
        lease = core.connect()
        self.now += 5
        self.assertEqual(self.feed(core, lease, binary()), "COMMAND_TIMEOUT")
        self.assertEqual(core.drain(), ())
        self.assertEqual(core.delivery_watermark, (lease, 0))
        self.assertFalse(core.metadata()["network_enabled"])


if __name__ == "__main__":
    unittest.main()
