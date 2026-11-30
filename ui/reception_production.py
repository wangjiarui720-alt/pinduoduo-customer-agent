"""Production-only profile binding over the existing paused native controller."""
from __future__ import annotations

import copy
import json

from core import reception_dom
from core.reception_profiles import production_profile
from ui.reception_auto_reply import NativeAutoReplyController


class ProductionNativeAutoReplyController(NativeAutoReplyController):
    """Freeze explicit arm scope in memory; a capability change requires re-arm.

    This does not restore saved switches or reuse a QA permit/context. Existing
    parent cleanup owns in-flight cancellation and unknown-delivery semantics.
    """

    def __init__(self, host, **options):
        # Explicit injection remains authoritative, including profiles={} or a
        # provider=None used by tests/tools that need the ordinary defaults.
        if "profiles" not in options and "profile_provider" not in options:
            options["profile_provider"] = production_profile
        # Pinduoduo's own page can take far longer than Douyin's to render a
        # just-sent outbound message. Measured on the live merchant page, the
        # answer only became provable well after the old 20s window expired, so
        # a delivered reply was recorded as unverified and blocked the store
        # until the history reconciliation caught up. Keep the wait bounded and
        # fail-closed: it only widens how long the live confirmation may look
        # for the same uniquely matching outbound message.
        options.setdefault("pdd_confirmation_timeout", options.get("confirmation_timeout", 45.0))
        options.setdefault("confirmation_timeout", 12.0)
        # A ready reply used to expire 15s after its observation and 60s after
        # the job was created. A page reload wave or one slow model call then
        # cancelled the reply as snapshot_stale/job_expired, so a queued buyer
        # message was never answered and nothing retried it. These only widen
        # how long one prepared reply may wait for the same verified target;
        # identity, at-latest, unreplied and ledger dedupe still gate the send.
        options.setdefault("max_snapshot_age", 45.0)
        options.setdefault("max_job_age", 180.0)
        self._armed_scopes = {}
        self._armed_profiles = {}
        super().__init__(host, **options)

    def _profile(self, session):
        """Actual page requests use the exact explicit-arm profile, never a race.

        Capability queries have no pause side effect. Fresh provider results
        are checked separately by the scope guards before any page operation.
        """
        sid = session.get("session_id")
        if sid in self._armed:
            frozen = self._armed_profiles.get(sid)
            return copy.deepcopy(frozen) if isinstance(frozen, dict) else {}
        return super()._profile(session)

    def _capture_scope(self, sid):
        session = self._session(sid)
        if session.get("session_id") != sid:
            raise ValueError("production_session_binding_changed")
        selected = super()._profile(session)
        if selected is None:
            selected = reception_dom.DEFAULT_PROFILES.get(session.get("platform"))
        verified, _ = reception_dom.validate_profile(selected)
        if verified is None:
            raise ValueError("production_profile_unavailable")
        return self._scope_stamp(session, verified)

    @staticmethod
    def _scope_stamp(session, verified):
        # JSON comparison distinguishes booleans/numbers and rejects opaque
        # extras; this private in-memory value is never persisted or logged.
        return json.dumps({"binding": {key: session.get(key) for key in
            ("session_id", "platform", "shop_id", "user_id", "identity_verified")},
            "profile": verified}, ensure_ascii=True, sort_keys=True, allow_nan=False)

    def _pause_changed_scope(self, sid):
        self._armed_scopes.pop(sid, None)
        self._armed_profiles.pop(sid, None)
        # Remove the scope before signals/cleanup can synchronously re-enter.
        super().set_enabled(sid, False)
        self.core.invalidate_page(sid)
        self._status(sid, "PAUSED", "本店账号或接待能力已变化，自动回复已暂停，请核对后重新启用；"
            + self._committed_warning() if self.has_unverified_dispatch(sid)
            else "本店账号或接待能力已变化，自动回复已暂停，请核对后重新启用")

    def _scope_valid(self, sid):
        if self._disposed or sid not in self._armed:
            return False
        try:
            current = self._capture_scope(sid)
        except Exception:
            current = None
        if current is None or self._armed_scopes.get(sid) != current:
            self._pause_changed_scope(sid)
            return False
        return True

    def set_enabled(self, sid, enabled):
        self._assert_ui()
        if self._disposed:
            return
        if not isinstance(enabled, bool):
            raise ValueError("enabled_must_be_boolean")
        if not enabled:
            self._armed_scopes.pop(sid, None)
            self._armed_profiles.pop(sid, None)
            return super().set_enabled(sid, False)
        try:
            scope = self._capture_scope(sid)
        except Exception:
            self._pause_changed_scope(sid)
            return
        if sid in self._armed and self._armed_scopes.get(sid) != scope:
            self._pause_changed_scope(sid)
        self._armed_scopes[sid] = scope
        self._armed_profiles[sid] = json.loads(scope)["profile"]
        super().set_enabled(sid, True)
        if sid not in self._armed:
            self._armed_scopes.pop(sid, None)
            self._armed_profiles.pop(sid, None)

    def tick(self):
        self._assert_ui()
        if self._disposed:
            return
        for sid in tuple(self._armed):
            self._scope_valid(sid)
        return super().tick()

    def _request(self, sid, kind, payload=None, *, read_retried=False):
        if not self._scope_valid(sid):
            return False
        return super()._request(sid, kind, payload, read_retried=read_retried)

    def _context_valid(self, sid, pending):
        return self._scope_valid(sid) and super()._context_valid(sid, pending)

    def _send_authorized(self, sid, pending, initial_session, token):
        if not self._scope_valid(sid):
            return False
        try:
            current = self._session(sid)
            selected = super()._profile(current)
            effective = (reception_dom.DEFAULT_PROFILES.get(current.get("platform"))
                         if selected is None else selected)
            verified, _ = reception_dom.validate_profile(effective)
            if verified is None:
                self._pause_changed_scope(sid)
                return False
            if self._scope_stamp(current, verified) != self._armed_scopes.get(sid):
                self._pause_changed_scope(sid)
                return False
            if verified.get("read_only") is True:
                return False
            if reception_dom.send_protocol(current["platform"], verified) == "native_sdk_v1":
                if (current.get("identity_verified") is not True or verified.get("read_only") is not False
                        or verified.get("allow_send") is not True):
                    self._pause_changed_scope(sid)
                    return False
        except Exception:
            self._pause_changed_scope(sid)
            return False
        # Recheck after resolving a configurable provider, immediately before
        # the parent's auto/AI/scope/page/token guard reaches the transport.
        return self._scope_valid(sid) and super()._send_authorized(sid, pending, initial_session, token)

    def dispose(self):
        self._armed_scopes.clear()
        self._armed_profiles.clear()
        super().dispose()
