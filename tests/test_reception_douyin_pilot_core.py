"""Process-local pilot admission; synthetic scheduler and temporary ledger only."""
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from core.reception_auto_reply import ReceptionAutoReply, ReceptionSnapshot, SendReservation, _message_key
from core.reception_store_dispatch import SDK_DELIVERY_CONTRACT
import tests.test_reception_store_dispatch as dispatch_fixtures


class Authority:
    def __init__(self, fixture, ticket):
        self.fixture, self.ticket, self.valid = fixture, ticket, True
        self.sid = ticket.request.event.scope.session_id
        self.controller = None

    def binding_valid(self, sid, shop, operator):
        scope = self.ticket.request.event.scope
        return self.valid and (sid, shop, operator) == (scope.session_id, scope.shop_id, scope.operator_id)

    def capture(self, snapshot):
        return self.ticket if self.valid else None

    def validate(self, snapshot, ticket):
        return self.valid and ticket is self.ticket and self.fixture.flow.owns_ticket(ticket)


class DouyinPilotCoreTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # These protocol fixtures stand in for the exact production classes;
        # scheduler remains the real implementation and must own each ticket.
        class Controller:
            pass
        self.Controller = Controller
        self.patches = [patch("ui.reception_store_production._DouyinPilotAuthority", Authority),
                        patch("ui.reception_store_production.StoreProductionNativeAutoReplyController", Controller)]
        for item in self.patches:
            item.start()
            self.addCleanup(item.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "pilot.sqlite"
        self.fx = dispatch_fixtures.ReceptionStoreDispatchTests()
        self.fx.setUp()
        self.scope = self.fx.scope
        self.fx.flow.arm(self.scope, 1)
        self.fx.flow.install_baseline(self.fx.cut(delivery_contract=SDK_DELIVERY_CONTRACT))
        event = self.fx.sdk_event()
        self.fx.flow.observe(event)
        request = self.fx.flow.next_target(self.scope, 1)
        self.ticket = self.fx.flow.focus_complete(request, self.fx.proof(request))
        self.fx.flow.handoff(self.ticket, self.fx.adapter)
        self.authority = Authority(self.fx, self.ticket)
        self.snapshot = ReceptionSnapshot(platform="douyin", session_id=self.scope.session_id,
            shop_id=self.scope.shop_id, operator_id=self.scope.operator_id,
            customer_uid=event.message.buyer_id, conversation_id=event.message.conversation_id,
            message_id=event.message.message_id, source_text="synthetic", page_epoch=self.scope.document_epoch,
            observed_at=self.fx.now, identity_verified=True, direction="incoming", is_latest=True,
            is_unreplied=True, page_ready=True, observation_complete=True, route_mode="target",
            target_proof=True, baseline_message_ids=("history",))
        self.flow = ReceptionAutoReply(ledger_path=self.path, clock=lambda: self.fx.now,
            reply_engine=AsyncMock(return_value={"text": "synthetic reply", "may_auto_send": True, "reason": "ready"}))
        self.flow._douyin_pilot_only = True
        self.controller = Controller()
        self.controller.core, self.controller.scheduler = self.flow, self.fx.flow
        self.controller.host = SimpleNamespace(store_runtime=SimpleNamespace(controller=self.controller, scheduler=self.fx.flow))
        self.authority.controller = self.controller

    def add_legacy(self, key="a" * 64):
        # updated_at 必须是"新鲜"墙钟值：d88b06f 起构造/读取路径会结算超过
        # TTL 的 SENT_UNVERIFIED（哨兵 1 会被当远古行清掉，守卫随之消失），
        # 而这些用例的语义是"上一进程刚死留下的守卫"。
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED', ?)",
                       (key, time.time()))

    def enable(self, approved=None):
        approved = frozenset({'a' * 64}) if approved is None else approved
        permit = self.flow.enable_bounded_douyin_pilot(self.scope.session_id, self.scope.shop_id,
                                                       self.scope.operator_id, self.authority, approved)
        self.flow.set_enabled(self.scope.session_id, True)
        return permit

    def observe(self, snapshot=None):
        s = snapshot or self.snapshot
        self.flow.observe(replace(s, message_id="", source_text=""), allow_new_job=False)
        return self.flow.observe(s)

    async def test_pilot_is_default_off_and_waives_only_valid_ownerless_legacy(self):
        self.add_legacy()
        self.assertFalse(self.flow.pilot_active(self.scope.session_id))
        self.assertTrue(self.flow.store_guarded("douyin", self.scope.shop_id))
        self.enable()
        self.assertFalse(self.flow.pilot_guarded(self.scope.session_id, "douyin", self.scope.shop_id, self.scope.operator_id))
        job = self.observe()
        self.assertIsNotNone(job)
        prepared = await self.flow.prepare(job)
        self.assertIsInstance(self.flow.reserve_send(prepared, self.snapshot), SendReservation)
        self.assertEqual(self.flow._ledger.status("a" * 64), "SENT_UNVERIFIED")
        self.assertTrue(self.flow.store_guarded("douyin", self.scope.shop_id))

    async def test_exact_old_message_never_reclaimed(self):
        self.add_legacy(_message_key(self.snapshot))
        self.enable(frozenset({_message_key(self.snapshot)}))
        self.assertIsNone(self.observe())
        self.assertEqual(self.flow.status_for(self.snapshot), "SENT_UNVERIFIED")

    def test_any_existing_message_state_is_never_reclaimed_in_trial(self):
        for status in ("BASELINE", "DRAFT_REVIEW", "ERROR", "SKIPPED", "CANCELLED", "SENT"):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as folder:
                flow = ReceptionAutoReply(ledger_path=Path(folder) / "case.sqlite", clock=lambda: self.fx.now,
                    reply_engine=AsyncMock(return_value={"text": "reply", "may_auto_send": True, "reason": "ready"}))
                with closing(sqlite3.connect(flow._ledger.path)) as db, db:
                    db.execute("INSERT INTO reception_messages VALUES (?,?,1)", (_message_key(self.snapshot), status))
                    db.execute("INSERT INTO reception_messages VALUES (?, 'SENT_UNVERIFIED',1)", ("b" * 64,))
                self.controller.core = flow
                flow._douyin_pilot_only = True
                flow.enable_bounded_douyin_pilot(self.scope.session_id, self.scope.shop_id, self.scope.operator_id, self.authority, frozenset({'b' * 64}))
                flow.set_enabled(self.scope.session_id, True)
                flow.observe(replace(self.snapshot, message_id="", source_text=""), allow_new_job=False)
                self.assertIsNone(flow.observe(self.snapshot))
                self.assertEqual(flow.status_for(self.snapshot), status)

    async def test_authority_revocation_before_reservation_prevents_send(self):
        self.add_legacy()
        self.enable()
        job = self.observe()
        prepared = await self.flow.prepare(job)
        self.authority.valid = False
        self.assertFalse(self.flow.pilot_binding_valid(self.scope.session_id, "douyin", self.scope.shop_id, self.scope.operator_id))
        self.assertTrue(self.flow.pilot_guarded(self.scope.session_id, "douyin", self.scope.shop_id, self.scope.operator_id))
        result = self.flow.reserve_send(prepared, self.snapshot)
        self.assertEqual(result.reason, "pilot_ticket_unverified")
        self.assertFalse(self.flow._reservations)

    async def test_reentrant_revoke_during_ticket_validation_never_reserves(self):
        self.add_legacy()
        self.enable()
        job = self.observe()
        prepared = await self.flow.prepare(job)
        def revoke(*_):
            self.flow.disable_douyin_pilot(self.scope.session_id)
            return True
        self.authority.validate = revoke
        result = self.flow.reserve_send(prepared, self.snapshot)
        self.assertEqual(result.reason, "pilot_ticket_unverified")
        self.assertFalse(self.flow._reservations)

    def test_reentrant_revoke_during_binding_does_not_authorize_overlay(self):
        self.add_legacy()
        self.enable()
        def revoke(*_):
            self.flow.disable_douyin_pilot(self.scope.session_id)
            return True
        self.authority.binding_valid = revoke
        self.assertFalse(self.flow.pilot_binding_valid(self.scope.session_id, "douyin", self.scope.shop_id, self.scope.operator_id))
        self.assertTrue(self.flow.pilot_guarded(self.scope.session_id, "douyin", self.scope.shop_id, self.scope.operator_id))

    def test_invalid_binding_pending_and_wrong_platform_cannot_enter(self):
        self.add_legacy()
        self.enable()
        self.assertTrue(self.flow.pilot_guarded(self.scope.session_id, "pinduoduo", self.scope.shop_id, self.scope.operator_id))
        self.assertTrue(self.flow.pilot_guarded(self.scope.session_id, "douyin", self.scope.shop_id, "other"))
        self.assertIsNone(self.observe(replace(self.snapshot, pending_reply_authorized=True)))

    def test_damaged_owner_or_guard_blocks_trial_and_other_stores(self):
        self.add_legacy()
        self.enable()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("INSERT INTO reception_message_owners_v1 VALUES (?, ?)", ("a" * 64, "bad"))
        self.assertTrue(self.flow.pilot_guarded(self.scope.session_id, "douyin", self.scope.shop_id, self.scope.operator_id))

    def test_malformed_legacy_hash_and_orphan_guard_block_trial(self):
        for row in ("invalid_hash", "orphan_guard"):
            with self.subTest(row=row), tempfile.TemporaryDirectory() as folder:
                flow = ReceptionAutoReply(ledger_path=Path(folder) / "case.sqlite", clock=lambda: self.fx.now,
                    reply_engine=AsyncMock(return_value={"text": "reply", "may_auto_send": True, "reason": "ready"}))
                with closing(sqlite3.connect(flow._ledger.path)) as db, db:
                    if row == "invalid_hash":
                        db.execute("INSERT INTO reception_messages VALUES ('not-a-key','SENT_UNVERIFIED',1)")
                    else:
                        db.execute("INSERT INTO reception_store_unverified_v1 VALUES (?,?,?,?)",
                                   ("a" * 64, "b" * 64, "c" * 32, "d" * 32))
                self.controller.core = flow
                with self.assertRaises(sqlite3.IntegrityError):
                    flow.enable_douyin_pilot(self.scope.session_id, self.scope.shop_id, self.scope.operator_id, self.authority)
                self.assertFalse(flow.pilot_active(self.scope.session_id))

    async def test_new_orphan_after_opt_in_blocks_guard_and_reservation(self):
        self.add_legacy()
        self.enable()
        job = self.observe()
        prepared = await self.flow.prepare(job)
        self.add_legacy("b" * 64)
        self.assertTrue(self.flow.pilot_guarded(self.scope.session_id, "douyin", self.scope.shop_id, self.scope.operator_id))
        self.assertNotIsInstance(self.flow.reserve_send(prepared, self.snapshot), SendReservation)
        self.assertFalse(self.flow._reservations)

    async def test_owned_new_unknown_blocks_same_store_and_ticket_loss_blocks_reservation(self):
        self.add_legacy()
        self.enable()
        job = self.observe()
        prepared = await self.flow.prepare(job)
        self.fx.flow.pause(self.scope, "EXPLICIT_PAUSE")
        result = self.flow.reserve_send(prepared, self.snapshot)
        self.assertEqual(result.reason, "pilot_ticket_unverified")
        self.assertFalse(self.flow._reservations)

    def test_forged_authority_and_mismatched_runtime_are_rejected(self):
        fake = SimpleNamespace(binding_valid=lambda *_: True, capture=lambda *_: self.ticket, validate=lambda *_: True)
        with self.assertRaises(ValueError):
            self.flow.enable_douyin_pilot(self.scope.session_id, self.scope.shop_id, self.scope.operator_id, fake)
        self.controller.host.store_runtime.scheduler = object()
        with self.assertRaises(ValueError):
            self.flow.enable_douyin_pilot(self.scope.session_id, self.scope.shop_id, self.scope.operator_id, self.authority)

    def test_ticket_copy_is_not_owned_even_if_authority_claims_validity(self):
        self.add_legacy()
        self.enable()
        # The data values match, but the scheduler owns the original object.
        self.authority.ticket = replace(self.ticket)
        self.authority.validate = lambda *_: True
        self.assertIsNone(self.observe())
        self.assertIsNone(self.flow.status_for(self.snapshot))

    def test_pilot_is_revoked_on_pause_and_new_core_starts_disabled(self):
        self.add_legacy()
        self.enable()
        self.flow.set_enabled(self.scope.session_id, False)
        self.assertFalse(self.flow.pilot_active(self.scope.session_id))
        other = ReceptionAutoReply(ledger_path=self.path, clock=lambda: self.fx.now,
            reply_engine=AsyncMock(return_value={"text": "x", "may_auto_send": True, "reason": "ready"}))
        self.assertFalse(other.pilot_active(self.scope.session_id))
        self.assertTrue(other.store_guarded("douyin", self.scope.shop_id))

    def test_disabling_pilot_also_pauses_core_without_ordinary_fallthrough(self):
        self.add_legacy()
        self.enable()
        self.assertTrue(self.flow.disable_douyin_pilot(self.scope.session_id))
        self.assertFalse(self.flow.pilot_active(self.scope.session_id))
        self.assertIsNone(self.observe())
        self.assertEqual(self.flow.last_outcomes[self.scope.session_id].reason, "paused")



def setUpModule():
    # 合成状态机套件与真实凭据/网络/真实 config 解耦：会员配额与营业时间门禁
    # 一律放行（先例：test_native_auto_reply 2026-11-09，网络故障下 fail-closed
    # 门禁把 prepare 全部 CANCELLED 成 quota_exhausted，与被测行为无关）。
    from unittest.mock import patch
    from core.reception_auto_reply import ReceptionAutoReply

    def _allow(*_args, **_kwargs):
        return None

    for _gate in ("_quota_block_reason", "_business_hours_block_reason"):
        _p = patch.object(ReceptionAutoReply, _gate, staticmethod(_allow))
        _p.start()
        unittest.addModuleCleanup(_p.stop)
