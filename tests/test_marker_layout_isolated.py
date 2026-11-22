"""Exercise marker layout using temporary sources and no real profile data."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = r'''
import importlib.util, os, platform, socket, sqlite3, subprocess, sys, types, unittest
from pathlib import Path
root = Path(__file__).resolve().parent
platform.release = lambda: '10'
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
for key in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):
    os.environ[key] = str(root)
def denied(*a, **k): raise AssertionError('unexpected external access')
sqlite3.connect = denied
socket.socket.connect = denied; socket.socket.connect_ex = denied
socket.create_connection = denied; socket.getaddrinfo = denied; subprocess.Popen = denied
from PyQt6.QtNetwork import QNetworkAccessManager
for method in ('get','post','put','head','deleteResource','sendCustomRequest'):
    setattr(QNetworkAccessManager,method,denied)
dark=types.ModuleType('darkdetect');dark.theme=lambda:'Light';sys.modules['darkdetect']=dark
core=types.ModuleType('core');core.__path__=[];sys.modules['core']=core
quota=types.ModuleType('core.quota_client');quota.quota_client=lambda:None;sys.modules['core.quota_client']=quota
utils=types.ModuleType('utils');utils.__path__=[];sys.modules['utils']=utils
runtime=types.ModuleType('utils.runtime_path');runtime.get_resource_path=lambda *a:root.joinpath(*a);sys.modules['utils.runtime_path']=runtime
sys.path.insert(0,str(root))
from PyQt6.QtCore import Qt, QPoint, QCoreApplication, QEvent, QObject
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication, QFrame, QLabel, QScrollArea, QVBoxLayout, QWidget
from PyQt6.QtTest import QTest
from qfluentwidgets import InfoBar
from ui.theme import apply_theme
from ui.onedesk_settings_cards import AutoReplyMarkCard
app=QApplication.instance() or QApplication([])
font=Path(os.environ.get('SYSTEMROOT','C:/Windows'))/'Fonts'/'msyh.ttc'
if font.is_file():
    QFontDatabase.addApplicationFont(str(font)); app.setFont(QFont('Microsoft YaHei UI',10))
def rect(w, c):
    p=w.mapTo(c,QPoint(0,0));return p.x(),p.y(),w.width(),w.height()
class MarkerLayoutTests(unittest.TestCase):
    def setUp(self):
        self.shell=QWidget();apply_theme(self.shell);outer=QVBoxLayout(self.shell)
        self.area=QScrollArea();self.area.setWidgetResizable(True);self.host=QFrame();self.host.setObjectName('设置')
        hostlayout=QVBoxLayout(self.host);self.card=AutoReplyMarkCard(self.host);hostlayout.addWidget(self.card);hostlayout.addStretch(1)
        self.area.setWidget(self.host);outer.addWidget(self.area);self.shell.resize(980,410);self.shell.show();app.processEvents()
    def tearDown(self):
        self.shell.close();self.shell.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
    def resize(self,width):
        self.shell.resize(width,410)
        for _ in range(3):app.processEvents()
    def test_wide_row_and_accessibility(self):
        self.resize(980); c=self.card
        a,b,d=rect(c.enable_switch,c),rect(c.marker_edit,c),rect(c.save_btn,c)
        self.assertEqual(a[1]//12,b[1]//12,(a,b));self.assertLess(a[0]+a[2],b[0]);self.assertLess(b[0]+b[2],d[0])
        self.assertLessEqual(d[0]+d[2],c.width());self.assertEqual(c.enable_switch.accessibleName(),'自动回复标识')
        self.assertEqual(c.marker_edit.accessibleName(),'自动回复标识内容')
    def test_narrow_wrap_and_reexpand_keeps_user_content(self):
        c=self.card;c.marker_edit.setText('草稿');c.enable_switch.setChecked(True);c.marker_edit.setFocus();app.processEvents()
        self.resize(320);a,b=rect(c.enable_switch,c),rect(c.marker_edit,c)
        self.assertGreaterEqual(b[1],a[1]);self.assertLessEqual(b[0]+b[2],c.width())
        self.assertEqual(c.getConfig(),{'auto_reply_marker':{'enabled':True,'text':'草稿'}})
        self.resize(980);self.assertEqual(c.marker_edit.text(),'草稿');self.assertTrue(c.marker_edit.hasFocus())
    def test_keyboard_and_truthful_save_notice(self):
        c=self.card;c.setConfig({'auto_reply_marker':{'enabled':True,'text':'FAKE'}})
        calls=[];InfoBar.warning=lambda *a,**k:calls.append(a)
        c.marker_edit.setFocus();app.processEvents();QTest.keyClick(c.marker_edit,Qt.Key.Key_Tab);app.processEvents()
        self.assertTrue(c.save_btn.hasFocus());QTest.keyClick(c.save_btn,Qt.Key.Key_Space)
        self.assertEqual(c.getConfig(),{'auto_reply_marker':{'enabled':True,'text':'FAKE'}})
        self.assertEqual(len(calls),1);self.assertIn('尚未保存',calls[0][0])
    def test_host_scroll_reflows(self):
        for width in (980,320,620,980):
            self.resize(width);self.area.ensureWidgetVisible(self.card.save_btn);app.processEvents()
            c=self.card; b=rect(c.save_btn,c); self.assertLessEqual(b[0]+b[2],c.width());self.assertLessEqual(b[1]+b[3],c.height())
    def test_very_narrow_scroll_viewports_keep_controls_and_draft_visible(self):
        self.area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        c=self.card;c.marker_edit.setText('窄屏草稿');c.marker_edit.setFocus();app.processEvents()
        note=next(w for w in c.findChildren(QLabel) if '尚未确认' in w.text())
        for width in (180,200,220,240,280,980,200,980):
            self.resize(width); self.area.ensureWidgetVisible(c.marker_edit);app.processEvents()
            for widget in (c.marker_edit,c.save_btn,note):
                p=widget.mapTo(self.area.viewport(),QPoint(0,0))
                self.assertGreaterEqual(p.x(),0,(width,self.area.viewport().width(),widget.objectName(),p.x()))
                self.assertLessEqual(p.x()+widget.width(),self.area.viewport().width(),(width,self.area.viewport().width(),widget.objectName(),p.x(),widget.width()))
            self.assertEqual(c.marker_edit.text(),'窄屏草稿');self.assertTrue(c.marker_edit.hasFocus())
        self.assertEqual(c.marker_edit.width(),190)
    def test_repeated_resize_has_bounded_layout_events_and_keeps_focus(self):
        class Counter(QObject):
            def __init__(self):super().__init__();self.resizes=0;self.requests=0
            def eventFilter(self,obj,event):
                if event.type()==QEvent.Type.Resize:self.resizes+=1
                if event.type()==QEvent.Type.LayoutRequest:self.requests+=1
                return False
        counter=Counter();self.card.installEventFilter(counter)
        self.card.marker_edit.setText('持续草稿');self.card.marker_edit.setFocus();app.processEvents()
        for _ in range(30):
            for width in (180,980):
                self.resize(width)
                self.assertEqual(self.card.marker_edit.text(),'持续草稿')
                self.assertTrue(self.card.marker_edit.hasFocus())
        self.assertLessEqual(counter.resizes,260,counter.resizes)
        self.assertLessEqual(counter.requests,260,counter.requests)
        c=self.card; p=c.save_btn.mapTo(c,QPoint(0,0))
        self.assertLessEqual(p.y()+c.save_btn.height(),c.height())
    def test_save_previews(self):
        c=self.card;c.setConfig({'auto_reply_marker':{'enabled':True,'text':'AI'}})
        self.resize(980);self.shell.grab().save(str(root/'marker-wide.png'))
        self.resize(320);self.shell.grab().save(str(root/'marker-narrow.png'))
if __name__=='__main__':unittest.main(verbosity=2)
'''

class MarkerLayoutIsolated(unittest.TestCase):
    def test_marker_layout_at_supported_scales(self):
        source=Path(__file__).resolve().parents[1]/'ui'
        with tempfile.TemporaryDirectory(prefix='marker-layout-') as tmp:
            root=Path(tmp);(root/'ui').mkdir();(root/'ui'/'__init__.py').write_text('',encoding='utf8')
            for name in ('onedesk_settings_cards.py','theme.py'):shutil.copy2(source/name,root/'ui'/name)
            script=root/'run.py';script.write_text(_RUNNER,encoding='utf8')
            env={key:os.environ[key] for key in ('SYSTEMROOT','WINDIR','PATH','COMSPEC') if key in os.environ}
            env.update({'QT_QPA_PLATFORM':'offscreen','PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1'})
            for key in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):env[key]=str(root)
            for scale in ('1','1.5'):
                with self.subTest(scale=scale):
                    env['QT_SCALE_FACTOR']=scale
                    run=subprocess.run([sys.executable,str(script)],cwd=root,env=env,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=45)
                    self.assertEqual(run.returncode,0,run.stdout+'\n'+run.stderr)
                    self.assertIn('Ran 7 tests',run.stderr)
if __name__=='__main__':unittest.main()
