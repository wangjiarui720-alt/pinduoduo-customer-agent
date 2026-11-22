"""Template export through the real exchange validator, using temporary data."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6 import sip
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QFileDialog

from core.reception_reply_strategies import ReceptionReplyStrategyError, ReceptionReplyStrategyStore
from ui.reception_strategy_editor import ReceptionStrategyEditorUI


class StrategyTemplateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.store = ReceptionReplyStrategyStore(self.root / 'rules.json')
        self.rule = self.store.save_rule({'name': '已存规则', 'keywords': ['咨询'], 'reply': '已有内容'})
        self.before = self.store.path.read_bytes()
        host = SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: []))
        self.ui = ReceptionStrategyEditorUI(host, store=self.store)
        self.ui.refresh_rules(select_id=self.rule['id'])
        self.ui.reply_edit.setPlainText('未保存的草稿')
        self.changed = Mock()
        self.ui.rules_changed.connect(self.changed)
        self.target = self.root / 'template.json'

    def tearDown(self):
        if not sip.isdeleted(self.ui):
            self.ui.close()
            self.ui.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def test_template_imports_disabled_and_has_a_fresh_id(self):
        other = self.root / 'second.json'
        self.assertTrue(self.ui.download_template(path=self.target))
        self.assertTrue(self.ui.download_template(path=other))
        first = json.loads(self.target.read_text(encoding='utf-8'))
        second = json.loads(other.read_text(encoding='utf-8'))
        self.assertNotEqual(first['rules'][0]['id'], second['rules'][0]['id'])
        self.assertNotIn('enabled', first['rules'][0])
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存的草稿')
        self.changed.assert_not_called()
        imported = self.store.import_rules(self.target)
        self.assertEqual(len(imported), 1)
        self.assertIs(imported[0]['enabled'], False)
        self.assertIs(imported[0]['direct_reply'], False)
        after = self.store.path.read_bytes()
        with self.assertRaises(ReceptionReplyStrategyError):
            self.store.import_rules(self.target)
        self.assertEqual(self.store.path.read_bytes(), after)

    def test_live_store_and_hardlink_destinations_are_rejected(self):
        alias = self.root / 'alias.json'
        os.link(self.store.path, alias)
        self.assertFalse(self.ui.download_template(path=self.store.path))
        self.assertFalse(self.ui.download_template(path=alias))
        self.assertFalse(self.ui.download_template(path=self.root))
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertTrue(self.ui.template_button.isEnabled())
        self.changed.assert_not_called()

    def test_cancel_and_modal_reentry_do_not_write(self):
        with patch.object(QFileDialog, 'getSaveFileName', return_value=('', '')):
            self.assertFalse(self.ui.download_template())
        self.assertFalse(self.target.exists())
        nested = self.root / 'nested.json'
        def chooser(*_args, **_kwargs):
            self.assertFalse(self.ui.download_template(path=nested))
            self.assertFalse(self.ui.save_rule())
            self.assertFalse(self.ui.import_rules(path=nested))
            return str(self.target), ''
        with patch.object(QFileDialog, 'getSaveFileName', side_effect=chooser):
            self.assertTrue(self.ui.download_template())
        self.assertFalse(nested.exists())
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存的草稿')
        self.changed.assert_not_called()

    def test_template_button_opens_chooser_and_creates_new_file(self):
        with patch.object(QFileDialog, 'getSaveFileName', return_value=(str(self.target), '')) as choose:
            self.ui.template_button.click()
        choose.assert_called_once()
        self.assertTrue(self.target.is_file())
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.changed.assert_not_called()

    def test_editor_changes_in_chooser_cancel_without_losing_new_draft(self):
        def chooser(*_args, **_kwargs):
            self.ui.reply_edit.setPlainText('后续草稿')
            return str(self.target), ''
        with patch.object(QFileDialog, 'getSaveFileName', side_effect=chooser):
            self.assertFalse(self.ui.download_template())
        self.assertFalse(self.target.exists())
        self.assertEqual(self.ui.reply_edit.toPlainText(), '后续草稿')
        self.assertEqual(self.ui._drafts[self.rule['id']]['reply'], '后续草稿')
        self.assertEqual(self.store.path.read_bytes(), self.before)

    def test_write_then_exception_locks_repeat_until_page_reopened(self):
        original_dump = json.dump
        def write_then_fail(payload, handle, **kwargs):
            original_dump(payload, handle, **kwargs)
            handle.flush()
            raise OSError('private data')
        with patch('ui.reception_strategy_editor.json.dump', side_effect=write_then_fail):
            self.assertFalse(self.ui.download_template(path=self.target))
        self.assertTrue(self.target.exists())
        self.assertIn('结果待核验', self.ui.status.text())
        self.assertNotIn('private data', self.ui.status.text())
        self.assertFalse(self.ui.template_button.isEnabled())
        self.assertFalse(self.ui.excel_template_button.isEnabled())
        self.assertFalse(self.ui.download_template(path=self.root / 'repeat.json'))
        self.ui.refresh_rules()
        self.assertFalse(self.ui.template_button.isEnabled())
        self.assertFalse(self.ui.excel_template_button.isEnabled())
        self.assertFalse(self.ui.template_warning.isHidden())
        self.assertIn('待核验', self.ui.template_warning.text())
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.changed.assert_not_called()

    def test_existing_file_and_concurrently_created_target_are_not_overwritten(self):
        existing = self.root / 'existing.json'
        existing.write_bytes(b'user data')
        self.assertFalse(self.ui.download_template(path=existing))
        self.assertEqual(existing.read_bytes(), b'user data')
        self.assertIn('未覆盖', self.ui.status.text())
        self.assertTrue(self.ui.template_button.isEnabled())
        original_open = Path.open
        def racing_open(path, mode='r', *args, **kwargs):
            if path == self.target and mode == 'x':
                with open(path, 'xb') as handle:
                    handle.write(b'concurrent data')
            return original_open(path, mode, *args, **kwargs)
        with patch.object(Path, 'open', autospec=True, side_effect=racing_open):
            self.assertFalse(self.ui.download_template(path=self.target))
        self.assertEqual(self.target.read_bytes(), b'concurrent data')
        self.assertIn('未覆盖', self.ui.status.text())
        self.assertTrue(self.ui.template_button.isEnabled())
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.changed.assert_not_called()

    def test_editor_change_during_write_keeps_new_draft(self):
        original_dump = json.dump
        def reenter(payload, handle, **kwargs):
            self.ui.reply_edit.setPlainText('写入期间的新草稿')
            return original_dump(payload, handle, **kwargs)
        with patch('ui.reception_strategy_editor.json.dump', side_effect=reenter):
            self.assertTrue(self.ui.download_template(path=self.target))
        self.assertTrue(self.target.exists())
        self.assertIn('生成期间编辑内容或选择已变化', self.ui.status.text())
        self.assertEqual(self.ui.reply_edit.toPlainText(), '写入期间的新草稿')
        self.assertEqual(self.ui._drafts[self.rule['id']]['reply'], '写入期间的新草稿')
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.changed.assert_not_called()

    def test_narrow_toolbar_template_and_other_actions_reachable(self):
        self.ui.show()
        for width in (1100, 320, 1100):
            self.ui.resize(width, 700)
            QTest.qWait(50)
            if width == 320:
                # Ensure the preceding wide layout did not pin a large minimum
                # width and silently defeat the requested narrow resize.
                self.assertLessEqual(self.ui.width(), 350)
            for button in (self.ui.new_button, self.ui.template_button, self.ui.import_button,
                           self.ui.export_button, self.ui.refresh_button):
                button.setFocus(Qt.FocusReason.TabFocusReason)
                self.app.processEvents()
                rect = button.rect().translated(button.mapTo(self.ui.tools_scroll.viewport(), button.rect().topLeft()))
                self.assertTrue(self.ui.tools_scroll.viewport().rect().contains(rect),
                                f'{width}: {button.text()}')
        self.assertEqual(self.store.path.read_bytes(), self.before)
        self.assertEqual(self.ui.reply_edit.toPlainText(), '未保存的草稿')


class StrategyTemplateLifetimeTests(unittest.TestCase):
    def test_window_destruction_in_file_dialog_and_write_callbacks(self):
        script = r'''
import json, sys, tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from PyQt6 import sip
from PyQt6.QtWidgets import QApplication, QFileDialog
from core.reception_reply_strategies import ReceptionReplyStrategyStore
from ui.reception_strategy_editor import ReceptionStrategyEditorUI
app = QApplication([])
with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    store = ReceptionReplyStrategyStore(root / 'rules.json')
    store.save_rule({'name':'示例', 'keywords':['咨询'], 'reply':'答复'})
    before = store.path.read_bytes()
    ui = ReceptionStrategyEditorUI(SimpleNamespace(registry=SimpleNamespace(list_sessions=lambda: [])), store=store)
    target = root / 'template.json'
    scenario = sys.argv[1]
    if scenario == 'chooser':
        def choose(*args, **kwargs):
            sip.delete(ui)
            return str(target), ''
        with patch.object(QFileDialog, 'getSaveFileName', side_effect=choose):
            assert ui.download_template() is False
        assert not target.exists()
    elif scenario == 'exists':
        original_open = Path.open
        def blocked(path, mode='r', *args, **kwargs):
            if path == target and mode == 'x':
                sip.delete(ui)
                raise FileExistsError()
            return original_open(path, mode, *args, **kwargs)
        with patch.object(Path, 'open', autospec=True, side_effect=blocked):
            assert ui.download_template(path=target) is False
        assert not target.exists()
    else:
        original_dump = json.dump
        def close_during_write(payload, handle, **kwargs):
            sip.delete(ui)
            return original_dump(payload, handle, **kwargs)
        with patch('ui.reception_strategy_editor.json.dump', side_effect=close_during_write):
            assert ui.download_template(path=target) is True
        assert target.exists()
    assert store.path.read_bytes() == before
'''
        env = {key: os.environ[key] for key in ('PATH', 'SystemRoot', 'WINDIR', 'TEMP', 'TMP') if key in os.environ}
        env.update(QT_QPA_PLATFORM='offscreen', PYTHONUTF8='1')
        for scenario in ('chooser', 'exists', 'write'):
            with self.subTest(scenario=scenario):
                result = subprocess.run([sys.executable, '-X', 'utf8', '-c', script, scenario],
                                        cwd=str(Path(__file__).resolve().parents[1]), env=env,
                                        capture_output=True, text=True, encoding='utf-8',
                                        errors='replace', timeout=30)
                self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-1800:])


if __name__ == '__main__':
    unittest.main()
