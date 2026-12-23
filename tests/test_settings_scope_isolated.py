"""Unconfirmed settings scope notices regression using a disposable Qt subprocess."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = r'''
import importlib.util, os, platform, socket, sqlite3, subprocess, sys, types, unittest
from pathlib import Path
root = Path(__file__).resolve().parent
platform.release = lambda: '10'
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
for key in ('USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'):
    os.environ[key] = str(root)
def blocked(*args, **kwargs):
    raise AssertionError('unexpected external operation')
sqlite3.connect = blocked
socket.create_connection = blocked
socket.getaddrinfo = blocked
socket.socket.connect = blocked
socket.socket.connect_ex = blocked
subprocess.Popen = blocked
from PyQt6.QtNetwork import QNetworkAccessManager
for method in ('get', 'post', 'put', 'head', 'deleteResource', 'sendCustomRequest'):
    setattr(QNetworkAccessManager, method, blocked)
dark = types.ModuleType('darkdetect'); dark.theme = lambda: 'Light'; sys.modules['darkdetect'] = dark
core = types.ModuleType('core'); core.__path__ = []; sys.modules['core'] = core
quota = types.ModuleType('core.quota_client'); quota.quota_client = lambda: None; sys.modules['core.quota_client'] = quota
spec = importlib.util.spec_from_file_location('candidate', root / 'ui' / 'onedesk_settings_cards.py')
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication
app = QApplication([])
class ScopeNoticeTests(unittest.TestCase):
    def setUp(self):
        mod._store_names = lambda: []
        self.cards = []
    def tearDown(self):
        for card in self.cards: card.close(); card.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()
    def show_card(self, cls):
        from PyQt6.QtWidgets import QLabel
        card = cls(); self.cards.append(card); card.resize(400, 800); card.show(); app.processEvents()
        return card, [x for x in card.findChildren(QLabel) if x.isVisible()]
    def test_cross_shop_notice_is_clear_and_does_not_change_state(self):
        card, labels = self.show_card(mod.CrossShopNoticeCard)
        expected = {'cross_shop_notice': {'mode':'realtime'}}; card.setConfig(expected)
        self.assertEqual(card.getConfig()['cross_shop_notice'], expected['cross_shop_notice'])
        self.assertEqual(card.getConfig()['notifications'], {'sound_enabled':False,'muted_shops':[]})
        matching = [x for x in labels if '保存后生效' in x.text()]
        self.assertTrue(matching); self.assertTrue(matching[0].wordWrap())
        self.assertTrue(any('新消息提示音关闭' in x.text() for x in matching))
        self.assertFalse(any('开启后可同步接收' in x.text() for x in labels))
    def test_marker_notice_is_clear_and_does_not_change_state(self):
        card, labels = self.show_card(mod.AutoReplyMarkCard)
        expected={'auto_reply_marker': {'enabled':True,'text':'假'}};card.setConfig(expected)
        self.assertEqual(card.getConfig(),expected)
        self.assertEqual(card.save_btn.text(), '保存标识')
        self.assertIn('保存自动回复标识', card.save_btn.accessibleName())
        self.assertIn('保存全部设置', card.save_btn.toolTip())
        self.assertTrue(any('自动回复草稿' in x.text() and '最多 16 个字符' in x.text() for x in labels))
        self.assertFalse(any('仅对当前账号生效' in x.text() for x in labels))
    def test_handoff_and_order_notice_makes_no_action_claim(self):
        card, labels = self.show_card(mod.HandoffNotifyCard)
        expected={'handoff_notify': {'voice_enabled':True,'order_note_enabled':True}};card.setConfig(expected)
        self.assertEqual(card.getConfig(),expected)
        self.assertTrue(any('拼多多和抖音有新的人工复核待办' in x.text() for x in labels))
        self.assertTrue(any('由客服核对后填写平台订单备注' in x.text() and x.wordWrap() for x in labels))
        self.assertFalse(any('会调用对应平台订单备注接口' in x.text() for x in labels))
    def test_global_fallback_notice_does_not_claim_sending_or_charging(self):
        card, labels = self.show_card(mod.GlobalFallbackCard)
        expected={'global_fallback': {'enabled':True,'start':'01:00:00','end':'22:00:00','delay':42,'ai_fallback':True,'content':'假'}};card.setConfig(expected)
        self.assertEqual(card.getConfig(),expected)
        self.assertTrue(any('缺少单店超时话术时' in x.text() and '全局等待时长和固定话术' in x.text()
                            for x in labels))
        self.assertTrue(any('当前接待读取开关、等待时长和固定文案' in x.text() and x.wordWrap() for x in labels))
        self.assertTrue(any('时段和 AI 选项用于兼容已有配置' in x.text() for x in labels))
        self.assertFalse(any('自动发送下方固定文案' in x.text() or '才扣除算力' in x.text() for x in labels))
    def test_human_coop_notice_distinguishes_independent_pacing(self):
        card, labels = self.show_card(mod.HumanCoopCard)
        expected={'human_coop': {'enabled':True,'wait':48}};card.setConfig(expected)
        self.assertEqual(card.getConfig(),expected)
        matching=[x for x in labels if '开启本项会增加人工优先等待时间' in x.text()]
        self.assertEqual(len(matching),1);self.assertTrue(matching[0].wordWrap())
        self.assertIn('未启用单店回复节奏时',matching[0].text())
        self.assertIn('AI配置 → 回复节奏',card.shop_pacing_button.accessibleDescription())
        self.assertFalse(any('AI 停止当前一轮跟回' in x.text() for x in labels))
    def test_keyword_notice_keeps_words_and_distinguishes_risk_policy(self):
        card, labels = self.show_card(mod.KeywordHandoffCard)
        expected={'keyword_handoff': {'keywords':['假词','人工']}};card.setConfig(expected)
        self.assertEqual(card.getConfig(),expected)
        matching=[x for x in labels if '买家文字命中关键词后进入人工复核' in x.text()]
        self.assertEqual(len(matching),1);self.assertTrue(matching[0].wordWrap())
        self.assertIn('单店追加风险词',matching[0].text())
        self.assertIn('AI配置 → 回复节奏',matching[0].text())
        card.add_edit.setText('草稿');card._remove('假词')
        self.assertEqual(card.getConfig(),{'keyword_handoff':{'keywords':['人工']}})
        self.assertEqual(card.add_edit.text(),'草稿')
if __name__ == '__main__': unittest.main(verbosity=2)
'''
class SettingsScopeIsolatedTests(unittest.TestCase):
    def test_page_heading_avoids_unverified_promise(self):
        source = (Path(__file__).resolve().parents[1] / 'ui' / 'setting_ui.py').read_text(encoding='utf-8')
        self.assertIn('设置新消息提示音的频率和店铺静音', source)
        self.assertFalse('开启后可同步接收其他店铺消息' in source, 'unverified claim remains')

    def test_scope_notice_two_scales(self):
        source = Path(__file__).resolve().parents[1] / 'ui' / 'onedesk_settings_cards.py'
        with tempfile.TemporaryDirectory(prefix='scope-notice-qt-test-') as tmp:
            root = Path(tmp); (root / 'ui').mkdir()
            shutil.copy2(source, root / 'ui' / 'onedesk_settings_cards.py')
            script = root / 'run_tests.py'; script.write_text(_RUNNER, encoding='utf-8')
            env = {key: os.environ[key] for key in ('SYSTEMROOT', 'WINDIR', 'PATH', 'COMSPEC') if key in os.environ}
            env.update({'QT_QPA_PLATFORM':'offscreen', 'PYTHONUTF8':'1', 'PYTHONDONTWRITEBYTECODE':'1'})
            for key in ('USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'TEMP', 'TMP', 'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'):
                env[key] = str(root)
            for scale in ('1', '1.5'):
                with self.subTest(scale=scale):
                    env['QT_SCALE_FACTOR'] = scale
                    run = subprocess.run([sys.executable, str(script)], cwd=root, env=env, capture_output=True,
                                         text=True, encoding='utf-8', errors='replace', timeout=45)
                    self.assertEqual(run.returncode, 0, run.stdout + '\n' + run.stderr)
                    self.assertIn('Ran 6 tests', run.stderr)
if __name__ == '__main__': unittest.main()
