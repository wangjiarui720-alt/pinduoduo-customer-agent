"""B-32 聊天学习收割 + 入库桥平台可追溯性。"""
import tempfile
import unittest
from pathlib import Path

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import NullPool

from core.chat_learning import harvest_pairs, mark_learned, normalize_question
from core.reception_chat_record_bridge import ReceptionChatRecordBridge
from database.models import Base, ChatRecord


class LearningHarness(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.engine = create_engine(f"sqlite:///{Path(self.folder.name) / 'db.sqlite3'}",
                                    poolclass=NullPool)
        Base.metadata.create_all(self.engine)
        self.session_factory = sessionmaker(bind=self.engine)
        self.addCleanup(self.engine.dispose)
        self.bridge = ReceptionChatRecordBridge(session_factory=self.session_factory)

    def snapshot(self, platform="pinduoduo", shop="854014318", uid="buyer-1",
                 message_id="m-1", text="你好"):
        from core.reception_auto_reply import ReceptionSnapshot
        return ReceptionSnapshot(platform=platform, session_id="s-1", shop_id=shop,
                                 operator_id="op", customer_uid=uid,
                                 conversation_id="c-1", message_id=message_id, source_text=text,
                                 page_epoch="1", observed_at=1000.0, identity_verified=True,
                                 direction="incoming", is_latest=True, is_unreplied=True,
                                 page_ready=True, observation_complete=True)


class BridgePlatformTests(LearningHarness):
    def test_records_carry_platform(self):
        self.assertTrue(self.bridge.record_buyer_message(self.snapshot(text="请问多久发货？")))
        self.assertTrue(self.bridge.record_reply(self.snapshot(), "48小时内发货", message_key="m-2:a"))
        with self.session_factory() as session:
            rows = session.query(ChatRecord).order_by(ChatRecord.id).all()
        self.assertEqual([r.platform for r in rows], ["pinduoduo", "pinduoduo"])
        self.assertEqual([r.role for r in rows], ["customer", "assistant"])

    def test_migration_on_legacy_table_without_platform(self):
        # 模拟旧库：先建无 platform 列的表，再走桥的幂等迁移。
        import sqlalchemy
        legacy = create_engine(f"sqlite:///{Path(self.folder.name) / 'legacy.sqlite3'}",
                               poolclass=NullPool)
        with legacy.begin() as conn:
            conn.execute(sqlalchemy.text(
                "CREATE TABLE chat_records (id INTEGER PRIMARY KEY, shop_key VARCHAR(200),"
                " shop_name VARCHAR(100), customer_uid VARCHAR(100), role VARCHAR(20),"
                " content TEXT, is_learned BOOLEAN, created_at DATETIME)"))
            conn.execute(sqlalchemy.text(
                "INSERT INTO chat_records (shop_key, role, content, is_learned)"
                " VALUES ('s1', 'customer', '旧数据', 0)"))
        from core.reception_chat_record_bridge import _ensure_platform_columns
        bridge = ReceptionChatRecordBridge(session_factory=sessionmaker(bind=legacy))
        legacy_session = sessionmaker(bind=legacy)
        with legacy_session() as session:
            connection = session.connection()
            Base.metadata.create_all(bind=connection)
            connection.exec_driver_sql(
                "CREATE TABLE IF NOT EXISTS reception_ingest_v1 (message_key TEXT NOT NULL,"
                " role TEXT NOT NULL, chat_record_id INTEGER, created_at TEXT NOT NULL"
                " DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY (message_key, role))")
            _ensure_platform_columns(connection)
            session.commit()
        with legacy_session() as session:
            row = session.query(ChatRecord).first()
        self.assertEqual(row.platform, "")
        self.assertTrue(bridge.record_buyer_message(self.snapshot(text="这个有货吗")))
        with legacy_session() as session:
            platforms = [r.platform for r in session.query(ChatRecord).all()]
        self.assertEqual(platforms, ["", "pinduoduo"])


class HarvestTests(LearningHarness):
    def seed(self, shop="854014318", uid="buyer-1", platform="pinduoduo",
             messages=(("customer", "这个衣服会起球吗"), ("assistant", "正常穿着不起球，请放心")),
             *, learned=False):
        with self.session_factory() as session:
            for role, text in messages:
                session.add(ChatRecord(shop_key=shop, shop_name="美姿", customer_uid=uid,
                                       role=role, content=text, platform=platform,
                                       is_learned=learned))
            session.commit()

    def test_pairs_adjacent_customer_assistant(self):
        self.seed()
        pairs = harvest_pairs(self.session_factory)
        self.assertEqual(len(pairs), 1)
        pair = pairs[0]
        self.assertEqual((pair["platform"], pair["shop_key"]), ("pinduoduo", "854014318"))
        self.assertEqual(pair["question"], "这个衣服会起球吗")
        self.assertEqual(pair["answer"], "正常穿着不起球，请放心")
        self.assertIsNotNone(pair["customer_record_id"])
        self.assertIsNotNone(pair["assistant_record_id"])

    def test_human_rows_do_not_become_answers(self):
        self.seed(messages=(("customer", "可以便宜一点吗"), ("human", "亲，报价单发您")))
        self.assertEqual(harvest_pairs(self.session_factory), [])

    def test_quality_gates(self):
        self.seed(messages=(("customer", "在吗"), ("assistant", "在的")))  # 问题太短
        self.seed(uid="buyer-2",
                  messages=(("customer", "多少钱包邮呀"), ("assistant", "多少钱包邮呀")))  # 问答同文
        self.assertEqual(harvest_pairs(self.session_factory), [])

    def test_learned_rows_are_skipped(self):
        self.seed(learned=True)
        self.assertEqual(harvest_pairs(self.session_factory), [])

    def test_dedupe_same_question_keeps_latest_pair(self):
        self.seed()
        self.seed(uid="buyer-2",
                  messages=(("customer", "这个衣服会起球吗？"), ("assistant", "新版面料已改进")))
        pairs = harvest_pairs(self.session_factory)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["answer"], "新版面料已改进")

    def test_platforms_are_grouped_separately(self):
        self.seed()
        self.seed(shop="854014318", uid="buyer-1", platform="douyin")
        pairs = harvest_pairs(self.session_factory)
        self.assertEqual(sorted(p["platform"] for p in pairs), ["douyin", "pinduoduo"])

    def test_unlinked_question_and_answer_must_share_shop_platform_and_buyer(self):
        for index, (shop, uid, platform) in enumerate((
                ("second", "buyer-1", "pinduoduo"),
                ("854014318", "buyer-2", "pinduoduo"),
                ("854014318", "buyer-1", "douyin"))):
            with self.subTest(scope=index):
                with self.session_factory() as session:
                    session.query(ChatRecord).delete()
                    session.commit()
                self.seed(messages=(("customer", "这件衣服用的什么面料？"),))
                self.seed(shop=shop, uid=uid, platform=platform, messages=(("assistant", "本款是纯棉面料。"),))
                self.assertEqual(harvest_pairs(self.session_factory), [])

    def test_mark_learned_only_touches_assistant_rows(self):
        self.seed()
        pairs = harvest_pairs(self.session_factory)
        marked = mark_learned(self.session_factory, record_ids=[
            pairs[0]["assistant_record_id"], pairs[0]["customer_record_id"]])
        self.assertEqual(marked, 1)
        with self.session_factory() as session:
            flags = {r.role: r.is_learned for r in session.query(ChatRecord).all()}
        self.assertEqual(flags, {"customer": False, "assistant": True})
        self.assertEqual(harvest_pairs(self.session_factory), [])

    def test_mark_learned_ignores_bad_input(self):
        self.seed()
        self.assertEqual(mark_learned(self.session_factory, record_ids=[]), 0)
        self.assertEqual(mark_learned(self.session_factory, record_ids=["abc", None]), 0)

    def test_harvest_degrades_on_legacy_table_without_platform_column(self):
        # 生产库可能尚未迁移（create_all 不加列、桥要等首次写入才迁移）：
        # 收割是读取路径，必须按 platform='' 降级而不是整体返回空。
        import sqlalchemy
        legacy = create_engine(f"sqlite:///{Path(self.folder.name) / 'legacy2.sqlite3'}",
                               poolclass=NullPool)
        with legacy.begin() as conn:
            conn.execute(sqlalchemy.text(
                "CREATE TABLE chat_records (id INTEGER PRIMARY KEY, shop_key VARCHAR(200),"
                " shop_name VARCHAR(100), customer_uid VARCHAR(100), role VARCHAR(20),"
                " content TEXT, is_learned BOOLEAN, created_at DATETIME)"))
            conn.execute(sqlalchemy.text(
                "INSERT INTO chat_records (shop_key, role, content, is_learned) VALUES"
                " ('854014318', 'customer', '这个衣服会起球吗', 0),"
                " ('854014318', 'assistant', '正常穿着不起球，请放心', 0)"))
        pairs = harvest_pairs(sessionmaker(bind=legacy))
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0]["platform"], "")
        self.assertEqual(pairs[0]["question"], "这个衣服会起球吗")


class NormalizeTests(unittest.TestCase):
    def test_normalization_ignores_punctuations_and_case(self):
        self.assertEqual(normalize_question("有货吗？"), normalize_question("有货吗!"))
        self.assertEqual(normalize_question("A B"), normalize_question("ab"))


if __name__ == "__main__":
    unittest.main()
