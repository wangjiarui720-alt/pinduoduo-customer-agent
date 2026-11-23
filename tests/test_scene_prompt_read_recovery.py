"""Scene prompt failure recovery against isolated temporary files only."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


CHILD_TESTS = r'''
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QApplication, QMessageBox
from qfluentwidgets import InfoBar
from ui.setting_ui import SettingUI, ScenePromptSaveError


class SceneReadRecoveryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.path_patch = patch('ui.setting_ui.get_resource_path', side_effect=lambda path: self.root / path)
        self.path_patch.start()
        self.load_patch = patch.object(SettingUI, 'loadConfig')
        self.load_patch.start()
        self.widget = SettingUI()
        # loadConfig 被 patch 后保存守卫（_settings_load_ok/digest/指纹）
        # 从未写入——不 stub 会在 onSaveConfig 前置校验弹出真模态
        # QMessageBox（子进程无人点击 → 挂死 90s 超时）。
        self.widget._settings_load_ok = True
        self.widget._settings_disk_digest = b'stub-digest'
        self.widget._settings_other_fingerprints = {}
        self.widget._settings_parity_fingerprints = {}
        self.widget._settings_llm_fingerprints = {}
        self.digest_stub = patch('ui.setting_ui._read_verified_config_file',
                                 return_value=(b'stub-digest', {}))
        self.digest_stub.start()
        self.widget.llm_config_card.setConfig({'api_key': 'test', 'model_name': 'test'})
        self.widget.shipping_policy_card.setConfig({'shipping_policy': {
            'origin': 'test', 'dispatch_hours': 24, 'presale_rule': 'test', 'carrier': 'test'}})
        self.card = self.widget.scene_prompt_config_card

    def tearDown(self):
        self.widget.close()
        self.widget.deleteLater()
        self.app.processEvents()
        self.digest_stub.stop()
        self.load_patch.stop()
        self.path_patch.stop()
        self.folder.cleanup()

    def put(self, key, text):
        path = self.root / self.card.PROMPT_FILES[key]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def text(self, key):
        return (self.root / self.card.PROMPT_FILES[key]).read_text(encoding='utf-8')

    def block_insale(self):
        original = self.card._read_prompt
        def read(path):
            if path == self.card.PROMPT_FILES['insale']:
                raise PermissionError('simulated')
            return original(path)
        return patch.object(self.card, '_read_prompt', side_effect=read)

    def test_missing_file_is_new_and_existing_content_roundtrips(self):
        self.put('presale', '原售前')
        self.put('aftersale', '原售后')
        self.card.loadPrompts()
        self.assertFalse(self.card.hasReadErrors())
        self.assertEqual(self.card.presale_edit.toPlainText(), '原售前')
        self.assertEqual(self.card.insale_edit.toPlainText(), '')
        self.card.insale_edit.setPlainText('新售中')
        self.card.savePrompts()
        self.assertEqual(self.text('presale'), '原售前')
        self.assertEqual(self.text('insale'), '新售中\n')
        self.assertEqual(self.text('aftersale'), '原售后')

    def test_failed_read_blocks_all_writes_then_retry_only_that_scene(self):
        for key in ('presale', 'insale', 'aftersale'):
            self.put(key, '原' + key)
        self.card.insale_edit.setPlainText('保留原输入')
        with self.block_insale():
            self.card.loadPrompts()
        self.assertTrue(self.card.hasReadErrors())
        self.assertIn('售中', self.card.read_warning.text())
        self.assertTrue(self.card.read_warning.wordWrap())
        self.assertEqual(self.card.insale_edit.toPlainText(), '保留原输入')
        self.card.presale_edit.setPlainText('未保存的售前编辑')
        with patch('ui.setting_ui.config.update') as update, \
             patch.object(QMessageBox, 'warning') as warning, \
             patch.object(InfoBar, 'success') as success:
            self.widget.onSaveConfig()
            self.widget.onSaveConfig()
        update.assert_not_called()
        success.assert_not_called()
        self.assertEqual(warning.call_count, 2)
        self.assertEqual(self.text('insale'), '原insale')
        with patch.object(self.card, '_write_prompt') as write:
            with self.assertRaises(ScenePromptSaveError):
                self.card.savePrompts()
            write.assert_not_called()
        original = self.card._read_prompt
        with patch.object(self.card, '_read_prompt', wraps=original) as read, \
             patch.object(self.card, '_choose_failed_scene_resolution', return_value='later'):
            self.card.retryFailedPrompts()
            self.assertTrue(self.card.hasReadErrors())
            self.assertEqual(self.card.insale_edit.toPlainText(), '保留原输入')
            self.assertEqual(read.call_args_list[0].args, (self.card.PROMPT_FILES['insale'],))
            self.assertEqual(read.call_count, 1)
        with patch.object(self.card, '_choose_failed_scene_resolution', return_value='draft'):
            self.card.retryFailedPrompts()
        self.assertFalse(self.card.hasReadErrors())
        self.assertEqual(self.card.insale_edit.toPlainText(), '保留原输入')
        self.assertEqual(self.card.presale_edit.toPlainText(), '未保存的售前编辑')
        self.card.savePrompts()
        self.assertEqual(self.text('presale'), '未保存的售前编辑\n')
        self.assertEqual(self.text('insale'), '保留原输入\n')

    def test_retry_can_replace_only_failed_scene_draft_with_disk(self):
        self.put('insale', '原售中')
        self.card.insale_edit.setPlainText('售中草稿')
        with self.block_insale():
            self.card.loadPrompts()
        self.card.aftersale_edit.setPlainText('其他场景草稿')
        with patch.object(self.card, '_choose_failed_scene_resolution', return_value='disk'):
            self.card.retryFailedPrompts()
        self.assertFalse(self.card.hasReadErrors())
        self.assertEqual(self.card.insale_edit.toPlainText(), '原售中')
        self.assertEqual(self.card.aftersale_edit.toPlainText(), '其他场景草稿')

    def test_dialog_offers_three_choices_and_defaults_to_later(self):
        for label, expected in (('保留草稿', 'draft'), ('载入原文件', 'disk'), ('暂不处理', 'later')):
            observed = []
            def choose():
                dialog = QApplication.activeModalWidget()
                observed.append((dialog.defaultButton().text(), [b.text() for b in dialog.buttons()]))
                next(button for button in dialog.buttons() if button.text() == label).click()
            # offscreen 下 singleShot(0) 先于 exec 的模态注册触发，
            # activeModalWidget() 返回 None → 对话框无人关闭 → 子进程挂死
            # （超时 90s）。延迟到模态就绪后再点按钮。
            QTimer.singleShot(80, choose)
            self.assertEqual(self.card._choose_failed_scene_resolution('售中'), expected)
            self.assertEqual(observed[0][0], '暂不处理')
            self.assertEqual(set(observed[0][1]), {'保留草稿', '载入原文件', '暂不处理'})

    def test_retry_without_draft_loads_file_and_repeated_failure_stays_blocked(self):
        self.put('insale', '原售中')
        with self.block_insale():
            self.card.loadPrompts()
            self.card.retryFailedPrompts()
        self.assertTrue(self.card.hasReadErrors())
        self.card.presale_edit.setPlainText('其他场景的草稿')
        with patch.object(self.card, '_choose_failed_scene_resolution') as question:
            self.card.retryFailedPrompts()
        question.assert_not_called()
        self.assertFalse(self.card.hasReadErrors())
        self.assertEqual(self.card.insale_edit.toPlainText(), '原售中')
        self.assertEqual(self.card.presale_edit.toPlainText(), '其他场景的草稿')

    def test_partial_write_failure_reports_partial_and_no_success(self):
        self.card.loadPrompts()
        self.card.presale_edit.setPlainText('修改售前')
        self.card.insale_edit.setPlainText('修改售中')
        self.card.aftersale_edit.setPlainText('修改售后')
        def write(path, content):
            if path == self.card.PROMPT_FILES['insale']:
                raise PermissionError('simulated')
            target = self.root / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(content, encoding='utf-8')
        with patch('ui.setting_ui.config.update') as update, \
             patch('ui.setting_ui.config.get', return_value=''), \
             patch.object(self.card, '_write_prompt', side_effect=write), \
             patch.object(QMessageBox, 'critical') as critical, \
             patch.object(InfoBar, 'success') as success:
            self.widget.onSaveConfig()
        update.assert_called_once()
        success.assert_not_called()
        self.assertIn('之前的场景可能已保存', critical.call_args.args[2])
        self.assertTrue((self.root / self.card.PROMPT_FILES['presale']).exists())
        self.assertFalse((self.root / self.card.PROMPT_FILES['aftersale']).exists())

    def test_reset_partial_read_warns_and_keeps_failed_scene_input(self):
        self.card.insale_edit.setPlainText('原有草稿')
        def load():
            with self.block_insale():
                self.card.loadPrompts()
        with patch('ui.setting_ui.config.reload'), \
             patch.object(self.widget, 'loadConfig', side_effect=load), \
             patch.object(QMessageBox, 'question', return_value=QMessageBox.StandardButton.Yes), \
             patch.object(InfoBar, 'warning') as warning, \
             patch.object(InfoBar, 'success') as success:
            self.widget.onResetConfig()
        success.assert_not_called()
        self.assertIn('部分场景未重置', warning.call_args.kwargs['title'])
        self.assertEqual(self.card.insale_edit.toPlainText(), '原有草稿')
        self.assertTrue(self.card.hasReadErrors())

    def test_atomic_write_and_replace_failures_preserve_original(self):
        import tempfile as tempfile_module
        path = self.root / self.card.PROMPT_FILES['presale']
        self.put('presale', '原始文件')
        original_temp = tempfile_module.NamedTemporaryFile
        class FailingWrite:
            def __init__(self, *args, **kwargs):
                self.context = original_temp(*args, **kwargs)
            def __enter__(self):
                self.file = self.context.__enter__()
                self.name = self.file.name
                return self
            def write(self, value):
                self.file.write(value[:2])
                raise OSError('simulated write failure')
            def __exit__(self, *args):
                return self.context.__exit__(*args)
        with patch('tempfile.NamedTemporaryFile', side_effect=FailingWrite):
            with self.assertRaises(OSError):
                self.card._write_prompt(self.card.PROMPT_FILES['presale'], '替换文本')
        self.assertEqual(path.read_text(encoding='utf-8'), '原始文件')
        self.assertEqual(list(path.parent.glob('.presale_prompt.txt.*.tmp')), [])
        with patch.object(Path, 'replace', side_effect=PermissionError('simulated')):
            with self.assertRaises(PermissionError):
                self.card._write_prompt(self.card.PROMPT_FILES['presale'], '替换文本')
        self.assertEqual(path.read_text(encoding='utf-8'), '原始文件')
        self.assertEqual(list(path.parent.glob('.presale_prompt.txt.*.tmp')), [])

    def test_symlink_path_is_refused_without_replacement(self):
        path = self.root / self.card.PROMPT_FILES['presale']
        self.put('presale', '原始文件')
        with patch.object(Path, 'is_symlink', return_value=True), \
             patch.object(Path, 'replace') as replace:
            with self.assertRaises(OSError):
                self.card._write_prompt(self.card.PROMPT_FILES['presale'], '替换文本')
        replace.assert_not_called()
        self.assertEqual(path.read_text(encoding='utf-8'), '原始文件')
        self.assertEqual(list(path.parent.glob('.presale_prompt.txt.*.tmp')), [])


unittest.main(verbosity=2)
'''


class IsolatedSceneReadRecoveryTests(unittest.TestCase):
    def test_scene_read_recovery_in_isolated_working_directory(self):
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
