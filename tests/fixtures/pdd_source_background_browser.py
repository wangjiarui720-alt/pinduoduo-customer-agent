"""Real hidden Qt source lifecycle. Off-record, no merchant data, denied network."""
import os,sys,time,json
from pathlib import Path
from types import SimpleNamespace
ROOT=Path(__file__).resolve().parents[2];sys.path.insert(0,str(ROOT))
os.environ['QT_QPA_PLATFORM']='windows' if os.name=='nt' else 'offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS']='--disable-gpu --disable-logging --log-level=3'
os.environ.pop('QTWEBENGINE_REMOTE_DEBUGGING',None)
from PyQt6.QtCore import Qt,QUrl
from PyQt6.QtWidgets import QApplication,QWidget
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEnginePage,QWebEngineProfile,QWebEngineUrlRequestInterceptor
from ui.reception_store_source import OwnedNativeStoreSource
class DenyNetwork(QWebEngineUrlRequestInterceptor):
 def interceptRequest(self,info):
  if info.requestUrl().scheme() not in {'data','about'}:info.block(True)
QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
app=QApplication([sys.argv[0]]);host=QWidget();host._disposed=False
profile=QWebEngineProfile();deny=DenyNetwork(profile);profile.setUrlRequestInterceptor(deny)
view=QWebEngineView();view.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen,True)
page=QWebEnginePage(profile,view);view.setPage(page);view.resize(800,600);view.show()
def spin(predicate,seconds=5):
 deadline=time.monotonic()+seconds
 while time.monotonic()<deadline:
  app.processEvents()
  if predicate():return
  time.sleep(.005)
 raise AssertionError('source_browser_timeout')
loaded=[];page.loadFinished.connect(loaded.append)
url='https://mms.pinduoduo.com/chat-merchant/index.html'
page.setHtml('''<div id="app"></div><div class="chat-list"></div><script>
window.global_mall_id = "shop";
window.uid = "operator";
document.querySelector("#app").__vue__ = {$store: {state: {chatList: []}}};
window.panelReads = 0;
window.fetch = async function (path) {
    if (path !== "/plateau/chat/unreply_conversations") {
        throw new Error("unexpected fixture route");
    }
    window.panelReads++;
    return new Response(JSON.stringify({success: true, result: {conversations: [], has_more: false}}),
                        {status: 200, headers: {"Content-Type": "application/json"}});
};
</script>''',QUrl(url))
spin(lambda:bool(loaded))
controller=SimpleNamespace(host=host,_epochs={'test':0},is_enabled=lambda sid:True)
clock_offset = 0.0
def clock():
    return time.monotonic() + clock_offset

source=OwnedNativeStoreSource(host,platforms=('pinduoduo',),clock=clock,timeout=10)
source.bind_controller(controller)
browser=SimpleNamespace(view=view,profile=profile)
owned=(browser,page,profile,1,'shop','operator',url,'pinduoduo')
source._owned=lambda sid, *, inspect_closing=False, allow_account_recheck=False: owned
host.browsers={'test':browser}
source._preflight_started=True
view.hide();app.processEvents()
source.tick();spin(lambda:'test' not in source._pending)
assert source.metadata('test')['phase']=='READY',source.metadata('test')
assert not view.isVisible() and not page.isVisible()
token=object();assert source.start('test',token)
spin(lambda:'test' not in source._pending)
assert source.metadata('test')['phase']=='ACTIVE',source.metadata('test')
for _ in range(4):
 source.tick();spin(lambda:'test' not in source._pending)
 assert source.metadata('test')['phase']=='ACTIVE',source.metadata('test')
 assert not view.isVisible() and not page.isVisible()

# Let Chromium execute a poll, but hold its Qt callback past the deadline.
# The stop proof below comes from the actual page and the normal reader.
received = source._received
late_poll = []
stop_proofs = []
def hold_one_poll(sid, request, raw):
    if request.action == 'poll' and not late_poll:
        late_poll.append((sid, request, raw))
        return
    if request.action == 'stop':
        stop_proofs.append(raw.get('stop_inspection'))
    received(sid, request, raw)

source._received = hold_one_poll
source.tick()
spin(lambda: bool(late_poll))
assert late_poll[0][2]['status'] == 'ACTIVE'
first_owner = late_poll[0][2]['owner_token']
panel_idle = []
page.runJavaScript("window.panelReads > 0 && window.__duoduo_pdd_native_ingress_v1__.panelBusy === false",
                   lambda value: panel_idle.append(value))
spin(lambda: bool(panel_idle))
assert panel_idle == [True], panel_idle
clock_offset += max(0.0, late_poll[0][1].deadline - clock()) + 0.01
source.tick()
spin(lambda: 'test' not in source._pending)
assert stop_proofs == ['owned-pdd-idle-stop-v1'], stop_proofs
assert source.metadata('test')['cleanup_confirmed']
assert not source.metadata('test').get('receive_result_unverified', False)

source._received = received
source.tick()
spin(lambda: 'test' not in source._pending)
next_token = object()
assert source.start('test', next_token)
spin(lambda: 'test' not in source._pending)
assert source._contexts['test'].owner_token != first_owner
received(*late_poll[0])
assert source.metadata('test')['phase'] == 'ACTIVE'
assert not source.metadata('test').get('receive_result_unverified', False)
assert source.stop('test',next_token)
spin(lambda:'test' not in source._pending)
assert source.metadata('test')['cleanup_confirmed'],source.metadata('test')
assert not view.isVisible() and not page.isVisible()
print(json.dumps({'real_chromium':True,'network_disabled':True,'hidden':True,'polls':4,
                  'timeout_stop_proof':stop_proofs[0],'restarted_with_new_owner':True,
                  'cleanup_confirmed':True,'send_actions':0}))
source.dispose();view.close();page.deleteLater();app.processEvents()
