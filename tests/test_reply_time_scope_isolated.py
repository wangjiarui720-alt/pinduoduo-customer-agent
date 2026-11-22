"""Reply-time scope and numeric edge behavior in an isolated Qt subprocess."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from tests.test_setting_reset_isolated import _RUNNER as _BASE_RUNNER

_EXTRA = "\nclass ReplyTimeScopeAndOverflow(unittest.TestCase):\n def setUp(self):ResetRealConfigRegression.setUp(self)\n def tearDown(self):ResetRealConfigRegression.tearDown(self)\n def test_scope_notice_is_explicit_and_wraps(self):\n  from PyQt6.QtWidgets import QLabel\n  card=cards.ReplyTimeCard();card.resize(270,260);card.show();app.processEvents()\n  try:\n   notes=[x for x in card.findChildren(QLabel) if '回复时间设置保存后' in x.text()]\n   self.assertEqual(len(notes),1);note=notes[0]\n   self.assertIn('尚未确认',note.text());self.assertIn('0–5 秒',note.text());self.assertTrue(note.wordWrap())\n   self.assertGreaterEqual(note.height(),note.heightForWidth(note.width()))\n  finally:card.close();card.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()\n def test_nonfinite_and_overflow_values_use_existing_defaults(self):\n  card=self.ui.reply_time_card\n  for value in ('NaN','nan','Infinity','-Infinity','inf','-inf','1e309','-1e309','9'*10000,'','bad'):\n   with self.subTest(value=value[:20]):\n    card.normal_edit.setText(value);card.first_edit.setText(value)\n    self.assertEqual(card.getConfig(),{'reply_time':{'normal':3,'first':2}})\n def test_finite_values_keep_existing_clamp_and_truncation(self):\n  card=self.ui.reply_time_card\n  for raw,expect in [('0',0),('5',5),('5.9',5),('-1',0),('3.9',3),('2e2',5),('1e308',5),('-1e308',0)]:\n   with self.subTest(value=raw):\n    card.normal_edit.setText(raw);card.first_edit.setText(raw)\n    self.assertEqual(card.getConfig(),{'reply_time':{'normal':expect,'first':expect}})\n def test_full_settings_save_with_overflow_preserves_other_data(self):\n  self.ui.reply_time_card.normal_edit.setText('1e309');self.ui.reply_time_card.first_edit.setText('-Infinity')\n  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)\n  data=json.loads(self.path.read_text(encoding='utf8'))\n  self.assertEqual(data['reply_time'],{'normal':3,'first':2});self.assertEqual(data['JEV'],self.original['JEV']);self.assertEqual(data['llm'],self.original['llm'])\n def test_set_config_valid_values_still_roundtrip(self):\n  c=self.ui.reply_time_card;c.setConfig({'reply_time':{'normal':0,'first':5}})\n  self.assertEqual(c.getConfig(),{'reply_time':{'normal':0,'first':5}})\n"

class ReplyTimeScopeIsolated(unittest.TestCase):
    def test_behavior_at_supported_scales(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="reply-scope-edge-") as folder:
            root = Path(folder); (root / "ui").mkdir(); (root / "ui" / "__init__.py").write_text("",encoding="utf8")
            for rel in ("config.py", "ui/setting_ui.py", "ui/onedesk_settings_cards.py"):
                shutil.copy2(source / rel, root / rel)
            marker = "if __name__=='__main__':unittest.main(verbosity=2)"
            self.assertEqual(_BASE_RUNNER.count(marker),1)
            code=_BASE_RUNNER.replace(marker,_EXTRA+"\nif __name__=='__main__':unittest.main(verbosity=2,defaultTest='ReplyTimeScopeAndOverflow')")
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
