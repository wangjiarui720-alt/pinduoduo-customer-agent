"""Global fallback settings layout regression, in a disposable Qt child process."""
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
from PyQt6.QtCore import pyqtSignal
class QuotaPurchaseFixture(QWidget):
 contact_requested=pyqtSignal()
class OrdersFixture(QWidget):
 pay_requested=pyqtSignal(str)
cards.QuotaPurchaseCard=QuotaPurchaseFixture
cards.MyOrdersCard=OrdersFixture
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
from PyQt6.QtWidgets import QLineEdit,QAbstractButton,QLabel,QComboBox,QTextEdit
from PyQt6.QtTest import QTest

ui.show_settings_section(5);settle();scroll=ui._settings_scroll
scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);settle()
cards=ui._section_pages[5][3];assert cards==(ui.global_fallback_card,)
assert ui.llm_fallback_config_card in ui._section_pages[ui._section_index('更多功能')][3]

def assert_card_geometry():
 assert scroll.horizontalScrollBar().maximum()==0,(scroll.viewport().width(),scroll.widget().width(),scroll.horizontalScrollBar().maximum())
 for card in cards:
  scroll.ensureWidgetVisible(card,0,0);settle()
  for child in card.findChildren(QWidget):
   if child.isVisible() and isinstance(child,(QLabel,QLineEdit,QAbstractButton,QComboBox,QTextEdit)):
    p=child.mapTo(scroll.viewport(),QPoint(0,0))
    assert p.x()>=-1,(type(card).__name__,type(child).__name__,p.x())
    assert p.x()+child.width()<=scroll.viewport().width()+1,(type(card).__name__,type(child).__name__,p.x(),child.width(),scroll.viewport().width())
    if isinstance(child,QLabel) and child.wordWrap() and child.heightForWidth(child.width())>0:
     assert child.height()+1>=child.heightForWidth(child.width()),(type(card).__name__,child.text())

fallback=ui.global_fallback_card;llm=ui.llm_fallback_config_card
saved_status=fallback.saved_status.text()
fallback.set_save_feedback('已保存全局兜底。')
fallback.delay_edit.setText('45')
assert not fallback.save_feedback.text() and fallback.save_feedback.isHidden()
assert fallback.saved_status.text()==saved_status
fallback.set_save_feedback('已保存全局兜底。')
fallback.ai_switch.setChecked(not fallback.ai_switch.isChecked())
assert not fallback.save_feedback.text() and fallback.save_feedback.isHidden()
# Reference layout: the enable strip is pale and both switches follow their
# labels. Scope warnings remain visible and no configuration is saved here.
from PyQt6.QtCore import QRect
panel=fallback.findChild(QWidget,'globalFallbackEnablePanel')
assert panel is not None
assert 'background-color: #FFFFFF' in scroll.widget().styleSheet()
assert 'background-color: transparent' in ui._page_scrolls[3].widget().styleSheet()
before_config=u.config.config_path.read_bytes()
for width in (300,1200):
 shell.resize(width,700);settle();scroll.ensureWidgetVisible(panel);settle()
 label=next(x for x in panel.findChildren(QLabel) if x.text()=='启用全局兜底')
 title_rect=QRect(label.mapTo(fallback,QPoint()),label.size())
 switch_rect=QRect(fallback.enable_switch.mapTo(fallback,QPoint()),fallback.enable_switch.size())
 ai_label=next(x for x in fallback.findChildren(QLabel) if x.text()=='AI 兜底偏好（仅保存）')
 ai_rect=QRect(ai_label.mapTo(fallback,QPoint()),ai_label.size())
 ai_switch_rect=QRect(fallback.ai_switch.mapTo(fallback,QPoint()),fallback.ai_switch.size())
 delay_heading=next(x for x in fallback.findChildren(QLabel) if x.text()=='兜底回复时间')
 delay_description=next(x for x in fallback.findChildren(QLabel) if x.text()=='未答等待')
 heading_rect=QRect(delay_heading.mapTo(fallback,QPoint()),delay_heading.size())
 description_rect=QRect(delay_description.mapTo(fallback,QPoint()),delay_description.size())
 assert heading_rect.bottom()<description_rect.top(),(width,heading_rect,description_rect)
 assert title_rect.right()<switch_rect.left(),(width,title_rect,switch_rect)
 assert ai_rect.right()<ai_switch_rect.left(),(width,ai_rect,ai_switch_rect)
 assert fallback.enable_switch.indicator.accessibleName()=='启用全局兜底回复'
 assert fallback.ai_switch.indicator.accessibleName()=='AI 兜底偏好（仅保存）'
 image=panel.grab();dpr=image.devicePixelRatioF();image=image.toImage()
 assert image.pixelColor(int(5*dpr),int(panel.height()/2*dpr)).name()=='#f2f5f9'
 assert any('缺少单店超时话术时' in x.text() and '全局等待时长和固定话术' in x.text()
            for x in panel.findChildren(QLabel))
assert u.config.config_path.read_bytes()==before_config
# Missing-field status must remain visible and complete even at narrow width.
llm.setConfig({'request_timeout_seconds':20,'fallback':{'enabled':True,'api_base':'https://example.invalid','api_key':'','model_name':'','timeout_seconds':25}})
ui.open_settings_section('更多功能')
settle();assert llm.fallback_warning.isVisible() and len(llm.missing_fallback_fields())==2
for width in (300,1200,300):
 shell.resize(width,700);settle();assert llm.fallback_warning.isVisible()
ui.show_settings_section(5);settle()
for width in (300,1200,300):
 shell.resize(width,700);settle();assert_card_geometry()
 # Normal width preserves a single row; narrow must flow onto additional rows.
 start=fallback.start_edit.mapTo(fallback,QPoint(0,0));end=fallback.end_edit.mapTo(fallback,QPoint(0,0))
 if width==1200: assert start.y()==end.y(),(start.y(),end.y())
 else: assert start.y()<end.y(),(start.y(),end.y())

ui.auto_reply_mark_card.setConfig({'auto_reply_marker':{'enabled':'false','text':17}})
assert ui.auto_reply_mark_card.getConfig()=={'auto_reply_marker':{'enabled':False,'text':''}}
marker=ui.auto_reply_mark_card
saved_marker=marker.saved_status.text()
marker.set_save_feedback('已保存标识。')
marker.marker_edit.setText('客服助手')
assert marker.save_feedback.isHidden() and marker.saved_status.text()==saved_marker
marker.set_save_feedback('已保存标识。')
marker.enable_switch.setChecked(True)
assert marker.save_feedback.isHidden() and marker.saved_status.text()==saved_marker
ui.reply_time_card.setConfig({'reply_time':{'normal':True,'first':99}})
assert ui.reply_time_card.getConfig()=={'reply_time':{'normal':3,'first':2}}
ui.human_coop_card.setConfig({'human_coop':{'enabled':'false','wait':1}})
assert ui.human_coop_card.getConfig()=={'human_coop':{'enabled':True,'wait':30}}
ui.handoff_notify_card.setConfig({'handoff_notify':{'voice_enabled':'false','order_note_enabled':1}})
assert ui.handoff_notify_card.getConfig()=={'handoff_notify':{'voice_enabled':False,'order_note_enabled':False}}
notify=ui.handoff_notify_card
notify.set_saved_status({'handoff_notify':{'voice_enabled':False,'order_note_enabled':False}})
notify.voice_switch.setChecked(True);notify.note_switch.setChecked(True)
assert '将保存为开启' in notify.voice_draft_status.text() and '将保存为开启' in notify.note_draft_status.text()
notify.set_saved_status({'handoff_notify':{'voice_enabled':True,'order_note_enabled':False}})
assert notify.voice_draft_status.isHidden() and not notify.note_draft_status.isHidden()
assert '手动生成' in notify.note_saved_status.text()
notify.set_saved_status({'handoff_notify':{'voice_enabled':'false','order_note_enabled':True}})
assert '待核验' in notify.saved_status.text() and '已开启' in notify.note_saved_status.text()
notify.set_saved_status({'handoff_notify':['invalid']})
assert '待核验' in notify.saved_status.text() and '待核验' in notify.note_saved_status.text()
notify.set_save_feedback('复核提示音已保存。');notify.set_note_feedback('备注设置已保存。')
notify.voice_switch.setChecked(False)
assert notify.save_feedback.isHidden() and not notify.note_feedback.isHidden()
notify.note_switch.setChecked(False)
assert notify.note_feedback.isHidden()
fallback.setConfig({'global_fallback':['legacy malformed section']})
assert fallback.getConfig()['global_fallback']=={'enabled':False,'start':'00:00:00','end':'23:59:59','delay':30,'ai_fallback':True,'content':''}
fallback.setConfig({'global_fallback':{'enabled':'false','start':None,'end':[],'delay':True,'ai_fallback':'false','content':17}})
assert fallback.getConfig()['global_fallback']=={'enabled':False,'start':'00:00:00','end':'23:59:59','delay':30,'ai_fallback':True,'content':''}
fallback.setConfig({'global_fallback':{'enabled':True,'start':'01:02:03','end':'21:22:23','delay':73,'ai_fallback':False,'content':'temporary fallback draft'}})
llm.setConfig({'request_timeout_seconds':22,'fallback':{'enabled':True,'api_base':'https://example.invalid','api_key':'fake-key','model_name':'fake-model','timeout_seconds':25}})
settle();assert not llm.fallback_warning.isVisible() and not llm.missing_fallback_fields()
expected_fallback=fallback.getConfig();expected_llm=llm.getConfig()
scroll.ensureWidgetVisible(fallback.enable_switch);fallback.enable_switch.indicator.setFocus();settle()
assert fallback.enable_switch.indicator.hasFocus()
QTest.keyClick(fallback.enable_switch.indicator,Qt.Key.Key_Tab);settle()
assert fallback.delay_edit.hasFocus(),type(app.focusWidget()).__name__
shell.resize(320, 420);settle()
fallback.delay_edit.setFocus();settle()
scroll.verticalScrollBar().setValue(0);settle()
fallback.save_button.setFocus(Qt.FocusReason.OtherFocusReason);settle()
save_top=fallback.save_button.mapTo(scroll.viewport(),QPoint(0,0))
assert scroll.viewport().rect().contains(save_top + fallback.save_button.rect().bottomRight())
shell.resize(320, 700);settle()
scroll.ensureWidgetVisible(fallback.delay_edit);fallback.delay_edit.setFocus();settle();assert fallback.delay_edit.hasFocus()
for width in (300,1200,300,1200):
 shell.resize(width,700);settle();assert fallback.delay_edit.hasFocus() and fallback.delay_edit.text()=='73'
scroll.ensureWidgetVisible(fallback.start_edit);fallback.start_edit.setFocus();settle();assert fallback.start_edit.hasFocus()
QTest.keyClick(fallback.start_edit,Qt.Key.Key_Tab);settle();assert fallback.end_edit.hasFocus(),type(app.focusWidget()).__name__
QTest.keyClick(fallback.end_edit,Qt.Key.Key_Tab);settle();assert fallback.ai_switch.indicator.hasFocus(),type(app.focusWidget()).__name__
fallback.delay_edit.setFocus();settle()
QTest.keyClick(fallback.delay_edit,Qt.Key.Key_Tab);settle()
assert fallback.content_edit.hasFocus(),type(app.focusWidget()).__name__
QTest.keyClick(fallback.content_edit,Qt.Key.Key_Tab);settle()
assert fallback.save_button.hasFocus(),type(app.focusWidget()).__name__
QTest.keyClick(fallback.save_button,Qt.Key.Key_Tab);settle()
assert fallback.start_edit.hasFocus(),type(app.focusWidget()).__name__
assert fallback.content_edit.y() < fallback.save_button.y()
assert fallback.save_button.y() < fallback.start_edit.mapTo(fallback, QPoint(0,0)).y()
ui.show_settings_section(4);settle();ui.show_settings_section(5);settle()
assert fallback.getConfig()==expected_fallback and llm.getConfig()==expected_llm
ui.open_settings_section('更多功能');settle()
assert not llm.fallback_warning.isVisible()
llm.fallback_api_key_edit.clear();settle();assert llm.fallback_warning.isVisible() and len(llm.missing_fallback_fields())==1

# Saving this page uses the real configuration writer, with other tabs still in draft.
original=copy.deepcopy(BASE)
original['llm']['api_key']=''
original['global_fallback']['compatible_metadata']='keep'
path=pathlib.Path(tmp.name)/'fallback-real.json'
path.write_text(json.dumps(original,ensure_ascii=False),encoding='utf8')
real=config_ns['Config'](path,auto_create=False)
u.config=real
ui.loadConfig();assert ui._settings_load_ok
ui.show_settings_section(5);settle()
assert '60 秒' in fallback.saved_status.text()
ui.human_coop_card.wait_edit.setText('77')
other_baseline=ui._settings_parity_fingerprints[('human_coop','wait')]
ui.keyword_handoff_card.add_edit.setText('uncommitted keyword draft')
ui.llm_config_card.model_name_edit.setText('uncommitted model draft')
fallback.delay_edit.setText('75')
scroll.ensureWidgetVisible(fallback.save_button);settle()
with patch.object(ui.scene_prompt_config_card,'savePrompts') as prompts:
 QTest.mouseClick(fallback.save_button,Qt.MouseButton.LeftButton);settle()
 prompts.assert_not_called()
saved=json.loads(path.read_text(encoding='utf8'))
expected=copy.deepcopy(original);expected['global_fallback']['delay']=75
assert saved==expected
from core.reception_settings import global_fallback
assert global_fallback(real)['delay']==75
assert global_fallback(real)['content']==original['global_fallback']['content'].strip()
assert '75 秒' in fallback.saved_status.text() and '已保存并核对' in fallback.save_feedback.text()
assert '已保存并核对' in fallback.save_button.accessibleDescription()
assert ui.human_coop_card.wait_edit.text()=='77'
assert ui._settings_parity_fingerprints[('human_coop','wait')]==other_baseline
assert ui.keyword_handoff_card.add_edit.text()=='uncommitted keyword draft'
assert ui.llm_config_card.model_name_edit.text()=='uncommitted model draft'

# Existing normalization and truncation rules are visible before the save.
fallback.delay_edit.setText('75.5');settle()
assert fallback.delay_hint.isVisible() and '75 秒' in fallback.delay_hint.text()
fallback.save_button.click();settle()
assert real.get('global_fallback.delay')==75 and fallback.delay_edit.text()=='75.5'
fallback.delay_edit.setText('75');fallback.content_edit.setPlainText('x'*501)
assert '前 500' in fallback.content_count.text()
assert fallback.content_edit.accessibleDescription()==fallback.content_count.text()
fallback.save_button.click();settle()
assert len(real.get('global_fallback.content'))==501 and '前 500' in fallback.saved_status.text()
fallback.content_edit.setPlainText('   ')
assert '填写并保存固定回复后可用' in fallback.content_count.text()
fallback.enable_switch.setChecked(False)
assert '填写并保存固定回复后可用' not in fallback.content_count.text()
fallback.enable_switch.setChecked(True)
assert '填写并保存固定回复后可用' in fallback.content_edit.accessibleDescription()
fallback.content_edit.clear();fallback.save_button.click();settle()
assert real.get('global_fallback.content')=='' and '填写并保存固定回复后可用' in fallback.saved_status.text()
fallback.content_edit.setPlainText('FAKE');fallback.save_button.click();settle()
before=path.read_bytes()

# A silent disk failure restores the confirmed runtime snapshot and preserves the draft.
fallback.delay_edit.setText('76')
with patch.object(real,'save',return_value=False):
 fallback.save_button.click();settle()
assert path.read_bytes()==before and real.get('global_fallback.delay')==75
assert global_fallback(real)['delay']==75
assert fallback.delay_edit.text()=='76' and '已读回原设置' in fallback.save_feedback.text()
assert '已读回原设置' in fallback.save_button.accessibleDescription()
fallback.delay_edit.setText('077')
assert '已读回原设置' not in fallback.save_button.accessibleDescription()
fallback.delay_edit.setText('76')
assert ui._settings_load_ok
fallback.save_button.click();settle()
assert real.get('global_fallback.delay')==76 and '76 秒' in fallback.saved_status.text()
assert global_fallback(real)['delay']==76

# A later external save invalidates the older page snapshot without erasing its input.
external=json.loads(path.read_text(encoding='utf8'));external['global_fallback']['delay']=81
path.write_text(json.dumps(external,ensure_ascii=False),encoding='utf8');real.reload()
fallback.delay_edit.setText('82')
with patch.object(real,'update',wraps=real.update) as update:
 fallback.save_button.click();settle()
 update.assert_not_called()
assert real.get('global_fallback.delay')==81 and fallback.delay_edit.text()=='82'
assert '待核验' in fallback.saved_status.text()
assert all(text in fallback.save_feedback.text() for text in ('另行记录当前输入', '「取消」', '重读配置'))
shell.close();shell.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
print('GLOBAL_FALLBACK_NARROW_OK',flush=True)
'''

class GlobalFallbackNarrowIsolated(unittest.TestCase):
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
            shutil.copy2(source / "core" / "reception_settings.py", root / "core" / "reception_settings.py")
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
                    self.assertIn("GLOBAL_FALLBACK_NARROW_OK", result.stdout)

if __name__ == "__main__":
    unittest.main()
