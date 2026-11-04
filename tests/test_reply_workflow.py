import asyncio
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import patch

from core.reply_workflow import ReplyWorkflow, logger as workflow_logger


class FakeBot:
    async def async_reply(self, query, context):
        return SimpleNamespace(content="您好，我已了解您的问题，可以帮您处理。")


class FakeSender:
    calls = []
    def __init__(self, shop_id, user_id):
        self.shop_id, self.user_id = shop_id, user_id
    def send_text(self, uid, text):
        self.calls.append((self.shop_id, self.user_id, uid, text))
        return {"success": True}


class FailingSender(FakeSender):
    def send_text(self, uid, text):
        self.calls.append((self.shop_id, self.user_id, uid, text))
        return {"success": False, "error": "timeout"}


class ConcurrentSender(FakeSender):
    first_entered = threading.Event()
    release_first = threading.Event()
    _counter_lock = threading.Lock()
    _call_count = 0

    @classmethod
    def reset(cls):
        cls.first_entered.clear()
        cls.release_first.clear()
        with cls._counter_lock:
            cls._call_count = 0

    def send_text(self, uid, text):
        with self._counter_lock:
            type(self)._call_count += 1
            call_number = type(self)._call_count
        self.calls.append((self.shop_id, self.user_id, uid, text))
        if call_number == 1:
            type(self).first_entered.set()
            if not type(self).release_first.wait(timeout=2):
                raise TimeoutError("test sender release timed out")
        return {"success": True}


class FakeChatRecordService:
    def add_record(self, **record):
        return True


class ReplyWorkflowTests(unittest.TestCase):
    def setUp(self):
        # Replace external persistence boundaries so draft/send tests never use
        # the application's production database.
        persistence = patch.dict("sys.modules", {
            "Decision.service": SimpleNamespace(
                observe_shadow=lambda **observation: "decision-1",
                record_shadow_result=lambda *args, **result: None,
            ),
            "database.chat_record_service": SimpleNamespace(
                ChatRecordService=FakeChatRecordService,
            ),
        })
        persistence.start()
        self.addCleanup(persistence.stop)
        FakeSender.calls = []
        self.wf = ReplyWorkflow(bot=FakeBot(), sender_factory=FakeSender)
        self.context = SimpleNamespace(content="请问什么时候发货？", type=SimpleNamespace(value="text"))
        self.metadata = {"shop_id": "shop-a", "user_id": "seller-a", "from_uid": "buyer-a",
                         "message_id": "msg-1", "channel": "pinduoduo"}

    def test_generation_never_sends(self):
        draft = asyncio.run(self.wf.generate_draft(context=self.context, metadata=self.metadata))
        self.assertEqual(draft.status, "pending_review")
        self.assertEqual(len(FakeSender.calls), 0)
        self.assertIn("了解", draft.text)

    def test_confirmation_and_identity_are_required(self):
        draft = asyncio.run(self.wf.generate_draft(context=self.context, metadata=self.metadata))
        with self.assertRaises(PermissionError):
            self.wf.confirm_and_send(draft.draft_id, **self.metadata, confirmed=False)
        with self.assertRaises(ValueError):
            self.wf.confirm_and_send(draft.draft_id, shop_id="other", channel="pinduoduo",
                                     customer_uid="buyer-a", message_id="msg-1", confirmed=True)
        sent = self.wf.confirm_and_send(draft.draft_id, **self.metadata, edited_text="已为您安排发货。", confirmed=True)
        self.assertEqual(sent.status, "sent")
        self.assertEqual(len(FakeSender.calls), 1)

    def test_duplicate_confirm_is_idempotent(self):
        draft = asyncio.run(self.wf.generate_draft(context=self.context, metadata=self.metadata))
        first = self.wf.confirm_and_send(draft.draft_id, **self.metadata, confirmed=True)
        second = self.wf.confirm_and_send(draft.draft_id, **self.metadata, confirmed=True)
        self.assertEqual(first.draft_id, second.draft_id)
        self.assertEqual(len(FakeSender.calls), 1)

    def test_concurrent_confirm_is_idempotent(self):
        ConcurrentSender.reset()
        workflow = ReplyWorkflow(bot=FakeBot(), sender_factory=ConcurrentSender)
        draft = asyncio.run(workflow.generate_draft(context=self.context, metadata=self.metadata))

        with ThreadPoolExecutor(max_workers=2) as executor:
            first = executor.submit(
                workflow.confirm_and_send, draft.draft_id, **self.metadata, confirmed=True,
            )
            self.assertTrue(ConcurrentSender.first_entered.wait(timeout=1))
            second = executor.submit(
                workflow.confirm_and_send, draft.draft_id, **self.metadata, confirmed=True,
            )
            ConcurrentSender.release_first.set()
            results = [first.result(timeout=2), second.result(timeout=2)]

        self.assertEqual(len(ConcurrentSender.calls), 1)
        self.assertTrue(all(result.status == "sent" for result in results))

    def test_sent_draft_still_requires_identity_checks(self):
        draft = asyncio.run(self.wf.generate_draft(context=self.context, metadata=self.metadata))
        self.wf.confirm_and_send(draft.draft_id, **self.metadata, confirmed=True)

        for field, value in (("shop_id", "other-shop"), ("customer_uid", "other-buyer"),
                             ("message_id", "other-message")):
            mismatched = dict(self.metadata)
            mismatched[field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.wf.confirm_and_send(draft.draft_id, **mismatched, confirmed=True)

        confirmed_again = self.wf.confirm_and_send(draft.draft_id, **self.metadata, confirmed=True)
        self.assertIs(confirmed_again, draft)
        self.assertEqual(len(FakeSender.calls), 1)

    def test_delivery_log_failure_does_not_allow_duplicate_send(self):
        draft = asyncio.run(self.wf.generate_draft(context=self.context, metadata=self.metadata))

        def failing_sink(message):
            raise RuntimeError("test delivery log sink unavailable")

        sink_id = workflow_logger.add(
            failing_sink, catch=False,
            filter=lambda record: record["message"].startswith("人工确认回复发送成功"),
        )
        self.addCleanup(workflow_logger.remove, sink_id)

        first = self.wf.confirm_and_send(draft.draft_id, **self.metadata, confirmed=True)
        second = self.wf.confirm_and_send(draft.draft_id, **self.metadata, confirmed=True)

        # FakeSender records messages actually delivered to the buyer boundary.
        self.assertEqual(FakeSender.calls, [
            ("shop-a", "seller-a", "buyer-a", "您好，我已了解您的问题，可以帮您处理。"),
        ])
        self.assertIs(first, second)
        self.assertEqual(second.status, "sent")
        self.assertIsNotNone(second.sent_at)
        self.assertEqual(second.send_result, {"success": True})

    def test_user_identity_mismatch_is_rejected(self):
        draft = asyncio.run(self.wf.generate_draft(context=self.context, metadata=self.metadata))
        metadata = dict(self.metadata)
        metadata["user_id"] = "other-cs"
        with self.assertRaises(ValueError):
            self.wf.confirm_and_send(draft.draft_id, **metadata, confirmed=True)
        self.assertEqual(len(FakeSender.calls), 0)

    def test_send_failure_is_not_marked_sent(self):
        workflow = __import__("core.reply_workflow", fromlist=["ReplyWorkflow"]).ReplyWorkflow(
            bot=FakeBot(), sender_factory=FailingSender
        )
        draft = asyncio.run(workflow.generate_draft(context=self.context, metadata=self.metadata))
        result = workflow.confirm_and_send(draft.draft_id, **self.metadata, confirmed=True)
        self.assertEqual(result.status, "send_failed")
        self.assertIsNone(result.sent_at)
        self.assertEqual(len(FailingSender.calls), 1)


if __name__ == "__main__":
    unittest.main()
