"""Late receive fixtures: fake clock/socket only, no profile or platform IO."""
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core.reception_cdp_ingress import OwnedCdpPage, OwnedPageCdpIngress


def frame():
    return {"method": "Network.webSocketFrameReceived", "params": {
        "response": {"opcode": 1, "payloadData": "PRIVATE_BODY"}}}


class ExpiredReceiveTests(unittest.TestCase):
    def setUp(self):
        self.now = 100.0
        self.core = OwnedPageCdpIngress(OwnedCdpPage(
            "ws://127.0.0.1:23456/devtools/page/PRIVATE_PAGE", "PRIVATE_PAGE",
            "PRIVATE_OWNER", "PRIVATE_DOCUMENT"), clock=lambda: self.now)
        self.lease = self.core.connect()
        self.enable = self.core.outbound_network_commands()[0]

    def receive(self, raw, lease=None):
        lease = self.lease if lease is None else lease
        return self.core.receive(raw, generation=lease.generation,
                                 connection_epoch=lease.connection_epoch)

    def assert_timed_out(self):
        result = self.core.command_result(self.enable.command_id)
        self.assertEqual((result.status, result.reason), ("TIMED_OUT", "COMMAND_TIMEOUT"))
        self.assertFalse(self.core.metadata()["network_enabled"])
        self.assertEqual(self.core.pending_commands, ())
        self.assertEqual(self.core.drain(), ())
        self.assertEqual(self.core.delivery_watermark, (self.lease, 0))

    def test_late_enable_ack_reports_expiration_instead_of_unmatched(self):
        self.now += 5.01
        self.assertEqual(self.receive({"id": self.enable.command_id, "result": {}}),
                         "COMMAND_TIMEOUT")
        self.assertEqual(self.core.metadata()["reason"], "COMMAND_TIMEOUT")
        self.assert_timed_out()
        # A duplicate ACK is still unmatched; it cannot turn timeout into success.
        self.assertEqual(self.receive({"id": self.enable.command_id, "result": {}}),
                         "COMMAND_UNMATCHED")
        self.assert_timed_out()

    def test_late_frame_reports_expiration_without_queue_or_watermark_advance(self):
        self.now += 6
        self.assertEqual(self.receive(frame()), "COMMAND_TIMEOUT")
        self.assert_timed_out()
        self.assertEqual(self.receive(frame()), "NETWORK_DISABLED")
        self.assert_timed_out()

    def test_late_unrelated_or_malformed_input_does_not_mask_expiration(self):
        for raw in ({"method": "Network.responseReceived", "params": {}},
                    {"id": True, "result": {}}, "not JSON"):
            with self.subTest(raw_type=type(raw).__name__):
                self.setUp()
                self.now += 5
                self.assertEqual(self.receive(raw), "COMMAND_TIMEOUT")
                self.assertEqual(self.core.metadata()["ignored_events"], 0)
                self.assert_timed_out()

    def test_ack_before_five_seconds_is_usable_and_deadline_is_not_extended(self):
        self.now += 4.999
        self.assertEqual(self.receive({"id": self.enable.command_id, "result": {}}), "COMMAND_OK")
        self.assertTrue(self.core.metadata()["network_enabled"])
        self.assertEqual(self.receive(frame()), "TEXT_OBSERVED")
        self.assertEqual(len(self.core.drain()), 1)
        self.assertEqual(self.core.command_result(self.enable.command_id).status, "SUCCEEDED")
        self.setUp()
        self.now += 5
        self.assertEqual(self.receive({"id": self.enable.command_id, "result": {}}),
                         "COMMAND_TIMEOUT")
        self.assert_timed_out()

    def test_old_lease_receive_does_not_expire_or_consume_current_pending(self):
        old_lease = self.lease
        self.now += 1
        self.lease = self.core.connect()
        current = self.core.outbound_network_commands()[0]
        self.now += 6
        self.assertEqual(self.receive({"id": current.command_id, "result": {}}, old_lease),
                         "STALE_CONNECTION")
        self.assertEqual(self.core.pending_commands, (current.command_id,))
        self.assertIsNone(self.core.command_result(current.command_id))
        self.assertEqual(self.receive({"id": current.command_id, "result": {}}), "COMMAND_TIMEOUT")
        self.assertEqual(self.core.command_result(current.command_id).status, "TIMED_OUT")
        self.assertFalse(self.core.metadata()["network_enabled"])
        self.assertEqual(self.core.drain(), ())

    def test_any_expired_command_discards_that_receive_without_consuming_other_ack(self):
        self.now += 1
        next_id = self.core.enable_network()
        self.now += 4.1
        self.assertEqual(self.receive({"id": next_id, "result": {}}), "COMMAND_TIMEOUT")
        self.assertEqual(self.core.command_result(self.enable.command_id).status, "TIMED_OUT")
        self.assertIsNone(self.core.command_result(next_id))
        self.assertEqual(self.core.pending_commands, (next_id,))
        self.assertFalse(self.core.metadata()["network_enabled"])
        self.assertEqual(self.core.drain(), ())


class ExpiredReceiveObserverTests(unittest.TestCase):
    def test_real_owner_retires_when_late_ack_or_frame_discovers_command_timeout(self):
        from tests.test_reception_cdp_controller import SID, OK, FakeHost, FakeConfig, FakeFactory
        from ui import reception_cdp_ingress as module

        for raw_kind in ("ack", "frame", "unrelated"):
            with self.subTest(raw_kind=raw_kind), patch.object(
                    module, "account_check_script", return_value="/* fixed synthetic account */"):
                f = SimpleNamespace(now=100.0)
                host, factory = FakeHost(), FakeFactory()
                observer = module.OwnedPageCdpObserver(host, SID, FakeConfig(),
                    socket_factory=factory, clock=lambda: f.now)
                try:
                    observer.tick()
                    host.page.requests[-1][1](OK)
                    socket = factory.sockets[-1]
                    socket.connected.emit()
                    core = observer._context["core"]
                    command_id = socket.sent[-1]["id"]
                    received = []
                    observer.parsed_frame.connect(lambda *args: received.append(args))
                    raw = ({"id": command_id, "result": {}} if raw_kind == "ack" else
                           frame() if raw_kind == "frame" else
                           {"method": "Network.responseReceived", "params": {}})
                    f.now += 5.01
                    socket.textMessageReceived.emit(json.dumps(raw))
                    self.assertIsNone(observer._context)
                    self.assertEqual(socket.closed, 1)
                    self.assertEqual(core.command_result(command_id).status, "TIMED_OUT")
                    self.assertFalse(core.metadata()["network_enabled"])
                    self.assertEqual(core.drain(), ())
                    self.assertEqual(received, [])
                    self.assertEqual(observer.metadata()["reason"], "COMMAND_TIMEOUT")
                    host.sender.assert_not_called()
                    host.engine.assert_not_called()
                finally:
                    observer.dispose()


if __name__ == "__main__":
    unittest.main()
