import asyncio
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, AsyncMock, patch

from bridge.context import ChannelType, ContextType, Context
from core.connection_status import ConnectionState, ConnectionStatusManager
from core.reception_pdd_engine import StrictPddReplyHandler, StrictPddReceptionChannel


def context(**changes):
    kwargs = dict(shop_id="shop-A", user_id="operator-A", from_uid="buyer-A",
                  msg_id="official-message-A", shop_name="Synthetic shop",
                  from_user="user", to_user="mall_cs")
    kwargs.update(changes)
    kwargs.setdefault("to_uid", kwargs["shop_id"])
    return SimpleNamespace(channel_type=ChannelType.PINDUODUO, type=ContextType.TEXT,
                           content="你好", kwargs=SimpleNamespace(**kwargs))


class StrictHandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.scope = {"session_id": "session-A", "ready": True, "enabled": True, "generation": 1}
        self.events, self.writes, self.reviews, self.jobs, self.records = [], [], [], [], []
        self.result = {"text": "您好，请问有什么可以帮您？", "jev_available": True,
                       "may_auto_send": True, "reason": "ready"}
        self.allowed = True
        async def engine(job):
            self.jobs.append(job)
            return self.result
        self.engine = engine
        self.sender = SimpleNamespace(send_text=Mock(return_value={"success": True, "result": {"msg_id": "out-A"}}))
        self.writer = lambda *args, **fields: (self.writes.append((args, fields))
            or len(getattr(getattr(args[0], "kwargs", None), "inbox_message_ids", None) or ["single"]))
        self.handler = StrictPddReplyHandler("shop-A", "operator-A", scope=lambda: dict(self.scope),
            engine=engine, state_writer=lambda *args, **kw: self.writer(*args, **kw),
            sender_factory=lambda *_: self.sender, review_writer=lambda **kw: self.reviews.append(kw),
            policy=lambda *_: self.allowed, paused=lambda *_: False, event=lambda **kw: self.events.append(kw),
            conversation_loader=lambda *_: "canonical-conversation-A",
            record_writer=lambda **kw: self.records.append(kw))

    async def test_strict_pass_uses_same_engine_and_one_sender_then_unverified(self):
        await self.handler.handle(context(), {})
        self.sender.send_text.assert_called_once_with("buyer-A", self.result["text"])
        snapshot = self.jobs[0].snapshot
        self.assertEqual((snapshot.platform, snapshot.shop_id, snapshot.operator_id),
                         ("pinduoduo", "shop-A", "operator-A"))
        self.assertIs(snapshot.identity_verified, True)
        self.assertEqual(self.writes[-1][1]["reply_status"], "SENT_UNVERIFIED")
        self.assertEqual(self.writes[-1][1]["reply_message_id"], "out-A")
        self.assertNotIn("VERIFIED", [entry[1].get("reply_status") for entry in self.writes])

    async def test_same_official_message_never_sends_twice(self):
        await self.handler.handle(context(), {})
        await self.handler.handle(context(), {})
        self.assertEqual(len(self.jobs), 1)
        self.sender.send_text.assert_called_once()

    async def test_jve_unavailable_does_not_block_an_eligible_deepseek_reply(self):
        self.result = dict(self.result, jev_available=False, may_auto_send=True, reason="ready")
        await self.handler.handle(context(), {})
        self.sender.send_text.assert_called_once_with("buyer-A", self.result["text"])
        self.assertEqual(self.writes[-1][1]["reply_status"], "SENT_UNVERIFIED")

    async def test_gate_unavailable_or_rejected_never_falls_back(self):
        for reason in ("jev_unavailable", "jev_error", "jev_rejected", "policy_rejected"):
            self.result = dict(self.result, jev_available=reason not in {"jev_unavailable", "jev_error"},
                               may_auto_send=False, reason=reason)
            await self.handler.handle(context(msg_id="official-" + reason), {})
        self.sender.send_text.assert_not_called()
        self.assertEqual(len(self.reviews), 4)
        self.assertTrue(all(item["ai_reply"] for item in self.reviews))

    async def test_generation_change_during_generation_blocks_final_send(self):
        async def engine(job):
            self.scope["generation"] += 1
            return self.result
        self.handler.engine = engine
        await self.handler.handle(context(), {})
        self.sender.send_text.assert_not_called()
        self.assertEqual(self.events[-1]["reason"], "SCOPE_CHANGED")

    async def test_account_pause_during_generation_blocks_final_send(self):
        async def engine(job):
            self.allowed = False
            return self.result
        self.handler.engine = engine
        await self.handler.handle(context(), {})
        self.sender.send_text.assert_not_called()

    async def test_context_scope_mismatch_never_generates(self):
        for changes, metadata in (({"shop_id": "shop-B"}, {}), ({"user_id": "operator-B"}, {}),
                                  ({"msg_id": ""}, {}), ({"from_uid": ""}, {}),
                                  ({}, {"shop_id": "shop-B"})):
            await self.handler.handle(context(**changes), metadata)
        self.assertEqual(self.jobs, [])
        self.sender.send_text.assert_not_called()

    async def test_monitoring_only_or_db_policy_off_never_generates(self):
        self.scope["enabled"] = False
        await self.handler.handle(context(), {})
        self.scope["enabled"], self.allowed = True, False
        await self.handler.handle(context(), {})
        self.assertEqual(self.jobs, [])

    async def test_manual_pause_never_generates(self):
        self.handler.paused = lambda *_: True
        await self.handler.handle(context(), {})
        self.assertEqual(self.jobs, [])

    async def test_missing_inbox_reservation_prevents_generation(self):
        self.writer = lambda *_args, **_kw: 0
        await self.handler.handle(context(), {})
        self.assertEqual(self.jobs, [])
        self.sender.send_text.assert_not_called()

    async def test_failed_durable_send_reservation_prevents_network(self):
        self.writer = lambda *args, **kw: 0 if kw.get("reply_status") else 1
        await self.handler.handle(context(), {})
        self.sender.send_text.assert_not_called()

    async def test_exception_is_unknown_no_retry_and_no_fallback(self):
        self.sender.send_text.side_effect = TimeoutError("synthetic timeout")
        await self.handler.handle(context(), {})
        await self.handler.handle(context(), {})
        self.sender.send_text.assert_called_once()
        self.assertEqual(self.writes[-1][1]["reply_status"], "UNKNOWN_SEND_RESULT")

    async def test_platform_business_error_is_not_accepted(self):
        self.sender.send_text.return_value = {"success": True, "result": {"error_code": 10002}}
        await self.handler.handle(context(), {})
        self.assertEqual(self.writes[-1][1]["reply_status"], "UNKNOWN_SEND_RESULT")

    async def test_nontext_is_visible_hold_and_cannot_bypass_gate(self):
        item = context()
        item.type = ContextType.IMAGE
        await self.handler.handle(item, {})
        self.assertEqual(self.jobs, [])
        self.assertEqual(self.reviews[0]["reason"], "pdd_strict:TEXT_REPLY_ONLY")

    async def test_engine_exception_does_not_trigger_sender(self):
        async def engine(job):
            raise RuntimeError("synthetic engine fault")
        self.handler.engine = engine
        self.assertTrue(await self.handler.handle(context(), {}))
        self.sender.send_text.assert_not_called()

    async def test_same_message_concurrent_dispatch_generates_and_sends_only_once(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def engine(job):
            self.jobs.append(job)
            entered.set()
            await release.wait()
            return self.result
        self.handler.engine = engine
        first = asyncio.create_task(self.handler.handle(context(), {}))
        await entered.wait()
        await self.handler.handle(context(), {})
        self.assertEqual(len(self.jobs), 1)
        release.set()
        await first
        self.sender.send_text.assert_called_once()

    async def test_newer_same_buyer_message_invalidates_older_candidate(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def engine(job):
            self.jobs.append(job)
            if job.snapshot.message_id == "official-message-A":
                entered.set()
                await release.wait()
            return self.result
        self.handler.engine = engine
        first = asyncio.create_task(self.handler.handle(context(), {}))
        await entered.wait()
        await self.handler.handle(context(msg_id="official-message-B"), {})
        release.set()
        await first
        self.sender.send_text.assert_called_once()
        self.assertEqual(self.handler._attempted, {"official-message-B"})

    async def test_external_arrival_cancels_old_candidate_even_before_queue_consumes_new_one(self):
        latest = {"buyer-A": "official-message-A"}
        self.handler._latest = latest.get
        async def engine(job):
            latest["buyer-A"] = "official-message-B"
            return self.result
        self.handler.engine = engine
        await self.handler.handle(context(), {})
        self.sender.send_text.assert_not_called()

    async def test_another_buyer_does_not_replace_this_buyers_latest_identity(self):
        entered, release = asyncio.Event(), asyncio.Event()
        async def engine(job):
            if job.snapshot.customer_uid == "buyer-A":
                entered.set()
                await release.wait()
                return self.result
            return dict(self.result, may_auto_send=False, reason="jev_rejected")
        self.handler.engine = engine
        first = asyncio.create_task(self.handler.handle(context(), {}))
        await entered.wait()
        await self.handler.handle(context(from_uid="buyer-B", msg_id="official-buyer-B"), {})
        release.set()
        await first
        self.sender.send_text.assert_called_once_with("buyer-A", self.result["text"])

    async def test_best_effort_success_keeps_serving_next_buyer(self):
        # Best-effort channel: a successful HTTP submission is labelled
        # SENT_UNVERIFIED (no independent server proof exists) but it is a
        # *resolved* result, so the one-shot reservation is released and the
        # next buyer is still generated and served instead of being silently
        # dropped (the production "only the first round replies" bug).
        await self.handler.handle(context(), {})
        await self.handler.handle(context(from_uid="buyer-B", msg_id="official-buyer-B"), {})
        self.assertEqual(self.sender.send_text.call_count, 2)
        self.assertEqual(len(self.jobs), 2)
        self.assertIsNone(self.handler._reserved_message)
        self.assertEqual(self.events[-1]["phase"], "SEND_UNVERIFIED")
        self.assertFalse(self.events[-1]["unverified_dispatch"])

    async def test_best_effort_success_keeps_serving_followup_from_same_buyer(self):
        # Production regression: after the first reply the buyer sends a short
        # follow-up such as "是的"; it must still be generated and answered.
        await self.handler.handle(context(), {})
        await self.handler.handle(context(msg_id="official-followup"), {})
        self.assertEqual(self.sender.send_text.call_count, 2)
        self.assertEqual(len(self.jobs), 2)
        self.assertIsNone(self.handler._reserved_message)
        self.assertFalse(self.events[-1]["unverified_dispatch"])

    async def test_best_effort_definite_failure_releases_reservation_for_next_buyer(self):
        # A definite negative (platform business error) is not an uncertain
        # dispatch: the failed message is marked FAILED and the shop keeps
        # serving later messages instead of being permanently disabled.
        self.sender.send_text.return_value = {"success": True, "result": {"error_code": 10002}}
        await self.handler.handle(context(), {})
        self.assertEqual(self.writes[-1][1]["reply_status"], "UNKNOWN_SEND_RESULT")
        self.assertIsNone(self.handler._reserved_message)
        self.sender.send_text.return_value = {"success": True, "result": {"msg_id": "out-B"}}
        await self.handler.handle(context(from_uid="buyer-B", msg_id="official-buyer-B"), {})
        self.assertEqual(self.sender.send_text.call_count, 2)
        self.assertEqual(self.events[-1]["phase"], "SEND_UNVERIFIED")
        self.assertFalse(self.events[-1]["unverified_dispatch"])

    async def test_best_effort_indeterminate_exception_still_trips_dispatch(self):
        # The one safety case retained in best-effort mode: an exception while
        # submitting leaves delivery genuinely unknown, so the reservation
        # trips unverified_dispatch and later messages are held.
        self.sender.send_text.side_effect = TimeoutError("synthetic timeout")
        await self.handler.handle(context(), {})
        self.assertTrue(self.events[-1]["unverified_dispatch"])
        self.assertIsNotNone(self.handler._reserved_message)
        await self.handler.handle(context(from_uid="buyer-B", msg_id="official-buyer-B"), {})
        self.sender.send_text.assert_called_once()
        self.assertEqual(len(self.jobs), 1)

    async def test_channel_unverified_dispatch_blocks_before_generation(self):
        self.scope["unverified_dispatch"] = True
        await self.handler.handle(context(), {})
        self.assertEqual(self.jobs, [])
        self.sender.send_text.assert_not_called()

    async def test_equal_buyer_id_across_two_accounts_does_not_share_reservation(self):
        other_sender = SimpleNamespace(send_text=Mock(return_value={"success": True}))
        other = StrictPddReplyHandler("shop-B", "operator-B", scope=lambda: dict(self.scope),
            engine=self.engine, state_writer=lambda *_args, **_kw: 1,
            sender_factory=lambda *_: other_sender, review_writer=lambda **_kw: None,
            policy=lambda *_: True, paused=lambda *_: False,
            conversation_loader=lambda *_: "canonical-conversation-B",
            record_writer=lambda **_kw: None)
        await asyncio.gather(self.handler.handle(context(), {}),
            other.handle(context(shop_id="shop-B", user_id="operator-B"), {}))
        self.sender.send_text.assert_called_once()
        other_sender.send_text.assert_called_once()

    async def test_stop_between_reservation_and_executor_never_calls_sender(self):
        def event(**fields):
            self.events.append(fields)
            if fields.get("phase") == "SENDING":
                self.scope["enabled"] = False
        self.handler.event = event
        await self.handler.handle(context(), {})
        self.sender.send_text.assert_not_called()
        self.assertEqual(self.writes[-1][1]["reply_status"], "NOT_SENT")
        self.assertFalse(self.events[-1]["unverified_dispatch"])

    async def test_original_merged_label_is_not_used_as_official_message_identity(self):
        channel = StrictPddReceptionChannel("shop-A", "operator-A", status_manager=ConnectionStatusManager())
        values = [Context.create_pinduoduo_context(content="问题" + str(i), msg_id="official-" + str(i),
            shop_id="shop-A", user_id="operator-A", from_uid="buyer-A", from_user="user",
            to_user="mall_cs", to_uid="shop-A", channel_type=ChannelType.PINDUODUO)
            for i in range(5)]
        merged = channel._merge_contexts_for_queue(("synthetic",), values)
        self.assertIn("+", merged.kwargs.msg_id)
        self.handler._latest = lambda _: "official-4"
        await self.handler.handle(merged, {})
        self.assertEqual(self.jobs[0].snapshot.message_id, "official-4")
        self.assertEqual(self.handler._attempted, {"official-" + str(i) for i in range(5)})
        self.assertIs(self.writes[-1][0][0], merged)
        self.assertEqual(self.writes[-1][0][0].kwargs.inbox_message_ids, ["official-" + str(i) for i in range(5)])
        self.sender.send_text.assert_called_once()

    async def test_missing_canonical_inbox_conversation_is_held_without_generation(self):
        self.handler.conversation_loader = lambda *_: None
        await self.handler.handle(context(), {})
        self.assertEqual(self.jobs, [])
        self.sender.send_text.assert_not_called()

    async def test_manual_pause_uses_exact_canonical_inbox_conversation(self):
        pause = Mock(return_value=True)
        self.handler.paused = pause
        await self.handler.handle(context(), {})
        pause.assert_called_once_with("shop-A", "buyer-A", "canonical-conversation-A")
        self.assertEqual(self.jobs, [])

    async def test_protocol_direction_and_real_recipient_are_required(self):
        for changes in ({"from_user": "mall_cs"}, {"from_user": None}, {"to_user": "user"},
                        {"to_uid": "shop-B"}, {"to_uid": None}):
            await self.handler.handle(context(**changes), {})
        self.assertEqual(self.jobs, [])
        self.sender.send_text.assert_not_called()


class StrictTicketHandlerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        StrictHandlerTests.setUp(self)
        self.sender = SimpleNamespace(send_text=Mock(),
            send_text_ticket=Mock(side_effect=self._ticket))
        self.confirmer = Mock(side_effect=lambda *args, **_kw:
            {"state": "CONFIRMED", "server_message_id": args[3], "reason": "PDD_CONFIRM_OFFICIAL_HISTORY"})
        def event(**fields):
            self.events.append(fields)
            self.scope.update({key: fields[key] for key in ("in_flight", "unverified_dispatch") if key in fields})
        self.handler = StrictPddReplyHandler("shop-A", "operator-A", scope=lambda: dict(self.scope),
            engine=self.engine, state_writer=lambda *args, **kw: self.writer(*args, **kw),
            sender_factory=lambda *_: self.sender, review_writer=lambda **kw: self.reviews.append(kw),
            policy=lambda *_: self.allowed, paused=lambda *_: False, event=event,
            conversation_loader=lambda *_: "canonical-conversation-A", confirmer=self.confirmer,
            confirmed_delivery=True, record_writer=lambda **kw: self.records.append(kw))

    def _ticket(self, buyer, text, **kwargs):
        return {"request_id": 123, "operator_name": "official-account-A", "shop_id": "shop-A",
            "user_id": "operator-A", "buyer_id": buyer,
            "raw": {"success": True, "result": {"response": "send_message", "result": "ok",
                "request_id": 123, "msg_id": "official-out-A"}}}

    async def _entered(self, flag):
        for _ in range(200):
            if flag.is_set():
                return
            await asyncio.sleep(0.001)
        self.fail("injected worker did not enter")

    async def test_independent_history_and_durable_write_release_only_this_reservation(self):
        await self.handler.handle(context(), {})
        self.sender.send_text.assert_not_called()
        self.sender.send_text_ticket.assert_called_once()
        self.assertEqual(self.writes[-1][1]["reply_status"], "VERIFIED")
        self.assertIsNone(self.handler._reserved_message)
        self.assertFalse(self.scope["unverified_dispatch"])
        self.assertFalse(self.scope["in_flight"])
        self.assertEqual(self.confirmer.call_args.args, ("shop-A", "operator-A", "buyer-A", "official-out-A"))
        self.assertEqual(self.confirmer.call_args.kwargs["operator_name"], "official-account-A")
        self.assertTrue(callable(self.confirmer.call_args.kwargs["is_current"]))
        await self.handler.handle(context(msg_id="official-next", from_uid="buyer-B"), {})
        self.assertEqual(self.sender.send_text_ticket.call_count, 2)
        self.assertTrue(self.scope["enabled"])
        self.assertEqual(self.scope["generation"], 1)

    async def test_http_ack_without_independent_receipt_never_releases_or_retries(self):
        self.confirmer.side_effect = None
        self.confirmer.return_value = {"state": "UNKNOWN", "server_message_id": None}
        await self.handler.handle(context(), {})
        await self.handler.handle(context(msg_id="official-next"), {})
        self.sender.send_text_ticket.assert_called_once()
        self.assertEqual(self.writes[-1][1]["reply_status"], "SENT_UNVERIFIED")
        self.assertTrue(self.scope["unverified_dispatch"])
        self.assertIsNotNone(self.handler._reserved_message)

    async def test_wrong_ack_id_or_missing_official_server_id_does_not_query_history(self):
        for change in ({"msg_id": None}, {"request_id": 124}, {"response": "push"},
                       {"result": "failed"}, {"error_code": 10002}):
            self.setUp()
            ticket = self._ticket("buyer-A", "synthetic")
            ticket["raw"]["result"].update(change)
            self.sender.send_text_ticket.side_effect = None
            self.sender.send_text_ticket.return_value = ticket
            with self.subTest(change=change):
                await self.handler.handle(context(), {})
                self.confirmer.assert_not_called()
                self.assertTrue(self.scope["unverified_dispatch"])

    async def test_ticket_account_or_buyer_cannot_be_substituted(self):
        for change in ({"shop_id": "shop-B"}, {"user_id": "operator-B"},
                       {"buyer_id": "buyer-B"}, {"operator_name": ""}):
            self.setUp()
            self.sender.send_text_ticket.side_effect = None
            self.sender.send_text_ticket.return_value = dict(self._ticket("buyer-A", "synthetic"), **change)
            with self.subTest(change=change):
                await self.handler.handle(context(), {})
                self.confirmer.assert_not_called()
                self.assertTrue(self.scope["unverified_dispatch"])

    async def test_late_confirmation_after_pause_or_generation_change_cannot_resume(self):
        for stop in ("enabled", "generation"):
            self.setUp()
            def confirm(*args, **kwargs):
                if stop == "enabled":
                    self.scope["enabled"] = False
                else:
                    self.scope["generation"] += 1
                self.assertFalse(kwargs["is_current"]())
                return {"state": "CONFIRMED", "server_message_id": args[3]}
            self.confirmer.side_effect = confirm
            await self.handler.handle(context(), {})
            self.assertTrue(self.scope["unverified_dispatch"])
            self.assertIsNotNone(self.handler._reserved_message)
            self.assertNotEqual(self.writes[-1][1]["reply_status"], "VERIFIED")
            if stop == "enabled":
                self.assertFalse(self.scope["enabled"])

    async def test_failed_or_partial_confirmed_write_keeps_unknown_hold(self):
        for ids, written in ((["official-message-A"], 0),
                             (["official-message-0", "official-message-A"], 1)):
            self.setUp()
            original = self.writer
            self.writer = lambda *args, **kw: (original(*args, **kw) if kw.get("reply_status") != "VERIFIED" else written)
            await self.handler.handle(context(inbox_message_ids=ids), {})
            self.assertTrue(self.scope["unverified_dispatch"])
            self.assertIsNotNone(self.handler._reserved_message)

    async def test_partial_merged_processing_reservation_never_generates(self):
        self.writer = lambda *args, **kw: 1
        await self.handler.handle(context(inbox_message_ids=["official-0", "official-message-A"]), {})
        self.assertEqual(self.jobs, [])
        self.sender.send_text_ticket.assert_not_called()

    async def test_partial_merged_send_reservation_never_calls_network(self):
        original = self.writer
        self.writer = lambda *args, **kw: (1 if kw.get("reply_status") == "UNKNOWN_SEND_RESULT"
                                          else original(*args, **kw))
        await self.handler.handle(context(inbox_message_ids=["official-0", "official-message-A"]), {})
        self.assertEqual(len(self.jobs), 1)
        self.sender.send_text_ticket.assert_not_called()
        self.assertEqual(self.handler._attempted, set())

    async def test_boolean_is_not_a_durable_affected_row_count(self):
        self.writer = lambda *args, **kw: True
        await self.handler.handle(context(), {})
        self.assertEqual(self.jobs, [])
        self.sender.send_text_ticket.assert_not_called()

    async def test_failed_not_sent_write_cannot_clear_the_unknown_ledger(self):
        def factory(*args):
            self.scope["enabled"] = False
            return self.sender
        original = self.writer
        self.writer = lambda *args, **kw: (0 if kw.get("reply_status") == "NOT_SENT"
                                          else original(*args, **kw))
        self.handler.sender_factory = factory
        await self.handler.handle(context(), {})
        self.sender.send_text_ticket.assert_not_called()
        self.assertTrue(self.scope["unverified_dispatch"])
        self.assertIsNotNone(self.handler._reserved_message)

    async def test_stop_during_confirmed_db_write_cannot_release_this_generation(self):
        original = self.writer
        def writer(*args, **kw):
            if kw.get("reply_status") == "VERIFIED":
                self.scope["enabled"] = False
                self.scope["generation"] += 1
            return original(*args, **kw)
        self.writer = writer
        await self.handler.handle(context(), {})
        self.assertFalse(self.scope["enabled"])
        self.assertTrue(self.scope["unverified_dispatch"])
        self.assertIsNotNone(self.handler._reserved_message)

    async def test_confirming_is_in_flight_and_new_buyer_waits_before_generating(self):
        entered, release = threading.Event(), threading.Event()
        def confirm(*args, **kwargs):
            if args[2] == "buyer-A":
                entered.set()
                self.assertTrue(release.wait(2))
            return {"state": "CONFIRMED", "server_message_id": args[3]}
        self.confirmer.side_effect = confirm
        first = asyncio.create_task(self.handler.handle(context(), {}))
        await self._entered(entered)
        second = asyncio.create_task(self.handler.handle(context(from_uid="buyer-B", msg_id="official-B"), {}))
        await asyncio.sleep(0.01)
        self.assertEqual(len(self.jobs), 1)
        self.assertTrue(self.scope["in_flight"])
        self.assertFalse(self.scope["unverified_dispatch"])
        release.set()
        await asyncio.gather(first, second)
        self.assertEqual(self.sender.send_text_ticket.call_count, 2)
        self.assertEqual(len(self.jobs), 2)
        self.assertFalse(self.scope["unverified_dispatch"])

    async def test_new_same_buyer_messages_wait_and_only_latest_is_generated(self):
        entered, release = threading.Event(), threading.Event()
        def confirm(*args, **kwargs):
            if self.confirmer.call_count == 1:
                entered.set()
                self.assertTrue(release.wait(2))
            return {"state": "CONFIRMED", "server_message_id": args[3]}
        self.confirmer.side_effect = confirm
        first = asyncio.create_task(self.handler.handle(context(), {}))
        await self._entered(entered)
        middle = asyncio.create_task(self.handler.handle(context(msg_id="official-B"), {}))
        last = asyncio.create_task(self.handler.handle(context(msg_id="official-C"), {}))
        await asyncio.sleep(0.01)
        self.assertEqual(len(self.jobs), 1)
        release.set()
        await asyncio.gather(first, middle, last)
        self.assertEqual([j.snapshot.message_id for j in self.jobs], ["official-message-A", "official-C"])
        self.assertEqual(self.sender.send_text_ticket.call_count, 2)

    async def test_queued_buyer_does_not_cross_a_stop_and_reenable_generation(self):
        entered, release = threading.Event(), threading.Event()
        def confirm(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(2))
            return {"state": "CONFIRMED", "server_message_id": args[3]}
        self.confirmer.side_effect = confirm
        first = asyncio.create_task(self.handler.handle(context(), {}))
        await self._entered(entered)
        second = asyncio.create_task(self.handler.handle(context(from_uid="buyer-B", msg_id="official-B"), {}))
        await asyncio.sleep(0.01)
        self.scope.update(enabled=False, generation=2)
        self.scope.update(enabled=True, generation=3)
        release.set()
        await asyncio.gather(first, second)
        self.assertEqual(len(self.jobs), 1)
        self.sender.send_text_ticket.assert_called_once()
        self.assertTrue(self.scope["unverified_dispatch"])
        self.assertEqual(self.reviews[-1]["reason"], "pdd_strict:SCOPE_CHANGED_WHILE_QUEUED")

    async def test_duplicate_during_confirmation_does_not_generate_or_submit(self):
        entered, release = threading.Event(), threading.Event()
        def confirm(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(2))
            return {"state": "CONFIRMED", "server_message_id": args[3]}
        self.confirmer.side_effect = confirm
        first = asyncio.create_task(self.handler.handle(context(), {}))
        await self._entered(entered)
        await self.handler.handle(context(), {})
        release.set()
        await first
        self.assertEqual(len(self.jobs), 1)
        self.sender.send_text_ticket.assert_called_once()

    async def test_stop_inside_sender_factory_is_rechecked_before_submission(self):
        def factory(*args):
            self.scope["enabled"] = False
            return self.sender
        self.handler.sender_factory = factory
        await self.handler.handle(context(), {})
        self.sender.send_text_ticket.assert_not_called()
        self.confirmer.assert_not_called()
        self.assertEqual(self.writes[-1][1]["reply_status"], "NOT_SENT")
        self.assertFalse(self.scope["unverified_dispatch"])

    async def test_cancelled_attempt_keeps_unknown_when_executor_finishes_late(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def submit(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(2))
            finished.set()
            return self._ticket(*args, **kwargs)
        self.sender.send_text_ticket.side_effect = submit
        task = asyncio.create_task(self.handler.handle(context(), {}))
        await self._entered(entered)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(self.scope["unverified_dispatch"])
        self.assertFalse(self.scope["in_flight"])
        release.set()
        await self._entered(finished)
        self.confirmer.assert_not_called()
        self.assertIsNotNone(self.handler._reserved_message)

    async def test_bounded_submission_timeout_never_accepts_late_receipt_or_retries(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        def submit(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(2))
            finished.set()
            return self._ticket(*args, **kwargs)
        self.sender.send_text_ticket.side_effect = submit
        self.handler.submission_timeout = 0.02
        task = asyncio.create_task(self.handler.handle(context(), {}))
        await self._entered(entered)
        await task
        self.assertTrue(self.scope["unverified_dispatch"])
        self.assertFalse(self.scope["in_flight"])
        release.set()
        await self._entered(finished)
        self.confirmer.assert_not_called()
        await self.handler.handle(context(msg_id="official-B"), {})
        self.sender.send_text_ticket.assert_called_once()

    async def test_slow_final_policy_check_cannot_start_network_after_deadline(self):
        entered, release, finished = threading.Event(), threading.Event(), threading.Event()
        calls = [0]
        def policy(*args):
            calls[0] += 1
            if calls[0] == 3:
                entered.set()
                self.assertTrue(release.wait(2))
                finished.set()
            return True
        self.handler.policy = policy
        self.handler.submission_timeout = 0.02
        task = asyncio.create_task(self.handler.handle(context(), {}))
        await self._entered(entered)
        await task
        release.set()
        await self._entered(finished)
        await asyncio.sleep(0.01)
        self.sender.send_text_ticket.assert_not_called()
        self.confirmer.assert_not_called()
        self.assertTrue(self.scope["unverified_dispatch"])


class StrictChannelTests(unittest.TestCase):
    def setUp(self):
        self.status = ConnectionStatusManager()
        self.channel = StrictPddReceptionChannel("shop-A", "operator-A", session_id="session-A", status_manager=self.status)
        self.status.update_status("shop-A", "operator-A", "synthetic", ConnectionState.CONNECTED)
        self.channel.ws = SimpleNamespace(closed=False)
        self.channel.titan_ws = SimpleNamespace(closed=False)

    def test_saved_binding_or_transport_running_is_not_authentication(self):
        self.assertFalse(self.channel.reception_metadata()["identity_verified"])
        self.channel._strict_ack = True
        self.assertTrue(self.channel.reception_metadata()["identity_verified"])
        self.assertFalse(self.channel.reception_metadata()["ready"])

    def test_independent_business_ack_and_titan_ack_are_both_required(self):
        self.channel._strict_ack = True
        self.status.record_titan_status("shop-A", "operator-A", "TRANSPORT_CONNECTED")
        self.assertFalse(self.channel.reception_metadata()["ready"])
        self.status.record_titan_status("shop-A", "operator-A", "AUTH_OK")
        self.assertTrue(self.channel.reception_metadata()["ready"])
        self.assertFalse(self.channel.reception_metadata()["enabled"])
        self.channel.titan_ws.closed = True
        self.assertFalse(self.channel.reception_metadata()["ready"])

    def test_auth_expiry_revokes_current_readiness(self):
        self.channel._strict_ack = True
        self.status.record_titan_status("shop-A", "operator-A", "AUTH_OK")
        self.status.update_status("shop-A", "operator-A", "synthetic", ConnectionState.ERROR)
        self.assertFalse(self.channel.reception_metadata()["identity_verified"])
        self.assertFalse(self.channel.reception_metadata()["ready"])

    def test_original_auth_expired_status_is_not_hidden_as_starting(self):
        self.status.update_status("shop-A", "operator-A", "synthetic", ConnectionState.ERROR,
                                  "账号 synthetic AUTH_EXPIRED: 平台 token 不可用，需要重新登录")
        meta = self.channel.reception_metadata()
        self.assertEqual((meta["phase"], meta["reason"]), ("AUTH_EXPIRED", "PDD_AUTH_EXPIRED"))
        self.assertFalse(meta["ready"])
        self.assertFalse(meta["enabled"])
        self.assertFalse(meta["identity_verified"])
        self.assertNotIn("synthetic", repr(meta))

    def test_original_generic_failure_is_not_hidden_as_starting(self):
        self.status.update_status("shop-A", "operator-A", "synthetic", ConnectionState.ERROR,
                                  "synthetic connection failure with private details")
        meta = self.channel.reception_metadata()
        self.assertEqual((meta["phase"], meta["reason"]), ("FAILED", "PDD_CONNECTION_FAILED"))
        self.assertFalse(meta["ready"])
        self.assertNotIn("private details", repr(meta))

    def test_failed_callback_survives_init_finally_without_exporting_error_body(self):
        async def fake_init(_self, shop, user, username, success, failure):
            failure("synthetic AUTH_EXPIRED private account body")
        callback = Mock()
        with patch("Channel.pinduoduo.pdd_channel.PDDChannel.init", fake_init):
            asyncio.run(self.channel.init("shop-A", "operator-A", "synthetic", Mock(), callback))
        callback.assert_called_once()
        meta = self.channel.reception_metadata()
        self.assertEqual(meta["phase"], "AUTH_EXPIRED")
        self.assertEqual(meta["reason"], "PDD_AUTH_EXPIRED")
        self.assertFalse(meta["ready"])
        self.assertFalse(meta["enabled"])

    def test_explicit_stop_reports_stopped_even_while_worker_socket_is_still_closing(self):
        self.channel._strict_ack = True
        self.status.record_titan_status("shop-A", "operator-A", "AUTH_OK")
        self.channel.set_reply_enabled(True)
        self.channel.request_stop()
        meta = self.channel.reception_metadata()
        self.assertEqual((meta["phase"], meta["reason"]), ("STOPPED", "PDD_CONNECTION_STOPPED"))
        self.assertFalse(meta["ready"])
        self.assertFalse(meta["enabled"])

    def test_titan_business_failure_is_failed_without_claiming_token_expiry(self):
        self.channel._strict_ack = True
        for value in ("AUTH_FAILED", "AUTH_TIMEOUT"):
            self.status.record_titan_status("shop-A", "operator-A", value)
            meta = self.channel.reception_metadata()
            self.assertEqual((meta["phase"], meta["reason"]), ("FAILED", "PDD_SOURCE_" + value))
            self.assertFalse(meta["ready"])

    def test_source_loss_revokes_enabled_and_does_not_auto_resume_when_ack_returns(self):
        self.channel._strict_ack = True
        self.status.record_titan_status("shop-A", "operator-A", "AUTH_OK")
        self.channel.set_reply_enabled(True)
        self.assertTrue(self.channel.reception_metadata()["enabled"])
        self.status.record_titan_status("shop-A", "operator-A", "UNAVAILABLE")
        self.assertFalse(self.channel.reception_metadata()["enabled"])
        self.status.record_titan_status("shop-A", "operator-A", "AUTH_OK")
        meta = self.channel.reception_metadata()
        self.assertTrue(meta["ready"])
        self.assertFalse(meta["enabled"])

    def test_policy_change_invalidates_pending_generation(self):
        before = self.channel.reception_metadata()["generation"]
        self.channel.set_reply_enabled(True)
        middle = self.channel.reception_metadata()["generation"]
        self.channel.set_reply_enabled(False)
        self.assertGreater(middle, before)
        self.assertGreater(self.channel.reception_metadata()["generation"], middle)

    def test_strict_channel_never_uses_legacy_immediate_sender(self):
        self.assertIsNone(asyncio.run(self.channel._handle_immediate_message(context(), "shop-A", "operator-A")))

    def test_consumer_installs_only_strict_handler_not_legacy_fallback(self):
        consumer = SimpleNamespace(add_handler=Mock())
        manager = SimpleNamespace(get_consumer=Mock(return_value=None),
            create_consumer=Mock(return_value=consumer), start_consumer=AsyncMock())
        queues = SimpleNamespace(recreate_queue=Mock())
        with patch("Message.message_consumer_manager", manager), patch("Message.queue_manager", queues):
            asyncio.run(self.channel._setup_message_consumer("pdd_shop-A_operator-A"))
        handler = consumer.add_handler.call_args.args[0]
        self.assertIsInstance(handler, StrictPddReplyHandler)
        self.assertEqual(consumer.add_handler.call_count, 1)
        manager.start_consumer.assert_awaited_once_with("pdd_shop-A_operator-A")

    def test_already_owned_consumer_is_not_stopped_or_replaced(self):
        manager = SimpleNamespace(get_consumer=Mock(return_value=object()))
        queues = SimpleNamespace(recreate_queue=Mock())
        with patch("Message.message_consumer_manager", manager), patch("Message.queue_manager", queues):
            with self.assertRaisesRegex(RuntimeError, "ALREADY_OWNED"):
                asyncio.run(self.channel._setup_message_consumer("pdd_shop-A_operator-A"))
        queues.recreate_queue.assert_not_called()

    def test_wrong_account_queue_is_rejected_before_touching_shared_consumers(self):
        manager = SimpleNamespace(get_consumer=Mock())
        with patch("Message.message_consumer_manager", manager):
            with self.assertRaisesRegex(ValueError, "QUEUE_SCOPE_CHANGED"):
                asyncio.run(self.channel._setup_message_consumer("pdd_shop-B_operator-A"))
        manager.get_consumer.assert_not_called()

    def test_original_echo_skip_does_not_invalidate_latest_text(self):
        card = Context.create_pinduoduo_context(content='{"goods_id":"goods-A"}', msg_id="echo-card-A",
            from_uid="buyer-A", shop_id="shop-A", user_id="operator-A",
            from_user="user", to_user="mall_cs", to_uid="shop-A",
            user_msg_type=ContextType.GOODS_CARD, channel_type=ChannelType.PINDUODUO)
        self.channel._strict_latest["buyer-A"] = "official-text-A"
        self.channel._get_recent_text_for_context = lambda *_: "问题"
        self.channel._same_recent_product_card = lambda *_: True
        self.channel._mark_card_echo_skipped = Mock(return_value=True)
        asyncio.run(self.channel._queue_message_with_debounce("pdd_shop-A_operator-A", card))
        self.assertEqual(self.channel._latest_received("buyer-A"), "official-text-A")
        self.channel._mark_card_echo_skipped.assert_called_once_with(card)

    def test_original_admitted_new_card_advances_latest_before_flush(self):
        card = Context.create_pinduoduo_context(content='{"goods_id":"goods-B"}', msg_id="new-card-B",
            from_uid="buyer-A", shop_id="shop-A", user_id="operator-A",
            from_user="user", to_user="mall_cs", to_uid="shop-A",
            user_msg_type=ContextType.GOODS_CARD, channel_type=ChannelType.PINDUODUO)
        self.channel._strict_latest["buyer-A"] = "official-text-A"
        self.channel._get_recent_text_for_context = lambda *_: "问题"
        self.channel._same_recent_product_card = lambda *_: False
        self.channel._mark_card_echo_skipped = Mock()
        async def exercise():
            await self.channel._queue_message_with_debounce("pdd_shop-A_operator-A", card)
            self.assertEqual(self.channel._latest_received("buyer-A"), "new-card-B")
            for value in self.channel._pdd_reply_buffers.values():
                value["task"].cancel()
            await asyncio.gather(*(value["task"] for value in self.channel._pdd_reply_buffers.values()), return_exceptions=True)
        asyncio.run(exercise())
        self.channel._mark_card_echo_skipped.assert_not_called()


if __name__ == "__main__":
    unittest.main()
