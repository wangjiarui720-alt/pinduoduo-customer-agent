"""Explicit multi-shop preparation and admission over the original backends."""
from __future__ import annotations

import time
import json
import re
import math
import os
from pathlib import Path
from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_fleet import FLEET_REASONS, ReceptionFleet
from core.reception_routes import chat_handoff_url, reception_page_kind
from ui.reception_auto_reply import store_enable_guard_reason
from ui.reception_login_state import has_confirmed_login_expiry
from ui.reception_page_pool import PagePoolConfig, PagePoolPolicy

# 2026-11-14 强制接管：这些原因确实需要用户配合（扫码登录/账号不符/停止
# 待核验/同店冲突等），取消接管意图挂起等人工；其余预检拒绝一律视为瞬时
# 故障退避重试——页面未回接待页、来源未就绪属系统可自愈环节，不应停滞。
_MANUAL_PREPARE_REASONS = frozenset({"LOGIN_REQUIRED", "ACCOUNT_MISMATCH",
    "STOP_UNVERIFIED", "PLATFORM_UNSUPPORTED", "SESSION_UNVERIFIED",
    "AUTOMATIC_SEND_UNSUPPORTED", "PDD_AUTH_EXPIRED", "PDD_AUTH_FAILED",
    "PDD_LEGACY_BINDING_REQUIRED", "PDD_ACCOUNT_MISSING_OR_AMBIGUOUS",
    "PDD_ACCOUNT_ENGINE_CONFLICT", "SHOP_REMOVAL_PENDING", "DUPLICATE_ACCOUNT",
    "SHOP_ALREADY_ACTIVE", "STORE_DELIVERY_UNVERIFIED", "DELIVERY_UNVERIFIED",
    "STORE_GUARD_UNAVAILABLE", "STORE_GUARD_IDENTITY_UNVERIFIED", "PLATFORM_MISMATCH"})
_TRANSIENT_ADMISSION_REASONS = frozenset({"SOURCE_OR_PAGE_NOT_READY", "SCOPE_OR_CONTROLLER_CHANGED",
    "AUTH_OR_SOURCE_FAILED"})
# 启动等待自愈重载：连续 N 次启动超时（页面缓存初始化停滞）后重载一次页面，
# 冷却窗口内不重复。
_STARTUP_RELOAD_THRESHOLD = 3
_STARTUP_RELOAD_COOLDOWN = 600.0
_STARTUP_CACHE_STALL_SECONDS = 90.0
# 运行时停顿自愈：RUNNING 店页面崩溃(error)/收包轮询停顿持续超过该时长后，
# 先页内 reload 重新物化 renderer；冷却复用 _STARTUP_RELOAD_COOLDOWN。
_RUNTIME_STALL_RELOAD_AFTER = 120.0
# 源未就绪但页面正常（源订阅失败/已 retire 但 page_state 仍 ready）的软暂停店：
# 在 120s 防抖到期前更早 reload 恢复，避免落入 SOURCE_OR_PAGE_NOT_READY 暂停。
_SOURCE_NOT_READY_RELOAD_AFTER = 60.0
# 聚焦读取停顿（SDK target reader 回调不返回）更紧急：它卡住的是「买家消息
# 已入队但发送不出来」，直接影响 3 分钟回复率。用更短的阈值尽早 reload 恢复，
# 保证 180 秒窗口内能完成重载+重试。
_FOCUS_STALL_RELOAD_AFTER = 30.0
_STARTUP_MERCHANT_WAIT_SECONDS = 15.0
_SAVED_FEIGE_LOGIN_PARK_GRACE_SECONDS = 60.0
_LAUNCH_FAST_GAP_SECONDS = 10.0
_LAUNCH_NORMAL_GAP_SECONDS = 25.0


def _pilot_active(host, sid):
    core = getattr(getattr(host, "auto_controller", None), "core", None)
    active = getattr(core, "pilot_active", None)
    result = False if not callable(active) else active(sid)
    if type(result) is not bool:
        raise ValueError("pilot_state_unverified")
    # Keep suppressing persistent preference writes while the pilot's guard
    # is held, even if its permission was just revoked during shutdown.
    return result or (getattr(host, "_pilot_guard_token", None) is not None
                      and getattr(host, "_pilot_guard_sid", "") == sid)


def _explicit_pause_path(registry=None):
    """Keep the pause beside the session registry; None means "do not persist".

    There is deliberately no fallback to the shipped runtime directory: a fake
    registry in a test would then write into it and leak a pause (or a stale
    session id) into the real application. Persistence is best effort anyway,
    so a registry without its own path simply keeps the pause in memory.
    """
    path = getattr(registry, "path", None)
    if path is None:
        return None
    try:
        return Path(path).expanduser().resolve().parent / "reception_explicit_pause.json"
    except Exception:
        return None


def _read_reception_switches(registry=None):
    """Legacy files contain only paused IDs. Older clients ignore the scope record."""
    target = _explicit_pause_path(registry)
    if target is None:
        return set(), None, set()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set(), None, set()
    if not isinstance(raw, list):
        return set(), None, set()
    paused = {item for item in raw if isinstance(item, str)}
    scope = raw[-1] if raw and isinstance(raw[-1], dict) else {}
    follow = scope.get("follow_new_shops")
    if type(follow) is not bool:
        return paused, None, set()
    enabled = scope.get("individually_enabled", [])
    exceptions = set()
    if not follow and isinstance(enabled, list):
        exceptions = {sid for sid in enabled if isinstance(sid, str) and sid not in paused}
    return paused, follow, exceptions


def _read_explicit_pause(registry=None):
    return _read_reception_switches(registry)[0]


def _write_explicit_pause(sids, registry=None, *, follow_new=None, individually_enabled=()):
    target = _explicit_pause_path(registry)
    if target is None:
        return
    try:
        payload = sorted(sids)
        if follow_new is not None:
            scope = {"follow_new_shops": follow_new}
            if not follow_new:
                scope["individually_enabled"] = sorted(individually_enabled)
            payload.append(scope)
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + ".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, target)
    except OSError:
        # Best effort only; the in-process pause still holds until shutdown.
        pass


_PREFLIGHT_CODES = FLEET_REASONS | frozenset({"PDD_ADAPTER_DISPOSED", "PDD_LEGACY_BINDING_REQUIRED",
    "PDD_ACCOUNT_MISSING_OR_AMBIGUOUS", "PDD_ACCOUNT_ENGINE_CONFLICT", "PDD_ACCOUNT_SESSION_CONFLICT",
    "PDD_WORKER_START_REJECTED", "PDD_PREPARE_FAILED", "PDD_AUTH_EXPIRED", "PDD_CONNECTION_FAILED",
    "PDD_SOURCE_AUTH_FAILED", "PDD_SOURCE_AUTH_TIMEOUT", "PDD_CONNECTION_STOPPED",
    "PREFLIGHT_REJECTED", "PREFLIGHT_FAILED", "AUTH_OR_SOURCE_FAILED", "XHS_CLIENT_NOT_READY"})


TRANSIENT_RETIRE_REASONS = frozenset({"ACCOUNT_CHECK_TIMEOUT", "SOCKET_DISCONNECTED",
    "SOCKET_ERROR", "SOCKET_TIMEOUT", "COMMAND_TIMEOUT"})
RECOVERY_PHASES = frozenset({"OFF", "ACTIVE", "WAIT_CLEANUP", "WAIT_PROOF",
    "RETRY_WAIT", "PREPARING", "BLOCKED"})
RECOVERY_REASONS = TRANSIENT_RETIRE_REASONS | frozenset({"OFF", "EXPLICIT_START", "BACKEND_READY",
    "WAIT_CLEANUP", "WAIT_PROOF", "RETRY_WAIT", "RECONNECT_PREPARING",
    "RECOVERY_BINDING_CHANGED", "RECOVERY_IDENTITY_REJECTED", "RECOVERY_STOP_UNVERIFIED",
    "RECOVERY_CLEANUP_UNCONFIRMED", "RECOVERY_CAUSE_REJECTED", "RECOVERY_BACKEND_STOPPED",
    "RECOVERY_RETRY_FAILED", "SHOP_ALREADY_ACTIVE", "DUPLICATE_ACCOUNT", "SHOP_REMOVAL_PENDING",
    "PDD_TITAN_STREAM_ENDED", "PDD_TITAN_CONNECTION_CLOSED", "START_CACHE_NOT_READY",
    "BACKEND_BASELINE_PENDING", "RECOVERY_BACKEND_STALLED", "STARTUP_WAIT_RETRY",
    "STORE_DELIVERY_UNVERIFIED", "STOP_UNVERIFIED"})
PDD_TRANSIENT_RETIRE_REASONS = frozenset({"PDD_TITAN_STREAM_ENDED", "PDD_TITAN_CONNECTION_CLOSED"})


class DouyinFleetAdapter:
    platform = "douyin"
    # 2026-11-18 平台能力声明（P0 泛化）：此前恢复/自愈/收据/ pilot 各环节
    # 硬编码 "douyin"/"pinduoduo" 字面量，新平台接入时每处都要人工判断。
    # 能力语义：
    # - uses_intent: 参与浏览器型恢复意图链（依赖 page_states/store_source）
    # - supports_page_resume: 页面重载自愈许可（依赖内嵌 browser）
    # - supports_receipt_resume: 送达回执恢复（DELIVERY_UNVERIFIED 自愈）
    # - pilot_enforced: pilot 模式下强制要求 ai_enabled
    # - legacy_titan_intents: legacy Titan intent 准入路径（pdd 历史语义）
    uses_intent = True
    supports_page_resume = True
    supports_receipt_resume = True
    pilot_enforced = True
    legacy_titan_intents = False

    def __init__(self, host):
        self.host = host

    def prepare(self, sid):
        browser = self.host.ensure_session_browser(sid)
        browser.open()
        # 2026-11-14 强制接管：已核验登录但页面不在接待路由时，自动导航回
        # 接待页——系统可自愈环节，不应让用户手动操作。仅本店登录核验通过
        # 时触发；若实际登录已过期，导航会落在登录页，预检按 LOGIN_REQUIRED
        # 快速失败提示扫码，不会反复导航。
        try:
            record = self.host.registry.get(sid) or {}
            if (record.get("identity_verified") is True
                    and self.host.account_states.get(sid) == "verified"
                    and browser.current_route_kind != "chat_url"):
                browser.return_to_entry()
        except Exception:
            pass
        return True

    def inspect(self, sid):
        host, record = self.host, self.host.registry.get(sid) or {}
        result = {key: record.get(key) for key in
                  ("session_id", "platform", "shop_id", "user_id", "identity_verified")}
        result.update(ready=False, can_send=False)
        browser = host.browsers.get(sid)
        page_state = host.page_states.get(sid, (None,))[0]
        # 离散页面信号，供 core 把「未就绪」分类为登录页/页面崩溃/瞬时源抖动，
        # 而不是一律压成 SOURCE_OR_PAGE_NOT_READY（见 core/reception_fleet._inspect）。
        result["route"] = getattr(browser, "current_route_kind", None) if browser is not None else None
        result["page_state"] = page_state
        result["account_state"] = host.account_states.get(sid)
        # 离散初始化/接收信号：core 据此把「未就绪」进一步分为 Initializing
        # （浏览器/运行时尚未建立）、接收待核验（真实故障，立即停）与瞬时源抖动。
        result["browser_ready"] = browser is not None and not getattr(browser, "_disposed", True)
        result["store_runtime_ready"] = host.store_runtime is not None
        source = getattr(host, "store_source", None)
        try:
            source_meta = getattr(source, "metadata", lambda _sid: {})(sid)
            result["receive_result_unverified"] = bool(
                isinstance(source_meta, dict) and source_meta.get("receive_result_unverified", False))
        except Exception:
            result["receive_result_unverified"] = False
        if (host._disposed or record.get("platform") != self.platform or browser is None
                or getattr(browser, "_disposed", True) or host.account_states.get(sid) != "verified"
                or page_state != "ready"
                or browser.current_route_kind != "chat_url" or host.store_runtime is None):
            return result
        capability = host.auto_controller.capability(sid)
        result["ready"] = (record.get("identity_verified") is True
            and capability.get("can_observe") is True and host.store_runtime._capable(sid) is True)
        result["can_send"] = result["ready"] and capability.get("can_send") is True
        return result

    def set_enabled(self, sid, enabled):
        pilot = _pilot_active(self.host, sid)
        if enabled:
            core = getattr(getattr(self.host, "auto_controller", None), "core", None)
            if pilot:
                active = getattr(core, "pilot_active", None)
                if not callable(active) or active(sid) is not True:
                    # 2026-11-18 拒绝原因落日志（回弹排查）。
                    from utils.logger_loguru import get_logger
                    get_logger(__name__).warning("[fleet] enable rejected sid={} pilot_permission_revoked", sid[:12])
                    raise RuntimeError("pilot_permission_revoked")
            guard_reason = store_enable_guard_reason(self.host, core, sid)
            if guard_reason:
                # 2026-11-18 拒绝原因落日志（回弹排查）。
                from utils.logger_loguru import get_logger
                get_logger(__name__).warning(
                    "[fleet] enable rejected sid={} guard={}", sid[:12], guard_reason)
                raise RuntimeError("store_guard_not_clear")
        if not pilot:
            try:
                self.host.registry.set_reply_policy(sid, auto_reply_enabled=enabled)
            except Exception:
                # The built-in registry writes synchronously on the owner
                # thread. If an explicit pause cannot be saved, still attempt
                # to revoke its runtime. The original error must propagate so
                # callers retain STOP_UNVERIFIED. A failed enable never starts.
                if enabled is False and type(self.host.registry) is EmbeddedSessionRegistry:
                    try:
                        self.host._set_auto_enabled(sid, False)
                    except Exception:
                        pass  # The propagated error leaves the stop unverified.
                raise
        return self.host._set_auto_enabled(sid, enabled)

    def stop_runtime(self, sid):
        """Revoke reception after an automatic fault without changing preference."""
        return self.host._set_auto_enabled(sid, False)

    def metadata(self, sid):
        result = dict(self.host.store_runtime.metadata(sid))
        result["unverified_dispatch"] = self.host.auto_controller.has_unverified_dispatch(sid) is True
        pending = getattr(self.host.auto_controller, "dispatch_pending", None)
        result["dispatch_pending"] = callable(pending) and pending(sid) is True
        return result


def _build_adapters(host):
    """2026-11-18 P0 泛化：平台 adapter 注册点——新平台适配器在此追加。
    """
    return {"douyin": DouyinFleetAdapter(host),
            "pinduoduo": PinduoduoFleetAdapter(host),
            # 2026-11-18 快语（快手）：内嵌页契约与 pdd 同构（IIFE reader
            # + single 发送）。v1 保守：无浏览器型恢复意图、无回执自愈
            # （快语发送确认靠 snapshot composer 清空，不走 DELIVERY_
            # UNVERIFIED 自愈路径）、pilot 不强制。
            "kuaishou": PinduoduoFleetAdapter(host, platform="kuaishou",
                                              uses_intent=False,
                                              supports_page_resume=False,
                                              supports_receipt_resume=False,
                                              pilot_enforced=False,
                                              legacy_titan_intents=False),
            # 2026-11-18 微信小店（store.weixin.qq.com/shop/kf 客服页）：
            # 内嵌页契约同构，v1 与快语同保守策略（原生 textarea 发送后
            # composer 清空确认，无回执自愈）。
            "weixin_store": PinduoduoFleetAdapter(host, platform="weixin_store",
                                                 uses_intent=False,
                                                 supports_page_resume=False,
                                                 supports_receipt_resume=False,
                                                 pilot_enforced=False,
                                                 legacy_titan_intents=False),
            # 2026-11-20 小红书：工作台在外部 Electron 客户端（walle/cstools），
            # 无 QtWebEngine page，必须走 CDP 托管通道，故用专用 adapter。
            "xiaohongshu": XiaohongshuFleetAdapter(host, platform="xiaohongshu",
                                                   uses_intent=False,
                                                   supports_page_resume=False,
                                                   supports_receipt_resume=False,
                                                   pilot_enforced=False,
                                                   legacy_titan_intents=False)}


class PinduoduoFleetAdapter(DouyinFleetAdapter):
    """Embedded-page Pinduoduo delivery reuses the same owned-store runtime path."""
    platform = "pinduoduo"
    # pdd 无浏览器型恢复意图（pending 循环 re-probe）；有送达回执自愈；
    # legacy Titan intent 准入保留（_pdd_intents 现恒空，仅历史语义）。
    uses_intent = False
    supports_page_resume = False
    supports_receipt_resume = True
    pilot_enforced = False
    legacy_titan_intents = True

    # 2026-11-18 快语复用本 adapter（内嵌页契约同构），能力按平台覆盖：
    # 构造参数允许 _build_adapters 生成快语变体（无回执自愈等）。
    def __init__(self, host, platform=None, **capabilities):
        super().__init__(host)
        if platform:
            self.platform = platform
        # Only the embedded Pinduoduo listener can prove an idle unsubscribe
        # across identity rechecks. Other adapters reuse this class.
        self.supports_identity_timeout_resume = self.platform == "pinduoduo"
        for key, value in capabilities.items():
            setattr(self, key, value)


class XiaohongshuFleetAdapter(PinduoduoFleetAdapter):
    """小红书：客服工作台跑在外部 Electron 客户端（walle/cstools）里。

    与内嵌页平台的根本差异：没有 QtWebEngine browser/page，也没有内嵌页预检
    写入的 account_states/page_states。这里覆盖 prepare/inspect 两处强依赖，
    改以 CDP 端点可达性判定；metadata/stop_runtime/set_enabled 沿用父类
    （它们不读 browser，只走 store_runtime）。

    prepare 会把 ``EvaEndpoint`` 放进 ``host.browsers[sid]``：托管会话没有
    Qt page，而 OwnedNativeStoreSource._tick_once 轮询 host.browsers，这是让托管会话进入
    source 主循环的最小改动点。端点只带 port/exe 字段，被误当 browser 使用时
    会抛 AttributeError，由各调用点既有 try/except 兜住，不会静默走错分支。
    """

    platform = "xiaohongshu"
    # 托管平台没有 uses_intent 自愈入口：必须由 start() 主动补建预检任务，
    # 否则 _pending 会让 start() 永久跳过（见 start() 内同名判断）。
    requires_preflight_first = True

    def _gate_log(self, sid, gate):
        """inspect 提前返回时记录是哪一项守卫拦下的（5s 节流，便于现场排障）。"""
        try:
            import time
            now = time.time()
            if now - getattr(self, "_gate_ts", 0) < 5.0:
                return
            self._gate_ts = now
            from utils.logger_loguru import get_logger
            get_logger(__name__).warning(
                "[fleet] xhs_inspect_gate sid={} gate={} endpoint={} browsers_has={}",
                sid[:12], gate,
                type(self.host.browsers.get(sid)).__name__,
                sid in self.host.browsers)
        except Exception:
            pass

    def prepare(self, sid):
        record = self.host.registry.get(sid) or {}
        if record.get("platform") != "xiaohongshu":
            return {"started": False, "reason": "PLATFORM_MISMATCH"}
        try:
            from core.reception_xiaohongshu_cdp import ensure_endpoint
            endpoint = ensure_endpoint(launch_if_missing=True)
        except Exception:
            return {"started": False, "reason": "XHS_CLIENT_NOT_READY"}
        if endpoint is None:
            return {"started": False, "reason": "XHS_CLIENT_NOT_READY"}
        self.host.browsers[sid] = endpoint
        return True

    def inspect(self, sid):
        host, record = self.host, self.host.registry.get(sid) or {}
        result = {key: record.get(key) for key in
                  ("session_id", "platform", "shop_id", "user_id", "identity_verified")}
        result.update(ready=False, can_send=False)
        endpoint = host.browsers.get(sid)
        if not isinstance(getattr(endpoint, "port", None), int):
            # inspect 可能早于 prepare 被调用（fleet tick 与 source tick 交错），
            # 此时 host.browsers 里还没有端点。现场自愈一次，避免 inspect 在
            # prepare 之前永久 ready=False（实测会出现该时序）。
            try:
                from core.reception_xiaohongshu_cdp import ensure_endpoint
                endpoint = ensure_endpoint(launch_if_missing=True)
                if endpoint is not None:
                    host.browsers[sid] = endpoint
            except Exception:
                endpoint = None
        if (host._disposed or record.get("platform") != "xiaohongshu"
                or endpoint is None or host.store_runtime is None
                or not isinstance(getattr(endpoint, "port", None), int)):
            self._gate_log(sid, "disposed" if host._disposed else
                           "platform" if record.get("platform") != "xiaohongshu" else
                           "no_endpoint" if endpoint is None else
                           "no_runtime" if host.store_runtime is None else "bad_port")
            return result
        try:
            capability = host.auto_controller.capability(sid)
        except Exception:
            capability = {}
        try:
            capable = host.store_runtime._capable(sid) is True
        except Exception:
            capable = False
        # 托管通道（CDP）不以「内嵌页基线」为准：实测 _capable 会随内嵌页
        # page_state 在 ready/loading 之间翻转，使 ready 在 CHECKED 与 CHECKING
        # 之间摆动、fleet 永远无法 enable。这里的观测实际走 CDP，只要端点可达
        # 且身份已核验就具备观测能力。
        if not capable and isinstance(getattr(endpoint, "port", None), int):
            capable = True
        # 注意：**不要**把 capability.can_observe 纳入 ready 判定。controller 的
        # capability 在 enable 之后才 available（实测未 enable 时返回
        # mode=unavailable），而 enable 又要求 preflight CHECKED，二者互锁会让
        # 预检永远停在 CHECKING。托管通道的 ready 由「身份已核验 + source 契约
        # 支持 + CDP 端点可达」三项决定，这些是可直接观测的证据。
        result["ready"] = (record.get("identity_verified") is True
                           and isinstance(getattr(endpoint, "port", None), int)
                           and capable)
        # can_send：CDP 通道的发送能力已真机验证（原生 setter 填框 + 点击
        # 「发送」+ 消息落地，见 scripts/xhs_live_check.py send）。这里声明的是
        # 「该平台支持自动发送」这一静态能力；实际每次发送仍由 controller 在
        # enable 后逐条授权，不会因本字段放开而绕过发送前核验。
        result["can_send"] = result["ready"]
        return result


class FleetRegistryView:
    """Backend account proof never changes the embedded browser login binding."""
    def __init__(self, registry, pdd, embedded_identity_platforms=frozenset({"pinduoduo"})):
        self.registry, self.pdd = registry, pdd
        # 2026-11-18 P0 泛化：走 legacy Titan 后端证明的平台集合声明化
        # （此前硬编码 "pinduoduo"）。
        self.embedded_identity_platforms = frozenset(embedded_identity_platforms)

    def get(self, sid):
        record = self.registry.get(sid)
        if not isinstance(record, dict) or record.get("platform") not in self.embedded_identity_platforms:
            return record
        # An embedded session that already carries identity_verified is itself
        # the identity binding. It no longer needs the legacy Titan backend to
        # re-bind shop_id/user_id, so it passes through untouched.
        if record.get("identity_verified") is True:
            return record
        binding = self.pdd.backend_session_binding(sid)
        reference = record.get("legacy_account")
        if (not isinstance(binding, dict) or not isinstance(reference, dict)
                or binding.get("identity_verified") is not True
                or binding.get("session_id") != sid or binding.get("platform") != "pinduoduo"
                or reference.get("channel_name") != "pinduoduo"
                or (str(reference.get("shop_id", "")), str(reference.get("user_id", "")))
                != (binding.get("shop_id"), binding.get("user_id"))):
            return {**record, "identity_verified": False, "shop_id": "", "user_id": ""}
        return {**record, **{key: binding[key] for key in
                ("session_id", "platform", "shop_id", "user_id", "identity_verified")}}


class ReceptionFleetCoordinator(QObject):
    changed = pyqtSignal(object)

    def __init__(self, host, *, pdd_adapter=None, clock=time.monotonic,
                 timeout=300.0, autostart=True):
        super().__init__(host)
        if pdd_adapter is None:
            from core.reception_pdd_legacy import PddLegacyReceptionAdapter
            pdd_adapter = PddLegacyReceptionAdapter(host.registry)
        self.host, self.pdd, self.clock, self.timeout = host, pdd_adapter, clock, timeout
        # pinduoduo now rides the embedded-page owned-store adapter. self.pdd is
        # retained for FleetRegistryView fallback, the status backend block and
        # dispose; it is no longer the pinduoduo fleet adapter, and because the
        # new adapter has no recovery_snapshot/set_enable_guard the legacy
        # Titan pdd_intents path no longer starts.
        self.adapters = _build_adapters(host)
        self.fleet = ReceptionFleet(FleetRegistryView(host.registry, self.pdd), self.adapters, clock=self.clock)
        # Pending admission owns one token. Its clock is suspended (None)
        # while the operator is on an idle, owned platform login page.
        self._pending, self._targets, self._blocked = {}, set(), {}
        self._preflight_only = set()  # Visible in the fleet panel, with no reception run requested.
        self._launch_waiting = {}
        self._launch_timer = None
        self._follow_new_sessions = None  # No launch or explicit all-store action in this process yet.
        self._restore_at = {}
        # 启动等待重试计数：页面侧缓存初始化可能永久停滞（如 douyin ingress
        # 的会话拉取卡在 pulling），对同一冻结页面反复重试永远不会自愈，
        # 只能有界地重载页面重新物化缓存。
        self._startup_reloads = {}
        # 运行时停顿自愈：每店「停顿首次发现时间 + 上次 reload 时间」。
        self._runtime_stalls = {}
        # 身份探针超时（渲染进程停顿、runJavaScript 不回包）的页面重载冷却。
        self._identity_reloads = {}
        self._explicit_pause, self._saved_follow_new, self._individually_enabled = (
            _read_reception_switches(host.registry))
        self._receipt_resume_permits = {}
        self._pending_receipt_resumes = {}
        self._page_resumes = {}
        # 页面池（对标 OneDesk：普通客户机器上把常驻渲染进程压到 2~3 个）。
        # 纯策略对象 + 编排状态。挂起分两段：先干净停来源（_stopping），确认
        # 后再销毁 view（_parked），避免 store_source 把「view 没了」误判成
        # SCOPE_CHANGED 而打「接收未验证」标锁店。
        self._page_pool = PagePoolPolicy(PagePoolConfig.from_env())
        self._parked = set()           # view 已挂起、来源已停、等待唤醒
        self._stopping = {}            # sid -> 停来源开始时间（等待确认）
        self._page_pool_tick_at = 0.0  # 编排节流：每 2s 跑一次
        from ui.reception_sdk_health import SdkInitializationRecovery
        self._sdk_initialization_recovery = SdkInitializationRecovery(self)
        self._ever_enabled = set()
        # 试运行准入过的店（guard 期间）——pilot 停止后不得被自愈扫描代写偏好。
        self._pilot_only = set()
        self._intents, self._pending_tokens, self._intent_generation = {}, {}, 0
        self._pdd_intents = {}
        bind_guard = getattr(self.pdd, "set_enable_guard", None)
        if callable(bind_guard):
            bind_guard(self._pdd_enable_guard)
        self._preflights, self._preflight_states, self._preflight_prepared = {}, {}, set()
        # 预检任务被意外 pop、但状态仍停在 CHECKING 时用于有界自愈（每店最多
        # 3 次），避免 publish 永远停在 CHECKING 且无人收尾。
        self._preflight_rebuilds = {}
        # 2026-11-14 P4 新鲜度闸门：CHECKED 预检结果带时间戳，超过 300 秒的
        # PASS 作废——start() 不得拿着过期预检跳过 adapter.prepare 复核。
        self._preflight_checked_at = {}
        self._disposed, self._last = False, None
        receipt_signal = getattr(getattr(host, "auto_controller", None), "receipt_confirmed", None)
        if callable(getattr(receipt_signal, "connect", None)):
            receipt_signal.connect(self._receipt_confirmed)
        self.timer = QTimer(self)
        self.timer.setInterval(500)
        self.timer.timeout.connect(self.tick)
        if autostart:
            self.timer.start()

    def preflight(self, session_ids=None):
        """Queue source/account checks only; the existing timer performs them.

        Preflight cannot authorize replies, restore a saved switch, select a
        customer or replace a running lifecycle. Explicit start() is separate.
        """
        if self._disposed or self.host._disposed:
            return self.metadata()
        ids = ReceptionFleet._ids(tuple(s["session_id"] for s in self.host.registry.list_sessions())
                                  if session_ids is None else session_ids)
        for sid in ids:
            if sid not in self._targets:
                self._preflight_only.add(sid)
            self._targets.add(sid)
            active = self.fleet.metadata([sid])["stores"][sid]
            if active.get("requested") is True or active.get("enabled") is True or sid in self._pending or self.desired(sid):
                continue
            if sid in self._preflights:
                continue
            reason = ""
            record = self.host.registry.get(sid) or {}
            guard = self._store_guard(sid) if record.get("identity_verified") is True else ""
            if active.get("stop_unverified") is True or self._blocked.get(sid) == "STOP_UNVERIFIED":
                reason = "STOP_UNVERIFIED"
            elif sid in getattr(self.host, "_deleting_sessions", ()):
                reason = "SHOP_REMOVAL_PENDING"
            elif record.get("session_id") != sid:
                reason = "SESSION_UNVERIFIED"
            elif record.get("platform") not in self.adapters:
                reason = "PLATFORM_UNSUPPORTED"
            elif guard:
                reason = guard
            elif sid not in self._occupied_sessions() and len(self._occupied_sessions()) >= 16:
                reason = "SESSION_LIMIT"
            self._preflight_states[sid] = {"phase": "FAILED" if reason else "CHECKING",
                "reason": reason or "SOURCE_PREFLIGHT_QUEUED", "ready": False}
            if not reason:
                self._preflights[sid] = {"started": self.clock(), "prepared": False}
        return self._publish()

    def start(self, session_ids=None):
        if self._disposed or self.host._disposed:
            return self.metadata()
        ids = ReceptionFleet._ids(tuple(s["session_id"] for s in self.host.registry.list_sessions())
                                  if session_ids is None else session_ids)
        if os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1":
            core = getattr(getattr(self.host, "auto_controller", None), "core", None)
            active = getattr(core, "pilot_active", None)
            try:
                permitted = (session_ids is not None and len(ids) == 1
                    and getattr(self.host, "_pilot_guard_token", None) is not None
                    and getattr(self.host, "_pilot_guard_sid", "") == ids[0]
                    and callable(active) and active(ids[0]) is True)
            except Exception:
                permitted = False
            if not permitted:
                return self.metadata()
        if session_ids is None:
            self._follow_new_sessions = self._saved_follow_new = True
            self._individually_enabled.clear()
            self._stop_launch_admission()
        for sid in ids:
            # 页面池：用户显式开启一个已挂起的店时先唤醒（重建 view），再走
            # 正常准入。否则 _prepare_admission 的 _parked 守卫会把它拦下。
            if sid in self._parked or sid in self._stopping:
                self._wake_store(sid)
            self._launch_waiting.pop(sid, None)
            self._receipt_resume_permits.pop(sid, None)
            self._pending_receipt_resumes.pop(sid, None)
            self._targets.add(sid)
            self._preflight_only.discard(sid)
            self._explicit_pause.discard(sid)
            if (getattr(self.host, "_pilot_guard_sid", "") != sid
                    or getattr(self.host, "_pilot_guard_token", None) is None):
                # 用户显式开启（非 pilot guard 期间）：清除 pilot-only 标记，
                # 恢复正常自愈与偏好写回资格。
                self._pilot_only.discard(sid)
            state = self.store_metadata(sid)
            if state.get("phase") == "STOP_UNVERIFIED" or state.get("stop_unverified") is True:
                # A stale block from a previous process must not wedge the
                # shop: try to settle it once, then re-read before skipping.
                if self._blocked.get(sid) == "STOP_UNVERIFIED":
                    self._settle_pending_stop(sid)
                    state = self.store_metadata(sid)
                if (state.get("phase") == "STOP_UNVERIFIED"
                        or state.get("stop_unverified") is True):
                    continue
            record = self.host.registry.get(sid) or {}
            # 2026-11-20 小红书：托管平台没有 uses_intent 自愈路径，_pending
            # 一旦被 _tick_restore 设置，下面的 `sid in self._pending` 会让
            # start() 永远跳过，_preflights 永不建立 -> _tick_preflights 不跑
            # -> inspect 永不被调用 -> phase 永久停在 PREPARING。
            # 这里为「必须先预检」的平台补建预检任务并释放 _pending。
            if (getattr(self.adapters.get(record.get("platform")),
                        "requires_preflight_first", False)
                    and sid not in self._preflights
                    and self._preflight_states.get(sid, {}).get("phase") not in {"CHECKING", "CHECKED"}):
                self._preflights[sid] = {"started": self.clock(), "prepared": False}
                self._pending.pop(sid, None)
                continue
            if sid in self._pending or state.get("requested") is True or self.desired(sid):
                continue
            if record.get("identity_verified") is True:
                reason = self._store_guard(sid)
                if reason:
                    self._blocked[sid] = reason
                    self._cancel_intent(sid, reason)
                    continue
            if (sid in self._preflights
                    and self._preflight_states.get(sid, {}).get("phase") not in {"CHECKING", "CHECKED"}):
                # 预检仍在途（刚补建/从未跑过 _tick_preflights）：本轮不接管。
                # CHECKING/CHECKED 则继续走下面的接管路径——L556 的
                # prepared_by_preflight 已含两者并带 300 秒新鲜度闸门，
                # 不会拿过期 PASS 跳过 adapter.prepare 复核。
                continue
            preflight = self._preflights.pop(sid, None)
            # 2026-11-14 P4 新鲜度闸门：CHECKED 结果 300 秒后作废，接管
            # （start）不得复用过期预检跳过 adapter.prepare 复核；CHECKING
            # 由 _tick_preflights 的 300 秒过期兜底，无需另判。
            checked_at = self._preflight_checked_at.pop(sid, None)
            fresh_checked = (checked_at is not None
                             and self.clock() - checked_at <= 300.0)
            phase_now = self._preflight_states.get(sid, {}).get("phase")
            prepared_by_preflight = (phase_now in {"CHECKING", "CHECKED"}
                and (sid in self._preflight_prepared or bool(preflight and preflight["prepared"]))
                and (phase_now != "CHECKED" or fresh_checked))
            self._preflight_prepared.discard(sid)
            self._preflight_states.pop(sid, None)
            self._blocked.pop(sid, None)
            # 操作者显式 start 同时解除 ACCOUNT_MISMATCH 的自动重试冻结。
            self._restore_at.pop(sid, None)
            # A store admitted even once stays eligible for the self-heal scan.
            # Launch admission never went through set_enabled(), so without
            # this a fault pause during the first minutes left the shop off
            # until the next restart (the reported "自动回复莫名关掉" loop).
            self._ever_enabled.add(sid)
            try:
                record = self.host.registry.get(sid) or {}
                if sid in getattr(self.host, "_deleting_sessions", ()):
                    self._blocked[sid] = "SHOP_REMOVAL_PENDING"
                    continue
                adapter = self.adapters.get(record.get("platform"))
                if adapter is None:
                    self._blocked[sid] = "PLATFORM_UNSUPPORTED"
                    continue
                occupied = len(self._occupied_sessions())
                if sid not in self._occupied_sessions() and occupied >= 16:
                    self._blocked[sid] = "SESSION_LIMIT"
                    continue
                binding = self._binding(sid)
                conflict = self._desired_conflict(sid, binding)
                if conflict:
                    self._blocked[sid] = conflict
                    continue
                # 2026-11-18 P0 泛化：恢复意图/legacy Titan 准入按 adapter
                # 能力声明驱动，不再硬编码平台字面量。
                intent = self._new_intent(sid, binding) if getattr(adapter, "uses_intent", False) else None
                if (getattr(adapter, "legacy_titan_recovery", False)
                        and callable(getattr(adapter, "recovery_snapshot", None))
                        and callable(getattr(adapter, "set_enable_guard", None))):
                    self._pdd_intents[sid] = {"desired": True, "admitted": False,
                        "binding": self._pdd_binding(sid), "owner": None, "recovering": False,
                        "phase": "ACTIVE", "reason": "EXPLICIT_START", "attempts": 0,
                        "next_retry": 0.0, "started": self.clock()}
                self._prepare_admission(sid, adapter, intent, already_prepared=prepared_by_preflight)
            except Exception:
                self._cancel_intent(sid, "RECOVERY_RETRY_FAILED")
                self._blocked[sid] = "PREFLIGHT_FAILED"
        if session_ids is None:
            self._persist_explicit_pause()
        return self.tick()

    def _prepare_admission(self, sid, adapter, intent, *, already_prepared=False, retry=False):
        """Prepare one attempt; only its current token may enqueue the live probe."""
        if sid in self._pending_tokens or sid in self._explicit_pause:
            return
        # 页面池：挂起中/已挂起的店不得被自愈扫描重新准入（否则唤醒前就被
        # 拉起，挂起立即失效）。唤醒路径会先把 sid 从 _parked/_stopping 移除。
        if sid in self._parked or sid in self._stopping:
            return
        token = object()
        self._pending_tokens[sid] = token
        try:
            if retry:
                guard = self._store_guard(sid)
                backend = adapter.metadata(sid)
                state = self.fleet.metadata([sid])["stores"][sid]
                if not self._pending_current(sid, token, intent):
                    return
                if (state.get("stop_unverified") is True or backend.get("unverified_dispatch") is True
                        or backend.get("stop_unverified") is True
                        or ("cleanup_ok" in backend and backend["cleanup_ok"] is not True)):
                    self._blocked[sid] = "STOP_UNVERIFIED"
                    self._cancel_intent(sid, "STOP_UNVERIFIED")
                    return
                if guard:
                    self._blocked[sid] = guard
                    self._cancel_intent(sid, guard)
                    return
                if (backend.get("enabled") is not False or backend.get("dispatch_pending") is True
                        or backend.get("in_flight") not in (None, False, 0)):
                    self._prepare_failed(sid, intent, "SOURCE_OR_PAGE_NOT_READY")
                    return
                if intent is not None and not self._recheck_intent(sid, intent):
                    return
            prepared = True if already_prepared else adapter.prepare(sid)
            if not self._pending_current(sid, token, intent):
                return
            if not (prepared is True or isinstance(prepared, dict) and prepared.get("started") is True):
                fallback = "SOURCE_OR_PAGE_NOT_READY" if retry else "PREFLIGHT_REJECTED"
                reason = prepared.get("reason") if isinstance(prepared, dict) else None
                codes = _PREFLIGHT_CODES | _MANUAL_PREPARE_REASONS | _TRANSIENT_ADMISSION_REASONS
                self._prepare_failed(sid, intent, reason if type(reason) is str and reason in codes else fallback)
                return
            if intent is not None and not intent["admitted"] and intent["owner"] is None:
                intent.update(recovering=False, phase="ACTIVE", reason="EXPLICIT_START", next_retry=0.0)
            self._pending[sid] = self.clock()
        except Exception:
            if self._pending_current(sid, token, intent):
                self._prepare_failed(sid, intent, "SOURCE_OR_PAGE_NOT_READY" if retry else "PREFLIGHT_FAILED")
        finally:
            if sid not in self._pending and self._pending_tokens.get(sid) is token:
                self._pending_tokens.pop(sid, None)

    def _prepare_failed(self, sid, intent, reason):
        if intent is not None and reason not in _MANUAL_PREPARE_REASONS:
            self._retry_later(sid, intent)
        else:
            self._blocked[sid] = reason
            self._cancel_intent(sid, reason)

    def keeps_reception_on_login(self, sid):
        """A normal QR login preserves the shop's saved duty setting.

        This only selects the temporary stop. The ordinary admission path
        still needs the new page, bound operator and message source.
        """
        if (self._disposed or self.host._disposed or sid in self._explicit_pause
                or sid in self._pilot_only or sid in getattr(self.host, "_deleting_sessions", ())
                or os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1"):
            return False
        record = self.host.registry.get(sid) or {}
        return (record.get("session_id") == sid and record.get("platform") in {"douyin", "pinduoduo"}
                and record.get("ai_enabled") is True and record.get("auto_reply_enabled") is True
                and not _pilot_active(self.host, sid))

    def pause(self, session_ids=None, *, explicit=True, persist=False):
        """Stop stores and revoke automatic resume when explicit=True.

        Internal fault paths (failed pilot preflight, disposal) must pass
        explicit=False: they stop the runtime but keep the saved preference,
        so the self-heal scan re-admits the shop once the fault clears
        instead of leaving it locked off until a restart.

        Only the global pause button requests persistence. Window close and
        rule updates call the same stop path and must not save a user pause.
        """
        cancel = getattr(self.host, "_cancel_pilot_once", None)
        if callable(cancel):
            cancel()
        if session_ids is None:
            if explicit:
                self._follow_new_sessions = False
            targets = self._targets.union(self._launch_waiting) if explicit else self._targets
            if persist and explicit and not self._disposed:
                if os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") != "1":
                    self._saved_follow_new = False
                    self._individually_enabled.clear()
                try:
                    targets.update(record["session_id"] for record in self.host.registry.list_sessions())
                except Exception:
                    # Still pause the in-memory targets if the registry is unavailable.
                    pass
            ids = tuple(targets)
            if explicit:
                self._stop_launch_admission()
        else:
            ids = ReceptionFleet._ids(session_ids)
        for sid in ids:
            self._page_resumes.pop(sid, None)
            self._receipt_resume_permits.pop(sid, None)
            self._pending_receipt_resumes.pop(sid, None)
            self._cancel_intent(sid, "OFF", phase="OFF")
            self._pending_tokens.pop(sid, None)
            was_pending = sid in self._pending
            was_preflight = sid in self._preflights or sid in self._preflight_prepared
            self._preflights.pop(sid, None)
            self._preflight_prepared.discard(sid)
            self._preflight_states.pop(sid, None)
            pending_stop_unknown = self._blocked.get(sid) == "STOP_UNVERIFIED"
            self._pending.pop(sid, None)
            self._blocked.pop(sid, None)
            # Explicit user pause marks the store so the self-heal scan never
            # re-admits it (metadata() may re-add it to _targets on query).
            if explicit:
                self._launch_waiting.pop(sid, None)
                self._restore_at.pop(sid, None)
                self._explicit_pause.add(sid)
                self._ever_enabled.discard(sid)
            else:
                # A fault pause is wanted again as soon as the page or source
                # recovers; schedule the self-heal retry explicitly.
                # 12-09 防抖：软件渲染下消息源（页面 SDK 投递）每 30~60s 会
                # 间歇性「就绪↔未就绪」抖动，30s 冷却会让店铺刚重新准入又被
                # 打回，形成 RUNNING↔PAUSED 弹回循环。拉长到 120s，给页面/源
                # 足够时间稳定，避免接待状态反复弹跳。
                self._restore_at[sid] = self.clock() + 120.0
            if was_pending or was_preflight or pending_stop_unknown:
                self._stop_pending(sid)
        if explicit:
            self.fleet.disable(ids)
        else:
            # Use the existing nonpersistent adapter stop. disable() conveys
            # operator intent and writes auto_reply_enabled=False downstream.
            self.fleet.pause_runtime(ids)
        # A fault-paused entry is already stopped, so fleet.disable() does not
        # revisit it. Persist a subsequent user pause without overriding a
        # newer, synchronously re-entered explicit start. During disposal keep
        # the existing shutdown behavior; pilot state retains its own policy.
        if not self._disposed and explicit:
            for sid in ids:
                if sid not in self._explicit_pause:
                    continue
                try:
                    record = self.host.registry.get(sid)
                    if (type(record) is dict and record.get("auto_reply_enabled") is True
                            and not _pilot_active(self.host, sid)):
                        self.host.registry.set_reply_policy(sid, auto_reply_enabled=False)
                except Exception:
                    # Preference persistence is unverified. This does not by
                    # itself mean the backend stop failed.
                    self._blocked[sid] = "STOP_UNVERIFIED"
            if persist and session_ids is None and os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") != "1":
                self._persist_explicit_pause()
        return self._publish()

    def _persist_explicit_pause(self):
        """Remember the operator's own pauses so a relaunch keeps them.

        Called by the operator's reception switches. Temporary interruptions
        and disposal only affect this process.
        """
        sids = set(self._explicit_pause)
        enabled = self._individually_enabled - sids
        try:
            known = {record["session_id"] for record in self.host.registry.list_sessions()}
            sids.intersection_update(known)
            enabled.intersection_update(known)
        except Exception:
            pass
        _write_explicit_pause(sids, self.host.registry, follow_new=self._saved_follow_new,
                              individually_enabled=enabled)

    def _stop_pending(self, sid, *, pending_token=None):
        def current():
            return pending_token is None or self._pending_tokens.get(sid) is pending_token

        try:
            record = self.host.registry.get(sid) or {}
            adapter = self.adapters.get(record.get("platform"))
            if adapter is None or not current():
                return
            # stop_runtime revokes reception without rewriting the saved
            # auto_reply_enabled preference. This path also serves automatic
            # fault teardowns (probe timeout, recovery rejection); persisting
            # False here is what turned a transient fault into a locked shop
            # that only a restart could bring back.
            adapter.stop_runtime(sid)
            if not current():
                return
            state = adapter.metadata(sid)
            if not current():
                return
            if (state.get("enabled") is not False or state.get("unverified_dispatch") is True
                    or state.get("stop_unverified") is True
                    or ("cleanup_ok" in state and state["cleanup_ok"] is not True)):
                raise RuntimeError("stop_unverified")
            self._blocked.pop(sid, None)
        except Exception:
            if current():
                self._blocked[sid] = "STOP_UNVERIFIED"

    def _settle_pending_stop(self, sid):
        """Clear a STOP_UNVERIFIED block once the backend confirms a clean stop.

        _stop_pending() re-issues the stop, which also rewrites the operator's
        saved preference, so the self-heal scan cannot simply call it again.
        This applies the same acceptance test to a fresh read instead: a stop
        whose confirmation only arrived a moment later no longer blocks the shop
        for the rest of the process, which is what made a restart the only cure.
        """
        try:
            record = self.host.registry.get(sid) or {}
            adapter = self.adapters.get(record.get("platform"))
            if adapter is None:
                return False
            state = adapter.metadata(sid)
            if (state.get("enabled") is not False or state.get("unverified_dispatch") is True
                    or state.get("stop_unverified") is True
                    or ("cleanup_ok" in state and state["cleanup_ok"] is not True)):
                return False
            self._blocked.pop(sid, None)
            return True
        except Exception:
            return False

    def _resolve_saved_scope(self, ids):
        # A legacy list has no group switch. Preserve its original startup behavior.
        if self._saved_follow_new is None:
            self._saved_follow_new = not ids or any(sid not in self._explicit_pause for sid in ids)
        return self._saved_follow_new

    def start_on_launch(self):
        """Admit untouched stores without overriding an earlier operator pause.

        The shell schedules this after pages have loaded. A per-store switch,
        AI settings edit or login change can pause a store during that delay;
        only a subsequent explicit start may revoke that choice.
        """
        if self._disposed or self.host._disposed or os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1":
            return self.metadata()
        known = tuple(row["session_id"] for row in self.host.registry.list_sessions())
        if self._follow_new_sessions is None:
            self._follow_new_sessions = self._resolve_saved_scope(known)
        ids = tuple(sid for sid in known if sid not in self._explicit_pause
                    and (self._follow_new_sessions or sid in self._individually_enabled))
        if not ids:
            return self.metadata()
        # A previous process may have died with a pending stop; settle the
        # stale STOP_UNVERIFIED block so admission is not skipped forever.
        for sid in ids:
            if self._blocked.get(sid) == "STOP_UNVERIFIED":
                self._settle_pending_stop(sid)
        self._restore_launch_policy(ids)
        self._admit_sequentially(ids)
        return self.metadata()

    def _restore_launch_policy(self, ids):
        """Clear a safety pause that outlived the condition that caused it.

        pause() records auto_reply_enabled=False in the registry and the store
        runtime honours that policy, so re-admitting alone would leave the shop
        silently off until someone clicks it -- which is what made a restart
        look like the only fix. A restart is the remedy, so restore the policy
        here. Stores the operator actually stopped never reach this point: they
        are filtered out above by the pause that survives a restart.
        """
        for sid in ids:
            try:
                if (self.host.registry.get(sid) or {}).get("auto_reply_enabled") is True:
                    continue
                self.host.registry.set_reply_policy(sid, auto_reply_enabled=True)
            except Exception:
                # Admission must still proceed; the store guard and the probe
                # path remain the authority on whether the shop really starts.
                pass

    def _admit_sequentially(self, ids):
        """Start one shop at a time, with an early advance after a healthy start."""
        if self._launch_timer is not None:
            return
        from utils.logger_loguru import get_logger

        log = get_logger(__name__)
        previous = started_at = None
        self._launch_waiting = dict.fromkeys(ids)
        timer = self._launch_timer = QTimer(self)
        timer.setInterval(500)

        def step():
            nonlocal previous, started_at
            if self._launch_timer is not timer:
                return
            if self._disposed or self.host._disposed or not self._launch_waiting:
                self._stop_launch_admission()
                return
            now = self.clock()
            elapsed = now - started_at if started_at is not None else 0.0
            cadence = "first"
            if previous is not None:
                if elapsed >= _LAUNCH_NORMAL_GAP_SECONDS:
                    cadence = "normal"
                elif elapsed >= _LAUNCH_FAST_GAP_SECONDS and self._launch_can_advance(previous):
                    cadence = "ready"
                else:
                    return

            if self._launch_timer is not timer or not self._launch_waiting:
                return
            sid = next(iter(self._launch_waiting))
            self._launch_waiting.pop(sid)
            if sid not in self._explicit_pause and sid not in getattr(self.host, "_deleting_sessions", ()):
                previous, started_at = sid, now
                log.info("launch_admission cadence={} elapsed_ms={} waiting={}",
                         cadence, int(elapsed * 1000), len(self._launch_waiting))
                self.start((sid,))
            if self._launch_timer is timer and not self._launch_waiting:
                self._stop_launch_admission()

        timer.timeout.connect(step)
        timer.start()
        step()

    def _launch_can_advance(self, sid):
        """Require an idle, active baseline before shortening the probe gap."""
        if (any(started is not None for started in self._pending.values())
                or any(state["phase"] == "CHECKING" for state in self._preflight_states.values())):
            return False
        try:
            state = self.store_metadata(sid)
            if (state.get("phase") != "RUNNING" or state.get("ready") is not True
                    or state.get("enabled") is not True or state.get("dispatch_pending") is not False):
                return False
            source = self._source_metadata(sid)
            if (source.get("ready") is not True or source.get("phase") not in {"ACTIVE", "READY"}
                    or source.get("receive_result_unverified", False) is not False):
                return False
            scanner = getattr(getattr(self.host, "store_runtime", None), "pending_scanner", None)
            return scanner is None or scanner.metadata(sid).get("phase") != "READING"
        except Exception:
            return False

    def _stop_launch_admission(self):
        timer, self._launch_timer = self._launch_timer, None
        self._launch_waiting.clear()
        if timer is not None:
            timer.stop()
            timer.deleteLater()

    def capture_receipt_resume_permit(self, sid):
        """Retain this run's explicit reception intent, never a saved switch."""
        if self._disposed or self.host._disposed or sid in self._explicit_pause:
            return None
        record = self.host.registry.get(sid) or {}
        # 2026-11-18 P0 泛化：送达回执自愈按 adapter 能力声明（此前硬编码 pdd）。
        if (not getattr(self.adapters.get(record.get("platform")),
                        "supports_receipt_resume", False)
                or record.get("identity_verified") is not True
                or sid not in self._targets or sid not in self._ever_enabled
                or record.get("auto_reply_enabled") is not True or record.get("ai_enabled") is not True):
            return None
        state = self.fleet.metadata([sid])["stores"][sid]
        binding, owner = self._binding(sid), self._owner_signature(sid)
        if state.get("requested") is not True or binding is None or owner is None:
            return None
        permit = {"binding": binding, "owner": owner}
        self._receipt_resume_permits[sid] = permit
        return permit

    def _receipt_confirmed(self, sid, payload):
        """Only a correlated late receipt may release a delivery-only stop."""
        if self._disposed or self.host._disposed or type(payload) is not dict:
            return False
        waiting = self._pending_receipt_resumes.pop(sid, None)
        deadline = waiting[1] if waiting is not None and waiting[0] is payload else self.clock() + self.timeout
        if self.clock() >= deadline:
            return False
        permit = self._receipt_resume_permits.get(sid)
        def unchanged():
            if (permit is None or self._receipt_resume_permits.get(sid) is not permit
                    or payload.get("resume_permit") is not permit or payload.get("status") != "CONFIRMED"
                    or sid in self._explicit_pause or sid not in self._targets or sid not in self._ever_enabled
                    or sid in getattr(self.host, "_deleting_sessions", ())):
                return False
            record = self.host.registry.get(sid) or {}
            owner = self._owner_signature(sid)
            return (getattr(self.adapters.get(record.get("platform")),
                            "supports_receipt_resume", False)
                    and record.get("identity_verified") is True
                and record.get("ai_enabled") is True and record.get("shop_id") == payload.get("shop_id")
                and (payload.get("platform") is None or payload.get("platform") == record.get("platform"))
                and record.get("user_id") == payload.get("operator_id")
                and self._binding(sid) == permit["binding"] and owner is not None
                and all(owner[i] is permit["owner"][i] for i in range(3))
                and owner[3:] == permit["owner"][3:])
        if not unchanged():
            return False
        state = self.fleet.metadata([sid])["stores"][sid]
        stop_reasons = {"DELIVERY_UNVERIFIED"}
        if payload.get("platform") == "douyin":
            # Scheduler cleanup labels its internal pause EXPLICIT_PAUSE.
            # The coordinator's separate operator-pause set is checked above.
            stop_reasons.add("EXPLICIT_PAUSE")
        if state.get("phase") != "STOP_UNVERIFIED" or state.get("reason") not in stop_reasons:
            return False
        try:
            stopped = self.host.auto_controller.shutdown_state(sid)
            source = self._source_metadata(sid)
            # 2026-11-18 P0 泛化把 adapter 索引改为按平台取（此前硬编码
            # pinduoduo），但 record 只在 unchanged 闭包内定义——外层 try
            # 引用未绑定名，整个迟到回执恢复链 NameError → except → False
            # 静默失效（receipt_fleet_restore 全套件 born-red 暴露）。
            record = self.host.registry.get(sid) or {}
            backend = self.adapters[record.get("platform")].metadata(sid)
            if (self.host.auto_controller.has_unverified_dispatch(sid) is True
                    or any(stopped.get(k) is not False for k in ("enabled", "pending", "in_flight", "unverified_dispatch"))
                    or backend.get("enabled") is not False or backend.get("unverified_dispatch") is True
                    or backend.get("stop_unverified") is True or backend.get("in_flight") not in (False, 0)
                    or source.get("cleanup_done") is not True or source.get("cleanup_confirmed") is not True):
                # The receipt is emitted once. Cleanup may complete on a later
                # timer turn, so retain only this run's proof, never a new send.
                # Every retry repeats ownership/manual-pause checks above.
                if unchanged() and self.clock() < deadline:
                    self._pending_receipt_resumes[sid] = (payload, deadline)
                return False
            # Metadata callbacks may synchronously re-enter an explicit start
            # or pause. An old receipt must not stop that newer lifecycle.
            current = self.fleet.metadata([sid])["stores"][sid]
            # 回执处理是纯异步回调：处理期间操作员可能已经重新 start 了新生命
            # 周期。新生命周期的签名 = desired() 为真且没有任何恢复意图行
            # （start 的预检直通/强制接管路径不建 _intents 行，13x 轮语义）；
            # 恢复 intent（desired=True）是回执恢复流程自身的一部分不算。此时
            # 旧回执不得 disable 掉正在准入的新生命周期——放弃这次恢复（新
            # 准入自带 preflight 覆盖一切）。
            if (not unchanged() or current.get("phase") != "STOP_UNVERIFIED"
                    or current.get("reason") not in stop_reasons
                    or (self.desired(sid) is True
                        and sid not in self._intents and sid not in self._pdd_intents)):
                return False
            self.fleet.disable([sid])
            cleaned = self.fleet.metadata([sid])["stores"][sid]
            if not unchanged() or cleaned.get("cleanup_ok") is not True or cleaned.get("stop_unverified") is True:
                return False
            if self._blocked.get(sid) == "STOP_UNVERIFIED":
                self._blocked.pop(sid, None)
            self.start([sid])
            return True
        except Exception:
            return False

    def set_enabled(self, sid, enabled):
        """One explicit UI switch; backend adapter callbacks stay lower-level."""
        if type(enabled) is not bool:
            raise ValueError("fleet_boolean_required")
        ReceptionFleet._ids([sid])
        if enabled and os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1":
            return self.store_metadata(sid)
        if self._disposed or self.host._disposed:
            return self.store_metadata(sid)
        if self._saved_follow_new is None:
            # Resolve the old list before this click changes its last active shop.
            try:
                known = tuple(row["session_id"] for row in self.host.registry.list_sessions())
                self._resolve_saved_scope(known)
            except Exception:
                # Still honour this switch if the registry cannot enumerate other shops.
                pass
        if self._saved_follow_new is False:
            if enabled:
                self._individually_enabled.add(sid)
            else:
                self._individually_enabled.discard(sid)
        (self.start if enabled else self.pause)([sid])
        # Persist the operator's single-shop choice across restarts.
        self._persist_explicit_pause()
        return self.store_metadata(sid)

    def desired(self, sid):
        if sid in self._page_resumes:
            return True
        pdd = self._pdd_intents.get(sid)
        if pdd is not None:
            return pdd["desired"] is True
        intent = self._intents.get(sid)
        if intent is not None:
            return intent["desired"] is True
        state = self.fleet.metadata([sid])["stores"][sid]
        return sid in self._pending or state.get("requested") is True

    def capture_page_resume(self, sid, *, identity_timeout=False):
        """Remember an idle live run before the host invalidates its proof.

        Admission still requires a fresh identity and source proof. An
        identity-only transition must stay on the same document.
        """
        if sid in self._page_resumes:
            return False  # Redirects must not extend the original deadline.
        try:
            record = self.host.registry.get(sid) or {}
            adapter = self.adapters.get(record.get("platform"))
            page_resume = getattr(adapter, "supports_page_resume", False)
            identity_resume = identity_timeout is True and getattr(adapter, "supports_identity_timeout_resume", False)
            state = self.fleet.metadata([sid])["stores"][sid]
            shutdown = self.host.auto_controller.shutdown_state(sid)
            if (self._disposed or self.host._disposed or sid in self._explicit_pause
                    or sid in getattr(self.host, "_deleting_sessions", ())
                    or not (page_resume or identity_resume)
                    or record.get("ai_enabled") is not True
                    or record.get("auto_reply_enabled") is not True
                    or state.get("requested") is not True or state.get("ready") is not True
                    or state.get("stop_unverified") is True or state.get("dispatch_pending") is True
                    or self.host.account_states.get(sid) != "verified"
                    or any(shutdown.get(k) is not False for k in ("pending", "in_flight", "unverified_dispatch"))):
                return False
            scope, _ = self.host.store_source.current_scope(sid)
            document = scope.document_epoch.partition(":")[2]
            binding, owner = self._binding(sid), self._owner_signature(sid)
            if scope.platform != record.get("platform") or not document or binding is None or owner is None:
                return False
            if identity_timeout is True:
                stop_expected = False
                try:
                    expect = getattr(self.host.store_source, "expect_identity_timeout_stop", None)
                    stop_expected = callable(expect) and expect(sid, scope) is True
                except Exception:
                    pass
                if identity_resume and not page_resume and not stop_expected:
                    return False  # Fall back to normal fail-closed retirement.
            self._page_resumes[sid] = dict(binding=binding, owner=owner, document=document,
                                          deadline=self.clock() + 120.0, identity_timeout=identity_timeout is True,
                                          identity_refreshed=False)
            self._cancel_intent(sid, "PAGE_RELOADING", phase="PREPARING")
            self.fleet.pause_runtime([sid])
            # 身份探针超时=渲染进程停顿（runJavaScript 不回包、但不崩）。仅等待
            # 其自行恢复会反复停顿并积压待回复，必须有界地重载页面重建 renderer；
            # 冷却内不重复（避免重载风暴）。
            if identity_timeout is True:
                last = self._identity_reloads.get(sid)
                if last is None or self.clock() - last >= 300.0:
                    browser = getattr(self.host, "browsers", {}).get(sid)
                    if browser is not None:
                        self._identity_reloads[sid] = self.clock()
                        try:
                            browser.reload()
                        except Exception:
                            pass
            return sid in self._page_resumes
        except Exception:
            return False

    def identity_probe_verified(self, sid):
        """A fresh successful probe, never the saved identity, releases waiting."""
        permit = self._page_resumes.get(sid)
        if permit is not None and permit.get('identity_timeout') is True:
            permit['identity_refreshed'] = True
        try:
            self._admit_new_verified_session(sid)
        except Exception as error:
            # Admission can retry on the next identity probe; its failure must
            # not turn an independently verified platform account into unknown.
            from utils.logger_loguru import get_logger
            get_logger(__name__).warning("new_store_admission_deferred error_type={}", type(error).__name__)

    def _admit_new_verified_session(self, sid):
        """Follow an all-store start using the existing guarded admission queue."""
        if (not getattr(self, "_follow_new_sessions", False) or self._disposed or self.host._disposed
                or os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1"
                or (sid in self._targets and sid not in self._preflight_only)
                or sid in self._launch_waiting or sid in self._explicit_pause
                or sid in getattr(self.host, "_deleting_sessions", ())):
            return
        record = self.host.registry.get(sid) or {}
        if (record.get("session_id") != sid or record.get("platform") not in self.adapters
                or record.get("identity_verified") is not True
                or record.get("auto_reply_enabled") is not True or record.get("ai_enabled") is not True
                or getattr(self.host, "account_states", {}).get(sid) != "verified"
                or getattr(self.host, "page_states", {}).get(sid, ("",))[0] != "ready"):
            return
        if self._launch_timer is not None:
            self._launch_waiting[sid] = None
        else:
            self._admit_sequentially((sid,))

    def _startup_cache_stalled(self, sid, record, intent):
        """Measure a known cache wait on one verified document, not login time."""
        if intent is None or intent.get("recovering") or record.get("platform") != "douyin":
            return False
        source = self._source_metadata(sid)
        owner = self._owner_signature(sid)
        if (intent.get("binding") is None or owner is None or not callable(getattr(owner[0], "reload", None))
                or record.get("auto_reply_enabled") is not True
                or sid == getattr(self.host, "current_session_id", None)
                or getattr(self.host, "account_states", {}).get(sid) != "verified"
                or getattr(self.host, "page_states", {}).get(sid, ("",))[0] != "ready"
                or source.get("phase") != "CHECKING" or source.get("reason") != "INGRESS_CACHE_NOT_READY"):
            intent.pop("cache_wait", None)
            return False
        now = self.clock()
        wait = intent.get("cache_wait")
        if (wait is None or any(now_owner is not old_owner for now_owner, old_owner in zip(owner[:3], wait[0][:3]))
                or owner[3:] != wait[0][3:]):
            intent["cache_wait"] = (owner, now)
            return False
        last_reload = self._startup_reloads.get(sid, {}).get("at")
        return (now - wait[1] >= _STARTUP_CACHE_STALL_SECONDS
                and (last_reload is None or now - last_reload >= _STARTUP_RELOAD_COOLDOWN))

    def _recover_startup_page(self, sid, record, intent, token):
        """Recover background loads or read-check a selected failed workbench."""
        page_states = getattr(self.host, "page_states", {})
        page_state = page_states.get(sid, ("",))[0]
        selected = sid == getattr(self.host, "current_session_id", None)
        merchant = page_state in {"ready", "loading"}
        merchant_wait = intent.pop("merchant_wait", None) if intent is not None else None
        if (not merchant and page_state != "error"
                or selected and page_state != "error"
                or sid in self._explicit_pause
                or record.get("platform") != "douyin" or record.get("identity_verified") is not True
                or record.get("auto_reply_enabled") is not True or record.get("ai_enabled") is not True
                or intent is None or intent["admitted"] or intent["binding"] is None):
            return
        now = self.clock()
        previous = self._startup_reloads.get(sid, {}).get("at")
        if not selected and not merchant and previous is not None and now - previous < _STARTUP_RELOAD_COOLDOWN:
            return
        try:
            owner = self._owner_signature(sid)
            if owner is None:
                return
            browser, page, profile = owner[:3]
            keys = ("session_id", "platform", "profile_dir", "shop_id", "user_id")
            expected_route = "merchant" if merchant else "chat_url"
            if not merchant and self._background_login_load_failed(sid, browser):
                expected_route = "login"
            if (getattr(browser, "_disposed", True) or browser.current_route_kind != expected_route
                    or profile is None or page.profile() is not profile
                    or any(browser.session.get(key) != record.get(key) for key in keys)):
                return
            if merchant and (intent.get("merchant_entry_attempted")
                    or not record.get("entry_url")
                    or browser.session.get("entry_url") != record.get("entry_url")
                    or chat_handoff_url(record, browser.view.url().toString()) != record["entry_url"]):
                return
            stopped = self.host.auto_controller.shutdown_state(sid)
            if any(stopped.get(key) is not False for key in ("enabled", "pending", "in_flight", "unverified_dispatch")):
                return
            if not self._startup_source_idle(sid, allow_scope_changed=page_state == "error"):
                return
            if (not self._pending_current(sid, token, intent) or not self._recheck_intent(sid, intent)
                    or self._owner_signature(sid) != owner or page_states.get(sid, ("",))[0] != page_state
                    or browser.current_route_kind != expected_route
                    or (expected_route == "login" and not self._background_login_load_failed(sid, browser))
                    or (sid == getattr(self.host, "current_session_id", None)) != selected
                    or _pilot_active(self.host, sid)):
                return
            if selected:
                # The selected page must never be refreshed underneath an
                # operator. A completed live workbench can instead request the
                # normal ready -> fresh identity -> source admission path.
                self._probe_failed_workbench(sid, record, intent, token, owner)
                return
            if merchant:
                if merchant_wait is None or merchant_wait[0] != owner:
                    intent["merchant_wait"] = (owner, now)
                    return
                if now - merchant_wait[1] < _STARTUP_MERCHANT_WAIT_SECONDS:
                    intent["merchant_wait"] = merchant_wait
                    return
                navigate = (getattr(browser, "advance_loading_workbench", None)
                            if page_state == "loading" else browser.return_to_entry)
                if page_state == "ready":
                    intent["merchant_entry_attempted"] = True
                if callable(navigate) and navigate() is True:
                    intent["merchant_entry_attempted"] = True
                    from utils.logger_loguru import get_logger
                    get_logger(__name__).info("launch_recovery cause=MERCHANT_CHAT_REDIRECT action=entry_opened loading={}",
                                              page_state == "loading")
                return
            self._startup_reloads[sid] = {"count": 0, "at": now}
            browser.reload()
            from utils.logger_loguru import get_logger
            get_logger(__name__).info("launch_recovery cause=PAGE_LOAD_FAILED sid={} route={} action=reloaded",
                                      sid[:12], expected_route)
        except Exception:
            # Admission is still waiting for the normal account and source proof.
            return

    def _background_login_load_failed(self, sid, browser):
        check_failed = getattr(browser, "login_page_load_failed", None)
        return (sid != getattr(self.host, "current_session_id", None)
                and getattr(self.host, "page_states", {}).get(sid, ("",))[0] == "error"
                and getattr(browser, "current_route_kind", "") == "login"
                and not getattr(browser, "_disposed", True)
                and not getattr(browser, "_popup_pages", None)
                and callable(check_failed) and check_failed() is True)

    def _startup_login_continuation_due(self, sid, record, adapter):
        previous_intent = self._intents.get(sid, {})
        binding = previous_intent.get("binding")
        if (previous_intent.get("reason") != "STARTUP_WAIT_RETRY" or binding is None
                or self._binding(sid) != binding or not self.keeps_reception_on_login(sid)):
            return False
        # The login document can finish after the original admission timed out.
        # Park the ready page in the ordinary login wait without reloading it.
        if self._idle_login_wait(sid, record, adapter, None):
            return True
        last_reload = self._startup_reloads.get(sid, {}).get("at")
        if last_reload is not None and self.clock() - last_reload < _STARTUP_RELOAD_COOLDOWN:
            return False
        browser = self.host.browsers.get(sid)
        return (self._background_login_load_failed(sid, browser)
                and self._startup_source_idle(sid, allow_scope_changed=True))

    def _startup_source_idle(self, sid, *, allow_scope_changed):
        source = self._source_metadata(sid)
        # Retiring an unused preflight on page reload leaves UNAVAILABLE even
        # though this document never held a subscription.
        idle = source.get("phase") == "OFF" or (
            allow_scope_changed and source.get("phase") == "UNAVAILABLE"
            and source.get("reason") == "SCOPE_CHANGED"
            and source.get("ready") is False and source.get("subscription_acknowledged") is False)
        return (idle and source.get("subscription_attempted") is False
                and source.get("cleanup_done") is True and source.get("cleanup_confirmed") is True
                and source.get("receive_result_unverified") is not True)

    def _startup_workbench_continuation_due(self, sid):
        previous = self._intents.get(sid, {})
        binding = previous.get("binding")
        browser = self.host.browsers.get(sid)
        last_reload = self._startup_reloads.get(sid, {}).get("at")
        return (previous.get("reason") == "STARTUP_WAIT_RETRY"
                and not previous.get("workbench_continuation")
                and binding is not None and self._binding(sid) == binding
                and self.keeps_reception_on_login(sid)
                and sid != getattr(self.host, "current_session_id", None)
                and self.host.page_states.get(sid, ("",))[0] == "error"
                and getattr(browser, "current_route_kind", None) == "chat_url"
                and not getattr(browser, "_disposed", True) and not getattr(browser, "_popup_pages", None)
                and (last_reload is None or self.clock() - last_reload >= _STARTUP_RELOAD_COOLDOWN)
                and self._startup_source_idle(sid, allow_scope_changed=True))

    def _probe_failed_workbench(self, sid, record, intent, token, owner):
        from core.reception_dom import normalize_account_identity
        from ui.reception_sdk_health import _ready_workbench_script

        now = self.clock()
        previous = intent.get("failed_workbench_probe")
        if previous is not None and now - previous[0] < 10.0:
            return
        browser, page, profile = owner[:3]
        keys = ("session_id", "platform", "profile_dir", "shop_id", "user_id")
        binding = tuple(record.get(key) for key in keys)

        def current():
            if (not self._pending_current(sid, token, intent) or not self._recheck_intent(sid, intent)
                    or sid in self._explicit_pause or sid in getattr(self.host, "_deleting_sessions", ())
                    or sid != getattr(self.host, "current_session_id", None)
                    or self._owner_signature(sid) != owner or getattr(browser, "_disposed", True)
                    or self.host.page_states.get(sid, ("",))[0] != "error"
                    or browser.current_route_kind != "chat_url" or page.profile() is not profile
                    or browser.view.url().toString() != "https://im.jinritemai.com/pc_seller_v2/main/workspace"
                    or _pilot_active(self.host, sid)):
                return False
            fresh = self.host.registry.get(sid) or {}
            if (tuple(fresh.get(key) for key in keys) != binding
                    or tuple(browser.session.get(key) for key in keys) != binding
                    or any(fresh.get(key) is not True for key in
                           ("identity_verified", "ai_enabled", "auto_reply_enabled"))):
                return False
            stopped = self.host.auto_controller.shutdown_state(sid)
            return (all(stopped.get(key) is False for key in
                        ("enabled", "pending", "in_flight", "unverified_dispatch"))
                    and self._startup_source_idle(sid, allow_scope_changed=True))

        if not current():
            return
        probe = (now, object())
        intent["failed_workbench_probe"] = probe

        def received(raw):
            if intent.get("failed_workbench_probe") is not probe:
                return
            intent["failed_workbench_probe"] = (now, object())
            try:
                if (not 0 <= self.clock() - now < 10.0 or not current() or type(raw) is not dict
                        or type(raw.get("document_epoch")) is not str or not raw["document_epoch"]):
                    return
                account = normalize_account_identity(raw.get("account"), "douyin")
                if (account["verified"] is not True
                        or (account["shop_id"], account["user_id"]) != (binding[3], binding[4])
                        or not current()):
                    return
                # This grants neither identity nor send permission. The normal
                # host ready handler schedules its own fresh account probe.
                browser.page_state.emit("ready", "平台接待页面已恢复，正在核验账号…")
                from utils.logger_loguru import get_logger
                get_logger(__name__).info("launch_recovery cause=WORKBENCH_READY_RECHECK action=identity_requested")
            except Exception:
                return

        page.runJavaScript(_ready_workbench_script(), received)

    def _idle_login_wait(self, sid, record, adapter, intent):
        """Park an idle login page or a Feige chat with confirmed expired credentials."""
        host = self.host
        browser = getattr(host, "browsers", {}).get(sid)
        route = getattr(browser, "current_route_kind", "")
        expired_chat = (route == "chat_url" and record.get("platform") == "douyin"
                        and record.get("identity_verified") is True
                        and has_confirmed_login_expiry(
                            browser, getattr(host, "_identity_epochs", {}).get(sid, 0), record))
        if ((route != "login" and not expired_chat)
                or getattr(browser, "_disposed", True)
                or getattr(host, "page_states", {}).get(sid, ("",))[0] != "ready"
                or getattr(host, "account_states", {}).get(sid) not in {None, "unverified"}
                or sid in self._pdd_intents or sid in self._page_resumes
                or sid in self._blocked or sid in self._pending_receipt_resumes
                or (intent is not None and (intent["admitted"] or intent["recovering"] or intent["owner"] is not None))):
            return False
        try:
            session, page = browser.session, browser.view.page()
            if (record.get("session_id") != sid or session.get("session_id") != sid
                    or session.get("platform") != record.get("platform") or not record.get("profile_dir")
                    or session.get("profile_dir") != record["profile_dir"] or browser.profile is None
                    or page.profile() is not browser.profile
                    or reception_page_kind({"platform": "douyin"} if expired_chat else record,
                                           page.url().toString()) != route
                    or not self.keeps_reception_on_login(sid)):
                return False
            runtime = adapter.metadata(sid)
            source = self._source_metadata(sid)
            shutdown = host.auto_controller.shutdown_state(sid)
            return (runtime.get("enabled") is False and runtime.get("phase") in {"OFF", "PAUSED"}
                    and all(runtime.get(k, False) is False for k in
                            ("dispatch_pending", "unverified_dispatch", "stop_unverified", "focus_pending"))
                    and runtime.get("in_flight", 0) == 0 and runtime.get("queued", 0) == 0
                    and runtime.get("cleanup_ok", True) is True
                    and (source.get("phase") == "OFF" or expired_chat and source.get("phase") == "STOPPED")
                    and source.get("cleanup_done") is True and source.get("cleanup_confirmed") is True and source.get("receive_result_unverified", False) is False
                    and (source.get("cleanup_requires_binary") is False or
                         source.get("binary_cleanup_done") is True and source.get("binary_cleanup_confirmed") is True)
                    and all(shutdown.get(k) is False for k in ("enabled", "pending", "in_flight", "unverified_dispatch"))
                    and host.browsers.get(sid) is browser and browser.view.page() is page)
        except Exception:
            # Missing login evidence leaves the normal admission checks in charge.
            return False

    def _maybe_reload_stuck_startup(self, sid, *, cache_stalled=False):
        """Reload the shop page after repeated identical startup timeouts.

        A page-side cache (douyin ingress conversation pull) can stall
        forever; re-running admission against the same frozen page never
        heals, only a reload re-materializes the cache. Bounded: the store
        must not be enabled nor carry uncertainty, explicit pauses are
        respected, and at most one reload per cooldown window.
        """
        try:
            state = self.fleet.metadata([sid])["stores"][sid]
        except Exception:
            return
        if (sid in self._explicit_pause
                or sid in getattr(self.host, "_deleting_sessions", ())
                or self._blocked.get(sid) == "STOP_UNVERIFIED"
                or state.get("enabled") is True or state.get("dispatch_pending") is True
                or state.get("stop_unverified") is True):
            return
        if cache_stalled:
            source = self._source_metadata(sid)
            owner = self._owner_signature(sid)
            wait = self._intents.get(sid, {}).get("cache_wait")
            if (source.get("cleanup_done") is not True or source.get("cleanup_confirmed") is not True
                    or source.get("receive_result_unverified") is True or owner is None or wait is None
                    or sid == getattr(self.host, "current_session_id", None)
                    or any(current is not original for current, original in zip(owner[:3], wait[0][:3]))
                    or owner[3] != wait[0][3]):
                return
        browser = getattr(self.host, "browsers", {}).get(sid)
        if (getattr(browser, "current_route_kind", "") == "login"
                and getattr(self.host, "page_states", {}).get(sid, ("",))[0] == "ready"):
            return
        entry = self._startup_reloads.setdefault(sid, {"count": 0, "at": None})
        entry["count"] += 1
        if not cache_stalled and entry["count"] < _STARTUP_RELOAD_THRESHOLD:
            return
        if entry["at"] is not None and self.clock() - entry["at"] < _STARTUP_RELOAD_COOLDOWN:
            return
        if browser is None:
            return
        entry["count"], entry["at"] = 0, self.clock()
        try:
            browser.reload()
        except Exception:
            return

    def _focus_read_stalled(self, sid):
        """A focus READ whose runJavaScript never returned is a render stall.

        The READ phase performs no send and has no platform side effect, so a
        reload is safe. The signature (last_read_result still PENDING plus a
        DEADLINE_EXPIRED/REQUEST_EXPIRED failure) persists across retries.
        """
        try:
            focus = getattr(self.host, "store_focus", None)
            if focus is None:
                return False
            meta = focus.metadata(sid)
            failure = meta.get("last_failure") or {}
            return (meta.get("last_read_result") == "PENDING"
                    and failure.get("reason") in {"DEADLINE_EXPIRED", "REQUEST_EXPIRED"})
        except Exception:
            return False

    def _tick_runtime_stalls(self):
        """Reload a running or soft-paused shop while its page/listener remains stalled."""
        for sid in tuple(self._targets):
            if (sid in self._explicit_pause
                    or sid in getattr(self.host, "_deleting_sessions", ())):
                self._runtime_stalls.pop(sid, None)
                continue
            try:
                state = self.fleet.metadata([sid])["stores"][sid]
            except Exception:
                continue
            # 2026-12-04 聚焦读取停顿（SDK target reader 的 runJavaScript 回调
            # 不返回）是渲染停顿的独立签名，且 READ 阶段无发送副作用，即便
            # dispatch_pending 为真也可安全重载——单独放行，不因守卫跳过。
            focus_stalled = self._focus_read_stalled(sid)
            source = self._source_metadata(sid)
            page_kind = getattr(self.host, "page_states", {}).get(sid, ("",))[0]
            # 先算 stall 原因（含软暂停店：源已 retire 但页面仍 ready 的瞬时停顿），
            # 硬暂停/在途/stop 未确认再另行跳过。
            if focus_stalled:
                cause = "FOCUS_READ_STALLED"
            elif page_kind == "error":
                cause = "PAGE_LOAD_FAILED"
            elif source.get("receive_result_unverified") is True:
                cause = "RECEIVE_RESULT_UNVERIFIED"
            elif source.get("poll_callback_timed_out") is True:
                cause = "POLL_CALLBACK_TIMEOUT"
            elif (state.get("enabled") is True and state.get("phase") == "RUNNING"
                  and source.get("ready") is not True and page_kind == "ready"):
                # 源未就绪但页面正常：源订阅失败/已 retire（fleet 相位仍 RUNNING、
                # 但源 capability 已 False），重载页面可重新触发订阅，在 120s 防抖
                # 到期前恢复，避免 SOURCE_OR_PAGE_NOT_READY 暂停。用源的即时 ready
                # 而非 fleet 缓存的 ready（防抖期内 fleet entry.ready 不更新）。
                cause = "SOURCE_NOT_READY"
            else:
                cause = None
            if cause is None:
                self._runtime_stalls.pop(sid, None)
                continue
            # A failed receive request can soft-pause the shop before the watchdog's delay expires.
            source_failure = source.get("last_source_failure")
            resume_receive = (
                cause == "RECEIVE_RESULT_UNVERIFIED" and page_kind == "ready"
                and state.get("platform") == "pinduoduo"
                and state.get("phase") == "PAUSED" and state.get("reason") == cause
                and getattr(self.host, "account_states", {}).get(sid) == "verified"
                and source.get("receive_unverified_cause") == "RECEIVE_MARK_FAILED_REQUEST"
                and isinstance(source_failure, dict) and source_failure.get("action") == "poll"
                and source_failure.get("check") == "native_source_callback_timeout"
                and state.get("unverified_dispatch") is not True and sid not in self._stopping
            )
            if resume_receive:
                try:
                    shutdown = self.host.auto_controller.shutdown_state(sid)
                    resume_receive = all(shutdown.get(key) is False for key in (
                        "enabled", "pending", "in_flight", "unverified_dispatch",
                    ))
                except Exception:
                    resume_receive = False
            # PAGE_LOAD_FAILED 是页面级故障（渲染停顿/加载失败）：已准入过的店
            # （source 非 OFF）无论 fleet enabled 与否都应 reload 自愈——否则
            # page=error 把店打到 PAUSED(enabled=False) 后 reload 被跳过、永久
            # 卡死。未准入的店（source OFF）由 _recover_startup_page 准入恢复
            # 处理，这里不重复 reload。
            if cause == "PAGE_LOAD_FAILED":
                if (source.get("phase") == "OFF"
                        or state.get("dispatch_pending") is True
                        or state.get("stop_unverified") is True):
                    self._runtime_stalls.pop(sid, None)
                    continue
            elif ((state.get("enabled") is not True and not resume_receive)
                    or (state.get("dispatch_pending") is True and not focus_stalled)
                    or state.get("stop_unverified") is True):
                self._runtime_stalls.pop(sid, None)
                continue
            entry = self._runtime_stalls.setdefault(sid, {"first": None, "at": None})
            if entry["first"] is None:
                entry["first"] = self.clock()
            reload_after = (_FOCUS_STALL_RELOAD_AFTER if cause == "FOCUS_READ_STALLED"
                            else _SOURCE_NOT_READY_RELOAD_AFTER
                            if cause in {"SOURCE_NOT_READY", "RECEIVE_RESULT_UNVERIFIED"}
                            else _RUNTIME_STALL_RELOAD_AFTER)
            if self.clock() - entry["first"] < reload_after:
                continue
            if entry["at"] is not None and self.clock() - entry["at"] < _STARTUP_RELOAD_COOLDOWN:
                continue
            browser = getattr(self.host, "browsers", {}).get(sid)
            if browser is None:
                continue
            entry["first"], entry["at"] = None, self.clock()
            try:
                browser.reload()
                from utils.logger_loguru import get_logger
                get_logger(__name__).info("runtime_recovery store={} platform={} cause={} action=reloaded",
                                          sid[:12], state.get("platform"), cause)
            except Exception:
                pass

    # -- page pool ------------------------------------------------------------
    def _page_pool_active(self, sid):
        """A store the pool must not touch: parked, stopping, or user-paused."""
        return sid in self._parked or sid in self._stopping or sid in self._explicit_pause

    def _page_pool_snapshot(self, sid, obligation_backlog):
        browser = self.host.browsers.get(sid)
        loaded = (browser is not None and getattr(browser, "_disposed", False) is False
                  and getattr(browser, "view", None) is not None
                  and not getattr(browser, "_suspended", False))
        try:
            state = self.fleet.metadata([sid])["stores"][sid]
        except Exception:
            state = {}
        source = self._source_metadata(sid)
        running = (state.get("enabled") is True and state.get("ready") is True
                   and source.get("ready") is True)
        busy = (state.get("dispatch_pending") is True
                or state.get("stop_unverified") is True
                or state.get("unverified_dispatch") is True
                or source.get("receive_result_unverified") is True
                or source.get("poll_callback_timed_out") is True
                or source.get("last_source_failure") is not None
                or source.get("phase") in {"STARTING", "BLOCKED"}
                or sid in getattr(self.host.store_source, "_pending", ())
                or sid in getattr(self.host.store_source, "_blocked", ()))
        obligation_due = bool(obligation_backlog.get(sid))
        return {"loaded": loaded, "running": running, "busy": busy or obligation_due,
                "obligation_due": obligation_due}

    def _page_pool_backlog(self, sids):
        """One shared SQLite query: {sid: True if it has open/in_flight obligations}."""
        try:
            from core.reception_reply_obligation import (SUPPORTED_PLATFORMS,
                                                         obligation_store_key, shared_obligation_ledger)
            keys, by_key = [], {}
            for sid in sids:
                record = self.host.registry.get(sid) or {}
                if (record.get("identity_verified") is not True or not record.get("shop_id")
                        or record.get("platform") not in SUPPORTED_PLATFORMS):
                    continue
                key = obligation_store_key(record["platform"], record["shop_id"])
                keys.append(key)
                by_key[key] = sid
            if not keys:
                return {}
            counts = shared_obligation_ledger().backlog_counts(keys)
            result = {}
            for key, sid in by_key.items():
                row = counts.get(key) or {}
                result[sid] = (row.get("open", 0) or 0) + (row.get("in_flight", 0) or 0) > 0
            return result
        except Exception:
            return {}

    def _page_pool_stopped(self, sid):
        """True once the source cleanly confirmed its stop after _begin_park."""
        source = self._source_metadata(sid)
        if source.get("phase") == "STOPPED":
            return True
        if (source.get("cleanup_confirmed") is True and source.get("ready") is not True
                and sid not in getattr(self.host.store_source, "_pending", ())
                and sid not in getattr(self.host.store_source, "_blocked", ())):
            return True
        return False

    def _begin_park(self, sid):
        """Stop the source cleanly first; suspend the view only once confirmed.

        ``pause(explicit=False)`` is the tested fault-pause path: it stops the
        source without rewriting the saved reply preference and schedules a
        30s self-heal re-admission — which the _stopping guard suppresses until
        the view is actually suspended and the store is parked.
        """
        if sid in self._parked or sid in self._stopping:
            return
        self._stopping[sid] = self.clock()
        try:
            self.pause([sid], explicit=False)
        except Exception:
            # Pause failed; drop the pending stop so we don't wedge the store.
            self._stopping.pop(sid, None)

    def _finish_park(self, sid):
        browser = self.host.browsers.get(sid)
        if browser is not None and callable(getattr(browser, "suspend", None)):
            try:
                browser.suspend()
            except Exception:
                pass
        self._stopping.pop(sid, None)
        self._parked.add(sid)
        self._page_pool.note_parked(sid, self.clock())

    def _wake_store(self, sid):
        browser = self.host.browsers.get(sid)
        if browser is not None and callable(getattr(browser, "resume", None)):
            try:
                browser.resume()
            except Exception:
                pass
        self._parked.discard(sid)
        self._stopping.pop(sid, None)
        self._page_pool.note_woken(sid, self.clock())

    def wake_parked_store(self, sid):
        """公开入口：操作员切到已挂起的店时恢复渲染壳并触发重新准入。

        非挂起店是 no-op。唤醒后靠既有自愈扫描重新准入（同一 fault 恢复路径）。
        """
        if sid in self._parked or sid in self._stopping:
            self._wake_store(sid)
            self._restore_at[sid] = self.clock()

    def _tick_page_pool(self):
        if not self._page_pool.config.enabled or self._disposed or self.host._disposed:
            return
        now = self.clock()
        if now - self._page_pool_tick_at < 2.0:
            return
        self._page_pool_tick_at = now

        # Advance the two-phase park: stop-confirmed -> suspend the view.
        for sid in list(self._stopping):
            if sid in getattr(self.host, "_deleting_sessions", ()):
                self._stopping.pop(sid, None)
                self._page_pool.forget(sid)
                continue
            if self._page_pool_stopped(sid):
                self._finish_park(sid)
            elif now - self._stopping[sid] >= 60.0:
                # Stop never confirmed: give up cleanly and keep the view loaded.
                self._stopping.pop(sid, None)
                self._page_pool.forget(sid)

        # Build snapshots for the stores the pool is allowed to manage. 当前
        # 正在被操作员查看的店绝不挂起（否则会把用户眼前的页面清空）。
        selected_sid = getattr(self.host, "current_session_id", None)
        # 挂起（parked）的店必须包含进快照：否则 decide() 的唤醒循环拿不到
        # 它们的 snap（candidate_sids 里没有 → stores.get(sid) 是 None →
        # continue），挂起店永远无法被自动唤醒，卡在 PAUSED 直到手动开启。
        # 仅排除「停用中」与「显式暂停」，不排除 _parked。
        candidate_sids = [sid for sid in tuple(self._targets)
                          if sid in self.host.browsers
                          and sid not in self._stopping
                          and sid not in self._explicit_pause
                          and sid != selected_sid
                          and sid not in getattr(self.host, "_deleting_sessions", ())]
        if not candidate_sids:
            return
        backlog = self._page_pool_backlog(candidate_sids)
        stores = {}
        for sid in candidate_sids:
            snap = self._page_pool_snapshot(sid, backlog)
            stores[sid] = snap
            if snap["busy"]:
                self._page_pool.mark_activity(sid, now)
            elif snap["running"]:
                # 第一次看到 RUNNING 的店：记一个起点，给足 park_idle 宽限，
                # 避免刚准入就被判「闲置 since 0」立刻挂起。
                self._page_pool.ensure_known(sid, now)

        to_park, to_wake = self._page_pool.decide(now, stores)
        for sid in to_wake:
            # 自愈扫描会重新准入（同一 fault 恢复路径），见 wake_parked_store。
            self.wake_parked_store(sid)
        for sid in to_park:
            self._begin_park(sid)

    def _tick_login_suspend(self):
        """Release renderers only for background pages already waiting for login."""
        if self._disposed or self.host._disposed:
            return
        if self._page_pool.config.enabled:
            return  # 页面池开启时由其自身逻辑管理挂起/唤醒
        browsers = getattr(self.host, "browsers", {})
        for sid, started in tuple(self._pending.items()):
            # The login route during startup may still redirect into the workbench.
            if started is not None or sid in self._parked or sid == getattr(self.host, "current_session_id", None):
                continue
            browser = browsers.get(sid)
            if (getattr(browser, "current_route_kind", "") != "login"
                    or getattr(browser, "_suspended", False) or getattr(browser, "_popup_pages", None)):
                continue
            token, intent = self._pending_tokens.get(sid), self._intents.get(sid)
            try:
                record = self.host.registry.get(sid) or {}
                adapter = self.adapters.get(record.get("platform"))
                if (adapter is None or not self._idle_login_wait(sid, record, adapter, intent)
                        or not self._pending_current(sid, token, intent) or browsers.get(sid) is not browser
                        or getattr(browser, "_popup_pages", None)
                        or sid == getattr(self.host, "current_session_id", None)):
                    continue
                if (record.get("platform") == "douyin" and record.get("identity_verified") is True
                        and intent is not None and intent.get("binding") is not None):
                    # Qt can finish the login document before Feige redirects a
                    # reusable session. Discarding at that point stops the script.
                    now = self.clock()
                    ready_at = intent.setdefault("background_login_ready_at", now)
                    if now - ready_at < _SAVED_FEIGE_LOGIN_PARK_GRACE_SECONDS:
                        continue
                browser.suspend()
                if getattr(browser, "_suspended", False):
                    self._parked.add(sid)
            except Exception:
                pass

    def _tick_page_resumes(self):
        for sid, permit in tuple(self._page_resumes.items()):
            def current():
                return (self._page_resumes.get(sid) is permit and not self._disposed
                    and not self.host._disposed and sid not in self._explicit_pause
                    and sid not in getattr(self.host, "_deleting_sessions", ()))
            try:
                record = self.host.registry.get(sid) or {}
                owner = self._owner_signature(sid)
                account = self.host.account_states.get(sid)
                if (not current() or self.clock() >= permit["deadline"]
                        or self._binding(sid) != permit["binding"] or record.get("ai_enabled") is not True
                        or owner is None or any(owner[i] is not permit["owner"][i] for i in range(3))
                        or account in {"mismatch", "expired", "auth_failed", "login_expired", "failed"}):
                    self._page_resumes.pop(sid, None)
                    # 许可终止时必须把自愈资格交还重准入扫描（2026-11-13
                    # 「只能重启才恢复」第二例）：准入成功后 _restore_at 已
                    # 被 pop，页面重载许可（发放时 _cancel_intent）是恢复
                    # 的唯一载体；许可到期/失效若不重新排队，重准入扫描
                    # （for sid in self._restore_at）永远看不到该店，intent
                    # 又已 desired=False——页面哪怕 10 分钟后恢复也没人再
                    # 去准入，店铺只能重启才能恢复。被删除/显式暂停的店铺
                    # 由扫描自身的跳过条件拦住，不会误恢复。
                    self._restore_at[sid] = self.clock() + 30.0
                    continue
                shutdown = self.host.auto_controller.shutdown_state(sid)
                backend = self.adapters[record.get("platform")].metadata(sid)
                identity_timeout = permit.get('identity_timeout') is True
                if identity_timeout and owner[3:] != permit['owner'][3:]:
                    self._page_resumes.pop(sid, None)
                    continue
                if (shutdown.get("unverified_dispatch") is not False
                        or backend.get("unverified_dispatch") is not False
                        or backend.get("stop_unverified") is True):
                    self._page_resumes.pop(sid, None)
                    continue
                if (account != "verified" or self.host.page_states.get(sid, (None,))[0] != "ready"
                        or (not permit.get('identity_refreshed') if identity_timeout else
                            any(owner[i] <= permit["owner"][i] for i in (3, 4)))
                        or any(shutdown.get(k) is not False for k in ("enabled", "pending", "in_flight"))
                        or backend.get("enabled") is not False or backend.get("in_flight") not in (False, 0)
                        or self._source_metadata(sid).get("ready") is not True):
                    continue
                scope, _ = self.host.store_source.current_scope(sid)
                document = scope.document_epoch.partition(":")[2]
                if (not document or (document != permit['document'] if identity_timeout else document == permit['document'])
                        or scope.platform != record.get("platform")
                        or (scope.shop_id, scope.operator_id) != permit["binding"][2:4]):
                    continue
                # Source probes may synchronously invoke pause/delete callbacks.
                if (not current() or self._binding(sid) != permit["binding"]
                        or self._owner_signature(sid) != owner):
                    continue
                self._page_resumes.pop(sid, None)
                self.start([sid])
            except Exception:
                # A still-loading page has no current_scope. Keep the bounded
                # intent; never turn a failed read into permission to start.
                continue

    def _binding(self, sid):
        record = self.host.registry.get(sid) or {}
        try:
            identity = ReceptionFleet._identity(record)
        except (KeyError, ValueError):
            return None
        profile = record.get("profile_dir")
        # 2026-11-18 P0 泛化：绑定白名单随 adapter 注册表动态扩展（此前
        # 硬编码 {"douyin", "pinduoduo"}），新平台注册后自动可绑定。
        if (record.get("session_id") != sid or identity[0] not in set(self.adapters)
                or type(profile) is not str or not profile or profile.strip() != profile
                or any(ord(char) < 32 for char in profile)):
            return None
        return (sid, *identity, profile)

    def _owner_signature(self, sid):
        # These are local objects/epochs, not a new browser or platform probe.
        try:
            browser = self.host.browsers[sid]
            page, profile = browser.view.page(), browser.profile
            identity_epoch = self.host._identity_epochs[sid]
            controller_epoch = self.host.auto_controller._epochs[sid]
            if type(identity_epoch) is not int or type(controller_epoch) is not int:
                return None
            return (browser, page, profile, identity_epoch, controller_epoch)
        except (AttributeError, KeyError, RuntimeError):
            return None

    def _source_metadata(self, sid):
        try:
            value = self.host.store_source.metadata(sid)
            return value if type(value) is dict else {}
        except Exception:
            return {}

    def _retirement(self, sid):
        source = self._source_metadata(sid)
        try:
            row = source["ownership_diagnostics"]["last_active_retire"]
            cause = row["observer_context_retire"]
            sequence = cause["retire_sequence"]
            if type(sequence) is not int or not 0 < sequence <= 1000000000:
                return None
            return row, cause, sequence
        except (KeyError, TypeError):
            return None

    def _startup_retry(self, sid):
        proof = self._source_metadata(sid).get("startup_retry")
        if (type(proof) is not dict or type(proof.get("schema_version")) is not int
                or proof["schema_version"] != 1 or type(proof.get("generation")) is not int
                or not 0 < proof["generation"] <= 1000000000
                or type(proof.get("run_key")) is not str
                or re.fullmatch(r"[a-f0-9]{32}", proof["run_key"]) is None):
            return None, False
        return ((proof["generation"], proof["run_key"]),
                proof.get("cache_rejected_before_baseline") is True)

    def _new_intent(self, sid, binding):
        self._intent_generation += 1
        retirement = self._retirement(sid)
        intent = {"desired": True, "generation": self._intent_generation, "binding": binding,
            "admitted": False, "owner": None, "recovering": False, "phase": "ACTIVE", "reason": "EXPLICIT_START",
            "retire_sequence": retirement[2] if retirement else 0, "attempts": 0, "next_retry": 0.0,
            "startup_run": None, "startup_cache_recovery": False}
        self._intents[sid] = intent
        return intent

    def _cancel_intent(self, sid, reason, *, phase="BLOCKED"):
        pdd = self._pdd_intents.get(sid)
        if pdd is not None:
            pdd.update(desired=False, recovering=False, phase=phase, reason=reason)
        intent = self._intents.get(sid)
        if intent is not None:
            self._intent_generation += 1
            intent.update(desired=False, generation=self._intent_generation, recovering=False,
                          phase=phase, reason=reason, next_retry=0.0)
        self._pending_tokens.pop(sid, None)

    def _pdd_binding(self, sid):
        record = self.host.registry.get(sid) or {}
        ref = record.get("legacy_account")
        if (record.get("session_id") != sid or record.get("platform") != "pinduoduo"
                or type(ref) is not dict or ref.get("channel_name") != "pinduoduo"
                or any(type(ref.get(k)) is not str or not ref[k] or ref[k].strip() != ref[k]
                       for k in ("shop_id", "user_id"))):
            return None
        return ("pinduoduo", ref["shop_id"], ref["user_id"])

    def _pdd_current(self, sid, intent):
        record = self.host.registry.get(sid) or {}
        valid = (not self._disposed and not self.host._disposed
            and self._pdd_intents.get(sid) is intent and intent["desired"] is True
            and sid not in getattr(self.host, "_deleting_sessions", ())
            and intent["binding"] is not None and self._pdd_binding(sid) == intent["binding"]
            and (not intent["admitted"] or record.get("ai_enabled") is True
                 and record.get("auto_reply_enabled") is True))
        return (valid and not self._disposed and not self.host._disposed
                and self._pdd_intents.get(sid) is intent and intent["desired"] is True
                and sid not in getattr(self.host, "_deleting_sessions", ()))

    @staticmethod
    def _pdd_same_owner(before, after):
        return (type(before) is tuple and type(after) is tuple and len(before) == len(after) == 6
                and all(a is b for a, b in zip(before, after)))

    def _pdd_enable_guard(self, sid, snapshot):
        intent = self._pdd_intents.get(sid)
        if intent is None or not self._pdd_current(sid, intent) or type(snapshot) is not dict:
            return False
        record = self.host.registry.get(sid) or {}
        if (snapshot.get("canonical") != intent["binding"] or snapshot.get("mws_continuous") is not True
                or snapshot.get("ready") is not True or snapshot.get("idle") is not True
                or snapshot.get("terminal") is True or snapshot.get("in_flight") is True
                or snapshot.get("unverified_dispatch") is True
                or record.get("auto_reply_enabled") is not True or record.get("ai_enabled") is not True):
            return False
        if intent["admitted"]:
            if (not self._pdd_same_owner(intent["owner"], snapshot.get("owner"))
                    or snapshot.get("mws_socket") is not intent["mws_socket"]
                    or snapshot.get("mws_epoch") != intent["mws_epoch"]):
                return False
            if intent["recovering"]:
                if (snapshot.get("loss_reason") not in PDD_TRANSIENT_RETIRE_REASONS
                        or snapshot.get("titan_epoch", 0) <= intent["titan_epoch"]
                        or snapshot.get("loss_sequence", 0) <= intent["loss_sequence"]
                        or snapshot.get("retired_closed") is not True):
                    return False
            elif (snapshot.get("titan_epoch") != intent["titan_epoch"]
                  or snapshot.get("loss_sequence") != intent["loss_sequence"]):
                return False
        return self._pdd_current(sid, intent)

    def _pdd_admitted(self, sid):
        intent = self._pdd_intents.get(sid)
        if intent is None or not self._pdd_current(sid, intent):
            return
        snapshot = self.pdd.recovery_snapshot(sid)
        if not self._pdd_current(sid, intent) or type(snapshot) is not dict:
            return
        if snapshot.get("enabled") is not True or snapshot.get("ready") is not True:
            return
        intent.update(admitted=True, owner=snapshot["owner"], mws_socket=snapshot["mws_socket"],
            mws_epoch=snapshot["mws_epoch"], titan_epoch=snapshot["titan_epoch"],
            loss_sequence=snapshot["loss_sequence"], recovering=False, phase="ACTIVE", reason="BACKEND_READY")

    def _reject_pdd(self, sid, reason, expected=None):
        intent = self._pdd_intents.get(sid)
        if (intent is None or intent["desired"] is not True
                or expected is not None and intent is not expected):
            return
        self._cancel_intent(sid, reason)
        self._pending.pop(sid, None)
        self.fleet.disable([sid])

    def _tick_pdd_recovery(self):
        for sid, intent in tuple(self._pdd_intents.items()):
            try:
                self._tick_pdd_one(sid, intent)
            except Exception:
                self._reject_pdd(sid, "RECOVERY_BACKEND_STOPPED", intent)

    def _tick_pdd_one(self, sid, intent):
            if intent["desired"] is not True or not intent["admitted"]:
                return
            if not self._pdd_current(sid, intent):
                self._reject_pdd(sid, "RECOVERY_BINDING_CHANGED", intent)
                return
            snapshot = self.pdd.recovery_snapshot(sid)
            if not self._pdd_current(sid, intent):
                self._reject_pdd(sid, "RECOVERY_BINDING_CHANGED", intent)
                return
            state = self.fleet.metadata([sid])["stores"][sid]
            if (type(snapshot) is not dict or not self._pdd_same_owner(intent["owner"], snapshot.get("owner"))
                    or snapshot.get("canonical") != intent["binding"]
                    or snapshot.get("mws_socket") is not intent["mws_socket"]
                    or snapshot.get("mws_epoch") != intent["mws_epoch"]):
                self._reject_pdd(sid, "RECOVERY_BINDING_CHANGED", intent)
            elif (state.get("stop_unverified") is True or snapshot.get("unverified_dispatch") is True):
                self._reject_pdd(sid, "RECOVERY_STOP_UNVERIFIED", intent)
            elif snapshot.get("mws_continuous") is not True or snapshot.get("terminal") is True:
                self._reject_pdd(sid, "RECOVERY_IDENTITY_REJECTED", intent)
            elif state.get("requested") is True and snapshot.get("enabled") is True:
                intent.update(phase="ACTIVE", reason="BACKEND_READY")
            elif snapshot.get("in_flight") is True:
                self._reject_pdd(sid, "RECOVERY_STOP_UNVERIFIED", intent)
            elif snapshot.get("loss_sequence", 0) <= intent["loss_sequence"]:
                # During the fleet grace period, the owned source can go down
                # before either the fleet status or the retirement cause changes.
                waiting_for_cause = (state.get("reason") == "SOURCE_OR_PAGE_NOT_READY"
                    or (state.get("requested") is True and state.get("reason") == "BACKEND_READY"))
                if snapshot.get("ready") is False and waiting_for_cause:
                    if not intent["recovering"]:
                        intent.update(recovering=True, started=self.clock())
                    intent.update(phase="WAIT_PROOF", reason="WAIT_PROOF")
                    if self.clock() - intent["started"] >= self.timeout:
                        self._reject_pdd(sid, "RECOVERY_CAUSE_REJECTED", intent)
                else:
                    self._reject_pdd(sid, "RECOVERY_CAUSE_REJECTED", intent)
            elif snapshot.get("loss_reason") not in PDD_TRANSIENT_RETIRE_REASONS:
                self._reject_pdd(sid, "RECOVERY_CAUSE_REJECTED", intent)
            else:
                if not intent["recovering"]:
                    intent.update(recovering=True, started=self.clock())
                intent.update(phase="WAIT_PROOF", reason=snapshot["loss_reason"])
                if self.clock() - intent["started"] >= self.timeout:
                    self._reject_pdd(sid, "RECOVERY_CLEANUP_UNCONFIRMED", intent)
                elif self._pdd_enable_guard(sid, snapshot):
                    if self._store_guard(sid):
                        self._reject_pdd(sid, "RECOVERY_STOP_UNVERIFIED", intent)
                        return
                    intent["attempts"] = min(1000000, intent["attempts"] + 1)
                    admitted = self.fleet.enable([sid])["stores"][sid]
                    if self._pdd_current(sid, intent):
                        if admitted.get("requested") is True:
                            self._pdd_admitted(sid)
                        else:
                            self._reject_pdd(sid, "RECOVERY_RETRY_FAILED", intent)

    def _pending_current(self, sid, token, intent):
        return (not self._disposed and not self.host._disposed
            and token is not None and self._pending_tokens.get(sid) is token
            and (sid not in self._pdd_intents or self._pdd_current(sid, self._pdd_intents[sid]))
            and (intent is None or self._intents.get(sid) is intent and intent["desired"] is True))

    def _recheck_intent(self, sid, intent):
        """A synchronous proof/backend callback may revoke this generation."""
        def current():
            return (not self._disposed and not self.host._disposed
                and self._intents.get(sid) is intent and intent["desired"] is True)
        if not current():
            return False
        invalid = self._intent_valid(sid, intent)
        if not current():
            return False
        if invalid:
            self._reject_intent(sid, invalid)
            return False
        return True

    def _desired_conflict(self, sid, binding):
        if binding is None:
            return ""
        for other_sid, other in self._intents.items():
            held = other["binding"]
            if other_sid != sid and other["desired"] is True and held and held[1:3] == binding[1:3]:
                return "DUPLICATE_ACCOUNT" if held[1:4] == binding[1:4] else "SHOP_ALREADY_ACTIVE"
        return ""

    def _intent_valid(self, sid, intent):
        record = self.host.registry.get(sid) or {}
        if sid in getattr(self.host, "_deleting_sessions", ()):
            return "SHOP_REMOVAL_PENDING"
        if intent["binding"] is not None and self._binding(sid) != intent["binding"]:
            return "RECOVERY_BINDING_CHANGED"
        if (intent["admitted"] or intent["owner"] is not None) and record.get("ai_enabled") is not True:
            return "RECOVERY_BACKEND_STOPPED"
        if (not intent["admitted"] and intent["owner"] is not None
                and record.get("auto_reply_enabled") is not True):
            return "RECOVERY_BACKEND_STOPPED"
        if intent["owner"] is not None:
            owner, current = intent["owner"], self._owner_signature(sid)
            if (current is None or any(current[index] is not owner[index] for index in range(3))
                    or current[3:] != owner[3:]):
                return "RECOVERY_BINDING_CHANGED"
        account = getattr(self.host, "account_states", {}).get(sid)
        if account in {"mismatch", "expired", "auth_failed", "login_expired", "failed"}:
            return "RECOVERY_IDENTITY_REJECTED"
        return ""

    def _recovery_proof(self, sid):
        """Require the stopped sender and every listener in the selected source."""
        source = self._source_metadata(sid)
        cleanup_pairs = [("cleanup_done", "cleanup_confirmed")]
        binary_pair = ("binary_cleanup_done", "binary_cleanup_confirmed")
        if source.get("cleanup_requires_binary") is not False or any(key in source for key in binary_pair):
            cleanup_pairs.append(binary_pair)
        record = self.host.registry.get(sid) or {}
        try:
            state = self.host.auto_controller.shutdown_state(sid)
            # 2026-11-18 P0 泛化：恢复证明按会话平台取 adapter（intent 链
            # 平台此前恒为 douyin 字面量）。
            runtime = self.adapters[record.get("platform")].metadata(sid)
        except Exception:
            return "WAIT_PROOF"
        if (type(state) is not dict or runtime.get("unverified_dispatch") is True
                or runtime.get("stop_unverified") is True
                or state.get("unverified_dispatch") is not False):
            return "RECOVERY_STOP_UNVERIFIED"
        if any(source.get(done) is True and source.get(confirmed) is not True
               for done, confirmed in cleanup_pairs):
            return "RECOVERY_CLEANUP_UNCONFIRMED"
        if (any(state.get(key) is not False for key in ("enabled", "pending", "in_flight"))
                or runtime.get("enabled") is not False
                or not (runtime.get("in_flight") is False or type(runtime.get("in_flight")) is int
                        and runtime["in_flight"] == 0)):
            return "WAIT_CLEANUP"
        if not all(source.get(key) is True for pair in cleanup_pairs for key in pair):
            return "WAIT_CLEANUP"
        return ""

    def _retry_later(self, sid, intent):
        self._pending.pop(sid, None)
        self._pending_tokens.pop(sid, None)
        intent.update(recovering=True, phase="RETRY_WAIT", reason="RECOVERY_RETRY_FAILED",
            next_retry=self.clock() + min(30, 2 ** min(5, intent["attempts"] + 1)))

    def _expire_pending_admission(self, sid, token, intent, *, cache_stalled=False):
        if not self._pending_current(sid, token, intent):
            return
        self._pending.pop(sid, None)
        self._stop_pending(sid, pending_token=token)
        if not self._pending_current(sid, token, intent):
            return
        if intent is not None and intent["recovering"]:
            source = self._source_metadata(sid)
            failure = source.get("last_source_failure") or {}
            if (sid != getattr(self.host, "current_session_id", None)
                    and (self.host.registry.get(sid) or {}).get("platform") == "douyin"
                    and source.get("cleanup_done") is True and source.get("cleanup_confirmed") is True
                    and source.get("receive_result_unverified") is not True
                    and failure.get("action") == "poll"
                    and failure.get("check") == "native_source_callback_timeout"
                    and not _pilot_active(self.host, sid)
                    and self._recheck_intent(sid, intent)
                    and self._pending_current(sid, token, intent)):
                self._maybe_reload_stuck_startup(sid)
            if self._pending_current(sid, token, intent) and self._recheck_intent(sid, intent):
                self._retry_later(sid, intent)
            return
        # Keep the store eligible for a fresh probe once the page recovers.
        self._ever_enabled.add(sid)
        self._restore_at[sid] = self.clock() + 30.0
        self._cancel_intent(sid, "STARTUP_WAIT_RETRY")
        self._maybe_reload_stuck_startup(sid, cache_stalled=cache_stalled)

    def _reject_intent(self, sid, reason):
        self._cancel_intent(sid, reason)
        if sid in self._pending:
            self._pending.pop(sid, None)
            self._stop_pending(sid)
        self.fleet.disable([sid])

    def _tick_recovery(self):
        for sid, intent in tuple(self._intents.items()):
            if not self._recheck_intent(sid, intent):
                continue
            if sid in self._pending_tokens or sid in self._pending:
                continue
            if not intent["admitted"]:
                if (intent["phase"] == "RETRY_WAIT" and self.clock() >= intent["next_retry"]
                        and sid not in self._blocked and sid not in self._preflights
                        and sid not in self._page_resumes and sid not in self._explicit_pause
                        and sid not in self._pilot_only
                        and os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") != "1"
                        and getattr(self.host, "_pilot_guard_token", None) is None):
                    try:
                        record = self.host.registry.get(sid) or {}
                        adapter = self.adapters.get(record.get("platform"))
                        if getattr(adapter, "uses_intent", False) and self._recheck_intent(sid, intent):
                            if intent["owner"] is not None:
                                proof = self._recovery_proof(sid)
                                if not self._recheck_intent(sid, intent):
                                    continue
                                if proof.startswith("RECOVERY_"):
                                    self._reject_intent(sid, proof)
                                    continue
                                if proof:
                                    intent["reason"] = proof
                                    continue
                            intent["attempts"] = min(1000000, intent["attempts"] + 1)
                            self._prepare_admission(sid, adapter, intent, retry=True)
                    except Exception:
                        if self._intents.get(sid) is intent and intent["desired"] is True:
                            self._retry_later(sid, intent)
                continue
            try:
                # 2026-11-18 P0 泛化：恢复 tick 按会话平台的 adapter 取元
                # 数据（binding 可能为 None——legacy 无 profile 会话）。
                record = self.host.registry.get(sid) or {}
                backend = self.adapters[record.get("platform")].metadata(sid)
            except Exception:
                # 2026-11-15 强制接管：metadata 读取异常属瞬时故障（浏览器重
                # 建中/运行时短暂不可用），退避重试而非放弃意图——此前一次
                # 异常即 RECOVERY_BACKEND_STOPPED 永久挂起，违背强制接管。
                if self._recheck_intent(sid, intent):
                    self._retry_later(sid, intent)
                continue
            if not self._recheck_intent(sid, intent):
                continue
            state = self.fleet.metadata([sid])["stores"][sid]
            confirmation_pending = (state.get("requested") is True and backend.get("enabled") is True
                and backend.get("dispatch_pending") is True)
            if (state.get("stop_unverified") is True or self._blocked.get(sid) == "STOP_UNVERIFIED"
                    or backend.get("unverified_dispatch") is True and not confirmation_pending
                    or backend.get("stop_unverified") is True):
                self._reject_intent(sid, "RECOVERY_STOP_UNVERIFIED")
                continue
            if state.get("requested") is True and backend.get("enabled") is True:
                if backend.get("ready") is True:
                    intent.update(recovering=False, phase="ACTIVE", reason="BACKEND_READY",
                                  startup_cache_recovery=False)
                else:
                    # Admission reserves a run; only its fresh baseline makes
                    # recovery complete. A reconnect can fail during STARTING.
                    # A runtime that never reports ready used to hold this
                    # intent in PREPARING for the rest of the process; bound
                    # the wait, then reject so the restore scan re-admits the
                    # store through the full preflight path instead.
                    if intent.get("reason") != "BACKEND_BASELINE_PENDING":
                        intent["ready_wait"] = self.clock() + 300.0
                    if self.clock() >= intent.get("ready_wait", self.clock() + 300.0):
                        self._reject_intent(sid, "RECOVERY_BACKEND_STALLED")
                    else:
                        intent.update(phase="PREPARING", reason="BACKEND_BASELINE_PENDING")
                continue
            startup_run, startup_rejected = self._startup_retry(sid)
            if not self._recheck_intent(sid, intent):
                continue
            startup_allowed = bool(intent["binding"] and intent["owner"] is not None
                and startup_run is not None and startup_run == intent.get("startup_run") and startup_rejected)
            if (intent.get("startup_cache_recovery") and (not startup_allowed
                    or backend.get("phase") != "PAUSED" or backend.get("reason") != "SOURCE_NOT_READY")):
                self._reject_intent(sid, "RECOVERY_CAUSE_REJECTED")
                continue
            if not intent["recovering"]:
                retirement = self._retirement(sid)
                if not self._recheck_intent(sid, intent):
                    continue
                valid_cause = bool(intent["binding"] and intent["owner"] is not None
                    and retirement and retirement[2] > intent["retire_sequence"])
                if valid_cause:
                    row, cause, sequence = retirement
                    valid_cause = (row.get("run_active") is True and row.get("run_acknowledged") is True
                        and row.get("proof_failure") == "CONTEXT_MISSING"
                        and cause.get("schema_version") == 1 and cause.get("reason") in TRANSIENT_RETIRE_REASONS
                        and all(cause.get(key) is True for key in ("lease_present", "core_lease_same",
                            "owner_epoch_same", "document_epoch_same", "core_owner_epoch_same", "core_document_epoch_same")))
                if (backend.get("phase") != "PAUSED" or backend.get("reason") != "SOURCE_NOT_READY"
                        or not (valid_cause or startup_allowed)):
                    self._reject_intent(sid, "RECOVERY_CAUSE_REJECTED" if backend.get("reason") == "SOURCE_NOT_READY"
                                        else "RECOVERY_BACKEND_STOPPED")
                    # 2026-11-15 强制接管：启动缓存恢复校验拒绝后，restore 扫
                    # 描必须能重新全量预检准入——该店自动回复偏好仍开启，恢复
                    # 失败不应挂起到下次重启。此前该店从未在本进程 enable 过
                    # （_ever_enabled 为空），重准入扫描永远跳过（L1443 注释
                    # 的 STORE_DELIVERY_UNVERIFIED 同类问题）。
                    self._ever_enabled.add(sid)
                    continue
                intent.update(recovering=True, phase="WAIT_CLEANUP",
                    reason=cause["reason"] if valid_cause else "START_CACHE_NOT_READY",
                    startup_cache_recovery=not valid_cause,
                    retire_sequence=sequence if valid_cause else intent["retire_sequence"],
                    next_retry=self.clock() + 2.0)
            proof = self._recovery_proof(sid)
            if not self._recheck_intent(sid, intent):
                continue
            if proof.startswith("RECOVERY_"):
                self._reject_intent(sid, proof)
                continue
            if proof:
                intent.update(phase=proof, reason=proof)
                continue
            if self.clock() < intent["next_retry"]:
                if intent["phase"] != "RETRY_WAIT":
                    intent.update(phase="RETRY_WAIT", reason="RETRY_WAIT")
                continue
            intent.update(phase="PREPARING", reason="RECONNECT_PREPARING", attempts=min(1000000, intent["attempts"] + 1))
            token = object()
            self._pending_tokens[sid] = token
            try:
                # 2026-11-18 P0 泛化：恢复重接入按会话平台 adapter 执行
                # （binding 可能为 None，不能作索引来源）。
                record = self.host.registry.get(sid) or {}
                prepared = self.adapters[record.get("platform")].prepare(sid)
                if not self._pending_current(sid, token, intent) or not self._recheck_intent(sid, intent):
                    continue
                if not (prepared is True or type(prepared) is dict and prepared.get("started") is True):
                    self._retry_later(sid, intent)
                    continue
                self._pending[sid] = self.clock()
            except Exception:
                if self._pending_current(sid, token, intent):
                    self._retry_later(sid, intent)

    def tick(self):
        if self._disposed or self.host._disposed:
            return self.metadata()
        health = getattr(self, '_sdk_initialization_recovery', None)
        if health is not None:
            health.tick()
        for sid, (payload, _deadline) in tuple(self._pending_receipt_resumes.items()):
            self._receipt_confirmed(sid, payload)
        self._tick_page_resumes()
        self._tick_runtime_stalls()
        self._tick_page_pool()
        self._tick_login_suspend()
        self._tick_restore()
        for sid, started in tuple(self._pending.items()):
            token = self._pending_tokens.get(sid)
            intent = self._intents.get(sid)
            try:
                if intent is not None:
                    invalid = self._intent_valid(sid, intent)
                    if invalid:
                        self._reject_intent(sid, invalid)
                        continue
                if started is None and sid in self._parked:
                    continue
                record = self.host.registry.get(sid) or {}
                adapter = self.adapters[record["platform"]]
                if self._idle_login_wait(sid, record, adapter, intent):
                    if self._pending_current(sid, token, intent):
                        self._pending[sid] = None
                    continue
                if started is None:
                    if not self._pending_current(sid, token, intent):
                        continue
                    # A redirect starts a fresh source-check window. The old
                    # identity and the time spent awaiting a QR cannot admit it.
                    started = self._pending[sid] = self.clock()
                probe = adapter.inspect(sid)
                if not self._pending_current(sid, token, intent):
                    continue
                if intent is not None:
                    invalid = self._intent_valid(sid, intent)
                    if invalid:
                        self._reject_intent(sid, invalid)
                        continue
                _probe_ok = (probe.get("ready") is True and probe.get("identity_verified") is True
                        and probe.get("can_send") is True)
                if _probe_ok:
                    reason = self._store_guard(sid)
                    if reason:
                        self._pending.pop(sid, None)
                        self._pending_tokens.pop(sid, None)
                        self._blocked[sid] = reason
                        self._cancel_intent(sid, reason)
                        continue
                    if intent is not None:
                        binding = self._binding(sid)
                        if binding is None or intent["binding"] is not None and binding != intent["binding"]:
                            # Legacy injected backends without a profile may
                            # still start; they never gain automatic recovery.
                            if intent["binding"] is not None:
                                self._reject_intent(sid, "RECOVERY_BINDING_CHANGED")
                                continue
                        if intent["recovering"]:
                            proof = self._recovery_proof(sid)
                            if not self._pending_current(sid, token, intent) or not self._recheck_intent(sid, intent):
                                continue
                            if proof.startswith("RECOVERY_"):
                                self._reject_intent(sid, proof)
                                continue
                            if proof:
                                # A ready page alone cannot complete a
                                # reconnect. The same admission deadline
                                # still applies while cleanup is pending.
                                if self.clock() - started >= self.timeout:
                                    self._expire_pending_admission(sid, token, intent)
                                else:
                                    intent.update(phase=proof, reason=proof)
                                continue
                    previous = record.get("auto_reply_enabled") is True
                    pilot = _pilot_active(self.host, sid)
                    if pilot:
                        self._pilot_only.add(sid)
                    elif sid in self._pilot_only:
                        # 试运行已停止且该店从未被用户显式接管：退役 pilot
                        # 时代遗留的接管意图，偏好保持 False，绝不让自愈扫描
                        # 把「从未启用」的店代写成 True（pilot 不落盘契约）。
                        self._pending.pop(sid, None)
                        self._pending_tokens.pop(sid, None)
                        self._pilot_only.discard(sid)
                        self._ever_enabled.discard(sid)
                        self._cancel_intent(sid, "PILOT_STOPPED")
                        continue
                    # 2026-11-18 P0 泛化：pilot 强制按 adapter 能力声明（此前
                    # 仅 douyin 强制 ai_enabled）。
                    if pilot and (not getattr(self.adapters.get(record.get("platform")),
                                              "pilot_enforced", False)
                                  or record.get("ai_enabled") is not True):
                        self._blocked[sid] = "PILOT_AI_NOT_ENABLED"
                        self._cancel_intent(sid, "PILOT_AI_NOT_ENABLED")
                        self._pending.pop(sid, None)
                        self._pending_tokens.pop(sid, None)
                        continue
                    if not pilot:
                        self.host.registry.set_reply_policy(sid, auto_reply_enabled=True, ai_enabled=True)
                    if (not self._pending_current(sid, token, intent)
                            or intent is not None and not self._recheck_intent(sid, intent)):
                        continue
                    try:
                        startup_owner = None
                        if (intent is not None and not intent["admitted"] and intent["binding"] is not None
                                and record.get("platform") == "douyin" and previous and not pilot):
                            startup_owner = self._owner_signature(sid)
                            if not self._pending_current(sid, token, intent):
                                continue
                        admitted = self.fleet.enable([sid])["stores"][sid]
                        if (not self._pending_current(sid, token, intent)
                                or intent is not None and not self._recheck_intent(sid, intent)):
                            continue
                        if admitted.get("requested") is not True:
                            if not pilot:
                                self.host.registry.set_reply_policy(sid, auto_reply_enabled=previous)
                            if not self._pending_current(sid, token, intent):
                                continue
                            self._pending.pop(sid, None)
                            if (intent is not None and admitted.get("phase") == "PAUSED"
                                    and admitted.get("stop_unverified") is not True):
                                if startup_owner is not None and admitted.get("reason") == "BACKEND_NOT_ENABLED":
                                    backend = adapter.metadata(sid)
                                    if not self._pending_current(sid, token, intent):
                                        continue
                                    if (backend.get("enabled") is False and backend.get("phase") == "PAUSED"
                                            and backend.get("reason") == "SOURCE_START_REJECTED"):
                                        # This account wanted reception before launch. Carry its
                                        # exact page until the previous start has been cleaned up.
                                        intent["owner"] = startup_owner
                                        if self._recheck_intent(sid, intent):
                                            self._retry_later(sid, intent)
                                        continue
                                if intent["recovering"] and admitted.get("reason") == "BACKEND_ENABLE_FAILED":
                                    if self._recheck_intent(sid, intent):
                                        self._retry_later(sid, intent)
                                    continue
                            self._cancel_intent(sid, "RECOVERY_RETRY_FAILED")
                            # Failed admission must not stamp a run or its baseline wait.
                            continue
                        self._ever_enabled.add(sid)
                        self._startup_reloads.pop(sid, None)
                        if intent is not None:
                            retirement = self._retirement(sid)
                            if not self._recheck_intent(sid, intent):
                                continue
                            ready = admitted.get("ready") is True
                            intent.update(admitted=True, recovering=intent["recovering"] and not ready,
                                phase="ACTIVE" if ready else "PREPARING",
                                reason="BACKEND_READY" if ready else "BACKEND_BASELINE_PENDING",
                                binding=self._binding(sid), owner=self._owner_signature(sid),
                                retire_sequence=retirement[2] if retirement else 0,
                                startup_run=self._startup_retry(sid)[0])
                            if not ready:
                                intent["ready_wait"] = self.clock() + 300.0
                        elif getattr(self.adapters.get(record.get("platform")),
                                     "legacy_titan_intents", False):
                            if sid in self._pdd_intents:
                                # Legacy Titan admission remains intent-driven:
                                # only the explicit pdd recovery intent may
                                # complete admission here.
                                self._pdd_admitted(sid)
                            # Embedded-page mode has no pdd intent: the pending
                            # entry stays and re-probes adapter.inspect(sid) on
                            # every tick (identical to douyin) until the native
                            # source reports ready/can_send, then enables above.
                    except Exception:
                        self.fleet.disable([sid])
                        if not pilot:
                            self.host.registry.set_reply_policy(sid, auto_reply_enabled=previous)
                        raise
                    finally:
                        if self._pending_tokens.get(sid) is token:
                            self._pending.pop(sid, None)
                            self._pending_tokens.pop(sid, None)
                elif adapter.metadata(sid).get("phase") in {"AUTH_EXPIRED", "AUTH_FAILED", "ERROR", "FAILED"}:
                    self._pending.pop(sid, None)
                    reason = adapter.metadata(sid).get("reason", "AUTH_OR_SOURCE_FAILED")
                    self._cancel_intent(sid, "RECOVERY_IDENTITY_REJECTED")
                    self._stop_pending(sid)
                    self._blocked.setdefault(sid, reason if isinstance(reason, str)
                        and re.fullmatch(r"[A-Z][A-Z0-9_]{0,95}", reason) else "AUTH_OR_SOURCE_FAILED")
                else:
                    cache_stalled = (_pilot_active(self.host, sid) is False
                                     and self._startup_cache_stalled(sid, record, intent))
                    if not self._pending_current(sid, token, intent):
                        continue
                    if not cache_stalled and self.clock() - started < self.timeout:
                        self._recover_startup_page(sid, record, intent, token)
                        continue
                    self._expire_pending_admission(sid, token, intent, cache_stalled=cache_stalled)
            except Exception:
                if not self._pending_current(sid, token, intent):
                    continue
                self._pending.pop(sid, None)
                self._stop_pending(sid)
                if intent is not None and intent["recovering"] and intent["desired"]:
                    self._retry_later(sid, intent)
                elif _pilot_active(self.host, sid):
                    # A pilot shop's failed probe is a definite failure the
                    # operator must see. Without a BLOCKED phase the pilot
                    # guard can never be revoked (_stop_failed_pilot gates
                    # on BLOCKED/FAILED) and the shop stays silently guarded.
                    self._blocked[sid] = "PROBE_FAILED"
                    self._cancel_intent(sid, "PROBE_FAILED")
                else:
                    # Same reasoning as the startup timeout above: a raised
                    # admission must not leave the store OFF with no way back.
                    # A permanent block also skipped the self-heal scan, which
                    # requires _ever_enabled, so only a restart could cure it.
                    self._cancel_intent(sid, "RECOVERY_RETRY_FAILED")
                    self._ever_enabled.add(sid)
                    self._restore_at[sid] = self.clock() + 30.0
        self._tick_preflights()
        self.fleet.reconcile()
        self._tick_pdd_recovery()
        self._tick_recovery()
        return self._publish()

    def _open_guarded_receipt_page(self, sid):
        """Prepare an owned background page while cold-start sending is blocked."""
        ensure_browser = getattr(self.host, "ensure_session_browser", None)
        if (not callable(ensure_browser) or sid in self._explicit_pause
                or sid in getattr(self.host, "_deleting_sessions", ())):
            return False
        now = self.clock()
        if now < self._restore_at.get(sid, 0.0):
            return False
        binding = self._binding(sid)
        if binding is None or not getattr(self.adapters[binding[1]], "supports_receipt_resume", False):
            return False

        existing = self.host.browsers.get(sid)
        page_states = getattr(self.host, "page_states", {})
        phase = page_states.get(sid, (None,))[0]
        reload_failed_chat = existing is not None and phase == "error"

        def retryable_page():
            return (sid != getattr(self.host, "current_session_id", None)
                    and not getattr(existing, "_disposed", False)
                    and getattr(self.host, "page_states", {}).get(sid, (None,))[0] == phase
                    and ((phase is None and existing.view.url().isEmpty())
                         or (reload_failed_chat
                             and getattr(existing, "current_route_kind", None) == "chat_url")))

        try:
            if existing is not None:
                if not retryable_page():
                    return False
                page, profile = existing.view.page(), existing.profile
                stopped = self.host.auto_controller.shutdown_state(sid)
                if (page is None or profile is None
                        or any(stopped.get(k) is not False for k in
                               ("enabled", "pending", "in_flight", "unverified_dispatch"))
                        or _pilot_active(self.host, sid)):
                    return False
            # A registered browser may still be blank after a load error.
            # Keep the cooldown until the durable block clears.
            self._restore_at[sid] = now + 30.0
            browser = ensure_browser(sid) if existing is None else existing
            if (not self._disposed and not self.host._disposed
                    and sid in self._targets and sid not in self._explicit_pause
                    and sid not in getattr(self.host, "_deleting_sessions", ())
                    and self._blocked.get(sid) == "STORE_DELIVERY_UNVERIFIED"
                    and self._binding(sid) == binding and self.host.browsers.get(sid) is browser
                    and (existing is None or (retryable_page() and browser.view.page() is page
                                              and browser.profile is profile))):
                if reload_failed_chat:
                    browser.reload()
                else:
                    browser.open()
        except Exception:
            pass  # A failed owned-page creation is retried with the startup cooldown.
        return True

    def _sid_for_case(self, platform, shop_id):
        """按 (platform, shop_id) 定位到 fleet 的 sid；未定位到返回 None。"""
        shop_id = str(shop_id)
        for target in tuple(self._targets):
            try:
                binding = self._binding(target)
            except Exception:
                continue
            if binding is not None and binding[1] == platform and binding[2] == shop_id:
                return target
        return None

    def _tick_restore(self):
        # Aged unverified sends must not depend on the affected store happening
        # to re-run an admission: a preflight that keeps failing upstream never
        # reaches its guard check, and the operator's enable toggle stays
        # disabled until restart. Settle on the fleet tick instead (TTL shared
        # with the boot settle; bounded here to every 5 minutes).
        core = getattr(getattr(self.host, "auto_controller", None), "core", None)
        if core is not None and hasattr(core, "settle_stale_sends"):
            now = self.clock()
            if now - getattr(self, "_settles_at", -1e9) >= 300.0:
                self._settles_at = now
                try:
                    core.settle_stale_sends()
                except Exception:
                    pass
                # 二次复核：环境恢复后对「技术故障类兜底」单例重跑引擎重新理解。
                # 重理解答案只进日志、单例仍留在人工复核面板（HumanFollowup）
                # 由人工确认补发——定时器触发没有实时页面快照，无法走 reserve_send
                # 的新鲜度/防重发守卫，自动裸发会重复打扰买家。
                try:
                    recheck = getattr(core, "recheck_retryable_fallbacks", None)
                    if callable(recheck):
                        from utils.logger_loguru import get_logger
                        for result in recheck(now=now):
                            if result.get("reunderstood"):
                                get_logger(__name__).info(
                                    "recheck_fallback reunderstood case_key={} platform={} shop_id={} text={}",
                                    result["case_key"], result["platform"], result["shop_id"],
                                    (result.get("text") or "")[:120])
                            else:
                                get_logger(__name__).info(
                                    "recheck_fallback failed case_key={} platform={} shop_id={} reason={}",
                                    result["case_key"], result["platform"], result["shop_id"], result.get("reason"))
                except Exception:
                    pass
                # 自动补发：对 recheck_ready 单例，先定位 RUNNING 店，再交控制器
                # recheck_reply 做「新鲜快照核验仍待回复 → transport.send → 回调
                # mark_recheck_sent」。核验不过则安全跳过、留人工面板兜底。
                try:
                    cases = getattr(core, "recheck_ready_cases", lambda: [])()
                    controller = self.host.auto_controller
                    if cases and hasattr(controller, "recheck_reply"):
                        from utils.logger_loguru import get_logger
                        for case in cases:
                            sid = self._sid_for_case(case.get("platform"), case.get("shop_id"))
                            if sid is None:
                                continue
                            entry = self.fleet._entries.get(sid)
                            if entry is None or getattr(entry, "ready", False) is not True:
                                continue
                            text = (case.get("recheck_text") or "").strip()
                            if text:
                                try:
                                    controller.recheck_reply(sid, case, text)
                                    get_logger(__name__).info(
                                        "recheck_auto_send queued case_key={} platform={} shop_id={}",
                                        case["case_key"], case.get("platform"), case.get("shop_id"))
                                except Exception:
                                    pass
                except Exception:
                    pass
        # 2026-11-14 漏回复死锁修复：一次停不干净的停用把 core entry 封在
        # STOP_UNVERIFIED，此后每轮自愈重新准入都在 core enable 的锁定检查
        # 弹回——店铺对买家消息永久沉默，直到重启进程（「only a restart
        # could cure it」的第三例）。pdd 迟到回执的解锁方式是在一切已停后
        # 补一次 disable（此时必然干净确认）把 entry 解锁为 PAUSED；这里对
        # 同一锁定态复用同一模式：durable 守卫已按 TTL 清空（_store_guard
        # 读时 inline settle——TTL 后新回复不会与早已平台可见的旧发送重复）
        # 且非操作员显式暂停时，补一次确认停。随后的正常自愈准入走全新
        # preflight 与发送前 replyable 重核，防重复回复保证不受影响。
        for sid in tuple(self._targets):
            if sid in self._explicit_pause or sid in self._pending or sid in self._preflights:
                continue
            if self._blocked.get(sid) == "STOP_UNVERIFIED":
                continue  # 已有 _settle_pending_stop 专用路径，避免双路径竞争
            entry = self.fleet._entries.get(sid)
            if entry is not None and entry.phase == "STOP_UNVERIFIED" and self._store_guard(sid) == "":
                try:
                    self.fleet.disable([sid])
                except Exception:
                    continue
        # Self-heal transient page/source faults that paused a still-wanted
        # store. pause() discards _targets, so a store that the user explicitly
        # stopped stays out; a transient source fault leaves it admitted. Once
        # the native source is ready again (inspect passes) while the fleet no
        # longer requests it, re-enter the normal pending admission exactly
        # like start(): the probe-driven enable path re-arms the runtime and
        # restores the saved reply policy. A cooldown prevents thrash loops.
        receipt_page_attempted = False
        for sid in tuple(self._targets):
            block = self._blocked.get(sid)
            reprepare = block in _TRANSIENT_ADMISSION_REASONS
            if block == "STOP_UNVERIFIED":
                # A blocked store is skipped below, so an unconfirmed stop kept
                # the shop off until someone restarted the application. Give it a
                # chance to settle first; it stays blocked while the backend still
                # reports an unsettled stop or an unsettled dispatch.
                self._settle_pending_stop(sid)
            elif self._blocked.get(sid) in _TRANSIENT_ADMISSION_REASONS:
                record = self.host.registry.get(sid) or {}
                if (sid in self._explicit_pause or record.get("auto_reply_enabled") is not True
                        or sid in getattr(self.host, "_deleting_sessions", ())
                        or self.clock() < self._restore_at.get(sid, 0.0)):
                    continue
                self._blocked.pop(sid, None)
                self._ever_enabled.add(sid)
            elif block == "STORE_DELIVERY_UNVERIFIED":
                # The durable guard row only settles while an admission re-runs
                # the guard check — and a blocked store never gets one, so an
                # expired TTL kept the shop off until the next restart. Re-run
                # the guard here: the core settles a stale guard inline, and
                # the block lifts so the normal re-admission below proceeds.
                guard = self._store_guard(sid)
                if guard == "":
                    self._blocked.pop(sid, None)
                    self._restore_at.pop(sid, None)
                    # 启动准入被守卫挡下的店从未走过启用路径，_ever_enabled
                    # 为空：解除后 L1371 的成员检查会让重准入扫描永远跳过
                    # （L1316 同类问题的又一实例——"only a restart could
                    # cure it"）。该店仍在 _targets（准入意图存在），守卫
                    # 既已清空，补记以恢复自愈资格。
                    self._ever_enabled.add(sid)
                elif guard == "STORE_DELIVERY_UNVERIFIED" and not receipt_page_attempted:
                    receipt_page_attempted = self._open_guarded_receipt_page(sid)
            # A finished recovery keeps its intent row (desired=False) for
            # metadata only. Blocking on membership let a cancelled
            # PAGE_RELOADING intent lock a douyin store out of this scan for
            # the rest of the process; only a live desired=True recovery or an
            # in-flight page-resume permit may still veto the re-admission.
            if (sid in self._page_resumes or sid in self._pending_tokens or sid in self._pending
                    or sid in self._blocked or sid in self._preflights
                    or sid in getattr(self.host, "_deleting_sessions", ())
                    or self._intents.get(sid, {}).get("desired") is True
                    or self._pdd_intents.get(sid, {}).get("desired") is True
                    or sid in self._explicit_pause or sid not in self._ever_enabled
                    or sid in self._pilot_only
                    or sid in self._parked or sid in self._stopping
                    or os.environ.get("VUTIDE_DOUYIN_PILOT_ONLY") == "1"):
                continue
            if self.clock() < self._restore_at.get(sid, 0.0):
                continue
            self._restore_launch_policy((sid,))
            try:
                state = self.fleet.metadata([sid])["stores"][sid]
                if (state.get("requested") is True or state.get("enabled") is True
                        or state.get("stop_unverified") is True or state.get("phase") == "STOP_UNVERIFIED"):
                    continue
                record = self.host.registry.get(sid) or {}
                adapter = self.adapters.get(record.get("platform"))
                if adapter is None:
                    continue
                _adapter, _identity, reason = self.fleet._inspect(sid)
                if reason == "LIVE_IDENTITY_UNVERIFIED":
                    if getattr(self.host, "account_states", {}).get(sid) == "mismatch":
                        self._restore_at[sid] = self.clock() + 120.0
                    continue
                # A late ready page resumes login waiting. Only a proven failed
                # background document can take the page-reload path.
                continue_login = (reason == "LOGIN_REQUIRED" and record.get("platform") == "douyin"
                                  and self._startup_login_continuation_due(sid, record, adapter))
                continue_workbench = (record.get("platform") == "douyin"
                                      and reason in {"PAGE_LOAD_FAILED", "LOGIN_REQUIRED", "INITIALIZING"}
                                      and self._startup_workbench_continuation_due(sid))
                if reason and (record.get("auto_reply_enabled") is not True
                               or (reason not in _TRANSIENT_ADMISSION_REASONS
                                   and not (continue_login or continue_workbench))):
                    continue
            except Exception:
                continue
            if (sid in self._explicit_pause or sid not in self._ever_enabled or sid in self._blocked
                    or sid in self._pending_tokens or sid in self._page_resumes or sid in self._preflights
                    or self._intents.get(sid, {}).get("desired") is True
                    or self._pdd_intents.get(sid, {}).get("desired") is True
                    or sid in getattr(self.host, "_deleting_sessions", ())):
                continue
            intent = None
            if getattr(adapter, "uses_intent", False):
                binding = self._binding(sid)
                if self._desired_conflict(sid, binding):
                    continue
                intent = self._new_intent(sid, binding)
                if continue_workbench:
                    intent["workbench_continuation"] = True
            self._restore_at[sid] = self.clock() + 30.0
            self._prepare_admission(sid, adapter, intent,
                                    already_prepared=continue_login or continue_workbench or not (reprepare or reason),
                                    retry=True)

    def _rebuild_orphan_preflights(self):
        """自愈：预检状态停在 CHECKING 但任务已不存在时重建任务。

        实测（小红书托管通道）会出现 `_preflights` 被 pop、而
        `_preflight_states[sid]["phase"]` 仍为 CHECKING 的状态：此时
        `_tick_preflights` 没有任务可跑，publish 永远停在 CHECKING，
        再没有任何路径去收尾（日志表现为 preflight 一直是 CHECKING，
        但源侧 runjs 已连续返回 READY）。这里按「仍启用自动回复的会话」
        补建任务，每店最多 3 次，避免变成重试风暴。
        """
        try:
            for sid, state in list(self._preflight_states.items()):
                if sid in self._preflights:
                    continue
                if not isinstance(state, dict) or state.get("phase") != "CHECKING":
                    continue
                record = self.host.registry.get(sid) or {}
                skip = None
                if record.get("auto_reply_enabled") is not True:
                    skip = "not_enabled"
                elif sid in getattr(self.host, "_deleting_sessions", ()):
                    skip = "deleting"
                elif sid in self._blocked:
                    skip = "blocked"
                elif sid in self._explicit_pause:
                    skip = "paused"
                elif self._preflight_rebuilds.get(sid, 0) >= 3:
                    skip = "attempts_exhausted"
                if skip is not None:
                    # 只在该会话第一次被跳过时记一条，避免刷屏；这条日志是
                    # 判断「预检为何永远停在 CHECKING」的唯一直接线索。
                    key = (sid, skip)
                    if key not in getattr(self, "_preflight_skip_logged", set()):
                        self._preflight_skip_logged = getattr(self, "_preflight_skip_logged", set()) | {key}
                        try:
                            from utils.logger_loguru import get_logger
                            get_logger(__name__).info(
                                "[fleet] preflight_rebuild_skip sid={} reason={} attempts={}",
                                sid[:12], skip, self._preflight_rebuilds.get(sid, 0))
                        except Exception:
                            pass
                    continue
                self._preflight_rebuilds[sid] = self._preflight_rebuilds.get(sid, 0) + 1
                self._preflights[sid] = {"started": self.clock(), "prepared": False}
        except Exception:
            pass

    def _tick_preflights(self):
        # This path deliberately contains no preference write, enable or sender
        # call. A failed/expired monitor stays read-only until pause/dispose.
        self._rebuild_orphan_preflights()
        for sid, task in tuple(self._preflights.items()):
            if self._preflights.get(sid) is not task:
                continue
            try:
                if self.clock() - task["started"] >= 300.0:
                    previous = self._preflight_states.get(sid, {}).get("phase")
                    self._finish_preflight(sid, "FAILED", "PREFLIGHT_EXPIRED" if previous == "CHECKED"
                                           else "LOGIN_OR_SOURCE_NOT_READY")
                    continue
                record = self.host.registry.get(sid) or {}
                if sid in getattr(self.host, "_deleting_sessions", ()):
                    self._finish_preflight(sid, "FAILED", "SHOP_REMOVAL_PENDING")
                    continue
                adapter = self.adapters.get(record.get("platform"))
                if adapter is None:
                    self._finish_preflight(sid, "FAILED", "PLATFORM_UNSUPPORTED")
                    continue
                if not task["prepared"]:
                    prepared = adapter.prepare(sid)
                    try:
                        from core.reception_pdd_legacy import _trace as _pt
                        _pt("preflight_prepare", sid=sid, platform=record.get("platform"),
                            prepared=prepared if not isinstance(prepared, dict) else prepared.get("reason"))
                    except Exception:
                        pass
                    if self._preflights.get(sid) is not task:
                        continue
                    if not (prepared is True or isinstance(prepared, dict) and prepared.get("started") is True):
                        self._finish_preflight(sid, "FAILED", self._preflight_reason(prepared, "PREFLIGHT_REJECTED"))
                        continue
                    task["prepared"] = True
                    self._preflight_prepared.add(sid)
                _adapter, _identity, reason = self.fleet._inspect(sid)
                try:
                    from core.reception_pdd_legacy import _trace as _pt
                    _pt("preflight_inspect", sid=sid, platform=record.get("platform"), reason=reason)
                except Exception:
                    pass
                if self._preflights.get(sid) is not task:
                    continue
                # 2026-11-14 P2 失败分类：LIVE_IDENTITY_UNVERIFIED 只有一个
                # 表述，操作者无法区分「需要重新扫码」与「登错店（串号，零
                # 容忍）」。按 account_states 与登录路由细分后快速失败。
                if reason == "LIVE_IDENTITY_UNVERIFIED":
                    account = getattr(self.host, "account_states", {}).get(sid)
                    try:
                        browser = self.host.browsers.get(sid)
                    except Exception:
                        browser = None
                    route = getattr(browser, "current_route_kind", "")
                    if account == "mismatch":
                        reason = "ACCOUNT_MISMATCH"
                    elif route == "login" or account == "unverified":
                        reason = "LOGIN_REQUIRED"
                state = adapter.metadata(sid)
                if self._preflights.get(sid) is not task:
                    continue
                if state.get("unverified_dispatch") is True or state.get("stop_unverified") is True:
                    self._finish_preflight(sid, "FAILED", "STOP_UNVERIFIED")
                elif state.get("phase") in {"AUTH_EXPIRED", "AUTH_FAILED", "ERROR", "FAILED", "DISPOSED"}:
                    self._finish_preflight(sid, "FAILED", self._preflight_reason(state, "AUTH_OR_SOURCE_FAILED"))
                elif not reason:
                    guard = self._store_guard(sid)
                    # 是否「刚刚从未收尾变成通过」：只有这一刻才需要主动接管。
                    # start() 内部会调用 tick()，而 tick() 又会回到这里；
                    # 若无条件 start()，托管平台会 start→tick→_tick_preflights
                    # →start 无限递归（实测 RecursionError，预检随即变
                    # FAILED/PREFLIGHT_FAILED）。
                    was_checked = (self._preflight_states.get(sid) or {}).get("phase") == "CHECKED"
                    self._finish_preflight(sid, "FAILED" if guard else "CHECKED",
                                           guard or "ACCOUNT_AND_SOURCE_READY")
                    # 托管平台（小红书）没有 uses_intent 自愈入口，预检通过后
                    # 必须主动接管一次，否则 phase 停在 OFF/NOT_ENABLED。
                    if (not guard and not was_checked
                            and getattr(self.adapters.get(record.get("platform")),
                                        "requires_preflight_first", False)):
                        # 走 start()：它会把 sid 放进 _pending，enable 真正由
                        # _tick_pending（probe ready+identity+can_send 后）落地。
                        # 必须先摘掉预检任务：start() 开头有
                        # `if sid in self._preflights: continue`，任务留着会让
                        # 接管被静默跳过（实测 desired 恒 False、phase 恒 OFF）。
                        # was_checked 守卫再保证只触发一次，避免
                        # start→tick→_tick_preflights→start 的无限递归。
                        self._preflights.pop(sid, None)
                        self.start((sid,))
                elif reason in {"PLATFORM_UNSUPPORTED", "SESSION_UNVERIFIED", "AUTOMATIC_SEND_UNSUPPORTED",
                                "ACCOUNT_MISMATCH", "LOGIN_REQUIRED"}:
                    # ACCOUNT_MISMATCH 的自动重试冻结在 _tick_restore（避免
                    # _blocked 覆盖遮蔽后续运行态）；这里快速失败只做可见性。
                    self._finish_preflight(sid, "FAILED", reason)
                else:
                    self._preflight_states[sid] = {"phase": "CHECKING", "reason": "LOGIN_AND_SOURCE_CHECK", "ready": False}
            except Exception as error:
                # 这里原先只写 FAILED/PREFLIGHT_FAILED，异常本身被吞掉，导致
                # 「CHECKED 之后立刻 FAILED」无法定位（实测小红书命中）。
                try:
                    from core.reception_pdd_legacy import _trace as _pt
                    _pt("preflight_exc", sid=sid, err=type(error).__name__,
                        detail=str(error)[:120])
                except Exception:
                    pass
                if self._preflights.get(sid) is task:
                    self._finish_preflight(sid, "FAILED", "PREFLIGHT_FAILED")

    @staticmethod
    def _preflight_reason(value, fallback):
        reason = value.get("reason") if isinstance(value, dict) else None
        return reason if type(reason) is str and reason in _PREFLIGHT_CODES else fallback

    def _finish_preflight(self, sid, phase, reason):
        # 幂等：CHECKED 是稳态，收尾后任务仍会留在 _preflights 以便监测漂移，
        # 但每 tick 都重复收尾会重跑 inspect（实测 trace 单秒数十条、inspect
        # 约 10 次/秒）。状态与原因都没变时直接返回。
        current = self._preflight_states.get(sid) or {}
        if (phase == "CHECKED" and current.get("phase") == "CHECKED"
                and current.get("reason") == reason):
            return
        # 预检收尾是本轮排查的关键节点：此前 publish 恒停在 CHECKING 且没有任何
        # CHECKED/FAILED 记录，无法判断究竟有没有走到这里、以及被谁拦下。
        try:
            from core.reception_pdd_legacy import _trace as _pt
            _pt("finish_preflight", sid=sid, phase=phase, reason=reason)
        except Exception:
            pass
        if phase != "CHECKED":
            self._preflights.pop(sid, None)
        else:
            self._preflight_checked_at[sid] = self.clock()
        self._preflight_states[sid] = {"phase": phase, "reason": reason, "ready": phase == "CHECKED"}

    def _occupied_sessions(self):
        active = {sid for sid, state in self.fleet.metadata()["stores"].items()
                  if state.get("requested") is True or state.get("stop_unverified") is True}
        return active | set(self._pending) | set(self._preflights) | self._preflight_prepared | {
            sid for sid, intent in self._intents.items() if intent["desired"] is True}

    def store_metadata(self, sid):
        state = dict(self.fleet.metadata([sid])["stores"][sid])
        if sid in self._pending:
            waiting_for_login = self._pending[sid] is None
            state.update(requested=True, enabled=False, ready=False,
                         phase="BLOCKED" if waiting_for_login else "PREPARING",
                         reason="LOGIN_REQUIRED" if waiting_for_login else "LOGIN_AND_SOURCE_CHECK")
        elif sid in self._blocked:
            uncertain = self._blocked[sid] == "STOP_UNVERIFIED"
            state.update(requested=False, enabled=False, ready=False,
                         phase="STOP_UNVERIFIED" if uncertain else "BLOCKED",
                         reason=self._blocked[sid], stop_unverified=uncertain)
        record = self.host.registry.get(sid) or {}
        state["platform"] = record.get("platform", "")
        if state.get("requested") is not True and state.get("enabled") is not True:
            preflight = self._preflight_states.get(sid)
            if preflight is not None:
                state.update(preflight_phase=preflight["phase"], preflight_reason=preflight["reason"],
                             preflight_ready=preflight["ready"])
                if preflight["phase"] == "CHECKED" and sid in self._preflight_checked_at:
                    state["preflight_checked_seconds"] = int(max(0, self.clock() - self._preflight_checked_at[sid]))
        intent = self._pdd_intents.get(sid) or self._intents.get(sid)
        recovering = bool(intent and intent["desired"] and intent["recovering"])
        state.update(desired=self.desired(sid), reconnecting=recovering,
            recovery_phase=intent["phase"] if intent else "OFF",
            recovery_reason=intent["reason"] if intent else "OFF",
            retry_count=intent["attempts"] if intent else 0,
            retry_in_seconds=min(30, max(0, math.ceil(intent["next_retry"] - self.clock()))) if recovering else 0)
        if recovering and state.get("stop_unverified") is not True:
            state.update(enabled=False, ready=False, phase="RECONNECTING", reason=intent["reason"])
        if sid in self._page_resumes and state.get("stop_unverified") is not True:
            state.update(enabled=False, ready=False, desired=True, reconnecting=True,
                         phase="RECONNECTING", reason="LOGIN_AND_SOURCE_CHECK",
                         recovery_phase="PREPARING", recovery_reason="LOGIN_AND_SOURCE_CHECK")
        return state

    def _store_guard(self, sid):
        core = getattr(getattr(self.host, "auto_controller", None), "core", None)
        return store_enable_guard_reason(self.host, core, sid)

    def metadata(self):
        stores = {sid: self.store_metadata(sid) for sid in sorted(self._targets)}
        ready = sum(s.get("enabled") is True and s.get("ready") is True for s in stores.values())
        total = len(stores)
        checking = sum(s.get("preflight_phase") == "CHECKING" for s in stores.values())
        checked = sum(s.get("preflight_phase") == "CHECKED" for s in stores.values())
        preflight_count = sum("preflight_phase" in s for s in stores.values())
        reconnecting = sum(s.get("reconnecting") is True for s in stores.values())
        preparing = sum(started is not None for started in self._pending.values())
        # "消息源就绪" counts stores whose embedded source is attached and
        # active (ready + ACTIVE), independent of the preflight-check counters
        # that only move for stores entering through the preflight path.
        source_ready = 0
        source = getattr(self.host, "store_source", None)
        query = getattr(source, "metadata", None)
        source_states = getattr(source, "states", None)
        for sid in stores:
            try:
                row = query(sid) if callable(query) else source_states.get(sid, {}) if type(source_states) is dict else {}
                source_ready += int(type(row) is dict and row.get("ready") is True
                                    and row.get("phase") in {"ACTIVE", "READY"}
                                    and row.get("receive_result_unverified", False) is False)
            except Exception:
                pass  # An unavailable source is not counted as ready.
        phase = ("DISPOSED" if self._disposed else "RUNNING" if total and ready == total else
                 "PARTIAL" if ready else "RECONNECTING" if reconnecting else "PREPARING" if preparing else
                 "CHECKING" if checking else "CHECKED" if preflight_count and checked == preflight_count else
                 "BLOCKED" if any(s["phase"] in {"BLOCKED", "STOP_UNVERIFIED"} or s.get("preflight_phase") == "FAILED"
                                  for s in stores.values()) else "OFF")
        return {"phase": phase, "total": total, "ready": ready,
                "preparing": preparing, "all_ready": bool(total and ready == total), "stores": stores,
                "checking": checking, "checked": checked, "preflight_count": preflight_count,
                "reconnecting": reconnecting, "source_ready": source_ready}

    def _publish(self):
        state = self.metadata()
        if state != self._last:
            # 2026-11-18 fleet 观测补齐：状态变化时落日志（此前 fleet 完全
            # 无日志，被拒原因只能靠 UI tooltip 逐字排查）。
            try:
                from utils.logger_loguru import get_logger
                log = get_logger(__name__)
                previous = (self._last or {}).get("stores", {})
                for sid, now in (state.get("stores") or {}).items():
                    before = previous.get(sid) or {}
                    keys = ("phase", "reason", "preflight_phase", "preflight_reason",
                            "recovery_phase", "recovery_reason", "enabled", "ready",
                            "reconnecting", "stop_unverified", "dispatch_pending")
                    diff = {k: (before.get(k), now.get(k)) for k in keys
                            if before.get(k) != now.get(k)}
                    if diff:
                        log.info("[fleet] store={} platform={} {}",
                                 sid[:12], now.get("platform"), json.dumps(diff, ensure_ascii=False, default=str))
            except Exception:
                pass
            self._last = state
            self.changed.emit(state)
        return state

    def set_ai_enabled(self, sid, enabled):
        cancel = getattr(self.host, "_cancel_pilot_once", None)
        if callable(cancel):
            cancel()
        self.pause([sid])
        self.host.registry.set_reply_policy(sid, ai_enabled=bool(enabled))

    def forget_session(self, sid):
        """Forget only a removed, fully paused shop's presentation state."""
        if self.host.registry.get(sid) is not None:
            return False
        state = self.store_metadata(sid)
        if (state.get("requested") is True or state.get("enabled") is True
                or state.get("stop_unverified") is True or state.get("phase") == "STOP_UNVERIFIED"):
            return False
        self._cancel_intent(sid, "OFF", phase="OFF")
        self._intents.pop(sid, None)
        self._pdd_intents.pop(sid, None)
        self._launch_waiting.pop(sid, None)
        self._pending.pop(sid, None)
        self._preflights.pop(sid, None)
        self._preflight_states.pop(sid, None)
        self._preflight_prepared.discard(sid)
        self._targets.discard(sid)
        self._preflight_only.discard(sid)
        self._blocked.pop(sid, None)
        self._explicit_pause.discard(sid)
        self._individually_enabled.discard(sid)
        self._ever_enabled.discard(sid)
        self._receipt_resume_permits.pop(sid, None)
        self._pending_receipt_resumes.pop(sid, None)
        self._restore_at.pop(sid, None)
        self._page_resumes.pop(sid, None)
        self._publish()
        return True

    def dispose(self):
        self.timer.stop()
        self._disposed = True
        self.pause(explicit=False)
        self._restore_at.clear()
        self._receipt_resume_permits.clear()
        self._pending_receipt_resumes.clear()
        self._page_resumes.clear()
        self._explicit_pause.clear()
        self._ever_enabled.clear()
        self._parked.clear()
        self._stopping.clear()
        self.fleet.dispose()
        return self.pdd.dispose() is True


def create_reception_fleet(host):
    return ReceptionFleetCoordinator(host)
