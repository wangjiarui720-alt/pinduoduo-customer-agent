"""Verify model tests and fractional timeouts with an isolated configuration."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = r'''import asyncio, copy, importlib.util, json, os, pathlib, platform, socket, sqlite3, subprocess, sys, tempfile, threading, types, unittest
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
from PyQt6.QtCore import QCoreApplication,QEvent
from PyQt6.QtTest import QTest
from PyQt6.QtNetwork import QNetworkAccessManager
QNetworkAccessManager.get=block;QNetworkAccessManager.post=block;QNetworkAccessManager.put=block;QNetworkAccessManager.deleteResource=block;QNetworkAccessManager.head=block;QNetworkAccessManager.sendCustomRequest=block
app=QApplication.instance() or QApplication([])
sys.path.insert(0,str(ROOT))
dark=types.ModuleType('darkdetect');dark.theme=lambda:'Light';sys.modules['darkdetect']=dark
core=types.ModuleType('core');core.__path__=[];sys.modules['core']=core
quota=types.ModuleType('core.quota_client');quota.quota_client=lambda:None;sys.modules['core.quota_client']=quota
utils=types.ModuleType('utils');utils.__path__=[];sys.modules['utils']=utils
logmod=types.ModuleType('utils.logger_loguru');logmod.get_logger=lambda *_:types.SimpleNamespace(info=lambda *a:None,error=lambda *a:None);sys.modules['utils.logger_loguru']=logmod
runtime=types.ModuleType('utils.runtime_path');runtime.get_resource_path=lambda *a:pathlib.Path(tmp.name).joinpath(*a);sys.modules['utils.runtime_path']=runtime
theme=types.ModuleType('ui.theme');theme.preferred_font=lambda *a,**k:QFont();theme.TOKENS=types.SimpleNamespace(muted='#66758A',deep_sea='#102A43',mist='#F3F7FC',online='#197A67',mist_blue='#E8F1FB',danger='#9A6414');sys.modules['ui.theme']=theme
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
for name in ('CacheManageCard','NetworkDiagnosticsCard'):setattr(cards,name,QWidget)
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
class ResetRealConfigRegression(unittest.TestCase):
 def setUp(self):
  self.path=pathlib.Path(tmp.name)/('config-real-'+str(id(self))+'.json')
  self.original=copy.deepcopy(BASE);self.original['llm']['api_key']='FAKE_KEY';self.original['llm']['request_timeout_seconds']=21.5
  self.original['JEV']={'opaque':'FAKE_JEV'}
  self.path.write_text(json.dumps(self.original),encoding='utf8')
  self.real=config_ns['Config'](self.path,auto_create=False);u.config=self.real
  self.ui=u.SettingUI();self.assertTrue(self.ui._settings_load_ok)
 def tearDown(self):
  self.ui.close();self.ui.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
 def test_timeout_parser_preserves_fractions_and_rejects_nonfinite(self):
  parse=u.LLMFallbackConfigCard._parse_timeout
  for raw,expected in [('21',21),('21.5',21.5),('5.01',5.01),('119.99',119.99),('120.01',120),('4.99',5),('bad',20),('',20),('NaN',20),('Infinity',20),('-Infinity',20),('+inf',20),('x'*20000,20),('9'*20000,20),('0',5),('-10',5),('5',5),('120',120),('1e3',120),(' 21.50 ',21.5)]:
   with self.subTest(raw=raw):self.assertEqual(parse(raw),expected)
  self.assertIs(type(parse('21')),int)
  class BadString:
   def __str__(self):raise RuntimeError('fake')
  self.assertEqual(parse(BadString()),20)
 def test_fractional_main_and_fallback_timeout_independent(self):
  data=copy.deepcopy(self.original);data['llm']['request_timeout_seconds']=20
  data['llm']['fallback']={'enabled':False,'api_base':' fake ','api_key':' fake ','model_name':' fake ','timeout_seconds':30.75,'unknown':'opaque'}
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig()
  self.ui.llm_config_card.timeout_edit.setText('21.5');self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  self.assertEqual(self.real.get('llm.request_timeout_seconds'),21.5);self.assertEqual(self.real.get('llm.fallback'),data['llm']['fallback'])
  self.ui.llm_fallback_config_card.fallback_timeout_edit.setText('99.75');self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  self.assertEqual(self.real.get('llm.request_timeout_seconds'),21.5);self.assertEqual(self.real.get('llm.fallback.timeout_seconds'),99.75)
  for key in ('api_base','api_key','model_name','enabled','unknown'):self.assertEqual(self.real.get('llm.fallback.'+key),data['llm']['fallback'][key])
 def test_invalid_fallback_timeout_defaults_without_rewriting_main_or_other_values(self):
  data=copy.deepcopy(self.original);data['llm']['request_timeout_seconds']=21.5
  data['llm']['fallback']={'enabled':False,'api_base':' fake ','api_key':' fake ','model_name':' fake ','timeout_seconds':30.75}
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig()
  self.ui.llm_fallback_config_card.fallback_timeout_edit.setText('NaN');self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  self.assertEqual(self.real.get('llm.request_timeout_seconds'),21.5);self.assertEqual(self.real.get('llm.fallback.timeout_seconds'),20)
  for key in ('api_base','api_key','model_name','enabled'):self.assertEqual(self.real.get('llm.fallback.'+key),data['llm']['fallback'][key])

 def test_main_save_is_not_blocked_by_another_section_or_fallback_draft(self):
  main, fallback = self.ui.llm_config_card, self.ui.llm_fallback_config_card
  self.ui.keyword_handoff_card.add_edit.setText('unfinished keyword')
  fallback.fallback_enabled_combo.setCurrentIndex(1)
  fallback.fallback_model_name_edit.setText('unfinished-fallback')
  main.api_base_edit.setText('https://main.example.invalid/v1')
  main.model_name_edit.setText('deepseek-chat')
  main.api_key_edit.setText('draft-main-key')
  main.timeout_edit.setText('17.25')
  with patch.object(self.ui.scene_prompt_config_card, 'validatePrompts', return_value=False) as scene:
   self.ui.onSaveConfig()
   self.assertEqual(json.loads(self.path.read_text(encoding='utf8')), self.original)
   main.save_btn.click()
   scene.assert_not_called()
  expected = copy.deepcopy(self.original)
  expected['llm'].update(api_base='https://main.example.invalid/v1',
                         model_name='deepseek-chat', api_key='draft-main-key', request_timeout_seconds=17.25)
  self.assertEqual(json.loads(self.path.read_text(encoding='utf8')), expected)
  self.assertEqual(self.real.get('llm.model_name'), 'deepseek-chat')
  self.assertIn('已保存并核对', main.save_feedback.text())
  self.assertNotIn('draft-main-key', main.saved_status.text() + main.save_feedback.text())
  self.assertEqual(fallback.fallback_model_name_edit.text(), 'unfinished-fallback')
  self.assertTrue(fallback.fallback_changed())
  self.assertEqual(self.ui.keyword_handoff_card.add_edit.text(), 'unfinished keyword')

 def test_fallback_save_keeps_main_missing_and_preserves_legacy_values(self):
  original = copy.deepcopy(self.original)
  del original['llm']['api_key']
  original['llm']['fallback'] = {'enabled': False, 'api_base': ' https://backup.example.invalid/v1 ',
                                 'api_key': 'backup-key', 'model_name': 'backup', 'opaque': 'keep'}
  self.path.write_text(json.dumps(original), encoding='utf8')
  self.real.reload()
  self.ui.loadConfig()
  main, fallback = self.ui.llm_config_card, self.ui.llm_fallback_config_card
  main.model_name_edit.setText('unsaved-main')
  fallback.fallback_enabled_combo.setCurrentIndex(1)
  fallback.fallback_timeout_edit.setText('25.75')
  fallback.save_btn.click()
  expected = copy.deepcopy(original)
  expected['llm']['fallback'].update(enabled=True, timeout_seconds=25.75)
  self.assertEqual(json.loads(self.path.read_text(encoding='utf8')), expected)
  self.assertEqual(self.real.get('llm.fallback.timeout_seconds'), 25.75)
  self.assertEqual(main.model_name_edit.text(), 'unsaved-main')
  self.assertFalse(fallback.fallback_changed())
  self.assertIn('已保存并核对', fallback.save_feedback.text())

 def test_unconfigured_fallback_cannot_be_enabled_and_main_requires_a_key(self):
  before = self.path.read_bytes()
  main, fallback = self.ui.llm_config_card, self.ui.llm_fallback_config_card
  main.api_key_edit.clear()
  fallback.fallback_model_name_edit.setText('backup')
  fallback.fallback_enabled_combo.setCurrentIndex(1)
  with patch.object(self.ui, '_focus_settings_field') as focus, patch.object(self.real, 'update') as update:
   main.save_btn.click()
   focus.assert_called_with(self.ui._section_index('更多功能'), main.api_key_edit)
   fallback.save_btn.click()
   focus.assert_called_with(self.ui._section_index('更多功能'), fallback.fallback_api_key_edit)
   update.assert_not_called()
  self.assertEqual(self.path.read_bytes(), before)
  self.assertIn('API Key', main.save_feedback.text())
  self.assertIn('API Key', fallback.save_feedback.text())

 def test_write_failure_restores_runtime_configuration_and_preserves_model_draft(self):
  before = self.path.read_bytes()
  main = self.ui.llm_config_card
  with patch.object(self.real, 'update', wraps=self.real.update) as update:
   main.save_btn.click()
   update.assert_not_called()
  main.model_name_edit.setText('pending-main')
  with patch.object(self.real, 'save', return_value=False):
   main.save_btn.click()
  self.assertEqual(self.path.read_bytes(), before)
  self.assertEqual(self.real.get('llm.model_name'), self.original['llm']['model_name'])
  self.assertEqual(main.model_name_edit.text(), 'pending-main')
  self.assertIn('已读回原设置', main.save_feedback.text())
  main.save_btn.click()
  self.assertEqual(self.real.get('llm.model_name'), 'pending-main')
  self.assertIn('已保存并核对', main.save_feedback.text())
  main.model_name_edit.setText('later-draft')
  self.assertFalse(main.save_feedback.text())
  self.assertIn('pending-main', main.saved_status.text())
  self.assertEqual(self.real.get('llm.model_name'), 'pending-main')

 def test_models_refuse_overwriting_a_newer_config_and_keep_both_drafts(self):
  main, fallback = self.ui.llm_config_card, self.ui.llm_fallback_config_card
  main.model_name_edit.setText('pending-main')
  fallback.fallback_model_name_edit.setText('pending-fallback')
  latest = copy.deepcopy(self.original)
  latest['llm']['model_name'] = 'externally-saved'
  self.path.write_text(json.dumps(latest), encoding='utf8')
  self.real.reload()
  with patch.object(self.real, 'update') as update:
   main.save_btn.click()
   update.assert_not_called()
  self.assertEqual(json.loads(self.path.read_text(encoding='utf8')), latest)
  self.assertEqual(main.model_name_edit.text(), 'pending-main')
  self.assertEqual(fallback.fallback_model_name_edit.text(), 'pending-fallback')
  feedback = main.save_feedback.text()
  self.assertIn('另行记录当前输入', feedback)
  self.assertIn('「取消」', feedback)
  self.assertIn('重读配置', feedback)
  self.assertIn('待核验', main.saved_status.text())
  self.assertIn('待核验', fallback.saved_status.text())

 def test_model_fields_use_full_width_in_compact_page_and_keep_drafts(self):
  main, fallback = self.ui.llm_config_card, self.ui.llm_fallback_config_card
  main.model_name_edit.setText('pending-main')
  fallback.fallback_model_name_edit.setText('pending-fallback')
  self.ui.set_shell_integrated_navigation(True)
  self.ui.open_settings_section('更多功能')
  self.ui.show()
  for width in (760, 300, 760):
   with self.subTest(width=width):
    self.ui.resize(width, 650)
    QTest.qWait(100)
    self.assertEqual(self.ui._settings_scroll.horizontalScrollBar().maximum(), 0)
    for card, field, draft in ((main, main.model_name_edit, 'pending-main'),
                               (fallback, fallback.fallback_model_name_edit, 'pending-fallback')):
     label = card._model_form.labelForField(field)
     self.assertEqual(field.text(), draft)
     self.assertTrue(card.save_btn.isVisible())
     if width == 300:
      self.assertLess(label.geometry().bottom(), field.geometry().top())
      self.assertGreater(field.width(), card.width() // 2)
     else:
      self.assertGreater(label.geometry().bottom(), field.geometry().top())
      self.assertLess(label.geometry().right(), field.geometry().left())

 def wait_until(self, ready):
  for _ in range(250):
   if ready():return
   QTest.qWait(20)
  self.fail('model check did not finish')

 def test_each_check_uses_its_own_form_values_without_persisting_them(self):
  before=self.path.read_bytes()
  main=self.ui.llm_config_card
  fallback=self.ui.llm_fallback_config_card
  main.setConfig({'api_base':'https://main.example.invalid/v1','api_key':'draft-main','model_name':'main-model',
                  'request_timeout_seconds':19.5})
  fallback.setConfig({'fallback':{'enabled':False,
      'api_base':'https://fallback.example.invalid/v1','api_key':'draft-fallback',
      'model_name':'fallback-model','timeout_seconds':31.25}})
  calls=[]
  probe=types.ModuleType('ui.model_diagnostics')
  def check(**draft):
   calls.append(draft)
   return '已生成样例（42 毫秒）。'
  probe.check_model_generation=check
  with patch.dict(sys.modules,{'ui.model_diagnostics':probe}):
   for card in (main,fallback):
    test=card.generation_check
    test.test_button.click()
    self.wait_until(test.test_button.isEnabled)
    self.assertIn('已生成样例',test.status_label.text())
  self.assertEqual(calls,[
      {'api_base':'https://main.example.invalid/v1','api_key':'draft-main',
       'model_name':'main-model','timeout_seconds':19.5},
      {'api_base':'https://fallback.example.invalid/v1','api_key':'draft-fallback',
       'model_name':'fallback-model','timeout_seconds':31.25},
  ])
  self.assertFalse(fallback.getConfig()['fallback']['enabled'])
  self.assertEqual(self.path.read_bytes(),before)

 def test_editing_then_reverting_timeout_discards_the_in_flight_result(self):
  test=self.ui.llm_config_card.generation_check
  timeout=self.ui.llm_config_card.timeout_edit
  started,release=threading.Event(),threading.Event()
  calls=[]
  probe=types.ModuleType('ui.model_diagnostics')
  def check(**draft):
   calls.append(draft['timeout_seconds'])
   started.set()
   release.wait(5)
   return '已生成样例（42 毫秒）。'
  probe.check_model_generation=check
  with patch.dict(sys.modules,{'ui.model_diagnostics':probe}):
   try:
    test.test_button.click()
    self.wait_until(started.is_set)
    self.assertFalse(test.test_button.isEnabled())
    test.test_button.click()
    timeout.setText('22')
    timeout.setText('21.5')
    self.assertIn('参数已修改',test.status_label.text())
   finally:
    release.set()
   self.wait_until(test.test_button.isEnabled)
  self.assertEqual(calls,[21.5])
  self.assertEqual(test.status_label.text(),'参数已修改，请重新测试。')

 def test_saved_model_checks_use_verified_parameters_and_open_both_forms(self):
  self.real.update({'llm':{'api_base':'https://saved-main.example.invalid/v1',
      'fallback':{'enabled':True,'api_base':'https://saved-fallback.example.invalid/v1',
                  'api_key':'saved-fallback','model_name':'backup-model','timeout_seconds':33.25}}},save=True)
  self.ui.loadConfig()
  main=self.ui.llm_config_card
  main.api_base_edit.setText('https://draft.example.invalid/v1')
  main.api_key_edit.setText('unsaved-key')
  main.timeout_edit.setText('88')
  self.ui.resize(360,650)
  self.ui.show()
  self.ui.open_settings_section('网络诊断')
  app.processEvents()
  card=self.ui.saved_model_diagnostics_card
  for button in (card.primary_settings, card.fallback_settings):
   self.assertTrue(button.isVisible())
   bounds=button.rect().translated(button.mapTo(card, button.rect().topLeft()))
   self.assertTrue(card.rect().contains(bounds))
  before=self.path.read_bytes()
  calls=[]
  probe=types.ModuleType('ui.model_diagnostics')

  def check(**request):
   calls.append(request)
   return ('模型接口返回计费错误。' if request['model_name']=='fake'
           else '已生成样例（42 毫秒）。')

  probe.check_model_generation=check
  self.assertTrue(card.primary_check.test_button.isEnabled())
  self.assertTrue(card.fallback_check.test_button.isEnabled())
  with patch.dict(sys.modules,{'ui.model_diagnostics':probe}):
   self.assertTrue(card.return_to_quality_button.isHidden())
   with patch.object(self.ui,'_focus_settings_field',wraps=self.ui._focus_settings_field) as focus:
    self.ui.show_reply_generation_diagnostics()
    focus.assert_called_once_with(self.ui._section_index('网络诊断'),card.primary_check.test_button)
   self.assertFalse(card.return_to_quality_button.isHidden())
   returned=[]
   self.ui.return_to_reply_quality_requested.connect(lambda:returned.append(True))
   card.return_to_quality_button.click()
   self.assertEqual(returned,[True])
   self.assertEqual(calls,[])
   card.primary_check.test_button.click()
   self.wait_until(card.primary_check.test_button.isEnabled)
   card.fallback_check.test_button.click()
   self.wait_until(card.fallback_check.test_button.isEnabled)
   self.assertEqual(calls,[
       {'api_base':'https://saved-main.example.invalid/v1','api_key':'FAKE_KEY',
        'model_name':'fake','timeout_seconds':21.5},
       {'api_base':'https://saved-fallback.example.invalid/v1','api_key':'saved-fallback',
        'model_name':'backup-model','timeout_seconds':33.25}])
   self.assertIn('计费错误',card.primary_check.status_label.text())
   self.assertIn('已生成样例',card.fallback_check.status_label.text())
   self.assertIn('计费错误',main.saved_status.text())
   self.assertNotIn('已生成样例',main.saved_status.text())
   self.assertIn('已生成样例',self.ui.llm_fallback_config_card.saved_status.text())
   self.assertNotIn('计费错误',self.ui.llm_fallback_config_card.saved_status.text())
   self.assertNotIn('FAKE_KEY',main.saved_status.text())
   for action,field in ((card.primary_settings,main.model_name_edit),
                        (card.fallback_settings,self.ui.llm_fallback_config_card.fallback_model_name_edit)):
    with patch.object(self.ui,'_focus_settings_field',wraps=self.ui._focus_settings_field) as focus:
     action.click()
     focus.assert_called_once_with(self.ui._section_index('更多功能'),field)
    self.assertEqual(self.ui._settings_stack.currentIndex(),self.ui._section_index('更多功能'))
    self.ui.open_settings_section('网络诊断')
   self.assertIn('计费错误',card.primary_check.status_label.text())
   self.assertEqual(main.api_key_edit.text(),'unsaved-key')
   self.ui.hide()
   self.assertTrue(card.return_to_quality_button.isHidden())
  self.assertEqual(self.path.read_bytes(),before)

 def test_saved_probe_rejects_malformed_enablement_and_nonfinite_timeout(self):
  data={'llm':{'api_key':'sample-key','model_name':'sample-model',
               'fallback':{'enabled':'false','api_key':'sample-key','model_name':'sample-model'}}}
  with patch.object(u,'_read_verified_config_file',return_value=('digest',data)):
   with self.assertRaisesRegex(u._SavedModelUnavailable,'参数待核验'):
    u._saved_model_request(True)
   for value in (True,'NaN','-Infinity','Infinity'):
    data['llm']['request_timeout_seconds']=value
    with self.assertRaisesRegex(u._SavedModelUnavailable,'超时设置无效'):
     u._saved_model_request(False)

 def test_saved_disabled_model_and_stale_configuration_skip_the_request(self):
  self.ui.show()
  self.ui.open_settings_section('网络诊断')
  app.processEvents()
  card=self.ui.saved_model_diagnostics_card
  self.assertFalse(card.fallback_check.test_button.isEnabled())
  self.assertIn('兜底模型已关闭',card.fallback_check.status_label.text())
  probe=types.ModuleType('ui.model_diagnostics')
  probe.check_model_generation=unittest.mock.Mock(return_value='意外生成')
  with patch.dict(sys.modules,{'ui.model_diagnostics':probe}):
   card.fallback_check.test_button.click()
   changed=copy.deepcopy(self.original)
   changed['llm']['api_base']='https://changed-on-disk.example.invalid/v1'
   self.path.write_text(json.dumps(changed),encoding='utf8')
   card.primary_check.test_button.click()
   app.processEvents()
   probe.check_model_generation.assert_not_called()
  self.assertFalse(card.primary_check.test_button.isEnabled())
  self.assertIn('待核验',card.primary_check.status_label.text())
  self.assertEqual(self.real.get('llm.api_base',None),None)
  self.real.reload()
  self.ui.open_settings_section('更多功能')
  self.ui.open_settings_section('网络诊断')
  app.processEvents()
  self.assertTrue(card.primary_check.test_button.isEnabled())
  self.assertEqual(card.primary_check.status_label.text(),'待测试。')

 def test_saved_model_result_is_discarded_after_its_config_changes(self):
  self.ui.show()
  self.ui.open_settings_section('网络诊断')
  app.processEvents()
  check=self.ui.saved_model_diagnostics_card.primary_check
  started,release=threading.Event(),threading.Event()
  probe=types.ModuleType('ui.model_diagnostics')

  def generate(**request):
   started.set()
   release.wait(5)
   return '已生成样例（42 毫秒）。'

  probe.check_model_generation=generate
  with patch.dict(sys.modules,{'ui.model_diagnostics':probe}):
   try:
    check.test_button.click()
    self.wait_until(started.is_set)
    before=self.path.read_bytes()
    self.path.write_bytes(b'{')
    check.refresh_status()
    self.assertIn('参数待核验',check.status_label.text())
    self.path.write_bytes(before)
    check.refresh_status()
    self.assertIn('正在生成样例',check.status_label.text())
    self.assertFalse(check.test_button.isEnabled())
    self.real.update({'llm':{'model_name':'new-model'}},save=True)
   finally:
    release.set()
   self.wait_until(check.test_button.isEnabled)
   self.assertIn('已保存参数已变化',check.status_label.text())
   self.assertNotIn('已生成样例',check.status_label.text())
   check.test_button.click()
   self.wait_until(check.test_button.isEnabled)
  self.assertRegex(check.status_label.text(),r'^\d{2}:\d{2}:\d{2} · 已生成样例')
  self.real.update({'llm':{'model_name':'untested-model'}},save=True)
  for _ in range(2):
   check.refresh_status()
   self.assertIn('已保存参数已变化',check.status_label.text())
   self.assertNotIn('已生成样例',check.status_label.text())

 def test_visible_saved_model_views_recheck_external_changes_without_testing_again(self):
  self.real.update({'llm':{'fallback':{'enabled':True,'api_key':'sample-fallback',
                                       'model_name':'backup-model'}}},save=True)
  self.ui.loadConfig()
  main=self.ui.llm_config_card
  backup=self.ui.llm_fallback_config_card
  diagnostics=self.ui.saved_model_diagnostics_card
  main.model_name_edit.setText('main-unsaved')
  backup.fallback_model_name_edit.setText('backup-unsaved')
  self.ui.show()
  self.ui.open_settings_section('网络诊断')
  app.processEvents()
  timer=getattr(self.ui,'_saved_model_refresh_timer',None)
  if timer is not None:timer.setInterval(30)
  fake_generation=types.ModuleType('ui.model_diagnostics')
  fake_generation.check_model_generation=unittest.mock.Mock(return_value='已生成样例（42 毫秒）。')
  with patch.dict(sys.modules,{'ui.model_diagnostics':fake_generation}):
   for check in (diagnostics.primary_check,diagnostics.fallback_check):
    check.test_button.click()
    self.wait_until(lambda:'已生成样例' in check.status_label.text())
   self.real.update({'llm':{'model_name':'new-saved-main'}},save=True)
   self.wait_until(lambda:'已保存参数已变化' in diagnostics.primary_check.status_label.text())
   self.assertTrue(diagnostics.primary_check.test_button.isEnabled())
   self.assertIn('已生成样例',diagnostics.fallback_check.status_label.text())
   diagnostics.primary_settings.click()
   app.processEvents()
   self.assertIn('new-saved-main',main.saved_status.text())
   self.assertIn('已生成样例',backup.saved_status.text())
   data=json.loads(self.path.read_text(encoding='utf8'))
   data['llm']['fallback']['enabled']=False
   raw=json.dumps(data).encode('utf8')
   self.path.write_bytes(raw)
   self.wait_until(lambda:'兜底模型配置待核验' in backup.saved_status.text())
   self.assertNotIn('已生成样例',backup.saved_status.text())
   self.assertFalse(diagnostics.fallback_check.test_button.isEnabled())
   self.assertEqual(self.path.read_bytes(),raw)
   self.real.reload()
   self.wait_until(lambda:'兜底模型关闭' in backup.saved_status.text())
   self.assertEqual(self.path.read_bytes(),raw)
   self.assertEqual(main.model_name_edit.text(),'main-unsaved')
   self.assertEqual(backup.fallback_model_name_edit.text(),'backup-unsaved')
   self.assertEqual(fake_generation.check_model_generation.call_count,2)
  self.ui.open_settings_section('消息提醒')
  self.assertFalse(timer.isActive())
  self.ui.open_settings_section('更多功能')
  self.assertTrue(timer.isActive())
  self.ui.hide()
  self.assertFalse(timer.isActive())

 def test_tested_form_result_follows_the_same_parameters_when_saved(self):
  self.ui.show()
  self.ui.open_settings_section('更多功能')
  app.processEvents()
  main=self.ui.llm_config_card
  main.model_name_edit.setText('tested-model')
  main.timeout_edit.setText('20')
  check=main.generation_check
  probe=types.ModuleType('ui.model_diagnostics')
  probe.check_model_generation=unittest.mock.Mock(return_value='已生成样例（42 毫秒）。')
  with patch.dict(sys.modules,{'ui.model_diagnostics':probe}):
   check.test_button.click()
   self.wait_until(check.test_button.isEnabled)
   main.save_btn.click()
   self.ui.open_settings_section('网络诊断')
   app.processEvents()
   saved=self.ui.saved_model_diagnostics_card
   self.assertRegex(saved.primary_check.status_label.text(),r'^\d{2}:\d{2}:\d{2} · 已生成样例')
   self.assertIn('兜底模型已关闭',saved.fallback_check.status_label.text())
   saved.primary_settings.click()
   self.assertIn('已生成样例',main.saved_status.text())
   main.model_name_edit.setText('untested-model')
   self.assertNotIn('已生成样例',check.status_label.text())
   self.assertIn('已生成样例',main.saved_status.text())
   main.save_btn.click()
   self.assertNotIn('已生成样例',main.saved_status.text())
   probe.check_model_generation.assert_called_once()
  self.assertEqual(self.real.get('llm.model_name'),'untested-model')

 def test_matching_draft_and_saved_views_share_the_running_request(self):
  self.ui.show()
  self.ui.open_settings_section('更多功能')
  app.processEvents()
  form=self.ui.llm_config_card.generation_check
  saved=self.ui.saved_model_diagnostics_card.primary_check
  self.assertEqual(self.ui.llm_config_card.api_base_edit.text(),'')
  calls=[]
  started,release=threading.Event(),threading.Event()
  probe=types.ModuleType('ui.model_diagnostics')

  def generate(**request):
   calls.append(request)
   started.set()
   release.wait(5)
   return '模型接口返回计费错误。'

  probe.check_model_generation=generate
  with patch.dict(sys.modules,{'ui.model_diagnostics':probe}):
   try:
    form.test_button.click()
    self.wait_until(started.is_set)
    self.ui.open_settings_section('网络诊断')
    app.processEvents()
    self.assertFalse(saved.test_button.isEnabled())
    self.assertIn('正在生成',saved.status_label.text())
    saved.test_button.click()
   finally:
    release.set()
    self.wait_until(form.test_button.isEnabled)
   self.wait_until(saved.test_button.isEnabled)
   self.assertIn('计费错误',saved.status_label.text())
   self.assertIn('计费错误',self.ui.llm_config_card.saved_status.text())
  self.assertEqual(len(calls),1)
  self.assertEqual(calls[0]['api_base'],'')

 def test_fallback_sample_remains_separate_and_applies_when_matching_config_is_enabled(self):
  values={'api_base':'https://same-endpoint.example.invalid/v1','api_key':'FAKE_KEY','model_name':'fake'}
  self.real.update({'llm':{**values,'fallback':{**values,'enabled':False,'timeout_seconds':21.5}}},save=True)
  self.ui.loadConfig()
  self.ui.show()
  self.ui.open_settings_section('更多功能')
  app.processEvents()
  fallback=self.ui.llm_fallback_config_card
  diagnostics=self.ui.saved_model_diagnostics_card
  probe=types.ModuleType('ui.model_diagnostics')
  probe.check_model_generation=unittest.mock.Mock(return_value='已生成样例（42 毫秒）。')
  with patch.dict(sys.modules,{'ui.model_diagnostics':probe}):
   check=fallback.generation_check
   check.test_button.click()
   self.wait_until(check.test_button.isEnabled)
   self.assertIn('已生成样例',check.status_label.text())
   self.assertIn('兜底模型已关闭',diagnostics.fallback_check.status_label.text())
   self.assertEqual(diagnostics.primary_check.status_label.text(),'待测试。')
   fallback.fallback_enabled_combo.setCurrentIndex(1)
   fallback.save_btn.click()
   self.assertIn('已生成样例',diagnostics.fallback_check.status_label.text())
   self.assertIn('已生成样例',fallback.saved_status.text())
   self.assertEqual(diagnostics.primary_check.status_label.text(),'待测试。')
   probe.check_model_generation.assert_called_once()

if __name__=='__main__':unittest.main(verbosity=2)
'''

class SettingsTimeoutIsolationTests(unittest.TestCase):
    def test_timeout_values_at_supported_scales(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="timeout-ui-regression-") as temp:
            sandbox = Path(temp)
            (sandbox / "ui").mkdir()
            (sandbox / "ui" / "__init__.py").write_text("", encoding="utf8")
            for relative in ("config.py", "ui/setting_ui.py", "ui/onedesk_settings_cards.py"):
                shutil.copy2(root / relative, sandbox / relative)
            script = sandbox / "isolated_timeout_runner.py"
            script.write_text(_RUNNER, encoding="utf8")
            env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "COMSPEC") if key in os.environ}
            env.update({"QT_QPA_PLATFORM":"offscreen", "PYTHONUTF8":"1", "PYTHONDONTWRITEBYTECODE":"1",
                        "CODEX_PROJECT_ROOT":str(sandbox), "CODEX_SETTINGS_CANDIDATE":str(sandbox / "ui" / "setting_ui.py")})
            for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                env[key] = str(sandbox)
            for scale in ("1", "1.5"):
                with self.subTest(scale=scale):
                    env["QT_SCALE_FACTOR"] = scale
                    result = subprocess.run([sys.executable, str(script)], cwd=sandbox, env=env, capture_output=True,
                                            text=True, encoding="utf8", errors="replace", timeout=60)
                    self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
                    self.assertIn("Ran 19 tests", result.stderr)

if __name__ == "__main__":
    unittest.main()
