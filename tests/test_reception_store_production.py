"""Real production controller/core with temporary registry and fake Qt pages.

No WebEngine profile, real model/JVE, account, platform request or send is used.
"""
import asyncio
from dataclasses import replace
import sqlite3
from types import SimpleNamespace
import threading
import unittest
from unittest.mock import patch

from core.reception_ingress import OwnedIngressScope
from core.reception_store_dispatch import (StoreCohort, StoreDispatchScheduler,
    StoreFocusProof, StoreInboundEvent, StoreMessageRef, StorePendingCandidate,
    CDP_DUAL_DELIVERY_CONTRACT)
from tests import test_reception_production as production_fixtures
from ui.reception_store_production import StoreProductionNativeAutoReplyController


class ReceptionStoreProductionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        production_fixtures.ReceptionProductionTests.setUpClass()

    def setUp(self):
        self.fixture = production_fixtures.ReceptionProductionTests("test_verified_douyin_profile_is_independent_copy_without_mutating_readonly_default")
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        old = self.fixture.controller
        old.dispose()
        self.scheduler = StoreDispatchScheduler(clock=lambda: self.fixture.now, max_event_age=120)
        record, browser, host = self.fixture.registry.get(self.fixture.sid), self.fixture.browser, self.fixture.host
        browser._disposed = False
        browser.profile = SimpleNamespace(persistentStoragePath=lambda: record["profile_dir"])
        browser.view.owned_page = SimpleNamespace(profile=lambda: browser.profile)
        browser.current_route_kind = "chat_url"
        browser.view.url = lambda: SimpleNamespace(toString=lambda: self.scope.page_url)
        host.account_states = {self.fixture.sid: "verified"}
        host._identity_epochs = {self.fixture.sid: 1}
        self.scope = OwnedIngressScope(session_id=self.fixture.sid, shop_id=record["shop_id"],
            operator_id=record["user_id"], document_epoch="owned-document", connection_epoch="owned-connection",
            page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace", session_exists=True,
            identity_verified=True, owned_page=True)
        self.current_scope, self.generation = self.scope, 1
        self.controller = StoreProductionNativeAutoReplyController(host, scheduler=self.scheduler,
            scope_provider=lambda sid: (self.current_scope, self.generation), core=self.fixture.core,
            transport=self.fixture.transport, clock=lambda: self.fixture.now, autostart=False)
        self.controller._scope_permits = lambda reservation: True  # synthetic policy only
        self.fixture.controller = self.controller
        self.controller.set_enabled(self.fixture.sid, True)
        self.scope = replace(self.scope, document_epoch=f"{self.controller._epochs[self.fixture.sid]}:synthetic-document")
        self.current_scope = self.scope
        self.scheduler.arm(self.scope, 1)
        cohort = StoreCohort(self.scope, 1, self.fixture.now,
            tuple(self.ref("history-"+target, target) for target in ("A", "B")),
            source="verified_store_cohort", complete=True, message_identity_verified=True,
            association_verified=True, generation_verified=True)
        self.assertEqual(self.scheduler.install_baseline(cohort).status, "READY")

    @staticmethod
    def ref(name, target="A"):
        return StoreMessageRef("buyer-"+target, "conversation-"+target, name)

    def raw(self, name="new-a", target="A", *, outgoing=None):
        raw = self.fixture.raw(name, outgoing=outgoing)
        raw["identity"].update(customer_id="buyer-"+target, conversation_id="conversation-"+target)
        for message in raw["messages"]:
            message["conversation_id"] = "conversation-"+target
        raw["latest_inbound"]["conversation_id"] = "conversation-"+target
        return raw

    def enqueue(self, name="new-a", target="A", **changes):
        event = StoreInboundEvent(self.scope, 1, self.ref(name, target), self.fixture.now,
            source="verified_realtime_event", realtime_verified=True, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True,
            direction="buyer", history=False, automated_source=False, suppressed=False)
        event=replace(event,**changes)
        self.assertEqual(self.scheduler.observe(event).status, "QUEUED")
        return event

    def cut_ready(self):
        self.controller.set_enabled(self.fixture.sid,False)
        self.controller.set_enabled(self.fixture.sid,True)
        self.assertEqual(self.scheduler.arm(self.scope,1).status,"BASELINE_PENDING")
        cut=StoreCohort(self.scope,1,self.fixture.now,source="verified_nonreplaying_registration_cut",
            generation_verified=True,baseline_kind="nonreplaying_registration_cut",registration_sequence=10)
        self.assertEqual(self.scheduler.install_baseline(cut).status,"READY")

    def cut_raw(self, name="new-a", target="A", *, outgoing=None):
        raw=self.raw(name,target,outgoing=outgoing)
        ids=["hidden-old-"+target]+[message["message_id"] for message in raw["messages"]]
        raw["baseline"].update(model_message_ids=ids,model_count=len(ids),tail_server_id=ids[-1])
        return raw

    def submit_cut(self,name="new-a",target="A",sequence=11):
        self.enqueue(name,target,registration_sequence=sequence)
        request=self.scheduler.next_target(self.scope,1)
        proof=StoreFocusProof(self.scope,1,request.event.message,self.fixture.now,
            account_verified=True,association_verified=True,page_ready=True,observation_complete=True,
            composer_empty=True,attachments_present=False,at_latest=True,is_unreplied=True,manual=False)
        ticket=self.scheduler.focus_complete(request,proof)
        self.assertEqual(self.scheduler.handoff(ticket,self.controller).status,"DELEGATED")
        return ticket

    def test_cut_seeds_only_original_same_target_old_model_ids_and_keeps_event_new(self):
        self.cut_ready();ticket=self.submit_cut()
        raw=self.cut_raw()
        data,snapshot=self.controller._snapshot(self.fixture.sid,raw)
        current_ids=raw["baseline"]["model_message_ids"]
        self.assertEqual(snapshot.baseline_message_ids,tuple(value for value in current_ids if value!="new-a"))
        self.assertEqual(snapshot.source_text,raw["latest_inbound"]["text"])
        for old in snapshot.baseline_message_ids:
            self.assertEqual(self.fixture.core.status_for(replace(snapshot,message_id=old)),"BASELINE")
        self.assertIsNone(self.fixture.core.status_for(snapshot))
        self.fixture.transport.respond(self.fixture.sid,raw)
        self.wait_prepared()
        self.assertEqual(self.fixture.engine.await_count,1)
        self.assertEqual(ticket.baseline_message_ids,())
        self.assertEqual(self.fixture.transport.sends,[])
        for name,target,sequence in (("new-a","A",11),("new-b","B",12)):
            if target=="B":
                self.submit_cut(name,target,sequence)
                self.fixture.transport.respond(self.fixture.sid,self.cut_raw(name,target))
                self.wait_prepared()
            self.fixture.transport.respond(self.fixture.sid,self.cut_raw(name,target))
            self.fixture.transport.respond(self.fixture.sid,{"status":"SENT_UNVERIFIED","submitted":True},"send")
            self.controller.tick()
            self.fixture.transport.respond(self.fixture.sid,self.cut_raw(name,target,outgoing="synthetic safe candidate"))
            self.wait_idle()
            self.assertFalse(self.scheduler.metadata(self.scope)["in_flight"])
        self.assertEqual(self.fixture.engine.await_count,2)
        self.assertEqual(len(self.fixture.transport.sends),2)  # synthetic transport only

    def test_cut_missing_duplicate_or_unbacked_event_model_ids_cannot_seed_or_generate(self):
        self.cut_ready();self.submit_cut()
        variants=[]
        missing=self.raw();variants.append(missing)
        duplicate=self.cut_raw();duplicate["baseline"]["model_message_ids"].insert(0,"new-a")
        duplicate["baseline"]["model_count"]+=1;variants.append(duplicate)
        unbacked=self.cut_raw();unbacked["baseline"]["model_message_ids"].remove("new-a")
        unbacked["baseline"].update(model_count=len(unbacked["baseline"]["model_message_ids"]),tail_server_id="hidden-old-A")
        variants.append(unbacked)
        for raw in variants:
            with self.subTest(ids=raw["baseline"].get("model_message_ids")):
                with self.assertRaises(ValueError):self.controller._snapshot(self.fixture.sid,raw)
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.controller._store_baselines,set())
        self.assertEqual(self.fixture.transport.sends,[])

    def test_generated_pdd_baseline_contract_reaches_shared_cut_generation(self):
        from tests import test_reception_pinduoduo_send_closure as pdd_fixtures
        from core.reception_dom import build_snapshot_script
        self.cut_ready()
        self.submit_cut(name="m1")
        generated=pdd_fixtures.PddReaderHarnessTests().run_harness(
            build_snapshot_script("pinduoduo"),[{"msg_id":"old-pdd-id","from":{"uid":"conv"}}])["result"]
        raw=self.raw(name="m1")
        for key in ("model_message_ids","model_count","tail_server_id"):
            self.assertIn(key,generated["baseline"])
            raw["baseline"][key]=generated["baseline"][key]
        self.fixture.transport.respond(self.fixture.sid,raw)
        self.wait_prepared()
        self.assertEqual(self.fixture.engine.await_count,1)
        self.assertEqual(self.fixture.transport.sends,[])  # final recheck still required

    def test_cut_later_same_buyer_event_cancels_old_job_without_rebaselining_or_pausing_other_target(self):
        self.cut_ready();self.submit_cut()
        self.fixture.transport.respond(self.fixture.sid,self.cut_raw())
        self.wait_prepared()
        self.enqueue("next-a",registration_sequence=12)
        self.enqueue("new-b","B",registration_sequence=13)
        self.fixture.transport.respond(self.fixture.sid,self.cut_raw("next-a"))
        self.wait_idle()
        self.assertEqual(self.scheduler.metadata(self.scope)["status"],"READY")
        self.assertEqual(self.fixture.transport.sends,[])
        # The host worker can leave its set before the controller's queued
        # finished signal drains. Wait for the advertised admission boundary.
        self.fixture.spin(lambda: self.controller.can_accept_target(self.fixture.sid))
        self.assertTrue(self.controller.can_accept_target(self.fixture.sid))

    def test_followup_after_ready_before_finished_releases_only_old_ticket(self):
        # Deterministically hold the queued finished callback after ready has
        # installed the prepared reply and its before-send read.
        self.cut_ready()
        sid = self.fixture.sid
        finished = []
        original_finished = self.controller._worker_finished
        with patch.object(self.controller, "_worker_finished", side_effect=lambda *args: finished.append(args)):
            old_ticket = self.submit_cut()
            self.fixture.transport.respond(sid, self.cut_raw())
            self.wait_prepared()
            self.fixture.spin(lambda: bool(finished))
            self.enqueue("next-a", registration_sequence=12)
            self.enqueue("new-b", "B", registration_sequence=13)
            self.fixture.transport.respond(sid, self.cut_raw("next-a"))
            self.assertIn(sid, self.controller._store_draining)
            self.assertIs(self.controller._store_tickets[sid], old_ticket)
            self.assertEqual(self.fixture.transport.sends, [])
            # A stale worker must not retire the current worker's ticket.
            with patch("ui.reception_production.ProductionNativeAutoReplyController._worker_finished"):
                StoreProductionNativeAutoReplyController._worker_finished(self.controller, sid, object())
            self.assertIs(self.controller._store_tickets[sid], old_ticket)
            self.assertIn(sid, self.controller._store_draining)
            # A committed/unknown dispatch must not be reclassified as unsent.
            with patch("ui.reception_production.ProductionNativeAutoReplyController._worker_finished"), \
                 patch.object(self.controller, "has_unverified_dispatch", return_value=True):
                StoreProductionNativeAutoReplyController._worker_finished(self.controller, *finished[0])
            self.assertIs(self.controller._store_tickets[sid], old_ticket)
            self.assertIn(sid, self.controller._store_draining)
        original_finished(*finished[0])
        self.assertNotIn(sid, self.controller._store_draining)
        self.assertTrue(self.controller.can_accept_target(sid))
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "READY")
        self.assertEqual(self.fixture.transport.sends, [])

    def pending_ready(self):
        self.controller.set_enabled(self.fixture.sid, False)
        self.controller.set_enabled(self.fixture.sid, True)
        self.assertEqual(self.scheduler.arm(self.scope, 1).status, "BASELINE_PENDING")
        cut = StoreCohort(self.scope, 1, self.fixture.now, source="verified_nonreplaying_registration_cut",
            generation_verified=True, baseline_kind="nonreplaying_registration_cut",
            registration_sequence=10, delivery_contract=CDP_DUAL_DELIVERY_CONTRACT)
        self.assertEqual(self.scheduler.install_baseline(cut).status, "READY")

    def pending_ticket(self, name="new-a", target="A"):
        candidate = StorePendingCandidate(self.scope, 1, self.ref(name, target), self.fixture.now,
            account_verified=True, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, latest_incoming_verified=True,
            pending_reply_verified=True, observation_complete=True)
        self.assertEqual(self.scheduler.observe_pending(candidate).status, "QUEUED")
        request = self.scheduler.next_target(self.scope, 1)
        proof = StoreFocusProof(self.scope, 1, request.event.message, self.fixture.now,
            account_verified=True, association_verified=True, page_ready=True, observation_complete=True,
            composer_empty=True, attachments_present=False, at_latest=True, is_unreplied=False, manual=False)
        ticket = self.scheduler.focus_complete(request, proof)
        self.assertIsNotNone(ticket)
        self.assertEqual(self.scheduler.handoff(ticket, self.controller).status, "DELEGATED")
        return ticket

    def test_official_send_is_reserved_before_transport_and_replay_never_resends(self):
        from core.reception_reply_obligation import ReplyObligationLedger
        self.scheduler._obligation_ledger = ledger = ReplyObligationLedger(
            self.fixture.core._ledger.path.with_name("test-obligations.sqlite3"))
        self.pending_ready()
        ticket = self.pending_ticket()
        sid = self.fixture.sid
        self.fixture.transport.respond(sid, self.cut_raw())
        self.wait_prepared()
        self.assertEqual(ledger.counts(), {"open": 1})
        self.fixture.transport.respond(sid, self.cut_raw())
        self.assertEqual(ledger.counts(), {"in_flight": 1})
        self.assertEqual(len(self.fixture.transport.sends), 1)
        self.fixture.transport.respond(sid, {"status":"SENT_UNVERIFIED", "submitted":True}, "send")
        self.controller.tick()
        self.fixture.transport.respond(sid, self.cut_raw(outgoing="synthetic safe candidate"))
        self.wait_idle()
        self.assertEqual(ledger.counts(), {"completed": 1})
        self.assertEqual(len(self.fixture.transport.sends), 1)
        self.assertEqual(self.scheduler._obligation_gate(ticket.request.event), "OBLIGATION_CLOSED")

    def test_pre_existing_platform_tail_does_not_cancel_pending_generation(self):
        """官方预警权威收尾（真机 baseline_len=0 铁证）：registration-cut 店铺
        的调度器基线为空，ticket.baseline_message_ids=()；聚焦读取时已存在的
        平台自动回复尾（welcome/机器人代答，由 StoreFocus 控制器在 _read_done
        经 note_focus_tail 记录）不得被 followup 误判为「生成期新出现的商家
        消息」而取消轮次；聚焦后新出现的商家消息仍按 followup 取消（drain
        契约保留）。"""
        self.pending_ready()
        self.pending_ticket()
        self.controller.note_focus_tail(self.fixture.sid, "robot-welcome")
        raw = self.cut_raw()
        tail = dict(raw["messages"][0], message_id="robot-welcome", direction="outbound", text="您好，欢迎光临")
        raw["messages"].append(tail)
        ids = raw["baseline"]["model_message_ids"] + ["robot-welcome"]
        mids = [m["message_id"] for m in raw["messages"]]
        raw["baseline"].update(model_message_ids=ids, model_count=len(ids), tail_server_id="robot-welcome",
            message_ids=mids, latest_message_id="robot-welcome")
        raw["latest_message"] = tail
        self.fixture.transport.respond(self.fixture.sid, raw)
        self.wait_prepared()
        self.assertNotIn(self.fixture.sid, self.controller._store_followups)
        self.assertEqual(self.fixture.transport.sends, [])
        # 生成期新出现的商家消息（不在任何基线内）仍取消并防重复发送。
        raw2 = self.cut_raw()
        tail2 = dict(raw2["messages"][0], message_id="human-agent-new", direction="outbound", text="人工已回复")
        raw2["messages"].append(tail2)
        ids2 = raw2["baseline"]["model_message_ids"] + ["human-agent-new"]
        mids2 = [m["message_id"] for m in raw2["messages"]]
        raw2["baseline"].update(model_message_ids=ids2, model_count=len(ids2), tail_server_id="human-agent-new",
            message_ids=mids2, latest_message_id="human-agent-new")
        raw2["latest_message"] = tail2
        self.fixture.transport.respond(self.fixture.sid, raw2)
        # followup 标记为瞬态（worker 存活→drain→完成后随 retire 清除），
        # 稳定契约 = 票据退役 + 零发送（不重复打扰买家）。
        self.fixture.spin(lambda: self.fixture.sid not in self.controller._store_tickets)
        self.assertEqual(self.fixture.transport.sends, [])

    def test_followup_then_stop_before_finished_does_not_rearm_or_send(self):
        self.cut_ready()
        sid, finished = self.fixture.sid, []
        original_finished = self.controller._worker_finished
        with patch.object(self.controller, "_worker_finished", side_effect=lambda *args: finished.append(args)):
            self.submit_cut()
            self.fixture.transport.respond(sid, self.cut_raw())
            self.wait_prepared()
            self.fixture.spin(lambda: bool(finished))
            self.enqueue("next-a", registration_sequence=12)
            self.fixture.transport.respond(sid, self.cut_raw("next-a"))
            self.assertIn(sid, self.controller._store_draining)
            self.controller.set_enabled(sid, False)
            self.assertNotIn(sid, self.controller._store_tickets)
        original_finished(*finished[0])
        self.assertFalse(self.controller.is_enabled(sid))
        self.assertFalse(self.controller.can_accept_target(sid))
        self.assertNotIn(sid, self.controller._store_tickets)
        self.assertEqual(self.fixture.transport.sends, [])

    def test_old_finished_cannot_retire_new_ticket_in_followup_drain(self):
        self.cut_ready()
        sid, first_finished, second_finished = self.fixture.sid, [], []
        original_finished = self.controller._worker_finished
        with patch.object(self.controller, "_worker_finished", side_effect=lambda *args: first_finished.append(args)):
            self.submit_cut()
            self.fixture.transport.respond(sid, self.cut_raw())
            self.wait_prepared()
            self.fixture.spin(lambda: bool(first_finished))
            self.enqueue("next-a", registration_sequence=12)
            self.fixture.transport.respond(sid, self.cut_raw("next-a"))
        original_finished(*first_finished[0])
        self.assertTrue(self.controller.can_accept_target(sid))
        with patch.object(self.controller, "_worker_finished", side_effect=lambda *args: second_finished.append(args)):
            # The scheduler retains A's independently admitted follow-up.
            # Complete it with its own ticket and then hold its worker finish.
            request = self.scheduler.next_target(self.scope, 1)
            proof = StoreFocusProof(self.scope, 1, request.event.message, self.fixture.now,
                account_verified=True, association_verified=True, page_ready=True, observation_complete=True,
                composer_empty=True, attachments_present=False, at_latest=True, is_unreplied=True, manual=False)
            ticket = self.scheduler.focus_complete(request, proof)
            self.assertEqual(self.scheduler.handoff(ticket, self.controller).status, "DELEGATED")
            self.fixture.transport.respond(sid, self.cut_raw("next-a"))
            self.wait_prepared()
            self.fixture.spin(lambda: bool(second_finished))
            self.enqueue("third-a", registration_sequence=13)
            self.fixture.transport.respond(sid, self.cut_raw("third-a"))
            self.assertIn(sid, self.controller._store_draining)
            with patch("ui.reception_production.ProductionNativeAutoReplyController._worker_finished"):
                StoreProductionNativeAutoReplyController._worker_finished(self.controller, *first_finished[0])
            self.assertIs(self.controller._store_tickets[sid], ticket)
            self.assertIn(sid, self.controller._store_draining)
        original_finished(*second_finished[0])
        self.assertTrue(self.controller.can_accept_target(sid))
        self.assertEqual(self.fixture.transport.sends, [])

    def test_finished_with_real_controller_send_pending_preserves_ticket_until_receipt(self):
        self.cut_ready()
        sid, finished = self.fixture.sid, []
        original_finished = self.controller._worker_finished
        with patch.object(self.controller, "_worker_finished", side_effect=lambda *args: finished.append(args)):
            ticket = self.submit_cut()
            self.fixture.transport.respond(sid, self.cut_raw())
            self.wait_prepared()
            self.fixture.spin(lambda: bool(finished))
            self.fixture.transport.respond(sid, self.cut_raw())
            self.assertIn(sid, self.controller._sends)
            self.assertEqual(len(self.fixture.transport.sends), 1)  # fake transport only
            # Inject an inconsistent drain flag to exercise the defensive
            # branch while the real controller's dispatch is in progress.
            self.controller._store_draining.add(sid)
        original_finished(*finished[0])
        self.assertIs(self.controller._store_tickets[sid], ticket)
        self.assertIn(sid, self.controller._sends)
        self.assertFalse(self.controller.can_accept_target(sid))
        self.controller._store_draining.remove(sid)  # Undo the injected inconsistent state.
        self.fixture.transport.respond(sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.controller.tick()
        self.fixture.transport.respond(sid, self.cut_raw(outgoing="synthetic safe candidate"))
        self.assertNotIn(sid, self.controller._store_tickets)
        self.assertNotIn(sid, self.controller._sends)

    def focus_and_submit(self, name="new-a", target="A"):
        self.enqueue(name, target)
        self.assertTrue(self.controller.can_accept_target(self.fixture.sid))
        request = self.scheduler.next_target(self.scope, 1)
        proof = StoreFocusProof(self.scope, 1, request.event.message, self.fixture.now,
            account_verified=True, association_verified=True, page_ready=True, observation_complete=True,
            composer_empty=True, attachments_present=False, at_latest=True, is_unreplied=True, manual=False)
        ticket = self.scheduler.focus_complete(request, proof)
        self.assertEqual(self.scheduler.handoff(ticket, self.controller).status, "DELEGATED")
        self.fixture.transport.respond(self.fixture.sid, self.raw(name, target))
        return ticket

    def wait_prepared(self):
        sid = self.fixture.sid
        self.fixture.spin(lambda: sid in self.controller._prepared and sid in self.controller._pending)
        self.assertEqual(self.controller._pending[sid]["kind"], "before_send")

    def wait_idle(self):
        self.fixture.spin(lambda: not self.fixture.host.workers)

    def confirm(self, name="new-a", target="A"):
        sid = self.fixture.sid
        self.fixture.transport.respond(sid, self.raw(name, target))
        self.fixture.transport.respond(sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.assertTrue(self.scheduler.metadata(self.scope)["in_flight"])
        self.controller.tick()
        self.fixture.transport.respond(sid, self.raw(name, target, outgoing="synthetic safe candidate"))
        self.wait_idle()

    def test_default_off_no_selected_pump_and_forged_ticket_never_admitted(self):
        # Even explicitly armed this component does not fall back to the old
        # selected-conversation observer when it has no admitted store ticket.
        self.controller.tick()
        self.assertEqual(self.fixture.transport.calls, [])
        self.controller.set_enabled(self.fixture.sid, False)
        self.assertFalse(self.controller.is_enabled(self.fixture.sid))
        self.fixture.engine.assert_not_awaited()
        self.assertFalse(self.controller.submit_target(object()))

    def test_two_customers_use_same_real_core_jve_and_transport_serially(self):
        first = self.focus_and_submit()
        self.wait_prepared()
        self.fixture.engine.assert_awaited_once()
        self.assertEqual(len(self.fixture.transport.sends), 0)
        self.confirm()
        self.assertFalse(self.scheduler.metadata(self.scope)["in_flight"])
        self.assertTrue(self.controller.is_enabled(self.fixture.sid))
        second = self.focus_and_submit("new-b", "B")
        self.assertIsNot(first, second)
        self.wait_prepared()
        self.confirm("new-b", "B")
        self.assertEqual(self.fixture.engine.await_count, 2)
        self.assertEqual(len(self.fixture.transport.sends), 2)  # fake transport only
        self.assertFalse(self.scheduler.metadata(self.scope)["in_flight"])

    def test_jve_advice_does_not_veto_independently_eligible_candidate(self):
        # The reply engine, not this controller, interprets JVE advice. Its
        # may_auto_send flag still represents independent policy eligibility.
        self.fixture.engine.return_value = {"text": "synthetic safe candidate", "jev_available": True,
            "may_auto_send": True, "reason": "ready", "verdict_summary": "JVE advisory auto=0.20"}
        self.focus_and_submit()
        self.wait_prepared()
        self.confirm()
        self.assertEqual(len(self.fixture.transport.sends), 1)
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "READY")

    def test_customer_changed_before_fresh_callback_cancels_without_jve_or_send(self):
        self.enqueue()
        request = self.scheduler.next_target(self.scope, 1)
        ticket = self.scheduler.focus_complete(request, StoreFocusProof(self.scope, 1, request.event.message,
            self.fixture.now, account_verified=True, association_verified=True, page_ready=True,
            observation_complete=True, composer_empty=True, attachments_present=False, at_latest=True,
            is_unreplied=True, manual=False))
        self.scheduler.handoff(ticket, self.controller)
        self.fixture.transport.respond(self.fixture.sid, self.raw("other", "B"))
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "PAUSED")
        self.assertFalse(self.scheduler.metadata(self.scope)["in_flight"])
        self.assertFalse(self.controller.is_enabled(self.fixture.sid))
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.sends, [])

    def test_old_ticket_cannot_seed_from_first_frame_of_another_renderer_document(self):
        self.enqueue()
        request = self.scheduler.next_target(self.scope, 1)
        ticket = self.scheduler.focus_complete(request, StoreFocusProof(self.scope, 1, request.event.message,
            self.fixture.now, account_verified=True, association_verified=True, page_ready=True,
            observation_complete=True, composer_empty=True, attachments_present=False, at_latest=True,
            is_unreplied=True, manual=False))
        self.scheduler.handoff(ticket, self.controller)
        raw = self.raw()
        raw["baseline"]["document_epoch"] = "different-renderer-document"
        self.fixture.transport.respond(self.fixture.sid, raw)
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "PAUSED")
        self.assertEqual(self.controller._store_baselines, set())
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.sends, [])

    def test_foreign_saved_profile_or_browser_session_cannot_be_admitted_with_stale_account_state(self):
        # The account flag/provider intentionally remain verified. Saved profile
        # ownership must independently reject the incorrect held browser.
        self.fixture.browser.session = dict(self.fixture.browser.session, session_id="another-saved-session")
        with self.assertRaisesRegex(ValueError, "store_saved_profile_mismatch"):
            self.controller._owned_stamp(self.fixture.sid)
        self.fixture.browser.session = self.fixture.registry.get(self.fixture.sid)
        self.fixture.browser.profile.persistentStoragePath = lambda: str(self.fixture.folder / "foreign-profile")
        self.enqueue()
        request = self.scheduler.next_target(self.scope, 1)
        ticket = self.scheduler.focus_complete(request, StoreFocusProof(self.scope, 1, request.event.message,
            self.fixture.now, account_verified=True, association_verified=True, page_ready=True,
            observation_complete=True, composer_empty=True, attachments_present=False, at_latest=True,
            is_unreplied=True, manual=False))
        self.scheduler.handoff(ticket, self.controller)
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "PAUSED")
        self.assertFalse(self.scheduler.metadata(self.scope)["in_flight"])
        self.assertEqual(self.fixture.transport.calls, [])
        self.fixture.engine.assert_not_awaited()
        self.assertFalse(self.controller.is_enabled(self.fixture.sid))

    def test_ai_policy_change_clears_target_baseline_and_requires_explicit_store_rearm(self):
        self.focus_and_submit()
        self.wait_prepared()
        self.assertTrue(self.controller._store_baselines)
        self.fixture.registry.set_reply_policy(self.fixture.sid, ai_enabled=False)
        self.controller.set_ai_enabled(self.fixture.sid, False)
        self.wait_idle()
        self.assertEqual(self.controller._store_baselines, set())
        self.assertFalse(self.controller.is_enabled(self.fixture.sid))
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "PAUSED")
        self.assertFalse(self.scheduler.metadata(self.scope)["in_flight"])
        self.assertEqual(self.fixture.transport.sends, [])
        self.fixture.registry.set_reply_policy(self.fixture.sid, ai_enabled=True)
        self.controller.set_ai_enabled(self.fixture.sid, True)
        self.assertFalse(self.controller.is_enabled(self.fixture.sid))
        self.controller.set_enabled(self.fixture.sid, True)
        self.scheduler.arm(self.scope, 1)
        cohort = StoreCohort(self.scope, 1, self.fixture.now, (self.ref("history-A"), self.ref("new-a")),
            source="verified_store_cohort", complete=True, message_identity_verified=True,
            association_verified=True, generation_verified=True)
        self.scheduler.install_baseline(cohort)
        # The cancelled old before_send callback must not consume this ticket.
        self.fixture.transport.pending.clear()
        self.focus_and_submit("new-a2")
        self.wait_prepared()
        self.confirm("new-a2")
        self.assertEqual(len(self.fixture.transport.sends), 1)

    def test_submitted_unknown_waits_for_confirmation_then_pauses_store_without_next_customer(self):
        self.focus_and_submit()
        self.wait_prepared()
        self.fixture.transport.respond(self.fixture.sid, self.raw())
        self.fixture.transport.respond(self.fixture.sid,
            {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.assertTrue(self.controller.is_enabled(self.fixture.sid))
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "READY")
        self.fixture.now += self.controller.confirmation_timeout + 1
        self.controller.tick()
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "PAUSED")
        self.assertTrue(self.scheduler.metadata(self.scope)["in_flight"])
        self.assertFalse(self.controller.is_enabled(self.fixture.sid))
        self.assertEqual(self.scheduler.arm(self.scope, 1).reason, "HANDOFF_PENDING")
        self.controller.tick()
        self.assertEqual(len(self.fixture.transport.sends), 1)

    def pdd_unknown_ticket(self):
        scope = replace(self.scope, platform="pinduoduo", page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.scheduler.arm(scope, 1)
        cohort = StoreCohort(scope, 1, self.fixture.now, (self.ref("old"),),
            source="verified_store_cohort", complete=True, message_identity_verified=True,
            association_verified=True, generation_verified=True)
        self.assertEqual(self.scheduler.install_baseline(cohort).status, "READY")
        event = StoreInboundEvent(scope, 1, self.ref("pdd-source"), self.fixture.now,
            source="verified_realtime_event", realtime_verified=True, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True,
            direction="buyer", history=False, automated_source=False, suppressed=False)
        self.assertEqual(self.scheduler.observe(event).status, "QUEUED")
        request = self.scheduler.next_target(scope, 1)
        proof = StoreFocusProof(scope, 1, event.message, self.fixture.now, account_verified=True,
            association_verified=True, page_ready=True, observation_complete=True,
            composer_empty=True, attachments_present=False, at_latest=True, is_unreplied=True, manual=False)
        ticket = self.scheduler.focus_complete(request, proof)
        adapter = SimpleNamespace(submit_target=lambda _: True, cancel_scope=lambda *_: None)
        self.assertEqual(self.scheduler.handoff(ticket, adapter).status, "DELEGATED")
        sid = self.fixture.sid
        self.controller._store_tickets[sid] = ticket
        self.controller._unverified_dispatches[sid] = {
            "original-reservation": self.controller.clock()}
        self.controller._retire_store(sid, "UNVERIFIED", pause=True)
        self.assertTrue(self.scheduler.metadata(scope)["in_flight"])
        payload = dict(status="CONFIRMED", platform="pinduoduo", receipt_id="receipt-a",
            reservation_id="original-reservation", outgoing_message_id="outgoing-a", shop_id=scope.shop_id,
            operator_id=scope.operator_id, customer_id=event.message.buyer_id,
            conversation_id=event.message.conversation_id, source_message_id=event.message.message_id)
        return scope, ticket, payload

    def test_matching_late_receipt_releases_unknown_ticket_before_fleet_signal_without_arming(self):
        scope, ticket, payload = self.pdd_unknown_ticket()
        observed = []
        self.controller.receipt_confirmed.connect(lambda sid, _: observed.append(
            (self.scheduler.metadata(scope)["in_flight"], self.controller.has_unverified_dispatch(sid))))
        self.controller._receipt_recovered(self.fixture.sid, payload)
        self.assertEqual(observed, [(False, False)])
        self.assertNotIn(self.fixture.sid, self.controller._store_tickets)
        self.assertFalse(self.controller.is_enabled(self.fixture.sid))
        self.assertEqual(self.fixture.transport.sends, [])

    def test_old_late_receipt_cannot_retire_a_different_current_ticket(self):
        scope, ticket, payload = self.pdd_unknown_ticket()
        for field in ("platform", "shop_id", "operator_id", "customer_id", "conversation_id", "source_message_id"):
            with self.subTest(field=field):
                changed = dict(payload, reservation_id="old-reservation")
                changed[field] = "different-old-value"
                self.controller._receipt_recovered(self.fixture.sid, changed)
                self.assertIs(self.controller._store_tickets[self.fixture.sid], ticket)
                self.assertTrue(self.scheduler.metadata(scope)["in_flight"])
                self.assertTrue(self.controller.has_unverified_dispatch(self.fixture.sid))
        self.assertEqual(self.fixture.transport.sends, [])

    def _pdd_receipt_arrives_before_callback(self, *, other_unknown=False):
        from core.reception_auto_reply import ReceptionSnapshot, SendReservation, _message_key
        from core.reception_receipts import PddReceiptContext, PddReceiptStore
        from tests.test_reception_receipts import ReceiptStoreTests
        scope = replace(self.scope, platform="pinduoduo", page_url="https://mms.pinduoduo.com/chat-merchant/index.html")
        self.scheduler.arm(scope, 1)
        cohort = StoreCohort(scope, 1, self.fixture.now, (self.ref("old"),),
            source="verified_store_cohort", complete=True, message_identity_verified=True,
            association_verified=True, generation_verified=True)
        self.assertEqual(self.scheduler.install_baseline(cohort).status, "READY")
        event = StoreInboundEvent(scope, 1, StoreMessageRef("buyer-A", "buyer-A", "pdd-source"), self.fixture.now,
            source="verified_realtime_event", realtime_verified=True, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True,
            direction="buyer", history=False, automated_source=False, suppressed=False)
        self.assertEqual(self.scheduler.observe(event).status, "QUEUED")
        request = self.scheduler.next_target(scope, 1)
        proof = StoreFocusProof(scope, 1, event.message, self.fixture.now, account_verified=True,
            association_verified=True, page_ready=True, observation_complete=True,
            composer_empty=True, attachments_present=False, at_latest=True, is_unreplied=True, manual=False)
        ticket = self.scheduler.focus_complete(request, proof)
        adapter = SimpleNamespace(submit_target=lambda _: True, cancel_scope=lambda *_: None)
        self.assertEqual(self.scheduler.handoff(ticket, adapter).status, "DELEGATED")
        sid = self.fixture.sid
        self.controller._store_tickets[sid] = ticket
        snapshot = ReceptionSnapshot(platform="pinduoduo", session_id=sid, shop_id=scope.shop_id,
            operator_id=scope.operator_id, customer_uid=event.message.buyer_id, conversation_id=event.message.conversation_id,
            message_id=event.message.message_id, source_text="synthetic question", page_epoch="1:doc",
            observed_at=self.fixture.now, identity_verified=True, direction="incoming", is_latest=True,
            is_unreplied=True, page_ready=True, observation_complete=True, route_mode="target", target_proof=True,
            baseline_message_ids=("old", event.message.message_id), pending_reply_authorized=False)
        self.fixture.core.set_enabled(sid, True)
        self.fixture.core.observe(replace(snapshot, message_id="old", baseline_message_ids=("old",)))
        job = self.fixture.core.observe(snapshot)
        self.assertIsNotNone(job)
        prepared = asyncio.run(self.fixture.core.prepare(job))
        reservation = self.fixture.core.reserve_send(prepared, snapshot)
        self.assertIsInstance(reservation, SendReservation)
        self.controller._store_worker_tickets[sid] = (ticket, job)
        store = PddReceiptStore(self.fixture.core._ledger.path, clock=lambda: self.fixture.now)
        context = PddReceiptContext(_message_key(snapshot), reservation.reservation_id, "pinduoduo", scope.shop_id,
            scope.operator_id, snapshot.customer_uid, snapshot.conversation_id, snapshot.message_id,
            snapshot.source_text, prepared.candidate_text, ("old", snapshot.message_id), self.fixture.now, "1000")
        record = store.save_before_send(context)
        live = {"shop_id": scope.shop_id, "operator_id": scope.operator_id, "document_epoch": "1234567.5"}
        read = store.begin_history_read(record.receipt_id, live_identity=live)
        raw = ReceiptStoreTests().envelope(read, context)
        proof = store.confirm_history(read, raw, live_identity=live)
        self.assertEqual(proof.status, "CONFIRMED")
        state = {"reservation": reservation, "committed": True, "receipt_id": record.receipt_id}
        self.controller._sends[sid] = state
        self.controller._pending[sid] = {"kind": "send", "payload": state}
        if other_unknown:
            self.controller._unverified_dispatches[sid] = {
                "other-reservation": self.controller.clock()}
        payload = dict(status="CONFIRMED", platform="pinduoduo", receipt_id=record.receipt_id,
            reservation_id=reservation.reservation_id, outgoing_message_id=proof.outgoing_message_id,
            shop_id=scope.shop_id, operator_id=scope.operator_id, customer_id=snapshot.customer_uid,
            conversation_id=snapshot.conversation_id, source_message_id=snapshot.message_id)
        self.controller._receipt_recovered(sid, payload)
        return scope, ticket, snapshot

    def test_real_receipt_signal_before_callback_retires_exact_ticket_as_answer_present(self):
        scope, ticket, snapshot = self._pdd_receipt_arrives_before_callback()
        self.assertEqual(self.fixture.core.status_for(snapshot), "ANSWER_PRESENT")
        self.assertEqual(self.fixture.core.last_outcomes[self.fixture.sid].status, "ANSWER_PRESENT")
        self.assertFalse(self.controller.has_unverified_dispatch(self.fixture.sid))
        self.assertNotIn(self.fixture.sid, self.controller._store_tickets)
        self.assertFalse(self.scheduler.metadata(scope)["in_flight"])
        self.assertEqual(self.scheduler.metadata(scope)["status"], "READY")

    def test_real_receipt_signal_does_not_release_other_unknown_reservation(self):
        scope, ticket, snapshot = self._pdd_receipt_arrives_before_callback(other_unknown=True)
        self.assertEqual(self.fixture.core.status_for(snapshot), "ANSWER_PRESENT")
        self.assertTrue(self.controller.has_unverified_dispatch(self.fixture.sid))
        self.assertIs(self.controller._store_tickets[self.fixture.sid], ticket)
        self.assertTrue(self.scheduler.metadata(scope)["in_flight"])
        self.assertEqual(self.scheduler.metadata(scope)["status"], "PAUSED")

    def test_same_customer_new_message_during_generation_cancels_old_without_claiming_new(self):
        gate = threading.Event()
        async def delayed(_job):
            while not gate.is_set():
                await asyncio.sleep(0.005)
            return {"text": "synthetic safe candidate", "jev_available": True,
                    "may_auto_send": True, "reason": "ready", "verdict_summary": "synthetic gate only"}
        self.fixture.engine.side_effect = delayed
        self.focus_and_submit()
        self.fixture.spin(lambda: self.fixture.sid in self.controller._workers)
        self.enqueue("new-a2")
        self.controller.tick()
        self.fixture.transport.respond(self.fixture.sid, self.raw("new-a2"))
        gate.set()
        self.wait_idle()
        self.assertEqual(self.fixture.transport.sends, [])
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "READY")
        self.assertFalse(self.scheduler.metadata(self.scope)["in_flight"])
        self.assertTrue(self.controller.is_enabled(self.fixture.sid))
        request = self.scheduler.next_target(self.scope, 1)
        self.assertEqual(request.event.message.message_id, "new-a2")
        ticket = self.scheduler.focus_complete(request, StoreFocusProof(self.scope, 1, request.event.message,
            self.fixture.now, account_verified=True, association_verified=True, page_ready=True,
            observation_complete=True, composer_empty=True, attachments_present=False, at_latest=True,
            is_unreplied=True, manual=False))
        self.fixture.engine.side_effect = None
        self.scheduler.handoff(ticket, self.controller)
        self.fixture.transport.respond(self.fixture.sid, self.raw("new-a2"))
        self.wait_prepared()
        self.confirm("new-a2")
        self.assertEqual(len(self.fixture.transport.sends), 1)

    def test_old_customer_callback_cannot_pollute_new_ticket_after_explicit_rearm(self):
        self.enqueue()
        request = self.scheduler.next_target(self.scope, 1)
        ticket = self.scheduler.focus_complete(request, StoreFocusProof(self.scope, 1, request.event.message,
            self.fixture.now, account_verified=True, association_verified=True, page_ready=True,
            observation_complete=True, composer_empty=True, attachments_present=False, at_latest=True,
            is_unreplied=True, manual=False))
        self.scheduler.handoff(ticket, self.controller)
        _, _, late_old_callback = self.fixture.transport.pending.pop()
        self.controller.set_enabled(self.fixture.sid, False)
        self.controller.set_enabled(self.fixture.sid, True)
        self.scheduler.arm(self.scope, 1)
        self.scheduler.install_baseline(StoreCohort(self.scope, 1, self.fixture.now, (self.ref("new-a"),),
            source="verified_store_cohort", complete=True, message_identity_verified=True,
            association_verified=True, generation_verified=True))
        self.focus_and_submit("new-b", "B")
        late_old_callback(self.raw())
        self.wait_prepared()
        self.assertEqual(self.fixture.engine.await_count, 1)
        self.assertEqual(self.controller._prepared[self.fixture.sid].job.snapshot.customer_uid, "buyer-B")
        self.confirm("new-b", "B")
        self.assertEqual(len(self.fixture.transport.sends), 1)

    def test_shop_outbound_during_generation_drains_without_new_reads_or_store_pause(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        async def delayed(_job):
            while not gate.is_set():
                await asyncio.sleep(0.005)
            return {"text": "synthetic safe candidate", "jev_available": True,
                    "may_auto_send": True, "reason": "ready", "verdict_summary": "synthetic"}
        self.fixture.engine.side_effect = delayed
        statuses = []
        self.controller.status_changed.connect(lambda sid, kind, text: statuses.append((kind, text)))
        self.focus_and_submit()
        sid = self.fixture.sid
        self.fixture.spin(lambda: sid in self.controller._workers)
        self.controller.tick()
        self.fixture.transport.respond(sid, self.raw(outgoing="synthetic platform welcome"))
        self.assertIn(sid, self.controller._store_draining)
        calls = len(self.fixture.transport.calls)
        for _ in range(3):
            self.controller.tick()
        self.assertEqual(len(self.fixture.transport.calls), calls)
        self.assertNotIn(sid, self.controller._pending)
        gate.set()
        self.wait_idle()
        self.assertNotIn(sid, self.controller._store_tickets)
        self.assertNotIn(sid, self.controller._store_worker_tickets)
        self.assertTrue(self.controller.is_enabled(sid))
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "READY")
        self.assertEqual(self.fixture.transport.sends, [])
        self.assertTrue(any(kind == "CANCELLED" and "店铺侧后续回复" in text for kind, text in statuses))
        self.assertFalse(any(kind == "ERROR" for kind, _ in statuses))

    def test_pre_send_settlement_failure_retains_unverified_scheduler_ticket(self):
        ticket = self.focus_and_submit()
        self.wait_prepared()
        sid = self.fixture.sid
        candidate = self.controller._prepared[sid].job.snapshot
        self.controller._scope_permits = lambda reservation: False
        with patch.object(self.fixture.core._ledger, "complete_owned_store", side_effect=sqlite3.OperationalError("synthetic")):
            self.fixture.transport.respond(sid, self.raw())
        self.assertEqual(self.fixture.core.status_for(candidate), "SENT_UNVERIFIED")
        self.assertTrue(self.fixture.core.store_guarded(candidate.platform, candidate.shop_id))
        self.assertTrue(self.controller.has_unverified_dispatch(sid))
        self.assertFalse(self.fixture.transport.sends)
        state = self.scheduler.metadata(self.scope)
        self.assertEqual(state["status"], "PAUSED")
        self.assertTrue(state["in_flight"])
        self.assertFalse(self.scheduler.owns_ticket(ticket))

    def test_unsent_retirement_revokes_pending_before_late_observe_callback(self):
        self.enqueue()
        request = self.scheduler.next_target(self.scope, 1)
        ticket = self.scheduler.focus_complete(request, StoreFocusProof(self.scope, 1, request.event.message,
            self.fixture.now, account_verified=True, association_verified=True, page_ready=True,
            observation_complete=True, composer_empty=True, attachments_present=False,
            at_latest=True, is_unreplied=True, manual=False))
        self.scheduler.handoff(ticket, self.controller)
        _, _, late = self.fixture.transport.pending.pop()
        pending = self.controller._pending[self.fixture.sid]
        statuses = []
        self.controller.status_changed.connect(lambda sid, kind, text: statuses.append(kind))
        self.controller._retire_store(self.fixture.sid, "CANCELLED", pause=False)
        self.assertNotIn(self.fixture.sid, self.controller._pending)
        late(self.raw())
        self.assertEqual(statuses, [])
        self.assertTrue(self.controller.is_enabled(self.fixture.sid))
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "READY")
        # Also reject a matching orphan read left by an older implementation.
        self.controller._pending[self.fixture.sid] = pending
        late(self.raw())
        self.assertNotIn(self.fixture.sid, self.controller._pending)
        self.assertEqual(statuses, [])
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.sends, [])

    def test_old_before_send_and_worker_ready_cannot_consume_new_ticket(self):
        self.focus_and_submit()
        self.wait_prepared()
        self.wait_idle()
        sid = self.fixture.sid
        old_prepared = self.controller._prepared[sid]
        _, _, late = self.fixture.transport.pending.pop()
        _, snapshot = self.controller._target_snapshot(sid, self.raw(outgoing="synthetic shop followup"))
        self.fixture.core.observe(snapshot, allow_new_job=False)
        self.controller._retire_store(sid, "CANCELLED", pause=False)
        self.assertNotIn(sid, self.controller._pending)
        self.assertNotIn(sid, self.controller._prepared)
        new_ticket = self.focus_and_submit("new-b", "B")
        self.wait_prepared()
        current_pending = self.controller._pending[sid]
        current_prepared = self.controller._prepared[sid]
        late(self.raw())
        self.controller._worker_ready(old_prepared)
        self.assertIs(self.controller._store_tickets[sid], new_ticket)
        self.assertIs(self.controller._pending[sid], current_pending)
        self.assertIs(self.controller._prepared[sid], current_prepared)
        self.assertTrue(self.controller.is_enabled(sid))
        self.assertEqual(self.fixture.transport.sends, [])
        self.confirm("new-b", "B")
        self.assertEqual(len(self.fixture.transport.sends), 1)

    def test_retired_prepared_job_releases_only_itself_and_next_target_can_generate(self):
        self.focus_and_submit()
        self.wait_prepared()
        self.wait_idle()
        sid = self.fixture.sid
        old = self.controller._prepared[sid]
        self.assertIs(self.fixture.core._jobs.get(old.job.job_id), old.job)
        self.controller._retire_store(sid, "CANCELLED", pause=False)
        # The cancelled page read still completes. Drain its transport callback
        # before responding to the next target's distinct read.
        self.fixture.transport.respond(sid, self.raw())
        self.assertNotIn(sid, self.controller._pending)
        self.assertNotIn(old.job.job_id, self.fixture.core._jobs)
        self.assertNotIn((old.job.snapshot.platform, old.job.snapshot.shop_id), self.fixture.core._active_shops)
        self.assertEqual(self.fixture.core._reservations, {})
        self.assertTrue(self.controller.can_accept_target(sid))
        self.focus_and_submit("new-b", "B")
        self.wait_prepared()
        current = self.controller._prepared[sid]
        self.controller._worker_ready(old)
        self.assertIs(self.fixture.core._jobs.get(current.job.job_id), current.job)
        self.assertIs(self.controller._prepared[sid], current)
        self.assertEqual(self.fixture.core._reservations, {})
        self.confirm("new-b", "B")
        self.assertEqual(self.fixture.engine.await_count, 2)
        self.assertEqual(len(self.fixture.transport.sends), 1)


if __name__ == "__main__":
    unittest.main()
