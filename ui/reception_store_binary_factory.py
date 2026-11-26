"""Build the explicit default-off binary source with the original reply chain."""
from types import SimpleNamespace


def create_binary_store_reception_bundle(host, config, *, node_executable, preload_transport=False):
    from core.reception_debugging import OwnedDebuggingConfig
    if type(config) is not OwnedDebuggingConfig:
        raise ValueError("owned_cdp_configuration_required")
    if getattr(host, "browsers", None) != {} or getattr(host, "browser_factory", None) is not None:
        raise ValueError("owned_cdp_unused_browser_factory_required")
    if type(preload_transport) is not bool:
        raise ValueError("owned_cdp_preload_flag_must_be_bool")
    from core.reception_store_dispatch import StoreDispatchScheduler, dispatch_event_age_seconds
    from ui.reception_binary_decoder import OwnedBinaryCandidateDecoder
    from ui.reception_store_binary_transport import OwnedStoreBinaryTransportManager
    from ui.reception_store_focus import OwnedStoreFocusAdapter
    from ui.reception_store_production import StoreProductionNativeAutoReplyController
    from ui.reception_store_runtime import StoreReceptionRuntime
    from ui.reception_fleet import create_reception_fleet

    decoder = source = controller = focus = runtime = None
    try:
        decoder = OwnedBinaryCandidateDecoder(host, node_executable)
        source = OwnedStoreBinaryTransportManager(host, config, decoder=decoder, autostart=False,
            preload_transport=preload_transport)
        # 强制回复闭环（2026-11-26）：调度器注入持久回复义务账本。
        try:
            from core.reception_reply_obligation import shared_obligation_ledger
            obligation_ledger = shared_obligation_ledger()
        except Exception:
            obligation_ledger = None
        scheduler = StoreDispatchScheduler(max_event_age=dispatch_event_age_seconds(), max_records=65536,
            obligation_ledger=obligation_ledger)
        controller = StoreProductionNativeAutoReplyController(host, scheduler=scheduler,
            scope_provider=source.current_scope)
        source.bind_controller(controller)
        focus = OwnedStoreFocusAdapter(host, controller=controller, scope_provider=source.current_scope)
        runtime = StoreReceptionRuntime(host, scheduler=scheduler, controller=controller,
            source=source, focus_adapter=focus)
        return SimpleNamespace(controller=controller, source=source, focus=focus, runtime=runtime,
                               decoder=decoder, fleet_factory=create_reception_fleet)
    except Exception:
        for component in (runtime, focus, source, controller, decoder):
            if component is not None:
                try:
                    component.dispose()
                except Exception:
                    pass
        raise
