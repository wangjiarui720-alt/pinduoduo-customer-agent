"""Read only the verified Douyin shop logo, restricted to the observed CDN family.

The emitted URL is sensitive and must never be logged or persisted by the UI.
The receiver must revalidate ownership and the URL before and after downloading.
"""
import json
import re
from urllib.parse import urlsplit

from PyQt6.QtCore import pyqtSignal

from ui.douyin_avatar_probe import DouyinAvatarProbe
from ui.douyin_avatar_probe_script import SOURCE


def valid_douyin_logo_url(value):
    if (type(value) is not str or not value or len(value) > 2048 or value != value.strip()
            or any(ord(c) < 33 or ord(c) == 127 for c in value) or '\\' in value):
        return False
    try:
        url = urlsplit(value)
        host = url.hostname
        return bool(url.scheme == 'https' and host and host.isascii() and not host.endswith('.')
                    and url.username is None and url.password is None and url.port in (None, 443)
                    and len(host) <= 253 and re.fullmatch(
                        r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)*ecombdimg\.com', host))
    except (TypeError, ValueError):
        return False


class DouyinShopAvatarController(DouyinAvatarProbe):
    """Deliver a verified URL bound to one owned page and identity epoch."""
    completed = pyqtSignal(str, str, str, int, str)
    MAX_LOOKUP_TIMEOUT_MS = 30_000
    RETRY_EXHAUSTED_AFTER_COOLDOWN = True

    def _script(self, item, action):
        cfg = {'nonce': item.nonce, 'session_id': item.sid, 'shop_id': item.shop,
               'user_id': item.user, 'page_url': item.url, 'document_epoch': item.document_epoch,
               'mode': 'extract',
               'request_timeout_ms': max(100, min(18_000, self.timeout_ms - 1_000))}
        return '(' + SOURCE + ')(' + json.dumps(cfg, ensure_ascii=True, allow_nan=False) + ',' + json.dumps(action) + ')'

    def _received(self, item, raw, starting=False):
        if not starting and type(raw) is dict and raw.get('status') == 'READY':
            self._assert_ui()
            item.reading = False
            current = self._current(item)
            if current and self.clock() >= item.deadline:
                self._expire(item, 'read_callback_deadline')
                return
            envelope_valid = (current
                     and set(raw) == {'schema_version', 'nonce', 'document_epoch', 'status', 'reason', 'logo_url'}
                     and type(raw.get('schema_version')) is int and raw['schema_version'] == 1
                     and raw.get('nonce') == item.nonce and raw.get('document_epoch') == item.document_epoch
                     and bool(item.document_epoch) and raw.get('reason') == 'DY_AVATAR_OFFICIAL_VERIFIED')
            if not envelope_valid or not valid_douyin_logo_url(raw.get('logo_url')):
                if envelope_valid:
                    self._preserve_success_for_invalid_logo(item)
                self._finish(item)
                self.status.emit('rejected')
                return
            state = self._attempted.get(item.sid)
            if state is not None and state['signature'] == self._signature(item):
                state['completed'] = True
            result = (item.sid, item.shop, item.user, item.epoch, raw['logo_url'])
            self._finish(item)
            self.completed.emit(*result)
            return
        super()._received(item, raw, starting)
