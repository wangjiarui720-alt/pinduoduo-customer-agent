"""Human-cooperation and fallback input handling in a disposable Qt subprocess."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from tests.test_setting_reset_isolated import _RUNNER as _BASE_RUNNER

_EXTRA = r'''
class RelatedOverflowRegression(unittest.TestCase):
 def setUp(self):ResetRealConfigRegression.setUp(self)
 def tearDown(self):ResetRealConfigRegression.tearDown(self)
 def test_human_nonfinite_uses_existing_default(self):
  for value in ('NaN','nan','Infinity','-Infinity','inf','-inf','1e309','-1e309','9'*10000,'','bad'):
   with self.subTest(value=value[:20]):
    self.ui.human_coop_card.wait_edit.setText(value)
    self.assertEqual(self.ui.human_coop_card.getConfig()['human_coop']['wait'],30)
 def test_fallback_nonfinite_uses_existing_default(self):
  for value in ('NaN','nan','Infinity','-Infinity','inf','-inf','1e309','-1e309','9'*10000,'','bad'):
   with self.subTest(value=value[:20]):
    self.ui.global_fallback_card.delay_edit.setText(value)
    self.assertEqual(self.ui.global_fallback_card.getConfig()['global_fallback']['delay'],30)
 def test_human_finite_range_and_truncation_unchanged(self):
  for value,expected in [('0',10),('9',10),('10',10),('10.9',10),('120',120),('121',120),('1e308',120),('-1e308',10)]:
   with self.subTest(value=value):
    self.ui.human_coop_card.wait_edit.setText(value)
    self.assertEqual(self.ui.human_coop_card.getConfig()['human_coop']['wait'],expected)
 def test_fallback_finite_range_and_truncation_unchanged(self):
  for value,expected in [('0',5),('4',5),('5',5),('5.9',5),('86400',86400),('86401',86400),('1e308',86400),('-1e308',5)]:
   with self.subTest(value=value):
    self.ui.global_fallback_card.delay_edit.setText(value)
    self.assertEqual(self.ui.global_fallback_card.getConfig()['global_fallback']['delay'],expected)
 def test_full_settings_save_nonfinite_preserves_other_values(self):
  self.ui.human_coop_card.wait_edit.setText('Infinity')
  self.ui.global_fallback_card.delay_edit.setText('-1e309')
  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)
  saved=json.loads(self.path.read_text(encoding='utf8'))
  self.assertEqual(saved['human_coop']['wait'],30)
  self.assertEqual(saved['global_fallback']['delay'],30)
  self.assertEqual(saved['human_coop']['enabled'],self.original['human_coop']['enabled'])
  self.assertEqual(saved['global_fallback']['content'],self.original['global_fallback']['content'])
  self.assertEqual(saved['llm'],self.original['llm'])
  self.assertEqual(saved['JEV'],self.original['JEV'])
'''

class HumanFallbackOverflowIsolated(unittest.TestCase):
 def test_numeric_safety_at_supported_scales(self):
  source=Path(__file__).resolve().parents[1]
  with tempfile.TemporaryDirectory(prefix='human-fallback-overflow-') as folder:
   root=Path(folder);(root/'ui').mkdir();(root/'ui'/'__init__.py').write_text('',encoding='utf8')
   for rel in ('config.py','ui/setting_ui.py','ui/onedesk_settings_cards.py'):shutil.copy2(source/rel,root/rel)
   marker="if __name__=='__main__':unittest.main(verbosity=2)"
   self.assertEqual(_BASE_RUNNER.count(marker),1)
   code=_BASE_RUNNER.replace(marker,_EXTRA+"\nif __name__=='__main__':unittest.main(verbosity=2,defaultTest='RelatedOverflowRegression')")
   code=code.replace('socket.socket.connect=block;socket.create_connection=block','socket.socket.connect=block;socket.socket.connect_ex=block;socket.create_connection=block')
   code=code.replace('QNetworkAccessManager.get=block;QNetworkAccessManager.post=block','QNetworkAccessManager.get=block;QNetworkAccessManager.post=block;QNetworkAccessManager.put=block;QNetworkAccessManager.head=block;QNetworkAccessManager.deleteResource=block;QNetworkAccessManager.sendCustomRequest=block')
   script=root/'runner.py';script.write_text(code,encoding='utf8')
   env={key:os.environ[key] for key in ('SYSTEMROOT','WINDIR','PATH','COMSPEC') if key in os.environ}
   env.update({'QT_QPA_PLATFORM':'offscreen','PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1','CODEX_PROJECT_ROOT':str(root),'CODEX_SETTINGS_CANDIDATE':str(root/'ui'/'setting_ui.py')})
   for key in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):env[key]=str(root)
   for scale in ('1','1.5'):
    with self.subTest(scale=scale):
     env['QT_SCALE_FACTOR']=scale
     result=subprocess.run([sys.executable,str(script)],cwd=root,env=env,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=90)
     self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
     self.assertIn('Ran 5 tests',result.stderr)
if __name__=='__main__':unittest.main()
