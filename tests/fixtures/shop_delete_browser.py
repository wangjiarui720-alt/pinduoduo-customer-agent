"""Real Qt profile release/re-add; isolated profiles, denied external network."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time
from contextlib import nullcontext

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ['QT_QPA_PLATFORM'] = 'windows' if os.name == 'nt' else 'offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = '--disable-gpu --disable-logging --log-level=3'
os.environ.pop('QTWEBENGINE_REMOTE_DEBUGGING', None)
from PyQt6 import sip
from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWebEngineCore import QWebEngineUrlRequestInterceptor
from core.embedded_sessions import EmbeddedSessionRegistry
from ui.platform_browser import PlatformBrowser
from ui.native_reception import NativeReceptionUI
from ui.reception_shop_actions import NativeShopActions


class DenyNetwork(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        if info.requestUrl().scheme() not in {'data', 'about'}:
            info.block(True)


class IsolatedBrowser(PlatformBrowser):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.deny = DenyNetwork(self.profile)
        self.profile.setUrlRequestInterceptor(self.deny)

    def open(self):
        self.view.setHtml('<html><body>isolated shop</body></html>', QUrl('about:blank'))


QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
app = QApplication([sys.argv[0]])
with nullcontext(tempfile.mkdtemp(prefix='shop-delete-isolated-', dir=ROOT / 'temp')) as folder:
    root = Path(folder)
    registry = EmbeddedSessionRegistry(root / 'runtime' / 'sessions.json')
    ui = NativeReceptionUI(registry=registry, browser_factory=IsolatedBrowser,
                           enable_auto_reply=False, enable_identity_probe=False)
    ui.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    actions = NativeShopActions(ui, workspace_root=root, forget_login=lambda _: True)
    a = ui.create_shop('douyin', 'isolated old')
    b = ui.create_shop('pinduoduo', 'isolated retained')
    profile = ui.browsers[a['session_id']].profile
    ui.draft_text.setPlainText('retained draft')
    result = actions.delete(a['session_id'])
    deadline = time.monotonic() + 12
    while registry.get(a['session_id']) is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(.01)
    assert registry.get(a['session_id']) is None, (result, ui.status.text())
    assert sip.isdeleted(profile)
    assert ui.current_session_id == b['session_id']
    assert ui.draft_text.toPlainText() == 'retained draft'
    assert registry.get(b['session_id']) is not None
    fresh = ui.create_shop('douyin', 'isolated new')
    assert fresh['profile_dir'] != a['profile_dir']
    assert not fresh['identity_verified']
    assert list((root / 'runtime' / 'shop_archive' / 'douyin').glob(a['session_id'] + '-*'))
    assert not Path(a['profile_dir']).exists()
    report = dict(real_qt_profile_destroyed=True, old_profile_archived=True,
                  fresh_profile=True, other_shop_and_draft_preserved=True,
                  platform_login_tested=False, external_network=False)
    assert ui.dispose()
    sip.delete(ui)
    for _ in range(30):
        app.processEvents()
        time.sleep(.01)
print(json.dumps(report))
