"""Real Qt controller + durable SQLite recovery; fake page/model/send only."""
import unittest

from core.reception_receipts import PddReceiptStore
from core.reception_dom import normalize_account_identity
from tests import test_native_auto_reply as native
from tests.test_reception_receipt_recovery import Page
from tests import test_reception_receipts as receipt_fixtures
from ui.reception_receipt_recovery import PddReceiptRecovery


class ReceiptNativeIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        native.NativeAutoReplyTests.setUpClass()

    def setUp(self):
        self.fixture = native.NativeAutoReplyTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        f = self.fixture
        self.sid = f.a["session_id"]
        f.registry.bind_verified_identity(self.sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "official-" + self.sid, "user_id": "official-operator"})
        f.host.account_states = {self.sid: "verified"}
        self.page = Page()
        f.host.browsers[self.sid].view.owned_page = self.page
        self.store = PddReceiptStore(f.core._ledger.path, clock=lambda: f.now)
        self.recovery = PddReceiptRecovery(f.controller, store=self.store, autostart=False,
            clock=lambda: f.now, wall_clock=lambda: f.now)
        f.controller._receipt_recovery = self.recovery
        f.controller._receipt_recovery_required = True
        self.recovery.receipt_confirmed.connect(f.controller._receipt_recovered)

    def raw(self, mid):
        raw = native.snapshot(self.fixture.a, mid)
        raw["identity"]["customer_id"] = raw["identity"]["conversation_id"]
        raw["baseline"]["document_epoch"] = "1234567.5"
        # The fixture models an already verified native merchant page.
        raw.update(account_identity_verified=True, account_diagnostics=[],
                   account_state={"login_expired": False, "network_error": False})
        self.assertTrue(normalize_account_identity(raw, "pinduoduo")["verified"])
        return raw

    def submit_then_timeout(self):
        f = self.fixture
        f.controller.set_enabled(self.sid, True)
        f.controller.tick()
        f.transport.respond(self.sid, self.raw("baseline"))
        f.controller.tick()
        f.transport.respond(self.sid, self.raw("source-a"))
        f.spin(lambda: self.sid in f.controller._prepared and self.sid in f.controller._pending)
        self.source = f.controller._prepared[self.sid].job.snapshot
        f.transport.respond(self.sid, self.raw("source-a"))
        self.assertEqual(len(f.transport.sends), 1)
        self.record = self.store.list_unresolved()[0]
        self.assertEqual(self.record.state, "RESERVED")
        f.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.assertEqual(self.store.get(self.record.receipt_id).state, "SUBMITTED")
        f.now += 6
        f.controller.tick()
        f.controller.set_enabled(self.sid, False)
        self.assertEqual(f.core.status_for(self.source), "SENT_UNVERIFIED")
        self.assertTrue(f.controller.has_unverified_dispatch(self.sid))

    def recover(self):
        self.recovery.tick()
        context = self.record.context
        account = {"schema_version": 1, "platform": "pinduoduo", "account_identity_verified": True,
            "account_diagnostics": [], "identity": {"shop_id": context.shop_id, "operator_id": context.operator_id},
            "identity_sources": {key: {"kind": "window_descriptor", "global_key": "synthetic",
                "path": [key], "evidence": "synthetic owned account"} for key in ("shop_id", "operator_id")},
            "account_state": {"login_expired": False, "network_error": False}}
        identity = {"account": account, "document_epoch": "1234567.5"}
        self.page.respond(identity)
        ticket = self.recovery._work["ticket"]
        self.page.respond(receipt_fixtures.ReceiptStoreTests().envelope(ticket, context))
        self.page.respond(identity)

    def receive_history_before_send_callback(self, other_unknown=False):
        f = self.fixture
        f.controller.set_enabled(self.sid, True)
        f.controller.tick()
        f.transport.respond(self.sid, self.raw("baseline"))
        f.controller.tick()
        f.transport.respond(self.sid, self.raw("source-a"))
        f.spin(lambda: self.sid in f.controller._prepared and self.sid in f.controller._pending)
        self.source = f.controller._prepared[self.sid].job.snapshot
        f.transport.respond(self.sid, self.raw("source-a"))
        self.assertEqual(len(f.transport.sends), 1)
        self.record = self.store.list_unresolved()[0]
        context = self.record.context
        live = {"shop_id": context.shop_id, "operator_id": context.operator_id, "document_epoch": "1234567.5"}
        ticket = self.store.begin_history_read(self.record.receipt_id, live_identity=live)
        envelope = receipt_fixtures.ReceiptStoreTests().envelope(ticket, context)
        result = self.store.confirm_history(ticket, envelope, live_identity=live)
        self.assertEqual(result.status, "CONFIRMED")
        self.assertEqual(f.core.status_for(self.source), "ANSWER_PRESENT")
        if other_unknown:
            # f05fea9 起为 {reservation_id: monotonic 时间戳}（TTL 老化账）。
            f.controller._unverified_dispatches[self.sid] = {
                "different-reservation": f.controller.clock()}
        payload = dict(status="CONFIRMED", platform="pinduoduo", receipt_id=self.record.receipt_id,
            reservation_id=context.reservation_id, outgoing_message_id=result.outgoing_message_id,
            shop_id=context.shop_id, operator_id=context.operator_id, customer_id=context.customer_id,
            conversation_id=context.conversation_id, source_message_id=context.source_message_id)
        self.recovery.receipt_confirmed.emit(self.sid, payload)
        return f, payload

    def test_history_before_callback_settles_matching_reservation_without_claiming_our_send(self):
        f, payload = self.receive_history_before_send_callback()
        self.assertEqual(f.core.status_for(self.source), "ANSWER_PRESENT")
        self.assertEqual(f.core.last_outcomes[self.sid].status, "ANSWER_PRESENT")
        self.assertFalse(f.controller.has_unverified_dispatch(self.sid))
        self.assertNotIn(self.sid, f.controller._sends)
        self.assertNotIn(self.sid, f.controller._pending)
        self.assertFalse(any(row[1] == "SENT" for row in f.statuses))
        # A duplicate receipt and the old transport callback cannot send or
        # settle an unrelated reservation.
        self.recovery.receipt_confirmed.emit(self.sid, payload)
        f.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.assertEqual(len(f.transport.sends), 1)
        self.assertEqual(f.core.status_for(self.source), "ANSWER_PRESENT")

    def test_history_before_callback_preserves_another_unknown_reservation(self):
        f, _payload = self.receive_history_before_send_callback(other_unknown=True)
        self.assertEqual(f.core.last_outcomes[self.sid].status, "ANSWER_PRESENT")
        self.assertEqual(list(f.controller._unverified_dispatches[self.sid]),
                         ["different-reservation"])
        self.assertTrue(f.controller.has_unverified_dispatch(self.sid))

    def test_late_history_settles_original_without_replay_or_automatic_arm(self):
        self.submit_then_timeout()
        self.recover()
        f = self.fixture
        self.assertEqual(f.core.status_for(self.source), "ANSWER_PRESENT")
        self.assertFalse(f.controller.has_unverified_dispatch(self.sid))
        self.assertFalse(f.controller.is_enabled(self.sid))
        self.assertEqual(len(f.transport.sends), 1)
        self.assertEqual(self.store.list_unresolved(), [])
        self.assertEqual(f.statuses[-1][1], "RECEIPT_CONFIRMED")
        self.assertFalse(any(s[1] == "SENT" for s in f.statuses))
        self.recovery.tick()
        self.assertEqual(len(f.transport.sends), 1)

    def test_recovered_source_stays_deduped_and_next_inbound_can_generate(self):
        self.submit_then_timeout()
        self.recover()
        f = self.fixture
        f.transport.pending.clear()  # The cancelled fake callback is no longer live.
        f.controller.set_enabled(self.sid, True)
        f.controller.tick()
        f.transport.respond(self.sid, self.raw("source-a"))
        self.assertEqual(f.engine.await_count, 1)
        self.assertEqual(len(f.transport.sends), 1)
        f.controller.tick()
        f.transport.respond(self.sid, self.raw("source-b"))
        f.spin(lambda: f.engine.await_count == 2)
        self.assertEqual(f.core.status_for(self.source), "ANSWER_PRESENT")
        self.assertEqual(len(f.transport.sends), 1)
        f.controller.set_enabled(self.sid, False)


if __name__ == "__main__":
    unittest.main()
