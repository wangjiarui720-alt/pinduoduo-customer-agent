"""交付自检脚本及其只读数据库检查。"""
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from scripts import verify_delivery as vd


class VerifyDeliveryTests(unittest.TestCase):
    def setUp(self):
        vd.RESULTS.clear()

    def tearDown(self):
        vd.RESULTS.clear()

    def test_flat_collects_nested_keys(self):
        keys = vd._flat({"llm": {"api_key": 1, "model_name": "x"}, "db_path": ""})
        self.assertIn("llm", keys)
        self.assertIn("llm.api_key", keys)
        self.assertIn("db_path", keys)

    def test_record_appends_result(self):
        vd.record("PASS", "示例", "ok")
        self.assertEqual(vd.RESULTS, [("PASS", "示例", "ok")])

    def test_model_key_check_only_verifies_configuration(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(vd, "ROOT", Path(folder)):
            path = Path(folder) / "config.json"
            for data, level in (({"llm": {"api_key": 42}}, "FAIL"),
                                ({"llm": {"api_key": "fixture-key"}}, "PASS")):
                with self.subTest(level=level):
                    path.write_text(json.dumps(data), encoding="utf-8")
                    vd.RESULTS.clear()
                    vd.check_config()
                    self.assertEqual(vd.RESULTS[0][:2], (level, "模型密钥"))
                    self.assertNotIn("fixture-key", vd.RESULTS[0][2])
                    if level == "PASS":
                        self.assertIn("生成可用性待测试", vd.RESULTS[0][2])

    def test_python_version_check_runs(self):
        vd.check_python()
        self.assertEqual(len(vd.RESULTS), 1)
        self.assertIn(vd.RESULTS[0][0], {"PASS", "FAIL"})

    def test_main_returns_exit_code(self):
        code = vd.main()
        self.assertIn(code, (0, 1))
        self.assertTrue(vd.RESULTS)

    def test_missing_tables_are_reported_without_changing_database(self):
        with tempfile.TemporaryDirectory(prefix="vutide-delivery-") as folder:
            database = Path(folder) / "交付 样本#1.db"
            with closing(sqlite3.connect(database)) as conn:
                conn.execute("CREATE TABLE shops (id INTEGER PRIMARY KEY)")
            before = database.read_bytes()

            with patch.object(vd, "_db_path", return_value=database):
                vd.check_database()

            self.assertEqual(len(vd.RESULTS), 1)
            level, name, detail = vd.RESULTS[0]
            self.assertEqual((level, name), ("FAIL", "数据库"))
            self.assertIn("缺表", detail)
            self.assertIn("customer_service_knowledge", detail)
            self.assertEqual(database.read_bytes(), before)

    def test_receipt_check_counts_confirmed_outbound_evidence_in_window(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "receipts.sqlite3"
            with closing(sqlite3.connect(path)) as conn:
                conn.executescript("""
                    CREATE TABLE reception_messages (message_key TEXT, status TEXT);
                    INSERT INTO reception_messages VALUES ('dy', 'SENT'), ('held', 'SENT_UNVERIFIED'),
                        ('pdd', 'SENT'), ('other-answer', 'ANSWER_PRESENT'), ('old', 'ANSWER_PRESENT'),
                        ('legacy', 'SENT');
                    CREATE TABLE douyin_attempt_evidence_v1
                        (message_key TEXT, state TEXT, created_at REAL, outgoing_message_id TEXT, context_json TEXT);
                    INSERT INTO douyin_attempt_evidence_v1 VALUES
                        ('dy', 'SENT', 20, 'private-dy', '{"shop_id":"private-dy-shop"}'),
                        ('dy', 'SENT', 20, 'private-dy', 'legacy text'),
                        ('held', 'SENT', 20, 'private-held', '{"shop_id":"private-held-shop"}');
                    CREATE TABLE reception_receipts_v1 (message_key TEXT, platform TEXT, state TEXT,
                        created_at REAL, confirmed_at REAL, outgoing_message_id TEXT);
                    INSERT INTO reception_receipts_v1 VALUES
                        ('pdd', 'pinduoduo', 'SETTLED_SENT', 20, 21, 'private-pdd'),
                        ('pdd', 'pinduoduo', 'CONFIRMED', 20, 21, 'private-pdd-duplicate'),
                        ('other-answer', 'pinduoduo', 'CONFIRMED', 20, 21, 'private-other'),
                        ('legacy', 'pinduoduo', 'CONFIRMED', 20, 21, 'private-legacy'),
                        ('old', 'pinduoduo', 'CONFIRMED', 10, 25, 'private-old'),
                        ('unverified', 'pinduoduo', 'SUBMITTED', 20, NULL, 'private-unverified');
                    ALTER TABLE reception_receipts_v1 ADD COLUMN shop_id TEXT;
                    UPDATE reception_receipts_v1 SET shop_id='private-pdd-shop' WHERE message_key='pdd';
                    UPDATE reception_receipts_v1 SET shop_id='private-other-shop' WHERE message_key='other-answer';
                """)
            before = path.read_bytes()
            vd.check_platform_receipts(path, 20)
            self.assertEqual(vd.RESULTS[0][0], "PASS")
            self.assertIn("抖音 1 条，拼多多 1 条", vd.RESULTS[0][2])
            self.assertIn("覆盖抖音 1 家、拼多多 1 家", vd.RESULTS[0][2])
            self.assertIn("另有 2 条仅确认平台已有答复", vd.RESULTS[0][2])
            self.assertNotIn("private", vd.RESULTS[0][2])
            vd.check_platform_receipts(path, 30)
            self.assertEqual(vd.RESULTS[1][0], "WARN")
            self.assertEqual(path.read_bytes(), before)

    def test_knowledge_bindings_match_platform_and_hide_identifiers(self):
        with tempfile.TemporaryDirectory() as folder, closing(sqlite3.connect(":memory:")) as conn:
            conn.executescript("""
                CREATE TABLE channels (id INTEGER PRIMARY KEY, channel_name TEXT);
                INSERT INTO channels VALUES (1, 'douyin'), (2, 'pinduoduo');
                CREATE TABLE shops (channel_id INTEGER, shop_id TEXT);
                INSERT INTO shops VALUES (2, 'private-shared-id'), (1, 'private-duplicate'),
                    (1, 'private-duplicate');
            """)
            sessions = Path(folder) / "sessions.json"
            sessions.write_text(json.dumps({"schema_version": 1, "sessions": {
                "dy": {"platform": "douyin", "shop_id": "private-shared-id", "identity_verified": True},
                "pdd": {"platform": "pinduoduo", "shop_id": "private-shared-id", "identity_verified": True},
                "duplicate": {"platform": "douyin", "shop_id": "private-duplicate", "identity_verified": True},
                "unverified": {"platform": "douyin", "shop_id": "ignored", "identity_verified": False},
            }}), encoding="utf-8")
            vd.check_knowledge_bindings(conn, sessions)
            level, name, detail = vd.RESULTS[0]
            self.assertEqual((level, name), ("WARN", "本店知识库关联"))
            self.assertIn("抖音已关联 0/2 家，缺少 1 家，多条记录 1 家", detail)
            self.assertIn("拼多多已关联 1/1 家", detail)
            self.assertIn("创建本店知识库", detail)
            self.assertNotIn("private", detail)


if __name__ == "__main__":
    unittest.main()
