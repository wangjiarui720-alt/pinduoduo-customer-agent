"""Explicit optional CDP bundle. The normal product factory remains unchanged."""
from types import SimpleNamespace


def create_cdp_store_reception_bundle(host, config, *, preload_transport=True):
    from core.reception_store_dispatch import StoreDispatchScheduler, dispatch_event_age_seconds
    from ui.reception_store_cdp_transport import OwnedStoreCdpTransportManager
    from ui.reception_store_focus import OwnedStoreFocusAdapter
    from ui.reception_store_production import StoreProductionNativeAutoReplyController
    from ui.reception_store_runtime import StoreReceptionRuntime

    source = controller = focus = runtime = None
    try:
        source = OwnedStoreCdpTransportManager(host, config, autostart=False,
                                              preload_transport=preload_transport)
        scheduler = StoreDispatchScheduler(max_event_age=dispatch_event_age_seconds(), max_records=65536)
        controller = StoreProductionNativeAutoReplyController(host, scheduler=scheduler,
                                                             scope_provider=source.current_scope)
        source.bind_controller(controller)
        focus = OwnedStoreFocusAdapter(host, controller=controller, scope_provider=source.current_scope)
        runtime = StoreReceptionRuntime(host, scheduler=scheduler, controller=controller,
                                        source=source, focus_adapter=focus)
        return SimpleNamespace(controller=controller, source=source, focus=focus, runtime=runtime)
    except Exception:
        for component in (runtime, focus, source, controller):
            if component is not None:
                try:
                    component.dispose()
                except Exception:
                    pass
        raise
