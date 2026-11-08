# -*- coding: utf-8 -*-
"""B-37 按源 ID 定位接待记录：时间线与店铺事件（只读，降级安全）。"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from core.reception_record_lookup import pending_send_reviews, record_timeline, shop_events
from core.reception_chat_record_bridge import ReceptionChatRecordBridge
from database.models import Base


class LookupHarness(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.engine = create_engine(f"sqlite:///{Path(self.folder.name) / 'db.sqlite3'}",
                                    poolclass=NullPool)
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)
        self.addCleanup(self.engine.dispose)
        self.bridge = ReceptionChatRecordBridge(session_factory=self.session_factory)
        self.ledger = Path(self.folder.name) / "ledger.sqlite3"

    def snapshot(self, text="你好", shop="854014318", uid="buyer-1", mid="m-1"):
        from core.reception_auto_reply import ReceptionSnapshot
        return ReceptionSnapshot(platform="pinduoduo", session_id="s-1", shop_id=shop,
                                 operator_id="op", customer_uid=uid,
                                 conversation_id="c-1", message_id=mid, source_text=text,
                                 page_epoch="1", observed_at=1000.0, identity_verified=True,
                                 direction="incoming", is_latest=True, is_unreplied=True,
                                 page_ready=True, observation_complete=True)

    def seed_send(self, message_key="k" * 64, reply="48小时内发货"):
        """走真实桥写入买家消息与回复，并造一条账本终态。"""
        import sqlite3
        import time
        # 真实桥语义：同一轮的买家消息与回复共用同一 message_key。
        self.assertTrue(self.bridge.record_buyer_message(self.snapshot(text="多久发货？"),
                                                         message_key=message_key))
        self.assertTrue(self.bridge.record_reply(self.snapshot(), reply, message_key=message_key))
        con = sqlite3.connect(self.ledger)
        try:
            con.execute("CREATE TABLE IF NOT EXISTS reception_messages "
                        "(message_key TEXT PRIMARY KEY, status TEXT, updated_at REAL)")
            con.execute("INSERT INTO reception_messages VALUES (?,?,?)",
                        (message_key, "SENT", time.time()))
            con.commit()
        finally:
            con.close()
        return message_key


class RecordTimelineTests(LookupHarness):
    def test_timeline_joins_ingest_records_and_ledger(self):
        key = self.seed_send()
        timeline = record_timeline(self.session_factory, ledger_path=self.ledger,
                                   message_key=key)
        self.assertIsNotNone(timeline)
        self.assertEqual(timeline["send_status"], "SENT")
        self.assertEqual([e["role"] for e in timeline["events"]], ["customer", "assistant"])
        self.assertEqual(timeline["events"][0]["content"], "多久发货？")
        self.assertEqual(timeline["events"][1]["content"], "48小时内发货")

    def test_missing_ledger_file_degrades_without_creating_it(self):
        key = self.seed_send()
        absent = Path(self.folder.name) / "absent.sqlite3"
        timeline = record_timeline(self.session_factory, ledger_path=absent, message_key=key)
        self.assertIsNotNone(timeline)
        self.assertIsNone(timeline["send_status"])
        self.assertFalse(absent.exists())

    def test_unknown_key_returns_none(self):
        self.assertIsNone(record_timeline(self.session_factory, ledger_path=self.ledger,
                                          message_key="x" * 64))
        self.assertIsNone(record_timeline(self.session_factory, ledger_path=self.ledger,
                                          message_key=""))
        self.assertIsNone(record_timeline(self.session_factory, ledger_path=self.ledger,
                                          message_key=None))

    def test_timeline_surfaces_ttl_settlement_provenance(self):
        key = self.seed_send()
        import sqlite3
        con = sqlite3.connect(self.ledger)
        try:
            con.execute("UPDATE reception_messages SET status='CANCELLED' "
                        "WHERE message_key=?", (key,))
            con.execute("CREATE TABLE IF NOT EXISTS reception_settlement_audit_v1 "
                        "(message_key TEXT PRIMARY KEY, settled_at REAL NOT NULL, "
                        "ttl_seconds REAL NOT NULL, status_before TEXT NOT NULL)")
            con.execute("INSERT INTO reception_settlement_audit_v1 VALUES (?,?,?,?)",
                        (key, time.time(), 6 * 3600, "SENT_UNVERIFIED"))
            con.commit()
        finally:
            con.close()
        timeline = record_timeline(self.session_factory, ledger_path=self.ledger,
                                   message_key=key)
        self.assertEqual(timeline["send_status"], "CANCELLED")
        self.assertEqual(timeline["settlement"]["kind"], "ttl_auto")
        self.assertEqual(timeline["settlement"]["ttl_seconds"], 6 * 3600)

    def test_legacy_db_without_ingest_table_returns_none(self):
        # 桥没跑过的库连 reception_ingest_v1 都没有：时间线返回 None 不抛错。
        key = self.seed_send()
        import sqlalchemy
        bare = create_engine(f"sqlite:///{Path(self.folder.name) / 'bare.sqlite3'}",
                             poolclass=NullPool)
        with bare.begin() as conn:
            conn.execute(sqlalchemy.text(
                "CREATE TABLE chat_records (id INTEGER PRIMARY KEY, shop_key VARCHAR(200))"))
        self.assertIsNone(record_timeline(sessionmaker(bind=bare),
                                          ledger_path=self.ledger, message_key=key))


class ShopEventsTests(LookupHarness):
    def test_events_carry_message_key_and_status(self):
        key = self.seed_send()
        events = shop_events(self.session_factory, ledger_path=self.ledger,
                             platform="pinduoduo", shop_id="854014318")
        self.assertEqual(len(events), 2)
        self.assertEqual({e["role"] for e in events}, {"customer", "assistant"})
        by_role = {e["role"]: e for e in events}
        self.assertEqual(by_role["assistant"]["message_key"], key)
        self.assertEqual(by_role["assistant"]["send_status"], "SENT")
        self.assertEqual(by_role["customer"]["content"], "多久发货？")

    def test_other_shop_excluded_and_limit_applies(self):
        self.seed_send()
        self.assertTrue(self.bridge.record_buyer_message(
            self.snapshot(text="另一家店的询问", shop="167725850", uid="buyer-2", mid="m-2")))
        events = shop_events(self.session_factory, ledger_path=self.ledger,
                             platform="pinduoduo", shop_id="854014318", limit=1)
        self.assertEqual(len(events), 1)
        self.assertTrue(all(e["shop_key"] != "167725850" for e in events))
        self.assertEqual(shop_events(self.session_factory, ledger_path=self.ledger,
                                     shop_id=""), [])

    def test_bad_input_returns_empty(self):
        self.assertEqual(shop_events(self.session_factory, ledger_path=self.ledger,
                                     shop_id=None), [])
        self.assertEqual(shop_events(self.session_factory, ledger_path=self.ledger,
                                     shop_id="854014318", limit=0), [])


class PendingSendReviewsTests(LookupHarness):
    def _seed_ledger(self):
        import sqlite3
        con = sqlite3.connect(self.ledger)
        try:
            con.execute("CREATE TABLE IF NOT EXISTS reception_messages "
                        "(message_key TEXT PRIMARY KEY, status TEXT, updated_at REAL)")
            con.execute("CREATE TABLE IF NOT EXISTS reception_message_owners_v1 "
                        "(message_key TEXT PRIMARY KEY, owner TEXT)")
            con.execute("CREATE TABLE IF NOT EXISTS reception_store_unverified_v1 "
                        "(store_key TEXT PRIMARY KEY, message_key TEXT, owner TEXT)")
            con.execute("INSERT INTO reception_messages VALUES (?,?,?)",
                        ("u" * 64, "SENT_UNVERIFIED", time.time() - 7 * 3600))
            con.execute("INSERT INTO reception_messages VALUES (?,?,?)",
                        ("n" * 64, "SENT_UNVERIFIED", time.time() - 60))
            con.execute("INSERT INTO reception_messages VALUES (?,?,?)",
                        ("s" * 64, "SENT", time.time() - 30))
            con.execute("INSERT INTO reception_message_owners_v1 VALUES (?,?)",
                        ("u" * 64, "1" * 32))
            con.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?)",
                        ("f" * 64, "u" * 64, "1" * 32))
            con.commit()
        finally:
            con.close()

    def test_reviews_list_unverified_and_guards(self):
        self._seed_ledger()
        view = pending_send_reviews(self.ledger, settle_ttl_seconds=6 * 3600)
        self.assertEqual(len(view["unverified"]), 2)
        self.assertEqual(len(view["store_guards"]), 1)
        by_key = {e["message_key"]: e for e in view["unverified"]}
        self.assertTrue(by_key["u" * 64]["stale"])
        self.assertFalse(by_key["n" * 64]["stale"])
        self.assertEqual(by_key["u" * 64]["owner"], "1" * 32)
        self.assertEqual(view["store_guards"][0]["store_key"], "f" * 64)

    def test_missing_tables_degrade_to_empty(self):
        self.ledger.write_bytes(b"")  # 空库：无任何表
        view = pending_send_reviews(self.ledger)
        self.assertEqual(view, {"unverified": [], "store_guards": []})

    def test_missing_ledger_file_degrades_without_creating_it(self):
        absent = Path(self.folder.name) / "absent2.sqlite3"
        view = pending_send_reviews(absent)
        self.assertEqual(view, {"unverified": [], "store_guards": []})
        self.assertFalse(absent.exists())


if __name__ == "__main__":
    unittest.main()
