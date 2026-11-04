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
page.setHtml('<div id="app"></div><div class="chat-list"></div><script>window.global_mall_id="shop";window.uid="operator";document.querySelector("#app").__vue__={$store:{state:{chatList:[]}}};</script>',QUrl(url))
spin(lambda:bool(loaded))
controller=SimpleNamespace(host=host,_epochs={'test':0},is_enabled=lambda sid:True)
source=OwnedNativeStoreSource(host,platforms=('pinduoduo',),timeout=1)
source.bind_controller(controller)
browser=SimpleNamespace(view=view,profile=profile)
owned=(browser,page,profile,1,'shop','operator',url,'pinduoduo')
source._owned=lambda sid:owned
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
assert source.stop('test',token)
spin(lambda:'test' not in source._pending)
assert source.metadata('test')['cleanup_confirmed'],source.metadata('test')
assert not view.isVisible() and not page.isVisible()
print(json.dumps({'real_chromium':True,'network_disabled':True,'hidden':True,'polls':4,'cleanup_confirmed':True,'send_actions':0}))
source.dispose();view.close();page.deleteLater();app.processEvents()
