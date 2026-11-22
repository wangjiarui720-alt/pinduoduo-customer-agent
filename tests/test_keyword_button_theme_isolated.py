"""Real APP_QSS rendering of keyword removal in an isolated Qt child."""
import os, pathlib, shutil, subprocess, sys, tempfile, unittest

_RUNNER = r"""
import os,sys,types,unittest,sqlite3,socket,subprocess,platform
from pathlib import Path
root=Path(__file__).resolve().parent
platform.release=lambda:'10'
os.environ['QT_QPA_PLATFORM']='offscreen'
for key in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):os.environ[key]=str(root)
def denied(*args,**kwargs):raise AssertionError('unexpected external operation')
sqlite3.connect=denied;socket.create_connection=denied;socket.getaddrinfo=denied;socket.socket.connect=denied;socket.socket.connect_ex=denied;subprocess.Popen=denied
from PyQt6.QtNetwork import QNetworkAccessManager
for name in ('get','post','put','head','deleteResource','sendCustomRequest'):setattr(QNetworkAccessManager,name,denied)
from PyQt6.QtCore import Qt,QEvent,QCoreApplication,QPoint
from PyQt6.QtGui import QFont,QFontDatabase,QImage,QColor,QPainter
from PyQt6.QtWidgets import QApplication,QWidget,QFrame,QVBoxLayout,QPushButton
from PyQt6.QtTest import QTest
app=QApplication.instance() or QApplication([])
font=Path(os.environ.get('SYSTEMROOT','C:/Windows'))/'Fonts'/'msyh.ttc'
if font.is_file():
 fid=QFontDatabase.addApplicationFont(str(font))
 if fid>=0:app.setFont(QFont('Microsoft YaHei UI',10))
dark=types.ModuleType('darkdetect');dark.theme=lambda:'Light';sys.modules['darkdetect']=dark
core=types.ModuleType('core');core.__path__=[];sys.modules['core']=core
quota=types.ModuleType('core.quota_client');quota.quota_client=lambda:None;sys.modules['core.quota_client']=quota
utils=types.ModuleType('utils');utils.__path__=[];sys.modules['utils']=utils
runtime=types.ModuleType('utils.runtime_path');runtime.get_resource_path=lambda *a:root.joinpath(*a);sys.modules['utils.runtime_path']=runtime
sys.path.insert(0,str(root))
from ui.theme import apply_theme
from ui.onedesk_settings_cards import KeywordHandoffCard

def glyph_bounds(image):
 xs=[];ys=[]
 for y in range(image.height()):
  for x in range(image.width()):
   if image.pixelColor(x,y).alpha()>16:xs.append(x);ys.append(y)
 return (min(xs),min(ys),max(xs),max(ys)) if xs else None

class ThemeTests(unittest.TestCase):
 def setUp(self):
  self.shell=QWidget();apply_theme(self.shell);outer=QVBoxLayout(self.shell)
  frame=QFrame();frame.setObjectName('设置');layout=QVBoxLayout(frame);self.card=KeywordHandoffCard(frame);layout.addWidget(self.card);outer.addWidget(frame)
  self.card.setConfig({'keyword_handoff':{'keywords':['人工','客服','投诉']}});self.shell.resize(800,380);self.shell.show()
  for _ in range(4):app.processEvents()
 def tearDown(self):
  self.shell.close();self.shell.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
 def button(self,index):
  return self.card._keywords_box.itemAt(index).widget().findChild(QPushButton)
 def test_full_glyph_and_click_target_under_real_theme(self):
  rm=self.button(0);self.card.add_edit.setFocus();QTest.mouseMove(self.shell,QPoint(0,0));app.processEvents()
  self.assertEqual((rm.width(),rm.height()),(28,28));self.assertEqual((rm.sizeHint().width(),rm.sizeHint().height()),(28,28))
  actual=rm.grab().toImage(); self.assertIsNotNone(glyph_bounds(actual))
  ref=QImage(actual.size(),QImage.Format.Format_ARGB32_Premultiplied);ref.setDevicePixelRatio(actual.devicePixelRatio());ref.fill(Qt.GlobalColor.transparent)
  painter=QPainter(ref);painter.setFont(rm.font());painter.setPen(QColor('#8593aa'));painter.drawText(rm.rect(),Qt.AlignmentFlag.AlignCenter,'×');painter.end()
  a=glyph_bounds(actual);b=glyph_bounds(ref);self.assertIsNotNone(b)
  aw=a[2]-a[0]+1;bw=b[2]-b[0]+1
  self.assertGreaterEqual(aw,bw-2,'the actual glyph is horizontally clipped')
  self.assertGreaterEqual(a[0],2);self.assertLess(a[2],actual.width()-2)
  self.assertEqual(rm.accessibleName(),'删除关键词：人工')
 def test_keyboard_focus_and_old_token_preserve_draft(self):
  self.card.add_edit.setText('草稿');QTest.mouseMove(self.shell,QPoint(0,0));self.card.clear_btn.setFocus();app.processEvents()
  old=self.button(0);unfocused=old.grab().toImage()
  QTest.keyClick(self.card.clear_btn,Qt.Key.Key_Tab);app.processEvents()
  self.assertIs(app.focusWidget(),old);self.assertTrue(old.hasFocus())
  focused=old.grab().toImage();self.assertGreater(focused.pixelColor(2,2).alpha(),0,'keyboard focus must be visible')
  changed=sum(1 for y in range(focused.height()) for x in range(focused.width()) if unfocused.pixelColor(x,y)!=focused.pixelColor(x,y))
  self.assertGreater(changed,20,'keyboard focus must differ visibly from the unfocused state')
  self.assertNotEqual(unfocused.pixelColor(focused.width()//4,focused.height()//4),focused.pixelColor(focused.width()//4,focused.height()//4))
  token=self.card._keyword_rows['人工'][0];QTest.keyClick(old,Qt.Key.Key_Space);app.processEvents()
  self.assertEqual(self.card.add_edit.text(),'草稿');self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],['客服','投诉'])
  self.card._add_keyword('人工');self.card.add_edit.setText('草稿');self.card._remove('人工',token);app.processEvents()
  self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],['客服','投诉','人工']);self.assertEqual(self.card.add_edit.text(),'草稿')
 def test_resize_preserves_buttons_and_values(self):
  for width in (1100,340,620,300,1100):
   self.shell.resize(width,450);app.processEvents();flow=self.card._keywords_box.geometry()
   for i in range(3):
    chip=self.card._keywords_box.itemAt(i).widget();rm=chip.findChild(QPushButton)
    self.assertEqual((rm.width(),rm.height()),(28,28));self.assertLessEqual(chip.geometry().right(),flow.right())
  self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],['人工','客服','投诉'])
if __name__=='__main__':unittest.main(verbosity=2)
"""

class KeywordButtonThemeIsolationTests(unittest.TestCase):
 def test_real_theme_rendering_at_supported_scales(self):
  repo=pathlib.Path(__file__).resolve().parents[1]
  with tempfile.TemporaryDirectory(prefix='keyword-theme-test-') as temp:
   root=pathlib.Path(temp);(root/'ui').mkdir();(root/'ui'/'__init__.py').write_text('',encoding='utf8')
   for f in ('theme.py','onedesk_settings_cards.py'):shutil.copy2(repo/'ui'/f,root/'ui'/f)
   runner=root/'runner.py';runner.write_text(_RUNNER,encoding='utf8')
   env={key:os.environ[key] for key in ('SYSTEMROOT','WINDIR','PATH','COMSPEC') if key in os.environ}
   env.update({'QT_QPA_PLATFORM':'offscreen','PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1'})
   for key in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):env[key]=str(root)
   for scale in ('1','1.5'):
    with self.subTest(scale=scale):
     env['QT_SCALE_FACTOR']=scale
     proc=subprocess.run([sys.executable,str(runner)],cwd=root,env=env,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=45)
     self.assertEqual(proc.returncode,0,proc.stdout+'\n'+proc.stderr)
     self.assertIn('Ran 3 tests',proc.stderr)
if __name__=='__main__':unittest.main()
