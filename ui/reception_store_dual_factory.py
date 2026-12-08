"""One owned CDP source for text and binary, with the original reply chain."""
from types import SimpleNamespace


def create_dual_store_reception_bundle(host, config, *, node_executable, preload_transport=False):
    from core.reception_debugging import OwnedDebuggingConfig
    if type(config) is not OwnedDebuggingConfig:
        raise ValueError("owned_cdp_configuration_required")
    if getattr(host, "browsers", None) != {} or getattr(host, "browser_factory", None) is not None:
        raise ValueError("owned_cdp_unused_browser_factory_required")
    if type(preload_transport) is not bool:
        raise ValueError("owned_cdp_preload_flag_must_be_bool")
    from core.reception_store_dispatch import StoreDispatchScheduler, dispatch_event_age_seconds
    from ui.reception_binary_decoder import OwnedBinaryCandidateDecoder
    from ui.reception_store_dual_transport import OwnedStoreDualTransportManager
    from ui.reception_store_focus import OwnedStoreFocusAdapter
    from ui.reception_store_production import StoreProductionNativeAutoReplyController
    from ui.reception_store_runtime import StoreReceptionRuntime
    from ui.reception_store_source import (OwnedNativeStoreSource, PRODUCTION_REQUEST_TIMEOUT,
                                           PRODUCTION_INGRESS_LEASE_MS)
    from ui.reception_store_composite_source import CompositeStoreReceptionSource
    from ui.reception_fleet import create_reception_fleet
    from ui.reception_pending import PendingReplyScanner

    decoder = source = native = composite = controller = focus = runtime = None
    try:
        decoder = OwnedBinaryCandidateDecoder(host, node_executable)
        source = OwnedStoreDualTransportManager(host, config, decoder=decoder, autostart=False,
            preload_transport=preload_transport)
        # Both platforms ride the embedded-page native reader: Pinduoduo reads
        # its Vue store and Douyin subscribes to the page's own _message$
        # Subject (CDP Network cannot read Feige WS frames). The composite
        # facade routes per-session by platform; the dual transport is kept
        # constructed but is no longer selected for either platform.
        # 2026-11-18 快语/微信小店接入：内嵌页契约平台同批纳入 native 源
        # 平台白名单（此前仅 pinduoduo/douyin，导致 composite 已路由到
        # native 但 OwnedNativeStoreSource._owned 因 platform 不在
        # self._platforms 返回 None，preflight 永不执行、ctx.ready 恒
        # False、预检 ready=False 永卡 LOGIN_AND_SOURCE_CHECK）。
        # Same budget as the single-source factory: keep a page request well
        # clear of the host's measured stalls so a slow cleanup never becomes a
        # receive-unverified mark that only a restart can clear.
        native = OwnedNativeStoreSource(host, autostart=False,
                                        platforms=("pinduoduo", "douyin", "kuaishou", "weixin_store",
                                                   "xiaohongshu"),
                                        timeout=PRODUCTION_REQUEST_TIMEOUT,
                                        lease_ms=PRODUCTION_INGRESS_LEASE_MS)
        composite = CompositeStoreReceptionSource(host, dual=source, native=native)
        # 强制回复闭环（2026-11-26）：调度器注入持久回复义务账本。
        try:
            from core.reception_reply_obligation import shared_obligation_ledger
            obligation_ledger = shared_obligation_ledger()
        except Exception:
            obligation_ledger = None
        scheduler = StoreDispatchScheduler(max_event_age=dispatch_event_age_seconds(), max_records=65536,
            obligation_ledger=obligation_ledger)
        controller = StoreProductionNativeAutoReplyController(host, scheduler=scheduler,
            scope_provider=composite.current_scope, recover_douyin_attempts=True)
        composite.bind_controller(controller)
        focus = OwnedStoreFocusAdapter(host, controller=controller, scope_provider=composite.current_scope)
        runtime = StoreReceptionRuntime(host, scheduler=scheduler, controller=controller,
            source=composite, focus_adapter=focus)
        # 人工回复采集桥（2026-11-14）：与 core controller 的 chat_record
        # 桥同一全局装配（幂等表共享判别占位）；装配失败则采集为空操作。
        try:
            from core.reception_chat_record_bridge import default_bridge
            scanner_bridge = default_bridge()
        except Exception:
            scanner_bridge = None
        # Nine-store restores produced valid Feige page reads after 21–28s.
        # This budget is only for reading the pending list.
        runtime.pending_scanner = PendingReplyScanner(runtime, read_timeout=30.0, chat_bridge=scanner_bridge)
        return SimpleNamespace(controller=controller, source=composite, focus=focus, runtime=runtime,
                               decoder=decoder, fleet_factory=create_reception_fleet)
    except Exception:
        for component in (runtime, focus, composite, native, source, controller, decoder):
            if component is not None:
                try:
                    component.dispose()
                except Exception:
                    pass
        raise
