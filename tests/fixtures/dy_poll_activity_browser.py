"""Isolated real Chromium input test. No merchant profile or network access."""
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
os.environ['QT_QPA_PLATFORM'] = 'windows' if os.name == 'nt' else 'offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = '--disable-gpu --disable-logging --log-level=3'
os.environ.pop('QTWEBENGINE_REMOTE_DEBUGGING', None)
from PyQt6.QtCore import Qt, QUrl
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineUrlRequestInterceptor
from core.reception_dom import build_snapshot_script
from ui.reception_auto_reply import OwnedPageTransport


class DenyNetwork(QWebEngineUrlRequestInterceptor):
    def interceptRequest(self, info):
        if info.requestUrl().scheme() not in {'data', 'about'}:
            info.block(True)


QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
# Chromium on Windows requires argv[0]; QApplication([]) crashes Qt6Core.
app = QApplication([sys.argv[0]])
profile = QWebEngineProfile()
deny = DenyNetwork(profile)
profile.setUrlRequestInterceptor(deny)
view = QWebEngineView()
view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
page = QWebEnginePage(profile, view)
view.setPage(page)
view.resize(800, 600)
view.show()


def spin(predicate):
    deadline = time.monotonic() + 8
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError('isolated_browser_timeout')


def js(source):
    result = []
    page.runJavaScript(source, result.append)
    spin(lambda: bool(result))
    return result[0]



from ui.reception_native_input import run_owned_page_script
from PyQt6 import sip
loaded=[];page.loadFinished.connect(loaded.append)
page.setHtml('<html><body>isolated script visibility check</body></html>', QUrl('about:blank'))
spin(lambda:bool(loaded));view.hide()
checks=[]
for i in range(40):
 result=[]
 run_owned_page_script(page,'({visibility:document.visibilityState,iteration:'+str(i)+'})',result.append,timeout_ms=1200)
 spin(lambda:bool(result))
 assert result[0]=={'visibility':'visible','iteration':i},result
 assert not view.isVisible() and not page.isVisible()
 assert page._reception_activity_hold['count']==0
 checks.append(True)
report={'reads':len(checks),'hidden_view_preserved':True,'activity_released':True,'network_access':False,'merchant_profiles':False,'platform_sends':0}
(ROOT/'docs/parity/evidence/dy-poll-activity-browser-20261027.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
print(json.dumps(report))
sip.delete(view);sip.delete(profile)
