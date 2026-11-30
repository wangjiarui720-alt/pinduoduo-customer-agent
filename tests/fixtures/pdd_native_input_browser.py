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


html = '''<div id="app"></div>
<div class="chat-item-box active" data-random="conv-3-unRead"></div>
<textarea id="replyTextarea"></textarea><div class="send-btn">发送</div>
<script>
window.global_mall_id='shop-actual-1';window.uid='operator-actual-1';
window.probe={sent:0,ignored:0,trusted:false};
window.historyReadCount=0;
window.XMLHttpRequest=class {
  open(){} setRequestHeader(){} send(){window.historyReadCount++;this.status=503;}
};
document.querySelector('#app').__vue__={$store:{state:{chatList:[{userInfo:{uid:'conv'},
lastMessage:{msg_id:'m1',type:0,from:{uid:'conv',role:'user'},content:'hi'}}]}}};
document.querySelector('.send-btn').onclick=e=>{if(!e.isTrusted){probe.ignored++;return}probe.sent++};
replyTextarea.onkeydown=e=>{if(e.key==='Enter'){e.preventDefault();probe.trusted=e.isTrusted;
if(e.isTrusted){probe.sent++;replyTextarea.value=''}}};
</script>'''
scenarios = []
for scenario in ('normal', 'hidden', 'changed_buyer', 'human_draft', 'revoked',
                 'hidden_changed_buyer', 'hidden_human_draft', 'hidden_revoked', 'hide_during_prepare',
                 'expired_goods_cache', 'preflight_new_message', 'preflight_human_draft'):
    hidden = scenario.startswith('hidden')
    mode = scenario.removeprefix('hidden_')
    view.show()
    loaded = []
    def on_loaded(ok): loaded.append(ok)
    page.loadFinished.connect(on_loaded)
    page.setHtml(html, QUrl('https://mms.pinduoduo.com/chat-merchant/index.html'))
    spin(lambda: bool(loaded))
    page.loadFinished.disconnect(on_loaded)
    view.setVisible(not hidden)
    snapshots = []
    OwnedPageTransport(operation_timeout=2).snapshot(page, {'platform':'pinduoduo'}, None, snapshots.append)
    spin(lambda: bool(snapshots))
    snapshot = snapshots[0]
    if hidden:
        assert not view.isVisible() and not page.isVisible()
        view.show()
    assert snapshot['replyable'], (snapshot['diagnostics'], js("({url:location.href,body:document.body?.innerHTML?.slice(0,200),ready:document.readyState})"))
    assert js("document.querySelector('.send-btn').click();probe.ignored") == 1
    if scenario == 'expired_goods_cache':
        assert js("historyReadCount") == 1
        assert js("delete window.__duoduo_pdd_goods_cache_v1__")
    if scenario == 'preflight_new_message':
        js("document.querySelector('#app').__vue__.$store.state.chatList[0].lastMessage.msg_id='m2';true")
    if scenario == 'preflight_human_draft':
        js("replyTextarea.value='human draft before prepare';true")
    if hidden: view.hide()
    checks = []
    def authorized():
        checks.append(True)
        if len(checks) == 2:
            if scenario == 'hide_during_prepare': view.hide()
            if mode == 'revoked': return False
            if mode == 'changed_buyer':
                js("document.querySelector('.chat-item-box').setAttribute('data-random','other-0-all');true")
            if mode == 'human_draft': js("replyTextarea.value='human replacement';true")
        return True
    results = []
    OwnedPageTransport(operation_timeout=2).send(page, {'platform':'pinduoduo','session_id':'test'},
        None, snapshot, 'AI reply', results.append, authorized=authorized)
    spin(lambda: bool(results))
    result = results[0]
    if hidden or scenario == 'hide_during_prepare':
        assert not view.isVisible() and not page.isVisible()
        view.show()
    observed = js('({...probe,draft:replyTextarea.value})')
    if scenario in {'normal', 'hidden', 'hide_during_prepare', 'expired_goods_cache'}:
        assert result['status'] == 'SENT_UNVERIFIED' and not result['confirmed'], result
        assert observed == {'sent':1,'ignored':1,'trusted':True,'draft':''}, observed
        if scenario == 'expired_goods_cache':
            assert js("historyReadCount") == 1, 'send guard repeated a product-history read'
    else:
        assert result['status'] == 'BLOCKED' and result['verified_not_sent'], result
        assert observed['sent'] == 0, observed
        if mode == 'human_draft': assert observed['draft'] == 'human replacement'
        if scenario == 'preflight_new_message':
            assert result.get('preflight_detail') == 'PDD_SEND_TAIL_CHANGED', result.get('preflight_detail')
        if scenario == 'preflight_human_draft':
            assert result.get('preflight_detail') == 'PDD_SEND_DRAFT_OR_ATTACHMENT', result.get('preflight_detail')
            assert observed['draft'] == 'human draft before prepare'
    scenarios.append({'scenario':scenario,'status':result['status'],'sent':observed['sent']})
print(json.dumps({'real_chromium':True,'network_disabled':True,'scenarios':scenarios}), flush=True)
view.close()
page.deleteLater()
app.processEvents()

