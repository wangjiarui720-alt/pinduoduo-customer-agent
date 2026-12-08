"""Real Qt controller + durable SQLite recovery; fake page/model/send only."""
from dataclasses import replace
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.reception_receipts import PddReceiptStore, receipt_message_key
from core.reception_dom import normalize_account_identity
from tests import test_native_auto_reply as native
from tests.test_reception_receipt_recovery import Page
from tests import test_reception_receipts as receipt_fixtures
from ui.reception_auto_reply import OwnedPageTransport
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

    def queue_first_send(self, *, owned=False):
        f = self.fixture
        f.controller.set_enabled(self.sid, True)
        f.controller.tick()
        f.transport.respond(self.sid, self.raw("baseline"))
        f.controller.tick()
        f.transport.respond(self.sid, self.raw("source-a"))
        f.spin(lambda: self.sid in f.controller._prepared and self.sid in f.controller._pending)
        self.source = f.controller._prepared[self.sid].job.snapshot
        if owned:
            transport = Mock(spec=OwnedPageTransport)
            transport.send.side_effect = lambda *args, **_kwargs: f.transport.send(*args)
            f.controller.transport = transport
        f.transport.respond(self.sid, self.raw("source-a"))
        self.assertEqual(len(f.transport.sends), 1)
        state = f.controller._sends[self.sid]
        self.record = self.store.get(state["receipt_id"])
        self.assertEqual(self.record.state, "RESERVED")

    def submit_then_timeout(self):
        self.queue_first_send()
        f = self.fixture
        f.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.assertEqual(self.store.get(self.record.receipt_id).state, "SUBMITTED")
        f.now += 6
        f.controller.tick()
        f.controller.set_enabled(self.sid, False)
        self.assertEqual(f.core.status_for(self.source), "SENT_UNVERIFIED")
        self.assertTrue(f.controller.has_unverified_dispatch(self.sid))

    def test_bound_native_no_input_result_is_persisted_for_only_its_reservation(self):
        self.queue_first_send(owned=True)
        f = self.fixture
        f.transport.respond(self.sid, {"status": "BLOCKED", "submitted": False,
            "verified_not_sent": True, "side_effect_started": False,
            "diagnostics": ["SEND_NATIVE_CANCELLED"]}, "send")
        self.assertEqual(f.core.status_for(self.source), "CANCELLED")
        self.assertEqual(self.store.get(self.record.receipt_id).state, "CANCELLED")
        with self.store._connection() as db:
            proof = db.execute("SELECT receipt_id,reservation_id,evidence_digest "
                               "FROM reception_pdd_not_sent_receipts_v1").fetchone()
        self.assertEqual(tuple(proof), (self.record.receipt_id, self.record.context.reservation_id, None))
        self.assertEqual(len(f.transport.sends), 1)

    def recover(self, *, source_only=False):
        self.recovery.tick()
        context = self.record.context
        identity = self.identity_for(context)
        self.page.respond(identity)
        ticket = self.recovery._work["ticket"]
        fixture = receipt_fixtures.ReceiptStoreTests()
        rows = fixture.rows(context)[1:] if source_only else None
        self.page.respond(fixture.envelope(ticket, context, rows))
        self.page.respond(identity)

    @staticmethod
    def identity_for(context):
        account = {"schema_version": 1, "platform": "pinduoduo", "account_identity_verified": True,
            "account_diagnostics": [], "identity": {"shop_id": context.shop_id, "operator_id": context.operator_id},
            "identity_sources": {key: {"kind": "window_descriptor", "global_key": "synthetic",
                "path": [key], "evidence": "synthetic owned account"} for key in ("shop_id", "operator_id")},
            "account_state": {"login_expired": False, "network_error": False}}
        return {"account": account, "document_epoch": "1234567.5"}

    def add_historical_receipt(self):
        f = self.fixture
        legacy = f.registry.create("pinduoduo", "Synthetic existing receipt")
        legacy_sid = legacy["session_id"]
        legacy_shop = "older-synthetic-shop"
        f.registry.bind_verified_identity(legacy_sid, {"success": True, "platform": "pinduoduo",
            "shop_id": legacy_shop, "user_id": "operator-a"})
        legacy_browser = native.FakeBrowser(f.registry.get(legacy_sid))
        legacy_page = legacy_browser.view.owned_page = Page()
        f.host.browsers[legacy_sid] = legacy_browser
        f.host.account_states[legacy_sid] = "verified"
        f.host.page_states[legacy_sid] = ("ready", "")
        records = receipt_fixtures.ReceiptStoreTests()
        records.path, records.now = f.core._ledger.path, f.now
        context = records.context(source="previous-source")
        key = receipt_message_key(platform="pinduoduo", shop_id=legacy_shop, customer_id=context.customer_id,
            conversation_id=context.conversation_id, source_message_id=context.source_message_id)
        context = replace(context, message_key=key, shop_id=legacy_shop)
        records.ledger(context)
        previous = self.store.save_before_send(context)
        self.store.mark_submitted(previous.receipt_id, submitted_at=f.now)
        return legacy_sid, legacy_page, records, context

    def test_recent_owned_submission_starts_while_previous_store_history_is_waiting(self):
        f = self.fixture
        self.queue_first_send(owned=True)
        legacy_sid, legacy_page, records, context = self.add_historical_receipt()
        self.recovery.tick()
        legacy_page.respond(self.identity_for(context))
        old_ticket = self.recovery._work["ticket"]
        f.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True,
                                      "input_method": "owned_qt_enter_v1"}, "send")
        self.recovery.tick()
        self.assertEqual(self.recovery._work["sid"], self.sid)

        legacy_page.respond(records.envelope(old_ticket, context))
        self.assertEqual(records.status(context), "SENT_UNVERIFIED")
        self.recover()
        self.assertEqual(f.core.status_for(self.source), "ANSWER_PRESENT")
        self.assertEqual(len(f.transport.sends), 1)
        f.now += 11
        self.recovery.tick()
        self.assertEqual(self.recovery._work["sid"], legacy_sid)

    def test_recent_submission_starts_while_previous_final_identity_is_waiting(self):
        f = self.fixture
        self.queue_first_send(owned=True)
        legacy_sid, legacy_page, records, context = self.add_historical_receipt()
        self.recovery.tick()
        identity = self.identity_for(context)
        legacy_page.respond(identity)
        ticket = self.recovery._work["ticket"]
        legacy_page.respond(records.envelope(ticket, context))
        self.assertEqual(self.recovery._work["phase"], "final_identity")
        self.assertTrue(self.recovery._work["waiting"])

        f.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True,
                                      "input_method": "owned_qt_enter_v1"}, "send")
        self.recovery.tick()
        self.assertEqual(self.recovery._work["sid"], self.sid)
        legacy_page.respond(identity)
        self.assertEqual(records.status(context), "SENT_UNVERIFIED")
        self.recover()
        self.assertEqual(f.core.status_for(self.source), "ANSWER_PRESENT")
        self.assertEqual(len(f.transport.sends), 1)

        f.now += 11
        self.recovery.tick()
        self.assertEqual(self.recovery._work["sid"], legacy_sid)

    def test_recent_submission_does_not_interrupt_started_history_reconciliation(self):
        f = self.fixture
        self.queue_first_send(owned=True)
        legacy_sid, legacy_page, records, context = self.add_historical_receipt()
        self.recovery.tick()
        identity = self.identity_for(context)
        legacy_page.respond(identity)
        ticket = self.recovery._work["ticket"]
        legacy_page.respond(records.envelope(ticket, context))
        f.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True,
                                      "input_method": "owned_qt_enter_v1"}, "send")
        confirm = self.store.confirm_history

        def confirm_with_tick(*args, **kwargs):
            self.assertFalse(self.recovery._work["waiting"])
            self.recovery.tick()
            self.assertEqual(self.recovery._work["sid"], legacy_sid)
            return confirm(*args, **kwargs)

        with patch.object(self.store, "confirm_history", side_effect=confirm_with_tick):
            legacy_page.respond(identity)
        self.assertEqual(records.status(context), "ANSWER_PRESENT")
        self.recover()
        self.assertEqual(f.core.status_for(self.source), "ANSWER_PRESENT")
        self.assertEqual(len(f.transport.sends), 1)

    def test_historical_read_gets_its_turn_after_two_consecutive_current_reads(self):
        f = self.fixture
        self.queue_first_send(owned=True)
        legacy_sid, legacy_page, records, context = self.add_historical_receipt()
        f.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True,
                                      "input_method": "owned_qt_enter_v1"}, "send")
        self.recovery._submitted_streak = 2
        self.recovery.tick()
        self.assertEqual(self.recovery._work["sid"], legacy_sid)
        identity = self.identity_for(context)
        legacy_page.respond(identity)
        self.recovery.tick()
        self.assertEqual(self.recovery._work["sid"], legacy_sid)
        ticket = self.recovery._work["ticket"]
        legacy_page.respond(records.envelope(ticket, context))
        legacy_page.respond(identity)
        self.assertEqual(records.status(context), "ANSWER_PRESENT")
        self.recover()
        self.assertEqual(f.core.status_for(self.source), "ANSWER_PRESENT")
        self.assertEqual(len(f.transport.sends), 1)

    def receive_history_before_send_callback(self, other_unknown=False):
        self.queue_first_send()
        f = self.fixture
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

    def test_native_submitted_send_reconciles_before_timeout_without_attributing_alike_answer(self):
        self.queue_first_send(owned=True)
        f = self.fixture
        self.recovery.tick()
        self.assertIsNone(self.recovery._work)
        f.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True,
                                      "input_method": "owned_qt_enter_v1"}, "send")
        state = f.controller._sends[self.sid]
        self.assertTrue(state["pdd_history_confirmation"])
        self.assertEqual(self.store.get(self.record.receipt_id).state, "SUBMITTED")
        with patch.object(f.controller, "_request") as request:
            f.controller._pump(self.sid)
        request.assert_not_called()
        with patch.dict(state, {"receipt_id": "different-reservation"}):
            self.recovery.tick()
            self.assertIsNone(self.recovery._work)
        with patch.object(self.store, "list_unresolved", return_value=[]) as batch:
            self.recover()
        batch.assert_not_called()
        self.assertEqual(f.core.status_for(self.source), "ANSWER_PRESENT")
        self.assertEqual(self.store.get(self.record.receipt_id).state, "CONFIRMED")
        self.assertNotIn(self.sid, f.controller._sends)
        self.assertFalse(f.core.store_guarded("pinduoduo", self.source.shop_id))
        self.assertEqual(len(f.transport.sends), 1)
        self.assertFalse(any(row[1] == "SENT" for row in f.statuses))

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

    def test_idle_history_isolates_only_after_the_original_controller_finishes(self):
        self.submit_then_timeout()
        f = self.fixture
        f.host.fleet = SimpleNamespace(store_metadata=lambda _sid: {
            "phase": "BLOCKED", "reason": "STORE_DELIVERY_UNVERIFIED"})
        self.recover(source_only=True)
        self.assertTrue(f.core.store_guarded("pinduoduo", self.source.shop_id))

        f.now += 1 + max(f.controller._dispatch_uncertainty_ttl(), 180)
        self.recover(source_only=True)
        self.assertEqual(self.recovery.reason, "RECEIPT_BUYER_DELIVERY_HELD")
        self.assertFalse(f.core.store_guarded("pinduoduo", self.source.shop_id))
        self.assertTrue(f.core._ledger.pdd_buyer_delivery_held(
            self.source.shop_id, self.source.customer_uid, self.source.conversation_id))
        self.assertEqual(f.core.status_for(self.source), "SENT_UNVERIFIED")
        self.assertEqual(len(f.transport.sends), 1)
        self.assertEqual(len(self.store.list_unresolved()), 1)
        self.assertFalse(any(s[1] == "SENT" for s in f.statuses))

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
