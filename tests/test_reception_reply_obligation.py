# -*- coding: utf-8 -*-
"""回复义务账本状态机测试（强制回复闭环持久层）。"""

import sqlite3
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from core.reception_reply_obligation import (
    OfficialPendingSignal,
    OBLIGATION_STATUS_COMPLETED,
    OBLIGATION_STATUS_IN_FLIGHT,
    OBLIGATION_STATUS_NEEDS_HUMAN,
    OBLIGATION_STATUS_OPEN,
    OBLIGATION_STATUS_RETIRED,
    ReplyObligationLedger,
)

NOW = 1_764_000_000.0  # 任意固定 epoch 秒


def signal(**overrides):
    base = dict(
        platform="pinduoduo",
        shop_id="348438542",
        conversation_key="conv-abc",
        signal_type="official_unreply_panel",
        observed_at=NOW,
        message_key="msg-1",
        evidence="panel row",
    )
    base.update(overrides)
    return OfficialPendingSignal(**base)


class ObligationLedgerTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.ledger = ReplyObligationLedger(Path(self._tmp.name) / "reply_obligations.sqlite3")

    def tearDown(self):
        self._tmp.cleanup()

    def key(self, **overrides):
        return self.ledger.upsert_signal(signal(**overrides), now=NOW)

    # ------------------------------------------------------------------
    # 契约与校验

    def test_signal_validation_rejects_unsupported_inputs(self):
        with self.assertRaises(ValueError):
            signal(platform="taobao").validated()
        with self.assertRaises(ValueError):
            signal(signal_type="my_guess").validated()
        with self.assertRaises(ValueError):
            signal(shop_id="").validated()
        with self.assertRaises(ValueError):
            signal(conversation_key="").validated()
        with self.assertRaises(ValueError):
            signal(observed_at=float("nan")).validated()

    def test_obligation_key_is_stable_and_scoped_by_identity(self):
        first = self.key()
        self.assertEqual(first, self.key())
        self.assertNotEqual(first, self.key(conversation_key="conv-other"))
        self.assertNotEqual(first, self.key(shop_id="931389818"))
        self.assertNotEqual(first, self.key(platform="douyin"))

    # ------------------------------------------------------------------
    # 状态机主流程

    def test_upsert_creates_open_obligation(self):
        key = self.key()
        record = self.ledger.get(key)
        self.assertIsNotNone(record)
        self.assertEqual(record.status, OBLIGATION_STATUS_OPEN)
        self.assertEqual(record.platform, "pinduoduo")
        self.assertEqual(record.signal_type, "official_unreply_panel")
        self.assertEqual(record.attempts, 0)
        self.assertEqual(self.ledger.counts(), {"open": 1})

    def test_only_new_message_reopens_completed_obligation(self):
        key = self.key()
        self.assertTrue(self.ledger.complete(key, evidence="platform_confirmed", now=NOW))
        self.ledger.upsert_signal(signal(observed_at=NOW + 30))
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_COMPLETED)
        self.ledger.upsert_signal(signal(message_key="msg-2", observed_at=NOW + 60))
        self.ledger.upsert_signal(signal(observed_at=NOW + 40))
        record = self.ledger.get(key)
        self.assertEqual((record.status, record.message_key), (OBLIGATION_STATUS_OPEN, "msg-2"))
        self.assertEqual(record.last_signal_at, NOW + 60)
        self.assertIsNone(record.retry_after)

    def test_duplicate_signal_preserves_human_and_new_message_reopens(self):
        key = self.key()
        self.assertTrue(self.ledger.needs_human(key, reason="all_methods_failed", now=NOW))
        self.ledger.upsert_signal(signal(observed_at=NOW + 60), now=NOW + 60)
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_NEEDS_HUMAN)
        self.ledger.upsert_signal(signal(message_key="msg-2", observed_at=NOW + 70), now=NOW + 70)
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_OPEN)

        timed_out = signal(conversation_key="pdd-timeout")
        timeout_key = self.ledger.upsert_signal(timed_out)
        self.assertTrue(self.ledger.needs_human(timeout_key, reason="focus_deadline_exhausted", now=NOW + 1,
                                               message_key=timed_out.message_key, dispatch_key=""))
        repeated = replace(timed_out, observed_at=NOW + 400)
        self.ledger.upsert_signal(repeated)
        self.assertFalse(self.ledger.reopen_focus_failure(repeated))
        self.assertEqual(self.ledger.get(timeout_key).status, OBLIGATION_STATUS_NEEDS_HUMAN)
        next_source = replace(repeated, message_key="pdd-next-message", observed_at=NOW + 401)
        self.ledger.upsert_signal(next_source)
        row = self.ledger.get(timeout_key)
        self.assertEqual((row.status, row.message_key), (OBLIGATION_STATUS_OPEN, next_source.message_key))

        key2 = self.key(conversation_key="conv-retired")
        self.assertTrue(self.ledger.retire(key2, reason="session_closed", now=NOW))
        self.ledger.upsert_signal(signal(conversation_key="conv-retired", observed_at=NOW + 60), now=NOW + 60)
        self.assertEqual(self.ledger.get(key2).status, OBLIGATION_STATUS_OPEN)

    def test_upsert_refreshes_signal_type_and_message_key(self):
        key = self.key()
        self.ledger.upsert_signal(
            signal(signal_type="session_countdown", message_key="msg-9", observed_at=NOW + 30),
            now=NOW + 30,
        )
        record = self.ledger.get(key)
        self.assertEqual(record.signal_type, "session_countdown")
        self.assertEqual(record.message_key, "msg-9")
        self.assertEqual(record.first_seen_at, NOW)

    # ------------------------------------------------------------------
    # 尝试与退避

    def test_repeated_signal_does_not_clear_backoff(self):
        key = self.key()
        self.ledger.mark_attempt(key, result="failed", now=NOW)
        retry_after = self.ledger.get(key).retry_after
        self.ledger.upsert_signal(signal(observed_at=NOW + 1), now=NOW + 1)
        reopened = ReplyObligationLedger(self.ledger.path)
        self.assertEqual(reopened.get(key).retry_after, retry_after)
        self.assertEqual(reopened.due(now=NOW + 1), [])

    def test_in_flight_signal_preserves_original_message_until_reconciled(self):
        key = self.key()
        self.ledger.mark_attempt(key, result="sent_unverified", now=NOW)
        self.ledger.upsert_signal(signal(message_key="msg-2", observed_at=NOW + 1), now=NOW + 1)
        record = ReplyObligationLedger(self.ledger.path).get(key)
        self.assertEqual(record.status, OBLIGATION_STATUS_IN_FLIGHT)
        self.assertEqual(record.message_key, "msg-1")
        self.assertEqual(self.ledger.due(now=NOW + 2), [])

    def test_new_message_clears_old_backoff(self):
        key = self.key()
        self.ledger.mark_attempt(key, result="failed", now=NOW)
        self.ledger.upsert_signal(signal(message_key="msg-2", observed_at=NOW + 1), now=NOW + 1)
        record = self.ledger.get(key)
        self.assertEqual(record.status, OBLIGATION_STATUS_OPEN)
        self.assertIsNone(record.retry_after)

    def test_mark_attempt_sent_moves_to_in_flight(self):
        key = self.key()
        self.assertTrue(self.ledger.mark_attempt(key, result="sent", channel="sdk_send_text",
                                                copy_kind="ai_reply", copy_text="您好", now=NOW))
        record = self.ledger.get(key)
        self.assertEqual(record.status, OBLIGATION_STATUS_IN_FLIGHT)
        self.assertEqual(record.attempts, 1)
        self.assertEqual(record.last_result, "sent")
        self.assertIsNone(record.retry_after)
        attempts = self.ledger.recent_attempts(key)
        self.assertEqual(len(attempts), 1)
        self.assertEqual(attempts[0]["channel"], "sdk_send_text")
        self.assertEqual(attempts[0]["copy_fingerprint"], __import__(
            "core.reception_reply_obligation", fromlist=["fingerprint_text"]).fingerprint_text("您好"))

    def test_mark_attempt_failed_sets_backoff_and_due_respects_it(self):
        key = self.key()
        self.assertTrue(self.ledger.mark_attempt(key, result="failed", now=NOW))
        record = self.ledger.get(key)
        self.assertEqual(record.status, OBLIGATION_STATUS_OPEN)
        self.assertEqual(record.attempts, 1)
        self.assertIsNotNone(record.retry_after)
        self.assertGreater(record.retry_after, NOW)

        self.assertEqual(self.ledger.due(now=NOW), [])
        due = self.ledger.due(now=record.retry_after + 1)
        self.assertEqual([row.obligation_key for row in due], [key])

    def test_failed_attempts_back_off_exponentially(self):
        # 生产实证：旧实现 retry_delay(0) 恒 5s，PDD 一条义务 16 连败每 5s 平推。
        key = self.key()
        delays = []
        for index in range(4):
            at = NOW + index * 1000.0
            self.assertTrue(self.ledger.mark_attempt(key, result="failed", now=at))
            record = self.ledger.get(key)
            self.assertEqual(record.status, OBLIGATION_STATUS_OPEN)
            delays.append(record.retry_after - at)
        self.assertEqual(delays, [5.0, 10.0, 20.0, 40.0])

    def test_consecutive_failures_escalate_to_needs_human(self):
        from core.reception_reply_obligation import _NEEDS_HUMAN_AFTER_FAILURES

        key = self.key()
        at = NOW
        for index in range(_NEEDS_HUMAN_AFTER_FAILURES):
            at += 30.0
            self.assertTrue(self.ledger.mark_attempt(key, result="failed", now=at))
        record = self.ledger.get(key)
        self.assertEqual(record.status, OBLIGATION_STATUS_NEEDS_HUMAN)
        self.assertEqual(record.attempts, _NEEDS_HUMAN_AFTER_FAILURES)
        self.assertIsNone(record.retry_after)
        # 升级后不再进入 due()（人工介入弹窗经 needs_human 摘要消费）
        self.assertEqual(self.ledger.due(now=at + 9999), [])
        # 同一条消息的重复提示不能立即清除人工状态
        self.ledger.upsert_signal(signal(observed_at=at + 60), now=at + 60)
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_NEEDS_HUMAN)

    def test_skipped_failures_do_not_escalate_and_break_streak(self):
        from core.reception_reply_obligation import _NEEDS_HUMAN_AFTER_FAILURES

        key = self.key()
        at = NOW
        for index in range(_NEEDS_HUMAN_AFTER_FAILURES * 2):
            at += 30.0
            result = "skipped" if index % 2 == 0 else "failed"
            self.ledger.mark_attempt(key, result=result, now=at)
        # skipped 是环境性跳过（暂停/队列过期），打断连败序列，永不升级
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_OPEN)

    def test_failed_callback_cannot_reopen_unverified_dispatch(self):
        key = self.key()
        dispatch_key = "a" * 64
        self.assertTrue(self.ledger.mark_attempt(key, result="sent_unverified", now=NOW,
                                                message_key="msg-1", dispatch_key=dispatch_key))
        self.assertFalse(self.ledger.mark_attempt(key, result="failed", now=NOW + 1))
        self.assertEqual(self.ledger.due(now=NOW + 1000, open_only=True), [])
        self.assertFalse(self.ledger.retire(key, reason="not_evidence", now=NOW + 1000))
        self.assertTrue(self.ledger.needs_human(key, reason="delivery_unverified", now=NOW + 1000))
        self.ledger.upsert_signal(signal(message_key="msg-2", observed_at=NOW + 1001))
        row, = self.ledger.pending_confirmations(OBLIGATION_STATUS_NEEDS_HUMAN)
        self.assertEqual((row.message_key, row.dispatch_key), ("msg-1", dispatch_key))
        self.assertFalse(self.ledger.complete(key, evidence="answer_present", now=NOW + 1002,
                                             message_key="msg-2", dispatch_key=dispatch_key))
        self.assertTrue(self.ledger.resolve_confirmation(row, evidence="answer_present", now=NOW + 1002))
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_COMPLETED)

    def test_mark_attempt_rejects_unknown_result_and_closed_status(self):
        key = self.key()
        with self.assertRaises(ValueError):
            self.ledger.mark_attempt(key, result="maybe", now=NOW)
        self.ledger.complete(key, evidence="platform_confirmed", now=NOW)
        self.assertFalse(self.ledger.mark_attempt(key, result="sent", now=NOW))

    def test_due_excludes_other_statuses_and_filters(self):
        key_open = self.key()
        key_inflight = self.key(conversation_key="conv-b")
        self.ledger.mark_attempt(key_inflight, result="sent", now=NOW)
        key_human = self.key(conversation_key="conv-c")
        self.ledger.needs_human(key_human, reason="exhausted", now=NOW)
        # 新鲜 in_flight（未停滞）不回收；needs_human/retired 永不 due
        self.assertEqual({row.obligation_key for row in self.ledger.due(
            now=NOW + 999, in_flight_ttl=10 ** 9)}, {key_open})
        self.assertEqual(self.ledger.due(now=NOW + 999, platform="douyin"), [])
        self.assertEqual(self.ledger.due(now=NOW + 999, store_key="nope"), [])

    def test_in_flight_can_be_completed_then_stays_closed(self):
        key = self.key()
        self.ledger.mark_attempt(key, result="sent", now=NOW)
        self.assertTrue(self.ledger.complete(key, evidence="platform_confirmed", now=NOW + 10))
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_COMPLETED)
        self.assertFalse(self.ledger.complete(key, evidence="answer_present", now=NOW + 20))

    # ------------------------------------------------------------------
    # 完成证据 fail-closed

    def test_complete_requires_valid_evidence(self):
        key = self.key()
        for bad in ("", "i_believe_it_worked", "SENT"):
            with self.assertRaises(ValueError):
                self.ledger.complete(key, evidence=bad, now=NOW)
        self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_OPEN)

    def test_needs_human_and_retire_semantics(self):
        key = self.key()
        self.assertTrue(self.ledger.needs_human(key, reason="all_methods_failed", now=NOW))
        record = self.ledger.get(key)
        self.assertEqual(record.status, OBLIGATION_STATUS_NEEDS_HUMAN)
        self.assertEqual(record.last_result, "all_methods_failed")
        self.assertNotIn(key, {row.obligation_key for row in self.ledger.due(now=NOW + 9999)})

        key2 = self.key(conversation_key="conv-r")
        self.assertTrue(self.ledger.retire(key2, reason="platform_closed_session", now=NOW))
        self.assertEqual(self.ledger.get(key2).status, OBLIGATION_STATUS_RETIRED)
        # 已 completed 的义务不被 retire 覆盖
        key3 = self.key(conversation_key="conv-done")
        self.ledger.complete(key3, evidence="official_signal_cleared", now=NOW)
        self.assertFalse(self.ledger.retire(key3, reason="late", now=NOW))

    # ------------------------------------------------------------------
    # 防刷屏护栏：文案指纹去重

    def test_fingerprint_dedupe_window(self):
        key = self.key()
        self.ledger.mark_attempt(key, result="sent", copy_text="不好意思让您久等了", now=NOW)
        fp = __import__("core.reception_reply_obligation",
                         fromlist=["fingerprint_text"]).fingerprint_text("不好意思让您久等了")
        self.assertTrue(self.ledger.has_recent_fingerprint(key, fp, within_seconds=3600, now=NOW + 100))
        self.assertFalse(self.ledger.has_recent_fingerprint(key, fp, within_seconds=3600, now=NOW + 7200))
        self.assertFalse(self.ledger.has_recent_fingerprint(key, "", within_seconds=3600, now=NOW))
        self.assertFalse(self.ledger.has_recent_fingerprint(key, "other", within_seconds=3600, now=NOW))

    # ------------------------------------------------------------------
    # 持久化与隐私

    def test_state_survives_reconnect(self):
        key = self.key()
        self.ledger.mark_attempt(key, result="sent_unverified", now=NOW)
        reopened = ReplyObligationLedger(self.ledger.path)
        record = reopened.get(key)
        self.assertEqual(record.status, OBLIGATION_STATUS_IN_FLIGHT)
        self.assertEqual(record.attempts, 1)

    def test_no_buyer_text_is_persisted(self):
        secret = "买家原文内容绝不入库-隐私哨兵-9f3a"
        key = self.key()
        self.ledger.mark_attempt(key, result="sent", copy_text=secret, now=NOW)
        connection = sqlite3.connect(self.ledger.path)
        try:
            raw = connection.execute(
                "SELECT copy_fingerprint FROM reply_attempts_v1").fetchall()
        finally:
            connection.close()
        blob = Path(self.ledger.path).read_bytes()
        self.assertNotIn(secret.encode("utf-8"), blob)
        self.assertTrue(all(row[0] and len(row[0]) == 32 for row in raw))

    def test_focus_recovery_requires_new_signal_and_excludes_other_failures(self):
        for failure_detail in ("focus_deadline_failed", "target_buyer_unverified", "NOT_SENT"):
            with self.subTest(detail=failure_detail):
                initial = signal(conversation_key=failure_detail)
                key = self.ledger.upsert_signal(initial)
                for offset in range(6):
                    self.assertTrue(self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                        detail=failure_detail if offset == 0 else "focus_retry_exhausted", now=NOW + offset,
                        message_key=initial.message_key))
                self.assertEqual(self.ledger.get(key).status, OBLIGATION_STATUS_NEEDS_HUMAN)
                too_soon = replace(initial, observed_at=NOW + 100)
                self.ledger.upsert_signal(too_soon)
                self.assertFalse(self.ledger.reopen_focus_failure(too_soon))
                fresh = replace(initial, observed_at=NOW + 310)
                self.assertFalse(self.ledger.reopen_focus_failure(fresh))
                self.ledger.upsert_signal(fresh)
                self.assertFalse(self.ledger.reopen_focus_failure(replace(fresh, message_key="other-message")))
                self.assertFalse(self.ledger.reopen_focus_failure(replace(fresh, shop_id="other-shop")))
                eligible = failure_detail == "focus_deadline_failed"
                self.assertEqual(self.ledger.reopen_focus_failure(fresh), eligible)
                self.assertEqual(self.ledger.get(key).status,
                    OBLIGATION_STATUS_OPEN if eligible else OBLIGATION_STATUS_NEEDS_HUMAN)
                if eligible:
                    reloaded = ReplyObligationLedger(self.ledger.path)
                    self.assertTrue(reloaded.mark_attempt(key, result="skipped", now=NOW + 311,
                        message_key=initial.message_key))
                    self.assertEqual(reloaded.get(key).status, OBLIGATION_STATUS_NEEDS_HUMAN)
                    again = replace(fresh, observed_at=NOW + 720)
                    reloaded.upsert_signal(again)
                    self.assertFalse(reloaded.reopen_focus_failure(again))

    def test_verified_sender_history_recovery_reopens_same_source_once(self):
        initial = signal(platform="douyin", signal_type="session_unread", conversation_key="sender-review")
        key = self.ledger.upsert_signal(initial)
        for offset in range(6):
            self.assertTrue(self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                detail="target_buyer_unverified", now=NOW + offset, message_key=initial.message_key))
        fresh = replace(initial, observed_at=NOW + 310)
        self.ledger.upsert_signal(fresh)
        self.assertFalse(self.ledger.reopen_focus_failure(fresh))
        self.assertTrue(self.ledger.reopen_focus_failure(fresh, verified_sender_history=True))
        reopened = ReplyObligationLedger(self.ledger.path)
        self.assertTrue(reopened.mark_attempt(key, result="skipped", now=NOW + 311,
            message_key=initial.message_key))
        self.assertEqual(reopened.get(key).status, OBLIGATION_STATUS_NEEDS_HUMAN)
        again = replace(fresh, observed_at=NOW + 720)
        reopened.upsert_signal(again)
        self.assertFalse(reopened.reopen_focus_failure(again, verified_sender_history=True))

    def test_sender_history_anchor_lookup_excludes_mixed_failure_history(self):
        initial = signal(platform="douyin", signal_type="session_unread", conversation_key="mixed-review")
        key = self.ledger.upsert_signal(initial)
        for offset in range(6):
            reason = "focus_deadline_failed" if offset == 0 else "target_buyer_unverified"
            self.assertTrue(self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                detail=reason, now=NOW + offset, message_key=initial.message_key))
        fresh = replace(initial, observed_at=NOW + 310)
        self.ledger.upsert_signal(fresh)
        row = self.ledger.get(key)
        self.assertEqual(row.status, OBLIGATION_STATUS_NEEDS_HUMAN)
        self.assertEqual(self.ledger.sender_history_review_anchors(row.store_key, now=NOW + 310), ())
        self.assertFalse(self.ledger.reopen_focus_failure(fresh, verified_sender_history=True))

    def test_old_douyin_exhaustion_without_exact_timeout_is_not_reopened(self):
        for detail in ("focus_retry_exhausted", "focus_deadline_retry_exhausted"):
            with self.subTest(detail=detail):
                initial = signal(platform="douyin", signal_type="session_unread", conversation_key=detail)
                key = self.ledger.upsert_signal(initial)
                for offset in range(6):
                    self.assertTrue(self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                        detail=detail, now=NOW + offset, message_key=initial.message_key))
                fresh = replace(initial, observed_at=NOW + 310)
                self.ledger.upsert_signal(fresh)
                self.assertEqual(self.ledger.reopen_focus_failure(fresh), detail == "focus_deadline_retry_exhausted")

    def test_review_reasons_are_scoped_to_current_attempt_and_keep_delivery_uncertain(self):
        held = self.key(conversation_key="awaiting-proof")
        self.assertTrue(self.ledger.mark_attempt(held, result="sent_unverified", now=NOW, dispatch_key="b" * 64))
        self.assertTrue(self.ledger.needs_human(held, reason="manual_review", now=NOW + 1))
        manual = self.key(conversation_key="manual")
        self.assertTrue(self.ledger.needs_human(manual, reason="manual_review", now=NOW + 1))
        unknown = self.key(conversation_key="old-code")
        self.assertTrue(self.ledger.needs_human(unknown, reason="unknown historical code", now=NOW + 1))
        direct_timeout = self.key(conversation_key="direct-timeout")
        self.assertTrue(self.ledger.needs_human(direct_timeout, reason="focus_deadline_exhausted", now=NOW + 1))
        self.key(conversation_key="still-open")

        dy = signal(platform="douyin", signal_type="session_unread", conversation_key="timeout")
        dy_key = self.ledger.upsert_signal(dy)
        pdd = signal(conversation_key="timeout")
        pdd_key = self.ledger.upsert_signal(pdd)
        for key in (dy_key, pdd_key):
            for i in range(6):
                self.assertTrue(self.ledger.mark_attempt(key, result="failed", channel="store_dispatch",
                    detail="focus_retry_exhausted", now=NOW + i))

        empty = signal(shop_id="other-shop").store_key
        keys = (pdd.store_key, dy.store_key, empty, pdd.store_key)
        self.assertEqual(self.ledger.review_reason_counts(keys), {
            pdd.store_key: {"delivery_unverified": 1, "manual_review": 1, "focus_timeout": 2,
                            "reason_unverified": 1},
            dy.store_key: {"processing_incomplete": 1},
            empty: {},
        })
        self.ledger.upsert_signal(replace(pdd, message_key="new-source", observed_at=NOW + 20))
        self.assertTrue(self.ledger.needs_human(pdd_key, reason="manual_review", now=NOW + 21))
        self.assertEqual(self.ledger.review_reason_counts((pdd.store_key,))[pdd.store_key],
                         {"delivery_unverified": 1, "manual_review": 2, "focus_timeout": 1, "reason_unverified": 1})


if __name__ == "__main__":
    unittest.main()
