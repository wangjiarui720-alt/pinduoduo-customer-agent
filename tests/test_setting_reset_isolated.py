"""Protect UI reset and missing settings without touching a real profile."""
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
theme=types.ModuleType('ui.theme');theme.preferred_font=lambda *a,**k:QFont();sys.modules['ui.theme']=theme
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
for name in ('CacheManageCard','NetworkDiagnosticsCard','QuotaPurchaseCard','MyOrdersCard'):setattr(cards,name,QWidget)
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
class SettingsUITest(unittest.TestCase):
 def setUp(self):
  self.config=FakeConfig(BASE);u.config=self.config;self.ui=u.SettingUI()
 def tearDown(self):
  self.ui.close();self.ui.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
 def assertBlocked(self):
  self.config.saved=None;self.config.sync();self.ui.loadConfig();self.ui.onSaveConfig()
  self.assertFalse(self.ui._settings_load_ok);self.assertIsNone(self.config.saved)
 def test_missing_all_sections_accepts_defaults(self):
  for key in KEYS:self.config.data.pop(key)
  self.config.sync();self.ui.loadConfig();self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  self.assertTrue(all(k not in self.config.saved for k in KEYS))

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
 def test_silent_save_failure_is_not_reported_as_success(self):
  before=self.path.read_bytes();self.ui.global_fallback_card.content_edit.setPlainText('unsaved test draft')
  with patch.object(self.real,'save',return_value=False) as save, patch.object(u.InfoBar,'success') as success, \
       patch.object(u.QMessageBox,'critical') as critical, patch.object(self.ui.scene_prompt_config_card,'savePrompts') as scene_save:
   self.ui.onSaveConfig()
  save.assert_called_once();success.assert_not_called();critical.assert_called_once();scene_save.assert_not_called()
  self.assertEqual(critical.call_args.args[1],'保存结果未确认');self.assertIn('运行中',critical.call_args.args[2]);self.assertIn('核对',critical.call_args.args[2])
  self.assertEqual(self.real.get('global_fallback.content'),'unsaved test draft')
  self.assertFalse(self.ui._settings_load_ok);self.assertEqual(self.path.read_bytes(),before)
  self.assertEqual(self.ui.global_fallback_card.content_edit.toPlainText(),'unsaved test draft')
 def test_prewrite_failure_does_not_claim_write_was_attempted(self):
  before=self.path.read_bytes();self.ui.global_fallback_card.content_edit.setPlainText('unsaved test draft')
  with patch.object(u,'_read_verified_config_file',side_effect=ValueError('配置文件已变更')), \
       patch.object(self.real,'save') as save, patch.object(u.InfoBar,'success') as success, \
       patch.object(u.QMessageBox,'critical') as critical:
   self.ui.onSaveConfig()
  save.assert_not_called();success.assert_not_called();critical.assert_called_once()
  self.assertEqual(critical.call_args.args[1],'保存失败');self.assertEqual(self.path.read_bytes(),before)
  self.assertEqual(self.ui.global_fallback_card.content_edit.toPlainText(),'unsaved test draft')
 def test_invalid_schema_does_not_replace_live_memory(self):
  broken=copy.deepcopy(self.original);broken['business_hours']={'start':'invalid','end':'23:00'}
  self.path.write_text(json.dumps(broken),encoding='utf8')
  calls=[];reload=self.real.reload
  self.real.reload=lambda: calls.append(True) or reload()
  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
  self.assertFalse(self.ui._settings_load_ok);self.assertEqual(calls,[])
  self.assertEqual(self.real.get('llm.api_key'),'FAKE_KEY')
  self.assertEqual(self.real.get('JEV.opaque'),'FAKE_JEV')
 def test_invalid_ui_settings_do_not_replace_runtime_config(self):
  broken=copy.deepcopy(self.original);broken['keyword_handoff']='invalid';broken['llm']['api_key']='NEW_FAKE_KEY'
  self.path.write_text(json.dumps(broken),encoding='utf8')
  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
  self.assertFalse(self.ui._settings_load_ok)
  self.assertEqual(self.real.get('llm.api_key'),'FAKE_KEY','invalid UI settings replaced runtime config')
 def test_non_roundtrippable_parity_values_do_not_reload(self):
  invalids=[('cross_shop_notice',{'mode':'other'}),('auto_reply_marker',{'text':' x '}),('auto_reply_marker',{'text':'x'*17}),('reply_time',{'normal':6}),('reply_time',{'first':-1}),('human_coop',{'wait':9}),('human_coop',{'wait':121}),('keyword_handoff',{'keywords':['x','x']}),('keyword_handoff',{'keywords':[' x ']}),('keyword_handoff',{'keywords':['']}),('global_fallback',{'delay':4}),('global_fallback',{'delay':86401}),('global_fallback',{'start':' 01:00:00 '}),('global_fallback',{'content':'a\r\nb'})]
  for key,val in invalids:
   with self.subTest(section=key,change=val):
    old=self.ui.keyword_handoff_card.getConfig();before=copy.deepcopy(self.real._config)
    broken=copy.deepcopy(self.original);broken[key].update(val);broken['llm']['api_key']='NEW_FAKE_KEY'
    self.path.write_text(json.dumps(broken),encoding='utf8')
    calls=[];reload=self.real.reload;self.real.reload=lambda:calls.append(True)
    with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
    self.assertFalse(self.ui._settings_load_ok);self.assertEqual(calls,[]);self.assertEqual(self.real._config,before)
    self.assertEqual(self.ui.keyword_handoff_card.getConfig(),old)
    self.real.reload=reload
 def test_utf8_bom_rejected_without_reload(self):
  broken=copy.deepcopy(self.original);broken['llm']['api_key']='NEW_FAKE_KEY'
  self.path.write_bytes(b'\xef\xbb\xbf'+json.dumps(broken).encode('utf8'))
  calls=[];self.real.reload=lambda:calls.append(True)
  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
  self.assertFalse(self.ui._settings_load_ok);self.assertEqual(calls,[]);self.assertEqual(self.real.get('llm.api_key'),'FAKE_KEY')
 def test_bad_fallback_does_not_replace_memory(self):
  broken=copy.deepcopy(self.original);broken['llm']['api_key']='NEW_FAKE_KEY';broken['llm']['fallback']={'api_base':42}
  self.path.write_text(json.dumps(broken),encoding='utf8')
  calls=[];reload=self.real.reload;self.real.reload=lambda:calls.append(True) or reload()
  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
  self.assertFalse(self.ui._settings_load_ok);self.assertEqual(calls,[])
  self.assertEqual(self.real.get('llm.api_key'),'FAKE_KEY')
 def test_fallback_invalid_fields_do_not_reload_or_touch_controls(self):
  for field in ('api_base','api_key','model_name'):
   for value in (42, ['bad'], {'bad':1}):
    with self.subTest(field=field,value_type=type(value).__name__):
     broken=copy.deepcopy(self.original);broken['llm']['api_key']='NEW_FAKE_KEY';broken['llm']['fallback']={field:value}
     self.path.write_text(json.dumps(broken),encoding='utf8');before=copy.deepcopy(self.real._config)
     old=self.ui.llm_config_card.api_base_edit.text();calls=[];reload=self.real.reload;self.real.reload=lambda:calls.append(True)
     with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
     self.assertFalse(self.ui._settings_load_ok);self.assertEqual(calls,[]);self.assertEqual(self.real._config,before)
     self.assertEqual(self.ui.llm_config_card.api_base_edit.text(),old);self.real.reload=reload
 def test_preflight_core_cards_and_snapshot_match_without_scene_io(self):
  data=copy.deepcopy(self.original)
  data.update({'business_hours':{'start':'09:15','end':'18:45'},'night_mode':{'start':'23:30','end':'07:30'},'prompt':{'instructions':['a','b']}})
  data['llm'].update({'api_base':' fake ', 'request_timeout_seconds':21.5, 'fallback':{'enabled':False,'api_base':' fake ', 'api_key':' fake ', 'model_name':' fake ', 'timeout_seconds':121.5}})
  data['shipping_policy']={'origin':'fake-origin','dispatch_hours':'24','presale_rule':'fake-policy','carrier':'fake-carrier'}
  self.path.write_text(json.dumps(data),encoding='utf8');before=copy.deepcopy(self.real._config)
  with patch.object(u.ScenePromptConfigCard,'loadPrompts',side_effect=AssertionError('scene I/O not allowed')):
   u._check_reset_file(self.real)
  self.assertEqual(self.real._config,before)
  self.real.reload()
  self.assertEqual(u._collect_loaded_config(self.real),u._collect_loaded_config(u._SnapshotConfig(data)))
 def test_model_valid_short_time_values_are_correctly_displayed_on_reset(self):
  changed=copy.deepcopy(self.original)
  changed['business_hours']={'start':'9:00','end':'18:0'}
  changed['night_mode']={'start':'23:0','end':'6:00'}
  self.path.write_text(json.dumps(changed),encoding='utf8')
  self.ui.business_hours_card.setConfig({'business_hours':{'start':'15:45','end':'20:15'}})
  self.ui.night_mode_card.setConfig({'night_mode':{'start':'22:40','end':'08:30'}})
  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
  self.assertTrue(self.ui._settings_load_ok)
  business=self.ui.business_hours_card.getConfig()['business_hours'];night=self.ui.night_mode_card.getConfig()['night_mode']
  self.assertEqual((business['start'],business['end']),('09:00','18:00'))
  self.assertEqual((night['start'],night['end']),('23:00','06:00'))
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  self.assertEqual(self.real.get('llm.request_timeout_seconds'),21.5)
  self.assertEqual(self.real.get('llm.api_key'),'FAKE_KEY')
 def test_picker_time_parser_agrees_with_model_accepted_time(self):
  for value,expected in [('9:00','09:00'),('09:0','09:00'),('00:1','00:01'),('23:59','23:59')]:
   with self.subTest(value=value):self.assertEqual(u._parse_picker_time(value).toString('HH:mm'),expected)
  for value in ('24:00','09:60','bad',None,42):
   with self.subTest(value=value):self.assertFalse(u._parse_picker_time(value).isValid())
 def test_fallback_enabled_legacy_values_preserve_semantics_on_reset(self):
  for value in ('false','true',0,1,None):
   with self.subTest(value=value):
    data=copy.deepcopy(self.original);data['llm']['fallback']={'enabled':value,'api_base':'fake','api_key':'fake','model_name':'fake'}
    self.path.write_text(json.dumps(data),encoding='utf8')
    with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
    self.assertTrue(self.ui._settings_load_ok)
    self.assertEqual(self.ui.llm_fallback_config_card.fallback_enabled_combo.currentIndex()==1,bool(value))
    self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
    actual=self.real.get('llm.fallback.enabled');self.assertEqual(actual,value);self.assertIs(type(actual),type(value))
 def test_initial_load_supports_fallback_legacy_bool_values(self):
  for value in ('false',0,1,None):
   with self.subTest(value=value):
    data=copy.deepcopy(self.original);data['llm']['fallback']={'enabled':value,'api_base':'fake','api_key':'fake','model_name':'fake'}
    self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig()
    self.assertTrue(self.ui._settings_load_ok)
    self.assertEqual(self.ui.llm_fallback_config_card.fallback_enabled_combo.currentIndex()==1,bool(value))
    self.ui.onSaveConfig();actual=self.real.get('llm.fallback.enabled');self.assertEqual(actual,value);self.assertIs(type(actual),type(value))
 def test_boolean_fallback_and_numeric_timeout_are_valid(self):
  for value in (False,True):
   with self.subTest(value=value):
    good=copy.deepcopy(self.original);good['llm']['fallback']={'enabled':value,'timeout_seconds':121.5,'api_base':'fake','api_key':'fake','model_name':'fake'}
    self.path.write_text(json.dumps(good),encoding='utf8');self.real.reload();self.ui.loadConfig()
    self.assertTrue(self.ui._settings_load_ok);self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
    self.assertEqual(self.real.get('llm.fallback.timeout_seconds'),121.5)
    self.assertEqual(self.real.get('llm.request_timeout_seconds'),21.5)
 def test_business_hours_enforce_true_survives_load_reset_and_save(self):
  data=copy.deepcopy(self.original);data['business_hours']={'start':'09:00','end':'18:00','enforce':True}
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig()
  self.assertTrue(self.ui._settings_load_ok);self.assertTrue(self.ui.business_hours_card.enforce_switch.isChecked())
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok);self.assertIs(self.real.get('business_hours.enforce'),True)
  self.ui.business_hours_card.enforce_switch.setChecked(False)
  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
  self.assertTrue(self.ui._settings_load_ok);self.assertTrue(self.ui.business_hours_card.enforce_switch.isChecked())
  self.ui.onSaveConfig();self.assertIs(self.real.get('business_hours.enforce'),True)
 def test_missing_business_enforce_defaults_to_false(self):
  self.assertTrue(self.ui._settings_load_ok);self.assertFalse(self.ui.business_hours_card.enforce_switch.isChecked())
 def test_business_enforce_legacy_values_preserve_semantics_on_load_reset(self):
  for value in ('false','true',0,1,None):
   with self.subTest(value=value):
    data=copy.deepcopy(self.original);data['business_hours']={'start':'09:00','end':'18:00','enforce':value}
    self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig()
    self.assertTrue(self.ui._settings_load_ok);self.assertEqual(self.ui.business_hours_card.enforce_switch.isChecked(),bool(value))
    self.ui.onSaveConfig();actual=self.real.get('business_hours.enforce');self.assertEqual(actual,value);self.assertIs(type(actual),type(value))
    with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
    self.assertTrue(self.ui._settings_load_ok);self.assertEqual(self.ui.business_hours_card.enforce_switch.isChecked(),bool(value))
 def test_unedited_legacy_fields_are_not_rewritten(self):
  data=copy.deepcopy(self.original)
  data['prompt']={'instructions':['  keep  ','','note  ']}
  data['shipping_policy']={'origin':' place ','dispatch_hours':'24','presale_rule':' policy ','carrier':' ship '}
  data['business_hours']={'start':'9:00','end':'18:0','enforce':True}
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig();self.assertTrue(self.ui._settings_load_ok)
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  written=json.loads(self.path.read_text(encoding='utf8'))
  self.assertEqual(written['prompt'],data['prompt']);self.assertEqual(written['shipping_policy'],data['shipping_policy'])
  self.assertEqual(written['business_hours'],data['business_hours'])
 def test_cross_midnight_allowed_but_equal_rejected(self):
  data=copy.deepcopy(self.original);data['business_hours']={'start':'22:00','end':'06:00','enforce':True}
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig();self.assertTrue(self.ui._settings_load_ok)
  with patch.object(u.InfoBar,'success') as saved:
   self.ui.onSaveConfig();saved.assert_called_once()
  self.ui.business_hours_card.end_time_picker.setTime(self.ui.business_hours_card.start_time_picker.getTime())
  with patch.object(u.InfoBar,'success') as saved:
   self.ui.onSaveConfig();saved.assert_not_called()
 def test_legacy_truthiness_load_reset_save_preserves_original_values(self):
  for value in (False,True,0,1,'false',None):
   with self.subTest(value=value):
    data=copy.deepcopy(self.original)
    data['business_hours']={'start':'09:00','end':'18:00','enforce':value}
    data['llm']['fallback']={'enabled':value,'api_base':'fake','api_key':'fake','model_name':'fake','timeout_seconds':121.5}
    self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig();self.assertTrue(self.ui._settings_load_ok)
    self.assertEqual(self.ui.business_hours_card.enforce_switch.isChecked(),bool(value))
    self.assertEqual(self.ui.llm_fallback_config_card.fallback_enabled_combo.currentIndex()==1,bool(value))
    self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
    written=json.loads(self.path.read_text(encoding='utf8'))
    self.assertEqual(written['business_hours']['enforce'],value);self.assertIs(type(written['business_hours']['enforce']),type(value))
    self.assertEqual(written['llm']['fallback']['enabled'],value);self.assertIs(type(written['llm']['fallback']['enabled']),type(value))
    with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
    self.assertTrue(self.ui._settings_load_ok);self.assertEqual(self.ui.business_hours_card.enforce_switch.isChecked(),bool(value))
 def test_edited_fields_save_while_other_raw_fields_survive(self):
  data=copy.deepcopy(self.original);data['prompt']={'instructions':['  old  ','']}
  data['shipping_policy']={'origin':' place ','dispatch_hours':'24','presale_rule':' policy ','carrier':' ship '}
  data['business_hours']={'start':'9:00','end':'18:0','enforce':1}
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig()
  self.ui.prompt_config_card.instructions_edit.setPlainText('new rule')
  self.ui.shipping_policy_card.origin_edit.setText('new origin')
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  saved=json.loads(self.path.read_text(encoding='utf8'))
  self.assertEqual(saved['prompt']['instructions'],['new rule']);self.assertEqual(saved['shipping_policy']['origin'],'new origin')
  self.assertEqual(saved['shipping_policy']['dispatch_hours'],'24');self.assertEqual(saved['shipping_policy']['presale_rule'],' policy ')
  self.assertEqual(saved['business_hours'],data['business_hours'])
 def test_baselines_refresh_after_partial_scene_save_then_retry(self):
  data=copy.deepcopy(self.original);data['prompt']={'instructions':['  old  ','']}
  data['shipping_policy']={'origin':' place ','dispatch_hours':'24','presale_rule':' policy ','carrier':' ship '}
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig()
  self.ui.prompt_config_card.instructions_edit.setPlainText('first change')
  self.ui.scene_prompt_config_card.savePrompts=lambda: (_ for _ in ()).throw(u.ScenePromptSaveError('fake'))
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  self.ui.shipping_policy_card.origin_edit.setText('second change')
  self.ui.scene_prompt_config_card.savePrompts=lambda:None;self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  saved=json.loads(self.path.read_text(encoding='utf8'))
  self.assertEqual(saved['prompt']['instructions'],['first change']);self.assertEqual(saved['shipping_policy']['origin'],'second change')
  self.assertEqual(saved['shipping_policy']['dispatch_hours'],'24');self.assertEqual(saved['shipping_policy']['carrier'],' ship ')
 def test_missing_business_end_does_not_enable_guard(self):
  data=copy.deepcopy(self.original);data['business_hours']={'start':'09:00','enforce':True}
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig();self.assertTrue(self.ui._settings_load_ok)
  core={};exec(compile((ROOT/'core'/'reception_business_hours.py').read_text(encoding='utf8'),'fake-business.py','exec'),core)
  self.assertFalse(core['business_hours_window'](self.real.get)[2])
  self.ui.keyword_handoff_card._add_keyword('fresh');self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  self.assertNotIn('end',self.real.get('business_hours'));self.assertFalse(core['business_hours_window'](self.real.get)[2])
 def test_other_missing_sections_are_not_materialized_on_unrelated_save(self):
  data=copy.deepcopy(self.original)
  for key in ('cross_shop_notice','auto_reply_marker','reply_time','human_coop','handoff_notify','global_fallback','shipping_policy','night_mode','prompt'):
   data.pop(key,None)
  data['llm'].pop('fallback',None);data['llm'].pop('api_base',None);data.pop('db_path',None)
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig();self.assertTrue(self.ui._settings_load_ok)
  self.ui.keyword_handoff_card._add_keyword('fresh');self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  saved=json.loads(self.path.read_text(encoding='utf8'))
  for key in ('cross_shop_notice','auto_reply_marker','reply_time','human_coop','handoff_notify','global_fallback','shipping_policy','night_mode','prompt','db_path'):
   self.assertNotIn(key,saved,key)
  self.assertNotIn('fallback',saved['llm']);self.assertNotIn('api_base',saved['llm'])
 def test_explicitly_changed_fields_are_written_without_sibling_defaults(self):
  data=copy.deepcopy(self.original)
  for key in ('cross_shop_notice','auto_reply_marker','reply_time','human_coop','handoff_notify','global_fallback','shipping_policy','night_mode','prompt'):
   data.pop(key,None)
  data['business_hours']={'start':'09:00','enforce':True};data['llm'].pop('fallback',None);data['llm'].pop('api_base',None)
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig();self.assertTrue(self.ui._settings_load_ok)
  self.ui.cross_shop_notice_card.radio_realtime.setChecked(True)
  self.ui.auto_reply_mark_card.marker_edit.setText('X')
  self.ui.reply_time_card.normal_edit.setText('4')
  self.ui.human_coop_card.wait_edit.setText('60')
  self.ui.handoff_notify_card.voice_switch.setChecked(True)
  self.ui.global_fallback_card.delay_edit.setText('60')
  self.ui.business_hours_card.end_time_picker.setTime(u.QTime(20,0))
  self.ui.night_mode_card.start_time_picker.setTime(u.QTime(22,0))
  self.ui.shipping_policy_card.origin_edit.setText('new origin')
  self.ui.prompt_config_card.instructions_edit.setPlainText('new prompt')
  self.ui.llm_config_card.api_base_edit.setText('fake base')
  self.ui.llm_fallback_config_card.fallback_api_base_edit.setText('fallback base')
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  saved=json.loads(self.path.read_text(encoding='utf8'))
  self.assertEqual(saved['cross_shop_notice'],{'mode':'realtime'})
  self.assertEqual(saved['auto_reply_marker'],{'text':'X'})
  self.assertEqual(saved['reply_time'],{'normal':4});self.assertEqual(saved['human_coop'],{'wait':60})
  self.assertEqual(saved['handoff_notify'],{'voice_enabled':True});self.assertEqual(saved['global_fallback'],{'delay':60})
  self.assertEqual(saved['business_hours'],{'start':'09:00','end':'20:00','enforce':True})
  self.assertEqual(saved['night_mode'],{'start':'22:00'});self.assertEqual(saved['shipping_policy'],{'origin':'new origin'})
  self.assertEqual(saved['prompt'],{'instructions':['new prompt']})
  self.assertEqual(saved['llm']['api_base'],'fake base');self.assertEqual(saved['llm']['fallback'],{'api_base':'fallback base'})
 def test_missing_sections_stay_missing_across_reset_partial_save_and_retry(self):
  data=copy.deepcopy(self.original);data.pop('business_hours',None);data.pop('reply_time',None);data['llm'].pop('fallback',None)
  self.path.write_text(json.dumps(data),encoding='utf8')
  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
  self.assertTrue(self.ui._settings_load_ok);self.ui.keyword_handoff_card._add_keyword('fresh')
  self.ui.scene_prompt_config_card.savePrompts=lambda:(_ for _ in ()).throw(u.ScenePromptSaveError('fake'))
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  after=json.loads(self.path.read_text(encoding='utf8'))
  self.assertNotIn('business_hours',after);self.assertNotIn('reply_time',after);self.assertNotIn('fallback',after['llm'])
  self.ui.scene_prompt_config_card.savePrompts=lambda:None;self.ui.handoff_notify_card.voice_switch.setChecked(True)
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  saved=json.loads(self.path.read_text(encoding='utf8'))
  self.assertNotIn('business_hours',saved);self.assertNotIn('reply_time',saved);self.assertNotIn('fallback',saved['llm'])
  self.assertTrue(saved['handoff_notify']['voice_enabled']);self.assertIn('fresh',saved['keyword_handoff']['keywords'])
 def test_partial_existing_sections_keep_unknown_fields_and_missing_siblings(self):
  data=copy.deepcopy(self.original);data['business_hours']={'start':'09:00','future':'opaque'}
  data['global_fallback']={'enabled':False,'future':{'x':1}};data['llm']['fallback']={'enabled':False,'future':'opaque'}
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig()
  self.ui.keyword_handoff_card._add_keyword('fresh');self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  saved=json.loads(self.path.read_text(encoding='utf8'))
  self.assertEqual(saved['business_hours'],data['business_hours']);self.assertEqual(saved['global_fallback'],data['global_fallback'])
  self.assertEqual(saved['llm']['fallback'],data['llm']['fallback'])
 def test_unmodified_legacy_invalid_groups_do_not_block_other_changes(self):
  invalids=[('business_hours',{'start':'09:00','end':'09:00','enforce':1}),('night_mode',{'start':'23:00','end':'23:00'}),('shipping_policy',{'origin':'','dispatch_hours':24,'presale_rule':'ok','carrier':'ok'})]
  for key,value in invalids:
   with self.subTest(section=key):
    data=copy.deepcopy(self.original);data[key]=value;self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig();self.assertTrue(self.ui._settings_load_ok)
    self.ui.keyword_handoff_card._add_keyword('fresh')
    with patch.object(u.InfoBar,'success') as saved:self.ui.onSaveConfig();saved.assert_called_once()
    result=json.loads(self.path.read_text(encoding='utf8'));self.assertEqual(result[key],value);self.assertIn('fresh',result['keyword_handoff']['keywords'])
 def test_modified_invalid_groups_remain_blocked(self):
  invalids=[('business_hours',{'start':'09:00','end':'09:00','enforce':1}),('night_mode',{'start':'23:00','end':'23:00'}),('shipping_policy',{'origin':'','dispatch_hours':24,'presale_rule':'ok','carrier':'ok'})]
  for key,value in invalids:
   with self.subTest(section=key):
    data=copy.deepcopy(self.original);data[key]=value;self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig()
    if key=='business_hours':self.ui.business_hours_card.enforce_switch.setChecked(False)
    elif key=='night_mode':
     self.ui.night_mode_card.start_time_picker.setTime(u.QTime(22,0));self.ui.night_mode_card.end_time_picker.setTime(u.QTime(22,0))
    else:self.ui.shipping_policy_card.carrier_edit.setText('new')
    before=self.path.read_bytes()
    with patch.object(u.InfoBar,'success') as saved, patch.object(self.ui,'_focus_settings_field') as focus:
     self.ui.onSaveConfig();saved.assert_not_called();focus.assert_called_once()
    self.assertEqual(self.path.read_bytes(),before)
 def test_legacy_invalid_groups_survive_reset_partial_save_and_retry(self):
  data=copy.deepcopy(self.original);data['business_hours']={'start':'09:00','end':'09:00','enforce':'false'}
  data['night_mode']={'start':'23:00','end':'23:00'};data['shipping_policy']={'origin':'','dispatch_hours':'24','presale_rule':'ok','carrier':'ok'}
  self.path.write_text(json.dumps(data),encoding='utf8')
  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
  self.assertTrue(self.ui._settings_load_ok);self.ui.keyword_handoff_card._add_keyword('new')
  self.ui.scene_prompt_config_card.savePrompts=lambda:(_ for _ in ()).throw(u.ScenePromptSaveError('fake'))
  self.ui.onSaveConfig();self.assertIn('new',self.real.get('keyword_handoff.keywords'))
  self.ui.scene_prompt_config_card.savePrompts=lambda:None;self.ui.prompt_config_card.instructions_edit.setPlainText('other')
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  saved=json.loads(self.path.read_text(encoding='utf8'))
  for key in ('business_hours','night_mode','shipping_policy'):self.assertEqual(saved[key],data[key])
  self.assertEqual(saved['prompt']['instructions'],['other'])
 def test_missing_business_start_equal_display_does_not_enable_guard(self):
  data=copy.deepcopy(self.original);data['business_hours']={'end':'08:00','enforce':True}
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig();self.assertTrue(self.ui._settings_load_ok)
  core={};exec(compile((ROOT/'core'/'reception_business_hours.py').read_text(encoding='utf8'),'fake-business.py','exec'),core)
  self.assertFalse(core['business_hours_window'](self.real.get)[2]);self.ui.keyword_handoff_card._add_keyword('fresh')
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  self.assertNotIn('start',self.real.get('business_hours'));self.assertFalse(core['business_hours_window'](self.real.get)[2])
  self.ui.business_hours_card.enforce_switch.setChecked(False)
  with patch.object(self.ui,'_focus_settings_field') as focus:self.ui.onSaveConfig();focus.assert_called_once()
 def test_valid_reset_calls_reload_and_repeated_saves_preserve_model(self):
  changed=copy.deepcopy(self.original);changed['keyword_handoff']['keywords']=['new'];self.path.write_text(json.dumps(changed),encoding='utf8')
  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()
  self.assertTrue(self.ui._settings_load_ok);self.assertEqual(self.real.get('keyword_handoff.keywords'),['new'])
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  self.ui.keyword_handoff_card._add_keyword('more');self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  data=json.loads(self.path.read_text(encoding='utf8'))
  self.assertEqual(data['llm']['request_timeout_seconds'],21.5);self.assertEqual(data['llm']['api_key'],'FAKE_KEY')
  self.assertEqual(data['JEV']['opaque'],'FAKE_JEV');self.assertEqual(data['keyword_handoff']['keywords'],['new','more'])
 def test_cancel_discards_keyword_draft_when_saved_list_is_empty(self):
  data=copy.deepcopy(self.original);data['keyword_handoff']['keywords']=[]
  self.path.write_text(json.dumps(data),encoding='utf8');self.real.reload();self.ui.loadConfig()
  before=self.path.read_bytes();self.ui.keyword_handoff_card.add_edit.setText('未提交草稿')
  self.ui.reset_btn.click()
  self.assertEqual(self.ui.keyword_handoff_card.add_edit.text(),'')
  self.assertEqual(self.path.read_bytes(),before)
  self.assertTrue(self.ui._settings_load_ok)
 def test_failed_late_config_verification_preserves_keyword_draft(self):
  card=self.ui.keyword_handoff_card;card.add_edit.setText('需要保留的草稿')
  read=u._read_verified_config_file;calls=[]
  def fail_second(config):
   calls.append(True)
   if len(calls)==2:raise ValueError('synthetic changed config')
   return read(config)
  with patch.object(u,'_read_verified_config_file',side_effect=fail_second):self.ui.loadConfig()
  self.assertFalse(self.ui._settings_load_ok)
  self.assertEqual(card.add_edit.text(),'需要保留的草稿')
 def test_edit_during_config_reload_keeps_new_keyword_draft(self):
  card=self.ui.keyword_handoff_card;card.add_edit.setText('旧草稿')
  apply=self.ui._validateAndSetConfig
  def reenter(data):
   apply(data);card.add_edit.setText('加载期间的新草稿')
  with patch.object(self.ui,'_validateAndSetConfig',side_effect=reenter):self.ui.loadConfig()
  self.assertTrue(self.ui._settings_load_ok)
  self.assertEqual(card.add_edit.text(),'加载期间的新草稿')
if __name__=='__main__':unittest.main(verbosity=2)
'''

class SettingsResetIsolationTests(unittest.TestCase):
    def test_model_and_ui_validation_before_reload(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="settings-missing-regression-") as temp:
            sandbox = Path(temp)
            (sandbox / "ui").mkdir()
            (sandbox / "core").mkdir()
            (sandbox / "ui" / "__init__.py").write_text("", encoding="utf8")
            for relative in ("config.py", "ui/setting_ui.py", "ui/onedesk_settings_cards.py", "core/reception_business_hours.py"):
                shutil.copy2(root / relative, sandbox / relative)
            script = sandbox / "isolated_reset_runner.py"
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
                                            text=True, encoding="utf8", errors="replace", timeout=120)
                    self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
                self.assertIn("Ran 36 tests", result.stderr)

if __name__ == "__main__":
    unittest.main()
