"""Scoped fallback -> durable popup -> confirmed employee answer -> learned case."""
import asyncio
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from core.reception_auto_reply import ReceptionAutoReply
from core.reception_chat_record_bridge import ReceptionChatRecordBridge
from core.reception_followup import ReceptionFollowups, learned_context
from core.shop_fallback_config import clarification_text, set_fallback
from database.models import Base, ChatRecord
from tests.test_reception_chat_record_bridge import snapshot


class FollowupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.engine = create_engine("sqlite:///" + (self.root / "business.db").as_posix())
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(self.engine)
        self.bridge = ReceptionChatRecordBridge(self.sessions)
        self.db = self.bridge.followups

    def reservation(self, key="original", **changes):
        snap = replace(snapshot(), **changes)
        return SimpleNamespace(job=SimpleNamespace(snapshot=snap, message_key=key),
            candidate_text="请您补充文字说明。", followup_reason="answer_unclear")

    def test_retryable_marker_query_and_clear(self):
        res = self.reservation("retry-key")
        self.assertTrue(self.db.record(res, "SENT", retry_after=1000.0))
        self.assertEqual(self.db.retryable(999.0), [])
        cases = self.db.retryable(1000.0)
        self.assertEqual([c["case_key"] for c in cases], ["retry-key"])
        self.assertTrue(self.db.mark_retried("retry-key"))
        self.assertEqual(self.db.retryable(1000.0), [])

    def test_retryable_marker_not_set_without_retry_after(self):
        res = self.reservation("plain-key")
        self.assertTrue(self.db.record(res, "SENT"))
        self.assertEqual(self.db.retryable(999999.0), [])

    def test_scoped_send_through_business_database_restart_and_manual_learning(self):
        flow = ReceptionAutoReply(ledger_path=self.root / "ledger.sqlite", clock=lambda: 1000.,
            reply_engine=lambda _: {"text":"请您补充文字说明。", "may_auto_send":True,
                "reason":"ready", "followup_reason":"answer_unclear"}, chat_record_bridge=self.bridge)
        snap = snapshot(goods_id="321")
        flow.set_enabled(snap.session_id, True)
        flow.observe(replace(snap, message_id="initial"))
        job = flow.observe(snap)
        prep = asyncio.run(flow.prepare(job))
        self.assertEqual(self.db.pending()[0]["delivery"], "PENDING")
        self.assertFalse(self.bridge.record_assistant_message(shop_key=snap.shop_id,customer_uid=snap.conversation_id,
            content=prep.candidate_text,server_id="fallback-out",platform=snap.platform))
        reservation = flow.reserve_send(prep, snap)
        flow.complete_send(reservation, {"status":"SENT", "platform_confirmed":True,
            "reservation_id":reservation.reservation_id, "outgoing_message_id":"fallback-out"})
        self.assertIsNone(flow.observe(snap))
        case = ReceptionFollowups(self.sessions).get(job.message_key)
        self.assertEqual((case["delivery"],case["fallback_id"]), ("SENT","fallback-out"))
        self.assertFalse(self.db.finish(dict(case, shop_id="other"), outgoing_id="human1", reply="人工答复"))
        self.assertFalse(self.db.finish(case, outgoing_id="fallback-out", reply="自动兜底"))
        self.assertFalse(self.db.finish(case, outgoing_id="human1", reply=case["fallback"]))
        self.bridge.record_sent_id("different-ai-job", "other-ai", snap.platform)
        self.assertFalse(self.db.finish(case, outgoing_id="other-ai", reply="其他 AI 答复"))
        self.assertTrue(self.db.finish(case, outgoing_id="human1", reply="本款工作日下午三点发货。"))
        self.assertFalse(self.db.finish(case, outgoing_id="human1", reply="本款工作日下午三点发货。"))
        self.assertEqual(self.db.pending(), [])
        with self.sessions() as session:
            self.assertIn("下午三点", learned_context(session,snap.platform,snap.shop_id,"321",snap.source_text))
            self.assertEqual(learned_context(session,"douyin",snap.shop_id,"321",snap.source_text), "")
            self.assertEqual(learned_context(session,snap.platform,snap.shop_id,"other",snap.source_text), "")
            replies = {r.content:r.is_learned for r in session.scalars(select(ChatRecord).where(ChatRecord.role=="assistant"))}
        self.assertEqual(replies, {"请您补充文字说明。":True, "本款工作日下午三点发货。":False})

    def test_opaque_and_later_buyer_turn_are_recorded_without_training_on_placeholders(self):
        for i, (kind,body) in enumerate((("video","[视频]"),("text","另外咨询一件商品"))):
            res = self.reservation(str(i + 1),source_kind=kind, source_text=body)
            self.assertTrue(self.db.record(res,"SENT_UNVERIFIED"))
            row = self.db.pending(lambda keys: {k:"ANSWER_PRESENT" for k in keys})[0]
            self.assertEqual(row["delivery"], "ANSWER_PRESENT")
            case = self.db.get(row["case_key"])
            self.assertTrue(self.db.finish(case, outgoing_id="out"+str(i),reply="看图后已确认具体情况",use_original_question=False))
        with self.sessions() as session:
            rows = list(session.connection().exec_driver_sql("SELECT learned_question,human_text FROM reception_followup_v1 WHERE handled IS NOT NULL"))
            self.assertEqual(rows, [("", "看图后已确认具体情况")]*2)
            self.assertFalse(learned_context(session,"pinduoduo",snapshot().shop_id,"","[视频]"))

    def test_explicit_media_description_or_buyer_clarification_is_reusable_only_after_staff_answer(self):
        for key in ("labelled", "clarified"):
            case = self.reservation(key,source_kind="video",source_text="[视频]",goods_id="123")
            case.followup_reason = "buyer_video"
            self.db.record(case,"SENT",key+"-fixed")
            row = self.db.get(key)
            if key == "labelled":
                self.assertFalse(self.db.describe(dict(row,buyer_id="other"),"错误会话"))
                self.assertTrue(self.db.describe(row,"视频中的蝴蝶结可以拆吗"))
                question = ""
            else:
                question = "视频里的面料能机洗吗"
            with self.sessions() as db:
                self.assertFalse(learned_context(db, "pinduoduo", snapshot().shop_id,"123","面料能机洗吗"))
            self.assertTrue(self.db.finish(row,outgoing_id=key+"-human",reply="本款可以拆下。" if not question else "这款可用轻柔模式机洗。",question=question))
        from core.chat_learning import harvest_pairs
        cases = harvest_pairs(self.sessions, min_question_len=1, min_answer_len=1)
        self.assertEqual({(c["question"],c["answer"]) for c in cases},
            {("视频中的蝴蝶结可以拆吗","本款可以拆下。"),("视频里的面料能机洗吗","这款可用轻柔模式机洗。")})
        self.assertTrue(all(c["customer_record_id"] and c["assistant_record_id"] for c in cases))
        with self.sessions() as db:
            self.assertIn("可以拆下",learned_context(db,"pinduoduo",snapshot().shop_id,"123","视频中的蝴蝶结可以拆吗"))
            self.assertIn("轻柔模式",learned_context(db,"pinduoduo",snapshot().shop_id,"123","视频里的面料能机洗吗"))

    def test_test_only_note_closes_media_without_learning_the_buyers_later_clarification(self):
        from core.chat_learning import harvest_pairs
        from database.chat_record_service import ChatRecordService

        case = self.reservation("test-video", source_kind="video", source_text="[视频]")
        case.followup_reason = "buyer_video"
        self.assertTrue(self.db.record(case, "SENT", "fallback-video"))
        target = self.db.get("test-video")
        self.assertTrue(self.db.describe(target, " 仅测试 "))
        reopened = ReceptionFollowups(self.sessions)
        self.assertTrue(reopened.finish(reopened.get("test-video"), outgoing_id="staff-video",
            reply="我们可以帮您测试，请把具体问题发过来。", question="这件衣服的面料是什么？"))
        with self.sessions() as session:
            row = session.connection().exec_driver_sql(
                "SELECT learned_question, human_id, handled FROM reception_followup_v1").one()
            self.assertEqual((row.learned_question, row.human_id), ("", "staff-video"))
            self.assertIsNotNone(row.handled)
            self.assertEqual(learned_context(session, snapshot().platform, snapshot().shop_id, "", "仅测试"), "")
        self.assertEqual(reopened.pending(), [])
        self.assertEqual(harvest_pairs(self.sessions, min_question_len=1, min_answer_len=1), [])
        service = ChatRecordService.__new__(ChatRecordService)
        service.session_factory = self.sessions
        self.assertEqual(service.get_learnable_pairs(snapshot().shop_id), [])

    def test_test_only_note_excludes_exact_preexisting_chat_pair_but_keeps_product_test_questions(self):
        from core.chat_learning import harvest_pairs
        from core.customer_query import is_learnable_question
        from database.chat_record_service import ChatRecordService

        answer = "这款面料经过防水测试，适合日常小雨穿着。"
        for key, source, is_test in (("marked", "这款能防水吗？", True),
                                     ("product", "这款面料做过防水测试吗？", False)):
            reservation = self.reservation(key, source_text=source, message_id=key, customer_uid="buyer-"+key)
            snap = reservation.job.snapshot
            if is_test:
                self.assertTrue(self.bridge.record_buyer_message(snap, key))
                self.assertTrue(self.bridge.record_assistant_message(shop_key=snap.shop_id,
                    customer_uid=snap.customer_uid, content=answer, server_id="staff-"+key, platform=snap.platform))
            self.assertTrue(self.db.record(reservation, "SENT", "fallback-"+key))
            self.assertTrue(self.db.finish(self.db.get(key), outgoing_id="staff-"+key, reply=answer,
                                          question="仅测试" if is_test else ""))
        with self.sessions() as session:
            skipped = list(session.scalars(select(ChatRecord).where(ChatRecord.customer_uid=="buyer-marked")))
            self.assertCountEqual([r.content for r in skipped], ["这款能防水吗？", answer])
            self.assertTrue(all(r.is_learned for r in skipped))
        self.assertFalse(is_learnable_question("仅测试"))
        self.assertTrue(is_learnable_question("这款面料做过防水测试吗？"))
        expected = ["这款面料做过防水测试吗？"]
        self.assertEqual([p["question"] for p in harvest_pairs(self.sessions, min_question_len=1, min_answer_len=1)], expected)
        service = ChatRecordService.__new__(ChatRecordService)
        service.session_factory = self.sessions
        self.assertEqual([p["question"] for p in service.get_learnable_pairs(snapshot().shop_id)], expected)

    def test_archived_test_note_is_excluded_when_read_by_either_learning_entry(self):
        from core.chat_learning import harvest_pairs
        from database.chat_record_service import ChatRecordService

        case = self.reservation("old-case", source_kind="video", source_text="[视频]")
        self.assertTrue(self.db.record(case, "SENT", "old-fallback"))
        target = self.db.get("old-case")
        self.assertTrue(self.db.finish(target, outgoing_id="old-staff", question="面料做过测试吗？",
                                     reply="我们可以帮您测试，请把具体问题发过来。"))
        with self.sessions() as session:
            session.connection().exec_driver_sql(
                "UPDATE reception_followup_v1 SET learned_question='仅测试' WHERE case_key=?", ("old-case",))
            session.commit()
            self.assertEqual(learned_context(session, snapshot().platform, snapshot().shop_id, "", "仅测试"), "")
        self.assertEqual(harvest_pairs(self.sessions, min_question_len=1, min_answer_len=1), [])
        service = ChatRecordService.__new__(ChatRecordService)
        service.session_factory = self.sessions
        self.assertEqual(service.get_learnable_pairs(snapshot().shop_id), [])

    def test_chat_learning_timer_imports_the_verified_media_question_once(self):
        from database.chat_record_service import ChatRecordService
        from database.knowledge_service import KnowledgeService
        from database.models import CustomerServiceKnowledge, Shop
        from ui.chat_learning_ui import ChatLearningUI
        from unittest.mock import Mock

        snap = snapshot()
        question = "这款衣服的面料能机洗吗？"
        answer = "这款面料可以用轻柔模式机洗。"
        res = self.reservation("video-with-question", source_kind="video", source_text="[视频]")
        res.followup_reason = "buyer_video"
        self.db.record(res, "SENT", "fallback-media")
        target = self.db.get("video-with-question")
        self.db.describe(target, question)
        self.assertTrue(self.db.finish(target, outgoing_id="staff-media", reply=answer))
        with self.sessions() as session:
            session.add(Shop(channel_id=1, shop_id=snap.shop_id, shop_name="测试店"))
            session.commit()
        service = ChatRecordService.__new__(ChatRecordService)
        service.session_factory = self.sessions
        knowledge = KnowledgeService.__new__(KnowledgeService)
        knowledge.session_factory = self.sessions
        view = SimpleNamespace(_auto_learn_enabled=True, service=service, knowledge_service=knowledge,
                               logger=Mock(), load_records=Mock())
        view._find_shop_by_platform_id = lambda key: ChatLearningUI._find_shop_by_platform_id(view, key)
        view._mark_fully_imported_pairs = lambda *args: ChatLearningUI._mark_fully_imported_pairs(view, *args)
        ChatLearningUI.auto_learn_all_shops(view)
        ChatLearningUI.auto_learn_all_shops(view)
        with self.sessions() as session:
            stored = session.scalars(select(CustomerServiceKnowledge)).all()
            self.assertEqual([(case.title, case.content) for case in stored], [(question, answer)])
            self.assertTrue(session.scalar(select(ChatRecord).where(ChatRecord.role == "assistant")).is_learned)
            self.assertEqual(session.scalar(select(ChatRecord).where(ChatRecord.role == "customer")).content, "[视频]")

    def test_verified_assistant_does_not_pair_with_another_question_or_bypass_quality(self):
        from database.chat_record_service import ChatRecordService
        from core.chat_learning import harvest_pairs

        service = ChatRecordService.__new__(ChatRecordService)
        service.session_factory = self.sessions
        snap = snapshot()
        other = "这款衣服上面的纽扣可以拆吗？"
        self.assertTrue(service.add_record(snap.shop_id, "测试店", snap.customer_uid, "customer", other))
        res = self.reservation("video-quality", source_kind="video", source_text="[视频]")
        res.followup_reason = "buyer_video"
        self.db.record(res, "SENT", "fallback-quality")
        target = self.db.get("video-quality")
        self.db.describe(target, "这款衣服的面料容易起球吗？")
        self.assertTrue(self.db.finish(target, outgoing_id="staff-quality", reply="这款活动价是三十九元。"))
        cases, processed = service.consume_learnable_pairs(snap.shop_id)
        self.assertEqual(cases, [])
        with self.sessions() as session:
            ids = {row.id for row in session.scalars(select(ChatRecord))}
            self.assertEqual(set(processed), ids)
        # The explicitly linked case must not supply an answer to the unrelated question.
        self.assertEqual(harvest_pairs(self.sessions), [])
        with self.sessions() as session:
            self.assertFalse(learned_context(session, snap.platform, snap.shop_id, "", "这款衣服的面料容易起球吗？"))

    def test_repeated_or_concurrent_records_create_one_case_and_preserve_receipt(self):
        res = self.reservation()
        with ThreadPoolExecutor(3) as pool:
            self.assertTrue(all(pool.map(lambda _: self.db.record(res,"PENDING"), range(6))))
        self.db.record(res,"SENT","out")
        self.db.record(res,"PENDING")
        self.assertEqual(len(self.db.pending()),1)
        self.assertEqual(self.db.get("original")["fallback_id"], "out")

    def test_shop_then_applicable_global_wording_respects_midnight(self):
        getter = lambda *_: {"enabled":True,"start":"22:00:00","end":"05:00:00","content":"晚间话术"}
        self.assertEqual(clarification_text("a",root=self.root,read_config=getter,now=datetime(2020,1,1,23)), "晚间话术")
        self.assertEqual(clarification_text("a",root=self.root,read_config=getter,now=datetime(2020,1,1,12)), "")
        set_fallback(self.root,"a",True,"该店固定话术")
        self.assertEqual(clarification_text("a",root=self.root,read_config=getter,now=datetime(2020,1,1,12)), "该店固定话术")
