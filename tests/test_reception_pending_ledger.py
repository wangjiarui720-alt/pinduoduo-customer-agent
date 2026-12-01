"""Durable BASELINE-only pending promotion; temporary SQLite, no platform IO."""
import asyncio
from dataclasses import replace
from pathlib import Path
import tempfile
from concurrent.futures import ThreadPoolExecutor
import unittest
from unittest.mock import AsyncMock
from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot, _Ledger, _message_key, _store_key


class PendingLedgerTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / "ledger.sqlite"
        self.now = 1000.0
        self.engine = AsyncMock(return_value={"text": "synthetic reply", "jev_available": True,
            "may_auto_send": True, "reason": "ready"})
        self.core = ReceptionAutoReply(ledger_path=self.path, reply_engine=self.engine, clock=lambda: self.now)
        self.core.set_enabled("session-a", True)
    def snapshot(self, **changes):
        return replace(ReceptionSnapshot(platform="douyin", session_id="session-a", shop_id="shop-a",
            operator_id="operator-a", customer_uid="buyer-a", conversation_id="conversation-a",
            message_id="pending-a", source_text="synthetic buyer request", page_epoch="1:document",
            observed_at=self.now, identity_verified=True, direction="incoming", is_latest=True,
            is_unreplied=True, page_ready=True, observation_complete=True, route_mode="target",
            target_proof=True, baseline_message_ids=("history-a", "pending-a")), **changes)
    def establish(self, core=None, **changes):
        core = core or self.core
        self.assertIsNone(core.observe(self.snapshot(**changes)))
        self.assertEqual(core.last_outcomes["session-a"].status, "BASELINE")

    async def test_existing_baseline_promotes_once_then_uses_original_prepare_and_jve(self):
        self.establish()
        pending = self.snapshot(pending_reply_authorized=True)
        job = self.core.observe(pending)
        self.assertIsNotNone(job)
        self.assertEqual(self.core.status_for(pending), "GENERATING")
        prepared = await self.core.prepare(job)
        self.assertEqual(prepared.status, "PREPARED")
        self.engine.assert_awaited_once()
        self.assertIsNone(self.core.observe(pending))
        self.assertEqual(self.core.status_for(pending), "PREPARED")

    def test_unseen_pending_id_may_be_claimed_without_inserting_it_as_history(self):
        self.establish(message_id="", source_text="", baseline_message_ids=("history-a",))
        pending = self.snapshot(pending_reply_authorized=True, baseline_message_ids=("history-a",))
        self.assertIsNotNone(self.core.observe(pending))
        self.assertEqual(self.core.status_for(pending), "GENERATING")

    def test_every_previously_attempted_or_uncertain_state_remains_closed(self):
        # 2026-11-19 语义更新：CANCELLED 移出关闭列表——pending ticket 的实时
        # 三重证据（官方待回复授权 + 调度器新鲜聚焦 + 扫描器「最后业务消息是
        # 买家」页面判定）构成未送达证明，期间买家发来、从未收到回复的
        # CANCELLED 消息（早期事件过期/TTL 结算作废）必须复活，否则抖音
        # 积压会话被永久 duplicate 锁死。已送达场景由候选语义防重：我方回复
        # 落页面尾部后扫描器不再产生候选。其余不确定状态保持关闭。
        for status in ("SENT", "SENT_UNVERIFIED", "GENERATING", "PREPARED", "DRAFT_REVIEW",
                       "ERROR", "SKIPPED", "NOT_SENT"):
            with self.subTest(status=status):
                folder = Path(self.folder.name) / (status + ".sqlite")
                core = ReceptionAutoReply(ledger_path=folder, reply_engine=self.engine, clock=lambda: self.now)
                core.set_enabled("session-a", True)
                pending = self.snapshot(pending_reply_authorized=True)
                core._ledger.claim(_message_key(pending), status)
                self.establish(core)
                self.assertIsNone(core.observe(pending))
                self.assertEqual(core.status_for(pending), status)

    def test_cancelled_unreplied_message_revives_under_a_fresh_pending_ticket(self):
        folder = Path(self.folder.name) / "cancel-revive.sqlite"
        core = ReceptionAutoReply(ledger_path=folder, reply_engine=self.engine, clock=lambda: self.now)
        core.set_enabled("session-a", True)
        pending = self.snapshot(pending_reply_authorized=True)
        core._ledger.claim(_message_key(pending), "CANCELLED")
        self.establish(core)
        job = core.observe(pending)
        self.assertIsNotNone(job)
        self.assertEqual(core.status_for(pending), "GENERATING")

    def _reserve_previous_pending(self, snapshot):
        key, owner, reservation = _message_key(snapshot), "a" * 32, "b" * 32
        ledger = self.core._ledger
        self.assertTrue(ledger.claim_owned(key, owner))
        self.assertTrue(ledger.transition_owned(key, owner, "PREPARED", expected=("GENERATING",)))
        self.assertEqual(ledger.reserve_owned_store(key, owner, reservation, "douyin", "shop-a"), "RESERVED")
        return key, owner, reservation

    def test_verified_not_sent_retries_for_official_pending_regardless_of_buyer_tail(self):
        # 官方待回复候选（pending_reply_authorized=True）的 CANCELLED+OWNED_NOT_SENT
        # 消息应复活重试，即使买家消息不是字面尾（is_unreplied=False——商家自动
        # 回复/平台系统卡跟在买家消息之后）。平台「待回复」信号权威（dispatch
        # focus 校验 already_replied+official 放行、production latest_inbound==anchor
        # 兜底「买家仍是最新入站消息」），故只要求 pending 权威信号 + 账本
        # OWNED_NOT_SENT 证明，不再要求 is_unreplied。真机「服务态度预警·长时间
        # 未回复」系统卡尾候选因此复活，不再永久 duplicate_message 锁死。
        pending = self.snapshot(pending_reply_authorized=True)
        key, owner, reservation = self._reserve_previous_pending(pending)
        ledger = self.core._ledger
        self.assertTrue(ledger.complete_owned_store(key, owner, reservation, "douyin", "shop-a", "CANCELLED"))
        self.establish()
        job = self.core.observe(replace(pending, is_unreplied=False))
        self.assertIsNotNone(job)
        self.assertEqual(job.message_key, key)
        self.assertEqual(self.core.status_for(pending), "GENERATING")
        self.assertIsNone(self.core.observe(replace(pending, is_unreplied=False)))

    def test_expired_unknown_delivery_goes_to_review_without_generation(self):
        pending = self.snapshot(pending_reply_authorized=True)
        key, _, _ = self._reserve_previous_pending(pending)
        ledger = self.core._ledger
        with ledger._connect() as connection:
            connection.execute("UPDATE reception_messages SET updated_at=1 WHERE message_key=?", (key,))
        self.assertEqual(ledger.settle_stale_unverified(1), 1)
        self.establish()
        self.assertIsNone(self.core.observe(pending))
        outcome = self.core.last_outcomes[pending.session_id]
        self.assertEqual((outcome.status, outcome.reason), ("DRAFT_REVIEW", "delivery_unverified_no_retry"))
        self.assertEqual(self.core.status_for(pending), "CANCELLED")
        # 2026-11-26（661ca34）：TTL 结算（status_before=SENT_UNVERIFIED）的
        # CANCELLED 消息属于「发送后从未确认」，dispatch_evidence 返回
        # verified_not_sent 让义务重开重试（否则 delivery_unverified 永久卡
        # needs_human）。「无新代」由上方 observe→DRAFT_REVIEW 保障，这里
        # 只需确认义务层证据口径正确。
        self.assertEqual(ledger.dispatch_evidence(key), "verified_not_sent")
        self.engine.assert_not_called()

    def test_ordinary_live_route_cannot_promote_a_baseline(self):
        self.establish()
        self.assertIsNone(self.core.observe(self.snapshot()))
        self.assertEqual(self.core.status_for(self.snapshot()), "BASELINE")

    def test_selected_unproved_truthy_or_manual_pending_authorization_is_rejected(self):
        # 2026-11-25 权威语义：{"is_unreplied": False}（尾部成分，平台自动
        # 回复在买家消息之后）对官方授权快照豁免（见 core 决策层豁免注释），
        # 从拒绝列表移除；视口异常（is_latest=False）与其余异常场景保持拒绝。
        for changes in ({"route_mode": "selected"}, {"target_proof": False}, {"manual": True},
                        {"draft_text": "manual draft"}, {"is_latest": False},
                        {"pending_reply_authorized": 1}, {"identity_verified": False}):
            with self.subTest(changes=changes):
                snapshot = self.snapshot(**{"pending_reply_authorized": True, **changes})
                self.assertIsNone(self.core.observe(snapshot))
        self.engine.assert_not_called()

    def test_pending_authorized_unreplied_tail_is_admitted(self):
        """2026-11-25 权威语义回归：官方授权快照 + is_unreplied=False（尾部
        商家消息为平台自动回复，不构成人工回复）→ 放行生成（视口正常前提）。"""
        self.establish()
        snapshot = self.snapshot(pending_reply_authorized=True, is_unreplied=False)
        job = self.core.observe(snapshot)
        self.assertIsNotNone(job)

    def test_pending_ticket_cannot_revive_confirmed_send_even_if_reminder_persists(self):
        self.establish()
        pending = self.snapshot(pending_reply_authorized=True)
        key = _message_key(pending)
        with self.core._ledger._connect() as connection:
            connection.execute("UPDATE reception_messages SET status='SENT', updated_at=0.0 WHERE message_key=?", (key,))
            connection.execute("INSERT OR IGNORE INTO reception_reminder_recheck_v1 VALUES (?, 0, 0.0)", (key,))
        self.assertIsNone(self.core.observe(pending))
        self.assertEqual(self.core.status_for(pending), "SENT")
        with self.core._ledger._connect() as connection:
            row = connection.execute("SELECT attempts FROM reception_reminder_recheck_v1 WHERE message_key=?", (key,)).fetchone()
        self.assertEqual(row[0], 0)

    def test_sent_message_without_reminder_budget_stays_closed(self):
        """无回访预算行的 SENT（历史版本/非结算路径写入）保持永久封闭。"""
        self.establish()
        pending = self.snapshot(pending_reply_authorized=True)
        with self.core._ledger._connect() as connection:
            connection.execute("UPDATE reception_messages SET status='SENT', updated_at=0.0 WHERE message_key=?", (_message_key(pending),))
        self.assertIsNone(self.core.observe(pending))
        self.assertEqual(self.core.status_for(pending), "SENT")

    def test_reminder_recheck_budget_is_bounded(self):
        """预算耗尽（attempts>=上限）后 SENT 不再复活——防平台异常刷屏。"""
        self.establish()
        pending = self.snapshot(pending_reply_authorized=True)
        key = _message_key(pending)
        with self.core._ledger._connect() as connection:
            connection.execute("UPDATE reception_messages SET status='SENT', updated_at=0.0 WHERE message_key=?", (key,))
            connection.execute("INSERT INTO reception_reminder_recheck_v1 VALUES (?, 3, 0.0)", (key,))
        self.assertIsNone(self.core.observe(pending))
        with self.core._ledger._connect() as connection:
            row = connection.execute("SELECT attempts FROM reception_reminder_recheck_v1 WHERE message_key=?", (key,)).fetchone()
        self.assertEqual(row[0], 3)

    def test_completed_send_registers_reminder_budget(self):
        """真实结算路径：complete_owned_store(..., \"SENT\") 登记回访预算
        （attempts=0），供提醒驱动闭环的下一轮复活判定。"""
        self.establish()
        key = _message_key(self.snapshot(pending_reply_authorized=True))
        with self.core._ledger._connect() as connection:
            connection.execute("UPDATE reception_messages SET status='SENT_UNVERIFIED', updated_at=0.0 WHERE message_key=?", (key,))
            connection.execute("INSERT INTO reception_store_unverified_v1 VALUES (?, ?, 'owner-a', 'res-a')",
                               (_store_key("douyin", "shop-a"), key))
            connection.execute("INSERT INTO reception_message_owners_v1 VALUES (?, 'owner-a')", (key,))
        self.assertTrue(self.core._ledger.complete_owned_store(key, "owner-a", "res-a", "douyin", "shop-a", "SENT"))
        with self.core._ledger._connect() as connection:
            row = connection.execute("SELECT attempts FROM reception_reminder_recheck_v1 WHERE message_key=?", (key,)).fetchone()
        self.assertIsNotNone(row)
        self.assertEqual(row[0], 0)

    def test_two_independent_ledger_instances_cannot_both_promote_same_baseline(self):
        first, second = _Ledger(self.path), _Ledger(self.path)
        key = _message_key(self.snapshot())
        first.baseline([key])
        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda ledger: ledger.claim_pending(key), (first, second)))
        self.assertEqual(sorted(results), [False, True])
        self.assertEqual(first.status(key), "GENERATING")

    def test_canonical_dedupe_survives_new_session_or_operator(self):
        self.establish()
        pending = self.snapshot(pending_reply_authorized=True)
        self.assertIsNotNone(self.core.observe(pending))
        changed = replace(pending, session_id="session-reopened", operator_id="other-operator")
        self.assertEqual(_message_key(changed), _message_key(pending))
        self.assertFalse(_Ledger(self.path).claim_pending(_message_key(changed)))

    async def test_pending_proof_cannot_disappear_between_generation_and_final_reservation(self):
        self.establish()
        pending = self.snapshot(pending_reply_authorized=True)
        job = self.core.observe(pending)
        prepared = await self.core.prepare(job)
        self.core.observe(replace(pending, pending_reply_authorized=False), allow_new_job=False)
        result = self.core.reserve_send(prepared, replace(pending, pending_reply_authorized=False))
        self.assertEqual(result.status, "CANCELLED")
        self.assertEqual(self.core.status_for(pending), "CANCELLED")


if __name__ == "__main__":
    unittest.main()
