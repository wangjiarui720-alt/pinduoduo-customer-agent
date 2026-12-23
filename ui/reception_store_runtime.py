"""Default-off owner-thread orchestration of proven store inputs.

MainWindow explicitly installs this pipeline through
ui.reception_store_factory.create_store_reception_bundle. Construction remains
off: source preflight does not subscribe or arm replies. The production V3
source is ui.reception_store_source with core/reception_douyin_native_ingress.js;
owned focus is ui.reception_store_focus with core/reception_douyin_focus.js.
The source must explicitly prove its entire capability contract; cached IDs or
unverified prototype streams cannot enable it. This layer never manufactures
or modifies message/cohort/focus proof fields.

Injected source contract:
  capability(sid) -> exact SOURCE_CAPABILITY, SOURCE_CAPABILITY_V2 or
                     SOURCE_CAPABILITY_V3, SOURCE_CAPABILITY_CDP_V4 or
                     SOURCE_CAPABILITY_CDP_BINARY_V5 or SOURCE_CAPABILITY_CDP_DUAL_V6 below
  current_scope(sid) -> (OwnedIngressScope, positive observer generation)
  start(sid, run_token) -> True; stop(sid, run_token) -> any
  Qt signals baseline/event/status(sid, run_token, payload)
The opaque run_token identifies a local lifecycle, never message freshness.
Every emission must retain its originating token, including after stop.
V2 names a verified nonreplaying registration cut; it explicitly does not claim
a complete historical cohort. All message qualification remains mandatory.

Injected focus contract:
  focus(StoreFocusRequest, callback) -> None/True (False rejects)
  cancel(StoreFocusRequest) -> any
  optional set_enabled(sid, bool): enable must return exact True; disable is
  revocation and its return value is ignored. Older injected fakes without this
  method retain the existing contract. No source qualification is inferred.
  callback(StoreFocusProof) runs on this object's owner/UI thread.
The scope's document_epoch is the production controller's complete page_epoch
(controller epoch prefix plus verified renderer epoch); connection proof is
independently supplied by the source. No navigation/login/registry write lives
in this module. Existing production controller/engine/transport own all sends.

V3 explicitly means a newly observed SDK MessageReceive delivery after the
listener registration cut, possibly an offline/reconnect redelivery. It is not
a creation-after-enable timestamp or certification that the buyer is human.
Its merchant-echo/system exclusion must not be renamed into the old nonbot or
business-history proofs. All source qualification remains independently owned.
V4 separately means an owned-page CDP text frame after its registration cut,
with loaded IDs excluded and a verified current-model association. It does not
claim an SDK callback, server creation time or classification of other history.
V5 is a separate binary-only contract with those same bounded semantics. Its
official message ID must be independently proven by the owned current model;
no SDK/V4 marker or client ID substitutes for that proof.
V6 explicitly accepts text or binary frames from one held transport and cut;
the source independently proves each format, and shared official IDs dedupe.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import time

from PyQt6.QtCore import QObject, QThread, QTimer, pyqtSignal

from core.reception_ingress import OwnedIngressScope, _identifier, _scope_reason
from core.reception_store_dispatch import (StoreCohort, StoreInboundEvent, StoreFocusAnswer, StoreFocusFailure,
    SDK_DELIVERY_CONTRACT, CDP_DELIVERY_CONTRACT, CDP_BINARY_DELIVERY_CONTRACT,
    CDP_DUAL_DELIVERY_CONTRACT, PDD_NATIVE_DELIVERY_CONTRACT, PDD_PANEL_REVIEW_REASONS,
    event_delivery_contract)
from ui.reception_store_production import StoreProductionNativeAutoReplyController
from ui.reception_auto_reply import store_enable_guard_reason, effective_session
from ui.store_trace import store_trace


SOURCE_CAPABILITY = {
    "schema_version": 1, "contract": "owned_store_realtime_v1", "verified": True,
    "realtime_inbound": True, "complete_cohort": True, "buyer_direction": True,
    "buyer_association": True, "history_classified": True, "automation_classified": True,
    "generation_bound": True, "stoppable": True,
}
SOURCE_CAPABILITY_V2 = {**SOURCE_CAPABILITY, "contract": "owned_store_realtime_v2",
                        "complete_cohort": False, "nonreplaying_registration_cut": True}
SOURCE_CAPABILITY_V3 = {
    "schema_version": 1, "contract": SDK_DELIVERY_CONTRACT, "verified": True,
    "delivery_origin": "sdk_message_receive", "history_semantics": "not_cache_pull_upsert",
    "freshness_semantics": "callback_after_registration",
    "automation_semantics": "exclude_merchant_echo_system", "complete_cohort": False,
    "nonreplaying_registration_cut": True, "identity_verified": True, "buyer_association": True,
    "generation_bound": True, "stoppable": True, "loaded_id_exclusion": True, "protocol_buyer": True,
}
SOURCE_CAPABILITY_CDP_V4 = {
    "schema_version": 1, "contract": CDP_DELIVERY_CONTRACT, "verified": True,
    "delivery_origin": "owned_cdp_websocket_text", "freshness_semantics": "frame_after_registration",
    "history_semantics": "loaded_ids_excluded_other_history_unknown",
    "automation_semantics": "protocol_buyer_excludes_merchant_echo_system",
    "complete_cohort": False, "nonreplaying_registration_cut": True,
    "identity_verified": True, "buyer_association": True, "generation_bound": True,
    "stoppable": True, "loaded_id_exclusion": True, "protocol_buyer": True,
}
SOURCE_CAPABILITY_CDP_BINARY_V5 = {
    **SOURCE_CAPABILITY_CDP_V4,
    "contract": CDP_BINARY_DELIVERY_CONTRACT,
    "delivery_origin": "owned_cdp_websocket_binary",
}
SOURCE_CAPABILITY_CDP_DUAL_V6 = {
    **SOURCE_CAPABILITY_CDP_V4,
    "contract": CDP_DUAL_DELIVERY_CONTRACT,
    "delivery_origin": "owned_cdp_websocket_text_or_binary",
}
# Embedded-page Pinduoduo delivery: same registration-cut admission semantics as
# the SDK contract, but the proof is the owned merchant page's DOM stream rather
# than an SDK MessageReceive callback.
SOURCE_CAPABILITY_PDD = {
    "schema_version": 1, "contract": PDD_NATIVE_DELIVERY_CONTRACT, "verified": True,
    "delivery_origin": "pdd_native_delivery", "history_semantics": "not_cache_pull_upsert",
    "freshness_semantics": "callback_after_registration",
    "automation_semantics": "exclude_merchant_echo_system", "complete_cohort": False,
    "nonreplaying_registration_cut": True, "identity_verified": True, "buyer_association": True,
    "generation_bound": True, "stoppable": True, "loaded_id_exclusion": True, "protocol_buyer": True,
}
_SOURCE_STATUSES = frozenset({"READY", "PAUSED", "STOPPED", "ERROR", "DISCONNECTED",
                             "SCOPE_CHANGED", "UNVERIFIED"})
FOCUS_REJECTION_REASONS = frozenset({"EXPIRED", "FOCUS_UNVERIFIED", "ACCOUNT_UNVERIFIED",
    "SCOPE_CHANGED", "MANUAL_INTERVENTION", "FOCUS_CHANGED", "FOCUS_REJECTION_UNREPORTED"})


@dataclass(repr=False)
class _Run:
    sid: str
    scope: object
    generation: int
    token: object
    held: tuple
    enabled: bool = True
    phase: str = "STARTING"
    reason: str = "EXPLICIT_ENABLE"
    source_started: bool = False
    focus: object = None
    expired_focus: object = None
    cleanup_ok: bool = True
    last_focus_rejection: str | None = None
    controller_pause_signal: str | None = None
    last_recheck_failure: str | None = None
    # 聚焦连续失败退避：常见失败源是人工在输入框留有草稿（"Do not disturb
    # a human editor" 是设计意图，让位必须继续），但无退避时每 5 秒窗口
    # 到期就重试一次，永远撞墙还刷 FOCUS_SUPERSEDED_OR_REJECTED。指数退避
    # 上限 5 分钟；草稿一旦清掉（人工发出或删除），下一轮自动恢复派发。
    focus_retry_at: float = 0.0
    focus_failures: int = 0
    focus_retry_targets: dict[tuple[str, str], float] = field(default_factory=dict)
    realtime_buyer_callback_count: int = 0


class StoreReceptionRuntime(QObject):
    status_changed = pyqtSignal(str, object)

    def __init__(self, host, *, scheduler, controller, source, focus_adapter,
                 clock=time.monotonic, autostart=True, max_sessions=16):
        super().__init__(host)
        if (type(controller) is not StoreProductionNativeAutoReplyController
                or controller.host is not host or controller.scheduler is not scheduler):
            raise ValueError("owned_store_production_controller_required")
        if type(max_sessions) is not int or not 1 <= max_sessions <= 256:
            raise ValueError("bounded_store_runtime_required")
        for method in ("capability", "current_scope", "start", "stop"):
            if not callable(getattr(source, method, None)):
                raise ValueError("store_source_contract_required")
        for signal in ("baseline", "event", "status"):
            if not callable(getattr(getattr(source, signal, None), "connect", None)):
                raise ValueError("store_source_signals_required")
        if not all(callable(getattr(focus_adapter, method, None)) for method in ("focus", "cancel")):
            raise ValueError("store_focus_adapter_required")
        self.host, self.scheduler, self.controller = host, scheduler, controller
        self.source, self.focus_adapter, self.clock = source, focus_adapter, clock
        self.max_sessions, self._runs, self._disposed, self._cursor = max_sessions, {}, False, 0
        self._starting, self._pausing = set(), set()
        self.pending_scanner = None
        # 2026-11-25 积压回补诊断：消费循环前置条件插桩的去重表
        #（每店只记首条，避免 250ms tick 刷屏）。
        self._claim_skip_logged = {}
        source.baseline.connect(self._baseline)
        source.event.connect(self._event)
        source.status.connect(self._source_status)
        controller.status_changed.connect(self._controller_status)
        self.timer = QTimer(self)
        self.timer.setInterval(250)
        self.timer.timeout.connect(self.tick)
        if autostart:
            self.timer.start()

    def _assert_ui(self):
        if QThread.currentThread() != self.thread():
            raise RuntimeError("store_runtime_owner_thread_required")

    def _source_contract(self, sid):
        value = self.source.capability(sid)
        for expected, kind, delivery in ((SOURCE_CAPABILITY, "complete_store_cohort", ""),
                               (SOURCE_CAPABILITY_V2, "nonreplaying_registration_cut", ""),
                               (SOURCE_CAPABILITY_V3, "nonreplaying_registration_cut", SDK_DELIVERY_CONTRACT),
                               (SOURCE_CAPABILITY_PDD, "nonreplaying_registration_cut", PDD_NATIVE_DELIVERY_CONTRACT),
                               (SOURCE_CAPABILITY_CDP_V4, "nonreplaying_registration_cut", CDP_DELIVERY_CONTRACT),
                               (SOURCE_CAPABILITY_CDP_BINARY_V5, "nonreplaying_registration_cut", CDP_BINARY_DELIVERY_CONTRACT),
                               (SOURCE_CAPABILITY_CDP_DUAL_V6, "nonreplaying_registration_cut", CDP_DUAL_DELIVERY_CONTRACT)):
            if (type(value) is dict and set(value) == set(expected)
                    and all(type(value[key]) is type(item) and value[key] == item for key, item in expected.items())):
                return expected["contract"], delivery, kind
        return None

    def _source_baseline_kind(self, sid):
        contract = self._source_contract(sid)
        return contract[-1] if contract is not None else None

    def _capable(self, sid):
        return self._source_baseline_kind(sid) is not None

    def _focus_enabled(self, sid, enabled):
        setter = getattr(self.focus_adapter, "set_enabled", None)
        if setter is None:
            return True  # Existing injected focus adapters have no arm hook.
        if not callable(setter):
            raise ValueError("store_focus_enable_contract_required")
        return setter(sid, enabled)

    def _capture(self, sid, *, require_epoch=True):
        if (self._disposed or self.host._disposed or self.host._host_lock_failed
                or getattr(self.host, "_host_lock", None) is None
                or self.host._host_lock.isLocked() is not True):
            raise ValueError("store_runtime_ownership_unverified")
        source_contract = self._source_contract(sid)
        if source_contract is None:
            raise ValueError("store_runtime_source_unverified")
        value = self.source.current_scope(sid)
        if type(value) is not tuple or len(value) != 2:
            raise ValueError("store_runtime_scope_unverified")
        scope, generation = value
        if type(generation) is not int or not 1 <= generation <= 2147483647:
            raise ValueError("store_runtime_scope_unverified")
        # 2026-11-20 小红书：托管通道没有 QtWebEngine 页面重载语义（owned[3]
        # 固定为 0，见 store_source._owned_xhs），document_epoch 与
        # controller._epochs 无关；且它的 page_url 是
        # walle.xiaohongshu.com/cstools/seller/dashboard，比 _SCOPE_ROUTES 登记的
        # /cstools 更深，_scope_reason 会判 SCOPE_ROUTE_UNVERIFIED。
        # 因此必须在 **reason 与 epoch 两项校验之前**分派，由 _capture_xhs 用
        # 「CDP 端点 + registry 身份」自行核验（见该方法 docstring）。
        if type(scope) is OwnedIngressScope and scope.platform == "xiaohongshu":
            return self._capture_xhs(sid, scope, generation, source_contract)
        if _scope_reason(scope):
            raise ValueError("store_runtime_scope_unverified")
        epoch = self.controller._epochs.get(sid)
        if require_epoch and (type(epoch) is not int or not scope.document_epoch.startswith(str(epoch) + ":")):
            raise ValueError("store_runtime_document_epoch_unverified")
        record, browser = effective_session(self.host, self.controller.core, sid), self.host.browsers.get(sid)
        if (scope.session_id != sid or type(record) is not dict or record.get("identity_verified") is not True
                or (record.get("session_id"), record.get("platform"), record.get("shop_id"), record.get("user_id"))
                != (sid, scope.platform, scope.shop_id, scope.operator_id)
                or record.get("auto_reply_enabled") is not True or type(record.get("ai_enabled")) is not bool
                or self.host.account_states.get(sid) != "verified"
                or self.host.page_states.get(sid, (None,))[0] != "ready"
                or browser is None or browser._disposed
                or type(browser.session) is not dict or browser.session.get("session_id") != sid
                or browser.session.get("platform") != scope.platform):
            raise ValueError("store_runtime_binding_unverified")
        # 路由漂移单独抛出，与账号/绑定变化区分：_recheck 按 route 分类
        # （login 立即停、merchant/other 交 fleet 120s 防抖），不再与其它
        # binding 失败混同后一律 SCOPE_OR_CONTROLLER_CHANGED 立即暂停。
        if browser.current_route_kind != "chat_url":
            raise ValueError("store_runtime_route_unverified")
        page, profile = browser.view.page(), browser.profile
        # SPA 平台（快手/视频号）切换会话会改 URL，但仍在同一接待页内；这里
        # 若要求 live URL 与 scope.page_url 精确相等，就会把「打开会话」误判成
        # 页面被替换 -> _recheck 报 store_runtime_page_unverified -> pause。
        # current_route_kind == chat_url 已在上方 binding 校验兜住「还在接待页」。
        spa = scope.platform in ("kuaishou", "weixin_store")
        # profile 的持久化目录是 setPersistentStoragePath(record["profile_dir"])
        # 写死的（platform_browser.py），与 record["profile_dir"] 同一字符串。
        # Path.resolve() 在 Windows 上走 GetFinalPathNameByHandle（打开文件句柄
        # 的磁盘调用），_capture 每 250ms/店跑一次，串上 registry.get 的重复校验
        # 会把主线程打满。字符串相等即同源，无需每次 resolve；仅当拼写不同（
        # 罕见漂移/等价拼写）才回退 resolve 做规范性比对。
        storage = profile.persistentStoragePath()
        if (page is None or profile is None or page.profile() is not profile
                or (not spa and browser.view.url().toString() != scope.page_url)
                or not storage
                or (storage != record["profile_dir"]
                    and Path(storage).resolve() != Path(record["profile_dir"]).resolve())
                or self.controller.scope_provider(sid) != value):
            raise ValueError("store_runtime_page_unverified")
        held = (browser, page, profile, self.host._identity_epochs.get(sid, 0),
                self.controller._epochs.get(sid), *source_contract)
        return scope, generation, held

    def _capture_xhs(self, sid, scope, generation, source_contract):
        """小红书托管通道的 capture：用 CDP 端点替代 (browser, page, profile)。

        只校验「这条会话确实属于本店、自动接待已开启、客户端调试端口可达」，
        不再要求内嵌页的 profile 目录一致性与 page_states（那套由 QtWebEngine
        预检写入；托管通道没有这些概念）。
        """
        record = effective_session(self.host, self.controller.core, sid)
        if (type(record) is not dict or record.get("identity_verified") is not True
                or (record.get("session_id"), record.get("platform"))
                != (sid, scope.platform)
                or record.get("shop_id") != scope.shop_id
                or record.get("user_id") != scope.operator_id):
            raise ValueError("store_runtime_binding_unverified")
        if record.get("auto_reply_enabled") is not True or type(record.get("ai_enabled")) is not bool:
            raise ValueError("store_runtime_binding_unverified")
        try:
            from core.reception_xiaohongshu_cdp import EvaEndpoint, discover_port
        except Exception as error:
            raise ValueError("store_runtime_page_unverified") from error
        # 复用 fleet.prepare 已注入 host.browsers[sid] 的端点端口：_capture 在
        # tick 里每 250ms 被调用一次，而 discover_port() 要逐个探测最多 9 个端口
        # （单次 0.8s 超时），客户端忙时最坏能耗掉 7s UI 线程。提示端口缺失/失效
        # 时才回退全量扫描。_owned_xhs 用的是同一来源，两边端口一致。
        hint = getattr(self.host.browsers.get(sid), "port", None)
        port = hint if type(hint) is int and hint > 0 else discover_port()
        if port is None:
            raise ValueError("store_runtime_page_unverified")
        # held[0]/[1] 都放端点：_page(browser) 会识别出 .port 且无 .view，
        # 返回 CdpPageAdapter，从而复用整条发送链路。
        endpoint = EvaEndpoint(port=port)
        # held[3] 必须与 _owned_xhs 产出的 owned[3] 一致（固定 0），否则
        # _current() 会判定 held 漂移并反复重建运行态。
        held = (endpoint, endpoint, None, 0,
                self.controller._epochs.get(sid), *source_contract)
        return scope, generation, held

    def _current(self, run, token=None):
        return (not self._disposed and run.enabled and self._runs.get(run.sid) is run
                and (token is None or token is run.token))

    def _publish(self, run):
        self.status_changed.emit(run.sid, self.metadata(run.sid))

    def _recheck(self, run):
        if not self._current(run):
            return False
        try:
            current = self._capture(run.sid)
            if current != (run.scope, run.generation, run.held):
                raise ValueError("store_runtime_scope_changed")
            if self.controller.is_enabled(run.sid) is not True:
                raise ValueError("store_runtime_controller_paused")
            return self._current(run)
        except Exception as error:
            known = {"store_runtime_ownership_unverified", "store_runtime_source_unverified",
                "store_runtime_scope_unverified", "store_runtime_document_epoch_unverified",
                "store_runtime_binding_unverified", "store_runtime_page_unverified",
                "store_runtime_scope_changed", "store_runtime_controller_paused",
                "store_runtime_route_unverified"}
            code = str(error) if type(error) is ValueError else ""
            if code == "store_runtime_route_unverified":
                # 路由漂移按离散事实分类（对齐 core._inspect）：login → AwaitingLogin
                # 立即停；merchant/other 是瞬时导航/重载 → 交 fleet 120s 防抖，只软
                # 暂停（保留 enabled/phase），不再每 250ms 一律
                # _pause("SCOPE_OR_CONTROLLER_CHANGED") 绕过防抖。页面崩溃 error 由
                # 宿主 _page_state_changed 与 binding 校验（page_state!=ready）立即停。
                run.last_recheck_failure = "STORE_RUNTIME_ROUTE_UNVERIFIED"
                route = getattr(self.host.browsers.get(run.sid), "current_route_kind", "other")
                if route == "login":
                    self._pause(run, "LOGIN_REQUIRED")
                elif run.phase == "RUNNING":
                    self._soft_pause(run, "SOURCE_OR_PAGE_NOT_READY")
                else:
                    # 尚在 STARTING/未建立运行态，路由不在接待页无法完成绑定，
                    # 保留原语义立即停，避免卡在 STARTING 永不自愈。
                    self._pause(run, "SCOPE_OR_CONTROLLER_CHANGED")
                return False
            run.last_recheck_failure = code.upper() if code in known else "STORE_RUNTIME_RECHECK_FAILED"
            self._pause(run, "SCOPE_OR_CONTROLLER_CHANGED")
            return False

    def enable(self, sid, enabled):
        self._assert_ui()
        if type(enabled) is not bool:
            raise ValueError("store_runtime_boolean_required")
        if type(sid) is not str or not 0 < len(sid) <= 256:
            return {"enabled": False, "phase": "OFF", "reason": "SESSION_UNVERIFIED", "ready": False, "can_send": False}
        if self._disposed:
            return {"enabled": False, "phase": "OFF", "reason": "DISPOSED", "ready": False, "can_send": False}
        if not enabled:
            self.controller._revoke_pilot(sid)
            previous = self._runs.get(sid)
            if previous is not None:
                self._pause(previous, "EXPLICIT_PAUSE")
            return self.metadata(sid)
        if sid in self._starting or sid in self._pausing:
            return self.metadata(sid)
        self._starting.add(sid)
        try:
            return self._enable_once(sid)
        finally:
            self._starting.discard(sid)

    def _enable_once(self, sid):
        # 2026-11-18 启用失败观测：每个失败出口落日志（此前 OFF/BLOCKED 只
        # 有 reason 码，无法区分卡在 guard/capture/scheduler/controller）。
        def _log(reason, phase):
            try:
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[store_runtime] enable sid={} phase={} reason={}", sid[:12], phase, reason)
            except Exception:
                pass
        previous = self._runs.get(sid)
        if previous is not None and previous.enabled:
            return self.metadata(sid)
        reason = store_enable_guard_reason(self.host, self.controller.core, sid)
        if reason:
            _log(reason, "BLOCKED")
            return {"enabled": False, "phase": "BLOCKED", "reason": reason,
                    "ready": False, "can_send": False}
        if previous is None and len(self._runs) >= self.max_sessions:
            _log("SESSION_LIMIT", "OFF")
            return {"enabled": False, "phase": "OFF", "reason": "SESSION_LIMIT", "ready": False, "can_send": False}
        try:
            # Capability/account/held-page checks precede even lifecycle bind.
            # Binding creates no job/navigation and fixes the initial _epochs
            # prefix before the source/controller full scope is captured.
            self._capture(sid, require_epoch=False)
            # 2026-11-20 小红书：托管会话没有 QtWebEngine browser，用 CDP 端点
            # 替代；controller._page() 会把它转成 CdpPageAdapter 供发送链路复用。
            browser = self.host.browsers.get(sid)
            if browser is None:
                _record = effective_session(self.host, self.controller.core, sid)
                if isinstance(_record, dict) and _record.get("platform") == "xiaohongshu":
                    try:
                        from core.reception_xiaohongshu_cdp import EvaEndpoint, discover_port
                        _port = discover_port()
                        if _port is not None:
                            browser = EvaEndpoint(port=_port)
                    except Exception:
                        browser = None
            self.controller.bind_browser(sid, browser)
            scope, generation, held = self._capture(sid)
            if self.controller._pilot_active(sid):
                allowed = {SDK_DELIVERY_CONTRACT, CDP_DELIVERY_CONTRACT,
                           CDP_BINARY_DELIVERY_CONTRACT, CDP_DUAL_DELIVERY_CONTRACT}
                if (scope.platform != "douyin" or held[-2] not in allowed
                        or held[-1] != "nonreplaying_registration_cut"):
                    _log("PILOT_SOURCE_UNVERIFIED", "BLOCKED")
                    return {"enabled": False, "phase": "BLOCKED", "reason": "PILOT_SOURCE_UNVERIFIED",
                            "ready": False, "can_send": False}
        except Exception as error:
            _log("SOURCE_OR_SCOPE_UNVERIFIED: " + type(error).__name__ + " " + str(error)[:90], "OFF")
            return {"enabled": False, "phase": "OFF", "reason": "SOURCE_OR_SCOPE_UNVERIFIED", "ready": False, "can_send": False}
        run = _Run(sid, scope, generation, object(), held)
        self._runs[sid] = run
        outcome = self.scheduler.arm(scope, generation)
        if outcome.status != "BASELINE_PENDING":
            reason = "SHOP_LIMIT" if outcome.status == "REJECTED" and outcome.reason == "SHOP_LIMIT" else "SCHEDULER_NOT_ARMABLE"
            _log(reason + ":" + str(outcome.status), "PAUSED")
            self._pause(run, reason)
            return self.metadata(sid)
        try:
            self.controller.set_enabled(sid, True)
            if not self._recheck(run):
                _log("RECHECK_FAILED", self.metadata(sid).get("phase", ""))
                return self.metadata(sid)
            # A source may emit events or enter a nested Qt loop from start().
            # Arm focus first, but tick must not dispatch until this exact
            # source start has returned True and the run remains current.
            try:
                focus_ready = self._focus_enabled(sid, True)
            except Exception:
                self._pause(run, "FOCUS_ENABLE_FAILED")
                return self.metadata(sid)
            if not self._current(run):
                return self.metadata(sid)
            if focus_ready is not True:
                self._pause(run, "FOCUS_ENABLE_REJECTED")
                return self.metadata(sid)
            if not self._recheck(run):
                return self.metadata(sid)
            # A synchronous PAUSED/ERROR/baseline/event callback must see this
            # token, and must not be revived when start subsequently returns.
            accepted = self.source.start(sid, run.token)
            if not self._current(run):
                return self.metadata(sid)
            if accepted is not True or not self._recheck(run):
                if self._current(run):
                    self._pause(run, "SOURCE_START_REJECTED")
                return self.metadata(sid)
            state = self.scheduler.metadata(run.scope)
            run.source_started, run.phase = True, "RUNNING"
            run.reason = ("EVENT_QUEUED" if state["queued"] else "BASELINE_READY"
                          if state["status"] == "READY" else "BASELINE_OR_EVENTS_PENDING")
            self._publish(run)
        except Exception:
            self._pause(run, "SOURCE_START_FAILED")
        return self.metadata(sid)

    def _source_run(self, sid, token):
        self._assert_ui()
        if type(sid) is not str:
            return None
        run = self._runs.get(sid)
        return run if run is not None and self._current(run, token) else None

    def pending_context(self, sid):
        """Current explicitly running scope for a separate unanswered read."""
        self._assert_ui()
        run = self._runs.get(sid)
        if (self.controller._pilot_active(sid) or run is None or not self._current(run) or run.phase != "RUNNING" or run.source_started is not True
                or run.scope.platform != "douyin"
                or run.held[-2] not in {CDP_DUAL_DELIVERY_CONTRACT, SDK_DELIVERY_CONTRACT}
                or not self._recheck(run)
                or self.scheduler.metadata(run.scope)["status"] != "READY"):
            return None
        if not self._current(run):
            return None
        return run.scope, run.generation, run.token, run.held[1]

    def submit_pending(self, sid, token, candidate):
        """No wire proof is invented; focus and the sole controller still own send."""
        from core.reception_store_dispatch import StorePendingCandidate, StoreDispatchOutcome
        run = self._source_run(sid, token)
        if run is None:
            return StoreDispatchOutcome("REJECTED", "PENDING_CONTEXT_UNVERIFIED")
        context = self.pending_context(sid)
        if (not self._current(run, token) or context != (run.scope, run.generation, run.token, run.held[1])
                or type(candidate) is not StorePendingCandidate
                or candidate.scope != run.scope or candidate.generation != run.generation):
            return StoreDispatchOutcome("REJECTED", "PENDING_CONTEXT_UNVERIFIED")
        outcome = self.scheduler.observe_pending(candidate)
        if outcome.status == "PAUSED":
            self._pause(run, "RECORD_LIMIT" if outcome.reason == "RECORD_LIMIT" else "EVENT_OR_QUEUE_REJECTED")
        elif self._current(run) and outcome.status == "QUEUED":
            run.reason = "PENDING_REPLY_QUEUED"
            self._publish(run)
        return outcome

    def _baseline(self, sid, token, cohort):
        run = self._source_run(sid, token)
        # Field diagnosis (failure-silent): record every baseline cohort that
        # arrives and exactly which gate drops it (missing run, scope/generation
        # mismatch, held mismatch), so the pinduoduo WAIT state can be pinned to
        # "baseline never emitted" vs "emitted but dropped".
        _scope = getattr(cohort, "scope", None)
        store_trace("_baseline_trace.log", "BASELINE sid=%s shop=%s platform=%s run=%s reason=%s" % (
            sid, getattr(_scope, "shop_id", "?"), getattr(_scope, "platform", "?"),
            run is not None, run.reason if run is not None else "?"))
        if run is None or not self._recheck(run):
            return
        if (type(cohort) is not StoreCohort or _scope_reason(cohort.scope)
                or type(cohort.generation) is not int or cohort.scope != run.scope
                or cohort.scope.session_id != sid or cohort.generation != run.generation):
            store_trace("_baseline_trace.log",
                        "DROP_SCOPE sid=%s shop=%s run_scope=%s cohort_gen=%s run_gen=%s" % (
                            sid, getattr(getattr(cohort, "scope", None), "shop_id", "?"),
                            getattr(run, "scope", None), getattr(cohort, "generation", "?"),
                            getattr(run, "generation", "?")))
            return
        if cohort.baseline_kind != run.held[-1]:
            self._pause(run, "BASELINE_CONTRACT_MISMATCH")
            return
        if type(cohort.delivery_contract) is not str or cohort.delivery_contract != run.held[-2]:
            self._pause(run, "DELIVERY_CONTRACT_MISMATCH")
            return
        outcome = self.scheduler.install_baseline(cohort)
        if outcome.status == "PAUSED":
            self._pause(run, "RECORD_LIMIT" if outcome.reason == "RECORD_LIMIT" else "BASELINE_REJECTED")
        elif self._current(run):
            run.reason = "BASELINE_READY" if outcome.status == "READY" else "BASELINE_UNVERIFIED"
            self._publish(run)

    def _event(self, sid, token, event):
        run = self._source_run(sid, token)
        # Field diagnosis (failure-silent, locals only): record EVERY event
        # arriving here with its readable shop id, whether a run matched and
        # passed the scope gates, then (below) the scheduler outcome. The old
        # probe only logged post-observe results, so a pinduoduo event dropped
        # by the 402-405 scope gates or by a missing run left no trace.
        _scope = getattr(event, "scope", None)
        # 2026-11-26 官方预警收尾诊断：PDD panel 候选投递到 Python 层后
        # 若在任何早退门控被吞，app.log 无任何痕迹。带节流的步骤日志一次
        # 性定位事件到达/门控/准入位置（同店同步骤 30s 一条）。
        def _trace_event(step):
            try:
                import time as _t
                last = getattr(type(self), "_event_trace_last", None)
                if last is None:
                    last = {}
                    type(self)._event_trace_last = last
                key = (sid, step)
                now = _t.monotonic()
                if now - last.get(key, 0.0) < 30.0:
                    return
                last[key] = now
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[store_runtime] event_trace sid={} platform={} step={} msg={}",
                    sid[:12], getattr(_scope, "platform", "?"), step,
                    str(getattr(getattr(event, "message", None), "message_id", ""))[:16])
            except Exception:
                pass
        store_trace("_event_admission_trace.log",
                    "EVENT sid=%s shop=%s platform=%s run=%s gen=%s reason=%s" % (
                        sid, getattr(_scope, "shop_id", "?"), getattr(_scope, "platform", "?"),
                        run is not None, run.generation if run is not None else "?",
                        run.reason if run is not None else "?"))
        _trace_event("arrived")
        if run is None or not self._recheck(run):
            _trace_event("run_or_recheck_failed")
            return
        if (type(event) is not StoreInboundEvent or _scope_reason(event.scope)
                or type(event.generation) is not int or event.scope != run.scope
                or event.scope.session_id != sid or event.generation != run.generation):
            _trace_event("scope_gates_rejected")
            return
        if self.controller._pilot_active(sid):
            allowed = {SDK_DELIVERY_CONTRACT, CDP_DELIVERY_CONTRACT,
                       CDP_BINARY_DELIVERY_CONTRACT, CDP_DUAL_DELIVERY_CONTRACT}
            if (run.scope.platform != "douyin" or event.pending_reply_verified is not False
                    or event_delivery_contract(event) not in allowed
                    or event_delivery_contract(event) != run.held[-2]):
                _trace_event("pilot_rejected")
                return
        if (event.realtime_verified is True and event.direction_verified is True
                and event.direction == "buyer" and event.history is not True
                and event.pending_reply_verified is False):
            run.realtime_buyer_callback_count += 1
        outcome = self.scheduler.observe(event)
        _trace_event("observe_" + str(getattr(outcome, "status", "?")))
        # 2026-11-26 官方预警收尾诊断：PDD panel 候选投递后若被调度器静默
        # 拒绝（REGISTRATION_SEQUENCE/DELIVERY_CONTRACT/DUPLICATE 等），
        # app.log 无任何痕迹；落盘 status/reason 便于一次性定位。
        try:
            if outcome.status != "QUEUED":
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[store_runtime] event_not_admitted sid={} platform={} status={} reason={} msg={}",
                    sid[:12], getattr(_scope, "platform", "?"),
                    outcome.status, outcome.reason,
                    str(getattr(getattr(event, "message", None), "message_id", ""))[:16])
        except Exception:
            pass
        # Field diagnosis: runtime collapses every non-QUEUED outcome to
        # EVENT_NOT_ADMITTED, hiding the scheduler's exact rejection reason.
        # Failure-silent on purpose (locals only, no registry/stderr).
        _scope = getattr(event, "scope", None)
        store_trace("_event_admission_trace.log",
                    "OBSERVE sid=%s shop=%s platform=%s status=%s reason=%s" % (
                        sid, getattr(_scope, "shop_id", "?"), getattr(_scope, "platform", "?"),
                        getattr(outcome, "status", "?"), getattr(outcome, "reason", "?")))
        if outcome.status == "PAUSED":
            self._pause(run, "RECORD_LIMIT" if outcome.reason == "RECORD_LIMIT" else "EVENT_OR_QUEUE_REJECTED")
        elif self._current(run):
            review_reason = PDD_PANEL_REVIEW_REASONS.get(event.kind)
            if review_reason and outcome.reason in {review_reason, "OBLIGATION_NEEDS_HUMAN"}:
                run.reason = review_reason
            elif outcome.status == "SKIPPED" and outcome.reason == "OBLIGATION_AWAITING_CONFIRMATION":
                run.reason = "OBLIGATION_AWAITING_CONFIRMATION"
            else:
                run.reason = "EVENT_QUEUED" if outcome.status == "QUEUED" else "EVENT_NOT_ADMITTED"
            self._publish(run)

    def manual_intervention_focus(self, sid, conversation_id, message_id):
        """A watchdog row can guide an operator, but is not delivery proof."""
        self._assert_ui()
        run = self._runs.get(sid)
        if run is None or not self._current(run) or not self._recheck(run):
            return "STORE_UNAVAILABLE"
        if not _identifier(conversation_id) or not _identifier(message_id):
            return "ANCHOR_UNAVAILABLE"
        return "MANUAL_REVIEW_REQUIRED"

    def _source_status(self, sid, token, kind):
        run = self._source_run(sid, token)
        if run is None:
            return
        if type(kind) is not str or kind not in _SOURCE_STATUSES:
            self._pause(run, "SOURCE_STATUS_UNVERIFIED")
        elif kind != "READY":
            try:
                metadata = self.source.metadata(sid)
                if type(metadata) is not dict:
                    raise ValueError("source_metadata_unverified")
                # Native source omits the flag when there is no known receive
                # warning. Other values cannot establish the receive state.
                receive_unverified = metadata.get("receive_result_unverified", False)
                if type(receive_unverified) is not bool:
                    raise ValueError("source_metadata_unverified")
            except Exception:
                self._pause(run, "SOURCE_STATUS_UNVERIFIED")
                return
            if receive_unverified:
                # 接收结果待核验是真实故障，立即停。
                self._pause(run, "RECEIVE_RESULT_UNVERIFIED")
            else:
                # 源 _retire（scope 漂移/轮询超时等瞬时抖动）已在源侧停过；这里不再
                # 立即 _pause 翻 enabled，只停发送相关动作并标记 source_started=False，
                # 保留 enabled/phase，让 fleet 的 _inspect 读到「源未就绪」→ 120s 防抖。
                self._soft_pause(run, "SOURCE_NOT_READY")
        elif self._recheck(run):
            self._publish(run)

    def _controller_status(self, sid, kind, _text):
        run = self._runs.get(sid)
        if run is not None and self._current(run) and kind in {"PAUSED", "ERROR", "UNAVAILABLE"}:
            store_trace("_pause_trace.log", f"CONTROLLER_STATUS sid={sid[:8]} kind={kind}")
            if run.enabled:
                run.controller_pause_signal = kind
            self._pause(run, "CONTROLLER_PAUSED")

    def _focused(self, run, request, proof):
        self._assert_ui()
        if not self._current(run) or run.focus is not request:
            return
        if not self._recheck(run):
            return
        if not self._current(run) or run.focus is not request:
            return  # Ownership checks may synchronously retire/select another request.
        if run.expired_focus is request:
            return  # A late successful callback cannot revive a failed selection.
        if (type(proof) is StoreFocusFailure and proof.request is request
                and type(proof.reason) is str and proof.reason in {"DEADLINE_EXPIRED", "REQUEST_EXPIRED"}
                and self.clock() < request.expires_at):
            # The adapter's shorter read budget cannot shorten the scheduler's
            # registered lease. No further action/proof is accepted for this request.
            run.expired_focus = request
            self._focus_backoff(run, request)
            run.reason = "FOCUS_SUPERSEDED_OR_REJECTED"
            store_trace("_focus_runtime_trace.log",
                        "FAIL sid=%s reason=%s failures=%s retry_in=%.0fs" % (
                            run.sid[:8], proof.reason, run.focus_failures,
                            run.focus_retry_at - self.clock()))
            self._publish(run)
            return
        run.focus, run.expired_focus = None, None
        ticket = self.scheduler.focus_complete(request, proof)
        if ticket is None:
            state = self.scheduler.metadata(run.scope)
            if state["status"] == "PAUSED":
                # Cleanup pauses the scheduler again with EXPLICIT_PAUSE. Keep
                # the first actual rejection before those synchronous actions
                # can overwrite its reason; this never changes admission.
                if getattr(run, "last_focus_rejection", None) is None:
                    reason = state.get("reason")
                    run.last_focus_rejection = (reason if type(reason) is str
                        and reason in FOCUS_REJECTION_REASONS else "FOCUS_REJECTION_UNREPORTED")
                self._pause(run, "FOCUS_RECHECK_REJECTED")
            elif self._current(run):
                if (type(proof) is StoreFocusAnswer
                        and state.get("reason") in {"OBLIGATION_CLOSED", "OBLIGATION_AWAITING_CONFIRMATION"}):
                    run.reason = state["reason"]
                    self._publish(run)
                    return
                if state.get("reason") != "TARGET_BUYER_UNVERIFIED":
                    self._focus_backoff(run, request)
                run.reason = "FOCUS_SUPERSEDED_OR_REJECTED"
                # 2026-11-25 积压回补诊断：focus_complete 失败的具体原因
                # （scheduler 侧 state.reason / 队列状态），聚焦连续失败的
                # 真机根因定位钥匙。
                try:
                    st = self.scheduler.metadata(run.scope)
                    store_trace("_focus_runtime_trace.log",
                                "REJECT sid=%s failures=%s retry_in=%.0fs reason=%s queued=%s"
                                % (run.sid[:8], run.focus_failures,
                                   run.focus_retry_at - self.clock(),
                                   st.get("reason"), st.get("queued")))
                except Exception:
                    store_trace("_focus_runtime_trace.log",
                                "REJECT sid=%s failures=%s retry_in=%.0fs reason=metadata_error"
                                % (run.sid[:8], run.focus_failures,
                                   run.focus_retry_at - self.clock()))
                self._publish(run)
            return
        if self.clock() >= run.focus_retry_at:
            run.focus_failures = 0
            run.focus_retry_targets.clear()
        outcome = self.scheduler.handoff(ticket, self.controller)
        if not self._current(run):
            return
        if outcome.status == "PAUSED":
            self._pause(run, "CONTROLLER_HANDOFF_REJECTED")
        else:
            run.reason = outcome.reason
            self._publish(run)

    def _focus_backoff(self, run, request):
        """Exponential stand-down after consecutive focus failures.

        Keep pending work on the original backoff. Fresh live work for
        other targets still has to pass the existing focus and editor checks.

        The stand-down is measured in focus-lease periods so it always
        outlives the registered lease: a backoff shorter than ``focus_timeout``
        would expire while the failed request still owns the lease, so the
        lease alone gates the retry and the stand-down never actually delays
        anything (this bit when focus_timeout grew from 8s to 12s, making the
        second-failure 10s backoff shorter than the lease).
        """
        lease = getattr(self.scheduler, "focus_timeout", 12.0)
        now = self.clock()
        run.focus_failures = min(int(getattr(run, "focus_failures", 0)) + 1, 9)
        run.focus_retry_at = now + min(lease * (2 ** (run.focus_failures - 1)), 300.0)
        run.focus_retry_targets = {target: deadline for target, deadline in run.focus_retry_targets.items()
                                   if now < deadline}
        message = request.event.message
        run.focus_retry_targets[(message.buyer_id, message.conversation_id)] = run.focus_retry_at

    def tick(self):
        self._assert_ui()
        if self._disposed:
            return
        scanner = getattr(self, "pending_scanner", None)
        if scanner is not None:
            scanner.tick()
            if self._disposed:
                return
        self.scheduler.expire()
        candidates = sorted(sid for sid, run in self._runs.items() if run.enabled)
        for sid in candidates:
            run = self._runs[sid]
            if not self._recheck(run):
                continue
            if (run.focus is not None and self.scheduler.metadata(run.scope)["status"] == "READY"
                    and not self.scheduler.owns_focus_request(run.focus)):
                # expire() retired this request before its renderer callback.
                # Clear only that pending action; a late callback cannot claim
                # the next buyer's focus lease.
                retired, run.focus, run.expired_focus = run.focus, None, None
                try:
                    self.focus_adapter.cancel(retired)
                except Exception:
                    self._pause(run, "FOCUS_START_FAILED")
                    continue
                if not self._recheck(run):
                    continue
            if self.scheduler.metadata(run.scope)["status"] == "PAUSED":
                self._pause(run, "SCHEDULER_PAUSED")
        for offset in range(len(candidates)):
            index = (self._cursor + offset) % len(candidates)
            run = self._runs[candidates[index]]
            if (not self._current(run) or run.phase != "RUNNING" or run.source_started is not True
                    or run.focus is not None or not self.controller.can_accept_target(run.sid)):
                # 2026-11-25 积压回补诊断：消费循环的前置条件挡住了
                # next_target 调用（claim_trace 从未出现——队列项在
                # expire() 里过期清除），记录首个不满足的分量定位卡点。
                if (self._current(run) and self.scheduler.metadata(run.scope).get("queued")
                        and not self._claim_skip_logged.get(run.sid)):
                    self._claim_skip_logged[run.sid] = True
                    try:
                        store_trace("_claim_trace.log",
                                    "PRECONDITION sid=%s phase=%s source_started=%s focus=%s "
                                    "can_accept=%s focus_retry_in=%.1f"
                                    % (run.sid, run.phase, run.source_started,
                                       run.focus is not None,
                                       self.controller.can_accept_target(run.sid),
                                       run.focus_retry_at - self.clock()))
                    except Exception:
                        pass
                continue
            now = self.clock()
            if now < run.focus_retry_at:
                cooling = {target for target, deadline in run.focus_retry_targets.items() if now < deadline}
                request = self.scheduler.next_target(run.scope, run.generation, realtime_excluding=cooling)
            else:
                request = self.scheduler.next_target(run.scope, run.generation)
            if request is None:
                # Fault-safe diagnostic: if this shop has queued work but
                # next_target returns None, log why (state.active stuck / turns
                # empty / status not READY) so the silent QUEUED->DUPLICATE
                # loss can be pinned without guessing.
                try:
                    st = self.scheduler.metadata(run.scope)
                    if st.get("queued"):
                        store_trace("_claim_trace.log",
                                    "SKIP sid=%s status=%s queued=%s reason=%s" % (
                                        run.sid, st.get("status"), st.get("queued"), st.get("reason")))
                except Exception:
                    pass
                continue
            self._cursor = (index + 1) % len(candidates)
            run.focus, run.reason = request, "FOCUS_PENDING"
            self._publish(run)
            if not self._current(run) or run.focus is not request or not self._recheck(run):
                break
            try:
                accepted = self.focus_adapter.focus(request, lambda proof, r=run, q=request: self._focused(r, q, proof))
                if accepted is False and self._current(run) and run.focus is request:
                    if self.clock() >= request.expires_at:
                        self.focus_adapter.cancel(request)
                        self._focused(run, request, StoreFocusFailure(request, "REQUEST_EXPIRED"))
                    else:
                        self._pause(run, "FOCUS_START_REJECTED")
            except Exception:
                if self._current(run):
                    self._pause(run, "FOCUS_START_FAILED")
            break

    def _soft_pause(self, run, reason):
        """源瞬时抖动（_retire 已停源）时：只停发送相关动作，保留 enabled/phase，
        让 fleet 的 _inspect 读到「源未就绪」→ 120s 防抖决定是否真正暂停。

        与 _pause 的区别：不翻转 run.enabled、不改 phase、不调 controller.set_enabled(False)
        —— 那正是导致 fleet 立即 _stop 的连锁起点。源侧已在 _retire 里停过，无需重复 source.stop。

        _recheck 在 tick 里每 250ms 调用一次，路由漂移会重复触发；已经软暂停
        （enabled=True 且 source_started=False）时只更新 reason，不重复调度清理动作。
        """
        if not run.enabled:
            return
        if run.source_started is False:
            run.reason = reason
            return
        run.source_started = False
        run.reason = reason
        store_trace("_pause_trace.log", "SOFT_PAUSE sid=%s reason=%s" % (run.sid[:8], reason))
        self._pausing.add(run.sid)
        pending, run.focus, run.expired_focus = run.focus, None, None
        actions = [(self._focus_enabled, (run.sid, False)),
                   (self.scheduler.pause, (run.scope, "EXPLICIT_PAUSE"))]
        if pending is not None:
            actions.insert(0, (self.focus_adapter.cancel, (pending,)))
        try:
            for action, args in actions:
                try:
                    action(*args)
                except Exception:
                    run.cleanup_ok = False
            self._publish(run)
        finally:
            self._pausing.discard(run.sid)

    def _pause(self, run, reason):
        # Revoke lifecycle permission first. stop/cancel/disable can emit
        # synchronous callbacks or raise; every cleanup still runs afterwards.
        if not run.enabled:
            return
        self.controller._revoke_pilot(run.sid)
        run.enabled, run.phase, run.reason = False, "PAUSED", reason
        store_trace("_pause_trace.log", "PAUSE sid=%s reason=%s recheck=%s" % (
            run.sid[:8], reason, run.last_recheck_failure), stack=True)
        self._pausing.add(run.sid)
        pending, run.focus, run.expired_focus = run.focus, None, None
        actions = [(self._focus_enabled, (run.sid, False)),
                   (self.source.stop, (run.sid, run.token)),
                   (self.scheduler.pause, (run.scope, "EXPLICIT_PAUSE")),
                   (self.controller.set_enabled, (run.sid, False))]
        if pending is not None:
            actions.insert(1, (self.focus_adapter.cancel, (pending,)))
        try:
            for action, args in actions:
                try:
                    action(*args)
                except Exception:
                    run.cleanup_ok = False
            run.source_started = False
            self._publish(run)
        finally:
            self._pausing.discard(run.sid)

    def metadata(self, sid):
        run = self._runs.get(sid) if type(sid) is str else None
        if run is None:
            return {"enabled": False, "phase": "OFF", "reason": "NOT_ENABLED", "ready": False,
                    "can_send": False, "last_focus_rejection": None}
        state = self.scheduler.metadata(run.scope)
        rejection = getattr(run, "last_focus_rejection", None)
        if rejection is not None and (type(rejection) is not str or rejection not in FOCUS_REJECTION_REASONS):
            rejection = "FOCUS_REJECTION_UNREPORTED"
        result = {"enabled": run.enabled, "phase": run.phase, "reason": run.reason,
                "ready": bool(run.enabled and run.source_started is True and run.phase == "RUNNING" and state["status"] == "READY"),
                "source_started": run.source_started, "focus_pending": run.focus is not None,
                "queued": state["queued"], "in_flight": state["in_flight"],
                "realtime_buyer_callback_count": run.realtime_buyer_callback_count,
                "cleanup_ok": run.cleanup_ok, "can_send": False, "last_focus_rejection": rejection,
                "last_recheck_failure": run.last_recheck_failure,
                "controller_pause_signal": run.controller_pause_signal if run.reason == "CONTROLLER_PAUSED" else None}
        if run.held[-2] == SDK_DELIVERY_CONTRACT:
            result.update(delivery_contract=SDK_DELIVERY_CONTRACT, delivery_origin="sdk_message_receive",
                history_semantics="not_cache_pull_upsert", freshness_semantics="callback_after_registration",
                automation_semantics="exclude_merchant_echo_system", may_include_offline_delivery=True,
                created_after_enable_verified=False, buyer_human_verified=False)
        elif run.held[-2] == PDD_NATIVE_DELIVERY_CONTRACT:
            result.update(delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT, delivery_origin="pdd_native_delivery",
                history_semantics="not_cache_pull_upsert", freshness_semantics="callback_after_registration",
                automation_semantics="exclude_merchant_echo_system", may_include_offline_delivery=True,
                created_after_enable_verified=False, buyer_human_verified=False)
        elif run.held[-2] == CDP_DELIVERY_CONTRACT:
            result.update(delivery_contract=CDP_DELIVERY_CONTRACT, delivery_origin="owned_cdp_websocket_text",
                history_semantics="loaded_ids_excluded_other_history_unknown", freshness_semantics="frame_after_registration",
                automation_semantics="protocol_buyer_excludes_merchant_echo_system", may_include_offline_delivery=True,
                created_after_enable_verified=False, buyer_human_verified=False)
        elif run.held[-2] == CDP_BINARY_DELIVERY_CONTRACT:
            result.update(delivery_contract=CDP_BINARY_DELIVERY_CONTRACT, delivery_origin="owned_cdp_websocket_binary",
                history_semantics="loaded_ids_excluded_other_history_unknown", freshness_semantics="frame_after_registration",
                automation_semantics="protocol_buyer_excludes_merchant_echo_system", may_include_offline_delivery=True,
                created_after_enable_verified=False, buyer_human_verified=False)
        elif run.held[-2] == CDP_DUAL_DELIVERY_CONTRACT:
            result.update(delivery_contract=CDP_DUAL_DELIVERY_CONTRACT, delivery_origin="owned_cdp_websocket_text_or_binary",
                history_semantics="loaded_ids_excluded_other_history_unknown", freshness_semantics="frame_after_registration",
                automation_semantics="protocol_buyer_excludes_merchant_echo_system", may_include_offline_delivery=True,
                created_after_enable_verified=False, buyer_human_verified=False)
        scanner = getattr(self, "pending_scanner", None)
        platform = getattr(run.scope, "platform", None)
        if platform == "pinduoduo" and run.held[-2] == PDD_NATIVE_DELIVERY_CONTRACT:
            result["pending_replies"] = {
                "phase": "SOURCE_MANAGED" if result["ready"] else "WAIT" if run.enabled else "OFF",
                "can_send": False}
            if result["ready"]:
                try:
                    count = self.source.metadata(sid).get("panel_candidate_sample_count")
                except Exception:
                    count = None
                if type(count) is int and 0 <= count <= 100:
                    result["pending_replies"].update(coverage="PARTIAL_SAMPLE", candidate_count=count)
        elif (platform == "douyin" and scanner is not None
              and run.held[-2] in {CDP_DUAL_DELIVERY_CONTRACT, SDK_DELIVERY_CONTRACT}):
            result["pending_replies"] = scanner.metadata(sid)
        else:
            result["pending_replies"] = {"phase": "UNSUPPORTED", "can_send": False}
        if callable(getattr(self.scheduler, "diagnostics", None)):
            result["dispatch_diagnostics"] = self.scheduler.diagnostics(run.scope)
        return result

    def dispose(self):
        self._assert_ui()
        if self._disposed:
            return
        self.timer.stop()
        self._disposed = True
        scanner = getattr(self, "pending_scanner", None)
        if scanner is not None:
            scanner.dispose()
        for run in tuple(self._runs.values()):
            self._pause(run, "DISPOSED")
