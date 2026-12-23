"""Synthetic source/focus + real store scheduler/controller, no live profiles."""
import copy
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PyQt6.QtCore import QObject, pyqtSignal

from core.reception_store_dispatch import (StoreCohort, StoreFocusAnswer, StoreFocusProof, StoreInboundEvent,
    SDK_DELIVERY_CONTRACT)
from tests import test_reception_store_production as store_fixtures
from ui.reception_store_runtime import SOURCE_CAPABILITY, SOURCE_CAPABILITY_V2, SOURCE_CAPABILITY_V3, StoreReceptionRuntime


class SyntheticSource(QObject):
    baseline = pyqtSignal(str, object, object)
    event = pyqtSignal(str, object, object)
    status = pyqtSignal(str, object, object)

    def __init__(self, case):
        super().__init__(case.fixture.host)
        self.case, self.capabilities = case, copy.deepcopy(SOURCE_CAPABILITY)
        self.scopes = {case.fixture.sid: (case.scope, 1)}
        self.started, self.stopped = [], []
        self.dynamic_epochs = set()
        self.on_start = None
        self.stop_raises = False

    def capability(self, sid):
        return copy.deepcopy(self.capabilities)

    def current_scope(self, sid):
        scope, generation = self.scopes[sid]
        if sid in self.dynamic_epochs:
            scope = replace(scope, document_epoch=f"{self.case.controller._epochs.get(sid, 0)}:synthetic-document")
        return scope, generation

    def start(self, sid, token):
        self.started.append((sid, token))
        if self.on_start is not None:
            self.on_start(sid, token)
        else:
            self.emit_baseline(sid, token)
        return True

    def stop(self, sid, token):
        self.stopped.append((sid, token))
        self.status.emit(sid, token, "STOPPED")  # synchronous re-entry
        if self.stop_raises:
            raise RuntimeError("PRIVATE_SOURCE_ERROR_MUST_NOT_BE_LOGGED")

    def emit_baseline(self, sid, token):
        scope, generation = self.current_scope(sid)
        self.baseline.emit(sid, token, StoreCohort(scope, generation, self.case.fixture.now,
            (self.case.ref("history-A"), self.case.ref("history-B", "B")),
            source="verified_store_cohort", complete=True, message_identity_verified=True,
            association_verified=True, generation_verified=True))

    def emit_event(self, sid, token, name="new-a", target="A", **changes):
        scope, generation = self.current_scope(sid)
        event = StoreInboundEvent(scope, generation, self.case.ref(name, target), self.case.fixture.now,
            source="verified_realtime_event", realtime_verified=True, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True,
            direction="buyer", history=False, automated_source=False, suppressed=False)
        self.event.emit(sid, token, replace(event, **changes))


class SyntheticFocus:
    def __init__(self, case):
        self.case, self.requests, self.cancelled = case, [], []
        self.on_focus = None
        self.on_cancel = None

    def focus(self, request, callback):
        self.requests.append((request, callback))
        if self.on_focus:
            self.on_focus(request, callback)
        return True

    def cancel(self, request):
        self.cancelled.append(request)
        if self.on_cancel:
            self.on_cancel(request)

    def proof(self, request):
        return StoreFocusProof(request.event.scope, request.event.generation, request.event.message,
            self.case.fixture.now, account_verified=True, association_verified=True, page_ready=True,
            observation_complete=True, composer_empty=True, attachments_present=False, at_latest=True,
            is_unreplied=True, manual=False)

    def respond(self, index=-1, **changes):
        request, callback = self.requests[index]
        callback(replace(self.proof(request), **changes))


class SwitchableFocus(SyntheticFocus):
    """An explicit focus arm hook; False is a normal disable return value."""
    def __init__(self, case):
        super().__init__(case)
        self.enabled, self.switches = False, []
        self.enable_result, self.on_set = True, None
        self.raise_enable = self.raise_disable = False

    def set_enabled(self, sid, enabled):
        self.switches.append((sid, enabled))
        self.enabled = enabled is True and self.enable_result is True
        if self.on_set:
            self.on_set(sid, enabled)
        if (enabled and self.raise_enable) or (not enabled and self.raise_disable):
            raise RuntimeError("PRIVATE_FOCUS_LIFECYCLE_ERROR")
        return self.enable_result if enabled else False

    def focus(self, request, callback):
        if not self.enabled:
            return False
        return super().focus(request, callback)


class ReceptionStoreRuntimeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        store_fixtures.ReceptionStoreProductionTests.setUpClass()

    def setUp(self):
        self.case = store_fixtures.ReceptionStoreProductionTests(
            "test_two_customers_use_same_real_core_jve_and_transport_serially")
        self.case.setUp()
        self.addCleanup(self.case.doCleanups)
        self.fixture = self.case.fixture
        self.sid, self.scope = self.fixture.sid, self.case.scope
        self.controller, self.scheduler = self.case.controller, self.case.scheduler
        self.controller.set_enabled(self.sid, False)
        self.fixture.host._disposed = self.fixture.host._host_lock_failed = False
        self.fixture.host._host_lock = SimpleNamespace(isLocked=lambda: True)
        self.source, self.focus = SyntheticSource(self.case), SyntheticFocus(self.case)
        self.controller.scope_provider = self.source.current_scope
        self.runtime = StoreReceptionRuntime(self.fixture.host, scheduler=self.scheduler,
            controller=self.controller, source=self.source, focus_adapter=self.focus,
            clock=lambda: self.fixture.now, autostart=False)
        self.addCleanup(self.runtime.dispose)

    def emit_cut(self,sid,token):
        scope,generation=self.source.current_scope(sid)
        self.source.baseline.emit(sid,token,StoreCohort(scope,generation,self.fixture.now,
            source="verified_nonreplaying_registration_cut",generation_verified=True,
            baseline_kind="nonreplaying_registration_cut",registration_sequence=10))

    def test_controller_pause_snapshot_keeps_first_terminal_signal(self):
        from ui.reception_status_reporter import _fixed_state

        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        self.runtime._controller_status(self.sid, "ERROR", "private-detail")
        self.runtime._controller_status(self.sid, "PAUSED", "cleanup")
        state = _fixed_state(self.runtime.metadata(self.sid))

        self.assertEqual(state["reason"], "CONTROLLER_PAUSED")
        self.assertEqual(state["controller_pause_signal"], "ERROR")
        self.assertNotIn("private-detail", repr(state))
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        self.assertNotIn("controller_pause_signal", _fixed_state(self.runtime.metadata(self.sid)))

    def test_recheck_records_fixed_failure_without_exception_payload(self):
        self.assertTrue(self.runtime.enable(self.sid, True)['ready'])
        run = self.runtime._runs[self.sid]
        with patch.object(self.runtime, '_capture', side_effect=ValueError('store_runtime_page_unverified')):
            self.assertFalse(self.runtime._recheck(run))
        self.assertEqual(self.runtime.metadata(self.sid)['last_recheck_failure'], 'STORE_RUNTIME_PAGE_UNVERIFIED')
        self.assertFalse(self.runtime.metadata(self.sid)['enabled'])
        self.runtime.enable(self.sid, True)
        run = self.runtime._runs[self.sid]
        with patch.object(self.runtime, '_capture', side_effect=ValueError('PRIVATE_CUSTOMER_OR_TOKEN')):
            self.assertFalse(self.runtime._recheck(run))
        self.assertEqual(self.runtime.metadata(self.sid)['last_recheck_failure'], 'STORE_RUNTIME_RECHECK_FAILED')
        self.assertNotIn('PRIVATE_CUSTOMER_OR_TOKEN', str(self.runtime.metadata(self.sid)))

    def test_route_drift_to_merchant_soft_pauses_not_pauses(self):
        # 路由漂移到 merchant（瞬时导航/后台页）不得立即 _pause 翻 enabled；
        # 应软暂停（保留 enabled/phase、停发送）交给 fleet 120s 防抖。
        self.assertTrue(self.runtime.enable(self.sid, True)['ready'])
        run = self.runtime._runs[self.sid]
        self.runtime.host.browsers[self.sid].current_route_kind = "merchant"
        self.assertFalse(self.runtime._recheck(run))
        md = self.runtime.metadata(self.sid)
        self.assertTrue(md['enabled'])
        self.assertEqual(md['phase'], 'RUNNING')
        self.assertFalse(md['source_started'])
        self.assertEqual(md['reason'], 'SOURCE_OR_PAGE_NOT_READY')
        self.assertEqual(md['last_recheck_failure'], 'STORE_RUNTIME_ROUTE_UNVERIFIED')

    def test_route_drift_soft_pause_is_idempotent_across_ticks(self):
        # _recheck 在 tick 里每 250ms 调用一次；重复软暂停不得翻成硬暂停。
        self.assertTrue(self.runtime.enable(self.sid, True)['ready'])
        run = self.runtime._runs[self.sid]
        self.runtime.host.browsers[self.sid].current_route_kind = "merchant"
        self.assertFalse(self.runtime._recheck(run))
        self.assertFalse(self.runtime._recheck(run))
        md = self.runtime.metadata(self.sid)
        self.assertTrue(md['enabled'])
        self.assertEqual(md['phase'], 'RUNNING')
        self.assertFalse(md['source_started'])
        self.assertEqual(md['reason'], 'SOURCE_OR_PAGE_NOT_READY')

    def test_route_drift_to_login_pauses_immediately(self):
        # 路由漂移到登录页是离散 AwaitingLogin，立即停。
        self.assertTrue(self.runtime.enable(self.sid, True)['ready'])
        run = self.runtime._runs[self.sid]
        self.runtime.host.browsers[self.sid].current_route_kind = "login"
        self.assertFalse(self.runtime._recheck(run))
        md = self.runtime.metadata(self.sid)
        self.assertFalse(md['enabled'])
        self.assertEqual(md['reason'], 'LOGIN_REQUIRED')

    def test_page_error_pauses_immediately_via_binding(self):
        # 页面崩溃 error 是离散 Failed：即使路由仍在 chat_url，binding 校验的
        # page_state!=ready 也必须立即停（fleet _inspect 会把 reason 归一为 PAGE_LOAD_FAILED）。
        self.assertTrue(self.runtime.enable(self.sid, True)['ready'])
        run = self.runtime._runs[self.sid]
        self.runtime.host.page_states[self.sid] = ("error", "private-crash")
        self.assertFalse(self.runtime._recheck(run))
        md = self.runtime.metadata(self.sid)
        self.assertFalse(md['enabled'])
        self.assertEqual(md['last_recheck_failure'], 'STORE_RUNTIME_BINDING_UNVERIFIED')

    def test_route_drift_during_starting_still_pauses(self):
        # 尚在 STARTING（未建立运行态）路由漂移无法完成绑定，保留原语义立即停，
        # 避免卡在 STARTING 永不自愈。
        self.assertTrue(self.runtime.enable(self.sid, True)['ready'])
        run = self.runtime._runs[self.sid]
        run.phase = "STARTING"
        self.runtime.host.browsers[self.sid].current_route_kind = "other"
        self.assertFalse(self.runtime._recheck(run))
        md = self.runtime.metadata(self.sid)
        self.assertFalse(md['enabled'])
        self.assertEqual(md['reason'], 'SCOPE_OR_CONTROLLER_CHANGED')

    def test_xhs_scope_dispatches_to_cdp_capture_before_route_reason(self):
        # 小红书托管通道的 page_url 是 /cstools/seller/dashboard，_scope_reason 会
        # 判 SCOPE_ROUTE_UNVERIFIED（_SCOPE_ROUTES 只登记了 /cstools）。这条路径
        # 必须在 reason 校验之前分派给 _capture_xhs，否则 enable 永远
        # SOURCE_OR_SCOPE_UNVERIFIED（实测 reason=ValueError store_runtime_scope_unverified）。
        xhs_scope = replace(self.scope, platform="xiaohongshu",
                            page_url="https://walle.xiaohongshu.com/cstools/seller/dashboard")
        self.source.scopes[self.sid] = (xhs_scope, 1)
        sentinel = (xhs_scope, 1, ("held",))
        with patch.object(self.runtime, "_capture_xhs", return_value=sentinel) as capture_xhs:
            self.assertEqual(self.runtime._capture(self.sid, require_epoch=False), sentinel)
        args = capture_xhs.call_args.args
        self.assertEqual(args[:3], (self.sid, xhs_scope, 1))
        self.assertIsInstance(args[3], tuple)  # source_contract
        # 同样一条错误路由，非托管平台仍必须被 reason 校验拦下。
        bad_scope = replace(self.scope, platform="douyin",
                            page_url="https://walle.xiaohongshu.com/cstools/seller/dashboard")
        self.source.scopes[self.sid] = (bad_scope, 1)
        with patch.object(self.runtime, "_capture_xhs", return_value=sentinel) as capture_xhs:
            with self.assertRaises(ValueError) as caught:
                self.runtime._capture(self.sid, require_epoch=False)
        self.assertEqual(str(caught.exception), "store_runtime_scope_unverified")
        capture_xhs.assert_not_called()

    def test_xhs_capture_reuses_injected_port_without_rescanning(self):
        # _capture 在 tick 里每 250ms 跑一次，discover_port() 最坏 7s；必须优先
        # 复用 fleet.prepare 注入 host.browsers[sid] 的端点端口。
        from core.reception_xiaohongshu_cdp import EvaEndpoint
        scope = replace(self.scope, platform="xiaohongshu", shop_id="Cat World",
                        operator_id="xhs:Cat World",
                        page_url="https://walle.xiaohongshu.com/cstools/seller/dashboard")
        endpoint = EvaEndpoint(port=60177)
        self.fixture.host.browsers[self.sid] = endpoint
        self.addCleanup(self.fixture.host.browsers.pop, self.sid, None)
        record = {"session_id": self.sid, "platform": "xiaohongshu", "shop_id": "Cat World",
                  "user_id": "xhs:Cat World", "identity_verified": True,
                  "auto_reply_enabled": True, "ai_enabled": True}
        contract = ("owned_store_pdd_native_delivery_v1", "", "nonreplaying_registration_cut")
        with patch("ui.reception_store_runtime.effective_session", return_value=record), \
                patch("core.reception_xiaohongshu_cdp.discover_port") as discover:
            captured_scope, generation, held = self.runtime._capture_xhs(self.sid, scope, 1, contract)
        discover.assert_not_called()
        self.assertEqual((captured_scope, generation), (scope, 1))
        self.assertEqual(held[:4], (endpoint, endpoint, None, 0))

    def emit_sdk_cut(self, sid, token):
        scope, generation = self.source.current_scope(sid)
        self.source.baseline.emit(sid, token, StoreCohort(scope, generation, self.fixture.now,
            source="verified_nonreplaying_registration_cut", generation_verified=True,
            baseline_kind="nonreplaying_registration_cut", registration_sequence=10,
            delivery_contract=SDK_DELIVERY_CONTRACT))

    def emit_sdk_event(self, sid, token, **changes):
        proof = dict(source="verified_sdk_new_delivery", delivery_contract=SDK_DELIVERY_CONTRACT,
            sdk_delivery_verified=True, protocol_buyer_verified=True, loaded_id_exclusion_verified=True,
            realtime_verified=False, history=None, automated_source=None, suppressed=None, registration_sequence=11)
        self.source.emit_event(sid, token, **{**proof, **changes})

    def emit_pdd_cut(self, sid, token):
        from core.reception_store_dispatch import PDD_NATIVE_DELIVERY_CONTRACT
        scope, generation = self.source.current_scope(sid)
        self.source.baseline.emit(sid, token, StoreCohort(scope, generation, self.fixture.now,
            source="verified_nonreplaying_registration_cut", generation_verified=True,
            baseline_kind="nonreplaying_registration_cut", registration_sequence=10,
            delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT))

    def test_sdk_pending_scan_requires_baseline_and_uses_existing_dispatch(self):
        from core.reception_store_dispatch import StorePendingCandidate, PENDING_REPLY_CONTRACT
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.source.on_start = lambda sid, token: None
        self.assertFalse(self.runtime.enable(self.sid, True)["ready"])
        token = self.source.started[-1][1]
        self.assertIsNone(self.runtime.pending_context(self.sid))
        self.emit_sdk_cut(self.sid, token)
        context = self.runtime.pending_context(self.sid)
        self.assertIsNotNone(context)
        scope, generation, run_token, page = context
        candidate = StorePendingCandidate(scope, generation, self.case.ref("pending-sdk"), self.fixture.now,
            account_verified=True, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, latest_incoming_verified=True,
            pending_reply_verified=True, observation_complete=True)
        self.assertEqual(self.runtime.submit_pending(self.sid, run_token, candidate).status, "QUEUED")
        self.assertEqual(self.runtime.submit_pending(self.sid, run_token, candidate).status, "DUPLICATE")
        self.runtime.tick()
        self.assertEqual(self.focus.requests[-1][0].event.delivery_contract, PENDING_REPLY_CONTRACT)
        self.assertIs(self.runtime.pending_context(self.sid)[-1], page)
        self.runtime.enable(self.sid, False)
        self.assertIsNone(self.runtime.pending_context(self.sid))
        self.assertEqual(self.runtime.submit_pending(self.sid, run_token, candidate).status, "REJECTED")

    def test_sdk_pending_scan_revokes_on_identity_loss(self):
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.source.on_start = self.emit_sdk_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        self.assertIsNotNone(self.runtime.pending_context(self.sid))
        self.fixture.host.account_states[self.sid] = "unverified"
        self.assertIsNone(self.runtime.pending_context(self.sid))

    def test_verified_panel_answer_does_not_apply_a_store_focus_backoff(self):
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        token = self.source.started[-1][1]
        self.source.emit_event(self.sid, token)
        self.runtime.tick()
        request, callback = self.focus.requests[-1]
        run = self.runtime._runs[self.sid]
        original_retry = run.focus_retry_at
        state = {"status": "READY", "reason": "OBLIGATION_CLOSED", "queued": 0, "in_flight": False}
        with patch.object(self.scheduler, "focus_complete", return_value=None), patch.object(
                self.scheduler, "metadata", return_value=state):
            callback(StoreFocusAnswer(request, "421", self.fixture.now))
        self.assertIsNone(run.focus)
        self.assertEqual(run.reason, "OBLIGATION_CLOSED")
        self.assertEqual(run.focus_retry_at, original_retry)
        self.assertEqual(run.focus_failures, 0)
        self.assertEqual(self.fixture.transport.sends, [])

    def test_focus_failures_back_off_before_new_pending_selection(self):
        """聚焦连续失败（主因=输入框人工草稿，"不打扰人工输入"是设计意图）
        必须指数退避：退避窗口内不领取重新提交的候选，到期自动恢复；连败升级。"""
        from core.reception_store_dispatch import StoreFocusFailure, StorePendingCandidate

        def submit(ref):
            scope, generation, run_token, _page = self.runtime.pending_context(self.sid)
            candidate = StorePendingCandidate(scope, generation, self.case.ref(ref), self.fixture.now,
                account_verified=True, message_identity_verified=True, association_verified=True,
                direction_verified=True, generation_verified=True, latest_incoming_verified=True,
                pending_reply_verified=True, observation_complete=True)
            return self.runtime.submit_pending(self.sid, run_token, candidate).status

        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.source.on_start = self.emit_sdk_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        self.assertEqual(submit("pending-sdk"), "QUEUED")
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 1)
        request, callback = self.focus.requests[-1]
        lease = self.scheduler.focus_timeout
        self.assertAlmostEqual(request.expires_at, self.fixture.now + lease)
        callback(StoreFocusFailure(request, "DEADLINE_EXPIRED"))
        run = self.runtime._runs[self.sid]
        self.assertEqual(run.focus_failures, 1)
        self.assertAlmostEqual(run.focus_retry_at, self.fixture.now + lease)
        # 首败退避等于租约。第二次失败后，退避延长到两倍租约。
        self.fixture.now = request.expires_at + 0.5      # expire 消费本轮
        self.runtime.tick()
        self.fixture.now = request.expires_at + 1.0      # 扫描重新提交
        self.assertEqual(submit("pending-sdk-2"), "QUEUED")
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 2)
        request2, callback2 = self.focus.requests[-1]
        callback2(StoreFocusFailure(request2, "DEADLINE_EXPIRED"))
        self.assertEqual(run.focus_failures, 2)
        self.assertAlmostEqual(run.focus_retry_at, self.fixture.now + 2 * lease)
        # 租约过期、扫描重新提交——仍在退避窗口内，运行时不得领取。
        self.fixture.now = request2.expires_at + 0.5
        self.runtime.tick()
        self.fixture.now = request2.expires_at + 1.0
        self.assertEqual(submit("pending-sdk-3"), "QUEUED")
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 2)
        # 退避到期自动恢复领取。
        self.fixture.now = run.focus_retry_at + 0.01
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 3)

    def test_target_buyer_conflict_releases_only_that_buyer_without_store_backoff(self):
        from core.reception_store_dispatch import StoreFocusFailure, StorePendingCandidate

        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.source.on_start = self.emit_sdk_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        scope, generation, token, _ = self.runtime.pending_context(self.sid)
        pending = StorePendingCandidate(scope, generation, self.case.ref("first", "A"), self.fixture.now,
            account_verified=True, message_identity_verified=True, association_verified=True,
            direction_verified=True, generation_verified=True, latest_incoming_verified=True,
            pending_reply_verified=True, observation_complete=True)
        other = replace(pending, message=self.case.ref("second", "B"))
        self.assertEqual(self.runtime.submit_pending(self.sid, token, pending).status, "QUEUED")
        self.runtime.tick()
        first, callback = self.focus.requests[-1]
        self.assertEqual(self.runtime.submit_pending(self.sid, token, other).status, "QUEUED")
        callback(StoreFocusFailure(first, "TARGET_BUYER_UNVERIFIED"))
        self.assertTrue(self.runtime.metadata(self.sid)["ready"])
        self.assertEqual(self.scheduler.metadata(scope)["reason"], "TARGET_BUYER_UNVERIFIED")
        self.assertEqual(self.runtime.submit_pending(self.sid, token, pending).status, "REJECTED")
        self.runtime.tick()
        self.assertEqual(self.focus.requests[-1][0].event.message, other.message)
        self.assertEqual(len(self.focus.requests), 2)
        self.assertEqual(self.fixture.transport.sends, [])

    def test_focus_backoff_leaves_other_buyers_realtime_work_eligible(self):
        from core.reception_store_dispatch import StoreFocusFailure, StorePendingCandidate

        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.source.on_start = self.emit_sdk_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        scope, generation, token, _ = self.runtime.pending_context(self.sid)

        def pending(name, target):
            return StorePendingCandidate(scope, generation, self.case.ref(name, target), self.fixture.now,
                account_verified=True, message_identity_verified=True, association_verified=True,
                direction_verified=True, generation_verified=True, latest_incoming_verified=True,
                pending_reply_verified=True, observation_complete=True)

        for name in ("pending-a-first", "pending-a-second"):
            self.assertEqual(self.runtime.submit_pending(self.sid, token, pending(name, "A")).status, "QUEUED")
            self.runtime.tick()
            request, callback = self.focus.requests[-1]
            callback(StoreFocusFailure(request, "DEADLINE_EXPIRED"))
            self.fixture.now = request.expires_at + 0.5
            self.runtime.tick()

        run = self.runtime._runs[self.sid]
        self.assertLess(self.fixture.now, run.focus_retry_at)
        self.emit_sdk_event(self.sid, token, name="live-a", target="A")
        self.assertEqual(self.runtime.submit_pending(self.sid, token,
                                                     pending("pending-c", "C")).status, "QUEUED")
        self.emit_sdk_event(self.sid, token, name="live-b", target="B", registration_sequence=12)
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 3)
        self.assertEqual(self.focus.requests[-1][0].event.message, self.case.ref("live-b", "B"))
        self.assertEqual(self.scheduler.metadata(scope)["queued"], 2)
        self.assertLess(self.fixture.now, run.focus_retry_at)
        self.focus.respond()
        self.fixture.transport.respond(self.sid, self.case.cut_raw("live-b", "B"))
        self.case.wait_prepared()
        self.fixture.transport.respond(self.sid, self.case.cut_raw("live-b", "B"))
        self.fixture.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.controller.tick()
        self.fixture.transport.respond(self.sid, self.case.cut_raw("live-b", "B", outgoing="synthetic safe candidate"))
        self.case.wait_idle()
        self.assertEqual(len(self.fixture.transport.sends), 1)
        self.assertFalse(self.scheduler.metadata(scope)["in_flight"])
        self.assertEqual(self.scheduler.metadata(scope)["queued"], 2)
        self.assertGreater(run.focus_failures, 0)

        self.emit_sdk_event(self.sid, token, name="live-d", target="D", registration_sequence=13)
        self.runtime.tick()
        self.assertEqual(self.focus.requests[-1][0].event.message, self.case.ref("live-d", "D"))
        self.focus.respond(composer_empty=False, manual=True)
        self.assertEqual(len(self.fixture.transport.sends), 1)

    def test_pdd_capability_recognizes_contract_and_metadata_delivery_origin(self):
        from core.reception_store_dispatch import PDD_NATIVE_DELIVERY_CONTRACT, PDD_NATIVE_EVENT_SOURCE
        from ui.reception_store_runtime import SOURCE_CAPABILITY_PDD
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_PDD)
        self.source.on_start = self.emit_pdd_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        token = self.source.started[-1][1]
        proof = dict(source=PDD_NATIVE_EVENT_SOURCE, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT,
            sdk_delivery_verified=False, cdp_delivery_verified=False, cdp_binary_delivery_verified=False,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True,
            realtime_verified=False, history=None, automated_source=None, suppressed=None,
            registration_sequence=11)
        self.source.emit_event(self.sid, token, **proof)
        self.runtime.tick()
        self.focus.respond()
        self.fixture.transport.respond(self.sid, self.case.cut_raw())
        self.case.wait_prepared()
        meta = self.runtime.metadata(self.sid)
        self.assertEqual(meta["delivery_contract"], PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertEqual(meta["delivery_origin"], "pdd_native_delivery")

    def test_receive_replay_awaiting_confirmation_keeps_listener_ready(self):
        from ui.reception_store_runtime import SOURCE_CAPABILITY_PDD

        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_PDD)
        self.source.on_start = self.emit_pdd_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        token = self.source.started[-1][1]
        skipped = SimpleNamespace(status="SKIPPED", reason="OBLIGATION_AWAITING_CONFIRMATION")
        with patch.object(self.scheduler, "observe", return_value=skipped) as observe:
            self.source.emit_event(self.sid, token, **self._pdd_proof())
        observe.assert_called_once()
        metadata = self.runtime.metadata(self.sid)
        self.assertTrue(metadata["ready"])
        self.assertEqual(metadata["reason"], skipped.reason)
        self.assertFalse(metadata["in_flight"])

    def test_plat_metadata_does_not_confuse_shared_ingress_contract_with_pdd_pending(self):
        from ui.reception_store_runtime import SOURCE_CAPABILITY_PDD
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_PDD)
        self.source.on_start = self.emit_pdd_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        scanner = Mock()
        scanner.metadata.return_value = {"phase": "WAIT", "candidate_count": 0, "read_count": 0}
        self.runtime.pending_scanner = scanner
        pending = self.runtime.metadata(self.sid)["pending_replies"]
        self.assertEqual(pending, {"phase": "UNSUPPORTED", "can_send": False})
        scanner.metadata.assert_not_called()
        self.runtime.enable(self.sid, False)
        pending = self.runtime.metadata(self.sid)["pending_replies"]
        self.assertEqual(pending["phase"], "UNSUPPORTED")
        self.assertNotIn("candidate_count", pending)

    def _pdd_proof(self):
        from core.reception_store_dispatch import PDD_NATIVE_DELIVERY_CONTRACT, PDD_NATIVE_EVENT_SOURCE
        return dict(source=PDD_NATIVE_EVENT_SOURCE, delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT,
            sdk_delivery_verified=False, cdp_delivery_verified=False, cdp_binary_delivery_verified=False,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True,
            realtime_verified=False, history=None, automated_source=None, suppressed=None,
            registration_sequence=11)

    def test_pdd_scope_rebuild_reinstalls_cut_and_queues_new_event(self):
        # Live pinduoduo chat pages repeatedly flip to loading, bumping the identity
        # epoch and forcing the source to rebuild a new ctx (new connection_epoch,
        # bumped generation). The runtime must pause, then on re-enable arm the new
        # scope, install a fresh nonreplaying cut, and admit the next buyer event.
        from core.reception_store_dispatch import PDD_NATIVE_DELIVERY_CONTRACT
        from ui.reception_store_runtime import SOURCE_CAPABILITY_PDD
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_PDD)
        self.source.on_start = self.emit_pdd_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        token = self.source.started[-1][1]
        self.source.emit_event(self.sid, token, **self._pdd_proof())
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 1)
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "READY")

        # Scope rebuild: new connection_epoch + generation 2 (source retired ctx).
        new_scope = replace(self.scope, connection_epoch="native-listener-rebuilt")
        self.source.scopes[self.sid] = (new_scope, 2)
        self.runtime.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "PAUSED")

        # Fleet self-heal re-enables under the rebuilt scope.
        ok = self.runtime.enable(self.sid, True)
        self.assertTrue(ok["ready"], ok)
        token2 = self.source.started[-1][1]
        # on_start emitted the new PDD cut against the rebuilt scope -> READY.
        self.assertEqual(self.scheduler.metadata(new_scope)["status"], "READY")
        self.source.emit_event(self.sid, token2, "pdd-rebuilt", "B", **self._pdd_proof())
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 2)
        meta = self.runtime.metadata(self.sid)
        self.assertEqual(meta["delivery_contract"], PDD_NATIVE_DELIVERY_CONTRACT)
        self.assertTrue(meta["enabled"])

    def test_manual_intervention_never_synthesizes_official_delivery(self):
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        self.assertEqual(self.runtime.manual_intervention_focus(self.sid, "conv", "message"),
                         "MANUAL_REVIEW_REQUIRED")
        self.assertEqual(self.scheduler.metadata(self.scope)["queued"], 0)
        self.assertEqual(self.runtime.manual_intervention_focus(self.sid, "conv", ""), "ANCHOR_UNAVAILABLE")
        self.runtime.enable(self.sid, False)
        self.assertEqual(self.runtime.manual_intervention_focus(self.sid, "conv", "message"), "STORE_UNAVAILABLE")

    def test_v3_sdk_event_uses_cut_and_original_controller_without_inventing_legacy_flags(self):
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.source.on_start = self.emit_sdk_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        token = self.source.started[-1][1]
        self.source.emit_event(self.sid, token, registration_sequence=11)  # old v2 event
        self.emit_sdk_event(self.sid, token, protocol_buyer_verified=False)
        self.runtime.tick()
        self.assertEqual(self.focus.requests, [])
        self.emit_sdk_event(self.sid, token)
        self.runtime.tick()
        request = self.focus.requests[-1][0]
        self.assertEqual((request.event.history, request.event.automated_source, request.event.suppressed),
                         (None, None, None))
        self.assertIs(request.event.realtime_verified, False)
        self.focus.respond()
        self.fixture.transport.respond(self.sid, self.case.cut_raw())
        self.case.wait_prepared()
        self.assertEqual(self.fixture.engine.await_count, 1)
        self.assertEqual(self.fixture.transport.sends, [])

    def test_v3_metadata_ready_waits_for_actual_baseline_ack_and_states_exact_semantics(self):
        self.assertIs(self.runtime.metadata(self.sid)["ready"], False)
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.source.on_start = lambda sid, token: None  # request accepted, no ack/cut yet
        starting = self.runtime.enable(self.sid, True)
        self.assertTrue(starting["enabled"])
        self.assertTrue(starting["source_started"])
        self.assertFalse(starting["ready"])
        self.assertEqual(starting["delivery_origin"], "sdk_message_receive")
        self.assertEqual(starting["freshness_semantics"], "callback_after_registration")
        self.assertEqual(starting["history_semantics"], "not_cache_pull_upsert")
        self.assertEqual(starting["automation_semantics"], "exclude_merchant_echo_system")
        self.assertTrue(starting["may_include_offline_delivery"])
        self.assertFalse(starting["created_after_enable_verified"])
        self.assertFalse(starting["buyer_human_verified"])
        self.emit_sdk_cut(self.sid, self.token)
        self.assertTrue(self.runtime.metadata(self.sid)["ready"])
        self.runtime.enable(self.sid, False)
        self.assertFalse(self.runtime.metadata(self.sid)["ready"])
        self.fixture.engine.assert_not_awaited()

    def test_v3_capability_is_closed_and_same_cut_kind_v2_contract_switch_still_pauses(self):
        for changes in ({"loaded_id_exclusion": False}, {"identity_verified": 1},
                        {"protocol_buyer": None}, {"realtime_inbound": True},
                        {"history_semantics": "created_after_enable"}):
            with self.subTest(changes=changes):
                self.source.capabilities = {**SOURCE_CAPABILITY_V3, **changes}
                self.assertFalse(self.runtime.enable(self.sid, True)["ready"])
        self.assertEqual(self.source.started, [])
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.source.on_start = self.emit_sdk_cut
        self.assertTrue(self.runtime.enable(self.sid, True)["ready"])
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V2)
        self.runtime.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertFalse(self.runtime.metadata(self.sid)["ready"])
        self.assertFalse(self.controller.is_enabled(self.sid))

    def test_v3_and_v2_cuts_with_same_kind_but_wrong_delivery_contract_are_rejected(self):
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V3)
        self.source.on_start = self.emit_cut
        self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
        self.assertEqual(self.runtime.metadata(self.sid)["reason"], "DELIVERY_CONTRACT_MISMATCH")
        self.source.capabilities = copy.deepcopy(SOURCE_CAPABILITY_V2)
        self.source.on_start = self.emit_sdk_cut
        self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
        self.assertEqual(self.runtime.metadata(self.sid)["reason"], "DELIVERY_CONTRACT_MISMATCH")
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.focus.requests, [])

    def test_exact_v2_cut_routes_only_proven_postcut_event_into_original_controller(self):
        self.source.capabilities=copy.deepcopy(SOURCE_CAPABILITY_V2)
        self.source.on_start=self.emit_cut
        result=self.runtime.enable(self.sid,True)
        self.assertTrue(result["enabled"])
        self.assertEqual(result["reason"],"BASELINE_READY")
        token=self.source.started[-1][1]
        self.source.emit_event(self.sid,token)
        self.source.emit_event(self.sid,token,registration_sequence=11,history=None)
        self.runtime.tick()
        self.assertEqual(self.focus.requests,[])
        self.source.emit_event(self.sid,token,registration_sequence=11)
        self.runtime.tick();self.focus.respond()
        self.fixture.transport.respond(self.sid,self.case.cut_raw())
        self.case.wait_prepared()
        self.assertEqual(self.fixture.engine.await_count,1)
        self.assertEqual(self.fixture.transport.sends,[])

    def test_v2_capability_is_closed_strict_and_cannot_change_baseline_mode_midrun(self):
        variants=({"nonreplaying_registration_cut":1},{"complete_cohort":True},
                  {"history_classified":False},{"automation_classified":None},{"extra":True})
        for changes in variants:
            self.source.capabilities={**SOURCE_CAPABILITY_V2,**changes}
            self.assertFalse(self.runtime.enable(self.sid,True)["enabled"])
        self.assertEqual(self.source.started,[])
        self.source.capabilities=copy.deepcopy(SOURCE_CAPABILITY_V2)
        self.source.on_start=self.emit_cut
        self.assertTrue(self.runtime.enable(self.sid,True)["enabled"])
        self.source.capabilities=copy.deepcopy(SOURCE_CAPABILITY)
        self.runtime.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(len(self.source.stopped),1)

    def test_source_v1_and_v2_cannot_exchange_complete_cohort_and_registration_cut(self):
        self.source.on_start=self.emit_cut
        self.assertFalse(self.runtime.enable(self.sid,True)["enabled"])
        self.assertEqual(self.runtime.metadata(self.sid)["reason"],"BASELINE_CONTRACT_MISMATCH")
        self.source.capabilities=copy.deepcopy(SOURCE_CAPABILITY_V2)
        self.source.on_start=None  # Original SyntheticSource emits a v1 cohort.
        self.assertFalse(self.runtime.enable(self.sid,True)["enabled"])
        self.assertEqual(self.runtime.metadata(self.sid)["reason"],"BASELINE_CONTRACT_MISMATCH")
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(self.focus.requests,[])
        self.fixture.engine.assert_not_awaited()

    @property
    def token(self):
        return self.source.started[-1][1]

    def enable(self):
        result = self.runtime.enable(self.sid, True)
        self.assertTrue(result["enabled"], result)
        self.assertEqual(result["reason"], "BASELINE_READY")
        self.assertEqual(self.scheduler.metadata(self.scope)["status"], "READY")
        return self.token

    def prepare(self, name="new-a", target="A", *, synchronous_focus=False):
        self.source.emit_event(self.sid, self.token, name, target)
        if synchronous_focus:
            self.focus.on_focus = lambda request, callback: callback(self.focus.proof(request))
        self.runtime.tick()
        if not synchronous_focus:
            self.focus.respond()
        self.fixture.transport.respond(self.sid, self.case.raw(name, target))
        self.case.wait_prepared()

    def test_default_off_and_exact_verified_capability_required_without_fallback(self):
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.runtime.tick()
        self.assertEqual(self.source.started, [])
        self.assertFalse(self.controller.is_enabled(self.sid))
        for changes in ({"verified": False}, {"verified": 1}, {"history_classified": False},
                        {"automation_classified": None}, {"complete_cohort": False}, {"extra": True}):
            self.source.capabilities = dict(SOURCE_CAPABILITY, **changes)
            self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
        self.assertEqual(self.source.started, [])
        self.assertEqual(self.focus.requests, [])
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.calls, [])

    def test_source_baseline_and_events_drive_two_customers_through_real_controller_serially(self):
        self.enable()
        self.assertEqual(self.runtime.metadata(self.sid)["realtime_buyer_callback_count"], 0)
        self.fixture.engine.assert_not_awaited()
        self.prepare(synchronous_focus=True)
        self.source.emit_event(self.sid, self.token, "new-b", "B")
        self.assertEqual(self.runtime.metadata(self.sid)["realtime_buyer_callback_count"], 2)
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 1)  # shop is busy
        self.case.confirm()
        self.prepare_existing_b()
        self.assertEqual(self.fixture.engine.await_count, 2)  # mock gate/engine
        self.assertEqual(len(self.fixture.transport.sends), 2)  # fake only
        self.assertTrue(self.runtime.metadata(self.sid)["enabled"])
        self.assertEqual(self.source.stopped, [])

    def prepare_existing_b(self):
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 2)
        self.fixture.transport.respond(self.sid, self.case.raw("new-b", "B"))
        self.case.wait_prepared()
        self.case.confirm("new-b", "B")

    def switchable_focus(self):
        self.focus = SwitchableFocus(self.case)
        self.runtime.focus_adapter = self.focus
        return self.focus

    def test_focus_arm_precedes_source_but_dispatch_waits_for_start_acceptance(self):
        focus, order = self.switchable_focus(), []
        original_enable, original_stop = self.controller.set_enabled, self.source.stop
        def controller_enable(sid, enabled):
            order.append("controller_on" if enabled else "controller_off")
            return original_enable(sid, enabled)
        self.controller.set_enabled = controller_enable
        focus.on_set = lambda sid, enabled: order.append("focus_on" if enabled else "focus_off")
        def start(sid, token):
            order.append("source_start")
            self.source.emit_baseline(sid, token)
            self.source.emit_event(sid, token)
            self.runtime.tick()  # nested-loop equivalent before start returns
            self.assertTrue(focus.enabled)
            self.assertEqual(len(focus.requests), 0)
        self.source.on_start = start
        self.assertTrue(self.runtime.enable(self.sid, True)["enabled"])
        self.assertEqual(order[:3], ["controller_on", "focus_on", "source_start"])
        self.runtime.tick()
        self.assertEqual(len(focus.requests), 1)
        def stop(sid, token):
            order.append("source_stop")
            return original_stop(sid, token)
        self.source.stop = stop
        self.runtime.enable(self.sid, False)
        self.assertEqual(order[-3:], ["focus_off", "source_stop", "controller_off"])
        self.assertFalse(focus.enabled)
        self.assertEqual(len(focus.cancelled), 1)
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.sends, [])

    def test_synchronous_events_are_never_focused_if_source_start_rejects_or_raises(self):
        for failure in ("reject", "raise"):
            with self.subTest(failure=failure):
                self.setUp()
                self.focus.on_focus = lambda request, callback: callback(self.focus.proof(request))
                def start(sid, token):
                    self.source.emit_baseline(sid, token)
                    self.source.emit_event(sid, token)
                    self.runtime.tick()
                    self.assertEqual(self.focus.requests, [])
                    if failure == "raise":
                        raise RuntimeError("synthetic start failure")
                    return False
                self.source.start = start
                state = self.runtime.enable(self.sid, True)
                self.assertFalse(state["enabled"])
                self.assertEqual(state["reason"], "SOURCE_START_REJECTED" if failure == "reject" else "SOURCE_START_FAILED")
                self.assertEqual(self.focus.requests, [])
                self.assertEqual(self.fixture.transport.calls, [])
                self.assertEqual(self.fixture.transport.sends, [])
                self.fixture.engine.assert_not_awaited()
                self.runtime.tick()
                self.assertEqual(self.focus.requests, [])

    def test_manual_pause_in_synchronous_start_never_dispatches_old_events(self):
        def start(sid, token):
            self.source.emit_baseline(sid, token)
            self.source.emit_event(sid, token)
            self.runtime.enable(sid, False)
            self.runtime.tick()
            self.assertEqual(self.focus.requests, [])
            return True
        self.source.start = start
        state = self.runtime.enable(self.sid, True)
        self.assertFalse(state["enabled"])
        self.assertEqual(state["reason"], "EXPLICIT_PAUSE")
        self.runtime.tick()
        self.assertEqual(self.focus.requests, [])
        self.assertEqual(self.fixture.transport.calls, [])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_stop_and_reenable_inside_start_cannot_revive_or_replace_starting_run(self):
        old_tokens = []
        original_start = self.source.start
        def start(sid, token):
            old_tokens.append(token)
            self.source.emit_baseline(sid, token)
            self.source.emit_event(sid, token)
            self.runtime.enable(sid, False)
            self.assertFalse(self.runtime.enable(sid, True)["enabled"])
            self.runtime.tick()
            self.assertEqual(self.focus.requests, [])
            return True
        self.source.start = start
        self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
        self.source.start = original_start
        self.assertTrue(self.runtime.enable(self.sid, True)["enabled"])
        new_token = self.runtime._runs[self.sid].token
        self.assertIsNot(new_token, old_tokens[0])
        self.source.emit_event(self.sid, old_tokens[0], "old-event")
        self.runtime.tick()
        self.assertEqual(self.focus.requests, [])
        self.source.emit_event(self.sid, new_token, "fresh-event")
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 1)
        self.assertEqual(self.focus.requests[0][0].event.message.message_id, "fresh-event")
        self.assertEqual(self.fixture.transport.sends, [])

    def test_focus_enable_false_is_not_reinterpreted_as_ready_and_source_never_starts(self):
        focus = self.switchable_focus()
        focus.enable_result = False
        state = self.runtime.enable(self.sid, True)
        self.assertFalse(state["enabled"])
        self.assertEqual(state["reason"], "FOCUS_ENABLE_REJECTED")
        self.assertEqual(focus.switches, [(self.sid, True), (self.sid, False)])
        self.assertEqual(self.source.started, [])
        self.assertFalse(self.controller.is_enabled(self.sid))

    def test_focus_enable_exception_revokes_and_does_not_start_source_or_expose_error(self):
        focus = self.switchable_focus()
        focus.raise_enable = True
        state = self.runtime.enable(self.sid, True)
        self.assertFalse(state["enabled"])
        self.assertEqual(state["reason"], "FOCUS_ENABLE_FAILED")
        self.assertNotIn("PRIVATE_", str(state))
        self.assertEqual(focus.switches, [(self.sid, True), (self.sid, False)])
        self.assertFalse(focus.enabled)
        self.assertEqual(self.source.started, [])
        self.assertFalse(self.controller.is_enabled(self.sid))

    def test_focus_enable_synchronous_pause_cannot_restart_source_or_resurrect_run(self):
        focus = self.switchable_focus()
        focus.on_set = lambda sid, enabled: self.runtime.enable(sid, False) if enabled else None
        state = self.runtime.enable(self.sid, True)
        self.assertFalse(state["enabled"])
        self.assertEqual(focus.switches, [(self.sid, True), (self.sid, False)])
        self.assertFalse(focus.enabled)
        self.assertEqual(self.source.started, [])
        self.runtime.tick()
        self.assertEqual(focus.requests, [])
        self.assertFalse(self.controller.is_enabled(self.sid))

    def test_focus_disable_failure_and_reenable_attempt_cannot_skip_later_stop_actions(self):
        focus = self.switchable_focus()
        self.enable()
        focus.raise_disable = True
        focus.on_set = lambda sid, enabled: self.runtime.enable(sid, True) if not enabled else None
        state = self.runtime.enable(self.sid, False)
        self.assertFalse(state["enabled"])
        self.assertFalse(state["cleanup_ok"])
        self.assertFalse(focus.enabled)
        self.assertEqual(len(self.source.started), 1)
        self.assertEqual(len(self.source.stopped), 1)
        self.assertFalse(self.controller.is_enabled(self.sid))

    def test_source_pause_after_focus_arm_revokes_it_and_never_recovers_on_start_return(self):
        focus = self.switchable_focus()
        self.source.on_start = lambda sid, token: self.source.status.emit(sid, token, "PAUSED")
        state = self.runtime.enable(self.sid, True)
        self.assertFalse(state["enabled"])
        self.assertFalse(focus.enabled)
        self.assertEqual(focus.switches, [(self.sid, True), (self.sid, False)])
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.runtime.tick()
        self.assertEqual(focus.requests, [])

    def test_real_owned_focus_hook_is_armed_before_source_and_revoked_before_late_callback(self):
        self.controller._store_sdk_target_mode = False  # exercise the UI action callback, not SDK addressing
        from ui.reception_store_focus import OwnedStoreFocusAdapter
        from tests.test_reception_store_focus import RecordingPage, ACTION_RESULT
        page = RecordingPage(self.fixture.browser.profile)
        self.fixture.browser.view.owned_page = page
        focus = OwnedStoreFocusAdapter(self.fixture.host, controller=self.controller,
            scope_provider=self.source.current_scope, clock=lambda: self.fixture.now, autostart=False)
        self.addCleanup(focus.dispose)
        self.runtime.focus_adapter = focus
        token = self.enable()
        self.source.emit_event(self.sid, token)
        self.runtime.tick()
        self.assertEqual(len(page.commands), 1)
        page.respond(ACTION_RESULT)
        self.assertEqual(len(page.commands), 2)
        late = page.commands[-1][1]
        self.runtime.enable(self.sid, False)
        late(self.case.raw())
        self.assertEqual(focus._enabled, {})
        self.assertEqual(focus._pending, {})
        self.assertEqual(self.controller._store_tickets, {})
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.calls, [])
        self.assertEqual(self.fixture.transport.sends, [])

    def test_pause_cancels_focus_and_source_even_on_exception_and_rejects_old_run_callbacks(self):
        old_token = self.enable()
        self.source.emit_event(self.sid, old_token)
        self.runtime.tick()
        request, late = self.focus.requests[-1]
        self.focus.on_cancel = lambda req: late(self.focus.proof(req))
        self.source.stop_raises = True
        result = self.runtime.enable(self.sid, False)
        self.assertFalse(result["enabled"])
        self.assertFalse(result["cleanup_ok"])
        self.assertEqual(self.focus.cancelled, [request])
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(self.fixture.transport.calls, [])
        self.source.stop_raises = False
        new_token = self.enable()
        self.assertIsNot(old_token, new_token)
        late(self.focus.proof(request))
        self.source.emit_baseline(self.sid, old_token)
        self.source.emit_event(self.sid, old_token, "late-old-run")
        self.source.status.emit(self.sid, old_token, "ERROR")
        self.source.event.emit("foreign-sid", new_token, request.event)
        self.source.status.emit("foreign-sid", new_token, "ERROR")
        self.assertTrue(self.runtime.metadata(self.sid)["enabled"])
        self.assertEqual(self.scheduler.metadata(self.scope)["queued"], 0)
        self.assertEqual(self.fixture.transport.calls, [])
        self.fixture.engine.assert_not_awaited()

    def test_synchronous_pause_during_source_start_or_controller_arm_never_revives(self):
        self.source.on_start = lambda sid, token: self.source.status.emit(sid, token, "PAUSED")
        self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(len(self.source.started), 1)
        self.assertEqual(len(self.source.stopped), 1)
        self.source.on_start = None
        original = self.controller.set_enabled
        def pause_during_arm(sid, enabled):
            original(sid, enabled)
            if enabled:
                self.runtime.enable(sid, False)
        with patch.object(self.controller, "set_enabled", side_effect=pause_during_arm):
            self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
        self.assertEqual(len(self.source.started), 1)  # no late start after pause
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(self.focus.requests, [])

    def test_pause_status_reentry_cannot_late_start_source_or_focus(self):
        self.enable()
        original_stop = self.source.stop
        def stop_and_try_reenable(sid, token):
            original_stop(sid, token)
            self.assertFalse(self.runtime.enable(sid, True)["enabled"])
        with patch.object(self.source, "stop", side_effect=stop_and_try_reenable):
            self.runtime.enable(self.sid, False)
        self.assertEqual(len(self.source.started), 1)
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.enable()  # a later independent explicit enable remains possible
        self.source.emit_event(self.sid, self.token)
        def pause_on_focus(sid, metadata):
            if metadata.get("reason") == "FOCUS_PENDING":
                self.runtime.enable(sid, False)
        self.runtime.status_changed.connect(pause_on_focus)
        self.runtime.tick()
        self.assertEqual(self.focus.requests, [])
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertEqual(self.fixture.transport.calls, [])

    def test_dispose_revokes_callbacks_before_cleanup_and_cannot_reenable(self):
        token = self.enable()
        self.source.emit_event(self.sid, token)
        self.runtime.tick()
        request, late = self.focus.requests[-1]
        original_stop = self.source.stop
        def stop_and_try_reenable(sid, run_token):
            original_stop(sid, run_token)
            self.assertEqual(self.runtime.enable(sid, True)["reason"], "DISPOSED")
        with patch.object(self.source, "stop", side_effect=stop_and_try_reenable):
            self.runtime.dispose()
        late(self.focus.proof(request))
        self.source.emit_event(self.sid, token, "late-after-dispose")
        self.runtime.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.assertEqual(len(self.source.started), 1)
        self.assertEqual(self.fixture.transport.calls, [])

    def test_scope_generation_change_cancels_pending_and_future_ready_does_not_rearm(self):
        token = self.enable()
        self.source.emit_event(self.sid, token)
        self.runtime.tick()
        request, late = self.focus.requests[-1]
        self.source.scopes[self.sid] = (replace(self.scope, connection_epoch="new-connection"), 2)
        self.runtime.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertEqual(self.focus.cancelled, [request])
        self.assertFalse(self.controller.is_enabled(self.sid))
        late(self.focus.proof(request))
        self.source.status.emit(self.sid, token, "READY")
        self.runtime.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.calls, [])

    def test_unqualified_focus_and_unknown_event_never_create_reply(self):
        self.enable()
        self.source.emit_event(self.sid, self.token, history=None)
        self.runtime.tick()
        self.assertEqual(self.focus.requests, [])
        self.source.emit_event(self.sid, self.token)
        self.runtime.tick()
        self.focus.respond(composer_empty=False)
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertFalse(self.controller.is_enabled(self.sid))
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.calls, [])

    def test_unknown_submission_keeps_scheduler_busy_and_stops_source_without_retry(self):
        self.enable()
        self.prepare()
        self.fixture.transport.respond(self.sid, self.case.raw())
        self.fixture.transport.respond(self.sid, {"status": "SENT_UNVERIFIED", "submitted": True}, "send")
        self.assertTrue(self.runtime.metadata(self.sid)["enabled"])
        self.fixture.now += self.controller.confirmation_timeout + 1
        self.controller.tick()
        self.assertFalse(self.runtime.metadata(self.sid)["enabled"])
        self.assertTrue(self.scheduler.metadata(self.scope)["in_flight"])
        self.assertEqual(len(self.source.stopped), 1)
        self.source.emit_event(self.sid, self.token, "new-b", "B")
        self.runtime.tick()
        self.assertEqual(len(self.focus.requests), 1)
        self.assertEqual(len(self.fixture.transport.sends), 1)
        self.assertFalse(self.runtime.enable(self.sid, True)["enabled"])
        self.assertEqual(len(self.source.started), 1)

    def test_initial_bind_precedes_final_scope_capture_and_two_stores_focus_fairly(self):
        from tests.test_native_auto_reply import FakeBrowser
        registry, host = self.fixture.registry, self.fixture.host
        session = registry.create("douyin", "Synthetic second shop")
        sid = session["session_id"]
        registry.bind_verified_identity(sid, {"success": True, "platform": "douyin",
            "shop_id": "other-official-shop", "user_id": "other-official-operator"})
        registry.set_reply_policy(sid, auto_reply_enabled=True, ai_enabled=True)
        session = registry.get(sid)
        browser = FakeBrowser(session)
        browser._disposed, browser.current_route_kind = False, "chat_url"
        browser.profile = SimpleNamespace(persistentStoragePath=lambda: session["profile_dir"])
        browser.view.owned_page = SimpleNamespace(profile=lambda: browser.profile)
        browser.view.url = lambda: SimpleNamespace(toString=lambda: self.scope.page_url)
        host.browsers[sid], host.account_states[sid] = browser, "verified"
        host.page_states[sid], host._identity_epochs[sid] = ("ready", ""), 1
        second = replace(self.scope, session_id=sid, shop_id=session["shop_id"], operator_id=session["user_id"],
                         document_epoch="0:synthetic-document")
        self.source.scopes[sid] = (second, 1)
        self.source.dynamic_epochs.add(sid)
        first_token = self.enable()
        self.assertTrue(self.runtime.enable(sid, True)["enabled"])
        self.assertEqual(self.controller._epochs[sid], 1)
        second_token = self.source.started[-1][1]
        self.source.emit_event(self.sid, first_token)
        self.source.emit_event(sid, second_token, "second-shop-message", "B")
        self.runtime.tick()
        self.runtime.tick()
        self.assertEqual({r.event.scope.session_id for r, _ in self.focus.requests}, {self.sid, sid})
        self.assertEqual(len(self.focus.requests), 2)
        self.fixture.engine.assert_not_awaited()
        self.assertEqual(self.fixture.transport.calls, [])


if __name__ == "__main__":
    unittest.main()
