"""Qt fake-page source lifecycle; no profile, model, permit or platform IO."""
import copy
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QObject, pyqtSignal
from PyQt6.QtWidgets import QApplication, QWidget

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_store_dispatch import (StoreDispatchScheduler, event_delivery_contract,
    PDD_NATIVE_DELIVERY_CONTRACT, PDD_NATIVE_EVENT_SOURCE, PDD_CONSULTATION_REVIEW_KIND,
    PDD_ORDER_CONFIRMATION_REVIEW_KIND, PDD_SILENT_RECOMMENDATION_REVIEW_KIND)
from ui.reception_store_runtime import SOURCE_CAPABILITY_V3, SOURCE_CAPABILITY_PDD
from ui.reception_store_source import OwnedNativeStoreSource, build_source_script


class Page:
    def __init__(self, profile):
        self._profile, self.calls = profile, []

    def profile(self):
        return self._profile

    def runJavaScript(self, script, callback):
        action = re.search(r"owned_native_store_source:(\w+)", script).group(1)
        cfg = json.loads(re.search(r"const cfg=(\{.*?\});", script).group(1))
        self.calls.append((action, cfg, callback, script))


class View(QObject):
    loadStarted = pyqtSignal()

    def __init__(self, page):
        super().__init__()
        self.held_page = page
        self.current_url = "https://im.jinritemai.com/pc_seller_v2/main/workspace"

    def page(self):
        return self.held_page

    def url(self):
        return SimpleNamespace(toString=lambda: self.current_url)


class OwnedNativeStoreSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["native-source-tests"])

    def setUp(self):
        # Each fixture emulates a fresh process; production keeps these flags
        # for the full lifetime of a real process, even across source objects.
        from ui import reception_store_source as source_module
        for name in ("_PROCESS_RECEIVE_UNVERIFIED_SESSIONS", "_PROCESS_RECEIVE_UNVERIFIED_SHOPS"):
            patcher = patch.object(source_module, name, set())
            patcher.start()
            self.addCleanup(patcher.stop)
        for name in ("_PROCESS_RECEIVE_UNVERIFIED_AT", "_PDD_PENDING_POLL_STOPS"):
            patcher = patch.object(source_module, name, {})
            patcher.start()
            self.addCleanup(patcher.stop)
        attempts_patcher = patch.object(source_module, "_PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS", {})
        attempts_patcher.start()
        self.addCleanup(attempts_patcher.stop)
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        record = self.registry.create("douyin", "Synthetic store")
        self.sid = record["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "douyin",
            "shop_id": "official-shop", "user_id": "official-operator"})
        self.record = self.registry.get(self.sid)
        self.profile = SimpleNamespace(persistentStoragePath=lambda: self.record["profile_dir"])
        self.page = Page(self.profile)
        self.view = View(self.page)
        self.browser = SimpleNamespace(profile=self.profile, view=self.view, session=self.record,
            current_route_kind="chat_url", _disposed=False)
        self.host = QWidget()
        self.host._disposed = self.host._host_lock_failed = False
        self.host._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.host.registry, self.host.browsers = self.registry, {self.sid: self.browser}
        self.host.page_states = {self.sid: ("ready", "")}
        self.host.account_states = {self.sid: "verified"}
        self.host._identity_epochs = {self.sid: 1}
        self.controller = SimpleNamespace(host=self.host, _epochs={self.sid: 0}, is_enabled=lambda sid: False,
            set_enabled=Mock())
        self.now = 1000.0
        self.source = OwnedNativeStoreSource(self.host, clock=lambda: self.now,
            reader_source="function(action,cfg,readAccount){return null;}", account_script="({})")
        self.source.bind_controller(self.controller)
        self.baselines, self.events, self.statuses = [], [], []
        self.source.baseline.connect(lambda *args: self.baselines.append(args))
        self.source.event.connect(lambda *args: self.events.append(args))
        self.source.status.connect(lambda *args: self.statuses.append(args))
        self.token = object()

    def tearDown(self):
        self.source.dispose()
        pending = self.source._pending.get(self.sid)
        if pending is not None and pending.action == "stop":
            self.respond("stop")
        self.host._disposed = True
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def result(self, call, **changes):
        action, cfg = call[:2]
        subscribed = action in {"start", "poll", "stop"}
        raw = {"schema_version": 1, "platform": "douyin", "source": "native_sdk_new_delivery",
            "delivery_contract": "owned_store_sdk_delivery_v3", "private_payload": True, "readonly": True,
            "text_exported": False, "can_send": False, "action": action,
            "status": {"preflight": "READY", "start": "STARTED", "poll": "ACTIVE", "stop": "STOPPED"}[action],
            "owner_token": cfg["ownerToken"], "document_epoch": cfg["documentEpoch"] or "1234567.5",
            "account_verified": True, "source_verified": True, "document_matches": True,
            "subscription_installed": subscribed, "handle_verified": subscribed,
            "unsubscribe_called": action == "stop", "cleanup_verified": action == "stop",
            "start_acknowledged": subscribed, "loaded_id_exclusion_verified": subscribed,
            "loaded_id_count": 3 if subscribed else 0,
            "registration_cut": 10 if subscribed else None, "last_sequence": 10 if subscribed else 0,
            "pending_count": 0, "events": [], "diagnostics": [],
            "active": action in {"start", "poll"}, "cleanup_reason": "explicit_stop" if action == "stop" else
                "none" if subscribed else "not_started"}
        raw.update(changes)
        if action == "start":
            raw.setdefault("start_inspection", "owned-start-inspection-v2")
        if action == "stop":
            # Douyin's stop-only protocol proves that the owned renderer
            # inspected its pending and queued events before clearing them.
            raw.setdefault("stop_inspection", "owned-stop-inspection-v2")
        if action == "poll":
            # 与服务端 _DY_POLL_FIELDS 同步：douyin poll 投影含 backlog_diag，
            # 测试 raw 直接进 set(raw)==expected_header 精确校验，缺字段会被
            # 判为不可核验并把正常 poll 降级成 stop。
            raw.setdefault("backlog_diag", "")
        return raw

    def respond(self, action, **changes):
        call = next(c for c in reversed(self.page.calls) if c[0] == action)
        raw = self.result(call, **changes)
        call[2](raw)
        return raw

    def preflight(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.assertEqual(self.source.capability(self.sid), SOURCE_CAPABILITY_V3)

    def start(self):
        self.preflight()
        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.assertEqual(len(self.baselines), 1)

    def event_row(self, message="new-a", sequence=11, buyer="A"):
        row = {"shop_id": self.record["shop_id"], "buyer_id": "buyer-" + buyer,
               "conversation_id": "conversation-" + buyer, "message_id": message,
               "seq": sequence}
        # 2026-11-26：PDD reader 事件带 official_pending 标记（官方面板
        # 候选 '1'、实时送达 '0'），事件键按平台精确校验。
        if self.record.get("platform") == "pinduoduo":
            row["official_pending"] = "0"
        return row

    def test_default_off_preflight_is_readonly_and_cannot_arm_or_subscribe(self):
        self.assertFalse(self.source.timer.isActive())
        self.source.tick()
        self.assertEqual(self.page.calls, [])
        self.assertIsNone(self.source.capability(self.sid))
        self.preflight()
        self.assertEqual([c[0] for c in self.page.calls], ["preflight"])
        self.assertEqual(self.baselines + self.events + self.statuses, [])
        self.controller.set_enabled.assert_not_called()
        # 预检只读、不改写偏好（create() 现默认在线，断言即“未被改写”）。
        self.assertTrue(self.registry.get(self.sid)["auto_reply_enabled"])
        with self.assertRaises(ValueError):
            self.source.bind_controller(self.controller)

    def test_open_idle_pages_do_not_hide_a_later_store_from_preflight_or_poll(self):
        earlier = [self.registry.create("douyin", f"Idle shop {i}")["session_id"] for i in range(16)]
        self.host.browsers = {**dict.fromkeys(earlier, SimpleNamespace()), self.sid: self.browser}
        self.source.start_preflight()
        for _ in range(2):
            self.source.tick()
        self.assertEqual([call[0] for call in self.page.calls], ["preflight"])
        self.respond("preflight")
        self.assertEqual(self.source.capability(self.sid), SOURCE_CAPABILITY_V3)
        self.assertEqual(set(self.source._contexts), {self.sid})

        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.now += 0.5
        for _ in range(2):
            self.source.tick()
        self.assertEqual([call[0] for call in self.page.calls], ["preflight", "start", "poll"])
        self.respond("poll", events=[self.event_row()], last_sequence=11)
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0][-1].message.message_id, "new-a")
        self.assertEqual(set(self.source._contexts), {self.sid})

    def test_preflight_wait_revokes_old_readiness_and_requires_new_proof(self):
        from ui.reception_status_reporter import _fixed_state

        self.preflight()
        self.now += 5
        self.source.tick()
        self.respond("preflight", status="BLOCKED", source_verified=False,
                     diagnostics=["INGRESS_CACHE_NOT_READY"])
        state = _fixed_state(self.source.metadata(self.sid))
        self.assertEqual((state["phase"], state["reason"], state["ready"]),
                         ("CHECKING", "INGRESS_CACHE_NOT_READY", False))
        self.assertIsNone(self.source.capability(self.sid))
        self.assertFalse(self.source.start(self.sid, self.token))
        self.source.tick()
        self.assertEqual(len(self.page.calls), 2)
        self.now += 5
        self.source.tick()
        self.respond("preflight")
        self.assertEqual(self.source.capability(self.sid), SOURCE_CAPABILITY_V3)
        self.assertEqual(self.baselines + self.events + self.statuses, [])

    def test_idle_preflight_refresh_withholds_admission_but_active_poll_does_not(self):
        self.preflight()
        self.controller._epochs[self.sid] = 1
        self.now += 5
        self.source.tick()
        self.assertEqual(self.page.calls[-1][0], "preflight")
        self.assertIsNone(self.source.capability(self.sid))
        self.assertEqual([call[0] for call in self.page.calls], ["preflight", "preflight"])

        self.respond("preflight")
        self.assertEqual(self.source.capability(self.sid), SOURCE_CAPABILITY_V3)
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.source.tick()
        self.assertEqual(self.page.calls[-1][0], "poll")
        self.assertEqual(self.source.capability(self.sid), SOURCE_CAPABILITY_V3)
        self.respond("poll")
        self.assertEqual(len(self.baselines), 1)

    def test_release_waits_for_unsubscribe_and_does_not_recreate_profile(self):
        self.start()
        self.assertFalse(self.source.release_session(self.sid))
        self.assertIn(self.sid, self.source._contexts)
        self.respond("stop")
        self.assertTrue(self.source.release_session(self.sid))
        self.assertTrue(self.source.release_session(self.sid))
        count = len(self.page.calls)
        self.now += 60
        self.source.tick()
        self.assertEqual(len(self.page.calls), count)
        self.assertFalse(self.source.start(self.sid, object()))
        self.assertIsNone(self.source.capability(self.sid))
        self.assertFalse(self.browser._disposed)
        self.assertTrue(self.source.timer.isActive())

    def test_release_never_promotes_failed_unsubscribe_to_confirmed(self):
        self.start()
        self.assertFalse(self.source.release_session(self.sid))
        self.respond("stop", cleanup_verified=False)
        self.assertFalse(self.source.release_session(self.sid))
        self.now += 60
        self.source.tick()
        self.assertFalse(self.source.release_session(self.sid))
        self.assertFalse(self.source.metadata(self.sid)["cleanup_confirmed"])

    def test_release_during_preflight_ignores_late_callback(self):
        self.source.start_preflight()
        self.source.tick()
        self.assertTrue(self.source.release_session(self.sid))
        self.respond("preflight")
        self.assertIsNone(self.source.capability(self.sid))
        self.assertNotIn(self.sid, self.source._contexts)

    def test_scope_tracks_actual_first_bind_epoch_but_listener_generation_is_not_reconnection(self):
        self.preflight()
        scope0, generation = self.source.current_scope(self.sid)
        self.assertEqual(scope0.document_epoch, "0:1234567.5")
        self.controller._epochs[self.sid] = 1
        scope1, same_generation = self.source.current_scope(self.sid)
        self.assertEqual(scope1.document_epoch, "1:1234567.5")
        self.assertEqual(generation, same_generation)
        self.assertEqual(scope0.connection_epoch, scope1.connection_epoch)
        result = self.source.capability(self.sid)
        result["verified"] = False
        self.assertTrue(self.source.capability(self.sid)["verified"])

    def test_busy_start_records_rejection_without_reusing_preflight_as_start_result(self):
        from ui.reception_status_reporter import _fixed_state

        self.preflight()
        self.controller._epochs[self.sid] = 1
        with patch.dict(self.source._pending, {self.sid: object()}):
            self.assertFalse(self.source.start(self.sid, self.token))
            state = _fixed_state(self.source.metadata(self.sid))
            self.assertEqual(state["reason"], "PREFLIGHT_READY")
            self.assertEqual(state["start_rejection"], "SOURCE_START_BUSY")
        self.assertTrue(self.source.start(self.sid, self.token))
        self.assertNotIn("start_rejection", _fixed_state(self.source.metadata(self.sid)))

    def test_start_ack_baseline_precedes_original_v3_events_and_never_arms_controller(self):
        self.preflight()
        self.controller._epochs[self.sid] = 1
        scope, generation = self.source.current_scope(self.sid)
        scheduler = StoreDispatchScheduler(clock=lambda: self.now)
        scheduler.arm(scope, generation)
        order = []
        self.source.baseline.connect(lambda sid, token, value:
            (order.append("baseline"), scheduler.install_baseline(value)))
        self.source.event.connect(lambda sid, token, value:
            (order.append("event"), scheduler.observe(value)))
        self.assertTrue(self.source.start(self.sid, self.token))
        self.assertEqual(order, [])
        self.respond("start")
        self.assertEqual(order, ["baseline"])
        self.source.tick()
        self.respond("poll", last_sequence=12, events=[self.event_row("b2", 12, "B"), self.event_row("a1", 11)])
        self.assertEqual(order, ["baseline", "event", "event"])
        self.assertEqual(scheduler.metadata(scope)["queued"], 2)
        for sid, token, event in self.events:
            self.assertEqual((sid, token), (self.sid, self.token))
            self.assertEqual(event_delivery_contract(event), "owned_store_sdk_delivery_v3")
            self.assertEqual((event.history, event.automated_source, event.suppressed), (None, None, None))
            self.assertFalse(event.realtime_verified)
        self.controller.set_enabled.assert_not_called()

    def test_invalid_batch_is_atomic_and_cannot_publish_partial_qualified_events(self):
        self.start()
        self.source.tick()
        bad = self.event_row("foreign", 12)
        bad["shop_id"] = "foreign-shop"
        self.respond("poll", last_sequence=12, events=[self.event_row(), bad])
        self.assertEqual(self.events, [])
        self.assertEqual(self.source.metadata(self.sid)["phase"], "BLOCKED")
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])
        self.assertFalse(self.source.metadata(self.sid)["cleanup_done"])
        self.assertEqual(self.page.calls[-1][0], "stop")
        self.assertIsNone(self.source.capability(self.sid))

    def test_unverified_ack_cannot_baseline_or_recover_without_cleanup(self):
        self.preflight()
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start", handle_verified=False)
        self.assertEqual(self.baselines, [])
        self.assertFalse(self.source.start(self.sid, object()))
        self.assertFalse(self.source.dispose())
        self.respond("stop")
        self.assertTrue(self.source.dispose())
        self.assertTrue(self.source.metadata(self.sid)["cleanup_confirmed"])

    def test_stop_drops_late_poll_and_reentrant_stop_does_not_erase_cleanup_request(self):
        self.start()
        self.source.tick()
        late = self.page.calls[-1]
        self.source.status.connect(lambda sid, token, kind: self.source.stop(sid, token) if kind == "STOPPED" else None)
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.assertEqual(sum(c[0] == "stop" for c in self.page.calls), 1)
        late[2](self.result(late, last_sequence=11, events=[self.event_row()]))
        self.assertEqual(self.events, [])
        self.assertFalse(self.source.metadata(self.sid)["cleanup_done"])
        self.respond("stop", account_verified=False, source_verified=False)
        self.assertTrue(self.source.metadata(self.sid)["cleanup_confirmed"])

    def test_timeout_then_late_ack_cannot_arm_or_override_terminal_cleanup(self):
        self.preflight()
        self.source.start(self.sid, self.token)
        late = self.page.calls[-1]
        # Expire by passing the request budget instead of a fixed number: the
        # budget was widened from 8s to 20s because a loaded host stalls the
        # page for 14s, and a hard-coded advance silently stopped expiring.
        self.now += self.source.timeout + 1
        late[2](self.result(late))
        self.assertEqual(self.baselines, [])
        self.assertEqual(self.page.calls[-1][0], "stop")
        self.respond("stop")
        late[2](self.result(late))
        self.assertEqual(self.source.metadata(self.sid)["phase"], "BLOCKED")
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])
        self.assertTrue(self.source.metadata(self.sid)["cleanup_confirmed"])
        self.assertEqual(self.baselines, [])
        self.assertEqual(self.events, [])
        self.assertFalse(self.source.start(self.sid, object()))

    def test_first_timeout_boundary_is_logged_before_cleanup_replaces_public_state(self):
        self.start()
        self.source._trace = Mock()
        self.source.tick()
        # Expire by passing the request budget instead of a fixed number: the
        # budget was widened from 8s to 20s because a loaded host stalls the
        # page for 14s, and a hard-coded advance silently stopped expiring.
        self.now += self.source.timeout + 1
        self.source.tick()
        self.assertIn(unittest.mock.call(self.sid, 'REQUEST_FAILED', ' action=poll expired=True'),
                      self.source._trace.call_args_list)
        self.assertIn(unittest.mock.call(self.sid, 'RUN_RETIRED', ' cause=RECEIVE_RESULT_UNVERIFIED'),
                      self.source._trace.call_args_list)
        self.assertEqual(self.source.metadata(self.sid)["last_source_failure"], {
            "action": "poll", "check": "native_source_callback_timeout", "diagnostics": [],
        })

    def test_poll_expired_before_submission_reports_local_timeout(self):
        from ui import reception_store_source as source_module

        self.start()
        original = source_module.build_source_script

        def build_late(*args, **kwargs):
            if args[0] == "poll":
                self.now += self.source.timeout + 1
            return original(*args, **kwargs)

        with patch.object(source_module, "build_source_script", side_effect=build_late):
            self.source.tick()
        self.assertEqual([call[0] for call in self.page.calls], ["preflight", "start", "stop"])
        metadata = self.source.metadata(self.sid)
        self.assertTrue(metadata["receive_result_unverified"])
        self.assertEqual(metadata["last_source_failure"], {
            "action": "poll", "check": "native_source_request_not_submitted", "diagnostics": [],
        })

    def test_cache_busy_before_install_does_not_block_a_fresh_preflight(self):
        self.preflight()
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start", status="BLOCKED", source_verified=False, active=False,
                     subscription_installed=False, handle_verified=False,
                     start_acknowledged=False, loaded_id_exclusion_verified=False,
                     loaded_id_count=0, last_sequence=0, registration_cut=None,
                     start_inspection="owned-start-cache-not-installed-v1",
                     diagnostics=["INGRESS_CACHE_NOT_READY"])
        state = self.source.metadata(self.sid)
        self.assertFalse(state.get("receive_result_unverified", False))
        self.assertIs(state["cleanup_requires_binary"], False)
        self.assertEqual([call[0] for call in self.page.calls], ["preflight", "start"])
        self.assertFalse(self.baselines)
        self.source.tick()
        self.respond("preflight")
        new_token = object()
        self.assertTrue(self.source.start(self.sid, new_token))
        self.respond("start")
        self.assertEqual([row[1] for row in self.baselines], [new_token])

    def test_cache_busy_claim_with_a_subscription_does_not_lift_receive_protection(self):
        self.preflight()
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start", status="BLOCKED", start_inspection="owned-start-cache-not-installed-v1",
                     diagnostics=["INGRESS_CACHE_NOT_READY"])
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])
        self.assertEqual(self.page.calls[-1][0], "stop")
        self.assertFalse(self.baselines)

    def test_scope_change_after_start_ack_marks_receive_uncertain(self):
        # The guard above is narrow on purpose: once the subscription was
        # acknowledged, the page may already have consumed a batch, so retiring
        # it without a confirmed cleanup stays a receive ambiguity.
        from ui import reception_store_source as source_module
        for name in ("_PROCESS_RECEIVE_UNVERIFIED_SESSIONS", "_PROCESS_RECEIVE_UNVERIFIED_SHOPS"):
            guard = patch.object(source_module, name, set())
            guard.start(); self.addCleanup(guard.stop)
        self.start()
        ctx = self.source._contexts[self.sid]
        self.assertTrue(ctx.run.acknowledged)
        self.source._retire(self.sid, ctx, "SCOPE_CHANGED")
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])

    def test_receive_unverified_mark_ages_out_after_ttl(self):
        # A plain page navigation (loadStarted) bumps the identity epoch and
        # used to mark the shop for the rest of the process. After the TTL the
        # next preflight proves the rebuilt identity and the guard lifts.
        import time as _time
        from ui import reception_store_source as source_module
        env = patch.dict(os.environ, {"PDD_RECEIVE_UNVERIFIED_TTL_MINUTES": "10"})
        env.start(); self.addCleanup(env.stop)
        self.start()
        ctx = self.source._contexts[self.sid]
        self.source._retire(self.sid, ctx, "SCOPE_CHANGED")
        self.assertTrue(self.source._receive_result_unverified(self.sid))
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])
        source_module._PROCESS_RECEIVE_UNVERIFIED_AT[self.sid] = _time.time() - 11 * 60
        self.assertFalse(self.source._receive_result_unverified(self.sid))
        self.assertFalse(self.source._receive_result_unverified(self.sid))
        self.assertNotIn(self.sid, source_module._PROCESS_RECEIVE_UNVERIFIED_SESSIONS)
        self.assertNotIn(self.sid, source_module._PROCESS_RECEIVE_UNVERIFIED_AT)
        self.assertNotIn(("douyin", self.record["shop_id"]),
                          source_module._PROCESS_RECEIVE_UNVERIFIED_SHOPS)

    def test_receive_unverified_ttl_disabled_keeps_process_guard(self):
        import time as _time
        from ui import reception_store_source as source_module
        env = patch.dict(os.environ, {"PDD_RECEIVE_UNVERIFIED_TTL_MINUTES": "0"})
        env.start(); self.addCleanup(env.stop)
        self.start()
        ctx = self.source._contexts[self.sid]
        self.source._retire(self.sid, ctx, "SCOPE_CHANGED")
        source_module._PROCESS_RECEIVE_UNVERIFIED_AT[self.sid] = _time.time() - 999 * 60
        self.assertTrue(self.source._receive_result_unverified(self.sid))
        self.assertIn(self.sid, source_module._PROCESS_RECEIVE_UNVERIFIED_SESSIONS)

    def test_fresh_receive_unverified_mark_within_ttl_stays_blocked(self):
        import time as _time
        from ui import reception_store_source as source_module
        env = patch.dict(os.environ, {"PDD_RECEIVE_UNVERIFIED_TTL_MINUTES": "10"})
        env.start(); self.addCleanup(env.stop)
        self.start()
        ctx = self.source._contexts[self.sid]
        self.source._retire(self.sid, ctx, "SCOPE_CHANGED")
        source_module._PROCESS_RECEIVE_UNVERIFIED_AT[self.sid] = _time.time() - 60
        self.assertTrue(self.source._receive_result_unverified(self.sid))

    def test_receive_unverified_backoff_extends_ttl_across_lift_cycles(self):
        # 2026-11-14 准入循环退避：TTL 到期 lift 后准入预检再次失败、再次
        # 打标时，TTL 必须按连续失败周期延长——否则「页面波→打标→3 分钟
        # 到期→再打标」无限循环，店铺永远卡在接收待核验（观测到的实况）。
        import time as _time
        from ui import reception_store_source as source_module
        env = patch.dict(os.environ, {"PDD_RECEIVE_UNVERIFIED_TTL_MINUTES": "3"})
        env.start(); self.addCleanup(env.stop)
        self.start()
        ctx = self.source._contexts[self.sid]
        self.source._retire(self.sid, ctx, "SCOPE_CHANGED")
        self.assertEqual(source_module._PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS.get(self.sid), 1)
        source_module._PROCESS_RECEIVE_UNVERIFIED_AT[self.sid] = _time.time() - 4 * 60
        self.assertFalse(self.source._receive_result_unverified(self.sid))
        # 第二个失败周期：退避 TTL = 3min * 2 = 6min；4 分钟 < 6 分钟仍应
        # 保持守卫，7 分钟 > 6 分钟才 lift。
        self.source._mark_receive_unverified(self.sid, ctx)
        self.assertEqual(source_module._PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS.get(self.sid), 2)
        source_module._PROCESS_RECEIVE_UNVERIFIED_AT[self.sid] = _time.time() - 4 * 60
        self.assertTrue(self.source._receive_result_unverified(self.sid))
        source_module._PROCESS_RECEIVE_UNVERIFIED_AT[self.sid] = _time.time() - 7 * 60
        self.assertFalse(self.source._receive_result_unverified(self.sid))

    def test_receive_unverified_cause_reported_in_metadata(self):
        # 失败原因透出：metadata 必须携带打标原因码与打标时长——fleet_status
        # 才能看到「为什么卡在接收待核验」，不再只能靠 trace 日志逆向。
        self.start()
        ctx = self.source._contexts[self.sid]
        with patch("utils.logger_loguru.get_logger") as get_logger:
            self.source._retire(self.sid, ctx, "SCOPE_CHANGED")
            self.source._mark_receive_unverified(self.sid, ctx)
        incidents = [call.args for call in get_logger.return_value.warning.call_args_list
            if call.args and call.args[0].startswith("native_reception_receive_unverified ")]
        self.assertEqual(incidents, [("native_reception_receive_unverified pid={} platform={} cause={}",
                                     os.getpid(), "douyin", "RECEIVE_MARK_RETIRE")])
        meta = self.source.metadata(self.sid)
        self.assertTrue(meta["receive_result_unverified"])
        self.assertEqual(meta.get("receive_unverified_cause"), "RECEIVE_MARK_RETIRE")
        self.assertGreaterEqual(meta.get("receive_unverified_marked_seconds", -1), 0)
        self.source._lift_receive_unverified(self.sid, "TEST_LIFT")
        self.assertNotIn("receive_unverified_cause", self.source.metadata(self.sid))
        self.assertNotIn("receive_unverified_marked_seconds", self.source.metadata(self.sid))

    def test_receive_unverified_attempts_reset_on_scope_success(self):
        # scope 成功签发 = 页面身份+监听桥全部核验通过，退避计数清零；
        # 持新鲜身份证明的显式 lift 同样清零（证明成功即回基线）。
        from ui import reception_store_source as source_module
        self.start()
        ctx = self.source._contexts[self.sid]
        self.source._mark_receive_unverified(self.sid, ctx)
        self.assertEqual(source_module._PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS.get(self.sid), 1)
        # 内部 lift（TTL 到期同路径）保留计数；scope 签发成功后清零。
        self.source._lift_receive_unverified(self.sid, "TEST_LIFT")
        self.assertEqual(source_module._PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS.get(self.sid), 1)
        self.source.current_scope(self.sid)
        self.assertNotIn(self.sid, source_module._PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS)
        # 持新鲜身份证明的显式 lift 也清零。
        self.source._mark_receive_unverified(self.sid, ctx)
        self.source.lift_receive_unverified(self.sid, "IDENTITY_PROOF")
        self.assertNotIn(self.sid, source_module._PROCESS_RECEIVE_UNVERIFIED_ATTEMPTS)

    def test_rejected_response_trace_exports_only_known_validation_codes(self):
        self.start()
        self.source._trace = Mock()
        self.source.tick()
        self.respond('poll', diagnostics=['private customer text'])
        detail = repr(self.source._trace.call_args_list)
        self.assertIn('native_source_result_unverified', detail)
        self.assertNotIn('private customer text', detail)

    def test_registry_revocation_and_same_page_load_cannot_accept_old_private_frame(self):
        self.start()
        self.source.tick()
        late = self.page.calls[-1]
        with unittest.mock.patch.object(self.registry, "get", return_value={**self.record, "identity_verified": False}):
            late[2](self.result(late, last_sequence=11, events=[self.event_row()]))
        self.assertEqual(self.events, [])
        self.respond("stop")
        self.source.tick()
        self.respond("preflight")
        self.source.start(self.sid, object())
        next_ack = self.page.calls[-1]
        self.view.loadStarted.emit()
        next_ack[2](self.result(next_ack))
        self.assertEqual(len(self.baselines), 1)
        self.assertEqual(self.events, [])

    def test_epoch_or_profile_replacement_before_callback_retires_same_url_run(self):
        self.start()
        self.source.tick()
        self.controller._epochs[self.sid] += 1
        self.respond("poll", last_sequence=11, events=[self.event_row()])
        self.assertEqual(self.events, [])
        self.assertEqual(self.page.calls[-1][0], "stop")
        self.respond("stop")
        self.source.tick()
        self.respond("preflight")
        self.source.start(self.sid, object())
        self.browser.profile = SimpleNamespace(persistentStoragePath=lambda: self.record["profile_dir"])
        self.respond("start")
        self.assertEqual(len(self.baselines), 1)
        self.assertEqual(self.events, [])

    def test_cleanup_failure_is_terminal_unconfirmed_and_never_restarts(self):
        self.start()
        self.assertFalse(self.source.dispose())
        self.respond("stop", status="ERROR", cleanup_verified=False)
        self.assertTrue(self.source.dispose())
        state = self.source.metadata(self.sid)
        self.assertTrue(state["cleanup_done"])
        self.assertFalse(state["cleanup_confirmed"])
        self.assertTrue(state["receive_result_unverified"])
        self.assertEqual(state["reason"], "RECEIVE_RESULT_UNVERIFIED")
        self.assertFalse(self.source.start(self.sid, object()))

    def test_confirmed_off_then_preflight_requires_explicit_new_on_and_ignores_old_tokens(self):
        self.start()
        old_start = next(c for c in self.page.calls if c[0] == "start")
        old_scope, old_generation = self.source.current_scope(self.sid)
        self.source.tick()
        old_poll = self.page.calls[-1]
        # A poll left in flight on stop is receive-unknown and cannot rearm.
        # Finish a validated empty poll to test the clean-stop path instead.
        self.respond("poll")
        self.source.stop(self.sid, self.token)
        self.respond("stop")
        self.source.tick()
        self.respond("preflight")
        new_scope, new_generation = self.source.current_scope(self.sid)
        self.assertGreater(new_generation, old_generation)
        self.assertNotEqual(new_scope.connection_epoch, old_scope.connection_epoch)
        self.assertEqual(sum(c[0] == "start" for c in self.page.calls), 1)
        new_token = object()
        self.assertTrue(self.source.start(self.sid, new_token))
        self.respond("start")
        self.assertEqual(sum(c[0] == "start" for c in self.page.calls), 2)
        self.assertNotEqual(old_start[1]["ownerToken"], self.page.calls[-1][1]["ownerToken"])
        old_start[2](self.result(old_start))
        old_poll[2](self.result(old_poll, last_sequence=11, events=[self.event_row()]))
        self.assertEqual([row[1] for row in self.baselines], [self.token, new_token])
        self.assertEqual(self.events, [])
        self.assertFalse(self.source.stop(self.sid, self.token))
        self.source.tick()
        self.respond("poll", last_sequence=11, events=[self.event_row()])
        self.assertEqual(len(self.events), 1)
        self.assertIs(self.events[0][1], new_token)
        self.assertEqual(sum(c[0] == "start" for c in self.page.calls), 2)

    def test_stopping_with_inflight_poll_never_rearms_after_cleanup(self):
        self.start()
        self.source.tick()
        old_poll = self.page.calls[-1]
        self.assertEqual(old_poll[0], "poll")
        self.assertTrue(self.source.stop(self.sid, self.token))
        # 2026-11-25 良性撞车：poll 在飞 retire 不再打「接收结果未验证」标
        # （批次消息在页面会话中，全店扫描器兜底重新发现；原实现打标锁店
        # 3 分钟起步退避，多候选轮换的店每次聚焦切换都撞，积压消化被 TTL
        # 锁拖垮）。start 在飞的打标保留（订阅安装歧义真实存在）。
        self.assertFalse(self.source.metadata(self.sid).get("receive_result_unverified"))
        self.assertEqual(sum(call[0] == "stop" for call in self.page.calls), 1)
        self.respond("stop")
        self.assertTrue(self.source.metadata(self.sid)["cleanup_confirmed"])
        old_poll[2](self.result(old_poll, last_sequence=11, events=[self.event_row()]))
        self.assertEqual(self.events, [])
        self.assertTrue(self.source.metadata(self.sid)["cleanup_confirmed"])
        self.assertEqual(sum(call[0] == "stop" for call in self.page.calls), 1)
        # 无 TTL 锁：接收未验证标不再出现（回执丢弃后批次消息由扫描器
        # 兜底；restart 由编排层 release+preflight 重建，真机 fleet 验证）。
        self.assertFalse(self.source.metadata(self.sid).get("receive_result_unverified"))

    def test_cleanup_timeout_does_not_claim_unsubscribe_and_allows_final_page_destruction(self):
        self.start()
        self.assertFalse(self.source.dispose())
        # Expire by passing the request budget instead of a fixed number: the
        # budget was widened from 8s to 20s because a loaded host stalls the
        # page for 14s, and a hard-coded advance silently stopped expiring.
        self.now += self.source.timeout + 1
        self.source.tick()
        self.assertTrue(self.source.dispose())
        self.assertFalse(self.source.metadata(self.sid)["cleanup_confirmed"])
        self.respond("stop")  # old callback cannot upgrade the timed-out result
        self.assertFalse(self.source.metadata(self.sid)["cleanup_confirmed"])

    def test_baseline_synchronous_pause_and_dispose_reentry_never_emit_ready_or_events(self):
        self.preflight()
        self.source.baseline.connect(lambda sid, token, value: self.source.dispose())
        self.source.start(self.sid, self.token)
        self.respond("start")
        self.assertFalse(any(kind == "READY" for _, _, kind in self.statuses))
        self.assertFalse(self.source.start(self.sid, object()))
        self.respond("stop")
        self.assertEqual(self.source.metadata(self.sid)["phase"], "STOPPED")

    def test_normal_poll_reuses_same_handle_cut_and_lease_no_resubscription_or_raw_metadata(self):
        self.start()
        for _ in range(2):
            self.source.tick()
            self.respond("poll", pending_count=1, diagnostics=["INGRESS_JOIN_PENDING"])
        self.assertEqual([c[0] for c in self.page.calls], ["preflight", "start", "poll", "poll"])
        self.assertEqual({c[1]["ownerToken"] for c in self.page.calls}, {self.page.calls[0][1]["ownerToken"]})
        self.assertTrue(all(c[1]["durationMs"] == 30000 for c in self.page.calls))
        metadata = json.dumps(self.source.metadata(self.sid))
        for private in (self.sid, "official-shop", "official-operator", "1234567.5", self.page.calls[0][1]["ownerToken"], "https://"):
            self.assertNotIn(private, metadata)
        self.assertEqual(len(self.baselines), 1)

    def test_identity_proof_requires_fresh_successful_poll_of_current_run(self):
        self.start()
        self.assertFalse(self.source.has_fresh_account_poll(self.sid, self.now))
        self.source.tick()
        poll_started = self.now
        self.now += 2
        self.respond("poll")
        self.assertTrue(self.source.has_fresh_account_poll(self.sid, poll_started - 1))
        self.assertFalse(self.source.has_fresh_account_poll(self.sid, poll_started + 1))
        self.host._identity_epochs[self.sid] += 1
        self.assertFalse(self.source.has_fresh_account_poll(self.sid, poll_started - 1))

    def test_expired_or_rejected_poll_cannot_vouch_for_account(self):
        self.start()
        self.source.tick()
        started = self.now
        self.respond("poll")
        self.now += 4
        self.assertFalse(self.source.has_fresh_account_poll(self.sid, started - 1))
        self.source.tick()
        self.respond("poll", account_verified=False)
        self.assertFalse(self.source.has_fresh_account_poll(self.sid, self.now - 1))

    def test_pending_native_start_is_not_verified_until_the_exact_callback(self):
        self.preflight()
        self.controller._epochs[self.sid] = 1
        sent = self.now
        self.assertTrue(self.source.start(self.sid, self.token))
        self.now += 5
        self.assertEqual(self.source.startup_account_observation(self.sid, sent - 1),
                         ('PENDING', self.token, self.source.timeout - 5))
        # A probe issued after this request can wait for it, but cannot
        # treat its earlier identity read as new verification.
        self.assertEqual(self.source.startup_account_observation(self.sid, sent + 1),
                         ('PENDING', self.token, self.source.timeout - 5))
        self.assertIsNone(self.source.startup_account_observation(self.sid, self.now + 1))
        self.assertIsNone(self.source.startup_account_observation(self.sid, sent, object()))
        self.assertFalse(self.source.has_fresh_account_poll(self.sid, sent))
        request = self.source._pending[self.sid]
        request.submitted = False
        self.assertIsNone(self.source.startup_account_observation(self.sid, sent))
        request.submitted = True

        self.respond("start")
        self.assertEqual(self.source.startup_account_observation(self.sid, sent, self.token),
                         ('VERIFIED', self.token, 0.))
        self.assertIsNone(self.source.startup_account_observation(self.sid, sent + 1, self.token))
        self.assertFalse(self.source.has_fresh_account_poll(self.sid, sent))
        self.host._identity_epochs[self.sid] += 1
        self.assertIsNone(self.source.startup_account_observation(self.sid, sent, self.token))

    def test_timed_out_native_start_never_confirms_a_late_registration(self):
        self.preflight()
        self.controller._epochs[self.sid] = 1
        sent = self.now
        self.assertTrue(self.source.start(self.sid, self.token))
        self.now += self.source.timeout
        self.assertIsNone(self.source.startup_account_observation(self.sid, sent))
        self.respond("start")
        self.assertIsNone(self.source.startup_account_observation(self.sid, sent))
        self.assertEqual(self.baselines, [])

    def test_identity_timeout_clean_stop_keeps_normal_preflight_available(self):
        self.start()
        self.source.tick()
        self.respond("poll", last_sequence=11, events=[self.event_row()])
        scope, _generation = self.source.current_scope(self.sid)
        self.assertTrue(self.source.expect_identity_timeout_stop(self.sid, scope))
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.host.account_states[self.sid] = "unverified"
        self.respond("stop", last_sequence=11)
        state = self.source.metadata(self.sid)
        self.assertTrue(state["cleanup_confirmed"])
        self.assertFalse(state.get("receive_result_unverified", False))
        self.assertIsNone(self.source.capability(self.sid))
        self.host.account_states[self.sid] = "verified"
        self.source.tick()
        self.assertEqual(self.page.calls[-1][0], "preflight")
        self.respond("preflight")
        self.assertEqual(self.source.capability(self.sid), SOURCE_CAPABILITY_V3)

    def test_identity_timeout_stop_with_a_gap_keeps_receive_guard(self):
        self.start()
        self.source.tick()
        self.respond("poll", last_sequence=12, events=[self.event_row(sequence=12)])
        scope, _generation = self.source.current_scope(self.sid)
        self.assertTrue(self.source.expect_identity_timeout_stop(self.sid, scope))
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.host.account_states[self.sid] = "unverified"
        with patch.object(self.source, "_log_identity_timeout_stop") as log:
            self.respond("stop", last_sequence=12)
        log.assert_called_once_with("douyin", "handoff_sequence_unverified", False)
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])

    def test_expired_or_unknown_sequence_conflict_never_restarts_or_emits_second_partial_batch(self):
        self.start()
        self.source.tick()
        self.respond("poll", last_sequence=11, events=[self.event_row()])
        self.assertEqual(len(self.events), 1)
        self.source.tick()
        self.respond("poll", last_sequence=11, events=[self.event_row("different-id")])
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.page.calls[-1][0], "stop")

    def test_builder_projects_unknown_members_and_diagnostics_before_private_bridge(self):
        script = build_source_script("preflight", "shop", "operator", "a" * 32,
            reader_source="function(){return null;}", account_script="({})")
        self.assertIn("cfg.documentEpoch=String(performance.timeOrigin)", script)
        self.assertIn("getOwnPropertyDescriptor", script)
        self.assertIn("'INGRESS_READ_FAILED'", script)
        self.assertNotIn("JSON.stringify(r)", script)
        with self.assertRaises(ValueError):
            build_source_script("start", "shop", "operator", "a" * 32)

    @unittest.skipUnless(shutil.which("node"), "Node required for actual producer/bridge fixture")
    def test_actual_js_producer_projection_and_qt_actor_deliver_only_v3_private_refs(self):
        from tests.test_reception_douyin_native_ingress import HARNESS, SOURCE
        self.source.start_preflight()
        self.source.tick()
        cfg = self.page.calls[-1][1]
        # The producer receives an unknown private member; the real bridge
        # must discard it before IPC, even though its own payload is private.
        wrapped = "function(action,cfg,readAccount){const r=(" + SOURCE + ")(action,cfg,readAccount);" \
            "r.unknown_private='PRIVATE_BRIDGE_FIELD';for(const e of r.events)e.unknown_private='PRIVATE_EVENT_FIELD';return r;}"
        scripts = {action: build_source_script(action, self.record["shop_id"], self.record["user_id"],
            cfg["ownerToken"], None if action == "preflight" else "1700000000000",
            reader_source=wrapped, account_script="account()") for action in ("preflight", "start", "poll", "stop")}
        harness = HARNESS.replace("const run=eval(p.source),results=[];",
            "const run=(action,_cfg,_account)=>eval(p.scripts[action]),results=[];")
        harness = harness.replace("const shop='OFFICIAL_SHOP',operator='OFFICIAL_OPERATOR'",
            "const shop=" + json.dumps(self.record["shop_id"]) + ",operator=" + json.dumps(self.record["user_id"]))
        result = subprocess.run([shutil.which("node"), "-e", harness], input=json.dumps({"scripts": scripts,
            "steps": [{"action": "preflight"}, {"action": "start"}, {"kind": "callback"},
                {"kind": "model"}, {"action": "poll"}, {"action": "stop"}]}),
            capture_output=True, encoding="utf-8", timeout=15, check=True)
        self.assertNotIn("PRIVATE_", result.stdout)
        data = json.loads(result.stdout)
        self.assertEqual((data["getters"], data["business"], data["subscribeCalls"], data["unsubscribeCalls"]), (0, 0, 1, 1))
        self.page.calls[-1][2](data["results"][0])
        self.assertEqual(self.source.capability(self.sid), SOURCE_CAPABILITY_V3)
        self.source.start(self.sid, self.token)
        self.page.calls[-1][2](data["results"][1])
        self.source.tick()
        self.page.calls[-1][2](data["results"][2])
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0][2].message.message_id, "OFFICIAL_MESSAGE_NEW")
        self.assertIsNone(self.events[0][2].history)
        self.assertIsNone(self.events[0][2].automated_source)
        self.source.stop(self.sid, self.token)
        self.page.calls[-1][2](data["results"][3])
        self.assertTrue(self.source.metadata(self.sid)["cleanup_confirmed"])
        self.controller.set_enabled.assert_not_called()

    def test_expired_listener_and_malformed_strict_flags_cannot_silently_resubscribe(self):
        self.start()
        self.source.tick()
        self.respond("poll", status="EXPIRED", active=False, cleanup_reason="expired", cleanup_verified=True)
        self.assertEqual(len(self.baselines), 1)
        self.assertEqual(self.events, [])
        self.assertEqual(self.page.calls[-1][0], "stop")
        self.assertEqual(sum(c[0] == "start" for c in self.page.calls), 1)
        self.respond("stop")
        self.source.tick()
        self.respond("preflight", account_verified=1)
        self.assertIsNone(self.source.capability(self.sid))
        self.assertEqual(sum(c[0] == "start" for c in self.page.calls), 1)



    def test_start_callback_ambiguity_retries_without_receive_mark(self):
        """2026-11-25 新店积压启动竞态（良性）：start 返回 INGRESS_START_
        CALLBACK_UNVERIFIED（订阅安装窗口期撞消息回调，JS 主动 close BLOCKED）
        → 不打「接收结果未验证」标（原实现打标后店铺级封锁 TTL 3→30 分钟
        退避，积压消息多的新店每次安装窗口都撞、永不接管），走标准失败
        重试：retire 由 REQUEST 编排层重新拉起，随后 start 可立即成功。"""
        self.preflight()
        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start", status="BLOCKED", active=False,
                     diagnostics=["INGRESS_START_CALLBACK_UNVERIFIED"],
                     cleanup_reason="invalid_state")
        self.assertEqual(self.baselines, [])
        self.assertFalse(self.source._receive_result_unverified(self.sid))
        # retire 已发生（REQUEST 编排层/fleet 状态机据此重新 preflight→start
        # 拉起——restart 链路由真机 fleet 验证，测试只锁「不打标」语义）。
        self.assertEqual(self.source.states.get(self.sid, {}).get("reason"), "REQUEST_FAILED")

    def test_cleanup_can_recover_without_clearing_receive_unknown(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.assertEqual(len(self.baselines), 1)
        # Transient page fault: the identity epoch advances -> owned mismatch
        # -> retire; the page then does not answer the stop (cleanup unconfirmed).
        self.host._identity_epochs[self.sid] = 2
        self.source.tick()
        self.respond("stop", cleanup_verified=False)
        self.assertIn(self.sid, self.source._blocked)
        self.assertEqual(self.source.states[self.sid]["phase"], "STOPPED")
        self.assertEqual(self.source.states[self.sid]["reason"], "CLEANUP_UNCONFIRMED")
        self.assertIsNone(self.source.capability(self.sid))
        # A successful cleanup can unblock the page, but cannot prove that
        # messages were not lost while the old page scope changed.
        self.now += 10.0
        self.source.tick()
        self.respond("stop")
        self.now += 10.0
        self.source.tick()
        self.assertNotIn(self.sid, self.source._blocked)
        # A fresh context was rebuilt in the same tick (old run cleared);
        # preflight re-arms it to READY and restores the capability.
        ctx = self.source._contexts.get(self.sid)
        self.assertIsNotNone(ctx)
        self.assertIsNone(ctx.run)
        self.respond("preflight")
        self.assertIsNone(self.source.capability(self.sid))
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])
        self.assertEqual(self.source.metadata(self.sid)["reason"], "RECEIVE_RESULT_UNVERIFIED")
        self.assertFalse(self.source.start(self.sid, object()))
class OwnedNativeStorePinduoduoSourceTests(unittest.TestCase):
    """Pinduoduo embedded-page delivery: same lifecycle, PDD contract/source."""

    def test_pdd_release_requires_stop_ack_and_never_restarts(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.assertFalse(self.source.release_session(self.sid))
        self.respond("stop")
        self.assertTrue(self.source.release_session(self.sid))
        self.now += 60
        count = len(self.page.calls)
        self.source.tick()
        self.assertEqual(len(self.page.calls), count)
        self.assertIsNone(self.source.capability(self.sid))
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["native-source-tests"])

    def setUp(self):
        from ui import reception_store_source as source_module
        for name in ("_PROCESS_RECEIVE_UNVERIFIED_SESSIONS", "_PROCESS_RECEIVE_UNVERIFIED_SHOPS"):
            patcher = patch.object(source_module, name, set())
            patcher.start()
            self.addCleanup(patcher.stop)
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        record = self.registry.create("pinduoduo", "Synthetic pdd store")
        self.sid = record["session_id"]
        self.registry.bind_verified_identity(self.sid, {"success": True, "platform": "pinduoduo",
            "shop_id": "348438542", "user_id": "185083077"})
        self.record = self.registry.get(self.sid)
        self.profile = SimpleNamespace(persistentStoragePath=lambda: self.record["profile_dir"])
        self.page = Page(self.profile)
        self.view = View(self.page)
        self.view.current_url = "https://mms.pinduoduo.com/chat-merchant/index.html#/"
        self.browser = SimpleNamespace(profile=self.profile, view=self.view, session=self.record,
            current_route_kind="chat_url", _disposed=False)
        self.host = QWidget()
        self.host._disposed = self.host._host_lock_failed = False
        self.host._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.host.registry, self.host.browsers = self.registry, {self.sid: self.browser}
        self.host.page_states = {self.sid: ("ready", "")}
        self.host.account_states = {self.sid: "verified"}
        self.host._identity_epochs = {self.sid: 1}
        self.controller = SimpleNamespace(host=self.host, _epochs={self.sid: 0}, is_enabled=lambda sid: False,
            set_enabled=Mock())
        self.now = 1000.0
        # Injected reader/account override both platforms; the per-platform
        # reader JS/account expression defaults are exercised by the node test.
        self.source = OwnedNativeStoreSource(self.host, clock=lambda: self.now, platforms=("pinduoduo",),
            reader_source="function(action,cfg,readAccount){return null;}", account_script="({})")
        self.source.bind_controller(self.controller)
        self.baselines, self.events, self.statuses = [], [], []
        self.source.baseline.connect(lambda *args: self.baselines.append(args))
        self.source.event.connect(lambda *args: self.events.append(args))
        self.source.status.connect(lambda *args: self.statuses.append(args))
        self.token = object()

    def tearDown(self):
        self.source.dispose()
        pending = self.source._pending.get(self.sid)
        if pending is not None and pending.action == "stop":
            self.respond("stop")
        self.host._disposed = True
        self.host.close()
        self.host.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def result(self, call, **changes):
        action, cfg = call[:2]
        subscribed = action in {"start", "poll", "stop"}
        raw = {"schema_version": 1, "platform": "pinduoduo", "source": "pdd_native_delivery",
            "delivery_contract": PDD_NATIVE_DELIVERY_CONTRACT, "private_payload": True, "readonly": True,
            "text_exported": False, "can_send": False, "action": action,
            "status": {"preflight": "READY", "start": "STARTED", "poll": "ACTIVE", "stop": "STOPPED"}[action],
            "owner_token": cfg["ownerToken"], "document_epoch": cfg["documentEpoch"] or "1234567.5",
            "account_verified": True, "source_verified": True, "document_matches": True,
            "subscription_installed": subscribed, "handle_verified": subscribed,
            "unsubscribe_called": action == "stop", "cleanup_verified": action == "stop",
            "start_acknowledged": subscribed, "loaded_id_exclusion_verified": subscribed,
            "loaded_id_count": 3 if subscribed else 0,
            "registration_cut": 10 if subscribed else None, "last_sequence": 10 if subscribed else 0,
            "pending_count": 0, "events": [], "diagnostics": [],
            "active": action in {"start", "poll"}, "cleanup_reason": "explicit_stop" if action == "stop" else
                "none" if subscribed else "not_started"}
        raw.update(changes)
        if action == "poll":
            # 与服务端 _PANEL_POLL_FIELDS 同步：拼多多 poll 投影含官方待回复
            # 面板观测字段，测试 raw 直接进 set(raw)==expected_header 精确校验，
            # 缺字段会被判为不可核验并使 poll 失败。
            for key in ("panel_candidates", "panel_known", "panel_verified", "panel_busy"):
                raw.setdefault(key, 0)
            raw.setdefault("panel_diag", "")
            raw.setdefault("panel_coverage", None)
        return raw

    def respond(self, action, **changes):
        call = next(c for c in reversed(self.page.calls) if c[0] == action)
        raw = self.result(call, **changes)
        call[2](raw)
        return raw

    def event_row(self, message="new-a", sequence=11, buyer="A"):
        row = {"shop_id": self.record["shop_id"], "buyer_id": "buyer-" + buyer,
               "conversation_id": "conversation-" + buyer, "message_id": message,
               "seq": sequence}
        # 2026-11-26：PDD reader 事件带 official_pending 标记（官方面板
        # 候选 '1'、实时送达 '0'），事件键按平台精确校验。
        if self.record.get("platform") == "pinduoduo":
            row["official_pending"] = "0"
        return row

    def test_activity_hold_released_once_on_result_and_timeout(self):
        for expired in (False, True):
            with self.subTest(expired=expired):
                release = Mock()
                with patch('ui.reception_native_input.hold_owned_page_active', return_value=release) as hold:
                    self.source.start_preflight()
                    self.source.tick()
                    request = self.source._pending[self.sid]
                    hold.assert_called_once_with(self.page)
                    if expired:
                        self.now = request.deadline + 1
                        self.source._expire_request(self.sid, request)
                    else:
                        self.respond('preflight')
                    self.source._drop_request(self.sid, request)
                    release.assert_called_once_with()
                # Retire the successful preflight so the next iteration owns
                # a distinct request; no platform operation is performed.
                ctx = self.source._contexts.get(self.sid)
                if ctx is not None:
                    self.source._retire(self.sid, ctx, 'STOP_REQUESTED')

    def test_preflight_is_readonly_and_exposes_pdd_capability(self):
        self.assertIsNone(self.source.capability(self.sid))
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.assertEqual(self.source.capability(self.sid), SOURCE_CAPABILITY_PDD)
        self.assertEqual(self.baselines + self.events + self.statuses, [])

    def test_proven_uninstalled_start_rechecks_page_and_recovers_without_receive_hold(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start", status="BLOCKED", start_inspection="owned-pdd-list-not-installed-v1",
                     source_verified=False, subscription_installed=False, handle_verified=False,
                     start_acknowledged=False, loaded_id_exclusion_verified=False, active=False,
                     loaded_id_count=0, registration_cut=None, last_sequence=0,
                     diagnostics=["INGRESS_SOURCE_UNVERIFIED"], cleanup_reason="not_started")
        state = self.source.metadata(self.sid)
        self.assertFalse(state.get("receive_result_unverified", False))
        self.assertEqual(state["last_source_failure"]["check"], "native_source_list_wait_before_install")
        self.assertEqual([call[0] for call in self.page.calls], ["preflight", "start"])
        self.assertEqual(self.baselines, [])
        self.assertIsNone(self.source.capability(self.sid))

        self.source.tick()
        self.respond("preflight")
        next_token = object()
        self.assertTrue(self.source.start(self.sid, next_token))
        self.respond("start", start_inspection=None)
        self.assertEqual(self.source.metadata(self.sid)["phase"], "ACTIVE")
        self.assertEqual(len(self.baselines), 1)
        self.assertIs(self.baselines[0][1], next_token)

    def test_uninstalled_inspection_with_subscription_claim_keeps_receive_hold(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start", status="BLOCKED", start_inspection="owned-pdd-list-not-installed-v1",
                     diagnostics=["INGRESS_SOURCE_UNVERIFIED"], cleanup_reason="not_started")
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])
        self.assertEqual(self.baselines, [])
        self.assertIn("stop", [call[0] for call in self.page.calls])

    def test_scope_changed_unconfirmed_stop_stays_blocked_after_cooldown(self):
        # A later preflight cannot prove that a failed stop retained every
        # message; keep the receive warning even after the cooldown.
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.assertEqual(self.source.metadata(self.sid)["phase"], "ACTIVE")
        # The page identity epoch advances 1 -> 2 (the SCOPE_CHANGED trace).
        self.host._identity_epochs[self.sid] = 2
        self.source.tick()
        self.assertEqual(self.source.metadata(self.sid)["phase"], "BLOCKED")
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])
        self.respond("stop", status="ERROR", cleanup_verified=False)
        state = self.source.metadata(self.sid)
        self.assertEqual(state["reason"], "RECEIVE_RESULT_UNVERIFIED")
        self.assertTrue(state["receive_result_unverified"])
        self.assertTrue(self.source._contexts[self.sid].retire_reason, "SCOPE_CHANGED")
        # Before the cooldown the blocked context is kept (no rebuild yet).
        self.source.tick()
        self.assertTrue(self.sid in self.source._contexts)
        # Cooldown and a fresh tick must not silently clear the warning.
        self.now += 6.0
        self.source.tick()
        self.source.tick()
        self.assertIsNone(self.source.capability(self.sid))
        self.assertEqual(self.source.metadata(self.sid)["phase"], "BLOCKED")
        self.assertEqual(self.source.metadata(self.sid)["reason"], "RECEIVE_RESULT_UNVERIFIED")
        self.assertFalse(self.source.start(self.sid, object()))

    def test_start_baseline_and_poll_events_use_pdd_contract(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.controller._epochs[self.sid] = 1
        scope, generation = self.source.current_scope(self.sid)
        scheduler = StoreDispatchScheduler(clock=lambda: self.now)
        scheduler.arm(scope, generation)
        self.source.baseline.connect(lambda sid, token, value: scheduler.install_baseline(value))
        self.source.event.connect(lambda sid, token, value: scheduler.observe(value))
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.assertEqual(len(self.baselines), 1)
        self.assertEqual(self.baselines[0][2].delivery_contract, PDD_NATIVE_DELIVERY_CONTRACT)
        self.source.tick()
        self.respond("poll", last_sequence=12, events=[self.event_row("b2", 12, "B")])
        self.assertTrue(self.source.has_fresh_account_poll(self.sid, self.now))
        self.assertEqual(len(self.events), 1)
        sid, token, event = self.events[0]
        self.assertEqual(event.source, PDD_NATIVE_EVENT_SOURCE)
        self.assertEqual(event.delivery_contract, PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertFalse(event.sdk_delivery_verified)
        self.assertTrue(event.protocol_buyer_verified)
        self.assertTrue(event.loaded_id_exclusion_verified)
        self.assertEqual(event_delivery_contract(event), PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(scheduler.metadata(scope)["queued"], 1)

    def test_pdd_identity_timeout_requires_pre_cleanup_queue_inspection(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.source.tick()
        self.respond("poll", last_sequence=11, events=[self.event_row()])
        scope, _generation = self.source.current_scope(self.sid)
        self.assertTrue(self.source.expect_identity_timeout_stop(self.sid, scope))
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.host.account_states[self.sid] = "unverified"
        self.respond("stop", last_sequence=11, stop_inspection="owned-pdd-idle-stop-v1")
        self.assertFalse(self.source.metadata(self.sid).get("receive_result_unverified", False))

    def test_pdd_idle_stop_cannot_clear_an_export_that_never_arrived(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.source.tick()
        scope, _generation = self.source.current_scope(self.sid)
        self.assertTrue(self.source.expect_identity_timeout_stop(self.sid, scope))
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.host.account_states[self.sid] = "unverified"
        with patch.object(self.source, "_log_identity_timeout_stop") as log:
            self.respond("stop", last_sequence=11, stop_inspection="owned-pdd-idle-stop-v1")
        log.assert_called_once_with("pinduoduo", "handoff_sequence_unverified", False)
        self.assertEqual(self.events, [])
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])

    def test_pdd_identity_timeout_can_rescan_after_cancelling_panel_query(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.source.tick()
        scope, _ = self.source.current_scope(self.sid)
        self.assertTrue(self.source.expect_identity_timeout_stop(self.sid, scope))
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.assertIs(self.page.calls[-1][1]["cancelPanelReadOnIdentityStop"], True)
        self.host.account_states[self.sid] = "unverified"
        with patch.object(self.source, "_log_identity_timeout_stop") as log:
            self.respond("stop", stop_inspection="owned-pdd-panel-read-cancelled-stop-v1")
        log.assert_called_once_with("pinduoduo", None, True)
        self.assertTrue(self.source.metadata(self.sid)["cleanup_confirmed"])
        self.assertFalse(self.source.metadata(self.sid).get("receive_result_unverified", False))
        self.assertEqual(self.events, [])

        self.host.account_states[self.sid] = "verified"
        self.source.tick()
        self.respond("preflight")
        self.assertTrue(self.source.start(self.sid, object()))

    def test_pdd_panel_cancellation_cannot_prove_an_unexported_sequence(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.source.tick()
        scope, _ = self.source.current_scope(self.sid)
        self.assertTrue(self.source.expect_identity_timeout_stop(self.sid, scope))
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.host.account_states[self.sid] = "unverified"
        self.respond("stop", last_sequence=11, stop_inspection="owned-pdd-panel-read-cancelled-stop-v1")
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])

    def test_pdd_contiguous_handoffs_outlive_source_tracking_budget(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        total = 4112
        for first in range(11, 11 + total, 16):
            batch = [self.event_row(f"message-{seq}", seq) for seq in range(first, first + 16)]
            self.now += 1
            self.source.tick()
            self.respond("poll", last_sequence=first + 15, events=batch)

        state = self.source.metadata(self.sid)
        self.assertEqual(len(self.events), total)
        self.assertEqual(state["delivered_events"], total)
        self.assertEqual(state["phase"], "ACTIVE")
        self.assertLessEqual(len(self.source._contexts[self.sid].run.delivered), 4096)
        # A replay from outside the retained sequence window must never emit.
        self.now += 1
        self.source.tick()
        self.respond("poll", last_sequence=total + 10, events=[self.event_row("message-11", 11)])
        self.assertEqual(len(self.events), total)
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])

    def test_pdd_legacy_zero_pending_stop_cannot_waive_receive_guard(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        scope, _generation = self.source.current_scope(self.sid)
        self.assertTrue(self.source.expect_identity_timeout_stop(self.sid, scope))
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.host.account_states[self.sid] = "unverified"
        self.respond("stop", pending_count=0)
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])

    def test_pdd_identity_timeout_reports_busy_inspection_but_does_not_lift_guard(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        scope, _generation = self.source.current_scope(self.sid)
        self.assertTrue(self.source.expect_identity_timeout_stop(self.sid, scope))
        self.assertTrue(self.source.stop(self.sid, self.token))
        self.host.account_states[self.sid] = "unverified"
        with patch.object(self.source, "_log_identity_timeout_stop") as log:
            self.respond("stop", stop_inspection="pdd-stop-panel-pending-v1")
        log.assert_called_once_with("pinduoduo", "renderer_panel_pending", False)
        self.assertTrue(self.source.metadata(self.sid)["cleanup_confirmed"])
        self.assertTrue(self.source.metadata(self.sid)["receive_result_unverified"])

    def test_pdd_poll_accepts_reader_backlog_without_relaxing_event_validation(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.controller._epochs[self.sid] = 1
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.source.tick()
        self.respond("poll", pending_count=48, last_sequence=74,
                     events=[self.event_row(sequence=11)])
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.source.metadata(self.sid)["phase"], "ACTIVE")
        self.source.tick()
        self.respond("poll", pending_count=257, last_sequence=75,
                     events=[self.event_row(message="too-many", sequence=75)])
        self.assertEqual(len(self.events), 1)
        self.respond("stop")
        state = self.source.metadata(self.sid)
        self.assertTrue(state["receive_result_unverified"])
        self.assertEqual(state["last_source_failure"], {"action": "poll",
            "check": "native_source_result_unverified", "diagnostics": []})

    def test_pdd_complete_panel_coverage_is_private_and_owned_by_current_run(self):
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.controller._epochs[self.sid] = 1
        scope, _ = self.source.current_scope(self.sid)
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        self.source.tick()
        cutoff = int((time.time() - 30) * 1000)
        self.respond("poll", panel_diag="PANEL_SAMPLE_CURRENT", panel_coverage=json.dumps([cutoff, ["123"]]))
        self.assertEqual(self.source.pending_panel_coverage(self.sid), (scope, cutoff / 1000, ("123",)))
        self.assertNotIn("panel_coverage", self.source.metadata(self.sid))
        self.controller._epochs[self.sid] += 1
        self.assertIsNone(self.source.pending_panel_coverage(self.sid))

    def test_pdd_official_panel_candidate_carries_official_kind(self):
        """2026-11-26 全平台统一：PDD 官方 unreply 面板候选（official_pending
        ='1'）在 Python 侧标记 kind=official_unreply_panel，使调度器焦点
        校验给予与抖音 pending 快照相同的官方提示权威豁免；实时送达
        （'0'）保持普通 kind；非法标记值拒绝整帧。"""
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.controller._epochs[self.sid] = 1
        scope, generation = self.source.current_scope(self.sid)
        scheduler = StoreDispatchScheduler(clock=lambda: self.now)
        scheduler.arm(scope, generation)
        self.source.baseline.connect(lambda sid, token, value: scheduler.install_baseline(value))
        self.source.event.connect(lambda sid, token, value: scheduler.observe(value))
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        panel_row = dict(self.event_row("b2", 12, "B"), official_pending="1")
        self.source.tick()
        self.respond("poll", last_sequence=12, events=[panel_row])
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0][2].kind, "official_unreply_panel")
        self.source.tick()
        review_row = dict(self.event_row("review-card", 13, "B"), official_pending="consultation_review")
        self.respond("poll", last_sequence=13, events=[review_row])
        self.assertEqual(len(self.events), 2)
        self.assertEqual(self.events[-1][2].kind, PDD_CONSULTATION_REVIEW_KIND)
        self.assertEqual(scheduler.metadata(scope)["queued"], 1)
        self.source.tick()
        recovered = dict(self.event_row("same-source", 14, "B"), official_pending="source_card_recovery")
        self.respond("poll", last_sequence=14, events=[recovered])
        self.assertEqual(len(self.events), 3)
        self.assertEqual(self.events[-1][2].kind, "official_unreply_panel")
        self.assertIs(self.events[-1][2].verified_source_card_history, True)
        self.source.tick()
        manual = dict(self.event_row("order-card", 15, "B"), conversation_id="buyer-B",
                      official_pending="order_confirmation_review")
        self.respond("poll", last_sequence=15, events=[manual])
        self.assertEqual(len(self.events), 4)
        self.assertEqual(self.events[-1][2].kind, PDD_ORDER_CONFIRMATION_REVIEW_KIND)
        self.assertIs(self.events[-1][2].verified_source_card_history, False)
        self.source.tick()
        image = dict(self.event_row("image-source", 16, "B"), conversation_id="buyer-B",
                     official_pending="image_tail_recovery")
        self.respond("poll", last_sequence=16, events=[image])
        self.assertEqual(len(self.events), 5)
        self.assertEqual(self.events[-1][2].kind, "official_unreply_panel")
        self.assertIs(self.events[-1][2].verified_buyer_image_tail, True)
        self.source.tick()
        silent_card = dict(self.event_row("silent-card", 17, "B"), conversation_id="buyer-B",
                           official_pending="silent_recommendation_review")
        self.respond("poll", last_sequence=17, events=[silent_card])
        self.assertEqual(len(self.events), 6)
        self.assertEqual(self.events[-1][2].kind, PDD_SILENT_RECOMMENDATION_REVIEW_KIND)
        # 非法标记值：整帧拒绝，不产生事件。
        self.source.tick()
        bad_row = dict(self.event_row("b3", 18, "B"), official_pending="2")
        self.respond("poll", last_sequence=18, events=[bad_row])
        self.assertEqual(len(self.events), 6)

    def test_legacy_pdd_reader_without_official_marker_still_accepted(self):
        """热更兼容：进程重启后已打开的页面仍运行旧 reader（5 键、无
        official_pending），事件必须照常通过（视为实时送达），不能整帧拒绝
        造成 SOURCE_OR_PAGE_NOT_READY 循环。"""
        self.source.start_preflight()
        self.source.tick()
        self.respond("preflight")
        self.controller._epochs[self.sid] = 1
        scope, generation = self.source.current_scope(self.sid)
        scheduler = StoreDispatchScheduler(clock=lambda: self.now)
        scheduler.arm(scope, generation)
        self.source.baseline.connect(lambda sid, token, value: scheduler.install_baseline(value))
        self.source.event.connect(lambda sid, token, value: scheduler.observe(value))
        self.assertTrue(self.source.start(self.sid, self.token))
        self.respond("start")
        legacy_row = self.event_row("b2", 12, "B")
        legacy_row.pop("official_pending", None)
        self.source.tick()
        self.respond("poll", last_sequence=12, events=[legacy_row])
        self.assertEqual(len(self.events), 1)
        self.assertEqual(self.events[0][2].kind, "")

    def test_wrong_raw_source_is_rejected(self):
        self.source.start_preflight()
        self.source.tick()
        # A reader that returns the douyin source on a pinduoduo session fails
        # _parse internally and retires the context (no exception escapes).
        self.respond("preflight", source="native_sdk_new_delivery")
        self.assertIsNone(self.source.capability(self.sid))

if __name__ == "__main__":
    unittest.main()
