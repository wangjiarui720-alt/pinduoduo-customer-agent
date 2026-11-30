"""Route supported platforms to the embedded native source.

Unclassified sessions use the dual transport fallback. Runtime, focus and
reporting consume this facade as one source; signals from both underlying
sources are forwarded unchanged.
"""
from PyQt6.QtCore import QObject, pyqtSignal


class CompositeStoreReceptionSource(QObject):
    # Signal shapes mirror OwnedNativeStoreSource / OwnedStoreCdpSource:
    # baseline/event carry (sid, run_token, payload), status (sid, run_token, phase).
    baseline = pyqtSignal(str, object, object)
    event = pyqtSignal(str, object, object)
    status = pyqtSignal(str, object, str)
    capability_changed = pyqtSignal(str)
    cleanup_finished = pyqtSignal(str)

    def __init__(self, host, *, dual, native):
        # host is a NativeReceptionUI (a QObject) in production, but we do not
        # take ownership of it as a parent; the facade lives in the UI thread.
        super().__init__()
        self.host = host
        self.dual, self.native = dual, native
        # Signal-to-signal forwarding: a payload emitted by either underlying
        # source reaches this facade's own signals unchanged.
        for source in (dual, native):
            source.baseline.connect(self.baseline)
            source.event.connect(self.event)
            source.status.connect(self.status)
            source.capability_changed.connect(self.capability_changed)
            source.cleanup_finished.connect(self.cleanup_finished)

    def _pick(self, sid):
        record = self.host.registry.get(sid)
        # Embedded-page native reader platforms. Douyin's CDP Network cannot
        # read Feige WS frames, so it subscribes to the page's own _message$
        # Subject instead of the dual transport.
        # 2026-11-18 快语/微信小店接入：内嵌页契约平台加入 native 路由
        # （此前仅 pinduoduo/douyin，新平台落到 CDP dual fallback，能力
        # 不匹配导致预检 ready=False 永远卡在 LOGIN_AND_SOURCE_CHECK）。
        if isinstance(record, dict) and record.get("platform") in (
                "pinduoduo", "douyin", "kuaishou", "weixin_store", "xiaohongshu"):
            return self.native
        # Any unclassified record stays on the dual transport path.
        return self.dual

    # --- routed, per-session operations -------------------------------------
    def current_scope(self, sid):
        return self._pick(sid).current_scope(sid)

    def capability(self, sid):
        return self._pick(sid).capability(sid)

    def metadata(self, sid):
        return self._pick(sid).metadata(sid)

    def pending_panel_coverage(self, sid):
        reader = getattr(self._pick(sid), "pending_panel_coverage", None)
        return reader(sid) if callable(reader) else None

    def has_fresh_account_poll(self, sid, since):
        reader = getattr(self._pick(sid), "has_fresh_account_poll", None)
        return callable(reader) and reader(sid, since) is True

    def startup_account_observation(self, sid, since, run_token=None):
        reader = getattr(self._pick(sid), "startup_account_observation", None)
        return reader(sid, since, run_token) if callable(reader) else None

    def expect_identity_timeout_stop(self, sid, scope):
        expect = getattr(self._pick(sid), "expect_identity_timeout_stop", None)
        return callable(expect) and expect(sid, scope) is True

    def start(self, sid, run_token):
        return self._pick(sid).start(sid, run_token)

    def stop(self, sid, run_token):
        return self._pick(sid).stop(sid, run_token)

    def capture_cleanup_witness(self, sid, run_token):
        try:
            capture = getattr(self._pick(sid), "capture_cleanup_witness", None)
            return capture(sid, run_token) if callable(capture) else None
        except Exception:
            return None

    def cleanup_witness_confirmed(self, sid, run_token, witness):
        try:
            check = getattr(self._pick(sid), "cleanup_witness_confirmed", None)
            return callable(check) and check(sid, run_token, witness) is True
        except Exception:
            return False

    def release_cleanup_witness(self, sid, run_token, witness):
        try:
            release = getattr(self._pick(sid), "release_cleanup_witness", None)
            return callable(release) and release(sid, run_token, witness) is True
        except Exception:
            return False

    def release_session(self, sid):
        """Release the selected platform's owned listener, never the whole fleet."""
        release = getattr(self._pick(sid), "release_session", None)
        return callable(release) and release(sid) is True

    # --- non-routed lifecycle: act on both underlying sources ----------------
    def bind_controller(self, controller):
        self.dual.bind_controller(controller)
        self.native.bind_controller(controller)

    def start_preflight(self):
        left = self.dual.start_preflight()
        right = self.native.start_preflight()
        return left and right

    def dispose(self):
        left = self.dual.dispose()
        right = self.native.dispose()
        # Keep the cleanup-pending semantics: only report done when BOTH report
        # done (mirrors OwnedStoreBinaryTransportManager.dispose()).
        return left is True and right is True

    @property
    def config(self):
        # The reporter derives owned_debugging_port from store_source.config.port;
        # only the dual transport manager owns a debugging config, so forward it.
        return self.dual.config
