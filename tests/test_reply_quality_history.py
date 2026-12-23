import hashlib
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from ui.reply_quality_history import (ConfirmedReplyScope, read_cancelled_history, read_confirmed_replies,
                                      read_reconciliation_history)


class ConfirmedReplyHistoryTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.chat_path = Path(self.folder.name) / "chat.sqlite3"
        self.ledger = Path(self.folder.name) / "ledger.sqlite3"
        self.engine = create_engine(f"sqlite:///{self.chat_path.as_posix()}")
        self.addCleanup(self.engine.dispose)
        with closing(sqlite3.connect(self.chat_path)) as chat, chat:
            chat.executescript("""
              CREATE TABLE chat_records (id INTEGER PRIMARY KEY, platform TEXT, shop_key TEXT,
                  customer_uid TEXT, role TEXT, content TEXT);
              CREATE TABLE reception_ingest_v1 (message_key TEXT, role TEXT, platform TEXT,
                  chat_record_id INTEGER, PRIMARY KEY(message_key, role));
            """)
        with closing(sqlite3.connect(self.ledger)) as ledger, ledger:
            ledger.executescript("""
              CREATE TABLE reception_messages (message_key TEXT PRIMARY KEY, status TEXT, updated_at REAL);
              CREATE TABLE douyin_attempt_evidence_v1 (message_key TEXT, state TEXT, context_json TEXT,
                  outgoing_message_id TEXT);
              CREATE TABLE reception_receipts_v1 (message_key TEXT, state TEXT, platform TEXT, shop_id TEXT,
                  context_json TEXT, outgoing_message_id TEXT);
            """)

    def add_reply(self, number, *, platform="douyin", status="SENT", state=None,
                  outgoing_id=None, assistant_platform=None, assistant_buyer="buyer-A",
                  reply="已核对，今天发出。", include_question=True, baseline_outgoing=False,
                  draft=None, operator_id="operator-A"):
        key = f"{number:064x}"
        outgoing_id = outgoing_id or f"out-{number}"
        baseline = ["input-id", outgoing_id] if baseline_outgoing else ["input-id"]
        context = dict(platform=platform, shop_id="shop-A", customer_id="buyer-A", operator_id=operator_id,
                       source_message_id="input-id", conversation_id="conversation-A",
                       baseline_message_ids=baseline)
        expected_reply = draft if draft is not None else reply
        with closing(sqlite3.connect(self.ledger)) as ledger, ledger:
            ledger.execute("INSERT INTO reception_messages VALUES (?, ?, ?)", (key, status, 100 + number))
            if platform == "douyin":
                context["candidate_sha256"] = hashlib.sha256(expected_reply.encode("utf-8")).hexdigest()
                ledger.execute("INSERT INTO douyin_attempt_evidence_v1 VALUES (?, ?, ?, ?)",
                               (key, state or "SENT", json.dumps(context), outgoing_id))
            else:
                context.update(message_key=key, candidate_text=expected_reply)
                receipt_state = state or ("SETTLED_SENT" if status == "SENT" else "CONFIRMED")
                ledger.execute("INSERT INTO reception_receipts_v1 VALUES (?, ?, ?, ?, ?, ?)",
                               (key, receipt_state, platform, "shop-A", json.dumps(context), outgoing_id))
        with closing(sqlite3.connect(self.chat_path)) as chat, chat:
            rows = [("assistant", reply, assistant_buyer, assistant_platform or platform)]
            if include_question:
                rows.append(("customer", "什么时候发货？", "buyer-A", platform))
            for role, text, buyer, actual_platform in rows:
                record_id = chat.execute(
                    "INSERT INTO chat_records(platform, shop_key, customer_uid, role, content) VALUES (?, ?, ?, ?, ?)",
                    (actual_platform, "shop-A", buyer, role, text)).lastrowid
                chat.execute("INSERT INTO reception_ingest_v1 VALUES (?, ?, ?, ?)",
                             (key, role, platform, record_id))
        return key

    def read(self):
        return read_confirmed_replies(lambda: Session(self.engine), self.ledger)

    def test_pdd_history_requires_confirmed_local_send_attribution(self):
        local = self.add_reply(1, platform="pinduoduo")
        self.add_reply(2, platform="pinduoduo", state="CONFIRMED")
        self.add_reply(3, platform="pinduoduo", status="ANSWER_PRESENT")
        self.assertEqual([row["key"] for row in self.read()], [local])

    def add_followup(self, number, **changes):
        from core.reception_followup import _SCHEMA

        case = {
            "case_key": f"{number:064x}", "platform": "douyin", "shop_id": "shop-A",
            "operator_id": "operator-A", "buyer_id": "buyer-A", "conversation_id": "conversation-A",
            "source_id": "input-id", "source_kind": "text", "question": "什么时候发货？", "goods_id": "",
            "reason": "generation_unavailable", "fallback": "已核对，今天发出。", "delivery": "SENT",
            "fallback_id": f"out-{number}", "handled": None, "created": 100,
        }
        case.update(changes)
        with closing(sqlite3.connect(self.chat_path)) as chat, chat:
            chat.execute(_SCHEMA)
            chat.execute(f"INSERT INTO reception_followup_v1 ({','.join(case)}) VALUES ({','.join('?' for _ in case)})",
                         tuple(case.values()))

    def test_confirmed_history_links_followup_with_or_without_legacy_outbound_id(self):
        first = self.add_reply(1)
        second = self.add_reply(2, platform="pinduoduo")
        self.add_followup(1, fallback_id="")
        self.add_followup(2, platform="pinduoduo", handled=119)
        before = (self.ledger.read_bytes(), self.chat_path.read_bytes())
        rows = {row["key"]: row for row in self.read()}
        pending = rows[first]["followup"]
        self.assertEqual((pending.outgoing_id, pending.source_id, pending.operator_id),
                         ("out-1", "input-id", "operator-A"))
        self.assertEqual(pending.reason, "generation_unavailable")
        self.assertFalse(pending.handled)
        self.assertTrue(rows[second]["followup"].handled)
        self.assertEqual(rows[second]["followup"].platform, "pinduoduo")
        self.assertEqual((self.ledger.read_bytes(), self.chat_path.read_bytes()), before)

    def test_confirmed_history_preserves_receipt_when_followup_evidence_conflicts(self):
        mismatches = ({"platform": "pinduoduo"}, {"shop_id": "other-shop"}, {"operator_id": "other-operator"},
                      {"buyer_id": "other-buyer"}, {"conversation_id": "other-chat"},
                      {"source_id": "other-source"}, {"delivery": "ANSWER_PRESENT"}, {"fallback_id": "other-out"},
                      {"fallback": "不相符的回复"})
        for number, updates in enumerate(mismatches, 1):
            self.add_reply(number)
            self.add_followup(number, **updates)
        rows = self.read()
        self.assertEqual(len(rows), len(mismatches))
        self.assertTrue(all("followup" not in row and row["send_status"] == "SENT" for row in rows))

    def test_reads_both_platforms_and_keeps_missing_question_explicit(self):
        first = self.add_reply(1)
        second = self.add_reply(2, platform="pinduoduo", include_question=False)
        before = (self.ledger.read_bytes(), self.chat_path.read_bytes())
        rows = self.read()
        self.assertEqual([row["key"] for row in rows], [second, first])
        self.assertEqual([row["platform"] for row in rows], ["pinduoduo", "douyin"])
        self.assertEqual(rows[0]["source_text"], "")
        self.assertEqual(rows[1]["source_text"], "什么时候发货？")
        self.assertEqual(rows[1]["reply_text"], "已核对，今天发出。")
        self.assertEqual(rows[1]["send_status"], "SENT")
        self.assertEqual(rows[1]["sent_at"], 101)
        self.assertEqual((self.ledger.read_bytes(), self.chat_path.read_bytes()), before)

    def test_confirmation_scope_uses_the_operator_from_platform_evidence(self):
        verified = self.add_reply(1, platform="pinduoduo")
        unattributed = self.add_reply(2, platform="pinduoduo", operator_id="")
        self.add_reply(3, platform="pinduoduo", operator_id="operator-B")
        self.add_reply(4, platform="douyin")
        rows = self.read()
        scope = ConfirmedReplyScope(101, 105, ("pinduoduo", "shop-A"), "operator-A")
        self.assertEqual([row["key"] for row in rows if scope.includes(row)], [verified])
        self.assertIsNone(next(row["operator_id"] for row in rows if row["key"] == unattributed))

    def test_original_conversation_uses_current_receipt_and_chat_evidence(self):
        from ui.reply_quality_history import read_current_confirmed_conversation

        douyin = self.add_reply(1)
        pinduoduo = self.add_reply(2, platform="pinduoduo", include_question=False)
        legacy = self.add_reply(3, operator_id=None)
        rows = {row["key"]: row for row in self.read()}
        self.assertNotIn("confirmed_conversation", rows[legacy])
        before = (self.ledger.read_bytes(), self.chat_path.read_bytes())

        def reread(reference):
            return read_current_confirmed_conversation(lambda: Session(self.engine), self.ledger, reference)

        references = {}
        for key, platform in ((douyin, "douyin"), (pinduoduo, "pinduoduo")):
            reference = references[platform] = rows[key]["confirmed_conversation"]
            conversation = reread(reference)
            self.assertEqual(conversation, reference.conversation)
            self.assertEqual(conversation.target.message_key, key)
            self.assertEqual(conversation.target.platform, platform)
            self.assertEqual((conversation.target.shop_id, conversation.target.customer_uid), ("shop-A", "buyer-A"))
            self.assertEqual((conversation.operator_id, conversation.conversation_id, conversation.source_id),
                             ("operator-A", "conversation-A", "input-id"))
        self.assertEqual((self.ledger.read_bytes(), self.chat_path.read_bytes()), before)

        with closing(sqlite3.connect(self.ledger)) as ledger, ledger:
            ledger.execute("UPDATE douyin_attempt_evidence_v1 SET outgoing_message_id=? WHERE message_key=?",
                           ("replacement-outgoing", douyin))
        self.assertIsNone(reread(references["douyin"]))
        replacement = next(row["confirmed_conversation"] for row in self.read() if row["key"] == douyin)
        self.assertEqual(reread(replacement), replacement.conversation)
        self.add_reply(4, outgoing_id="replacement-outgoing")
        self.assertIsNone(reread(replacement))

        with closing(sqlite3.connect(self.chat_path)) as chat, chat:
            chat.execute("""UPDATE chat_records SET content=? WHERE id IN
                         (SELECT chat_record_id FROM reception_ingest_v1 WHERE message_key=? AND role='assistant')""",
                         ("不同的回复", pinduoduo))
        self.assertIsNone(reread(references["pinduoduo"]))

    def test_reconciliation_history_distinguishes_current_outcomes_with_persisted_scope(self):
        from core.reception_auto_reply import _Ledger
        from core.reception_receipts import PddReceiptContext, PddReceiptStore, receipt_message_key

        path = Path(self.folder.name) / "reconciliation.sqlite3"
        _Ledger(path)
        store = PddReceiptStore(path)
        cases = (
            ("shop-A", "SENT_UNVERIFIED", "SUBMITTED", None),
            ("shop-A", "SENT", "SETTLED_SENT", None),
            ("shop-A", "SENT", "CONFIRMED", "outgoing-3"),
            ("shop-A", "ANSWER_PRESENT", "CONFIRMED", "outgoing-4"),
            ("shop-B", "SENT", "SETTLED_SENT", None),
            ("shop-A", "SENT", "SUBMITTED", None),
        )
        keys = []
        for i, (shop, status, receipt_state, outgoing) in enumerate(cases, 1):
            source = f"input-{i}"
            key = receipt_message_key(platform="pinduoduo", shop_id=shop, customer_id="buyer-A",
                                      conversation_id="buyer-A", source_message_id=source)
            context = PddReceiptContext(key, f"reservation-{i}", "pinduoduo", shop, "operator-A",
                                        "buyer-A", "buyer-A", source, "原问题", "答复", (source,), 200.0)
            with closing(sqlite3.connect(path)) as ledger, ledger:
                ledger.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', ?)", (key, 201 + i))
            store.save_before_send(context)
            with closing(sqlite3.connect(path)) as ledger, ledger:
                ledger.execute("UPDATE reception_messages SET status=? WHERE message_key=?", (status, key))
                ledger.execute("UPDATE reception_receipts_v1 SET state=?,outgoing_message_id=? WHERE message_key=?",
                               (receipt_state, outgoing, key))
            keys.append(key)

        def read(kind, *, message_key=None):
            return read_reconciliation_history(lambda: Session(self.engine), path, "pinduoduo", "shop-A",
                                               kind=kind, message_key=message_key)

        original = path.read_bytes()
        for kind, expected in (("unverified", keys[0]), ("missing_outbound", keys[1]), ("answer_present", keys[3])):
            with self.subTest(kind=kind):
                rows = read(kind)
                expected_keys = [expected, keys[2]] if kind == "answer_present" else [expected]
                self.assertEqual([(row.kind, row.target.message_key, row.target.customer_uid) for row in rows],
                                 [(kind, key, "buyer-A") for key in expected_keys])
                self.assertIsNone(rows[0].conversation)
                detail, = read(kind, message_key=expected)
                self.assertEqual((detail.conversation.target, detail.conversation.operator_id,
                                  detail.conversation.conversation_id, detail.conversation.source_id),
                                 (detail.target, "operator-A", "buyer-A", f"input-{keys.index(expected) + 1}"))
        self.assertEqual(path.read_bytes(), original)

        with closing(sqlite3.connect(path)) as ledger, ledger:
            ledger.execute("UPDATE reception_receipts_v1 SET outgoing_message_id='late-outbound' WHERE message_key=?",
                           (keys[1],))
        self.assertEqual(read("missing_outbound", message_key=keys[1]), [])

    def test_platform_answers_can_cover_a_platform_without_a_date_filter(self):
        self.add_reply(1, status="ANSWER_PRESENT")
        answer = self.add_reply(2, platform="pinduoduo", status="ANSWER_PRESENT")
        self.add_reply(3, platform="pinduoduo", status="SENT_UNVERIFIED", state="SUBMITTED")
        legacy = self.add_reply(4, platform="pinduoduo", state="CONFIRMED")
        self.add_reply(5, platform="pinduoduo", state="SETTLED_SENT")
        scope = ConfirmedReplyScope(None, None, platform="pinduoduo")
        before = (self.ledger.read_bytes(), self.chat_path.read_bytes())
        records = read_reconciliation_history(lambda: Session(self.engine), self.ledger, None, None,
                                              kind="answer_present", scope=scope)
        self.assertEqual([(record.target.message_key, record.kind) for record in records],
                         [(legacy, "answer_present"), (answer, "answer_present")])
        self.assertEqual((self.ledger.read_bytes(), self.chat_path.read_bytes()), before)
        self.assertIn("全部时间 · 拼多多", scope.description("质检筛选"))
        with self.assertRaises(ValueError):
            ConfirmedReplyScope(None, 200, platform="pinduoduo")
        with self.assertRaises(ValueError):
            ConfirmedReplyScope(None, None, ("douyin", "shop-A"), platform="pinduoduo")

    def test_scoped_reconciliation_uses_ledger_update_time_and_verified_operator(self):
        from core.reception_auto_reply import _Ledger
        from core.reception_receipts import PddReceiptContext, PddReceiptStore, receipt_message_key

        path = Path(self.folder.name) / "scoped.sqlite3"
        _Ledger(path)
        store = PddReceiptStore(path)
        cases = (("operator-A", 199), ("operator-A", 200), ("operator-B", 202),
                 (None, 203), ("operator-A", 205))
        keys = []
        for index, (operator, updated_at) in enumerate(cases):
            source = f"input-{index}"
            key = receipt_message_key(platform="pinduoduo", shop_id="shop-A", customer_id="buyer-A",
                                      conversation_id="buyer-A", source_message_id=source)
            with closing(sqlite3.connect(path)) as ledger, ledger:
                ledger.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', ?)", (key, updated_at))
            if operator is not None:
                context = PddReceiptContext(key, f"reservation-{index}", "pinduoduo", "shop-A", operator,
                                            "buyer-A", "buyer-A", source, "原问题", "草稿", (source,), 180.0)
                store.save_before_send(context)
            keys.append(key)
        # A chat-linked record can belong to the correct shop without proving the operator.
        with closing(sqlite3.connect(self.chat_path)) as chat, chat:
            record_id = chat.execute(
                "INSERT INTO chat_records(platform, shop_key, customer_uid, role, content) VALUES (?,?,?,?,?)",
                ("pinduoduo", "shop-A", "buyer-A", "customer", "原问题")).lastrowid
            chat.execute("INSERT INTO reception_ingest_v1 VALUES (?,?,?,?)",
                         (keys[3], "customer", "pinduoduo", record_id))
        dy_key = self.add_reply(104, status="SENT_UNVERIFIED")
        with closing(sqlite3.connect(path)) as ledger, ledger:
            ledger.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', ?)", (dy_key, 204))
        before = path.read_bytes(), self.chat_path.read_bytes()

        def read(scope, *, message_key=None):
            platform, shop = scope.shop or (None, None)
            return read_reconciliation_history(lambda: Session(self.engine), path, platform, shop,
                                               kind="unverified", scope=scope, message_key=message_key)

        all_shops = ConfirmedReplyScope(200, 205)
        pdd = ConfirmedReplyScope(200, 205, ("pinduoduo", "shop-A"))
        operator = ConfirmedReplyScope(200, 205, pdd.shop, "operator-A")
        self.assertEqual([row.target.message_key for row in read(all_shops)], [dy_key, *reversed(keys[1:4])])
        self.assertEqual([row.target.message_key for row in read(pdd)], list(reversed(keys[1:4])))
        douyin_only = ConfirmedReplyScope(None, None, platform="douyin")
        self.assertEqual([row.target.message_key for row in read(douyin_only)], [dy_key])
        self.assertEqual(read(douyin_only, message_key=keys[1]), [])
        row, = read(operator)
        self.assertEqual((row.target.message_key, row.updated_at, row.conversation.operator_id),
                         (keys[1], 200, "operator-A"))
        self.assertEqual(read(operator, message_key=keys[2]), [])
        self.assertEqual(read(operator, message_key=keys[3]), [])
        with self.assertRaises(ValueError):
            read_reconciliation_history(lambda: Session(self.engine), path, "douyin", "shop-A",
                                        kind="unverified", scope=pdd)
        self.assertEqual((path.read_bytes(), self.chat_path.read_bytes()), before)

    def test_rejects_unknown_dispatches_origin_conflicts_and_duplicate_outgoing(self):
        self.add_reply(1, status="SENT_UNVERIFIED")
        self.add_reply(2, platform="pinduoduo", status="ANSWER_PRESENT", state="SETTLED_ANSWER_PRESENT")
        self.add_reply(3, assistant_platform="pinduoduo")
        self.add_reply(4, assistant_buyer="another-buyer")
        self.add_reply(5, draft="不同的回复")
        self.add_reply(6, baseline_outgoing=True)
        self.add_reply(7, outgoing_id="unknown")
        self.add_reply(8, outgoing_id="shared-out")
        self.add_reply(9, outgoing_id="shared-out")
        final = self.add_reply(10, platform="pinduoduo", outgoing_id="shared-out")
        self.assertEqual([row["key"] for row in self.read()], [final])

    def test_unavailable_evidence_is_distinct_from_an_empty_history(self):
        self.assertEqual(self.read(), [])
        missing = Path(self.folder.name) / "file-not-created.sqlite3"
        self.assertIsNone(read_confirmed_replies(lambda: Session(self.engine), missing))
        self.assertFalse(missing.exists())

    def test_reconciliation_reads_current_outcome_and_exact_question_without_writing(self):
        from ui.reply_quality_history import ReconciliationTarget, read_reconciliation_message

        waiting = self.add_reply(11, status="SENT_UNVERIFIED", platform="pinduoduo", state="SUBMITTED")
        wrong_buyer = self.add_reply(12, status="SENT_UNVERIFIED", assistant_buyer="other")
        settled = self.add_reply(13, status="CANCELLED", include_question=False)
        with closing(sqlite3.connect(self.ledger)) as ledger, ledger:
            ledger.execute("CREATE TABLE reception_settlement_audit_v1 (message_key TEXT, status_before TEXT)")
            ledger.execute("INSERT INTO reception_settlement_audit_v1 VALUES (?, ?)", (settled, "SENT_UNVERIFIED"))
        before = (self.ledger.read_bytes(), self.chat_path.read_bytes())

        def lookup(key, platform):
            target = ReconciliationTarget(key, platform, "shop-A", "buyer-A")
            return read_reconciliation_message(lambda: Session(self.engine), self.ledger, target)

        record = lookup(waiting, "pinduoduo")
        self.assertEqual(record["status"], "SENT_UNVERIFIED")
        self.assertEqual(record["source_text"], "什么时候发货？")
        self.assertFalse(record["ttl_settled"])
        self.assertTrue(record["submitted"])
        self.assertFalse(lookup(waiting, "douyin")["submitted"])
        self.assertEqual(lookup(waiting, "douyin")["source_text"], "")
        self.assertEqual(lookup(wrong_buyer, "douyin")["source_text"], "")
        record = lookup(settled, "douyin")
        self.assertEqual(record["status"], "CANCELLED")
        self.assertTrue(record["ttl_settled"])
        self.assertEqual(record["source_text"], "")
        self.assertIsNone(lookup("a" * 64, "douyin"))
        self.assertEqual((self.ledger.read_bytes(), self.chat_path.read_bytes()), before)

    def test_cancellation_history_finds_older_records_and_labels_only_current_settlement(self):
        early = self.add_reply(1, status="CANCELLED")
        stale_audit = self.add_reply(2, status="CANCELLED")
        self.add_reply(3, status="CANCELLED", assistant_platform="pinduoduo")
        self.add_reply(4, status="CANCELLED", assistant_buyer="another-buyer")
        other_platform = self.add_reply(5, status="CANCELLED", platform="pinduoduo")
        for index in range(6, 35):
            self.add_reply(index)
        with closing(sqlite3.connect(self.ledger)) as ledger, ledger:
            ledger.execute("CREATE TABLE reception_settlement_audit_v1 "
                           "(message_key TEXT PRIMARY KEY, settled_at REAL, status_before TEXT)")
            ledger.executemany("INSERT INTO reception_settlement_audit_v1 VALUES (?,?,?)",
                               [(early, 101, "SENT_UNVERIFIED"), (stale_audit, 75, "SENT_UNVERIFIED")])
        with closing(sqlite3.connect(self.chat_path)) as chat, chat:
            chat.execute("UPDATE chat_records SET platform='' WHERE id IN "
                         "(SELECT chat_record_id FROM reception_ingest_v1 WHERE message_key=?)", (early,))
        before = self.ledger.read_bytes(), self.chat_path.read_bytes()
        factory = lambda: Session(self.engine)

        records = read_cancelled_history(factory, self.ledger, "douyin", "shop-A")
        self.assertEqual([row.target.message_key for row in records], [stale_audit, early])
        self.assertEqual([row.ttl_settled for row in records], [False, True])
        self.assertEqual(records[1].source_text, "什么时候发货？")
        self.assertEqual(records[1].reply_text, "")
        exact = read_cancelled_history(factory, self.ledger, "douyin", "shop-A", message_key=early)
        self.assertEqual(exact[0].reply_text, "已核对，今天发出。")
        self.assertIsNone(exact[0].conversation)
        self.assertFalse(read_cancelled_history(factory, self.ledger, "douyin", "other-shop"))
        self.assertEqual([row.target.message_key for row in
                          read_cancelled_history(factory, self.ledger, "pinduoduo", "shop-A")], [other_platform])
        self.assertEqual((self.ledger.read_bytes(), self.chat_path.read_bytes()), before)

        with closing(sqlite3.connect(self.ledger)) as ledger, ledger:
            ledger.execute("UPDATE reception_messages SET status='ANSWER_PRESENT' WHERE message_key=?", (early,))
        self.assertEqual(read_cancelled_history(factory, self.ledger, "douyin", "shop-A", message_key=early), [])

    def test_cancellation_history_can_attribute_attempts_without_chat(self):
        from core.reception_auto_reply import _Ledger
        from core.reception_douyin_attempts import DouyinAttemptStore
        from core.reception_receipts import PddReceiptContext, PddReceiptStore, receipt_message_key

        path = Path(self.folder.name) / "unlinked.sqlite3"
        _Ledger(path)
        DouyinAttemptStore(path)
        pdd = PddReceiptStore(path)
        pdd_key = receipt_message_key(platform="pinduoduo", shop_id="shop-A", customer_id="buyer-A",
                                      conversation_id="buyer-A", source_message_id="pdd-input")
        pdd_context = PddReceiptContext(pdd_key, "pdd-reservation", "pinduoduo", "shop-A", "operator-A",
                                        "buyer-A", "buyer-A", "pdd-input", "买家原话", "草稿",
                                        ("pdd-input",), 200.0)
        dy_scope = ("douyin", "shop-A", "buyer-A", "conversation-A", "douyin-input")
        dy_key = hashlib.sha256(json.dumps(dy_scope, separators=(",", ":")).encode("utf-8")).hexdigest()
        dy_context = dict(platform="douyin", shop_id="shop-A", customer_id="buyer-A",
                          operator_id="operator-A", conversation_id="conversation-A", source_message_id="douyin-input",
                          document_epoch="1:document", candidate_sha256="1" * 64, baseline_message_ids=["douyin-input"])
        with closing(sqlite3.connect(path)) as ledger, ledger:
            ledger.executemany("INSERT INTO reception_messages VALUES (?,?,?)",
                               [(dy_key, "CANCELLED", 200), (pdd_key, "SENT_UNVERIFIED", 200),
                                ("9" * 64, "CANCELLED", 201)])
            ledger.execute("INSERT INTO douyin_attempt_evidence_v1 "
                           "(message_key, reservation_id, context_json, created_at, state) VALUES (?,?,?,?,?)",
                           (dy_key, "dy-reservation", json.dumps(dy_context, sort_keys=True, separators=(",", ":")),
                            199, "NOT_SENT"))
        pdd.save_before_send(pdd_context)
        with closing(sqlite3.connect(path)) as ledger, ledger:
            ledger.execute("UPDATE reception_messages SET status='CANCELLED' WHERE message_key=?", (pdd_key,))
        factory = lambda: Session(self.engine)
        before = path.read_bytes(), self.chat_path.read_bytes()
        for platform, key in (("douyin", dy_key), ("pinduoduo", pdd_key)):
            with self.subTest(platform=platform):
                rows = read_cancelled_history(factory, path, platform, "shop-A")
                self.assertEqual([row.target.message_key for row in rows], [key])
                self.assertEqual(rows[0].source_text, "")
                self.assertEqual(rows[0].reply_text, "")
                exact, = read_cancelled_history(factory, path, platform, "shop-A", message_key=key)
                expected = ("conversation-A", "douyin-input") if platform == "douyin" else ("buyer-A", "pdd-input")
                self.assertEqual(exact.conversation.target, rows[0].target)
                self.assertEqual((exact.conversation.conversation_id, exact.conversation.source_id), expected)
        self.assertEqual((path.read_bytes(), self.chat_path.read_bytes()), before)

        with closing(sqlite3.connect(path)) as ledger, ledger:
            dy_context["shop_id"] = "other-shop"
            ledger.execute("UPDATE douyin_attempt_evidence_v1 SET context_json=? WHERE message_key=?",
                           (json.dumps(dy_context, sort_keys=True, separators=(",", ":")), dy_key))
        self.assertEqual(read_cancelled_history(factory, path, "douyin", "other-shop"), [])
        self.assertEqual(read_cancelled_history(factory, path, "douyin", "shop-A"), [])


if __name__ == "__main__":
    unittest.main()
