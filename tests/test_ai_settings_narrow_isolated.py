"""AI settings page layout regression, in a disposable Qt child process."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = r'''
import asyncio, copy, importlib.util, json, os, pathlib, platform, socket, sqlite3, subprocess, sys, tempfile, threading, types, unittest
from unittest.mock import patch
ROOT=pathlib.Path(os.environ.get('CODEX_PROJECT_ROOT', r'F:\文档\ChatGPT\多多智能客服\pinduoduo-customer-agent'))
CANDIDATE=pathlib.Path(os.environ.get('CODEX_SETTINGS_CANDIDATE', r'C:\Users\Administrator\AppData\Local\Temp\codex-settings-review-candidate.py'))
tmp=tempfile.TemporaryDirectory(prefix='codex-settings-independent-')
os.environ['QT_QPA_PLATFORM']='offscreen'
for name in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP'):os.environ[name]=tmp.name
platform.release=lambda:'10'
def block(*a,**k):raise AssertionError('network/database/process blocked by test')
socket.socket.connect=block;socket.socket.connect_ex=block;socket.create_connection=block;socket.getaddrinfo=block;sqlite3.connect=block
subprocess.Popen=block
from PyQt6.QtWidgets import QApplication,QWidget
from PyQt6.QtGui import QFont
from PyQt6.QtCore import QCoreApplication,QEvent,QPoint
from PyQt6.QtNetwork import QNetworkAccessManager
QNetworkAccessManager.get=block;QNetworkAccessManager.post=block;QNetworkAccessManager.put=block;QNetworkAccessManager.deleteResource=block;QNetworkAccessManager.head=block;QNetworkAccessManager.sendCustomRequest=block
app=QApplication.instance() or QApplication([])
sys.path.insert(0,str(ROOT))
dark=types.ModuleType('darkdetect');dark.theme=lambda:'Light';sys.modules['darkdetect']=dark
core=types.ModuleType('core');core.__path__=[str(ROOT/'core')];sys.modules['core']=core
quota=types.ModuleType('core.quota_client');quota.quota_client=lambda:None;sys.modules['core.quota_client']=quota
utils=types.ModuleType('utils');utils.__path__=[];sys.modules['utils']=utils
logmod=types.ModuleType('utils.logger_loguru');logmod.get_logger=lambda *_:types.SimpleNamespace(info=lambda *a:None,error=lambda *a:None);sys.modules['utils.logger_loguru']=logmod
runtime=types.ModuleType('utils.runtime_path');runtime.get_resource_path=lambda *a:pathlib.Path(tmp.name).joinpath(*a);sys.modules['utils.runtime_path']=runtime
cfg=types.ModuleType('config');cfg.config_base={};sys.modules['config']=cfg
class FakeConfig:
 def __init__(self,data):
  self._lock=threading.RLock();self.data=copy.deepcopy(data);self.saved=None;self.fail_get=None;self.fail_save=False
  self.config_path=pathlib.Path(tmp.name)/('fake-config-'+str(id(self))+'.json');self.sync()
 @property
 def _config(self):return self.data
 def sync(self):self.config_path.write_text(json.dumps(self.data,ensure_ascii=False),encoding='utf8')
 def get(self,key,default=None):
  if key==self.fail_get:raise IOError('fake read failure')
  val=self.data
  for part in key.split('.'):
   if not isinstance(val,dict) or part not in val:return default
   val=val[part]
  return val
 def update(self,data,save=False):
  if self.fail_save:raise IOError('fake write failure')
  def merge(old,new):
   result=old.copy()
   for k,v in new.items():result[k]=merge(result[k],v) if k in result and isinstance(result[k],dict) and isinstance(v,dict) else v
   return result
  self.saved=merge(self.data,data)
  self.data=copy.deepcopy(self.saved);self.sync()
  return self.saved
cfg.config=FakeConfig({})
config_raw=(ROOT/'config.py').read_text(encoding='utf8').partition('\nconfig = Config()\n')[0]
config_ns={'__name__':'fake_config_class_only'};exec(compile(config_raw,'fake_config.py','exec'),config_ns)
cfg.ConfigModel=config_ns['ConfigModel']
import ui.onedesk_settings_cards as cards
cards._fleet_store_states=lambda:[]
for name in ('QuotaPurchaseCard','MyOrdersCard'):setattr(cards,name,QWidget)
mem=types.ModuleType('ui.membership_panel');mem.MembershipAccountCard=QWidget;sys.modules['ui.membership_panel']=mem
profile=types.ModuleType('ui.setting_profile_cards');profile.PasswordChangeCard=QWidget;profile.UserProfileCard=QWidget;sys.modules['ui.setting_profile_cards']=profile
s=importlib.util.spec_from_file_location('setting_under_test',CANDIDATE);u=importlib.util.module_from_spec(s);s.loader.exec_module(u)
u.ScenePromptConfigCard.loadPrompts=lambda self:None
u.ScenePromptConfigCard.validatePrompts=lambda self:True
u.ScenePromptConfigCard.savePrompts=lambda self:None
u.InfoBar.success=lambda **k:None
u.QMessageBox.warning=lambda *a,**k:None;u.QMessageBox.critical=lambda *a,**k:None
BASE={'llm':{'api_key':'fake','model_name':'fake'},'shipping_policy':{'origin':'fake','dispatch_hours':48,'presale_rule':'fake','carrier':'fake'},
'cross_shop_notice':{'mode':'realtime'},'auto_reply_marker':{'enabled':True,'text':'AI'},'reply_time':{'normal':1,'first':1},'human_coop':{'enabled':False,'wait':66},'keyword_handoff':{'keywords':['alpha','beta']},'handoff_notify':{'voice_enabled':True,'order_note_enabled':True},'global_fallback':{'enabled':True,'start':'01:00:00','end':'22:00:00','delay':60,'ai_fallback':False,'content':'FAKE'}}
KEYS=('cross_shop_notice','auto_reply_marker','reply_time','human_coop','keyword_handoff','handoff_notify','global_fallback')

from PyQt6.QtGui import QFontDatabase
from PyQt6.QtWidgets import QLabel,QVBoxLayout,QPushButton
from ui.theme import apply_theme
font_id=QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
if font_id >= 0: app.setFont(QFont('Microsoft YaHei UI',10))
BASE['keyword_handoff']={'keywords':['人工','转人工','客服','投诉','差评','举报','平台介入']}
BASE['business_hours']={'start':'09:00','enforce':True}
BASE['prompt']={'instructions':['假数据：请以实际商品信息为准']}
BASE['shipping_policy']={'origin':'示例地','dispatch_hours':48,'presale_rule':'示例规则','carrier':'示例快递'}
u.config=FakeConfig(BASE)
shell=QWidget();shell.setObjectName('fakeShell');apply_theme(shell);shell.setAttribute(u.Qt.WidgetAttribute.WA_StyledBackground,True);shell.setStyleSheet(shell.styleSheet()+'\nQWidget#fakeShell { background: #F3F7FC; }');shell_layout=QVBoxLayout(shell);shell_layout.setContentsMargins(0,0,0,0)
ui=u.SettingUI(shell);shell_layout.addWidget(ui);shell.resize(int(os.environ['PREVIEW_W']),int(os.environ['PREVIEW_H']));ui.cache_manage_card._dir_value.setText('C:/示例/运行数据');shell.show();app.processEvents()
assert ui._settings_load_ok
def settle():
 for _ in range(5):app.processEvents()

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QLineEdit,QAbstractButton,QLabel
from PyQt6.QtTest import QTest
ui.show_settings_section(4);settle();scroll=ui._settings_scroll
scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);settle()
assert len(ui._section_pages[4][3]) == 8

def assert_card_geometry():
 assert scroll.horizontalScrollBar().maximum()==0,(scroll.viewport().width(),scroll.widget().width(),scroll.horizontalScrollBar().maximum())
 for card in ui._section_pages[4][3]:
  scroll.ensureWidgetVisible(card,0,0);settle()
  for child in card.findChildren(QWidget):
   if child.isVisible() and isinstance(child,(QLabel,QLineEdit,QAbstractButton)):
    point=child.mapTo(scroll.viewport(),QPoint(0,0))
    assert point.x() >= -1,(type(card).__name__,type(child).__name__,point.x())
    assert point.x()+child.width() <= scroll.viewport().width()+1,(type(card).__name__,type(child).__name__,point.x(),child.width(),scroll.viewport().width())
    if isinstance(child,QLabel) and child.wordWrap() and child.heightForWidth(child.width()) > 0:
     assert child.height()+1 >= child.heightForWidth(child.width()),(type(card).__name__,child.text())

# Check narrow, normal and restored widths, in this order.
for width in (300,1200,300):
 shell.resize(width,700);settle();assert_card_geometry()

llm=ui.llm_config_card; prompt=ui.prompt_config_card; keywords=ui.keyword_handoff_card; human=ui.human_coop_card; handoff=ui.handoff_notify_card
llm.setConfig({'api_base':'https://example.invalid/v1','api_key':'fake-key','model_name':'fake-model'})
prompt.setConfig({'instructions':['fake rule 1','fake rule 2']})
keywords.add_edit.setText('unfinished keyword')
handoff.setConfig({'handoff_notify':{'voice_enabled':False,'order_note_enabled':True}})
human.wait_edit.setText('77')
expected_llm=llm.getConfig();expected_prompt=prompt.getConfig();expected_keywords=keywords.getConfig();expected_handoff=handoff.getConfig()
scroll.ensureWidgetVisible(human.wait_edit);human.wait_edit.setFocus();settle();assert human.wait_edit.hasFocus()
for width in (300,1200,300,1200):
 shell.resize(width,700);settle()
 assert human.wait_edit.hasFocus() and human.wait_edit.text()=='77'
# Human cooperation switch appears beside its heading; wait field remains below.
from PyQt6.QtWidgets import QLabel
from PyQt6.QtCore import QRect
heading_human=next((label for label in human.findChildren(QLabel) if label.text()=='人机协作'),None)
assert heading_human is not None
saved_human=human.getConfig()
for width in (300,1200):
 shell.resize(width,700);settle()
 rect_title=QRect(heading_human.mapTo(human,QPoint()),heading_human.size()); rect_switch=QRect(human.enable_switch.mapTo(human,QPoint()),human.enable_switch.size()); rect_wait=QRect(human.wait_edit.mapTo(human,QPoint()),human.wait_edit.size())
 assert abs(rect_title.center().y()-rect_switch.center().y())<=2,(width,rect_title,rect_switch)
 assert rect_title.right()<rect_switch.left(),(width,rect_title,rect_switch)
 assert rect_switch.bottom()<rect_wait.top(),(width,rect_switch,rect_wait)
 assert human.rect().contains(rect_switch) and human.rect().contains(rect_wait)
 assert human.getConfig()==saved_human
shell.resize(300,700);settle()
# Tab order inside the card remains switch then input.
scroll.ensureWidgetVisible(human.enable_switch);human.enable_switch.indicator.setFocus();settle();assert human.enable_switch.indicator.hasFocus()
QTest.keyClick(human.enable_switch.indicator,Qt.Key.Key_Tab);settle();assert human.wait_edit.hasFocus()
# Tab through the two model fields, including the password field.
scroll.ensureWidgetVisible(llm.api_base_edit);llm.api_base_edit.setFocus();settle();assert llm.api_base_edit.hasFocus()
QTest.keyClick(llm.api_base_edit,Qt.Key.Key_Tab);settle();assert llm.api_key_edit.hasFocus(),type(app.focusWidget()).__name__
ui.show_settings_section(3);settle();ui.show_settings_section(4);settle()
assert llm.getConfig()==expected_llm and prompt.getConfig()==expected_prompt
assert keywords.getConfig()==expected_keywords and keywords.add_edit.text()=='unfinished keyword'
assert handoff.getConfig()==expected_handoff and human.getConfig()['human_coop']['wait']==77
# Match reference order without rebuilding any existing settings card.
from PyQt6.QtWidgets import QLabel
from PyQt6.QtCore import Qt
container=ui._page_scrolls[4].widget()
heading=container.findChild(QLabel,'aiSettingsHeading')
assert heading is not None
other_layout=ui._page_scrolls[3].widget().layout()
assert other_layout.itemAt(0).widget() is ui.cache_manage_card
for width in (300,1200):
 shell.resize(width,700);settle()
 def y(w): return w.mapTo(container,QPoint(0,0)).y()
 assert y(ui.auto_reply_mark_card)+ui.auto_reply_mark_card.height() <= y(heading)
 assert y(heading)+heading.height() <= y(ui.reply_time_card)
# Normal keyboard focus traverses marker input, save and delay controls.
scroll.ensureWidgetVisible(ui.auto_reply_mark_card.marker_edit);ui.auto_reply_mark_card.marker_edit.setFocus();settle()
assert ui.auto_reply_mark_card.marker_edit.hasFocus()
QTest.keyClick(ui.auto_reply_mark_card.marker_edit,Qt.Key.Key_Tab);settle()
assert ui.auto_reply_mark_card.save_btn.hasFocus(),type(app.focusWidget()).__name__
QTest.keyClick(ui.auto_reply_mark_card.save_btn,Qt.Key.Key_Tab);settle()
assert ui.reply_time_card.normal_edit.hasFocus(),type(app.focusWidget()).__name__
ui._settings_nav_buttons[4].setFocus();settle()
assert keywords.add_edit.text()=='unfinished keyword' and human.wait_edit.text()=='77'
# AI settings alone use the white, divided visual treatment. Sample the
# painted widget at device-pixel-aware coordinates, clear of its controls.
from qfluentwidgets import CardWidget
for width in (300, 1200):
 shell.resize(width,700);settle()
 for card,color in ((ui.auto_reply_mark_card,"#f2f5f9"),
                    (ui.reply_time_card,"#ffffff"),
                    (ui.human_coop_card,"#ffffff"),
                    (ui.keyword_handoff_card,"#ffffff"),
                    (ui.handoff_notify_card,"#ffffff")):
  image=card.grab();dpr=image.devicePixelRatioF();image=image.toImage()
  actual=image.pixelColor(int((card.width()-12)*dpr),int(12*dpr)).name()
  assert actual==color,(width,type(card).__name__,actual,color)
assert "background-color: #FFFFFF" in ui._page_scrolls[4].widget().styleSheet()
assert "background-color: transparent" in ui._page_scrolls[3].widget().styleSheet()
assert type(ui.cross_shop_notice_card).paintEvent is CardWidget.paintEvent
shell.resize(900,700);settle()
scroll.verticalScrollBar().setValue(scroll.verticalScrollBar().maximum()//2);settle()
pos=scroll.verticalScrollBar().value()
assert pos>0
config_before=u.config.config_path.read_bytes()
ui.show_settings_section(3);settle();ui.show_settings_section(4);settle()
assert scroll.verticalScrollBar().value()==pos,(pos,scroll.verticalScrollBar().value())
assert keywords.add_edit.text()=="unfinished keyword" and human.wait_edit.text()=="77"
assert u.config.config_path.read_bytes()==config_before
# A focused field on the page must not pull a previously scrolled position
# back into view after a programmatic round trip to another section.
human.wait_edit.setFocus();settle()
assert human.wait_edit.hasFocus()
scroll.verticalScrollBar().setValue(0);settle()
assert scroll.verticalScrollBar().value()==0
ui.show_settings_section(3);settle();ui.show_settings_section(4);settle()
assert scroll.verticalScrollBar().value()==0,scroll.verticalScrollBar().value()
assert human.wait_edit.text()=="77" and u.config.config_path.read_bytes()==config_before
shell.close();shell.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
print('AI_SETTINGS_NARROW_OK',flush=True)
'''

class AISettingsNarrowIsolated(unittest.TestCase):
    def test_page_at_supported_scales(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="ai-settings-layout-") as temp:
            root = Path(temp)
            (root / "ui").mkdir()
            (root / "core").mkdir()
            (root / "ui" / "__init__.py").write_text("", encoding="utf8")
            for name in ("theme.py", "setting_ui.py", "onedesk_settings_cards.py"):
                shutil.copy2(source / "ui" / name, root / "ui" / name)
            shutil.copy2(source / "config.py", root / "config.py")
            shutil.copy2(source / "core" / "reception_business_hours.py", root / "core" / "reception_business_hours.py")
            script = root / "runner.py"
            script.write_text(_RUNNER, encoding="utf8")
            env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "COMSPEC") if key in os.environ}
            env.update({"QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1",
                        "CODEX_PROJECT_ROOT": str(root), "CODEX_SETTINGS_CANDIDATE": str(root / "ui" / "setting_ui.py"),
                        "PREVIEW_W": "300", "PREVIEW_H": "700"})
            for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                env[key] = str(root)
            for scale in ("1", "1.5"):
                with self.subTest(scale=scale):
                    env["QT_SCALE_FACTOR"] = scale
                    result = subprocess.run([sys.executable, str(script)], cwd=root, env=env, capture_output=True,
                                            text=True, encoding="utf8", errors="replace", timeout=60)
                    self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
                    self.assertIn("AI_SETTINGS_NARROW_OK", result.stdout)

if __name__ == "__main__":
    unittest.main()
