"""Real temporary SQLite; synthetic history only, no network/Qt/accounts."""
import copy
from contextlib import contextmanager
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest

from core.reception_receipts import (PddReceiptContext, PddReceiptStore, ReceiptConflict,
    receipt_message_key, build_pdd_receipt_reconcile_script)
from core.reception_auto_reply import _Ledger


class ReceiptStoreTests(unittest.TestCase):
    @contextmanager
    def database(self):
        db = sqlite3.connect(self.path)
        try:
            with db:
                yield db
        finally:
            db.close()

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / "existing-ledger.sqlite"
        self.now = 1800000000.0
        with self.database() as db:
            db.execute("CREATE TABLE reception_messages(message_key TEXT PRIMARY KEY,status TEXT NOT NULL,updated_at REAL NOT NULL)")
        self.store = PddReceiptStore(self.path, clock=lambda: self.now)
        self.live = {"shop_id": "shop-a", "operator_id": "operator-a", "document_epoch": "1234567.5"}

    def context(self, source="source-a", text="raw buyer question\nexact", candidate="exact answer\n原文"):
        key = receipt_message_key(platform="pinduoduo", shop_id="shop-a", customer_id="buyer-a",
            conversation_id="buyer-a", source_message_id=source)
        return PddReceiptContext(key, "reservation-" + source, "pinduoduo", "shop-a", "operator-a", "buyer-a", "buyer-a",
            source, text, candidate, (source, "older-id"), self.now, "1000")

    def status(self, context):
        with self.database() as db:
            row = db.execute("SELECT status FROM reception_messages WHERE message_key=?", (context.message_key,)).fetchone()
            return row[0] if row else None

    def ledger(self, context, status="SENT_UNVERIFIED"):
        with self.database() as db:
            db.execute("INSERT OR REPLACE INTO reception_messages VALUES(?,?,?)", (context.message_key, status, self.now))

    def save(self, **kwargs):
        context = self.context(**kwargs)
        self.ledger(context)
        return self.store.save_before_send(context)

    def rows(self, context, outgoing="outgoing-a"):
        source = {"msg_id": context.source_message_id, "type": 0, "content": context.source_text, "ts": 1000,
            "from": {"role": "user", "uid": context.customer_id}, "to": {"role": "mall_cs", "mall_id": context.shop_id}}
        sent = {"msg_id": outgoing, "type": 0, "content": context.candidate_text, "ts": 1001,
            "pre_msg_id": context.source_message_id, "manual_reply": 1, "is_aut": 0,
            "from": {"role": "mall_cs", "mall_id": context.shop_id, "uid": context.shop_id,
                     "csid": "chat-operator-alias"}, "to": {"role": "user", "uid": context.customer_id}}
        return [sent, source]

    def envelope(self, ticket, context, rows=None):
        return {"schema_version": 1, "platform": "pinduoduo", "source": "official_pdd_receipt_reconcile",
            "status": "READY", "can_send": False, "read_token": ticket.read_token, "request_id": ticket.request_id,
            "document_epoch": ticket.document_epoch, "identity": {"shop_id": ticket.shop_id, "operator_id": ticket.operator_id},
            "account_verified": True, "raw": {"success": True, "result": {"response": "list", "result": "ok",
                "request_id": ticket.request_id, "messages": self.rows(context) if rows is None else rows}}}

    def test_slow_history_ticket_requires_an_aged_submission_and_cannot_settle_after_expiry(self):
        record = self.save()
        with self.assertRaises(ReceiptConflict):
            self.store.begin_aged_history_retry(record.receipt_id, live_identity=self.live)
        record = self.store.mark_submitted(record.receipt_id, submitted_at=self.now)
        with self.assertRaises(ReceiptConflict):
            self.store.begin_aged_history_retry(record.receipt_id, live_identity=self.live)
        self.now += 300
        with self.assertRaises(ReceiptConflict):
            self.store.begin_aged_history_retry(record.receipt_id, live_identity={**self.live, "operator_id": "other"})
        ticket = self.store.begin_aged_history_retry(record.receipt_id, live_identity=self.live)
        self.assertEqual(ticket.expires_at - self.now, 30)
        self.now = ticket.expires_at
        result = self.store.confirm_history(ticket, self.envelope(ticket, record.context), live_identity=self.live)
        self.assertNotEqual(result.status, "CONFIRMED")
        self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")

    def confirm(self, record, mutate=None):
        ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
        envelope = self.envelope(ticket, record.context)
        if mutate:
            mutate(envelope)
        return self.store.confirm_history(ticket, envelope, live_identity=self.live)

    def submitted_with_guard(self):
        ledger = _Ledger(self.path)
        context = replace(self.context(), reservation_id="b" * 32)
        owner = "a" * 32
        self.ledger(context, "PREPARED")
        with self.database() as db:
            db.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)", (context.message_key, owner))
        self.assertEqual(ledger.reserve_owned_store(context.message_key, owner, context.reservation_id,
                                                   context.platform, context.shop_id), "RESERVED")
        record = self.store.save_before_send(context)
        return ledger, self.store.mark_submitted(record.receipt_id, submitted_at=self.now)

    def reconcile_idle(self, record, rows):
        ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
        return self.store.reconcile_idle_store_history(ticket, self.envelope(ticket, record.context, rows),
                                                       live_identity=self.live)

    def test_submitted_image_requires_original_scoped_official_media(self):
        url = "https://chat-img.pddugc.com/synthetic.png"
        context = replace(self.context(text="[图片]"), source_kind="image", source_image_url=url)
        self.ledger(context)
        saved = self.store.save_before_send(context)
        record = self.store.mark_submitted(saved.receipt_id)
        self.assertEqual(record.context, saved.context)

        def replace_image(envelope, body):
            row = envelope["raw"]["result"]["messages"][1]
            row.update(type=1, content=body)

        wrong = self.confirm(record, lambda envelope: replace_image(envelope, url + "?changed"))
        self.assertEqual(wrong.reason, "RECEIPT_SOURCE_SCOPE_OR_BODY_MISMATCH")
        self.assertEqual(self.status(context), "SENT_UNVERIFIED")
        valid = self.confirm(record, lambda envelope: replace_image(envelope, url))
        self.assertEqual(valid.reason, "RECEIPT_OFFICIAL_ANSWER_PRESENT")
        self.assertEqual(self.status(context), "ANSWER_PRESENT")

    def test_idle_history_preserves_unknown_buyer_and_admits_another_buyer_after_restart(self):
        ledger, record = self.submitted_with_guard()
        context = record.context
        self.now += 181
        self.assertTrue(ledger.store_guarded("pinduoduo", context.shop_id))
        result = self.reconcile_idle(record, self.rows(context)[1:])
        self.assertEqual((result.status, result.reason), ("ISOLATED", "RECEIPT_BUYER_DELIVERY_HELD"))
        reopened = _Ledger(self.path)
        self.assertFalse(reopened.store_guarded("pinduoduo", context.shop_id))
        self.assertEqual(self.status(context), "SENT_UNVERIFIED")
        self.assertEqual(self.store.list_unresolved(), [record])
        self.assertTrue(reopened.pdd_buyer_delivery_held(context.shop_id, context.customer_id, context.conversation_id))
        self.assertTrue(reopened.pdd_buyer_delivery_held(context.shop_id, "different", context.conversation_id))
        self.assertFalse(reopened.pdd_buyer_delivery_held(context.shop_id, "buyer-other", "buyer-other"))
        for key, target, expected in (("c" * 64, context.customer_id, "BUYER_BLOCKED"),
                                      ("d" * 64, "buyer-other", "RESERVED")):
            with self.database() as db:
                db.execute("INSERT INTO reception_messages VALUES (?,?,?)", (key, "PREPARED", self.now))
                db.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)", (key, "a" * 32))
            self.assertEqual(reopened.reserve_owned_store(key, "a" * 32, "e" * 32, "pinduoduo", context.shop_id,
                buyer_id=target, conversation_id=target), expected)
        self.assertTrue(reopened.store_guarded("pinduoduo", context.shop_id))
        self.assertEqual(self.confirm(record).status, "CONFIRMED")
        self.assertEqual(self.status(context), "ANSWER_PRESENT")
        self.assertFalse(reopened.pdd_buyer_delivery_held(context.shop_id, context.customer_id, context.conversation_id))
        self.assertTrue(reopened.store_guarded("pinduoduo", context.shop_id))

    def test_young_or_unrelated_history_keeps_the_store_guard(self):
        ledger, record = self.submitted_with_guard()
        rows = self.rows(record.context)[1:]
        self.assertEqual(self.reconcile_idle(record, rows).status, "REJECTED")
        self.now += 181
        self.assertEqual(self.reconcile_idle(record, []).status, "REJECTED")
        self.assertTrue(ledger.store_guarded("pinduoduo", record.context.shop_id))
        self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")

    def test_aged_invalid_answer_order_isolates_only_the_original_buyer(self):
        ledger, record = self.submitted_with_guard()
        context = record.context
        sent, source = self.rows(context)
        broken_order = [{**sent, "pre_msg_id": "unrelated-id"}, source]
        normal = self.confirm(record, lambda envelope: envelope["raw"]["result"].update(messages=broken_order))
        self.assertEqual((normal.status, normal.reason), ("REJECTED", "RECEIPT_OUTBOUND_ORDER_UNVERIFIED"))
        self.assertEqual(self.reconcile_idle(record, broken_order).status, "REJECTED")
        self.assertTrue(ledger.store_guarded("pinduoduo", context.shop_id))

        self.now += 181
        result = self.reconcile_idle(record, broken_order)
        self.assertEqual((result.status, result.reason), ("ISOLATED", "RECEIPT_BUYER_DELIVERY_HELD"))
        self.assertTrue(self.store.is_buyer_isolated(record))
        self.assertFalse(ledger.store_guarded("pinduoduo", context.shop_id))
        self.assertTrue(ledger.pdd_buyer_delivery_held(context.shop_id, context.customer_id, context.conversation_id))
        self.assertFalse(ledger.pdd_buyer_delivery_held(context.shop_id, "other-buyer", "other-buyer"))
        self.assertEqual(self.store.get(record.receipt_id), record)
        self.assertEqual(self.status(context), "SENT_UNVERIFIED")

        self.assertEqual(self.confirm(record).status, "CONFIRMED")
        self.assertEqual(self.status(context), "ANSWER_PRESENT")

    def test_outbound_diagnostics_do_not_change_durable_confirmation(self):
        record = self.save()
        sent, source = self.rows(record.context)
        cases = (
            ([source], "OUTBOUND_NO_NEW_SHOP_TEXT"),
            ([{**sent, "content": "different text"}, source], "OUTBOUND_DIFFERENT_SHOP_TEXT"),
            ([{**sent, "manual_reply": 0}, source], "OUTBOUND_BODY_METADATA_MISMATCH"),
            ([{**sent, "msg_id": "older-id"}, source], "OUTBOUND_EXPECTED_BODY_IN_BASELINE"),
            ([{**sent, "msg_id": "outgoing-b"}, sent, source], "OUTBOUND_MULTIPLE_CANDIDATES"),
        )
        for rows, detail in cases:
            with self.subTest(detail=detail):
                result = self.confirm(record, lambda envelope: envelope["raw"]["result"].update(messages=rows))
                self.assertEqual((result.status, result.reason), ("REJECTED", "RECEIPT_OUTBOUND_MISSING_OR_AMBIGUOUS"))
                self.assertEqual(result.diagnostic_detail, detail)
                self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")
                self.assertIsNone(result.outgoing_message_id)

    def test_outbound_diagnostic_survives_aged_store_isolation(self):
        ledger, record = self.submitted_with_guard()
        self.now += 181
        result = self.reconcile_idle(record, self.rows(record.context)[1:])
        self.assertEqual((result.status, result.reason), ("ISOLATED", "RECEIPT_BUYER_DELIVERY_HELD"))
        self.assertEqual(result.diagnostic_detail, "OUTBOUND_NO_NEW_SHOP_TEXT")
        self.assertFalse(ledger.store_guarded("pinduoduo", record.context.shop_id))
        self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")

    def test_corrupt_isolated_receipt_blocks_admission_and_cannot_be_aged_out(self):
        ledger, record = self.submitted_with_guard()
        self.now += 181
        self.assertEqual(self.reconcile_idle(record, self.rows(record.context)[1:]).status, "ISOLATED")
        with self.database() as db:
            db.execute("DELETE FROM reception_receipts_v1 WHERE receipt_id=?", (record.receipt_id,))
            db.execute("UPDATE reception_messages SET updated_at=0 WHERE message_key=?", (record.context.message_key,))
        self.assertTrue(ledger.store_guarded("pinduoduo", record.context.shop_id))
        self.assertEqual(ledger.settle_stale_unverified(1), 0)
        self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")

    def test_context_is_durable_before_submission_and_restart_does_not_invent_a_send(self):
        record = self.save()
        reopened = PddReceiptStore(self.path, clock=lambda: self.now)
        loaded = reopened.list_unresolved()
        self.assertEqual(loaded, [record])
        self.assertEqual(record.state, "RESERVED")
        self.assertIsNone(record.submitted_at)
        self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")
        self.assertNotIn("raw buyer", repr(record))
        self.assertNotIn("exact answer", repr(record.context))

    def test_context_key_matches_original_durable_ledger_identity(self):
        from types import SimpleNamespace
        from core.reception_auto_reply import _message_key
        context = self.context()
        source = SimpleNamespace(platform=context.platform, shop_id=context.shop_id, customer_uid=context.customer_id,
            conversation_id=context.conversation_id, message_id=context.source_message_id)
        self.assertEqual(context.message_key, _message_key(source))

    def test_save_is_idempotent_but_context_and_reservation_conflicts_are_not_overwritten(self):
        record = self.save()
        self.assertEqual(self.store.save_before_send(record.context), record)
        with self.assertRaises(ReceiptConflict):
            self.store.save_before_send(replace(record.context, candidate_text="different"))
        second = replace(self.context(source="source-b"), reservation_id=record.context.reservation_id)
        self.ledger(second)
        with self.assertRaises(ReceiptConflict):
            self.store.save_before_send(second)
        self.assertEqual(len(self.store.list_unresolved()), 1)

    def test_missing_ledger_scope_or_source_context_is_never_filled_from_three_columns(self):
        context = self.context()
        with self.assertRaises(ReceiptConflict):
            self.store.save_before_send(context)
        self.ledger(context)
        for change in ({"message_key": "0" * 64}, {"source_text": ""}, {"baseline_message_ids": ()},
                       {"reservation_id": None}, {"customer_id": "other"}, {"platform": "douyin"}):
            with self.subTest(change=tuple(change)):
                with self.assertRaises(ValueError):
                    self.store.save_before_send(replace(context, **change))
        self.assertEqual(self.store.list_unresolved(), [])
        with self.assertRaises(ValueError):
            self.store.register_recovery({"message_key": context.message_key, "status": "SENT_UNVERIFIED"}, captured_identity=self.live)

    def test_submission_marker_is_idempotent_and_original_time_is_preserved(self):
        record = self.save()
        self.now += 1
        first = self.store.mark_submitted(record.receipt_id)
        self.now += 1
        second = self.store.mark_submitted(record.receipt_id)
        self.assertEqual(first.submitted_at, second.submitted_at)
        self.assertEqual(second.state, "SUBMITTED")

    def recovery(self, context):
        return {"renderer_attempt_id": "synthetic-owned-renderer-attempt", "identity": {
            "shop_id": context.shop_id, "operator_id": context.operator_id, "customer_id": context.customer_id,
            "conversation_id": context.conversation_id}, "candidate_text": context.candidate_text,
            "submitted_at": self.now * 1000, "cached_confirmation_present": True,
            "baseline": {"document_epoch": context.baseline_document_epoch, "message_ids": list(context.baseline_message_ids),
                "latest_inbound_id": context.source_message_id, "latest_inbound_text": context.source_text, "latest_inbound_kind": "text"}}

    def test_owned_renderer_context_imports_only_unknown_and_cached_confirmation_cannot_upgrade(self):
        context = self.context()
        self.ledger(context)
        raw = self.recovery(context)
        raw["cookies"] = "DO_NOT_PERSIST"
        record = self.store.register_recovery(raw, captured_identity=self.live)
        self.assertEqual((record.state, record.context.reservation_id), ("SUBMITTED", None))
        self.assertEqual(self.status(context), "SENT_UNVERIFIED")
        self.assertNotIn("DO_NOT_PERSIST", self.path.read_bytes().decode("utf-8", errors="ignore"))
        self.ledger(context, "SENT")
        self.assertIsNone(self.store.register_recovery(raw, captured_identity=self.live))

    def test_recovery_can_bind_existing_reserved_context_without_replacing_python_reservation(self):
        record = self.save()
        self.now += 1
        recovered = self.store.register_recovery(self.recovery(record.context), captured_identity=self.live)
        self.assertEqual(recovered.receipt_id, record.receipt_id)
        self.assertEqual(recovered.context.reservation_id, record.context.reservation_id)
        self.assertEqual(recovered.state, "SUBMITTED")

    def test_exact_independent_history_confirms_reserved_or_submitted_and_atomically_promotes_original_key(self):
        for submitted in (False, True):
            record = self.save(source="source-" + str(submitted))
            if submitted:
                self.store.mark_submitted(record.receipt_id)
            ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
            result = self.store.confirm_history(ticket, self.envelope(ticket, record.context, self.rows(record.context, "out-" + str(submitted))), live_identity=self.live)
            self.assertEqual(result.status, "CONFIRMED")
            self.assertEqual(self.status(record.context), "ANSWER_PRESENT")
            self.assertEqual(self.store.get(record.receipt_id).state, "CONFIRMED")
            self.assertEqual(self.store.confirm_history(ticket, {}, live_identity=self.live).reason, "RECEIPT_READ_UNKNOWN")
        self.assertEqual(self.store.list_unresolved(), [])

    def test_history_error_aliases_must_all_be_zero_before_confirming(self):
        for level in ("raw", "result"):
            for error_code, expected in ((43001, "REJECTED"), (0, "CONFIRMED")):
                with self.subTest(level=level, error_code=error_code):
                    suffix = f"{level}-{error_code}"
                    record = self.save(source=suffix)
                    ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
                    envelope = self.envelope(ticket, record.context,
                        self.rows(record.context, "out-" + suffix))
                    target = envelope["raw"] if level == "raw" else envelope["raw"]["result"]
                    target.update(error_code=0, errorCode=error_code)
                    result = self.store.confirm_history(ticket, envelope, live_identity=self.live)
                    self.assertEqual(result.status, expected)
                    self.assertEqual(self.status(record.context),
                        "ANSWER_PRESENT" if expected == "CONFIRMED" else "SENT_UNVERIFIED")
                    self.assertEqual(self.store.get(record.receipt_id).state,
                        "CONFIRMED" if expected == "CONFIRMED" else "RESERVED")

    def test_history_correlation_scope_body_and_flags_are_all_mandatory(self):
        record = self.save()
        mutations = [lambda r: r.update(success=1), lambda r: r["result"].update(request_id=1),
            lambda r: r["result"].update(response="send_message"), lambda r: r["result"].update(error_code=1),
            lambda r: r["result"]["messages"][0].update(content="near exact answer"),
            lambda r: r["result"]["messages"][1].update(content="trimmed buyer question"),
            lambda r: r["result"]["messages"][0]["from"].update(mall_id="other"),
            lambda r: r["result"]["messages"][0]["to"].update(uid="other"),
            lambda r: r["result"]["messages"][1]["from"].update(uid="other"),
            lambda r: r["result"]["messages"][0].update(is_aut=1),
            lambda r: r["result"]["messages"][0].update(manual_reply=True),
            lambda r: r["result"]["messages"][0].update(type=False)]
        for mutate in mutations:
            with self.subTest(mutate=mutations.index(mutate)):
                result = self.confirm(record, lambda envelope: mutate(envelope["raw"]))
                self.assertEqual(result.status, "REJECTED")
                self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")

    def test_merged_backward_pages_confirm_when_the_source_scrolled_out_of_one_page(self):
        record = self.save(source="scroll-out")
        rows = [{"msg_id": f"newer-{i}", "type": 0, "content": f"chatter-{i}", "ts": 2000 - i,
                 "from": {"role": "user", "uid": record.context.customer_id},
                 "to": {"role": "mall_cs", "mall_id": record.context.shop_id}} for i in range(30)]
        rows += self.rows(record.context, "out-scroll-out")
        ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
        result = self.store.confirm_history(ticket, self.envelope(ticket, record.context, rows), live_identity=self.live)
        self.assertEqual(result.status, "CONFIRMED")
        self.assertEqual(self.status(record.context), "ANSWER_PRESENT")

    def test_merged_window_is_bounded_and_giant_envelopes_are_rejected(self):
        record = self.save(source="over-window")
        rows = [{"msg_id": f"filler-{i}", "type": 0, "content": f"c-{i}", "ts": 2000 - i,
                 "from": {"role": "user", "uid": record.context.customer_id},
                 "to": {"role": "mall_cs", "mall_id": record.context.shop_id}} for i in range(65)]
        rows += self.rows(record.context, "out-over-window")
        self.assertEqual(len(rows), 67)
        ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
        result = self.store.confirm_history(ticket, self.envelope(ticket, record.context, rows), live_identity=self.live)
        self.assertEqual(result.status, "REJECTED")
        self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")

    def test_unknown_duplicate_or_preexisting_outbound_ids_remain_unverified(self):
        record = self.save()
        for mode in ("missing", "duplicate", "ambiguous", "baseline", "source_missing", "source_duplicate"):
            rows = self.rows(record.context)
            if mode == "missing": rows.pop(0)
            elif mode == "duplicate": rows.insert(0, copy.deepcopy(rows[0]))
            elif mode == "ambiguous": rows.insert(0, {**rows[0], "msg_id": "another-outgoing"})
            elif mode == "baseline": rows[0]["msg_id"] = "older-id"
            elif mode == "source_missing": rows.pop()
            else: rows.append(copy.deepcopy(rows[-1]))
            ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
            result = self.store.confirm_history(ticket, self.envelope(ticket, record.context, rows), live_identity=self.live)
            self.assertEqual(result.status, "REJECTED", mode)
        self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")

    def test_outbound_order_requires_newer_history_position_and_predecessor_or_timestamp(self):
        record = self.save()
        for mode in ("reverse", "no_order", "equal_time", "string_false_time"):
            rows = self.rows(record.context)
            if mode == "reverse": rows.reverse()
            else:
                rows[0].pop("pre_msg_id")
                rows[0]["ts"] = {"no_order": None, "equal_time": 1000, "string_false_time": True}[mode]
            ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
            self.assertEqual(self.store.confirm_history(ticket, self.envelope(ticket, record.context, rows), live_identity=self.live).status, "REJECTED")

    def test_mediation_notices_require_the_exact_baseline_predecessor_chain(self):
        for variant in ("missing_baseline", "broken_link", "renamed", "other_shop", "silent", "exact"):
            with self.subTest(variant=variant):
                base = self.context(source=f"source-{variant}")
                notices = ("hosting-id", "mediation-id", "warning-id")
                baseline = (*base.baseline_message_ids, *(notices[1:] if variant == "missing_baseline" else notices))
                context = replace(base, baseline_message_ids=baseline)
                self.ledger(context)
                record = self.store.save_before_send(context)
                sent, source = self.rows(context, outgoing=f"outgoing-{variant}")
                sent.update(pre_msg_id=notices[0], ts=1004)
                hosting = dict(source, msg_id=notices[0], ts=1003, type=8, pre_msg_id=notices[1],
                               template_name="no_aftersales_hosting_warning_card", content="synthetic hosting")
                mediation = dict(hosting, msg_id=notices[1], ts=1002, type=64, pre_msg_id=notices[2],
                                 template_name="aftersale_mediate_process_chat_v2", no_unreply_hint=1)
                warning = dict(hosting, msg_id=notices[2], ts=1001, pre_msg_id=source["msg_id"],
                               template_name="dispute_warning")
                if variant == "broken_link":
                    mediation["pre_msg_id"] = context.source_message_id
                elif variant == "renamed":
                    mediation["template_name"] = "unknown_card"
                elif variant == "other_shop":
                    mediation["to"] = {"role": "mall_cs", "mall_id": "other-shop"}
                elif variant == "silent":
                    mediation["conv_silent"] = True
                rows = [sent, hosting, mediation, warning, source]
                result = self.confirm(record, lambda data: data["raw"]["result"].update(messages=rows))
                self.assertEqual(result.status, "CONFIRMED" if variant == "exact" else "REJECTED")
                self.assertEqual(self.status(context), "ANSWER_PRESENT" if variant == "exact" else "SENT_UNVERIFIED")

    def test_hosting_notice_between_question_and_exact_answer(self):
        for variant in ("exact", "not_in_baseline", "different_buyer", "extra_buyer_text",
                        "broken_link", "changed_template", "missing_card_fields", "automatic",
                        "manual", "unread_hint", "silent", "different_answer"):
            with self.subTest(variant=variant):
                base = self.context(source="question-" + variant)
                card_id = "hosting-" + variant
                baseline = base.baseline_message_ids
                if variant != "not_in_baseline":
                    baseline = (*baseline, card_id)
                context = replace(base, baseline_message_ids=baseline)
                self.ledger(context)
                record = self.store.save_before_send(context)
                self.store.mark_submitted(record.receipt_id, submitted_at=self.now)
                sent, source = self.rows(context, outgoing="out-" + variant)
                stamp = int(self.now)
                source["ts"] = stamp - 2
                sent.update(pre_msg_id=card_id, ts=stamp)
                card = dict(source, msg_id=card_id, ts=stamp - 1, pre_msg_id=context.source_message_id,
                            type=8, template_name="aftersales_hosting_warning_card", is_aut=0,
                            content="平台售后托管提示", info={"goods_info": {}, "title": "售后提示",
                                                           "mbtn_list": [], "text_list": []})
                rows = [sent, card, source]
                if variant == "different_buyer":
                    card["from"] = {"role": "user", "uid": "another-buyer"}
                elif variant == "extra_buyer_text":
                    extra = dict(source, msg_id="next-question", content="还有一个问题")
                    card["pre_msg_id"] = extra["msg_id"]
                    extra.update(pre_msg_id=context.source_message_id, ts=source["ts"])
                    rows.insert(2, extra)
                elif variant == "broken_link":
                    sent["pre_msg_id"] = context.source_message_id
                elif variant == "changed_template":
                    card["template_name"] = "other_hosting_card"
                elif variant == "missing_card_fields":
                    del card["info"]["mbtn_list"]
                elif variant == "automatic":
                    card["is_aut"] = 1
                elif variant == "manual":
                    card["manual_reply"] = 1
                elif variant == "unread_hint":
                    card["no_unreply_hint"] = 1
                elif variant == "silent":
                    card["conv_silent"] = True
                elif variant == "different_answer":
                    sent["content"] = "another merchant response"
                result = self.confirm(record, lambda data: data["raw"]["result"].update(messages=rows))
                self.assertEqual(result.status, "CONFIRMED" if variant == "exact" else "REJECTED")
                self.assertEqual(self.status(context), "ANSWER_PRESENT" if variant == "exact" else "SENT_UNVERIFIED")

    def test_read_ticket_is_fresh_account_and_page_bound_and_cannot_survive_restart(self):
        record = self.save()
        for mode in ("account", "epoch", "expired", "old_ticket", "restarted"):
            ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
            envelope, live = self.envelope(ticket, record.context), dict(self.live)
            if mode == "account": live["operator_id"] = "another"
            elif mode == "epoch": live["document_epoch"] = "999"
            elif mode == "expired": self.now += 16
            elif mode == "old_ticket": self.store.begin_history_read(record.receipt_id, live_identity=self.live)
            else: self.store = PddReceiptStore(self.path, clock=lambda: self.now)
            self.assertEqual(self.store.confirm_history(ticket, envelope, live_identity=live).status, "REJECTED")
        self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")

    def test_pending_poll_keeps_ticket_but_does_not_change_any_durable_status(self):
        record = self.save()
        ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
        envelope = self.envelope(ticket, record.context)
        envelope.update(status="PENDING", raw=None)
        self.assertEqual(self.store.confirm_history(ticket, envelope, live_identity=self.live).status, "PENDING")
        self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")
        self.assertEqual(self.store.confirm_history(ticket, self.envelope(ticket, record.context), live_identity=self.live).status, "CONFIRMED")

    def test_regular_controller_terminal_ledger_settles_without_inventing_receipt(self):
        for status in ("SENT", "ANSWER_PRESENT", "CANCELLED"):
            record = self.save(source="source-" + status)
            self.ledger(record.context, status)
            settled = self.store.settle_from_ledger(record.receipt_id)
            self.assertEqual(settled.state, {"SENT": "SETTLED_SENT", "ANSWER_PRESENT": "SETTLED_ANSWER_PRESENT", "CANCELLED": "CANCELLED"}[status])
            self.assertIsNone(settled.outgoing_message_id)
            self.assertIsNone(settled.confirmed_at)
        self.assertEqual(self.store.list_unresolved(), [])

    def test_ledger_changed_during_read_is_never_overwritten(self):
        record = self.save()
        ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
        self.ledger(record.context, "CANCELLED")
        result = self.store.confirm_history(ticket, self.envelope(ticket, record.context), live_identity=self.live)
        self.assertEqual(result.reason, "RECEIPT_LEDGER_CHANGED")
        self.assertEqual(self.status(record.context), "CANCELLED")
        self.assertNotEqual(self.store.get(record.receipt_id).state, "CONFIRMED")

    def test_same_outbound_cannot_confirm_two_source_messages(self):
        first, second = self.save(source="source-first"), self.save(source="source-second", text="second question")
        self.assertEqual(self.confirm(first).status, "CONFIRMED")
        result = self.confirm(second)
        self.assertEqual(result.reason, "RECEIPT_OUTBOUND_ALREADY_CLAIMED")
        self.assertEqual(self.status(second.context), "SENT_UNVERIFIED")
        self.assertEqual(self.store.get(second.receipt_id).state, "RESERVED")

    def test_ledger_update_failure_rolls_back_receipt_confirmation_transaction(self):
        record = self.save()
        with self.database() as db:
            db.execute("CREATE TRIGGER fixture_failure BEFORE UPDATE OF status ON reception_messages BEGIN SELECT RAISE(ABORT,'fixture'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.confirm(record)
        self.assertEqual(self.store.get(record.receipt_id).state, "RESERVED")
        self.assertEqual(self.status(record.context), "SENT_UNVERIFIED")

    def test_builder_contains_only_read_context_never_buyer_or_candidate_body(self):
        record = self.save()
        ticket = self.store.begin_history_read(record.receipt_id, live_identity=self.live)
        code = build_pdd_receipt_reconcile_script(ticket, account_script="({})")
        self.assertIn("notUpdateUnreplyTs:true", code)
        self.assertNotIn(record.context.source_text, code)
        self.assertNotIn(record.context.candidate_text, code)
        self.assertNotIn("send_message", code)

    def test_manual_same_body_is_only_answer_present_never_attributed_as_our_send_or_retryable(self):
        from core.reception_auto_reply import _Ledger
        record = self.save()
        result = self.confirm(record)
        self.assertEqual(result.status, "CONFIRMED")
        self.assertEqual(result.reason, "RECEIPT_OFFICIAL_ANSWER_PRESENT")
        self.assertEqual(self.status(record.context), "ANSWER_PRESENT")
        ledger = _Ledger(self.path)
        for status in ("SENT_UNVERIFIED", "SENT", "CANCELLED", "BASELINE", "DRAFT_REVIEW", "GENERATING"):
            with self.subTest(status=status):
                ledger.update(record.context.message_key, status)
                self.assertEqual(self.status(record.context), "ANSWER_PRESENT")
        self.assertFalse(ledger.claim_pending(record.context.message_key))
        self.assertFalse(ledger.claim(record.context.message_key, "GENERATING"))
        ledger.recover_in_flight()
        self.assertEqual(self.status(record.context), "ANSWER_PRESENT")


if __name__ == "__main__":
    unittest.main()
