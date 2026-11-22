"""Verify fractional timeouts with an isolated fake configuration."""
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
  self.ui.llm_fallback_config_card.timeout_edit.setText('21.5');self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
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
                    self.assertIn("Ran 3 tests", result.stderr)

if __name__ == "__main__":
    unittest.main()
