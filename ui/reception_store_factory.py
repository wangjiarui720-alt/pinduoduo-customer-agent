"""Build one default-off SDK delivery pipeline for the real workbench."""
from types import SimpleNamespace


def create_store_reception_bundle(host):
    from core.reception_store_dispatch import StoreDispatchScheduler, dispatch_event_age_seconds
    from ui.reception_store_focus import OwnedStoreFocusAdapter
    from ui.reception_store_production import StoreProductionNativeAutoReplyController
    from ui.reception_store_runtime import StoreReceptionRuntime
    from ui.reception_store_source import OwnedNativeStoreSource, PRODUCTION_REQUEST_TIMEOUT

    source = focus = controller = runtime = None
    try:
        # See OwnedNativeStoreSource: a loaded host stalls the page for 14s+, and
        # an expired stop request marks the shop receive-unverified, which only a
        # restart clears. Keep the request budget well clear of that stall.
        source = OwnedNativeStoreSource(host, autostart=False, platforms=("douyin", "pinduoduo"),
                                        timeout=PRODUCTION_REQUEST_TIMEOUT)
        scheduler = StoreDispatchScheduler(max_event_age=dispatch_event_age_seconds(), max_records=65536)
        controller = StoreProductionNativeAutoReplyController(
            host, scheduler=scheduler, scope_provider=source.current_scope)
        source.bind_controller(controller)
        focus = OwnedStoreFocusAdapter(host, controller=controller,
                                       scope_provider=source.current_scope)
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
