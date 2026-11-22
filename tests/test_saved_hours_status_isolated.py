"""Saved business-hours status checks, using the isolated reset harness."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from tests.test_setting_reset_isolated import _RUNNER as _BASE_RUNNER

_EXTRA = "class SavedHoursStatusRegression(SettingsUITest):\n def load_saved(self,value):\n  self.config.data=copy.deepcopy(BASE);self.config.data['business_hours']=copy.deepcopy(value);self.config.sync();self.ui.loadConfig();self.assertTrue(self.ui._settings_load_ok)\n def status(self):return self.ui.business_hours_card.saved_status_note.text()\n def test_saved_incomplete_equal_cross_midnight_and_truthiness(self):\n  for data,warn in [({'enforce':True},True),({'start':'08:00','enforce':True},True),({'end':'18:00','enforce':True},True),({'start':'08:00','end':'08:00','enforce':True},True),({'start':'22:00','end':'08:00','enforce':True},False),({'enforce':False},False),({'enforce':'false'},True)]:\n   with self.subTest(data=data):self.load_saved(data);self.assertEqual('不限制' in self.status(),warn)\n def test_unsaved_edit_preserves_last_verified_warning(self):\n  self.load_saved({'enforce':True});old=self.status()\n  self.ui.business_hours_card.enforce_switch.setChecked(False);self.ui.business_hours_card.start_time_picker.setTime(u.QTime(9,15));self.ui.business_hours_card.end_time_picker.setTime(u.QTime(20,15))\n  self.assertEqual(self.status(),old);self.assertIn('上次核验的已保存',old);self.assertIn('如需启用，请修改缺失的时间后保存',old)\n def test_unsaved_switch_on_does_not_claim_applied(self):\n  self.load_saved({'enforce':False});self.ui.business_hours_card.enforce_switch.setChecked(True)\n  self.assertEqual(self.status(),'');self.assertIn('保存后生效',self.ui.business_hours_card.scope_note.text())\n def test_save_updates_from_written_snapshot(self):\n  self.load_saved({'enforce':True});self.ui.business_hours_card.start_time_picker.setTime(u.QTime(9,15));self.ui.business_hours_card.end_time_picker.setTime(u.QTime(20,15))\n  self.ui.onSaveConfig();self.assertEqual(self.status(),'');self.assertEqual(self.config.saved['business_hours'],{'enforce':True,'start':'09:15','end':'20:15'})\n def test_save_error_is_unknown_and_validation_error_keeps_old_snapshot(self):\n  self.load_saved({'enforce':True});old=self.status();self.ui.business_hours_card.start_time_picker.setTime(u.QTime(9,0));self.ui.business_hours_card.end_time_picker.setTime(u.QTime(9,0))\n  self.ui.onSaveConfig();self.assertEqual(self.status(),old);self.assertIsNone(self.config.saved)\n  self.ui.business_hours_card.end_time_picker.setTime(u.QTime(20,0));self.config.fail_save=True;self.ui.onSaveConfig();self.assertIn('无法核验',self.status())\n def test_partial_scene_failure_reflects_written_config(self):\n  self.load_saved({'enforce':True});self.ui.business_hours_card.start_time_picker.setTime(u.QTime(9,15));self.ui.business_hours_card.end_time_picker.setTime(u.QTime(20,15))\n  self.ui.scene_prompt_config_card.savePrompts=lambda:(_ for _ in ()).throw(u.ScenePromptSaveError('fake'));self.ui.onSaveConfig()\n  self.assertTrue(self.ui._settings_load_ok);self.assertEqual(self.status(),'');self.assertTrue(self.config.saved['business_hours']['enforce'])\n def test_reset_failure_is_unknown(self):\n  self.load_saved({'enforce':True});self.config.config_path.write_text('{',encoding='utf8')\n  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()\n  self.assertFalse(self.ui._settings_load_ok);self.assertIn('无法核验',self.status())\n def test_reset_success_uses_new_saved_snapshot(self):\n  self.load_saved({'enforce':True});data=copy.deepcopy(self.config.data);data['business_hours']={'enforce':True,'start':'22:00','end':'08:00'}\n  self.config.config_path.write_text(json.dumps(data),encoding='utf8');self.config.reload=lambda:setattr(self.config,'data',copy.deepcopy(data))\n  with patch.object(u.QMessageBox,'question',return_value=u.QMessageBox.StandardButton.Yes):self.ui.onResetConfig()\n  self.assertTrue(self.ui._settings_load_ok);self.assertEqual(self.status(),'')\n def test_accessibility_and_dependency_error(self):\n  self.load_saved({'enforce':True});note=self.ui.business_hours_card.saved_status_note\n  self.assertEqual(note.accessibleName(),note.text());self.assertEqual(note.toolTip(),note.text())\n  with patch.dict(sys.modules,{'core.reception_business_hours':None}):self.ui.business_hours_card.set_saved_status(self.config.data)\n  self.assertIn('无法核验',self.status())\n def test_default_display_without_change_does_not_claim_applied(self):\n  self.load_saved({'enforce':True});self.ui.onSaveConfig()\n  self.assertEqual(self.config.saved['business_hours'],{'enforce':True});self.assertIn('不限制',self.status())\n def test_equal_times_explains_adjustment_not_missing_time(self):\n  self.load_saved({'start':'08:00','end':'08:00','enforce':True})\n  self.assertIn('起止相同',self.status());self.assertIn('调整起止时间并保存',self.status())\n"

class SavedHoursStatusIsolation(unittest.TestCase):
    def test_status_at_supported_scales(self):
        root=Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="settings-hours-status-") as folder:
            sandbox=Path(folder)
            (sandbox/"ui").mkdir();(sandbox/"core").mkdir()
            (sandbox/"ui"/"__init__.py").write_text("",encoding="utf8")
            for relative in ("config.py","ui/setting_ui.py","ui/onedesk_settings_cards.py","core/reception_business_hours.py"):
                shutil.copy2(root/relative,sandbox/relative)
            code=_BASE_RUNNER.replace("core=types.ModuleType('core');core.__path__=[];sys.modules['core']=core", "core=types.ModuleType('core');core.__path__=[str(ROOT/'core')];sys.modules['core']=core")
            marker="if __name__=='__main__':unittest.main(verbosity=2)"
            self.assertEqual(code.count(marker),1)
            code=code.replace(marker,_EXTRA+"if __name__=='__main__':unittest.main(verbosity=2,defaultTest='SavedHoursStatusRegression')")
            script=sandbox/"run_status.py";script.write_text(code,encoding="utf8")
            env={key:os.environ[key] for key in ("SYSTEMROOT","WINDIR","PATH","COMSPEC") if key in os.environ}
            env.update({"QT_QPA_PLATFORM":"offscreen","PYTHONUTF8":"1","PYTHONDONTWRITEBYTECODE":"1", "CODEX_PROJECT_ROOT":str(sandbox),"CODEX_SETTINGS_CANDIDATE":str(sandbox/"ui"/"setting_ui.py")})
            for key in ("USERPROFILE","APPDATA","LOCALAPPDATA","TEMP","TMP","HOME","XDG_CONFIG_HOME","XDG_CACHE_HOME"):env[key]=str(sandbox)
            for scale in ("1","1.5"):
                with self.subTest(scale=scale):
                    env["QT_SCALE_FACTOR"]=scale
                    result=subprocess.run([sys.executable,str(script)],cwd=sandbox,env=env,capture_output=True,text=True,encoding="utf8",errors="replace",timeout=120)
                    self.assertEqual(result.returncode,0,result.stdout+"\n"+result.stderr)
                    self.assertIn("Ran 12 tests",result.stderr)
if __name__=="__main__":unittest.main()
