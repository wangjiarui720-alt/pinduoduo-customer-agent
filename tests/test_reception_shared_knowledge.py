"""Same in-memory legacy DB, explicit source references; no platform or LLM."""
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from core.reception_reply_engine import ReceptionReplyEngine, _read_local_knowledge, list_shared_knowledge_sources
from core.reception_shop_settings import (DEFAULT_SETTINGS, ReceptionShopSettingsError,
    ReceptionShopSettingsStore, normalize_knowledge_source)


SOURCE = {"internal_shop_id": 1, "channel_name": "pinduoduo", "official_shop_id": "source-official"}


class SharedKnowledgeDatabaseTests(unittest.TestCase):
    def setUp(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from database.models import (Base, Channel, Shop, ProductKnowledge, CustomerServiceKnowledge,
            KnowledgeMetaEntry, PresaleKnowledge)
        self.sql = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.sql)
        self.addCleanup(self.sql.dispose)
        self.sessions = sessionmaker(bind=self.sql, expire_on_commit=False)
        with self.sessions() as s:
            s.add_all([Channel(id=1, channel_name="pinduoduo"), Channel(id=2, channel_name="douyin")])
            s.add_all([Shop(id=1, channel_id=1, shop_id="source-official", shop_name="Shared label"),
                Shop(id=2, channel_id=2, shop_id="target-official", shop_name="Target label"),
                Shop(id=3, channel_id=1, shop_id="different-official", shop_name="Shared label")])
            s.add_all([ProductKnowledge(id=1, shop_id=1, goods_id=101, goods_name="Source A", extracted_content="PRODUCT_A_FACT"),
                ProductKnowledge(id=2, shop_id=1, goods_id=202, goods_name="Source B", extracted_content="PRODUCT_B_FACT")])
            s.add_all([
                CustomerServiceKnowledge(id=1, shop_id=1, title="营业时间几点", content="GENERAL_CS_A", tags="scene_kb,售前"),
                CustomerServiceKnowledge(id=2, shop_id=1, title="客服怎么联系", content="GENERAL_CS_B", tags="scene_kb,售前"),
                CustomerServiceKnowledge(id=3, shop_id=1, title="尺寸参数", content="OTHER_GOODS_CS", tags="scene_kb,售前"),
                CustomerServiceKnowledge(id=4, shop_id=1, title="尺寸参数", content="CURRENT_GOODS_CS", tags="scene_kb,售前"),
                CustomerServiceKnowledge(id=5, shop_id=1, title="尺寸参数", content="FAMILY_ONLY_CS", tags="scene_kb,售前"),
                CustomerServiceKnowledge(id=6, shop_id=1, title="尺寸参数", content="TAG_ONLY_OTHER", tags="goods_id:202,scene_kb,售前"),
                CustomerServiceKnowledge(id=7, shop_id=1, title="营业时间几点", content="DISABLED_CS", enabled=False),
                CustomerServiceKnowledge(id=8, shop_id=2, title="客服怎么联系", content="TARGET_OWN_CS", tags="scene_kb,售前"),
                CustomerServiceKnowledge(id=9, shop_id=3, title="客服怎么联系", content="SAME_NAME_OTHER_STORE", tags="scene_kb,售前")])
            s.add_all([
                KnowledgeMetaEntry(id=1, shop_id=1, source_type="customer_service", source_id=1, goods_id=None,
                    scenario="presale", aliases="营业时间几点", answer="GENERAL_META_A", tags="scene_kb,售前"),
                KnowledgeMetaEntry(id=2, shop_id=1, source_type="customer_service", source_id=3, goods_id=202,
                    scenario="presale", aliases="尺寸参数", answer="OTHER_GOODS_META", tags="scene_kb,售前"),
                KnowledgeMetaEntry(id=3, shop_id=1, source_type="customer_service", source_id=4, goods_id=101,
                    scenario="presale", aliases="尺寸参数", answer="CURRENT_GOODS_META", tags="scene_kb,售前"),
                KnowledgeMetaEntry(id=4, shop_id=1, source_type="customer_service", source_id=5, goods_id=None, product_family="family-A",
                    scenario="presale", aliases="尺寸参数", answer="FAMILY_ONLY_META", tags="scene_kb,售前"),
                KnowledgeMetaEntry(id=5, shop_id=1, source_type="product", source_id=1, goods_id=None,
                    scenario="presale", aliases="尺寸参数", answer="PRODUCT_META_WITHOUT_GOODS_FIELD", tags="scene_kb,售前")])
            s.add_all([
                PresaleKnowledge(id=1, shop_id=1, goods_id=None, source_type="manual", aliases="营业时间几点", answer="GENERAL_SCENE_A"),
                PresaleKnowledge(id=2, shop_id=1, goods_id=202, source_type="customer_service", source_id=3,
                    aliases="尺寸参数", answer="OTHER_GOODS_SCENE"),
                PresaleKnowledge(id=3, shop_id=1, goods_id=101, source_type="customer_service", source_id=4,
                    aliases="尺寸参数", answer="CURRENT_GOODS_SCENE"),
                PresaleKnowledge(id=4, shop_id=1, goods_id=None, product_family="family-A", source_type="customer_service", source_id=5,
                    aliases="尺寸参数", answer="FAMILY_ONLY_SCENE")])
            s.commit()

    def read(self, *, platform="douyin", shop="target-official", goods="", query="营业时间几点，客服怎么联系", source=SOURCE):
        return _read_local_knowledge(platform, shop, goods, query, session_factory=self.sessions, knowledge_source=source)

    def test_source_listing_queries_existing_identity_fields_only_and_does_not_construct_service(self):
        from database.knowledge_service import KnowledgeService
        with patch.object(KnowledgeService, "__init__", side_effect=AssertionError("no schema/vector init")):
            rows = list_shared_knowledge_sources(session_factory=self.sessions)
        self.assertEqual(len(rows), 3)
        self.assertTrue(all(set(r) == {"internal_id", "platform", "shop_id", "display_name"} for r in rows))
        self.assertEqual(sum(r["display_name"] == "Shared label" for r in rows), 2)
        self.assertNotEqual(rows[0]["internal_id"], rows[1]["internal_id"])

    def test_no_explicit_selection_keeps_exact_target_store_and_never_guesses_same_name(self):
        text = self.read(source=None)
        self.assertIn("TARGET_OWN_CS", text)
        for other in ("GENERAL_META_A", "GENERAL_CS_B", "SAME_NAME_OTHER_STORE"):
            self.assertNotIn(other, text)
        self.assertEqual(self.read(shop="unbound-target", source=None), "")

    def test_explicit_cross_platform_reference_reads_general_cs_and_meta_from_same_database(self):
        from database.knowledge_service import KnowledgeService
        with patch.object(KnowledgeService, "__init__", side_effect=AssertionError("no migration/network")), \
                patch("database.vector_retriever.VectorRetriever.__init__", side_effect=AssertionError("no vectors")):
            text = self.read()
        self.assertIn("GENERAL_META_A", text)
        self.assertIn("GENERAL_CS_B", text)
        self.assertIn("共享知识参考", text)
        for other in ("TARGET_OWN_CS", "SAME_NAME_OTHER_STORE", "DISABLED_CS", "PRODUCT_A_FACT", "PRODUCT_B_FACT"):
            self.assertNotIn(other, text)

    def test_missing_goods_rejects_product_family_tag_and_metadata_specific_facts(self):
        text = self.read(query="尺寸参数")
        for marker in ("OTHER_GOODS", "CURRENT_GOODS", "FAMILY_ONLY", "TAG_ONLY_OTHER", "PRODUCT_"):
            self.assertNotIn(marker, text)

    def test_cross_source_numeric_goods_collision_is_not_a_product_mapping(self):
        text = self.read(goods="202", query="尺寸参数")
        for marker in ("OTHER_GOODS", "CURRENT_GOODS", "FAMILY_ONLY", "TAG_ONLY_OTHER", "PRODUCT_"):
            self.assertNotIn(marker, text)

    def test_exact_same_shop_goods_keeps_current_product_and_rejects_other_goods(self):
        text = self.read(platform="pinduoduo", shop="source-official", goods="101", query="尺寸参数", source=None)
        self.assertIn("PRODUCT_A_FACT", text)
        self.assertIn("CURRENT_GOODS", text)
        for marker in ("OTHER_GOODS", "PRODUCT_B_FACT", "TAG_ONLY_OTHER", "FAMILY_ONLY"):
            self.assertNotIn(marker, text)

    def test_stale_or_mismatched_source_pointer_does_not_fall_back_to_own_or_first_shop(self):
        for changes in ({"internal_shop_id": 3}, {"channel_name": "douyin"}, {"official_shop_id": "changed"}, {"internal_shop_id": 999}):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "shared_knowledge_source_changed"):
                self.read(source={**SOURCE, **changes})

    def test_explicit_sharing_never_queries_legacy_customer_history_even_same_shop(self):
        from sqlalchemy import event
        def guard(_c, _cursor, statement, *_):
            if any(name in statement.lower() for name in ("manual_review_records", "chat_records", "accounts", "message_inbox")):
                raise AssertionError("shared knowledge must not touch account/customer history")
        event.listen(self.sql, "before_cursor_execute", guard)
        self.read()
        self.read(platform="pinduoduo", shop="source-official")

    def test_disabled_product_metadata_still_excludes_its_product_scoped_cs(self):
        from database.models import KnowledgeMetaEntry
        with self.sessions() as s:
            s.get(KnowledgeMetaEntry, 2).enabled = False
            s.commit()
        text = self.read(query="尺寸参数")
        self.assertNotIn("OTHER_GOODS_CS", text)

    def test_matching_metadata_cannot_override_customer_service_own_other_goods_tag(self):
        from database.models import CustomerServiceKnowledge, KnowledgeMetaEntry, PresaleKnowledge
        with self.sessions() as s:
            s.query(KnowledgeMetaEntry).delete()
            s.query(PresaleKnowledge).delete()
            s.query(CustomerServiceKnowledge).filter(CustomerServiceKnowledge.id != 6).delete()
            s.add(KnowledgeMetaEntry(id=10, shop_id=1, source_type="customer_service", source_id=6,
                goods_id=101, scenario="presale", aliases="unrelated", answer=""))
            s.commit()
        text = self.read(platform="pinduoduo", shop="source-official", goods="101", query="尺寸参数", source=None)
        self.assertNotIn("TAG_ONLY_OTHER", text)

    def test_each_metadata_and_scene_own_scope_must_match_independently(self):
        from database.models import CustomerServiceKnowledge, KnowledgeMetaEntry, PresaleKnowledge
        with self.sessions() as s:
            s.add(CustomerServiceKnowledge(id=10, shop_id=1, title="尺寸参数", content="CONFLICT_CS"))
            s.add(KnowledgeMetaEntry(id=10, shop_id=1, source_type="customer_service", source_id=10,
                goods_id=101, scenario="presale", tags="goods_id:202", aliases="尺寸参数", answer="CONFLICT_META"))
            s.add(PresaleKnowledge(id=10, shop_id=1, goods_id=101, tags="goods_id:202",
                source_type="manual", aliases="尺寸参数", answer="CONFLICT_SCENE"))
            # A matching scene cannot override the linked metadata's own conflict.
            s.add(PresaleKnowledge(id=11, shop_id=1, goods_id=101, source_type="meta_entry", source_id=10,
                aliases="尺寸参数", answer="CONFLICT_LINKED_SCENE"))
            s.commit()
        text = self.read(platform="pinduoduo", shop="source-official", goods="101", query="尺寸参数", source=None)
        self.assertNotIn("CONFLICT_", text)
        self.assertIn("PRODUCT_A_FACT", text)

    def test_family_and_multiple_goods_tag_restrictions_are_not_overridden_by_a_matching_goods_id(self):
        from database.models import CustomerServiceKnowledge, KnowledgeMetaEntry, PresaleKnowledge
        with self.sessions() as s:
            s.add_all([CustomerServiceKnowledge(id=10, shop_id=1, title="尺寸参数", content="DIRECT_FAMILY_CS",
                    tags="goods_id:101,product_family:family-A"),
                CustomerServiceKnowledge(id=11, shop_id=1, title="尺寸参数", content="MULTI_GOODS_CS",
                    tags="goods_id:101,goods_id:202"),
                CustomerServiceKnowledge(id=12, shop_id=1, title="尺寸参数", content="MALFORMED_GOODS_CS",
                    tags="goods_id:101,goods_id:invalid")])
            for index in (10, 11, 12):
                s.add(KnowledgeMetaEntry(id=index, shop_id=1, source_type="customer_service", source_id=index,
                    goods_id=101, scenario="presale", aliases="unrelated", answer=""))
            s.add(PresaleKnowledge(id=10, shop_id=1, goods_id=101, product_family="family-A",
                aliases="尺寸参数", answer="DIRECT_FAMILY_SCENE"))
            s.commit()
        text = self.read(platform="pinduoduo", shop="source-official", goods="101", query="尺寸参数", source=None)
        for marker in ("DIRECT_FAMILY_", "MULTI_GOODS_CS", "MALFORMED_GOODS_CS"):
            self.assertNotIn(marker, text)

    def test_product_metadata_does_not_replace_exact_product_content_with_conflicting_tags(self):
        from database.models import KnowledgeMetaEntry
        from database.knowledge_service import KnowledgeService
        with self.sessions() as s:
            s.add(KnowledgeMetaEntry(id=10, shop_id=1, source_type="product", source_id=1,
                goods_id=101, scenario="presale", tags="goods_id:202", aliases="尺寸参数", answer="CONFLICT_PRODUCT_META"))
            s.commit()
        with patch.object(KnowledgeService, "search_knowledge", side_effect=AssertionError("no broad product metadata fallback")):
            text = self.read(platform="pinduoduo", shop="source-official", goods="101", query="尺寸参数", source=None)
        self.assertNotIn("CONFLICT_PRODUCT_META", text)
        self.assertIn("PRODUCT_A_FACT", text)

    def test_migrated_product_meta_reference_does_not_make_original_cs_or_generic_copy_global(self):
        from database.models import CustomerServiceKnowledge, KnowledgeMetaEntry, PresaleKnowledge
        with self.sessions() as s:
            s.add(CustomerServiceKnowledge(id=10, shop_id=1, title="尺寸参数", content="MIGRATED_PRODUCT_CS", tags="scene_kb,售前"))
            s.add(KnowledgeMetaEntry(id=6, shop_id=1, source_type="customer_service", source_id=10,
                scenario="presale", aliases="尺寸参数", answer="MIGRATED_PRODUCT_META", tags="scene_kb,售前"))
            s.add_all([PresaleKnowledge(id=5, shop_id=1, goods_id=202, source_type="meta_entry", source_id=6,
                aliases="尺寸参数", answer="MIGRATED_PRODUCT_SCENE"),
                PresaleKnowledge(id=6, shop_id=1, goods_id=None, source_type="meta_entry", source_id=6,
                aliases="尺寸参数", answer="MIGRATED_GENERIC_COPY"),
                PresaleKnowledge(id=7, shop_id=1, goods_id=None, source_type="meta_entry", source_id=999,
                aliases="尺寸参数", answer="ORPHAN_META_COPY")])
            s.commit()
        text = self.read(query="尺寸参数")
        self.assertNotIn("MIGRATED_", text)
        self.assertNotIn("ORPHAN_META_COPY", text)

    def test_list_and_read_issue_no_database_mutation_statements(self):
        from sqlalchemy import event
        def only_select(_c, _cursor, statement, *_):
            self.assertTrue(statement.lstrip().upper().startswith("SELECT"), statement)
        event.listen(self.sql, "before_cursor_execute", only_select)
        list_shared_knowledge_sources(session_factory=self.sessions)
        self.read()


class SharedKnowledgeSettingsTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.store = ReceptionShopSettingsStore(Path(self.folder.name) / "settings.json")

    def test_old_four_fields_roundtrip_and_new_optional_reference_are_detached(self):
        old = dict(DEFAULT_SETTINGS)
        self.assertEqual(self.store.save("douyin", "target", old), old)
        self.assertEqual(self.store.get("douyin", "target"), old)
        new = {**old, "knowledge_source": dict(SOURCE)}
        saved = self.store.save("douyin", "target", new)
        self.assertEqual(saved, new)
        saved["knowledge_source"]["internal_shop_id"] = 99
        self.assertEqual(self.store.get("douyin", "target")["knowledge_source"], SOURCE)
        self.store.save("douyin", "target", {**old, "knowledge_source": None})
        self.assertIsNone(self.store.get("douyin", "target")["knowledge_source"])

    def test_source_requires_three_exact_identity_fields_without_credentials_or_coercion(self):
        bad = [True, {}, {**SOURCE, "internal_shop_id": True}, {**SOURCE, "internal_shop_id": "1"},
            {**SOURCE, "internal_shop_id": 0}, {**SOURCE, "internal_shop_id": 2**80}, {**SOURCE, "official_shop_id": " unknown "},
            {**SOURCE, "channel_name": ""}, {**SOURCE, "token": "forbidden"}]
        for source in bad:
            with self.subTest(source=source), self.assertRaises(ReceptionShopSettingsError):
                normalize_knowledge_source(source)
        self.assertFalse(self.store.path.exists())

    def test_copy_preferences_never_copies_or_overwrites_knowledge_source(self):
        other = {"internal_shop_id": 2, "channel_name": "douyin", "official_shop_id": "other-source"}
        self.store.save("pinduoduo", "source", {**DEFAULT_SETTINGS, "knowledge_source": SOURCE})
        self.store.save("douyin", "target", {**DEFAULT_SETTINGS, "knowledge_source": other})
        result = self.store.copy_preferences("pinduoduo", "source", "douyin", "target")
        self.assertEqual(result["knowledge_source"], other)
        new = self.store.copy_preferences("pinduoduo", "source", "douyin", "new-target")
        self.assertNotIn("knowledge_source", new)


class SharedKnowledgeEngineTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_loader_receives_explicit_source_without_replacing_authenticated_target(self):
        client = SimpleNamespace(initialize=AsyncMock(), chat=AsyncMock(return_value=SimpleNamespace(content="您好，请问有什么可以帮您？")))
        gate = SimpleNamespace(evaluate=AsyncMock(return_value=SimpleNamespace(available=True, summary="safe")),
            may_auto_send=Mock(return_value=(True, "safe")))
        with patch("core.reception_reply_engine._read_local_knowledge", return_value="SELECTED_REFERENCE") as read:
            engine = ReceptionReplyEngine(client_factory=lambda _: client, config_loader=lambda: SimpleNamespace(validate=lambda: True),
                gate_factory=lambda: gate, instruction_loader=lambda: "", strategy_resolver=lambda _: None,
                scope_checker=lambda _: SimpleNamespace(allowed=True), shop_settings_loader=lambda *_: {"knowledge_source": SOURCE})
            result = await engine.prepare(source_text="你好", platform="douyin", platform_label="抖音", shop_id="target-official",
                customer_uid="buyer-verified", identity_verified=True)
        read.assert_called_once_with("douyin", "target-official", "", "你好", knowledge_source=SOURCE)
        self.assertTrue(result["may_auto_send"])
        client.chat.assert_awaited_once()
        gate.evaluate.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
