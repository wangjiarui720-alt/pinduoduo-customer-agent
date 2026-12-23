"""Owned fake Qt page + original normalizer; no browser, model or real action."""
from dataclasses import replace
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core.reception_dom import DEFAULT_PROFILES
from core.reception_ingress import OwnedIngressScope
from core.reception_store_dispatch import (PDD_CONSULTATION_REVIEW_KIND, PDD_NATIVE_DELIVERY_CONTRACT, PDD_NATIVE_EVENT_SOURCE,
    PENDING_REPLY_CONTRACT, SDK_DELIVERY_CONTRACT,
    StoreCohort, StoreFocusAnswer, StoreFocusFailure, StoreFocusRequest, StoreInboundEvent, StoreMessageRef)
from tests import test_reception_store_production as fixtures
from ui.reception_store_focus import OwnedStoreFocusAdapter, build_focus_script, _SCROLL_TO_LATEST_SCRIPT
from ui.reception_store_production import StoreProductionNativeAutoReplyController


ACTION_RESULT = {"schema_version": 1, "status": "FOCUS_INVOKED", "invoked": True,
                 "can_send": False, "reason": "FOCUS_SNAPSHOT_REQUIRED"}


class RecordingPage:
    def __init__(self, profile):
        self._profile, self.commands = profile, []

    def profile(self):
        return self._profile

    def runJavaScript(self, script, callback):
        self.commands.append((script, callback))

    def respond(self, value, index=-1):
        self.commands[index][1](value)


class StoreFocusAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ReceptionStoreProductionTests.setUpClass()

    def setUp(self):
        self.case = fixtures.ReceptionStoreProductionTests(
            "test_two_customers_use_same_real_core_jve_and_transport_serially")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.f, self.controller = self.case.fixture, self.case.controller
        # This suite explicitly exercises the retained UI selection fallback.
        # Native SDK addressing has its own no-selection integration tests.
        self.controller._store_sdk_target_mode = False
        self.sid, self.scope = self.f.sid, self.case.scope
        self.f.host._disposed = self.f.host._host_lock_failed = False
        self.f.host._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.page = RecordingPage(self.f.browser.profile)
        self.f.browser.view.owned_page = self.page
        self.adapter = OwnedStoreFocusAdapter(self.f.host, controller=self.controller,
            scope_provider=lambda sid: (self.case.current_scope, self.case.generation),
            clock=lambda: self.f.now, autostart=False)
        self.addCleanup(self.adapter.dispose)
        self.proofs = []

    def request(self, name="new-a", target="A"):
        self.case.enqueue(name, target)
        return self.case.scheduler.next_target(self.scope, self.case.generation)

    def enable(self):
        self.assertTrue(self.adapter.set_enabled(self.sid, True))

    def start(self):
        request = self.request()
        self.enable()
        self.assertTrue(self.adapter.focus(request, self.proofs.append))
        self.assertEqual(len(self.page.commands), 1)
        return request

    def test_full_history_recovers_after_original_request_leases_expire(self):
        request = self.request()
        self.enable()
        sid, clock = self.sid, self.f
        first = replace(request, token=f"{0:032x}")
        with patch.object(self.adapter, "_capture", return_value=self.adapter._fresh_capture(sid)), \
                patch("ui.reception_store_focus.build_focus_script", return_value="synthetic"):
            for number in range(4096):
                current = replace(first, token=f"{number:032x}")
                self.assertTrue(self.adapter.focus(current, self.proofs.append))
                self.adapter.cancel(current)
            next_request = replace(first, token=f"{4096:032x}")
            self.assertFalse(self.adapter.focus(first, self.proofs.append))
            self.assertFalse(self.adapter.focus(next_request, self.proofs.append))
            self.assertEqual(len(self.page.commands), 4096)

            clock.now = first.expires_at
            fresh = replace(next_request, expires_at=clock.now + 12.0)
            self.assertTrue(self.adapter.focus(fresh, self.proofs.append))
            self.assertFalse(self.adapter.focus(first, self.proofs.append))
            self.page.respond(ACTION_RESULT, index=0)
            self.assertEqual(self.proofs, [])
            self.assertEqual(len(self.page.commands), 4097)
            self.assertEqual(self.adapter.metadata(sid)["phase"], "ACTION")
        self.assert_no_reply_work()

    def test_sdk_buyer_conflict_is_local_only_with_the_exact_verified_document(self):
        from tests.test_reception_douyin_sdk_send import PROFILE

        self.controller.profiles[self.sid] = dict(PROFILE)
        self.controller._store_sdk_target_mode = True
        request = self.start()
        self.page.respond({"schema_version": 1, "platform": "douyin", "observation_source": "native_sdk_target",
            "adapter_verified": True, "render_pending": True, "replyable": False,
            "account_identity_verified": True, "account_diagnostics": [],
            "identity": {"shop_id": self.scope.shop_id, "operator_id": self.scope.operator_id},
            "target_read_document_epoch": self.scope.document_epoch.split(":", 1)[1],
            "diagnostics": ["SDK_TARGET_BUYER_CHANGED"]})
        self.assertEqual(len(self.proofs), 1)
        failure = self.proofs[0]
        self.assertIs(type(failure), StoreFocusFailure)
        self.assertIs(failure.request, request)
        self.assertEqual(failure.reason, "TARGET_BUYER_UNVERIFIED")
        self.assertFalse(failure.can_send)
        self.assert_no_reply_work()

    def test_official_pending_sdk_read_survives_a_slow_owned_page(self):
        from tests.test_reception_douyin_sdk_send import PROFILE
        from core.reception_store_dispatch import StorePendingCandidate

        self.controller.profiles[self.sid] = dict(PROFILE)
        self.controller._store_sdk_target_mode = True
        scheduler = self.case.scheduler
        candidate = StorePendingCandidate(self.scope, 1, self.case.ref("pending-a", "A"), self.f.now,
            account_verified=True, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, latest_incoming_verified=True,
            pending_reply_verified=True, observation_complete=True)
        self.assertEqual(scheduler.observe_pending(candidate).status, "QUEUED")
        self.enable()
        self.assertTrue(scheduler.douyin_pending_reader_enabled(self.scope, 1))
        self.assertFalse(scheduler.douyin_pending_reader_enabled(self.scope, 2))
        self.assertFalse(scheduler.douyin_pending_reader_enabled(replace(self.scope, shop_id="other"), 1))
        request = scheduler.next_target(self.scope, 1)
        with patch("ui.reception_store_focus.hold_owned_page_active") as hold:
            self.assertTrue(self.adapter.focus(request, self.proofs.append))
            self.f.now += 16.047
            self.adapter.tick()
            self.assertEqual(self.proofs, [])
            hold.return_value.assert_not_called()
            self.assertTrue(scheduler.owns_focus_request(request))
            self.assertEqual(len(self.page.commands), 1)
            self.f.now = request.expires_at
            self.adapter.tick()
            self.assertEqual(len(self.proofs), 1)
            self.assertIsInstance(self.proofs[0], StoreFocusFailure)
            hold.return_value.assert_called_once_with()
            self.page.respond({})
            self.assertEqual(len(self.proofs), 1)
        self.assert_no_reply_work()

    def test_sdk_target_read_keeps_its_owned_page_active_until_deadline(self):
        from tests.test_reception_douyin_sdk_send import PROFILE

        self.controller.profiles[self.sid] = dict(PROFILE)
        self.controller._store_sdk_target_mode = True
        with patch("ui.reception_store_focus.hold_owned_page_active") as activity:
            request = self.start()
            activity.assert_called_once_with(self.page)
            release = activity.return_value
            release.assert_not_called()
            self.f.now += 1
            self.adapter.tick()
            release.assert_not_called()
            self.f.now += 10
            self.adapter.tick()
            release.assert_called_once_with()
            self.assertEqual(self.proofs[0].request, request)
            self.assertFalse(self.proofs[0].can_send)
            self.page.respond({})
            self.assertEqual(len(self.proofs), 1)
            release.assert_called_once_with()
        self.assert_no_reply_work()

    def unsettled_position(self, *, outgoing=None):
        # The real reader can commit the target before its native scroll
        # viewport has a positive client height. Keep its latest guard false;
        # these results still pass through the original production normalizer.
        raw = self.case.raw(outgoing=outgoing)
        raw["at_latest"] = False
        raw["eligibility_diagnostics"] = ["LATEST_POSITION_UNVERIFIED"]
        raw["position_proof"] = {"scroller_count": 1, "scroll_height": 730,
            "client_height": 0, "scroll_top": 670, "gap_to_bottom": 60,
            "rendered_tail_matches_model": True, "rendered_message_count": len(raw["messages"]),
            "model_count": len(raw["messages"]), "last_model_server_id_present": True,
            "rendered_tail_kind": "text"}
        return raw

    def assert_no_reply_work(self):
        self.f.engine.assert_not_awaited()
        self.assertEqual(self.f.transport.calls, [])
        self.assertEqual(self.f.transport.sends, [])

    def advance_position_scroll_to_fresh_read(self):
        # A view-only scroll must complete before a fresh reader can prove the
        # tail. Neither the scroll nor its callback is itself a reply proof.
        self.f.now += 0.2
        self.adapter.tick()
        self.assertEqual(len(self.page.commands), 3)
        self.assertEqual(self.adapter.metadata(self.sid)["phase"], "SCROLL")
        self.assertEqual(self.page.commands[-1][0], _SCROLL_TO_LATEST_SCRIPT)
        self.assertNotIn("setCurrentTalkingBuyer", self.page.commands[-1][0])
        self.page.respond(None)
        self.assertEqual(self.proofs, [])
        self.f.now += 0.2
        self.adapter.tick()
        self.assertEqual(len(self.page.commands), 4)
        self.assertIn("function (cfg, mode)", self.page.commands[-1][0])
        self.assertNotIn("setCurrentTalkingBuyer", self.page.commands[-1][0])

    def test_default_off_and_enable_never_arms_controller_or_selects(self):
        request = self.request()
        self.assertFalse(self.adapter.focus(request, self.proofs.append))
        self.assertEqual(self.page.commands, [])
        self.enable()
        self.assertEqual(self.page.commands, [])
        self.controller.set_enabled(self.sid, False)
        self.assertFalse(self.adapter.set_enabled(self.sid, True))
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assert_no_reply_work()

    def test_action_and_post_snapshot_produce_only_actual_normalized_target_proof(self):
        request = self.start()
        self.page.respond(ACTION_RESULT)
        self.assertEqual(len(self.page.commands), 2)
        self.assertIn("function (cfg, mode)", self.page.commands[-1][0])  # original native reader
        self.page.respond(self.case.raw())
        self.assertEqual(len(self.proofs), 1)
        proof = self.proofs[0]
        self.assertEqual(proof.message, request.event.message)
        self.assertEqual((proof.scope, proof.generation), (self.scope, 1))
        self.assertTrue(all((proof.account_verified, proof.association_verified,
            proof.page_ready, proof.observation_complete, proof.at_latest, proof.is_unreplied)))
        self.assertTrue(proof.composer_empty)
        self.assertFalse(proof.attachments_present)
        self.assertFalse(proof.manual)
        # It does not install a baseline, enqueue a job or hand off a sender.
        self.assertEqual(self.controller._store_tickets, {})
        self.assert_no_reply_work()
        self.assertFalse(self.adapter.focus(request, self.proofs.append))

    def test_render_transition_retries_only_reader_and_never_repeats_action(self):
        self.start()
        self.page.respond(ACTION_RESULT)
        self.page.respond(self.case.raw("history-B", "B"))
        self.assertEqual(self.proofs, [])
        checks = self.adapter.metadata(self.sid)["last_read_checks"]
        self.assertFalse(checks["customer_matches"])
        self.assertFalse(checks["conversation_matches"])
        self.assertTrue(checks["account_verified"])
        self.f.now += 0.2
        self.adapter.tick()
        self.assertEqual(len(self.page.commands), 3)
        self.assertNotIn("setCurrentTalkingBuyer", self.page.commands[-1][0])
        self.page.respond(self.case.raw())
        self.assertTrue(self.proofs[0].association_verified)
        self.assertTrue(all(self.adapter.metadata(self.sid)["last_read_checks"].values()))
        self.assert_no_reply_work()

    def test_unsettled_position_waits_for_fresh_reader_proof_without_repeating_action(self):
        request = self.start()
        original_deadline = self.adapter._pending[self.sid].deadline
        self.page.respond(ACTION_RESULT)
        self.page.respond(self.unsettled_position())
        self.assertEqual(self.proofs, [])
        self.assertEqual(self.adapter.metadata(self.sid)["phase"], "WAIT")
        checks = self.adapter.metadata(self.sid)["last_read_checks"]
        self.assertTrue(checks["customer_matches"])
        self.assertTrue(checks["conversation_matches"])
        self.assertTrue(checks["observation_complete"])
        self.assertFalse(checks["at_latest"])
        self.assertFalse(checks["is_unreplied"])
        self.advance_position_scroll_to_fresh_read()
        self.assertEqual(self.adapter._pending[self.sid].deadline, original_deadline)
        self.page.respond(self.case.raw())
        self.assertEqual(len(self.proofs), 1)
        self.assertTrue(self.proofs[0].at_latest)
        self.assertTrue(self.proofs[0].is_unreplied)
        self.assertIsNotNone(self.case.scheduler.focus_complete(request, self.proofs[0]))
        self.assert_no_reply_work()

    def test_unsettled_position_cannot_extend_deadline_or_admit_late_good_read(self):
        request = self.start()
        deadline = self.adapter._pending[self.sid].deadline
        self.page.respond(ACTION_RESULT)
        self.page.respond(self.unsettled_position())
        self.advance_position_scroll_to_fresh_read()
        self.page.respond(self.unsettled_position())
        self.assertEqual(self.proofs, [])
        self.assertEqual(self.adapter._pending[self.sid].deadline, deadline)
        self.f.now = deadline
        self.adapter.tick()
        self.assertEqual(self.adapter.metadata(self.sid)["last_failure"]["reason"], "DEADLINE_EXPIRED")
        self.assertEqual(len(self.proofs), 1)
        self.assertIs(type(self.proofs[0]), StoreFocusFailure)
        self.assertFalse(self.proofs[0].can_send)
        self.assertFalse(hasattr(self.proofs[0], "at_latest"))
        self.assertIsNone(self.case.scheduler.focus_complete(request, self.proofs[0]))
        self.page.respond(self.case.raw())
        self.adapter.tick()
        self.assertEqual(len(self.page.commands), 4)
        self.assertEqual(len(self.proofs), 1)
        self.assert_no_reply_work()

    def test_manual_input_during_position_wait_is_rejected_without_further_reads(self):
        self.start()
        self.page.respond(ACTION_RESULT)
        self.page.respond(self.unsettled_position())
        self.advance_position_scroll_to_fresh_read()
        raw = self.case.raw()
        raw["composer_empty"] = False
        self.page.respond(raw)
        self.assertEqual(len(self.proofs), 1)
        self.assertFalse(self.proofs[0].account_verified)
        self.assertFalse(self.proofs[0].association_verified)
        self.f.now += 0.2
        self.adapter.tick()
        self.assertEqual(len(self.page.commands), 4)
        self.assertFalse(self.adapter.metadata(self.sid)["last_read_checks"]["composer_empty"])
        self.assert_no_reply_work()

    def test_account_change_during_position_wait_is_rejected_without_further_reads(self):
        self.start()
        self.page.respond(ACTION_RESULT)
        self.page.respond(self.unsettled_position())
        self.advance_position_scroll_to_fresh_read()
        raw = self.case.raw()
        raw["identity"]["shop_id"] = "different-official-shop"
        self.page.respond(raw)
        self.assertEqual(len(self.proofs), 1)
        self.assertFalse(self.proofs[0].account_verified)
        self.assertFalse(self.proofs[0].association_verified)
        self.f.now += 0.2
        self.adapter.tick()
        self.assertEqual(len(self.page.commands), 4)
        self.assertFalse(self.adapter.metadata(self.sid)["last_read_checks"]["shop_matches"])
        self.assert_no_reply_work()

    def test_platform_reply_during_position_wait_is_not_retried_as_unreplied(self):
        self.start()
        self.page.respond(ACTION_RESULT)
        self.page.respond(self.unsettled_position())
        self.advance_position_scroll_to_fresh_read()
        self.page.respond(self.unsettled_position(outgoing="Synthetic official reply"))
        self.assertEqual(len(self.proofs), 1)
        self.assertTrue(self.proofs[0].association_verified)
        self.assertFalse(self.proofs[0].at_latest)
        self.assertFalse(self.proofs[0].is_unreplied)
        self.f.now += 0.2
        self.adapter.tick()
        self.assertEqual(len(self.page.commands), 4)
        self.assert_no_reply_work()

    def test_target_draft_or_attachment_is_never_cleared_or_admitted(self):
        self.start()
        self.page.respond(ACTION_RESULT)
        raw = self.case.raw()
        raw["composer_empty"], raw["attachments_present"] = False, True
        self.page.respond(raw)
        self.assertEqual(len(self.proofs), 1)
        self.assertFalse(self.proofs[0].association_verified)
        self.assertFalse(self.proofs[0].account_verified)
        self.assertEqual(len(self.page.commands), 2)
        checks = self.adapter.metadata(self.sid)["last_read_checks"]
        self.assertFalse(checks["composer_empty"])
        self.assertFalse(checks["attachments_absent"])
        self.assert_no_reply_work()

    def test_later_shop_reply_is_preserved_as_ineligible_without_stale_message_proof(self):
        """2026-11-25 权威语义：at_latest 拆分为纯视口判定（拆分后视口正常
        即 True），尾部成分（店铺侧后续回复）保留在 is_unreplied=False——
        普通候选（非官方待回复快照）由 scheduler 层 FOCUS_SUPERSEDED 拒绝，
        人工回复保护契约保持。"""
        self.start()
        self.page.respond(ACTION_RESULT)
        self.page.respond(self.case.raw(outgoing="Synthetic platform-side follow-up"))
        self.assertTrue(self.proofs[0].association_verified)
        self.assertTrue(self.proofs[0].at_latest)
        self.assertFalse(self.proofs[0].is_unreplied)
        checks = self.adapter.metadata(self.sid)["last_read_checks"]
        self.assertTrue(checks["at_latest"])
        self.assertFalse(checks["is_unreplied"])
        self.assert_no_reply_work()

    def test_newer_same_buyer_message_is_reported_from_reader_for_scheduler_supersede(self):
        request = self.start()
        self.page.respond(ACTION_RESULT)
        self.page.respond(self.case.raw("newer-a"))
        proof = self.proofs[0]
        self.assertNotEqual(proof.message.message_id, request.event.message.message_id)
        self.assertEqual(proof.message.message_id, "newer-a")
        checks = self.adapter.metadata(self.sid)["last_read_checks"]
        self.assertTrue(checks["customer_matches"])
        self.assertFalse(checks["trigger_message_matches"])
        self.assertIsNone(self.case.scheduler.focus_complete(request, proof))
        self.assertEqual(self.case.scheduler.metadata(self.scope)["reason"], "FOCUS_SUPERSEDED")
        self.assert_no_reply_work()

    def test_cancel_then_new_enable_drops_all_old_callbacks_without_retry(self):
        request = self.start()
        old_callback = self.page.commands[-1][1]
        self.adapter.cancel(request)
        self.enable()
        old_callback(ACTION_RESULT)
        self.assertIsNone(self.adapter.metadata(self.sid)["last_action_result"])
        self.assertEqual(len(self.page.commands), 1)
        self.assertEqual(self.proofs, [])
        self.assertFalse(self.adapter.focus(request, self.proofs.append))
        self.assert_no_reply_work()

    def test_renderer_block_reason_is_fixed_visible_and_never_admits_an_action(self):
        self.start()
        self.page.respond({"schema_version": 1, "status": "BLOCKED", "invoked": False,
            "can_send": False, "reason": "FOCUS_CURRENT_PAGE_UNVERIFIED"})
        diagnostic = self.adapter.metadata(self.sid)
        self.assertEqual(diagnostic["last_action_result"], {
            "shape_verified": True, "status": "BLOCKED", "invoked": False,
            "reason": "FOCUS_CURRENT_PAGE_UNVERIFIED"})
        self.assertFalse(self.proofs[0].association_verified)
        self.assertEqual(len(self.page.commands), 1)
        diagnostic["last_action_result"]["reason"] = "tampered"
        self.assertEqual(self.adapter.metadata(self.sid)["last_action_result"]["reason"],
            "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assert_no_reply_work()

    def test_unknown_renderer_reason_and_extra_values_are_not_exported_or_admitted(self):
        self.start()
        private = "SECRET_CUSTOMER_AND_BODY"
        self.page.respond({"schema_version": 1, "status": "BLOCKED", "invoked": False,
            "can_send": False, "reason": private, "private": private})
        diagnostic = self.adapter.metadata(self.sid)
        self.assertEqual(diagnostic["last_action_result"], {"shape_verified": False,
            "status": "UNVERIFIED", "invoked": None, "reason": "ACTION_RESULT_UNVERIFIED"})
        self.assertNotIn(private, json.dumps(diagnostic))
        self.assertFalse(self.proofs[0].account_verified)
        self.assertEqual(len(self.page.commands), 1)
        self.assert_no_reply_work()

    def test_failed_original_reader_normalization_exports_only_fixed_result(self):
        self.start()
        self.page.respond(ACTION_RESULT)
        with patch("ui.reception_store_focus.NativeAutoReplyController._snapshot",
                   side_effect=ValueError("SECRET_ID_AND_MESSAGE")):
            self.page.respond(self.case.raw())
        diagnostic = self.adapter.metadata(self.sid)
        self.assertEqual(diagnostic["last_read_result"], "READ_RESULT_UNVERIFIED")
        self.assertIsNone(diagnostic["last_read_checks"])
        self.assertNotIn("SECRET_", json.dumps(diagnostic))
        self.assertFalse(self.proofs[0].account_verified)
        self.assertEqual(len(self.page.commands), 2)
        self.assert_no_reply_work()

    def test_page_profile_registry_or_epoch_changes_reject_late_callback(self):
        self.start()
        self.f.host._identity_epochs[self.sid] += 1
        self.page.respond(ACTION_RESULT)
        self.assertEqual(len(self.proofs), 1)
        self.assertFalse(self.proofs[0].account_verified)
        self.assertEqual(len(self.page.commands), 1)
        self.assert_no_reply_work()

    def test_deadline_and_unknown_action_do_not_trigger_snapshot_or_second_action(self):
        self.start()
        self.f.now += 11
        self.page.respond(ACTION_RESULT)
        self.adapter.tick()
        self.assertEqual(len(self.page.commands), 1)
        self.assertEqual(len(self.proofs), 1)
        self.assertIs(type(self.proofs[0]), StoreFocusFailure)
        self.assertFalse(self.proofs[0].can_send)
        self.assert_no_reply_work()

    def test_unknown_source_or_current_binding_is_not_upgraded_by_focus(self):
        request = self.request()
        self.enable()
        invalid = replace(request, event=replace(request.event, history=None, realtime_verified=False))
        self.assertFalse(self.adapter.focus(invalid, self.proofs.append))
        self.f.host.account_states[self.sid] = "unverified"
        self.assertFalse(self.adapter.focus(request, self.proofs.append))
        self.assertEqual(self.page.commands, [])
        self.assert_no_reply_work()

    def test_builder_defaults_off_and_requires_full_controller_document_prefix(self):
        request = self.request()
        profile = self.controller._profile(self.f.registry.get(self.sid))
        script = build_focus_script(request, profile, self.controller._epochs[self.sid])
        self.assertIn('"enabled": false', script)
        self.assertNotIn("sendText(", script)
        with self.assertRaisesRegex(ValueError, "document"):
            build_focus_script(request, profile, self.controller._epochs[self.sid] + 1)

    def test_short_request_lease_and_duplicate_action_callback_cannot_extend_or_duplicate_reads(self):
        request = replace(self.request(), expires_at=self.f.now + 0.5)
        self.enable()
        self.assertTrue(self.adapter.focus(request, self.proofs.append))
        self.assertRegex(self.page.commands[0][0], r'"expires_ms": \d+')
        import json
        prefix = self.page.commands[0][0].split(")(", 1)[1].split(",function(){return ", 1)[0]
        config = json.loads(prefix)
        self.assertLessEqual(config["expires_ms"] - config["issued_ms"], 500)
        callback = self.page.commands[0][1]
        callback(ACTION_RESULT)
        callback(ACTION_RESULT)
        self.assertEqual(len(self.page.commands), 2)
        self.f.now += 0.6
        self.page.respond(self.case.raw())
        self.assertIs(type(self.proofs[0]), StoreFocusFailure)
        self.assertFalse(self.proofs[0].can_send)
        self.assert_no_reply_work()

    def sdk_request(self):
        self.controller.set_enabled(self.sid, False)
        self.controller.set_enabled(self.sid, True)
        self.case.scheduler.arm(self.scope, 1)
        cut = StoreCohort(self.scope, 1, self.f.now, source="verified_nonreplaying_registration_cut",
            generation_verified=True, baseline_kind="nonreplaying_registration_cut", registration_sequence=10,
            delivery_contract=SDK_DELIVERY_CONTRACT)
        self.assertEqual(self.case.scheduler.install_baseline(cut).status, "READY")
        self.case.enqueue(source="verified_sdk_new_delivery", delivery_contract=SDK_DELIVERY_CONTRACT,
            sdk_delivery_verified=True, protocol_buyer_verified=True, loaded_id_exclusion_verified=True,
            realtime_verified=False, history=None, automated_source=None, suppressed=None, registration_sequence=11)
        return self.case.scheduler.next_target(self.scope, 1)

    def test_v3_focus_accepts_only_shared_sdk_proof_then_uses_original_fresh_snapshot(self):
        request = self.sdk_request()
        self.enable()
        self.assertTrue(self.adapter.focus(request, self.proofs.append))
        self.page.respond(ACTION_RESULT)
        self.page.respond(self.case.raw())
        self.assertTrue(self.proofs[0].association_verified)
        self.assertTrue(self.proofs[0].at_latest)
        self.assertTrue(self.proofs[0].is_unreplied)
        self.assertEqual((request.event.history, request.event.automated_source), (None, None))
        self.assert_no_reply_work()

    def test_v3_focus_rejects_missing_new_proofs_or_invented_old_flags_before_dispatch(self):
        request = self.sdk_request()
        self.enable()
        for changes in ({"sdk_delivery_verified": False}, {"protocol_buyer_verified": 1},
                        {"loaded_id_exclusion_verified": None}, {"realtime_verified": True},
                        {"history": False}, {"automated_source": False}, {"suppressed": False},
                        {"association_verified": False}, {"registration_sequence": None}):
            with self.subTest(changes=changes):
                self.assertFalse(self.adapter.focus(replace(request, event=replace(request.event, **changes)), self.proofs.append))
        self.assertEqual(self.page.commands, [])
        self.assert_no_reply_work()

    def test_idle_action_and_read_ticks_do_not_repeat_external_capture(self):
        self.start()
        before = self.adapter.metadata(self.sid)["fresh_capture_checks"]
        with patch.object(self.adapter, "_capture", side_effect=AssertionError("unexpected external capture")), \
                patch.object(self.f.registry, "get", side_effect=AssertionError("unexpected registry read")), \
                patch.object(self.adapter, "scope_provider", side_effect=AssertionError("unexpected scope read")):
            for _ in range(20):
                self.f.now += 0.01
                self.adapter.tick()
        self.assertEqual(self.adapter.metadata(self.sid)["fresh_capture_checks"], before)
        self.page.respond(ACTION_RESULT)
        before = self.adapter.metadata(self.sid)["fresh_capture_checks"]
        with patch.object(self.adapter, "_capture", side_effect=AssertionError("unexpected external capture")), \
                patch.object(self.f.registry, "get", side_effect=AssertionError("unexpected registry read")), \
                patch.object(self.adapter, "scope_provider", side_effect=AssertionError("unexpected scope read")):
            for _ in range(20):
                self.f.now += 0.01
                self.adapter.tick()
            self.f.now += 11
            self.adapter.tick()
        metadata = self.adapter.metadata(self.sid)
        self.assertEqual(metadata["fresh_capture_checks"], before)
        self.assertEqual(metadata["idle_local_checks"], 41)
        self.assertIn(metadata["last_failure"]["reason"], {"DEADLINE_EXPIRED", "REQUEST_EXPIRED"})
        self.assertEqual(metadata["last_failure"]["phase"], "READ")
        # A good renderer result delivered after the original lease is ignored.
        self.page.respond(self.case.raw())
        self.assertEqual(len(self.proofs), 1)
        self.assertIs(type(self.proofs[0]), StoreFocusFailure)
        self.assertFalse(self.proofs[0].can_send)
        self.assertEqual(len(self.page.commands), 2)
        self.assert_no_reply_work()

    def test_idle_tick_observes_identity_revocation_and_cancel_without_external_io(self):
        self.start()
        with patch.object(self.adapter, "_capture", side_effect=AssertionError("unexpected external capture")):
            self.f.host._identity_epochs[self.sid] += 1
            self.adapter.tick()
        self.assertEqual(self.adapter.metadata(self.sid)["last_failure"],
            {"reason": "LOCAL_REVOKED", "phase": "ACTION", "capture_reason": None})
        self.page.respond(ACTION_RESULT)
        self.assertEqual(len(self.page.commands), 1)
        self.assertFalse(self.proofs[0].account_verified)
        self.assert_no_reply_work()

    def test_callback_rechecks_current_registry_binding_before_dispatching_reader(self):
        self.start()
        self.f.registry.set_reply_policy(self.sid, auto_reply_enabled=False)
        self.page.respond(ACTION_RESULT)
        self.assertFalse(self.proofs[0].account_verified)
        self.assertEqual(self.adapter.metadata(self.sid)["last_failure"]["reason"], "CAPTURE_FAILED")
        self.assertEqual(len(self.page.commands), 1)
        self.assert_no_reply_work()

    def test_callback_rechecks_scope_and_rejects_equal_page_with_new_connection(self):
        self.start()
        self.case.current_scope = replace(self.scope, connection_epoch="new-connection")
        self.page.respond(ACTION_RESULT)
        self.assertFalse(self.proofs[0].account_verified)
        self.assertEqual(self.adapter.metadata(self.sid)["last_failure"]["reason"], "STAMP_CHANGED")
        self.assertEqual(len(self.page.commands), 1)
        self.assert_no_reply_work()

    def test_callback_rejects_replaced_profile_without_attempting_another_action(self):
        self.start()
        self.f.browser.profile = SimpleNamespace(persistentStoragePath=lambda: "unused")
        self.page.respond(ACTION_RESULT)
        self.assertFalse(self.proofs[0].account_verified)
        self.assertEqual(self.adapter.metadata(self.sid)["last_failure"]["reason"], "LOCAL_REVOKED")
        self.assertEqual(len(self.page.commands), 1)
        self.assert_no_reply_work()

    def test_capture_io_crossing_original_deadline_cannot_adopt_good_action_reply(self):
        request = self.start()
        # Keep the scheduler's request lease longer than the adapter's 5 seconds.
        pending = self.adapter._pending[self.sid]
        pending.request = replace(request, expires_at=self.f.now + 20)
        original = self.adapter._capture

        def slow_capture(sid):
            result = original(sid)
            self.f.now += 11
            return result

        with patch.object(self.adapter, "_capture", side_effect=slow_capture):
            self.page.respond(ACTION_RESULT)
        self.assertEqual(self.adapter.metadata(self.sid)["last_failure"],
            {"reason": "DEADLINE_EXPIRED", "phase": "ACTION", "capture_reason": None})
        self.assertIs(type(self.proofs[0]), StoreFocusFailure)
        self.assertFalse(self.proofs[0].can_send)
        self.assertEqual(len(self.page.commands), 1)
        self.assert_no_reply_work()

    def test_capture_cancel_reentry_and_retired_callbacks_cannot_resurrect_request(self):
        request = self.start()
        original = self.adapter._capture

        def cancelling_capture(sid):
            result = original(sid)
            self.adapter.cancel(request)
            return result

        with patch.object(self.adapter, "_capture", side_effect=cancelling_capture):
            self.page.respond(ACTION_RESULT)
        self.assertEqual(self.adapter.metadata(self.sid)["last_failure"]["reason"], "PENDING_RETIRED")
        self.assertEqual(self.proofs, [])
        self.assertEqual(len(self.page.commands), 1)
        self.enable()
        self.page.respond(ACTION_RESULT)
        self.assertIsNone(self.adapter.metadata(self.sid)["last_failure"])
        self.assertFalse(self.adapter.focus(request, self.proofs.append))
        self.assert_no_reply_work()

    def test_good_reader_normalization_crossing_deadline_cannot_create_valid_proof(self):
        self.start()
        self.page.respond(ACTION_RESULT)
        # Patch the exact unchanged selected-page normalizer used by the adapter.
        from ui.reception_auto_reply import NativeAutoReplyController
        original = NativeAutoReplyController._snapshot

        def slow_snapshot(controller, sid, raw):
            result = original(controller, sid, raw)
            self.f.now += 11
            return result

        with patch.object(NativeAutoReplyController, "_snapshot", slow_snapshot):
            self.page.respond(self.case.raw())
        self.assertEqual(len(self.proofs), 1)
        self.assertIs(type(self.proofs[0]), StoreFocusFailure)
        self.assertFalse(self.proofs[0].can_send)
        self.assertEqual(self.adapter.metadata(self.sid)["last_failure"]["phase"], "READ")
        self.assertEqual(len(self.page.commands), 2)
        self.assert_no_reply_work()

    def test_failure_metadata_is_detached_private_and_reset_only_by_successful_enable(self):
        import json
        self.start()
        private_error = "synthetic-private-value-that-must-not-escape"
        with patch.object(self.adapter, "_capture", side_effect=ValueError(private_error)):
            self.page.respond(ACTION_RESULT)
        metadata = self.adapter.metadata(self.sid)
        self.assertEqual(metadata["last_failure"],
            {"reason": "CAPTURE_FAILED", "phase": "ACTION", "capture_reason": "OTHER"})
        self.assertNotIn(private_error, json.dumps(metadata))
        self.assertNotIn(self.sid, json.dumps(metadata))
        metadata["last_failure"]["reason"] = "tampered"
        self.adapter.set_enabled(self.sid, False)
        self.assertEqual(self.adapter.metadata(self.sid)["last_failure"]["reason"], "CAPTURE_FAILED")
        self.enable()
        metadata = self.adapter.metadata(self.sid)
        self.assertIsNone(metadata["last_failure"])
        self.assertEqual((metadata["idle_local_checks"], metadata["fresh_capture_checks"]), (0, 1))
        self.assertFalse(metadata["can_send"])
        self.assert_no_reply_work()

    def test_short_request_expiry_is_distinguished_from_adapter_deadline(self):
        request = replace(self.request(), expires_at=self.f.now + 0.2)
        self.enable()
        self.assertTrue(self.adapter.focus(request, self.proofs.append))
        self.f.now += 0.3
        with patch.object(self.adapter, "_capture", side_effect=AssertionError("unexpected external capture")):
            self.adapter.tick()
        self.assertEqual(self.adapter.metadata(self.sid)["last_failure"]["reason"], "REQUEST_EXPIRED")
        self.assertIs(type(self.proofs[0]), StoreFocusFailure)
        self.assertFalse(self.proofs[0].can_send)
        self.assertEqual(len(self.page.commands), 1)
        self.assert_no_reply_work()

class PddFocusCaptureTests(unittest.TestCase):
    # The embedded pinduoduo session must pass the same owned-store focus
    # capture as douyin: browser session platform must match the scope, and
    # the approved pdd_native_delivery send profile is required.

    OPEN_RESULT = {"schema_version": 1, "status": "BLOCKED", "invoked": False,
                   "can_send": False, "reason": "FOCUS_OPEN_DISPATCHED"}

    @staticmethod
    def _scope(sid):
        return OwnedIngressScope(session_id=sid, platform="pinduoduo",
            shop_id="pdd-shop", operator_id="pdd-operator",
            document_epoch="1:pdd-document", connection_epoch="conn-pdd",
            page_url="https://mms.pinduoduo.com/chat-merchant/index.html",
            session_exists=True, identity_verified=True, owned_page=True)

    def _fixture(self, *, session_platform="pinduoduo", profile=None):
        sid = "12345678-1234-5678-1234-567812345678"
        record = {"session_id": sid, "platform": "pinduoduo", "shop_id": "pdd-shop",
            "user_id": "pdd-operator", "identity_verified": True,
            "auto_reply_enabled": True, "ai_enabled": True, "profile_dir": r"C:\tmp\pdd-profile"}
        scope = self._scope(sid)
        browser = SimpleNamespace(_disposed=False, current_route_kind="chat_url",
            session={"session_id": sid, "platform": session_platform},
            view=SimpleNamespace(url=lambda: SimpleNamespace(toString=lambda: scope.page_url)))
        browser.profile = SimpleNamespace(persistentStoragePath=lambda: record["profile_dir"])
        browser.view.owned_page = SimpleNamespace(profile=lambda: browser.profile)
        browser.view.page = lambda: browser.view.owned_page
        host = SimpleNamespace(_disposed=False, _host_lock_failed=False,
            _host_lock=SimpleNamespace(isLocked=lambda: True),
            registry=SimpleNamespace(get=lambda s: dict(record)),
            browsers={sid: browser}, account_states={sid: "verified"},
            page_states={sid: ("ready", "verified")}, _identity_epochs={sid: 1})
        controller = StoreProductionNativeAutoReplyController.__new__(
            StoreProductionNativeAutoReplyController)
        controller.host = host
        controller.core = SimpleNamespace()  # Synthetic controller has no pilot permit.
        controller.is_enabled = lambda s: True
        controller._scope_valid = lambda s: True
        controller._epochs = {sid: 1}
        controller._profile = (lambda session: profile if profile is not None
                              else DEFAULT_PROFILES["pinduoduo"])
        adapter = OwnedStoreFocusAdapter.__new__(OwnedStoreFocusAdapter)
        adapter.host = host
        adapter.controller = controller
        adapter.scope_provider = lambda s: (scope, 1)
        adapter.clock = lambda: 1.0
        adapter._enabled, adapter._pending, adapter._attempted = {}, {}, {}
        adapter._diagnostics = {}
        adapter._disposed = False
        return adapter, record, browser, scope

    def _start(self, *, native_text_panel=False, consultation_review=False, timer=None):
        adapter, _, browser, scope = self._fixture()
        adapter._assert_ui = lambda: None  # No Qt timer or real renderer in this fixture.
        adapter.controller._disposed = False
        if timer is None:
            timer = SimpleNamespace(now=1.0)
        adapter.clock = lambda: timer.now
        page = browser.view.owned_page = RecordingPage(browser.profile)
        event = StoreInboundEvent(scope, 1, StoreMessageRef("buyer-A", "conv-A", "message-A"),
            timer.now, source="verified_official_pending_reply", message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True,
            direction="buyer", pending_reply_verified=True, delivery_contract=PENDING_REPLY_CONTRACT,
            kind="official_unreply_panel")
        if native_text_panel:
            event = replace(event, message=StoreMessageRef("217", "217", "420"),
                source=PDD_NATIVE_EVENT_SOURCE, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT,
                pending_reply_verified=False, protocol_buyer_verified=True,
                loaded_id_exclusion_verified=True, registration_sequence=1)
        if consultation_review:
            event = replace(event, kind=PDD_CONSULTATION_REVIEW_KIND, source=PDD_NATIVE_EVENT_SOURCE,
                delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT, pending_reply_verified=False,
                protocol_buyer_verified=True, loaded_id_exclusion_verified=True, registration_sequence=1)
        proofs = []
        request = StoreFocusRequest(event, "a" * 32, 1, timer.now + 12)
        self.assertTrue(adapter.set_enabled(scope.session_id, True))
        self.assertTrue(adapter.focus(request, proofs.append))
        return adapter, page, timer, scope, proofs

    def _read(self, page, scope, target, *, draft="", empty_history=False):
        data = {"account_identity_verified": True, "composer_empty": not draft, "attachments_present": False}
        snapshot = SimpleNamespace(platform=scope.platform, session_id=scope.session_id,
            shop_id=scope.shop_id, operator_id=scope.operator_id, page_epoch=scope.document_epoch,
            customer_uid="buyer-"+target, conversation_id="conv-"+target, message_id="message-"+target,
            manual=bool(draft), draft_text=draft, identity_verified=True, page_ready=True,
            observation_complete=True, baseline_complete=True, is_latest=True, is_unreplied=True)
        raw = {}
        if empty_history:
            raw["diagnostics"] = ["CONVERSATION_LAST_MESSAGE_UNAVAILABLE", "CONVERSATION_NATIVE_HISTORY_EMPTY"]
            snapshot.message_id = ""
            snapshot.identity_verified = snapshot.observation_complete = False
            snapshot.is_latest = snapshot.is_unreplied = False
        with patch("ui.reception_store_focus.NativeAutoReplyController._snapshot", return_value=(data, snapshot)):
            page.respond(raw)

    def test_native_panel_direct_read_binds_the_answer_to_the_owned_document(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                adapter, page, _, scope, proofs = self._start(native_text_panel=True)
                self.assertEqual(len(page.commands), 1)
                self.assertIn('"pdd_panel_source": "420"', page.commands[-1][0])
                self.assertIn('"direct_read"', page.commands[-1][0])
                data = dict(adapter_verified=True, account_identity_verified=True, render_pending=False,
                            replyable=False, composer_empty=True, attachments_present=False)
                snapshot = SimpleNamespace(platform=scope.platform, session_id=scope.session_id,
                    shop_id=scope.shop_id, operator_id=scope.operator_id,
                    page_epoch="replaced-document" if changed else scope.document_epoch, customer_uid="217",
                    conversation_id="217", message_id="", manual=False, draft_text="",
                    identity_verified=False, page_ready=True, observation_complete=False,
                    baseline_complete=True, is_latest=False, is_unreplied=False)
                raw = {"pdd_panel_answer": {"source_message_id": "420", "outgoing_message_id": "421"},
                       "diagnostics": ["LATEST_MESSAGE_NOT_UNREPLIED_BUYER_TEXT"]}
                with patch("ui.reception_store_focus.NativeAutoReplyController._snapshot", return_value=(data, snapshot)):
                    page.respond(raw)
                if changed:
                    self.assertFalse(any(type(proof) is StoreFocusAnswer for proof in proofs))
                else:
                    self.assertEqual(len(proofs), 1)
                    self.assertIs(type(proofs[0]), StoreFocusAnswer)
                    self.assertEqual(proofs[0].outgoing_message_id, "421")
                self.assertEqual(len(page.commands), 1)

    def test_pdd_direct_read_waits_for_history_without_opening_a_conversation(self):
        adapter, page, timer, scope, proofs = self._start()
        self.assertIn('"direct_read"', page.commands[0][0])
        self._read(page, scope, "A", empty_history=True)
        timer.now = 4.3
        adapter.tick()
        self._read(page, scope, "A", empty_history=True)
        self.assertEqual(adapter.metadata(scope.session_id)["phase"], "WAIT")
        self.assertEqual(len(page.commands), 2)
        self.assertEqual(proofs, [])
        timer.now += 0.2
        adapter.tick()
        self._read(page, scope, "A")
        self.assertEqual(len(proofs), 1)
        self.assertTrue(proofs[0].association_verified)
        self.assertEqual(len(page.commands), 3)
        self.assertTrue(all('"direct_read"' in script for script, _ in page.commands))

    def test_pending_read_preserves_last_completed_diagnostics_through_timeout(self):
        adapter, page, timer, scope, proofs = self._start()
        self._read(page, scope, "A", empty_history=True)
        timer.now += 0.2
        adapter.tick()
        self.assertEqual(adapter.metadata(scope.session_id)["last_read_result"], "PENDING")
        timer.now = adapter._pending[scope.session_id].deadline
        adapter.tick()
        verdict = adapter.metadata(scope.session_id)
        self.assertEqual(verdict["last_read_diagnostics"], ["CONVERSATION_LAST_MESSAGE_UNAVAILABLE",
                                                            "CONVERSATION_NATIVE_HISTORY_EMPTY"])
        self.assertFalse(verdict["last_read_checks"]["trigger_message_matches"])
        self.assertIs(type(proofs[0]), StoreFocusFailure)

    def test_open_dispatched_waits_until_the_requested_selection_is_proven(self):
        adapter, page, timer, scope, proofs = self._start(consultation_review=True)
        page.respond(self.OPEN_RESULT)
        self.assertEqual(len(page.commands), 1)
        self.assertEqual(adapter.metadata(scope.session_id)["phase"], "WAIT")
        timer.now += 1.1
        adapter.tick()
        self._read(page, scope, "A")
        self.assertEqual(len(proofs), 1)
        self.assertTrue(proofs[0].association_verified)

    def test_background_preparation_does_not_consume_or_extend_the_selection_lease(self):
        for delay, expected_ms in ((2.0, 5000), (6.0, 4000)):
            with self.subTest(delay=delay):
                timer = SimpleNamespace(now=1.0)

                def activate(_page):
                    timer.now += delay
                    return lambda: None

                with patch("ui.reception_store_focus.hold_owned_page_active", side_effect=activate), patch(
                        "ui.reception_store_focus.time.time", side_effect=lambda: timer.now):
                    adapter, page, _, scope, proofs = self._start(timer=timer, consultation_review=True)

                self.assertEqual(len(page.commands), 1)
                arguments = page.commands[0][0].split(")(", 1)[1].split(",function(){return ", 1)[0]
                config = json.loads(arguments)
                remaining = config["expires_ms"] - int(timer.now * 1000)
                self.assertEqual(remaining, expected_ms)
                deadline = adapter._pending[scope.session_id].deadline
                self.assertLessEqual(config["expires_ms"], int(deadline * 1000))

                timer.now = deadline + 0.1
                page.respond(ACTION_RESULT)
                self.assertIs(type(proofs[0]), StoreFocusFailure)
                self.assertEqual(len(page.commands), 1)

    def test_background_activity_spans_direct_read_until_original_deadline(self):
        with patch("ui.reception_store_focus.hold_owned_page_active", create=True) as activity:
            adapter, page, timer, scope, proofs = self._start()
            activity.assert_called_once_with(page)
            release = activity.return_value
            release.assert_not_called()
            self.assertEqual(adapter.metadata(scope.session_id)["phase"], "READ")
            self.assertEqual(len(page.commands), 1)
            self.assertIn('"direct_read"', page.commands[0][0])
            timer.now = 3.0
            adapter.tick()
            activity.assert_called_once_with(page)
            release.assert_not_called()

            timer.now = 11.1
            self._read(page, scope, "A")
            self.assertEqual(len(proofs), 1)
            self.assertIs(type(proofs[0]), StoreFocusFailure)
            self.assertEqual(proofs[0].reason, "DEADLINE_EXPIRED")
            release.assert_called_once_with()

    def test_background_activity_is_released_after_verified_read_or_cancel(self):
        for complete in (True, False):
            with self.subTest(complete=complete), patch(
                    "ui.reception_store_focus.hold_owned_page_active", create=True) as activity:
                adapter, page, _timer, scope, proofs = self._start()
                request = adapter._pending[scope.session_id].request
                release = activity.return_value
                release.assert_not_called()
                self.assertIn('"direct_read"', page.commands[0][0])
                if complete:
                    self._read(page, scope, "A")
                    self.assertEqual(len(proofs), 1)
                    self.assertTrue(proofs[0].association_verified)
                else:
                    adapter.cancel(request)
                    self._read(page, scope, "A")
                    self.assertEqual(proofs, [])
                adapter.set_enabled(scope.session_id, False)
                release.assert_called_once_with()

    def test_stalled_pdd_selection_reopens_once_after_elapsed_time(self):
        for initial_result in (ACTION_RESULT, self.OPEN_RESULT):
            with self.subTest(initial=initial_result["reason"]):
                adapter, page, timer, scope, proofs = self._start(consultation_review=True)
                page.respond(initial_result)
                if initial_result == self.OPEN_RESULT:
                    timer.now += 1.1
                    adapter.tick()
                self._read(page, scope, "B")
                timer.now = 4.3
                adapter.tick()
                self._read(page, scope, "B")
                self.assertEqual(adapter.metadata(scope.session_id)["phase"], "ACTION")
                self.assertIn('"pdd_reopen_from": ["buyer-B", "conv-B"]', page.commands[-1][0])
                page.respond(initial_result, index=0)  # Stale callback from the first action.
                self.assertEqual(adapter.metadata(scope.session_id)["phase"], "ACTION")
                page.respond(self.OPEN_RESULT)
                timer.now = 8.1
                adapter.tick()
                count = len(page.commands)
                self._read(page, scope, "B")
                self.assertEqual(len(page.commands), count)
                self.assertEqual(proofs, [])
                timer.now += 0.2
                adapter.tick()
                self._read(page, scope, "A")
                self.assertEqual(len(proofs), 1)
                self.assertTrue(proofs[0].association_verified)

    def test_pdd_stall_does_not_reopen_when_selection_or_draft_changed(self):
        for target, draft in (("C", ""), ("B", "人工草稿")):
            with self.subTest(target=target, has_draft=bool(draft)):
                adapter, page, timer, scope, _ = self._start(consultation_review=True)
                page.respond(ACTION_RESULT)
                self._read(page, scope, "B")
                timer.now = 4.3
                adapter.tick()
                count = len(page.commands)
                self._read(page, scope, target, draft=draft)
                self.assertEqual(len(page.commands), count)

    def test_pinduoduo_session_passes_owned_capture_and_enable(self):
        adapter, _, _, scope = self._fixture()
        sid = scope.session_id
        stamp, selected = adapter._capture(sid)
        self.assertEqual(selected["reader"], "pdd_native_delivery")
        self.assertFalse(selected["read_only"])
        # A second capture also passes: the ownership stamp is stable.
        self.assertIsNotNone(adapter._capture(sid))

    def test_pinduoduo_session_rejects_mismatched_browser_session_platform(self):
        adapter, _, _, scope = self._fixture(session_platform="douyin")
        with self.assertRaisesRegex(ValueError, "focus_binding_unverified"):
            adapter._capture(scope.session_id)

    def test_pinduoduo_session_rejects_douyin_reader_profile(self):
        foreign = {"reader": "douyin_native_mst_v1", "read_only": False, "allow_send": True}
        adapter, _, _, scope = self._fixture(profile=foreign)
        with self.assertRaisesRegex(ValueError, "focus_profile_unverified"):
            adapter._capture(scope.session_id)
