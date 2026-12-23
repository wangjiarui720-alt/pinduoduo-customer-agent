"""Run keyword validation against real widgets inside disposable subprocesses."""
import os, pathlib, shutil, subprocess, sys, tempfile, unittest

_RUNNER = r'''
import os, sys, types, socket, sqlite3, subprocess, pathlib, importlib.util, copy, unittest, builtins, platform
platform.release=lambda:'10';platform.version=lambda:'10.0.0';platform.system=lambda:'Windows';platform.machine=lambda:'AMD64';platform.platform=lambda *a,**k:'Windows-10'
from unittest.mock import patch
root=pathlib.Path(__file__).resolve().parent
os.environ['QT_QPA_PLATFORM']='offscreen'
for key in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):
 os.environ[key]=str(root)
def denied(*a,**k):raise AssertionError('unexpected IO')
socket.socket.connect=denied;socket.socket.connect_ex=denied;socket.create_connection=denied;socket.getaddrinfo=denied
sqlite3.connect=denied;subprocess.Popen=denied
from PyQt6.QtNetwork import QNetworkAccessManager
QNetworkAccessManager.get=denied;QNetworkAccessManager.post=denied;QNetworkAccessManager.put=denied
from PyQt6.QtCore import QCoreApplication,QEvent
from PyQt6.QtWidgets import QApplication
app=QApplication.instance() or QApplication([])
ui=types.ModuleType('ui');ui.__path__=[str(root/'ui')];sys.modules['ui']=ui
core=types.ModuleType('core');core.__path__=[];sys.modules['core']=core
quota=types.ModuleType('core.quota_client');quota.quota_client=object();sys.modules['core.quota_client']=quota
utils=types.ModuleType('utils');utils.__path__=[];sys.modules['utils']=utils
log=types.ModuleType('utils.logger_loguru');log.get_logger=lambda *_:None;sys.modules['utils.logger_loguru']=log
runtime=types.ModuleType('utils.runtime_path');runtime.get_resource_path=lambda *a:root.joinpath(*a);sys.modules['utils.runtime_path']=runtime
cfg=types.ModuleType('config');cfg.config=None;cfg.config_base={};cfg.ConfigModel=type('ConfigModel',(),{});sys.modules['config']=cfg
import ui.onedesk_settings_cards as cards
spec=importlib.util.spec_from_file_location('settings',root/'ui'/'setting_ui.py');settings=importlib.util.module_from_spec(spec);spec.loader.exec_module(settings)
def direct(data):
 values=settings._read_parity_settings(data)
 original=values.get('keyword_handoff')
 if original is None:return
 c=cards.KeywordHandoffCard()
 try:
  c.setConfig(data);displayed=c.getConfig()['keyword_handoff']
  if 'keywords' in original and displayed['keywords'] != original['keywords']:raise ValueError('nonlossless')
 finally:c.deleteLater()
def accepts(fn,data):
 try:fn(copy.deepcopy(data));return True
 except (ValueError,TypeError):return False
class Differential(unittest.TestCase):
 def test_unadded_keyword_blocks_save_without_changing_draft(self):
  from types import SimpleNamespace
  from unittest.mock import Mock
  card=cards.KeywordHandoffCard();card.add_edit.setText('未添加的关键词')
  host=SimpleNamespace(_settings_load_ok=True,keyword_handoff_card=card,_focus_settings_field=Mock(),
                       _settings_sections=[('消息提醒',None),('网络诊断',None),('AI设置',card)])
  host._section_index=types.MethodType(settings.SettingUI._section_index,host)
  with patch.object(settings.QMessageBox,'warning') as warning, \
       patch.object(settings,'_read_verified_config_file',side_effect=AssertionError('unexpected read')):
   settings.SettingUI.onSaveConfig(host)
  warning.assert_called_once()
  host._focus_settings_field.assert_called_once_with(2,card.add_edit)
  self.assertEqual(card.add_edit.text(),'未添加的关键词')
  self.assertEqual(card.getConfig()['keyword_handoff']['keywords'],[])
  card.deleteLater()
 def test_keyword_parity_and_no_io(self):
  valid=[[],['x'],['x','X'],['你好','🙂','e\u0301','é'],['\x00'],['\ud800'],['a\nb'],[f'FAKE-{i:05d}' for i in range(1000)]]
  invalid=[[''],[' x '],['x','x'],['x',0],[None]]
  cases=[{}, {'keyword_handoff':None}, {'keyword_handoff':'bad'}, {'keyword_handoff':{}}, {'keyword_handoff':{'keywords':None}}, {'keyword_handoff':{'keywords':'a'}}, {'keyword_handoff':{'keywords':False}}]
  cases.extend({'keyword_handoff':{'keywords':value}} for value in valid+invalid)
  with patch.object(builtins,'open',side_effect=denied):
   for i,data in enumerate(cases):
    with self.subTest(case=i):self.assertEqual(accepts(direct,data),accepts(settings._validate_parity_display,data))
    QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()
 def test_keyword_precheck_constructs_no_keyword_controls(self):
  data={'keyword_handoff':{'keywords':[f'FAKE-{i:05d}' for i in range(1000)]}}
  with patch.object(cards,'KeywordHandoffCard',side_effect=AssertionError('keyword widget should not be created')):
   with patch.object(builtins,'open',side_effect=denied):settings._validate_parity_display(data)
 def test_other_cards_still_validate(self):
  with patch.object(builtins,'open',side_effect=denied):
   with self.assertRaises(ValueError):settings._validate_parity_display({'auto_reply_marker':{'enabled':False,'text':'x'*17}})
if __name__=='__main__':unittest.main(verbosity=2)
'''

class KeywordParityIsolated(unittest.TestCase):
 def test_keyword_semantics_at_supported_scales(self):
  source=pathlib.Path(__file__).resolve().parents[1]/'ui'
  with tempfile.TemporaryDirectory(prefix='keyword-parity-') as folder:
   root=pathlib.Path(folder);(root/'ui').mkdir()
   for name in ('setting_ui.py','onedesk_settings_cards.py','theme.py'):shutil.copy2(source/name,root/'ui'/name)
   runner=root/'runner.py';runner.write_text(_RUNNER,encoding='utf8')
   env={key:os.environ[key] for key in ('SYSTEMROOT','WINDIR','PATH','COMSPEC') if key in os.environ}
   env.update({'QT_QPA_PLATFORM':'offscreen','PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1'})
   for name in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):env[name]=str(root)
   for scale in ('1','1.5'):
    with self.subTest(scale=scale):
     env['QT_SCALE_FACTOR']=scale
     result=subprocess.run([sys.executable,str(runner)],cwd=root,env=env,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=90)
     self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
     self.assertIn('Ran 4 tests',result.stderr)
if __name__=='__main__':unittest.main()
