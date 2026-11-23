"""Scene prompt conflict behavior using an isolated cwd and fake files."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHILD_TESTS = r'''
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PyQt6.QtWidgets import QApplication, QMessageBox
from qfluentwidgets import InfoBar
from ui.setting_ui import SettingUI


class SceneExternalChanges(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.paths = patch('ui.setting_ui.get_resource_path', side_effect=lambda name: self.root / name)
        self.paths.start()
        self.load = patch.object(SettingUI, 'loadConfig')
        self.load.start()
        self.widget = SettingUI()
        # loadConfig 被 patch 后保存守卫（_settings_load_ok/disk digest/三组
        # 指纹）从未写入——显式放行，_read_verified_config_file stub 为一致
        # digest 让保存前后校验通过（见 test_setting_business_hours_scope 同款）。
        self.widget._settings_load_ok = True
        self.widget._settings_disk_digest = b'stub-digest'
        self.widget._settings_other_fingerprints = {}
        self.widget._settings_parity_fingerprints = {}
        self.widget._settings_llm_fingerprints = {}
        self.widget._scene_digest_stub = patch('ui.setting_ui._read_verified_config_file',
                                               return_value=(b'stub-digest', {}))
        self.widget._scene_digest_stub.start()
        self.card = self.widget.scene_prompt_config_card
        self.widget.llm_config_card.setConfig({'api_key': 'fake-primary', 'model_name': 'fake-model'})
        self.widget.shipping_policy_card.setConfig({'shipping_policy': {
            'origin': 'test', 'dispatch_hours': 24, 'presale_rule': 'test', 'carrier': 'test'}})

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()
        self.widget._scene_digest_stub.stop()
        self.load.stop()
        self.paths.stop()
        self.folder.cleanup()

    def path(self, key):
        return self.root / self.card.PROMPT_FILES[key]

    def put(self, key, value):
        path = self.path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value.encode('utf-8'))

    def save(self, update_side_effect=None):
        with patch('ui.setting_ui.config.update', side_effect=update_side_effect) as update, \
             patch('ui.setting_ui.config.get', return_value=''), \
             patch.object(QMessageBox, 'warning') as warning, \
             patch.object(QMessageBox, 'critical') as critical, \
             patch.object(InfoBar, 'success') as success:
            self.widget.onSaveConfig()
        return update, warning, critical, success

    def test_unedited_external_change_is_not_overwritten(self):
        self.put('presale', '原售前')
        self.put('aftersale', '原售后')
        self.card.loadPrompts()
        self.put('presale', '其他程序新售前')
        self.card.aftersale_edit.setPlainText('我的售后')
        update, warning, critical, success = self.save()
        update.assert_called_once()
        warning.assert_not_called()
        critical.assert_not_called()
        success.assert_called_once()
        self.assertEqual(self.path('presale').read_text(encoding='utf-8'), '其他程序新售前')
        self.assertEqual(self.path('aftersale').read_text(encoding='utf-8').strip(), '我的售后')
        self.assertFalse(self.path('insale').exists())

    def test_changed_draft_conflict_blocks_config_and_can_accept_or_reload(self):
        self.put('insale', '原售中')
        self.card.loadPrompts()
        self.card.insale_edit.setPlainText('我的售中草稿')
        self.card.presale_edit.setPlainText('另一个草稿')
        self.put('insale', '外部售中')
        update, warning, critical, success = self.save()
        update.assert_not_called()
        critical.assert_not_called()
        success.assert_not_called()
        warning.assert_called_once()
        self.assertIn('文件已被其他程序修改', self.card.read_warning.text())
        self.assertEqual(self.card.insale_edit.toPlainText(), '我的售中草稿')
        self.assertFalse(self.path('presale').exists())
        with patch.object(self.card, '_choose_failed_scene_resolution', return_value='later'):
            self.card.retryFailedPrompts()
        self.assertFalse(self.card.validatePrompts())
        with patch.object(self.card, '_choose_failed_scene_resolution', return_value='disk'):
            self.card.retryFailedPrompts()
        self.assertEqual(self.card.insale_edit.toPlainText(), '外部售中')
        self.assertEqual(self.card.presale_edit.toPlainText(), '另一个草稿')
        update, _, critical, success = self.save()
        update.assert_called_once()
        critical.assert_not_called()
        success.assert_called_once()
        self.assertEqual(self.path('insale').read_text(encoding='utf-8'), '外部售中')

    def test_missing_then_external_creation_and_explicit_draft_overwrite(self):
        self.card.loadPrompts()
        self.card.presale_edit.setPlainText('我的新增')
        self.put('presale', '')
        update, warning, _, _ = self.save()
        update.assert_not_called()
        warning.assert_called_once()
        self.assertEqual(self.path('presale').read_bytes(), b'')
        with patch.object(self.card, '_choose_failed_scene_resolution', return_value='draft'):
            self.card.retryFailedPrompts()
        update, _, critical, success = self.save()
        update.assert_called_once()
        critical.assert_not_called()
        success.assert_called_once()
        self.assertEqual(self.path('presale').read_text(encoding='utf-8').strip(), '我的新增')

    def test_external_change_after_preflight_blocks_scene_write(self):
        self.put('presale', '原售前')
        self.card.loadPrompts()
        self.card.presale_edit.setPlainText('我的草稿')
        update, warning, critical, success = self.save(
            update_side_effect=lambda *a, **kw: self.put('presale', '保存期间外部更新'))
        update.assert_called_once()
        warning.assert_not_called()
        success.assert_not_called()
        critical.assert_called_once()
        self.assertIn('配置保存请求已执行', critical.call_args.args[2])
        self.assertEqual(self.path('presale').read_text(encoding='utf-8'), '保存期间外部更新')
        self.assertEqual(self.card.presale_edit.toPlainText(), '我的草稿')

    def test_read_error_before_save_preserves_draft_and_other_configuration(self):
        self.put('presale', '原售前')
        self.card.loadPrompts()
        self.card.presale_edit.setPlainText('我的草稿')
        original = self.card._read_prompt
        def read(path):
            if path == self.card.PROMPT_FILES['presale']:
                raise PermissionError('fake')
            return original(path)
        with patch.object(self.card, '_read_prompt', side_effect=read):
            update, warning, critical, success = self.save()
        update.assert_not_called()
        warning.assert_called_once()
        critical.assert_not_called()
        success.assert_not_called()
        self.assertEqual(self.path('presale').read_text(encoding='utf-8'), '原售前')
        self.assertEqual(self.card.presale_edit.toPlainText(), '我的草稿')

    def test_crlf_and_trailing_newlines_keep_correct_disk_baseline(self):
        self.put('presale', '原始\r\n内容\r\n')
        self.card.loadPrompts()
        # An untouched CRLF file is never rewritten.
        self.card.savePrompts()
        self.assertEqual(self.path('presale').read_bytes(), '原始\r\n内容\r\n'.encode('utf-8'))
        self.card.presale_edit.setPlainText('更新\r\n第二行\r\n\r\n')
        self.card.savePrompts()
        expected = ('更新\n第二行\n'.replace('\n', os.linesep)).encode('utf-8')
        self.assertEqual(self.path('presale').read_bytes(), expected)
        self.assertEqual(self.card._prompt_baselines['presale'], expected.decode('utf-8'))
        self.assertTrue(self.card.validatePrompts())
        self.card.presale_edit.setPlainText('第二次更新')
        self.assertTrue(self.card.validatePrompts())
        with patch('ui.setting_ui.os.linesep', '\r\n'):
            self.assertEqual(self.card._written_prompt_text('甲\n乙\n\n'), '甲\r\n乙\r\n')

unittest.main(verbosity=2)
'''


class IsolatedSceneExternalChanges(unittest.TestCase):
    def test_external_scene_changes(self):
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as cwd:
            env = os.environ.copy()
            env['QT_QPA_PLATFORM'] = 'offscreen'
            env['PYTHONPATH'] = str(root)
            result = subprocess.run([sys.executable, '-X', 'utf8', '-c', CHILD_TESTS],
                                    cwd=cwd, env=env, capture_output=True,
                                    text=True, encoding='utf-8', timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
