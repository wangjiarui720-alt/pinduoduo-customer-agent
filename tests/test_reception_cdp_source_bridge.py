"""Real protocol watermarks and Qt signal lifecycle; no browser/network."""
import json
import unittest
from unittest.mock import patch

from tests.test_reception_cdp_controller import SID, OK, FakeHost, FakeConfig, FakeFactory, wire
from ui import reception_cdp_ingress as cdp


class CdpSourceBridgeTests(unittest.TestCase):
    def setUp(self):
        self.host, self.factory = FakeHost(), FakeFactory()
        self.patch = patch.object(cdp, "account_check_script", return_value="/* fixed account metadata */")
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.observer = cdp.OwnedPageCdpObserver(self.host, SID, FakeConfig(),
            socket_factory=self.factory, clock=lambda: 100.0)
        self.addCleanup(self.observer.dispose)

    def open(self, acknowledge=True):
        self.observer.tick()
        self.host.page.requests[-1][1](OK)
        socket = self.factory.sockets[-1]
        socket.connected.emit()
        if acknowledge:
            socket.textMessageReceived.emit(json.dumps({"id": 1, "result": {}}))
        return socket

    def test_watermark_includes_detached_unparsed_account_batches(self):
        socket = self.open()
        lease, sequence = self.observer.transport_watermark()
        self.assertEqual(sequence, 0)
        delivered = []
        self.observer.parsed_frame.connect(lambda *row: delivered.append(row))
        socket.textMessageReceived.emit(wire("PRIVATE_FIRST"))
        first_check = self.host.page.requests[-1][1]
        socket.textMessageReceived.emit(wire("PRIVATE_SECOND"))
        self.assertEqual(delivered, [])
        self.assertEqual(self.observer.transport_watermark(), (lease, 2))
        first_check(OK)
        self.assertEqual([row[0].sequence for row in delivered], [1])
        frame, observation, scope = delivered[0]
        self.assertEqual(frame.lease, lease)
        self.assertEqual(observation.platform_message_id, "PRIVATE_FIRST")
        self.assertEqual(scope.connection_epoch, lease.connection_epoch)
        self.assertEqual(scope.document_epoch, lease.document_epoch)
        self.assertEqual(self.observer.transport_watermark(), (lease, 2))
        self.host.page.requests[-1][1](OK)
        self.assertEqual([row[0].sequence for row in delivered], [1, 2])
        self.assertIs(observation.can_schedule, False)

    def test_unacknowledged_or_revoked_transport_has_no_usable_watermark(self):
        with self.assertRaises(ValueError):
            self.observer.transport_watermark()
        socket = self.open(acknowledge=False)
        with self.assertRaises(ValueError):
            self.observer.transport_watermark()
        socket.textMessageReceived.emit(json.dumps({"id": 1, "result": {}}))
        self.assertEqual(self.observer.transport_watermark()[1], 0)
        self.host.registry.session["shop_id"] = "PRIVATE_DIFFERENT_SHOP"
        with self.assertRaises(ValueError):
            self.observer.transport_watermark()

    def test_reconnect_changes_lease_and_resets_receipt_sequence(self):
        socket = self.open()
        socket.textMessageReceived.emit(wire())
        old_lease, old_sequence = self.observer.transport_watermark()
        self.assertEqual(old_sequence, 1)
        old_core = self.observer._context["core"]
        self.observer._retire("EXPLICIT_PAUSE")
        self.assertEqual(old_core.delivery_watermark, (None, 1))
        with self.assertRaises(AttributeError):
            old_core.delivery_watermark = (old_lease, 999)
        self.open()
        new_lease, new_sequence = self.observer.transport_watermark()
        self.assertNotEqual(new_lease, old_lease)
        self.assertEqual(new_sequence, 0)

    def test_legacy_observer_revocation_suppresses_new_private_frame_signal(self):
        socket = self.open()
        delivered = []
        self.observer.parsed_frame.connect(lambda *row: delivered.append(row))
        self.observer.observation.connect(lambda _: self.host.registry.session.update(shop_id="PRIVATE_CHANGED"))
        socket.textMessageReceived.emit(wire())
        self.host.page.requests[-1][1](OK)
        self.assertEqual(delivered, [])
        self.assertEqual(socket.closed, 1)
        self.host.sender.assert_not_called()
        self.host.engine.assert_not_called()


if __name__ == "__main__":
    unittest.main()
