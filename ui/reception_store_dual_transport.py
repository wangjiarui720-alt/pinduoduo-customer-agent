"""V6 two wire formats, one existing owned observer/transport lifecycle."""
from ui.reception_store_binary_transport import OwnedStoreBinaryTransportManager
from ui.reception_store_dual_source import OwnedStoreDualSource


class OwnedStoreDualTransportManager(OwnedStoreBinaryTransportManager, OwnedStoreDualSource):
    """CdpTransportManager's held text callback routes to DualSource by MRO.

    The original private binary callback and the exact same observer continue
    to own lease/watermark proof, Network ACK, account checks and cleanup.
    External accept_frame/accept_binary_frame remain disabled by the manager.
    """
