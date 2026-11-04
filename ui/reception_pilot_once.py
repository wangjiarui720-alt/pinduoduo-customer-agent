"""Ephemeral, explicitly authorized one-store pilot startup coordinator."""
from dataclasses import dataclass
import hashlib
import json
import math
import os
import time

from core.reception_ingress import _identifier


def binding_digest(record):
    """Return a stable fingerprint without exposing account IDs in args/logs."""
    if type(record) is not dict or record.get('platform') != 'douyin':
        raise ValueError('unsupported')
    values = [record.get(k) for k in ('session_id', 'shop_id', 'user_id')]
    if not all(_identifier(v) for v in values):
        raise ValueError('binding_invalid')
    encoded = json.dumps(['douyin', *values], ensure_ascii=False, separators=(',', ':')).encode('utf-8', 'strict')
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class PilotLaunchIntent:
    store_name: str
    binding_fingerprint: str
    approved_legacy_keys: frozenset


class OneShotPilot:
    """One attempt in this process only; no preference or authorization is persisted."""

    def __init__(self, host, intent, manager, *, clock=time.monotonic, timeout=360):
        if type(intent) is not PilotLaunchIntent or type(intent.store_name) is not str or not intent.store_name:
            raise ValueError('intent_invalid')
        digest = intent.binding_fingerprint
        if type(digest) is not str or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest):
            raise ValueError('intent_invalid')
        if not isinstance(timeout, (int, float)) or not 1 <= timeout <= 600:
            raise ValueError('timeout_invalid')
        if type(intent.approved_legacy_keys) is not frozenset:
            raise ValueError('intent_invalid')
        self.host, self.intent, self.manager, self.clock = host, intent, manager, clock
        initial_time = clock()
        if not isinstance(initial_time, (int, float)) or not math.isfinite(initial_time):
            raise ValueError('clock_invalid')
        self.deadline = initial_time + float(timeout)
        self.sid = None
        self.state = 'NEW'
        self.attempts = 0
        self._selecting = False
        self._toggling = False
        self._toggle_entered = False
        self._first_chat_url = None

    def _fail(self, reason):
        self.state = reason
        return self.state

    def cancel(self):
        """Caller must synchronously invoke on user navigation or shutdown."""
        if self.state in {'NEW', 'WAIT_READY'}:
            return self._fail('CANCELLED')
        return self.state

    def _mode(self):
        core = getattr(getattr(self.host, 'auto_controller', None), 'core', None)
        lock = getattr(self.host, '_host_lock', None)
        try:
            valid = (os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') == '1'
                and getattr(core, '_douyin_pilot_only', None) is True
                and getattr(self.manager, '_pilot_only', None) is True
                and getattr(self.host, '_disposed', True) is False
                and getattr(self.host, '_host_lock_failed', True) is False
                and lock is not None and lock.isLocked() is True
                and getattr(self.host, 'fleet', None) is not None
                and getattr(self.host, 'store_runtime', None) is not None)
            return valid, core
        except Exception:
            return False, core

    def _match(self):
        records = self.host.registry.list_sessions()
        if type(records) is not list:
            return None
        matches = [r for r in records if type(r) is dict and r.get('display_name') == self.intent.store_name]
        if len(matches) != 1:
            return None
        row = matches[0]
        if (row.get('platform') != 'douyin' or row.get('identity_verified') is not True
                or row.get('ai_enabled') is not True or binding_digest(row) != self.intent.binding_fingerprint):
            return None
        peers = [r for r in records if type(r) is dict and r.get('identity_verified') is True
                 and (r.get('platform'), r.get('shop_id'), r.get('user_id'))
                 == (row.get('platform'), row.get('shop_id'), row.get('user_id'))]
        return row if len(peers) == 1 and peers[0].get('session_id') == row.get('session_id') else None

    def _idle(self, core):
        if getattr(self.host, '_pilot_guard_token', None) is not None:
            return False
        records = self.host.registry.list_sessions()
        if type(records) is not list:
            return False
        for item in records:
            if type(item) is not dict or core.pilot_active(item.get('session_id')) is not False:
                return False
            sid = item.get('session_id')
            state = self.host.fleet.store_metadata(sid)
            if type(state) is not dict or any(state.get(k) is not False for k in
                ('enabled', 'requested', 'desired', 'stop_unverified', 'dispatch_pending')):
                return False
            shutdown = self.host.auto_controller.shutdown_state(sid)
            if type(shutdown) is not dict or any(shutdown.get(k) is not False for k in
                ('enabled', 'pending', 'in_flight', 'unverified_dispatch')):
                return False
            source = self.host.store_source.metadata(sid)
            if (type(source) is not dict or source.get('cleanup_done') is not True
                    or source.get('cleanup_confirmed') is not True):
                return False
        return True

    def _initial_blank(self, sid, browser, url):
        """Allow only an owned, not-yet-verified initial empty page to load."""
        return (self.state == 'WAIT_READY' and self.sid == sid
                and self.host.current_session_id == sid
                and self.host.browsers.get(sid) is browser
                and self._first_chat_url is None
                and self.host.account_states.get(sid) != 'verified'
                and self.host.page_states.get(sid, (None,))[0] in (None, 'loading')
                and type(url) is str and url in ('', 'about:blank'))

    def step(self):
        if self.state not in {'NEW', 'WAIT_READY'}:
            return self.state
        try:
            now = self.clock()
            if not isinstance(now, (int, float)) or not math.isfinite(now) or now >= self.deadline:
                return self._fail('TIMEOUT')
            valid_mode, core = self._mode()
            if not valid_mode:
                return self._fail('MODE_OR_HOST_INVALID')
            row = self._match()
            if row is None:
                return self._fail('BINDING_INVALID')
            sid = row['session_id']
            # Existing open_session stops another selected pilot on switch, so
            # validate *all* stores before selection as well as before toggle.
            if not self._idle(core):
                return self._fail('FLEET_UNVERIFIED')
            if self.sid is None:
                # One explicit selection; it uses the existing UI path, including
                # the ordinary MRU touch permitted by the user.
                self.sid = sid
                self.state = 'WAIT_READY'
                self._selecting = True
                try:
                    self.host.open_session(sid)
                finally:
                    self._selecting = False
                if self.state != 'WAIT_READY':
                    return self.state
                if self.host.current_session_id != sid:
                    return self._fail('SELECTION_FAILED')
            if sid != self.sid or self.host.current_session_id != sid:
                return self._fail('SELECTION_CHANGED')
            browser = self.host.browsers.get(sid)
            if browser is not None and getattr(browser, 'current_route_kind', None) == 'other':
                try:
                    url = browser.view.url().toString()
                except Exception:
                    url = None
                if self._initial_blank(sid, browser, url):
                    return self.state
                return self._fail('NAVIGATION_CHANGED')
            if (self.host.account_states.get(sid) != 'verified'
                    or self.host.page_states.get(sid, (None,))[0] != 'ready'
                    or browser is None or getattr(browser, '_disposed', True)
                    or getattr(browser, 'current_route_kind', None) != 'chat_url'):
                return self.state
            # Capture the actual URL even if the browser was already on chat
            # before the signal was connected; a later navigation cannot be
            # mistaken for its first observed chat page.
            try:
                current_url = browser.view.url().toString()
                self.observed_location(sid, browser, current_url)
            except Exception:
                return self._fail('NAVIGATION_UNVERIFIED')
            if self.state != 'WAIT_READY' or self._first_chat_url != current_url:
                return self._fail('NAVIGATION_CHANGED')
            # Re-read UI conditions instead of calling lower-level enable APIs.
            self.host._refresh_pilot_controls()
            if self.state != 'WAIT_READY':
                return self.state
            if self.host.pilot_button.isEnabled() is not True:
                return self._fail('UI_NOT_READY')
            current = self._match()
            if (current is None or current.get('session_id') != sid or self.host.current_session_id != sid
                    or not self._idle(core)):
                return self._fail('BINDING_CHANGED')
            if self.state != 'WAIT_READY':
                return self.state
            self.attempts += 1
            self._toggling = True
            try:
                self.host._toggle_douyin_pilot()
            finally:
                self._toggling = False
            if self.state != 'WAIT_READY':
                return self.state
            return self._fail('REQUESTED' if core.pilot_active(sid) is True else 'NOT_STARTED')
        except Exception:
            return self._fail('ERROR')

    def permits_enable(self, sid):
        """Recheck immediately before and after bounded permit creation."""
        try:
            row = self._match()
            valid, core = self._mode()
            browser = self.host.browsers.get(sid)
            return (self.state == 'WAIT_READY' and self._toggling and self._toggle_entered
                    and valid and sid == self.sid == self.host.current_session_id
                    and row is not None and row.get('session_id') == sid
                    and self.host.account_states.get(sid) == 'verified'
                    and self.host.page_states.get(sid, (None,))[0] == 'ready'
                    and browser is not None and not getattr(browser, '_disposed', True)
                    and getattr(browser, 'current_route_kind', None) == 'chat_url'
                    and type(self._first_chat_url) is str and bool(self._first_chat_url)
                    and browser.view.url().toString() == self._first_chat_url
                    and self.host._pilot_guard_sid == sid
                    and self.host._pilot_guard_token is not None
                    and self.state == 'WAIT_READY')
        except Exception:
            return False

    def observed_location(self, sid, browser, observed_url):
        if sid != self.sid or self.host.browsers.get(sid) is not browser or self.state != 'WAIT_READY':
            return
        try:
            from core.reception_routes import reception_page_kind
            kind = reception_page_kind(self.host.registry.get(sid), observed_url)
            if kind == 'other':
                if not self._initial_blank(sid, browser, observed_url):
                    self.cancel()
            elif kind == 'chat_url':
                if self._first_chat_url is None:
                    self._first_chat_url = observed_url
                elif observed_url != self._first_chat_url:
                    self.cancel()
            elif self._first_chat_url is not None:
                self.cancel()
        except Exception:
            self.cancel()
