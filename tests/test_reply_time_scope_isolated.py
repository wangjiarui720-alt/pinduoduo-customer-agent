"""Reply-time scope and numeric edge behavior in an isolated Qt subprocess."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from tests.test_setting_reset_isolated import _RUNNER as _BASE_RUNNER

_EXTRA = "\nclass ReplyTimeScopeAndOverflow(unittest.TestCase):\n def setUp(self):ResetRealConfigRegression.setUp(self)\n def tearDown(self):ResetRealConfigRegression.tearDown(self)\n def test_scope_notice_is_explicit_and_wraps(self):\n  from PyQt6.QtWidgets import QLabel\n  card=cards.ReplyTimeCard();card.resize(270,260);card.show();app.processEvents()\n  try:\n   notes=[x for x in card.findChildren(QLabel) if '未启用单店回复节奏时' in x.text()]\n   self.assertEqual(len(notes),1);note=notes[0]\n   self.assertIn('拼多多和抖音',note.text());self.assertIn('0–5 秒',note.text());self.assertTrue(note.wordWrap())\n   self.assertGreaterEqual(note.height(),note.heightForWidth(note.width()))\n  finally:card.close();card.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()\n def test_nonfinite_and_overflow_values_use_existing_defaults(self):\n  card=self.ui.reply_time_card\n  for value in ('NaN','nan','Infinity','-Infinity','inf','-inf','1e309','-1e309','9'*10000,'','bad'):\n   with self.subTest(value=value[:20]):\n    card.normal_edit.setText(value);card.first_edit.setText(value)\n    self.assertEqual(card.getConfig(),{'reply_time':{'normal':3,'first':2}})\n def test_finite_values_keep_existing_clamp_and_truncation(self):\n  card=self.ui.reply_time_card\n  for raw,expect in [('0',0),('5',5),('5.9',5),('-1',0),('3.9',3),('2e2',5),('1e308',5),('-1e308',0)]:\n   with self.subTest(value=raw):\n    card.normal_edit.setText(raw);card.first_edit.setText(raw)\n    self.assertEqual(card.getConfig(),{'reply_time':{'normal':expect,'first':expect}})\n def test_full_settings_save_with_overflow_preserves_other_data(self):\n  self.ui.reply_time_card.normal_edit.setText('1e309');self.ui.reply_time_card.first_edit.setText('-Infinity')\n  self.ui.onSaveConfig();self.assertTrue(self.ui._settings_load_ok)\n  data=json.loads(self.path.read_text(encoding='utf8'))\n  self.assertEqual(data['reply_time'],{'normal':3,'first':2});self.assertEqual(data['JEV'],self.original['JEV']);self.assertEqual(data['llm'],self.original['llm'])\n def test_set_config_valid_values_still_roundtrip(self):\n  c=self.ui.reply_time_card;c.setConfig({'reply_time':{'normal':0,'first':5}})\n  self.assertEqual(c.getConfig(),{'reply_time':{'normal':0,'first':5}})\n"

_PACING_SAVE = r"""
class GlobalPacingSaveTests(unittest.TestCase):
    def setUp(self):
        ResetRealConfigRegression.setUp(self)
        spec = importlib.util.spec_from_file_location(
            'core.reception_settings', ROOT / 'core' / 'reception_settings.py')
        self.reader = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.reader)
        module_patch = patch.dict(sys.modules, {'core.reception_settings': self.reader})
        module_patch.start()
        self.addCleanup(module_patch.stop)

    def tearDown(self):
        ResetRealConfigRegression.tearDown(self)

    def test_both_pacing_cards_apply_without_submitting_other_drafts(self):
        original = copy.deepcopy(self.original)
        original['llm']['api_key'] = ''
        original['reply_time'] = {'normal': 3, 'first': 2, 'future': 'preserve'}
        original['human_coop'] = {'enabled': False, 'wait': 30}
        self.path.write_text(json.dumps(original, ensure_ascii=False), encoding='utf8')
        self.real.reload()
        self.ui.loadConfig()
        self.assertTrue(self.ui._settings_load_ok)

        reply = self.ui.reply_time_card
        coop = self.ui.human_coop_card
        reply.first_edit.setText("9")
        reply.normal_edit.setText("无效")
        self.assertIn("普通回复延迟保存后使用 3 秒", reply.delay_feedback.text())
        self.assertIn("首次问候延迟保存后使用 5 秒", reply.first_edit.accessibleDescription())
        reply.first_edit.setText('4')
        reply.normal_edit.setText('1')
        self.assertTrue(reply.delay_feedback.isHidden())
        coop.enable_switch.setChecked(True)
        coop.wait_edit.setText("150")
        self.assertIn("将保存为 120 秒", coop.wait_edit.accessibleDescription())
        coop.wait_edit.setText("无效")
        self.assertIn("将保存为 30 秒", coop.wait_feedback.text())
        coop.wait_edit.setText('45')
        self.assertTrue(coop.wait_feedback.isHidden())
        self.assertIn("首问至少等待 49 秒，追问至少等待 46 秒", coop.draft_status.text())
        self.assertFalse(coop.draft_status.isHidden())
        self.ui.keyword_handoff_card.add_edit.setText('未添加的关键词')
        before = self.path.read_bytes()

        self.assertEqual(self.reader.global_earliest_send_at(100.0, True, self.real), 102.0)
        self.assertEqual(self.path.read_bytes(), before)
        with patch.object(self.ui.scene_prompt_config_card, 'savePrompts') as prompts:
            coop.save_btn.click()
            prompts.assert_not_called()
        expected = copy.deepcopy(original)
        expected['reply_time'].update(normal=1, first=4)
        expected['human_coop'].update(enabled=True, wait=45)
        self.assertEqual(json.loads(self.path.read_text(encoding='utf8')), expected)
        self.assertEqual(self.reader.global_earliest_send_at(100.0, True, self.real), 149.0)
        self.assertEqual(self.reader.global_earliest_send_at(100.0, False, self.real), 146.0)
        self.assertIn('49 秒', coop.saved_status.text())
        self.assertIn('46 秒', coop.saved_status.text())
        self.assertTrue(coop.draft_status.isHidden())
        self.assertEqual(self.ui.keyword_handoff_card.add_edit.text(), '未添加的关键词')
        with patch.object(self.real, 'update', wraps=self.real.update) as update:
            coop.save_btn.click()
            update.assert_not_called()

    def test_failed_write_and_stale_file_preserve_both_drafts(self):
        before = self.path.read_bytes()
        reply = self.ui.reply_time_card
        coop = self.ui.human_coop_card
        reply.first_edit.setText('4')
        coop.wait_edit.setText('45')
        with patch.object(self.real, 'save', return_value=False):
            coop.save_btn.click()
        self.assertEqual(self.path.read_bytes(), before)
        self.assertEqual(self.real.get('reply_time'), self.original['reply_time'])
        self.assertEqual(self.real.get('human_coop'), self.original['human_coop'])
        self.assertIn('已读回原设置', coop.save_feedback.text())

        external = json.loads(before.decode('utf8'))
        external['reply_time']['first'] = 0
        self.path.write_text(json.dumps(external, ensure_ascii=False), encoding='utf8')
        self.real.reload()
        with patch.object(self.real, 'update', wraps=self.real.update) as update:
            coop.save_btn.click()
            update.assert_not_called()
        self.assertEqual(self.real.get('reply_time.first'), 0)
        self.assertEqual(reply.first_edit.text(), '4')
        self.assertEqual(coop.wait_edit.text(), '45')
        self.assertIn('待核验', coop.saved_status.text())
"""


class ReplyTimeScopeIsolated(unittest.TestCase):
    def test_behavior_at_supported_scales(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="reply-scope-edge-") as folder:
            root = Path(folder); (root / "ui").mkdir(); (root / "ui" / "__init__.py").write_text("",encoding="utf8")
            (root / "core").mkdir()
            for rel in ("config.py", "ui/setting_ui.py", "ui/onedesk_settings_cards.py", "core/reception_settings.py"):
                shutil.copy2(source / rel, root / rel)
            marker = "if __name__=='__main__':unittest.main(verbosity=2)"
            self.assertEqual(_BASE_RUNNER.count(marker),1)
            code = _BASE_RUNNER.replace(
                marker, _EXTRA + _PACING_SAVE + "\nif __name__=='__main__':"
                "unittest.main(verbosity=2, defaultTest=['ReplyTimeScopeAndOverflow', 'GlobalPacingSaveTests'])")
            script=root/'runner.py';script.write_text(code,encoding='utf8')
            env={key:os.environ[key] for key in ('SYSTEMROOT','WINDIR','PATH','COMSPEC') if key in os.environ}
            env.update({'QT_QPA_PLATFORM':'offscreen','PYTHONUTF8':'1','PYTHONDONTWRITEBYTECODE':'1','CODEX_PROJECT_ROOT':str(root),'CODEX_SETTINGS_CANDIDATE':str(root/'ui'/'setting_ui.py')})
            for key in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):env[key]=str(root)
            for scale in ('1','1.5'):
                with self.subTest(scale=scale):
                    env['QT_SCALE_FACTOR']=scale
                    result=subprocess.run([sys.executable,str(script)],cwd=root,env=env,capture_output=True,text=True,encoding='utf8',errors='replace',timeout=90)
                    self.assertEqual(result.returncode,0,result.stdout+'\n'+result.stderr)
                    self.assertIn('Ran 7 tests',result.stderr)
if __name__=='__main__':unittest.main()
