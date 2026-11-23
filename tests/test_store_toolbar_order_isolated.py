"""Store management toolbar placement and keyboard access in a disposable subprocess."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = r'''
import os,sys,types,socket,sqlite3,subprocess,tempfile,pathlib,importlib.util,asyncio
root=pathlib.Path(__file__).parent
os.environ['QT_QPA_PLATFORM']='offscreen'
for n in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):os.environ[n]=str(root)
def deny(*a,**k):raise RuntimeError('blocked external I/O')
socket.socket.connect=deny;socket.socket.connect_ex=deny;socket.create_connection=deny;socket.getaddrinfo=deny;sqlite3.connect=deny;subprocess.Popen=deny
sys.path.insert(0,str(root))
from PyQt6.QtNetwork import QNetworkAccessManager
for n in ('get','post','put','head','deleteResource','sendCustomRequest'):setattr(QNetworkAccessManager,n,deny)
module=types.ModuleType('core.reception_shop_directory')
class Directory:
 def __init__(self,registry):self.registry=registry
 def synchronize(self,sessions):return {s['session_id']:100+i for i,s in enumerate(sessions)}
module.ReceptionShopDirectory=Directory;sys.modules[module.__name__]=module
from PyQt6.QtCore import Qt,QPoint
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from types import SimpleNamespace
from unittest.mock import Mock
class FakeBrowser:
    def __init__(self, session):
        self.session = session
        self.current_route_kind = "chat_url"
        self.login_calls = 0

    def login(self):
        self.login_calls += 1
        self.current_route_kind = "login"


class FakeNativeHost:
    def __init__(self, registry):
        self.registry = registry
        self.browsers = {}
        self.page_states = {}
        self.account_states = {}
        self.current_session_id = ""
        self.pages = SimpleNamespace(currentWidget=lambda: self.browsers.get(self.current_session_id))
        self._deleting_sessions = set()
        self._shop_switch_faulted = False
        self.navigation_calls = []
        self.open_calls = []
        self.add_calls = 0
        self.refresh_calls = 0
        self.fail_open = False
        self.create_on_add = False
        self.dispose = Mock()

    def open_session(self, sid):
        self.open_calls.append(sid)
        if self.fail_open:
            return
        session = self.registry.get(sid)
        if session is None:
            return
        self.current_session_id = sid
        self.browsers.setdefault(sid, FakeBrowser(session))
        self.page_states[sid] = ("ready", "synthetic page")

    def open_add_shop(self):
        self.add_calls += 1
        if self.create_on_add:
            session = self.registry.create("douyin", "Added shop")
            self.open_session(session["session_id"])

    def refresh_sessions(self):
        self.refresh_calls += 1

    def _navigate_platform(self, action, context_guard=None):
        if context_guard is not None and context_guard() is not True:
            return "NOT_REQUESTED"
        self.navigation_calls.append((self.current_session_id, action))
        if action == "login":
            self.browsers[self.current_session_id].login()
        return "REQUESTED"




from ui.reception_shop_manager import ReceptionShopManagerUI
app=QApplication([])
with tempfile.TemporaryDirectory(dir=root) as folder:
 reg=EmbeddedSessionRegistry(pathlib.Path(folder)/'fake.json');session=reg.create('pinduoduo','Fake Store');host=FakeNativeHost(reg)
 ui=ReceptionShopManagerUI(host);ui.refresh_timer.stop();ui.table.selectRow(0);ui.show();app.processEvents()
 expected=(ui.add_button,ui.open_button,ui.login_button,ui.rename_button,ui.settings_button,ui.strategy_button,ui.table)
 problems=[]
 for width,height in ((400,525),(400,700),(1000,700)):
  ui.resize(width,height);QTest.qWait(100)
  if ui.actions_scroll.mapTo(ui,QPoint(0,0)).y()>=ui.table.mapTo(ui,QPoint(0,0)).y(): problems.append((width,height,'toolbar-not-before-table'))
  if ui.table.viewport().height()<=68: problems.append((width,height,'table-too-short',ui.table.viewport().height()))
  ui.reset_button.setFocus();QTest.qWait(20)
  for expect in expected:
   current=app.focusWidget();QTest.keyClick(current,Qt.Key.Key_Tab);QTest.qWait(20)
   actual=app.focusWidget()
   if actual is not expect:
    problems.append((width,height,'tab-order',type(actual).__name__,expect.text() if hasattr(expect,'text') else 'table'));break
   if expect is not ui.table:
    viewport=ui.actions_scroll.viewport();p=expect.mapTo(viewport,QPoint(0,0))
    if not viewport.rect().contains(expect.rect().translated(p)): problems.append((width,height,'focused-action-clipped',expect.text()))
 assert not problems,problems
 # Disabled actions are skipped; the still-enabled add action remains reachable.
 disabled=(ui.open_button,ui.login_button,ui.rename_button,ui.settings_button,ui.strategy_button)
 for button in disabled: button.setEnabled(False)
 ui.reset_button.setFocus();QTest.qWait(20);QTest.keyClick(ui.reset_button,Qt.Key.Key_Tab);QTest.qWait(20)
 assert ui.add_button.hasFocus(), ('disabled-skip-reset',type(app.focusWidget()).__name__)
 QTest.keyClick(ui.add_button,Qt.Key.Key_Tab);QTest.qWait(20)
 assert ui.table.hasFocus(), ('disabled-skip-actions',type(app.focusWidget()).__name__)
 for button in disabled: button.setEnabled(True)
 selected=session['session_id'];ui.search_edit.setText('Fake');ui.search_edit.setFocus();ui.search_edit.setSelection(0,2)
 for width,height in ((400,525),(1000,700),(400,700),(400,525)):
  ui.resize(width,height);QTest.qWait(50)
  assert ui.search_edit.hasFocus() and ui.search_edit.selectedText()=='Fa' and ui.search_edit.text()=='Fake'
  assert ui._selected_sid()==selected
 ui.add_button.setFocus();QTest.qWait(20)
 for width,height in ((400,525),(1000,700),(400,700),(400,525)):
  ui.resize(width,height);QTest.qWait(50);assert ui.add_button.hasFocus()
  p=ui.add_button.mapTo(ui.actions_scroll.viewport(),QPoint(0,0));assert ui.actions_scroll.viewport().rect().contains(ui.add_button.rect().translated(p))
  assert ui._selected_sid()==selected
 assert host.open_calls==[] and host.add_calls==0 and host.navigation_calls==[]
 ui.close();ui.deleteLater();app.processEvents()
print('STORE_TOOLBAR_ORDER_OK',flush=True)
'''

class StoreToolbarOrderIsolation(unittest.TestCase):
    def test_toolbar_order_at_supported_scales(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="store-toolbar-order-") as temp:
            root = Path(temp)
            # 全量拷贝源码包：reception_shop_manager 的 import 链随功能演进
            # 不断新增依赖（status_reporter→decision_diagnostics→auto_reply…），
            # 逐文件白名单每次都要人工补——改为整包拷贝，runner 仍只实例化
            # 一个 UI，断网/断库 deny 由 _RUNNER 保持。
            for package in ("ui", "core", "utils", "database"):
                (root / package).mkdir()
                (root / package / "__init__.py").write_text("", encoding="utf8")
            for package in ("ui", "core", "utils", "database"):
                for py in (source / package).glob("*.py"):
                    shutil.copy2(py, root / package / py.name)
            script = root / "runner.py"
            script.write_text(_RUNNER, encoding="utf8")
            env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "COMSPEC") if key in os.environ}
            env.update({"QT_QPA_PLATFORM":"offscreen", "PYTHONUTF8":"1", "PYTHONDONTWRITEBYTECODE":"1"})
            for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                env[key] = str(root)
            for scale in ("1", "1.5"):
                with self.subTest(scale=scale):
                    env["QT_SCALE_FACTOR"] = scale
                    result = subprocess.run([sys.executable, str(script)], cwd=root, env=env,
                                            capture_output=True, text=True, encoding="utf8", errors="replace", timeout=60)
                    self.assertEqual(result.returncode,0,result.stdout + "\n" + result.stderr)
                    self.assertIn("STORE_TOOLBAR_ORDER_OK",result.stdout)

if __name__ == "__main__":
    unittest.main()
