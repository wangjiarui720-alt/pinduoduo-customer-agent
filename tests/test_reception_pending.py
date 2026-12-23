"""Task-source and lifecycle checks without Qt, network, model or sender."""
from dataclasses import replace
import os
from types import SimpleNamespace
import unittest
from unittest.mock import ANY, Mock, patch

from core.reception_ingress import OwnedIngressScope
from core.reception_store_dispatch import (StoreCohort, StoreDispatchOutcome, StoreDispatchScheduler,
    StoreInboundEvent, StoreMessageRef)
from ui.reception_pending import PendingReplyScanner, build_pending_script, PENDING_SKIP_COUNTS


def scope():
    return OwnedIngressScope(platform="douyin", session_id="11111111-1111-4111-8111-111111111111", shop_id="shop-one", operator_id="operator-one",
        page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace", document_epoch="2:1000", connection_epoch="owner-one",
        session_exists=True, identity_verified=True, owned_page=True)


def result(*ids):
    return {"schema_version": 1, "platform": "douyin", "source": "official_pending_reply_snapshot", "readonly": True,
        "can_send": False, "status": "READ", "account_verified": True, "document_matches": True, "diagnostics": [],
        "system_cards": [], "watchdog": [], "stuck": [], "card_replies": [], "agent_tails": [],
        "human_replies": [],
        "next_cursor": 0, "scanned_count": len(ids), "total_count": len(ids),
        "skipped": dict.fromkeys(PENDING_SKIP_COUNTS, 0),
        "candidates": [{"shop_id": "shop-one", "buyer_id": "buyer-" + mid,
            "conversation_id": "conv-" + mid, "message_id": mid} for mid in ids],
        "waiting_candidates": []}


class FakeRuntime:
    def __init__(self):
        self.now, self.accepted, self.callbacks, self.scripts = 10.0, [], [], []
        self.run = SimpleNamespace(enabled=True)
        self._runs = {"11111111-1111-4111-8111-111111111111": self.run}
        self.page = SimpleNamespace(runJavaScript=lambda script, callback: (self.scripts.append(script), self.callbacks.append(callback)))
        self.context = scope(), 1, object(), self.page
        self.queue = {"queued": 0, "in_flight": False}
        self.scheduler = SimpleNamespace(metadata=lambda _: dict(self.queue))
        self.controller = SimpleNamespace(can_accept_target=lambda _: True)
        self.context_hook, self.admit_hook = None, None

    def pending_context(self, sid):
        if self.context_hook:
            self.context_hook()
        return self.context if self.run.enabled else None

    def submit_pending(self, sid, token, candidate):
        self.accepted.append(candidate)
        if self.admit_hook:
            self.admit_hook()
        return StoreDispatchOutcome("QUEUED", "VERIFIED_PENDING_REPLY")


def scanner_for_simulated_clock(runtime, *, read_timeout=20.0):
    with patch.dict(os.environ, {"VUTIDE_PENDING_SCAN_INTERVAL": ""}):
        return PendingReplyScanner(runtime, clock=lambda: runtime.now,
                                   interval=15.0, read_timeout=read_timeout)


class PendingScannerTests(unittest.TestCase):
    def setUp(self):
        self.runtime = FakeRuntime()
        self.scanner = scanner_for_simulated_clock(self.runtime)
        self.builder = patch("ui.reception_pending.build_pending_script", return_value="READ_ONLY_SCRIPT")
        self.build_mock = self.builder.start()
        self.addCleanup(self.builder.stop)

    def read(self):
        self.scanner.tick()
        return self.runtime.callbacks[-1]

    def test_recovery_marker_applies_only_to_the_requested_conversation_and_source(self):
        anchors = (("conv-source-one", "source-one"), ("different-conversation", "source-two"))
        self.runtime.scheduler.sender_history_review_anchors = Mock(return_value=anchors)
        for marker, expected in ((["source-one"], [True, False]),
                                 (["source-two"], [False, False]),
                                 (["source-one", "source-two"], [False, False])):
            with self.subTest(marker=marker):
                batch = result("source-one", "source-two")
                batch["verified_sender_history"] = marker
                self.runtime.accepted.clear()
                self.read()(batch)
                self.runtime.scheduler.sender_history_review_anchors.assert_called_with(scope(), 1)
                self.build_mock.assert_called_with(scope(), cursor=0, history_offset=ANY,
                                                  sender_review_anchors=anchors)
                self.assertEqual([row.verified_sender_history for row in self.runtime.accepted], expected)
                self.runtime.now += 30

    def test_due_obligation_requests_only_a_fresh_scan_after_minimum_interval(self):
        calls = []
        self.runtime.scheduler.recovery_due = lambda scope: calls.append(scope.shop_id) or True
        self.read()(result())
        self.runtime.now += 7
        self.scanner.tick()
        self.assertEqual(len(self.runtime.callbacks), 1)
        self.runtime.now += 1
        self.scanner.tick()
        self.assertEqual(calls, ["shop-one"])
        self.assertEqual(len(self.runtime.callbacks), 2)
        self.assertEqual(self.runtime.accepted, [])
        self.runtime.callbacks[-1](result("new-message"))
        self.assertEqual(len(self.runtime.accepted), 1)
        self.assertEqual(self.runtime.accepted[0].observed_at, 18.0)

    def test_construction_and_disabled_run_do_not_read_or_enable(self):
        self.assertEqual(self.runtime.scripts, [])
        self.runtime.run.enabled = False
        self.scanner.tick()
        self.assertEqual(self.runtime.scripts, [])
        self.assertEqual(self.scanner.metadata("11111111-1111-4111-8111-111111111111")["phase"], "OFF")

    def test_watchdog_rows_carry_first_seen_and_reset_on_disappearance(self):
        # 2026-11-14 人工介入弹窗：看门狗行透出首次发现时刻（等待时长数据
        # 源）；持续积压不重置计时，会话消失清追踪、重现重新计时。
        sid = "11111111-1111-4111-8111-111111111111"
        def with_watchdog():
            data = result()
            data["watchdog"] = [{"c": "conv-watch", "h": "【卡片消息】", "r": "4", "t": "1000"}]
            return data
        self.read()(with_watchdog())
        self.assertEqual(self.scanner.metadata(sid)["watchdog"][0]["first_seen"], 10.0)
        self.runtime.now += 20.0
        self.read()(with_watchdog())
        self.assertEqual(self.scanner.metadata(sid)["watchdog"][0]["first_seen"], 10.0)
        self.runtime.now += 20.0
        self.read()(result("message-one"))
        self.assertEqual(self.scanner.metadata(sid)["watchdog"], [])
        self.runtime.now += 20.0
        self.read()(with_watchdog())
        self.assertEqual(self.scanner.metadata(sid)["watchdog"][0]["first_seen"], 70.0)

    def test_watchdog_clock_survives_other_pages_and_resets_with_a_new_anchor_or_owner(self):
        sid = scope().session_id
        row = {"c": "conv-watch", "h": "买家身份待核验", "r": "1", "t": "1000", "m": "old-message"}
        head = dict(result(), next_cursor=32, total_count=64, scanned_count=32, watchdog=[row])
        tail = dict(result(), total_count=64, scanned_count=32)
        self.read()(head)
        self.runtime.now = 30.0
        self.read()(tail)
        self.assertEqual(self.scanner.metadata(sid)["watchdog"], [])
        self.runtime.now = 50.0
        self.read()(head)
        self.assertEqual(self.scanner.metadata(sid)["watchdog"][0]["first_seen"], 10.0)

        self.runtime.now = 70.0
        self.read()(dict(tail, watchdog=[dict(row, m="new-message")]))
        self.assertEqual(self.scanner.metadata(sid)["watchdog"][0]["first_seen"], 70.0)
        rebound = replace(scope(), operator_id="operator-other")
        self.runtime.context = rebound, 2, object(), self.runtime.page
        self.runtime.now = 90.0
        self.read()(head)
        self.assertEqual(self.scanner.metadata(sid)["watchdog"][0]["first_seen"], 90.0)

    def test_valid_current_candidates_use_separate_scheduler_method(self):
        self.read()(result("message-one", "message-two"))
        self.assertEqual(len(self.runtime.accepted), 2)
        for candidate in self.runtime.accepted:
            self.assertTrue(candidate.pending_reply_verified)
            self.assertTrue(candidate.latest_incoming_verified)
            self.assertEqual(candidate.observed_at, 10.0)
        self.assertEqual(self.scanner.metadata("11111111-1111-4111-8111-111111111111")["queued_total"], 2)

    def test_closed_conversations_only_apply_to_current_verified_snapshot(self):
        retire = self.runtime.scheduler.reconcile_closed_douyin = Mock(return_value=1)
        closed = result()
        closed.update(closed_conversations=["conv-closed"], scanned_count=1, total_count=1)
        closed["skipped"]["inactive"] = 1
        with patch("ui.reception_pending.time.time", return_value=100.0):
            self.read()(closed)
        retire.assert_called_once_with(scope(), self.runtime.context[1], ["conv-closed"],
                                       observed_before=100.0)
        self.assertEqual(self.runtime.accepted, [])

        retire.reset_mock()
        self.runtime.now += 20
        callback = self.read()
        self.runtime.context = self.runtime.context[0], 2, object(), self.runtime.page
        callback(closed)
        retire.assert_not_called()

    def test_inactive_and_pending_reports_for_same_conversation_are_rejected(self):
        retire = self.runtime.scheduler.reconcile_closed_douyin = Mock()
        raw = result("message-one")
        raw.update(closed_conversations=["conv-message-one"], scanned_count=2, total_count=2)
        raw["skipped"]["inactive"] = 1
        self.read()(raw)
        retire.assert_not_called()
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata(scope().session_id)["phase"], "UNVERIFIED")

    def test_submission_summary_counts_card_jobs_and_only_fixed_blocker_codes(self):
        sid = scope().session_id
        raw = result("message-one", "message-two")
        raw["card_replies"] = [
            {"buyer_id": "buyer-card", "conversation_id": "conv-card", "message_id": "message-card"},
        ]
        self.runtime.submit_pending = Mock(side_effect=[
            StoreDispatchOutcome("SKIPPED", "OBLIGATION_NEEDS_HUMAN"),
            StoreDispatchOutcome("DUPLICATE", "MESSAGE_ALREADY_OBSERVED"),
            StoreDispatchOutcome("REJECTED", "PRIVATE-CONTEXT"),
        ])
        self.read()(raw)
        meta = self.scanner.metadata(sid)
        self.assertEqual(meta["candidate_count"], 2)
        self.assertEqual(meta["last_submission_count"], 3)
        self.assertEqual(meta["last_blocked_count"], 2)
        self.assertEqual(meta["last_blocked_reasons"], {"OBLIGATION_NEEDS_HUMAN": 1, "OTHER": 1})
        self.runtime.now += 20.0
        self.read()
        self.assertIsNone(self.scanner.metadata(sid)["last_blocked_count"])
        self.assertNotIn("last_blocked_reasons", self.scanner.metadata(sid))

    def test_stale_card_jobs_close_after_ttl_and_stop_resubmitting(self):
        # 2026-11-14 队列结案：派发不活跃时卡尾收尾候选会永久挂队（调度器
        # 只在派发轮询时过期条目）。同一会话卡尾超过 TTL 后停止重复提交并
        # 计入 card_jobs_closed；TTL 内仍正常提交。
        sid = "11111111-1111-4111-8111-111111111111"
        def with_card():
            data = result()
            data["card_replies"] = [{"buyer_id": "buyer-card", "conversation_id": "conv-card",
                                     "message_id": "message-card"}]
            return data
        self.read()(with_card())
        self.runtime.now += 20.0  # 越过扫描间隔节流（_next = now + interval）
        self.read()(with_card())
        card_jobs = [c for c in self.runtime.accepted if c.kind == "card"]
        self.assertEqual(len(card_jobs), 2)
        # 超 TTL（默认 1800s）：不再提交，计入结案。
        self.runtime.now += 1900.0
        self.read()(with_card())
        self.assertEqual(len([c for c in self.runtime.accepted if c.kind == "card"]), 2)
        self.assertGreaterEqual(self.scanner.metadata(sid)["card_jobs_closed"], 1)
        # 会话卡尾消失后追踪表清理：重新出现时从新计数（未超期即提交）。
        self.runtime.now += 20.0
        self.read()(result("message-one"))
        self.runtime.now += 20.0
        self.read()(with_card())
        self.assertEqual(len([c for c in self.runtime.accepted if c.kind == "card"]), 3)

    def scan_tail(self, field, message):
        data = result()
        data.update(scanned_count=1, total_count=1)
        data[field] = [{"buyer_id": "buyer-one", "conversation_id": "conv-one", "message_id": message}]
        self.read()(data)
        self.runtime.now += 20.0

    def test_new_buyer_message_under_a_card_gets_its_own_deadline(self):
        self.scanner._card_job_ttl = 60.0
        self.scan_tail("card_replies", "old-question")
        self.runtime.now += 60.0
        self.scan_tail("card_replies", "old-question")
        self.assertEqual(self.scanner.metadata(scope().session_id)["card_jobs_closed"], 1)
        self.scan_tail("card_replies", "new-question")
        self.assertEqual([c.message.message_id for c in self.runtime.accepted], ["old-question", "new-question"])

    def test_agent_tail_wait_restarts_for_a_new_buyer_message_in_the_same_chat(self):
        self.scanner._agent_tail_threshold = 3
        for source in ("old-question", "old-question", "new-question", "new-question"):
            self.scan_tail("agent_tails", source)
        self.assertEqual(self.runtime.accepted, [])
        self.scan_tail("agent_tails", "new-question")
        self.assertEqual([c.message.message_id for c in self.runtime.accepted], ["new-question"])

    def test_card_deadline_does_not_cross_a_rebound_shop_in_the_same_session(self):
        self.scanner._card_job_ttl = 60.0
        self.scan_tail("card_replies", "platform-message")
        self.runtime.now += 60.0
        self.scan_tail("card_replies", "platform-message")
        self.runtime.context = (
            replace(scope(), shop_id="second-shop", operator_id="second-operator"), 2, object(), self.runtime.page)
        self.scan_tail("card_replies", "platform-message")
        self.assertEqual([c.scope.shop_id for c in self.runtime.accepted], ["shop-one", "second-shop"])

    def test_system_card_descriptors_pass_through_and_malformed_rejects(self):
        sid = scope().session_id
        raw = result("message-one", "message-two", "message-three")
        raw["scanned_count"] = raw["total_count"] = 4
        raw["skipped"]["system_tail_unverified"] = 1
        raw["system_cards"] = [{"t": "card", "scene": "product_browse_other", "tpl": "pigeon_browse_card"}]
        self.read()(raw)
        self.assertEqual(self.scanner.metadata(sid)["system_cards"],
                         [{"t": "card", "scene": "product_browse_other", "tpl": "pigeon_browse_card"}])
        for bad in (["private customer text"], [{"t": "text", "head": "x" * 65}],
                    [{"t": "card", "scene": "s"}], [{"t": "text", "head": "ok"}, {"t": "evil", "head": ""}],
                    [{"t": "card", "scene": "s", "tpl": "t"}, "extra"]):
            # A fresh scanner per case: the reused callback would be dropped by
            # the reentry guard without reaching the validator.
            case = PendingScannerTests("test_valid_current_candidates_use_separate_scheduler_method")
            case.setUp()
            broken = result("message-one", "message-two", "message-three")
            broken["scanned_count"] = broken["total_count"] = 4
            broken["system_cards"] = bad
            case.read()(broken)
            self.assertEqual(case.scanner.metadata(sid)["phase"], "UNVERIFIED")

    def test_live_work_has_priority_without_any_page_read(self):
        self.runtime.queue["queued"] = 1
        self.scanner.tick()
        self.assertEqual(self.runtime.scripts, [])

    def test_available_queue_room_allows_scan_while_other_work_is_queued(self):
        self.runtime.scheduler.pending_queue_limit = 4
        self.runtime.queue["queued"] = 1
        self.read()(result("pending-with-room"))
        self.assertEqual([item.message.message_id for item in self.runtime.accepted], ["pending-with-room"])

    def test_live_dispatch_started_during_read_does_not_starve_other_conversations(self):
        current = self.runtime.context[0]
        flow = StoreDispatchScheduler(clock=lambda: self.runtime.now, max_queue=4)
        self.runtime.scheduler = flow
        self.runtime.submit_pending = lambda sid, token, candidate: flow.observe_pending(candidate)
        flow.arm(current, 1)
        cohort = StoreCohort(current, 1, self.runtime.now, (), source="verified_store_cohort",
            complete=True, message_identity_verified=True, association_verified=True, generation_verified=True)
        self.assertEqual(flow.install_baseline(cohort).status, "READY")
        live = StoreInboundEvent(current, 1, StoreMessageRef("buyer-active", "conv-active", "original-live"),
            self.runtime.now, source="verified_realtime_event", realtime_verified=True, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True, direction="buyer",
            history=False, automated_source=False, suppressed=False)
        self.assertEqual(flow.observe(live).status, "QUEUED")
        callback = self.read()
        active = flow.next_target(current, 1)
        self.assertEqual(active.event.message.message_id, "original-live")

        # In production the runtime can start dispatch in the same tick that
        # launched the read. The snapshot must leave that active target alone.
        self.runtime.controller.can_accept_target = lambda _: False
        page = result("active", "other")
        page.update(scanned_count=32, total_count=40, next_cursor=32)
        callback(page)
        report = self.scanner.metadata(current.session_id)
        self.assertEqual(report["queued_total"], 1)
        self.assertEqual(report["last_blocked_reasons"], {"PENDING_TARGET_BUSY": 1})
        self.assertEqual(self.scanner._cursors[current.session_id], 32)
        self.assertTrue(flow.metadata(current)["in_flight"])
        self.assertEqual(flow.metadata(current)["queued"], 1)

    def test_capacity_deferred_candidates_are_rechecked_before_advancing_page(self):
        scheduler = self.runtime.scheduler
        scheduler.pending_queue_limit = 4
        self.runtime.queue["queued"] = 1
        page = result("deferred")
        page.update(scanned_count=32, total_count=40, next_cursor=32)
        callback = self.read()
        self.runtime.submit_pending = Mock(return_value=StoreDispatchOutcome("SKIPPED", "PENDING_QUEUE_BUSY"))
        callback(page)
        sid = scope().session_id
        self.assertEqual(self.scanner._cursors[sid], 0)
        self.assertEqual(self.scanner.metadata(sid)["last_blocked_reasons"], {"PENDING_QUEUE_BUSY": 1})
        self.assertEqual(self.scanner.metadata(sid)["phase"], "PARTIAL")
        self.runtime.queue["queued"] = 4
        self.runtime.now = 25.0
        self.scanner.tick()
        self.assertEqual(len(self.runtime.callbacks), 1)
        self.runtime.queue["queued"] = 2
        self.runtime.now = 26.0
        self.runtime.submit_pending.return_value = StoreDispatchOutcome("QUEUED", "VERIFIED_PENDING_REPLY")
        self.read()(page)
        self.assertEqual(self.runtime.submit_pending.call_args.args[-1].observed_at, 26.0)
        self.assertEqual(self.scanner._cursors[sid], 32)

    def test_pre_submit_reentry_does_not_remove_newer_pending_read(self):
        sid = scope().session_id
        newer = {"synthetic": "newer owned request"}
        calls = []
        def replace_pending():
            calls.append(None)
            if len(calls) == 2:
                self.scanner._pending[sid] = newer
        self.runtime.context_hook = replace_pending
        self.scanner.tick()
        self.assertIs(self.scanner._pending.get(sid), newer)
        self.assertEqual(self.runtime.scripts, [])
        self.assertEqual(self.runtime.accepted, [])

    def test_callback_reentry_with_new_read_discards_old_result(self):
        callback = self.read()
        sid = scope().session_id
        successor = {"synthetic": "newer request"}
        self.runtime.context_hook = lambda: self.scanner._pending.__setitem__(sid, successor)
        callback(result("old-message"))
        self.assertIs(self.scanner._pending[sid], successor)
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata(sid)["phase"], "READING")

    def test_completed_newer_read_invalidates_old_callback_result(self):
        callback = self.read()
        sid = scope().session_id
        def completed_new_read():
            self.scanner._read_versions[sid] += 1
        self.runtime.context_hook = completed_new_read
        callback(result("old-message"))
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata(sid)["queued_total"], 0)

    def test_reentrant_new_read_completion_keeps_its_result(self):
        old_callback = self.read()
        sid = scope().session_id
        def start_and_complete_new_read():
            self.runtime.context_hook = None
            self.runtime.now = 11.0
            self.scanner._next_tick = 0.0
            self.scanner._next[sid] = 0.0
            self.scanner.tick()
            self.runtime.callbacks[-1](result("new-message"))
        self.runtime.context_hook = start_and_complete_new_read
        old_callback(result("old-message"))
        self.assertEqual([item.message.message_id for item in self.runtime.accepted], ["new-message"])
        self.assertEqual(self.scanner.metadata(sid)["queued_total"], 1)
        self.assertEqual(self.scanner.metadata(sid)["phase"], "READY")

    def test_context_changed_during_response_clock_discards_old_candidate(self):
        callback = self.read()
        sid = scope().session_id
        self.scanner._pending[sid]["diag_sampled"] = False
        calls = []
        def reentrant_clock():
            calls.append(None)
            if len(calls) == 2:
                self.runtime.context = (self.runtime.context[0], 2, object(), self.runtime.page)
            return self.runtime.now
        self.scanner.clock = reentrant_clock
        callback(result("old-message"))
        self.assertEqual(self.runtime.accepted, [])

    def test_reentrant_wait_does_not_get_overwritten_by_old_response(self):
        callback = self.read()
        sid = scope().session_id
        self.scanner._pending[sid]["diag_sampled"] = False
        def set_wait():
            self.runtime.context_hook = None
            self.runtime.context = None
            self.scanner._next_tick = 0.0
            self.scanner.tick()
        self.runtime.context_hook = set_wait
        callback(result("old-message"))
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata(sid)["phase"], "WAIT")

    def test_pre_submit_generation_change_discards_only_old_read_and_restarts(self):
        sid = scope().session_id
        calls = []
        def change_generation():
            calls.append(None)
            if len(calls) == 2:
                self.runtime.context = (self.runtime.context[0], 2, object(), self.runtime.page)
        self.runtime.context_hook = change_generation
        self.scanner.tick()
        self.assertNotIn(sid, self.scanner._pending)
        self.assertEqual(self.runtime.scripts, [])
        self.runtime.context_hook = None
        self.runtime.now += 1.0
        self.scanner.tick()
        self.assertIn(sid, self.scanner._pending)
        self.assertEqual(len(self.runtime.scripts), 1)
        self.assertEqual(self.runtime.accepted, [])

    def test_old_callback_after_pause_or_new_generation_cannot_queue(self):
        for mode in ("pause", "generation", "dispose"):
            with self.subTest(mode=mode):
                self.setUp()
                callback = self.read()
                if mode == "pause":
                    self.runtime.run.enabled = False
                elif mode == "generation":
                    self.runtime.context = (self.runtime.context[0], 2, object(), self.runtime.page)
                else:
                    self.scanner.dispose()
                callback(result("message-one"))
                self.assertEqual(self.runtime.accepted, [])

    def test_read_deadline_is_checked_after_synchronous_context_read(self):
        callback = self.read()
        self.runtime.context_hook = lambda: setattr(self.runtime, "now", 31.0)
        callback(result("message-one"))
        self.assertEqual(self.runtime.accepted, [])

    def test_timeout_then_late_callback_does_not_queue(self):
        callback = self.read()
        # The read budget is 20s: probes measured 1.8-5.7s, so a 5s budget used
        # to expire ordinary reads and mark a store receive-unverified. Expire
        # this one by passing that wider budget, not by shortening the scanner.
        # The 20s budget now outlives the 15s scan interval, so hold the next
        # scan back: otherwise it is due before the read ever expires and would
        # supersede the expiry this test is about.
        self.scanner._next[scope().session_id] = 60.0
        self.runtime.now = 31.0
        self.scanner.tick()
        callback(result("message-one"))
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata("11111111-1111-4111-8111-111111111111")["phase"], "READ_TIMEOUT")

    def test_timeout_log_reentry_preserves_a_newer_pending_read(self):
        sid = scope().session_id
        old_callback = self.read()
        old_pending = self.scanner._pending[sid]
        replacement = dict(old_pending, started=16.0, diag_serial=999)
        self.runtime.now = 31.0
        def log(event, pending, now, tick_late=0.0):
            if event == "timeout":
                self.scanner._pending[sid] = replacement
        self.scanner._diag_log = log
        self.scanner.tick()
        self.assertIs(self.scanner._pending.get(sid), replacement)
        self.assertNotEqual(self.scanner.metadata(sid)["phase"], "READ_TIMEOUT")
        old_callback(result("stale-message"))
        self.assertIs(self.scanner._pending.get(sid), replacement)
        self.assertEqual(self.runtime.accepted, [])

    def test_entire_batch_is_validated_before_first_admission(self):
        raw = result("message-one", "message-two")
        raw["candidates"][1]["shop_id"] = "other-shop"
        self.read()(raw)
        self.assertEqual(self.runtime.accepted, [])

    def test_duplicate_ids_and_truthy_proofs_are_rejected(self):
        for mutate in (lambda r: r["candidates"].append(dict(r["candidates"][0])),
                       lambda r: r.update(account_verified=1), lambda r: r.update(can_send=0),
                       lambda r: r.update(source="wire"), lambda r: r.update(diagnostics=["PRIVATE_BODY"])):
            with self.subTest(mutate=mutate):
                self.setUp()
                raw = result("message-one")
                mutate(raw)
                self.read()(raw)
                self.assertEqual(self.runtime.accepted, [])

    def test_pause_during_first_admission_stops_remaining_batch(self):
        self.runtime.admit_hook = lambda: setattr(self.runtime.run, "enabled", False)
        self.read()(result("message-one", "message-two"))
        self.assertEqual(len(self.runtime.accepted), 1)
        self.assertEqual(self.scanner.metadata("11111111-1111-4111-8111-111111111111")["phase"], "OFF")

    def test_scan_interval_bounds_repeated_reads(self):
        self.read()(result())
        self.runtime.now = 11.0
        self.scanner.tick()
        self.assertEqual(len(self.runtime.scripts), 1)
        self.runtime.now = 25.0
        self.scanner.tick()
        self.assertEqual(len(self.runtime.scripts), 2)

    def test_builder_is_explicit_account_document_read_only(self):
        script = build_pending_script(scope(), reader_source="function(c,a){return a()}", account_script="({})")
        self.assertIn('"documentEpoch": "1000"', script)
        self.assertIn('"diagnosticsVersion": 1', script)
        self.assertIn('"messageEvidenceDetails": true', script)
        self.assertIn('"historyOffsetUnit": "sweep"', script)
        self.assertNotIn("sendMessage", script)
        with self.assertRaises(ValueError):
            build_pending_script(replace(scope(), document_epoch="unknown"), account_script="({})")

    def advance_head(self):
        raw = result()
        raw.update(next_cursor=32, scanned_count=32, total_count=40)
        self.read()(raw)
        self.assertEqual(self.scanner._cursors[scope().session_id], 32)

    def test_empty_head_batch_advances_to_tail_in_next_build(self):
        self.advance_head()
        self.runtime.now = 25.0
        callback = self.read()
        self.build_mock.assert_called_with(self.runtime.context[0], cursor=32, history_offset=ANY)
        first, second = self.build_mock.call_args_list[-2:]
        self.assertEqual(second.kwargs['history_offset'], first.kwargs['history_offset'])
        raw = result("tail-one")
        raw["scanned_count"] = 8
        raw["total_count"] = 40
        callback(raw)
        self.assertEqual([r.message.message_id for r in self.runtime.accepted], ["tail-one"])
        self.assertEqual(self.scanner._cursors[scope().session_id], 0)

    def test_history_rotation_survives_timeouts_and_same_account_reconnect(self):
        head = dict(result(), next_cursor=32, scanned_count=32, total_count=64)
        tail = dict(result(), scanned_count=32, total_count=64)
        attempts = []
        for sweep in range(3):
            for batch in (head, tail):
                stale_callback = self.read()
                attempts.append(self.build_mock.call_args.kwargs["history_offset"])
                self.runtime.now += self.scanner.read_timeout + 1
                valid_callback = self.read()
                attempts.append(self.build_mock.call_args.kwargs["history_offset"])
                self.assertIsNot(stale_callback, valid_callback)
                stale_callback(batch)
                valid_callback(batch)
                self.runtime.now += self.scanner.interval
            if sweep == 0:
                resumed = replace(self.runtime.context[0], document_epoch="3:2000", connection_epoch="owner-two")
                self.runtime.context = (resumed, 2, object(), self.runtime.page)
        self.assertEqual(attempts, [0] * 4 + [1] * 4 + [2] * 4)

        rebound = replace(self.runtime.context[0], operator_id="operator-other")
        self.runtime.context = (rebound, 2, object(), self.runtime.page)
        self.read()
        self.build_mock.assert_called_with(rebound, cursor=0, history_offset=0)

    def test_all_duplicate_or_held_head_candidates_still_advance(self):
        for status in ("DUPLICATE", "SKIPPED"):
            with self.subTest(status=status):
                self.setUp()
                self.runtime.submit_pending = lambda *_: StoreDispatchOutcome(status, "SYNTHETIC_HELD")
                raw = result(*("head-" + str(i) for i in range(32)))
                raw.update(next_cursor=32, scanned_count=32, total_count=40)
                self.read()(raw)
                self.assertEqual(self.scanner._cursors[scope().session_id], 32)
                self.runtime.now = 25.0
                self.read()
                self.build_mock.assert_called_with(self.runtime.context[0], cursor=32, history_offset=ANY)

    def test_fatal_or_obsolete_diagnostics_in_read_result_cannot_queue_or_advance(self):
        for code in ("PENDING_ACCOUNT_UNVERIFIED", "PENDING_CACHE_NOT_READY", "PENDING_STATE_CHANGED",
                     "PENDING_BUDGET_EXCEEDED", "PENDING_BATCH_LIMIT"):
            with self.subTest(code=code):
                self.setUp()
                self.advance_head()
                self.runtime.now = 25.0
                raw = result("tail-one")
                raw["diagnostics"] = [code]
                self.read()(raw)
                self.assertEqual(self.runtime.accepted, [])
                self.assertEqual(self.scanner._cursors[scope().session_id], 32)
                self.assertEqual(self.scanner.metadata(scope().session_id)["phase"], "UNVERIFIED")

    def test_only_benign_group_skip_diagnostic_may_accompany_read_candidates(self):
        raw = result("clean-one")
        raw.update(diagnostics=["PENDING_LATEST_UNVERIFIED"], scanned_count=32, next_cursor=32, total_count=40)
        raw["skipped"]["latest_unverified"] = 31
        self.read()(raw)
        self.assertEqual(len(self.runtime.accepted), 1)
        self.assertEqual(self.scanner._cursors[scope().session_id], 32)
        state = self.scanner.metadata(scope().session_id)
        self.assertEqual(state["phase"], "PARTIAL")
        self.assertEqual(state["skipped"]["latest_unverified"], 31)

    def test_dirty_zero_candidates_is_partial_and_next_clean_scan_clears_diagnostic(self):
        raw = result()
        raw.update(scanned_count=1, total_count=1, diagnostics=["PENDING_LATEST_UNVERIFIED"])
        raw["skipped"]["latest_unverified"] = 1
        self.read()(raw)
        state = self.scanner.metadata(scope().session_id)
        self.assertEqual((state["phase"], state["candidate_count"], state["read_count"]), ("PARTIAL", 0, 1))
        self.assertEqual(state["diagnostics"], ["PENDING_LATEST_UNVERIFIED"])
        state["skipped"]["latest_unverified"] = 999
        state["diagnostics"].append("PRIVATE")
        self.assertEqual(self.scanner.metadata(scope().session_id)["skipped"]["latest_unverified"], 1)
        self.runtime.now += 15
        self.read()(result())
        current = self.scanner.metadata(scope().session_id)
        self.assertEqual((current["phase"], current["diagnostics"]), ("READY", []))

    def test_cursor_past_256_is_forwarded_and_final_candidate_uses_original_admission(self):
        for index in range(9):
            raw = result()
            raw.update(scanned_count=32, total_count=300, next_cursor=(index + 1) * 32)
            raw["skipped"]["inactive"] = 32
            self.read()(raw)
            self.runtime.now += 15
        callback = self.read()
        self.build_mock.assert_called_with(self.runtime.context[0], cursor=288, history_offset=ANY)
        tail = result("tail-299")
        tail.update(scanned_count=12, total_count=300)
        tail["skipped"]["inactive"] = 11
        callback(tail)
        self.assertEqual([row.message.message_id for row in self.runtime.accepted], ["tail-299"])
        self.assertEqual(self.scanner._cursors[scope().session_id], 0)

    def test_rejected_scan_exports_only_fixed_diagnostic_codes(self):
        raw = result()
        raw.update(status="UNVERIFIED", diagnostics=["PENDING_CACHE_NOT_READY", "PRIVATE_CUSTOMER_TEXT"])
        self.read()(raw)
        state = self.scanner.metadata(scope().session_id)
        self.assertEqual(state["phase"], "UNVERIFIED")
        self.assertEqual(state["diagnostics"], ["PENDING_CACHE_NOT_READY"])
        self.assertEqual(self.runtime.accepted, [])

    def test_skip_counters_and_cache_size_are_bounded_exact_types(self):
        for changes in ({"total_count": True}, {"total_count": -1}, {"total_count": 1000001},
                        {"total_count": 0}, {"skipped": {}}, {"skipped": {"PRIVATE": 1}}):
            with self.subTest(changes=changes):
                runtime = FakeRuntime()
                scanner = PendingReplyScanner(runtime, clock=lambda: runtime.now)
                scanner.tick()
                raw = result("one")
                raw.update(changes)
                runtime.callbacks[-1](raw)
                self.assertEqual(runtime.accepted, [])
                self.assertEqual(scanner.metadata(scope().session_id)["phase"], "UNVERIFIED")

    def test_pagination_counts_and_cursors_are_exact_bounded_integers(self):
        for changes in ({"next_cursor": True}, {"next_cursor": -1}, {"next_cursor": 1000000},
                        {"scanned_count": True}, {"scanned_count": -1}, {"scanned_count": 33},
                        {"scanned_count": 0}, {"scanned_count": 0, "next_cursor": 32}):
            with self.subTest(changes=changes):
                self.setUp()
                raw = result("one")
                raw.update(changes)
                self.read()(raw)
                self.assertEqual(self.runtime.accepted, [])
                self.assertEqual(self.scanner._cursors[scope().session_id], 0)

    def test_short_verified_pages_advance_only_by_the_scanned_prefix(self):
        sid = scope().session_id
        head = dict(result("head"), scanned_count=2, next_cursor=2, total_count=6)
        self.read()(dict(head, next_cursor=4))
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata(sid)["phase"], "UNVERIFIED")
        self.assertEqual(self.scanner._cursors[sid], 0)

        self.runtime.now += self.scanner.interval
        self.read()(head)
        self.runtime.now += self.scanner.interval
        self.read()(dict(result("middle"), scanned_count=2, next_cursor=4, total_count=6))
        self.runtime.now += self.scanner.interval
        callback = self.read()
        self.build_mock.assert_called_with(scope(), cursor=4, history_offset=0)
        callback(dict(result("tail"), scanned_count=2, total_count=6))
        self.assertEqual([item.message.message_id for item in self.runtime.accepted],
                         ["head", "middle", "tail"])
        self.assertEqual(self.scanner._scan_progress[sid][1:], (0, 1))

    def test_account_change_resets_cursor_and_old_callback_cannot_overwrite_it(self):
        self.advance_head()
        self.runtime.now = 25.0
        old_callback = self.read()
        rebound = replace(self.runtime.context[0], operator_id="operator-two")
        self.runtime.context = (rebound, 2, object(), self.runtime.page)
        self.runtime.now = 26.0
        self.scanner.tick()
        self.build_mock.assert_called_with(self.runtime.context[0], cursor=0, history_offset=ANY)
        self.assertEqual(self.scanner._cursors[scope().session_id], 0)
        raw = result("old-one"); raw.update(next_cursor=99)
        old_callback(raw)
        self.assertEqual(self.scanner._cursors[scope().session_id], 0)
        self.assertEqual(self.runtime.accepted, [])
        self.runtime.callbacks[-1](result("new-one"))
        self.assertEqual([r.message.message_id for r in self.runtime.accepted], ["new-one"])

    def test_same_account_reconnect_reaches_tail_with_fresh_page_proof(self):
        head = result()
        head.update(scanned_count=32, total_count=72, next_cursor=32)
        self.read()(head)
        self.runtime.now = 25.0
        stale = self.read()
        self.runtime.now = 26.0
        self.runtime.context = None
        self.scanner.tick()

        new_scope = replace(scope(), document_epoch="3:2000", connection_epoch="owner-two")
        new_page = SimpleNamespace(runJavaScript=self.runtime.page.runJavaScript)
        self.runtime.context = (new_scope, 2, object(), new_page)
        self.runtime.now = 27.0
        current = self.read()
        self.build_mock.assert_called_with(new_scope, cursor=32, history_offset=ANY)
        stale(result("stale-tail"))
        self.assertEqual(self.runtime.accepted, [])
        middle = result()
        middle.update(scanned_count=32, total_count=72, next_cursor=64)
        current(middle)

        tail_scope = replace(new_scope, document_epoch="4:3000", connection_epoch="owner-three")
        self.runtime.context = (tail_scope, 3, object(), self.runtime.page)
        self.runtime.now = 28.0
        tail_callback = self.read()
        self.build_mock.assert_called_with(tail_scope, cursor=64, history_offset=ANY)
        tail = result("verified-tail")
        tail.update(scanned_count=8, total_count=72)
        tail_callback(tail)
        self.assertEqual([item.message.message_id for item in self.runtime.accepted], ["verified-tail"])
        self.assertEqual(self.runtime.accepted[0].scope, tail_scope)
        self.assertEqual(self.runtime.accepted[0].observed_at, 28.0)
        self.assertEqual(self.scanner._cursors[scope().session_id], 0)

    def test_removed_store_cannot_reuse_its_old_scan_progress(self):
        self.advance_head()
        sid = scope().session_id
        previous = self.runtime._runs.pop(sid)
        self.runtime.now = 11.0
        self.scanner.tick()
        self.runtime._runs[sid] = previous
        self.runtime.context = (scope(), 2, object(), self.runtime.page)
        self.runtime.now = 12.0
        self.read()
        self.build_mock.assert_called_with(scope(), cursor=0, history_offset=ANY)

    def test_disable_dispose_and_old_callbacks_cannot_advance_cursor(self):
        for mode in ("disable", "dispose"):
            with self.subTest(mode=mode):
                self.setUp()
                self.advance_head()
                self.runtime.now = 25.0
                old_callback = self.read()
                if mode == "disable":
                    self.runtime.run.enabled = False
                    self.runtime.now = 26.0
                    self.scanner.tick()
                else:
                    self.scanner.dispose()
                self.assertEqual(self.scanner._cursors, {})
                old_callback(result("old-one"))
                self.assertEqual(self.scanner._cursors, {})
                self.assertEqual(self.runtime.accepted, [])

    def test_timeout_preserves_position_and_late_callback_does_not_advance(self):
        self.advance_head()
        self.runtime.now = 25.0
        old_callback = self.read()
        self.runtime.now = 46.0
        self.scanner.tick()
        old_callback(result("old-one"))
        self.assertEqual(self.scanner._cursors[scope().session_id], 32)
        self.assertEqual(self.runtime.accepted, [])

    def test_pause_during_admission_never_commits_old_result_cursor(self):
        self.advance_head()
        self.runtime.now = 25.0
        self.runtime.admit_hook = lambda: setattr(self.runtime.run, "enabled", False)
        self.read()(result("tail-one", "tail-two"))
        self.assertEqual(self.scanner._cursors[scope().session_id], 32)
        self.assertEqual(len(self.runtime.accepted), 1)
        self.runtime.now = 26.0
        self.scanner.tick()
        self.assertEqual(self.scanner._cursors, {})

    def test_builder_cursor_validation_and_first_page_zero_are_explicit(self):
        self.read()
        self.build_mock.assert_called_with(self.runtime.context[0], cursor=0, history_offset=ANY)
        for cursor in (-1, 1000000, True, "32", 1.2):
            with self.subTest(cursor=cursor):
                with self.assertRaises(ValueError):
                    build_pending_script(scope(), cursor=cursor, reader_source="function(){}", account_script="({})")

    def test_agent_tail_reaches_round_threshold_before_card_submit(self):
        """主动收尾候选必须连续扫描满阈值轮才补发收尾语，避免客服刚回复就
        立即补发打扰买家。达到阈值后以 kind='card' 提交（走固定收尾语）。"""
        self.scanner._agent_tail_threshold = 3
        tail = {"conversation_id": "conv-tail", "buyer_id": "buyer-tail", "message_id": "tail-message"}

        def scan_with_tail():
            raw = result()
            raw["agent_tails"] = [dict(tail)]
            self.read()(raw)
            self.runtime.now += 15  # 推进到下一次扫描到期

        # 第 1、2 轮：计数累加但未达阈值，不得提交。
        scan_with_tail()
        scan_with_tail()
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner._agent_tail_counts[scope().session_id][StoreMessageRef(**tail)], 2)
        # 第 3 轮：达阈值，提交为收尾语。
        scan_with_tail()
        self.assertEqual(len(self.runtime.accepted), 1)
        self.assertEqual(self.runtime.accepted[0].kind, "card")
        self.assertEqual(self.runtime.accepted[0].message.message_id, "tail-message")

    def test_agent_tail_count_resets_when_conversation_stops_being_tail(self):
        """「连续」语义：会话一旦退出 agent_tails（如买家回复、尾部变化），
        累计轮次清空；重新成为客服尾时从 1 重新计数，避免跨次隔很久的两次
        沉默被累加成一次收尾。"""
        self.scanner._agent_tail_threshold = 3
        tail = {"conversation_id": "conv-tail", "buyer_id": "buyer-tail", "message_id": "tail-message"}

        def scan_with_tail():
            raw = result()
            raw["agent_tails"] = [dict(tail)]
            self.read()(raw)
            self.runtime.now += 15  # 推进到下一次扫描到期

        scan_with_tail()  # 计数=1
        scan_with_tail()  # 计数=2
        self.assertEqual(self.runtime.accepted, [])
        # 会话退出 agent_tails（agent_tails=[]），计数清空。
        self.read()(result())
        self.runtime.now += 15
        self.assertNotIn(StoreMessageRef(**tail), self.scanner._agent_tail_counts[scope().session_id])
        # 重新成为客服尾：从 1 重新计数，仍不达阈值。
        scan_with_tail()  # 计数=1
        scan_with_tail()  # 计数=2
        self.assertEqual(self.runtime.accepted, [])
        scan_with_tail()  # 计数=3，达阈值提交
        self.assertEqual(len(self.runtime.accepted), 1)
        self.assertEqual(self.runtime.accepted[0].kind, "card")

