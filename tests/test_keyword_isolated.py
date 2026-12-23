"""Keyword editing regression, executed in a disposable Qt child process.

The child uses a synthetic quota client and redirected profile, and rejects
network, SQLite and process launches. Parent modules and user data are untouched.
"""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = r'''
import os,sys,types,unittest,sqlite3,socket,subprocess,importlib.util,platform
from unittest.mock import patch
platform.release=lambda:"10"
from pathlib import Path
root=Path(__file__).resolve().parent
os.environ['QT_QPA_PLATFORM']='offscreen'
for key in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):
    os.environ[key]=str(root)
def blocked(*args,**kwargs): raise AssertionError('unexpected external operation')
sqlite3.connect=blocked
socket.create_connection=blocked
socket.getaddrinfo=blocked
socket.socket.connect=blocked
socket.socket.connect_ex=blocked
subprocess.Popen=blocked
from PyQt6.QtNetwork import QNetworkAccessManager
QNetworkAccessManager.get=blocked
QNetworkAccessManager.post=blocked
QNetworkAccessManager.put=blocked
QNetworkAccessManager.head=blocked
QNetworkAccessManager.deleteResource=blocked
QNetworkAccessManager.sendCustomRequest=blocked
dark=types.ModuleType("darkdetect"); dark.theme=lambda:"Light";sys.modules["darkdetect"]=dark
core=types.ModuleType('core'); core.__path__=[]
quota=types.ModuleType('core.quota_client'); quota.quota_client=object()
sys.modules['core']=core;sys.modules['core.quota_client']=quota
config=types.ModuleType('config');config.config={};sys.modules['config']=config
spec=importlib.util.spec_from_file_location('core.reception_settings',root/'reception_settings.py')
reader=importlib.util.module_from_spec(spec);spec.loader.exec_module(reader)
sys.modules['core.reception_settings']=reader
spec=importlib.util.spec_from_file_location('candidate',root/'ui'/'onedesk_settings_cards.py')
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)
from PyQt6.QtCore import Qt,QEvent,QCoreApplication,QTimer
from PyQt6.QtWidgets import QApplication,QLabel,QPushButton,QScrollArea,QVBoxLayout,QWidget
from PyQt6.QtTest import QTest
app=QApplication.instance() or QApplication([])
# Match the Windows CJK font used by the app when installed; system font only.
from PyQt6.QtGui import QFont,QFontDatabase
font_path=Path(os.environ.get('SYSTEMROOT','C:/Windows'))/'Fonts'/'msyh.ttc'
if font_path.is_file():
 font_id=QFontDatabase.addApplicationFont(str(font_path))
 if font_id >= 0:app.setFont(QFont('Microsoft YaHei UI',10))
class KeywordTests(unittest.TestCase):
 def setUp(self):
  self.card=mod.KeywordHandoffCard();self.card.resize(500,450);self.card.show();app.processEvents()
 def tearDown(self):
  self.card.close();self.card.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
 def words(self):
  result=[]
  for i in range(self.card._keywords_box.count()):
   chip=self.card._keywords_box.itemAt(i).widget()
   if chip is self.card.add_key: continue
   label=chip.findChild(QLabel)
   full=label.accessibleName()
   self.assertEqual(label.text(),label.fontMetrics().elidedText(full,Qt.TextElideMode.ElideRight,150))
   result.append(full)
  return result
 def button(self,index):
  chip=self.card._keywords_box.itemAt(index).widget()
  return chip,chip.findChild(QPushButton)
 def test_preset_does_not_clear_unsubmitted_keyword(self):
  self.assertEqual(self.card.add_preset.text(),'添加「发货慢」')
  self.assertIn('草稿',self.card.add_preset.accessibleDescription())
  self.card.add_edit.setText('还未添加的关键词')
  QTest.mouseClick(self.card.add_preset,Qt.MouseButton.LeftButton)
  self.assertEqual(self.words(),['发货慢'])
  self.assertEqual(self.card.add_edit.text(),'还未添加的关键词')
  QTest.mouseClick(self.card.add_key,Qt.MouseButton.LeftButton)
  self.assertEqual(self.words(),['发货慢','还未添加的关键词'])
  self.assertEqual(self.card.add_edit.text(),'')
  self.card.add_edit.setText(' 发货慢 ')
  QTest.keyClick(self.card.add_edit,Qt.Key.Key_Return)
  self.assertEqual(self.words(),['发货慢','还未添加的关键词'])
  self.assertEqual(self.card.add_edit.text(),'')
  self.assertIn('已在列表中',self.card.add_edit.accessibleDescription())
  self.card.add_edit.setText('新输入')
  self.assertTrue(self.card.keyword_input_feedback.isHidden())
 def test_card_config_loading_alone_preserves_unsubmitted_keyword(self):
  self.card.add_edit.setText('未提交草稿')
  self.card.setConfig({'keyword_handoff':{'keywords':[]}})
  self.assertEqual(self.card.add_edit.text(),'未提交草稿')
  self.assertEqual(self.card.getConfig(),{'keyword_handoff':{'keywords':[]}})
 def test_remove_matches_visible_rows_and_config(self):
  self.card.setConfig({'keyword_handoff':{'keywords':['人工','投诉','客服']}});app.processEvents()
  row,button=self.button(1);self.card.add_edit.setText('未提交')
  QTest.mouseClick(button,Qt.MouseButton.LeftButton);app.processEvents()
  self.assertEqual(self.words(),['人工','客服'])
  self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],['人工','客服'])
  self.assertEqual(self.card.add_edit.text(),'未提交')
 def test_readd_removed_keyword_has_one_row(self):
  self.card._add_keyword('人工');row,button=self.button(0);QTest.mouseClick(button,Qt.MouseButton.LeftButton)
  self.card._add_keyword('人工');app.processEvents()
  self.assertEqual(self.words(),['人工']);self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],['人工'])
 def test_old_queued_row_does_not_remove_readded_word(self):
  self.card._add_keyword('人工');old_row,button=self.button(0);old_token=self.card._keyword_rows['人工'][0];QTest.mouseClick(button,Qt.MouseButton.LeftButton)
  self.card._add_keyword('人工');button.click();QTimer.singleShot(0,lambda:self.card._remove('人工',old_token));app.processEvents()
  self.assertEqual(self.words(),['人工']);self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],['人工'])
 def test_clear_readd_old_row_and_empty(self):
  self.card._add_keyword('客服');app.processEvents();old_row,old_button=self.button(0);old_token=self.card._keyword_rows['客服'][0];self.card._clear();self.assertEqual(self.words(),[])
  self.assertFalse(old_button.isVisible());self.assertFalse(old_button.isEnabled())
  self.card._add_keyword('客服');old_button.click();self.card._remove('客服',old_token);app.processEvents()
  self.assertEqual(self.words(),['客服']);self.card._clear();app.processEvents();self.assertEqual(self.words(),[])
 def test_direct_remove_and_unknown_are_safe(self):
  self.card._add_keyword('人工');self.card._add_keyword('投诉');self.card._remove('缺失');self.card._remove('人工');app.processEvents()
  self.assertEqual(self.words(),['投诉']);self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],['投诉'])
 def test_config_roundtrip_recreate(self):
  self.card.setConfig({'keyword_handoff':{'keywords':['投诉','客服']}});row,button=self.button(0)
  QTest.mouseClick(button,Qt.MouseButton.LeftButton);config=self.card.getConfig()
  other=mod.KeywordHandoffCard();other.setConfig(config);other.show();app.processEvents()
  self.assertEqual(other.getConfig(),{'keyword_handoff':{'keywords':['客服']}})
  self.assertEqual(sum(other._keywords_box.itemAt(i).widget() is not other.add_key
                       for i in range(other._keywords_box.count())),1)
  other.close();other.deleteLater()
 def test_flow_wrap_and_keeps_controls_in_bounds(self):
  self.card.setConfig({'keyword_handoff':{'keywords':['人工','转人工','客服','投诉','差评','举报','平台介入']}})
  self.card.resize(720,650);self.card.layout().activate();app.processEvents()
  chips=[self.card._keywords_box.itemAt(i).widget() for i in range(7)]
  wide_y=[c.geometry().y() for c in chips]
  self.assertGreaterEqual(wide_y.count(wide_y[0]),4)
  self.assertIs(self.card._keywords_box.itemAt(self.card._keywords_box.count()-1).widget(),self.card.add_key)
  self.card.resize(280,650);self.card.layout().invalidate();self.card.layout().activate();app.processEvents()
  rects=[c.geometry() for c in chips];flow=self.card._keywords_box.geometry()
  self.assertGreater(len(set(r.y() for r in rects)),1)
  for r in rects:
   self.assertGreaterEqual(r.left(),flow.left());self.assertLessEqual(r.right(),flow.right())
  for i,a in enumerate(rects):
   for b in rects[i+1:]:self.assertFalse(a.intersects(b))
  self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],['人工','转人工','客服','投诉','差评','举报','平台介入'])
 def test_keyboard_add_and_remove(self):
  self.card.add_edit.setFocus();QTest.keyClicks(self.card.add_edit,'complaint');QTest.keyClick(self.card.add_edit,Qt.Key.Key_Return);app.processEvents()
  self.assertEqual(self.words(),['complaint']);self.assertEqual(self.card.add_edit.text(),'')
  _,button=self.button(0);button.setFocus();QTest.keyClick(button,Qt.Key.Key_Space);app.processEvents()
  self.assertEqual(self.words(),[])
 def test_long_text_retains_full_value_and_a11y(self):
  word='X'*300;self.card._add_keyword(word);app.processEvents();chip,button=self.button(0);label=chip.findChild(QLabel)
  self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],[word])
  self.assertEqual(label.accessibleName(),word);self.assertEqual(label.toolTip(),word)
  self.assertEqual(button.accessibleName(),'删除关键词：'+word);self.assertLess(label.sizeHint().width(),220)
 def test_draft_survives_remove_reflow_clear(self):
  self.card._add_keyword('one');self.card._add_keyword('two');self.card.add_edit.setText('草稿')
  self.card.resize(260,500);self.card.layout().activate();app.processEvents()
  _,button=self.button(0);QTest.mouseClick(button,Qt.MouseButton.LeftButton);self.assertEqual(self.card.add_edit.text(),'草稿')
  self.card._clear();app.processEvents();self.assertEqual(self.card.add_edit.text(),'草稿')
 def test_tab_can_reach_chip_remove_button(self):
  self.card._add_keyword('keyboard');app.processEvents();_,button=self.button(0)
  self.card.add_edit.setFocus();seen=False
  for _ in range(15):
   QTest.keyClick(app.focusWidget(),Qt.Key.Key_Tab);app.processEvents()
   if app.focusWidget() is button:seen=True;break
  self.assertTrue(seen,'keyword remove control is not reachable by Tab')
  QTest.keyClick(button,Qt.Key.Key_Space);app.processEvents();self.assertEqual(self.words(),[])
 def test_repeated_add_remove_clear_and_deferred_deletion(self):
  for cycle in range(25):
   self.card.setConfig({'keyword_handoff':{'keywords':[f'word-{i}' for i in range(12)]}})
   self.card.add_edit.setText('draft');_,button=self.button(5);QTest.mouseClick(button,Qt.MouseButton.LeftButton)
   self.assertEqual(self.card.add_edit.text(),'draft');self.assertNotIn('word-5',self.card.getConfig()['keyword_handoff']['keywords'])
   self.card._clear();self.assertEqual(self.card.add_edit.text(),'draft')
   QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
  self.card._add_keyword('last');self.assertEqual(self.words(),['last'])
 def test_scroll_parent_reflow_keeps_controls_and_following_content_visible(self):
  # Mirror SettingUI's resizable scroll area and top-aligned vertical layout.
  host=QWidget();host_layout=QVBoxLayout(host);scroll=QScrollArea(host);scroll.setWidgetResizable(True);host_layout.addWidget(scroll)
  inner=QWidget();inner_layout=QVBoxLayout(inner);inner_layout.setAlignment(Qt.AlignmentFlag.AlignTop);inner_layout.setContentsMargins(20,20,20,20)
  lead=QLabel('before');following=QLabel('after');inner_layout.addWidget(lead);inner_layout.addWidget(self.card);inner_layout.addWidget(following);inner_layout.addStretch();scroll.setWidget(inner)
  self.card.setConfig({'keyword_handoff':{'keywords':['人工','转人工','客服','投诉','差评','举报','平台介入']}})
  heights=[]
  for width in (1100,380,740,300,1100):
   host.resize(width,400);host.show()
   for _ in range(4):app.processEvents()
   heights.append(self.card.height())
   chips=[self.card._keywords_box.itemAt(i).widget() for i in range(7)]
   self.assertLessEqual(max(c.geometry().bottom() for c in chips),self.card.add_edit.geometry().top())
   self.assertGreaterEqual(following.geometry().top(),self.card.geometry().bottom())
   self.assertGreaterEqual(self.card.height(),self.card.layout().heightForWidth(self.card.width()))
   scroll.ensureWidgetVisible(self.card.add_edit);app.processEvents()
   view=scroll.viewport().rect();pos=self.card.add_edit.mapTo(scroll.viewport(),self.card.add_edit.rect().center())
   self.assertTrue(view.contains(pos),'input should be reachable by scrolling')
  self.assertGreater(heights[1],heights[0]);self.assertGreater(heights[3],heights[4])
  host.close();host.deleteLater()
 def test_tab_order_matches_visual_order_after_insert_remove_and_clear(self):
  def focus_sequence(expected):
   self.card.clear_btn.setFocus();app.processEvents();actual=[]
   for _ in expected:
    QTest.keyClick(app.focusWidget(),Qt.Key.Key_Tab);app.processEvents();actual.append(app.focusWidget())
   self.assertEqual(actual,expected)
  for word in ('first','second','third'):self.card._add_keyword(word)
  app.processEvents();first=self.button(0)[1];second=self.button(1)[1];third=self.button(2)[1]
  focus_sequence([first,second,third,self.card.add_key,self.card.add_edit])
  self.card._remove('second');self.card._add_keyword('fourth');app.processEvents();fourth=self.button(2)[1]
  focus_sequence([first,third,fourth,self.card.add_key,self.card.add_edit])
  self.card._clear();app.processEvents();focus_sequence([self.card.add_key,self.card.add_edit])
 def test_long_keyword_reelides_on_font_and_dpr_change(self):
  word='abcdefghijklmnopqrstuvwxyz'*10;self.card._add_keyword(word);app.processEvents()
  chip,button=self.button(0);label=chip.findChild(QLabel);old=label.text()
  font=label.font();font.setPixelSize(28);label.setFont(font);app.processEvents()
  expected=label.fontMetrics().elidedText(word,Qt.TextElideMode.ElideRight,150)
  self.assertNotEqual(old,expected);self.assertEqual(label.text(),expected)
  self.assertLessEqual(label.fontMetrics().horizontalAdvance(label.text()),150)
  dpr_event=getattr(QEvent.Type,'DevicePixelRatioChange',None)
  if dpr_event is not None:
   QCoreApplication.sendEvent(label,QEvent(dpr_event));app.processEvents();self.assertEqual(label.text(),expected)
  self.card.resize(280,500);self.card.layout().activate();app.processEvents()
  self.assertEqual(label.toolTip(),word);self.assertEqual(label.accessibleName(),word)
  self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],[word])
 def test_focus_link_count_grows_linearly(self):
  original=QWidget.setTabOrder;calls=[]
  def count(first,second):calls.append((first,second));return original(first,second)
  with patch.object(QWidget,'setTabOrder',side_effect=count):
   self.card.setConfig({'keyword_handoff':{'keywords':[f'fake-{i}' for i in range(100)]}})
  self.assertEqual(len(calls),200)
  self.assertEqual(len(self.card.getConfig()['keyword_handoff']['keywords']),100)
 def test_keyword_limit_warns_before_saving_and_updates_after_removal(self):
  words=[f'fake-{i}' for i in range(201)]
  self.card.setConfig({'keyword_handoff':{'keywords':words}})
  self.assertIn('前 200 个',self.card.draft_limit_note.text())
  self.assertEqual(self.card.getConfig()['keyword_handoff']['keywords'],words)
  self.card._remove(words[0])
  self.assertTrue(self.card.draft_limit_note.isHidden())
if __name__=='__main__':unittest.main(verbosity=2)
'''

class KeywordHandoffIsolatedTests(unittest.TestCase):
    def test_keyword_row_lifecycle_at_supported_scales(self):
        source = Path(__file__).resolve().parents[1] / "ui" / "onedesk_settings_cards.py"
        with tempfile.TemporaryDirectory(prefix="keyword-qt-test-") as tmp:
            root = Path(tmp)
            (root / "ui").mkdir()
            shutil.copy2(source, root / "ui" / "onedesk_settings_cards.py")
            shutil.copy2(source.parents[1] / "core" / "reception_settings.py", root / "reception_settings.py")
            script = root / "run_keyword_tests.py"
            script.write_text(_RUNNER, encoding="utf-8")
            env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "COMSPEC")
                   if key in os.environ}
            env.update({"QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1",
                        "PYTHONDONTWRITEBYTECODE": "1"})
            for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP",
                        "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                env[key] = str(root)
            for scale in ("1", "1.5"):
                with self.subTest(scale=scale):
                    env["QT_SCALE_FACTOR"] = scale
                    result = subprocess.run([sys.executable, str(script)], cwd=root,
                                            env=env, capture_output=True, text=True,
                                            encoding="utf-8", errors="replace", timeout=45)
                    self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
                    self.assertIn("Ran 19 tests", result.stderr)

if __name__ == "__main__":
    unittest.main()
