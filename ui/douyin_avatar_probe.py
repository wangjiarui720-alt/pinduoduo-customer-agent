"""Bounded, metadata-only diagnostic on an already verified Douyin page.

The result is an enum, never an avatar URL, identity or response body.
This controller does not authenticate, persist account data or send messages.
"""
from pathlib import Path
import json
import re
import weakref
from urllib.parse import urlsplit
from PyQt6.QtCore import QTimer, pyqtSignal

from ui.pdd_shop_avatar import PddShopAvatarController, _Lookup, _AVATAR_METADATA_REFRESH_SECONDS
from ui.douyin_avatar_probe_script import SOURCE

_CATEGORIES = frozenset(('MISSING', 'EMPTY', 'NON_HTTPS', 'HTTPS_OTHER', 'HTTPS_DOUYINPIC',
                         'HTTPS_BYTEIMG', 'HTTPS_JINRITEMAI', 'HTTPS_SNSSDK', 'HTTPS_DOUYIN',
                         'HTTPS_ECOMBDIMG'))
_MAX_AVATAR_PROBES_INFLIGHT = 2


def _route(value):
    try:
        p = urlsplit(value)
        return (p.scheme == 'https' and p.hostname == 'im.jinritemai.com'
                and p.port in (None, 443) and p.username is None and p.password is None
                and p.path.rstrip('/') == '/pc_seller_v2/main/workspace')
    except (TypeError, ValueError):
        return False


class DouyinAvatarProbe(PddShopAvatarController):
    """Return one fixed diagnostic category; no raw metadata crosses Qt."""
    completed = pyqtSignal(str)
    status = pyqtSignal(str)
    RETRY_EXHAUSTED_AFTER_COOLDOWN = False

    def _record(self, sid):
        if type(sid) is not str or not re.fullmatch(r'[0-9a-f]{32}', sid):
            return None
        record = self.host.registry.get(sid)
        if (type(record) is not dict or record.get('session_id') != sid
                or record.get('platform') != 'douyin' or record.get('identity_verified') is not True):
            return None
        return record

    def _current(self, item):
        try:
            r = self._record(item.sid)
            return (not self._disposed and not self.host._disposed
                    and not getattr(self.host, '_host_lock_failed', False)
                    and item.sid not in getattr(self.host, '_deleting_sessions', ())
                    and self._pending.get(item.sid) is item
                    and self.host.browsers.get(item.sid) is item.browser and not item.browser._disposed
                    and type(item.browser.session) is dict and item.browser.session.get('session_id') == item.sid
                    and item.browser.session.get('platform') == 'douyin'
                    and item.browser.view.page() is item.page and item.browser.profile is item.profile
                    and item.page.profile() is item.profile
                    and type(item.profile_dir) is str and bool(item.profile_dir.strip())
                    and bool(item.profile.persistentStoragePath())
                    and Path(item.profile.persistentStoragePath()).resolve() == Path(item.profile_dir).resolve()
                    and self.host._identity_epochs.get(item.sid, 0) == item.epoch
                    and self.host.account_states.get(item.sid) == 'verified'
                    and self.host.page_states.get(item.sid, (None,))[0] == 'ready'
                    and item.browser.current_route_kind == 'chat_url' and _route(item.url)
                    and item.page.url().toString() == item.url and item.browser.view.url().toString() == item.url
                    and r is not None and (r.get('shop_id'), r.get('user_id')) == (item.shop, item.user)
                    and r.get('profile_dir') == item.profile_dir)
        except Exception:
            return False

    @staticmethod
    def _script(item, action):
        cfg = {'nonce': item.nonce, 'session_id': item.sid, 'shop_id': item.shop, 'user_id': item.user,
               'page_url': item.url, 'document_epoch': item.document_epoch}
        return '(' + SOURCE + ')(' + json.dumps(cfg, ensure_ascii=True, allow_nan=False) + ',' + json.dumps(action) + ')'

    def probe(self, sid, browser):
        self._assert_ui()
        if self._disposed or type(sid) is not str:
            return False
        for old in tuple(self._attempted):
            if old not in self.host.browsers and old not in self._pending:
                self._attempted.pop(old, None)
        if sid in self._pending:
            return self._current(self._pending[sid])
        if len(self._pending) >= _MAX_AVATAR_PROBES_INFLIGHT:
            return False
        try:
            record = self._record(sid)
            if record is None:
                return False
            shop, user = record.get('shop_id'), record.get('user_id')
            epoch = self.host._identity_epochs.get(sid, 0)
            if type(epoch) is not int or not all(type(x) is str and x and len(x) <= 256 for x in (shop, user)):
                return False
            page, profile = browser.view.page(), browser.profile
            timer = QTimer(self); timer.setSingleShot(True)
            item = _Lookup(sid, browser, page, profile, record['profile_dir'], epoch, shop, user,
                           page.url().toString(), self.clock() + self.timeout_ms / 1000, timer)
            self._pending[sid] = item
            signature = self._signature(item); previous = self._attempted.get(sid)
            if not self._current(item):
                self._pending.pop(sid, None); timer.deleteLater(); return False
            if previous is not None and previous['signature'] == signature:
                if previous['completed']:
                    if self.clock() - previous['started_at'] < _AVATAR_METADATA_REFRESH_SECONDS:
                        self._pending.pop(sid, None); timer.deleteLater(); return False
                    count = 1
                elif not previous['retryable']:
                    self._pending.pop(sid, None); timer.deleteLater(); return False
                elif previous['count'] >= 2:
                    if (not (previous.get('refresh_after_success') or self.RETRY_EXHAUSTED_AFTER_COOLDOWN)
                            or self.clock() - previous['started_at'] < _AVATAR_METADATA_REFRESH_SECONDS):
                        self._pending.pop(sid, None); timer.deleteLater(); return False
                    count = 1
                elif self.clock() - previous['started_at'] < 30:
                    self._pending.pop(sid, None); timer.deleteLater(); return False
                else:
                    count = previous['count'] + 1
            else:
                count = 1
            was_successful = (previous is not None and previous['signature'] == signature
                              and (previous['completed'] or previous.get('refresh_after_success', False)))
            self._attempted[sid] = {'signature': signature, 'count': count, 'started_at': self.clock(),
                                    'retryable': False, 'completed': False,
                                    'refresh_after_success': was_successful}
            timer.timeout.connect(lambda owner=weakref.ref(self), ref=weakref.ref(item):
                                  PddShopAvatarController._poll_weak(owner, ref))
            item.reading = True
            timer.start(self.timeout_ms)
            page.runJavaScript(self._script(item, 'start'),
                lambda raw, owner=weakref.ref(self), ref=weakref.ref(item):
                    PddShopAvatarController._received_weak(owner, ref, raw, True))
            return True
        except Exception:
            item = self._pending.get(sid)
            if item is not None and self._current(item):
                self._mark_retryable(item)
            self.cancel(sid)
            return False

    def _received(self, item, raw, starting=False):
        self._assert_ui(); item.reading = False
        if not self._current(item):
            self._finish(item); return
        if self.clock() >= item.deadline:
            self._expire(item, 'start_callback_deadline' if starting else 'read_callback_deadline')
            return
        if (type(raw) is not dict or type(raw.get('schema_version')) is not int or raw['schema_version'] != 1
                or raw.get('nonce') != item.nonce or type(raw.get('document_epoch')) is not str
                or not raw['document_epoch']):
            self._finish(item); self.status.emit('rejected'); return
        if starting:
            if (raw.get('status'), raw.get('reason')) != ('STARTED', 'DY_AVATAR_REQUEST_STARTED'):
                self._finish(item); self.status.emit('rejected'); return
            item.document_epoch = raw['document_epoch']
            self.status.emit('started')
        elif raw['document_epoch'] != item.document_epoch:
            self._finish(item); self.status.emit('rejected'); return
        elif (raw.get('status'), raw.get('reason')) == ('READY', 'DY_AVATAR_OFFICIAL_VERIFIED'):
            category = raw.get('classification')
            if type(category) is str and category in _CATEGORIES and set(raw) == {
                    'schema_version', 'nonce', 'document_epoch', 'status', 'reason', 'classification'}:
                state = self._attempted.get(item.sid)
                if state is not None and state['signature'] == self._signature(item):
                    state['completed'] = True
                self._finish(item); self.completed.emit(category); return
            self._finish(item); self.status.emit('rejected'); return
        elif (raw.get('status'), raw.get('reason')) != ('PENDING', 'DY_AVATAR_PENDING'):
            if raw.get('status') == 'BLOCKED' and raw.get('reason') in ('DY_AVATAR_REQUEST_FAILED', 'DY_AVATAR_REQUEST_TIMEOUT'):
                self._mark_retryable(item)
            event = ('request_timeout' if raw.get('reason') == 'DY_AVATAR_REQUEST_TIMEOUT' else
                     'request_failed' if raw.get('reason') == 'DY_AVATAR_REQUEST_FAILED' else 'rejected')
            self._finish(item); self.status.emit(event); return
        item.timer.start(self.poll_ms)

    def _poll(self, item):
        self._assert_ui()
        if not self._current(item):
            self._finish(item)
        elif self.clock() >= item.deadline:
            if not item.document_epoch:
                event = 'start_callback_deadline'
            elif item.reading:
                event = 'read_callback_deadline'
            else:
                event = 'probe_deadline'
            self._expire(item, event)
        elif item.reading:
            # A Qt timer can fire before the monotonic deadline.
            item.timer.start(max(1, int((item.deadline - self.clock()) * 1000)))
        else:
            item.reading = True
            try:
                item.timer.start(max(1, int((item.deadline - self.clock()) * 1000)))
                item.page.runJavaScript(self._script(item, 'read'),
                    lambda raw, owner=weakref.ref(self), ref=weakref.ref(item):
                        PddShopAvatarController._received_weak(owner, ref, raw))
            except Exception:
                self._mark_retryable(item); self._finish(item); self.status.emit('request_failed')

    def _expire(self, item, event):
        self._mark_retryable(item)
        self._finish(item)
        self.status.emit(event)

    def _finish(self, item):
        if self._pending.get(item.sid) is not item:
            return
        self._pending.pop(item.sid, None); item.timer.stop(); item.timer.deleteLater()
        try:
            if item.page.url().toString() == item.url and _route(item.url):
                item.page.runJavaScript(self._script(item, 'cancel'))
        except (AttributeError, RuntimeError, TypeError):
            pass
