"""Explicit post-login binary transport; reuse held-page transport lifecycle."""
from core.reception_cdp_ingress import CdpTransportEnvelope
from ui.reception_cdp_bootstrap import PreloadedOwnedPageCdpObserver
from ui.reception_store_binary_source import OwnedStoreBinarySource
from ui.reception_store_cdp_transport import OwnedStoreCdpTransportManager


class OwnedStoreBinaryTransportManager(OwnedStoreCdpTransportManager, OwnedStoreBinarySource):
    def __init__(self, host, config, *, decoder, observer_factory=None, preload_transport=False, **options):
        self._binary_decoder = decoder
        self._decoder_close_notified = False
        observer_type = observer_factory or PreloadedOwnedPageCdpObserver

        def retained_observer(*args, **kwargs):
            # This fixed optional manager is the sole opt-in point. No external
            # observer option can disable private retention for this source.
            kwargs["retain_binary_payload"] = True
            return observer_type(*args, **kwargs)

        super().__init__(host, config, decoder=decoder, owns_decoder=True,
            observer_factory=retained_observer, preload_transport=preload_transport, **options)
        decoder.finished.connect(self._cleanup_tick)

    def _register(self, sid, browser):
        super()._register(sid, browser)
        item = self._transports[sid]
        item.observer.private_binary_frame.connect(
            lambda frame, scope: self._binary_frame(sid, item, frame, scope))

    def accept_binary_frame(self, *args, **kwargs):
        # External callers cannot provide a parent-page transport proof.
        return False

    def _binary_frame(self, sid, item, frame, scope):
        self._sync_transport(sid, item)
        proof = self._proof(sid, item)
        if (proof and type(frame) is CdpTransportEnvelope and scope == proof[0]
                and self._same_lease(frame.lease, proof[1])):
            return super().accept_binary_frame(frame, scope)
        return False

    def metadata(self, sid):
        result = super().metadata(sid)
        result["binary_decoder"] = self._binary_decoder.metadata()
        return result

    def _cleanup_tick(self):
        super()._cleanup_tick()
        if (self._closing and not self._decoder_close_notified and self.binary_cleanup_done()
                and all(self._cleanup.get(sid, {}).get("done") is True for sid in self._contexts)):
            self._decoder_close_notified = True
            for sid in tuple(self._contexts):
                self.cleanup_finished.emit(sid)

    def dispose(self):
        transport_done = super().dispose()
        return transport_done is True and self.binary_cleanup_done() is True
