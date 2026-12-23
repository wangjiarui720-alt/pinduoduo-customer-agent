"""Cross-store notification controls in a disposable Qt subprocess."""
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
from unittest.mock import Mock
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
notifier = types.ModuleType('core.reception_notifier'); sys.modules['core.reception_notifier'] = notifier
spec = importlib.util.spec_from_file_location('candidate', root / 'ui' / 'onedesk_settings_cards.py')
mod = importlib.util.module_from_spec(spec); spec.loader.exec_module(mod)
from PyQt6.QtCore import QCoreApplication, QEvent
from PyQt6.QtWidgets import QApplication
app = QApplication([])

def shop(platform, shop_id, name, verified=True):
    return {'platform': platform, 'shop_id': shop_id, 'display_name': name, 'identity_verified': verified}

class Registry:
    def __init__(self, *shops):
        self.shops = list(shops)
        self.unavailable = False
    def list_sessions(self):
        if self.unavailable:
            raise OSError('cannot read fixture registry')
        return self.shops

class NoticeTests(unittest.TestCase):
    def setUp(self):
        self.names = []
        mod._store_names = lambda: list(self.names)
        self.card = mod.CrossShopNoticeCard(); self.card.show(); app.processEvents()
    def tearDown(self):
        self.card.close(); self.card.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete); app.processEvents()
    def test_sound_switch_centers_with_preview_button(self):
        self.card.resize(520, 460)
        app.processEvents()
        switch = self.card.sound_switch
        preview = self.card.preview_btn
        switch_center = switch.mapTo(self.card, switch.rect().center())
        preview_center = preview.mapTo(self.card, preview.rect().center())
        self.assertLess(switch_center.x(), preview_center.x())
        self.assertLessEqual(abs(switch_center.y() - preview_center.y()), 1)

    def test_empty_connected_empty_refresh(self):
        label = self.card.empty_label
        self.assertTrue(label.isVisible()); self.assertEqual(label.text(), '暂无店铺记录')
        self.names[:] = ['假店铺']; self.card.refresh(); app.processEvents()
        self.assertTrue(label.isVisible())
        self.assertIn("店铺接入就绪后可管理静音", label.text())
        self.assertFalse(self.card._refresh_btn.isVisible())
        self.names.clear(); self.card.refresh(); app.processEvents()
        self.assertTrue(label.isVisible()); self.assertEqual(label.text(), '暂无店铺记录')
    def test_unavailable_snapshot_recovers_to_populated_or_empty(self):
        label = self.card.empty_label
        mod._store_names = lambda: None
        self.card.refresh()
        self.assertTrue(label.isVisible())
        self.assertEqual(label.text(), '店铺状态暂不可核验')
        mod._store_names = lambda: ['假店铺']
        self.card.refresh()
        self.assertTrue(label.isVisible())
        self.assertIn("暂时无法加载静音设置", label.text())
        mod._store_names = lambda: []
        self.card.refresh()
        self.assertTrue(label.isVisible())
        self.assertEqual(label.text(), '暂无店铺记录')
    def test_repeated_empty_and_multiple_shops(self):
        label = self.card.empty_label
        self.names[:] = ['甲店', '乙店']; self.card.refresh()
        self.assertTrue(label.isVisible())
        self.assertIn("暂时无法加载静音设置", label.text())
        self.names.clear(); self.card.refresh(); self.card.refresh(); app.processEvents()
        self.assertTrue(label.isVisible()); self.assertEqual(label.text(), '暂无店铺记录')

    def test_missing_saved_notifications_starts_off_and_serializes_explicit_edits(self):
        self.card.setConfig({})
        self.card.set_saved_status({})
        self.assertEqual(self.card.getConfig()['notifications'], {'sound_enabled': False, 'muted_shops': []})
        self.assertIn('默认关闭', self.card.saved_status.text())
        self.card.sound_switch.setChecked(True)
        self.card.radio_realtime.click()
        edited = self.card.getConfig()
        self.assertEqual(edited['cross_shop_notice'], {'mode': 'realtime'})
        self.assertTrue(edited['notifications']['sound_enabled'])
        self.assertIn('默认关闭', self.card.saved_status.text())
        self.card.set_saved_status(edited)
        self.assertIn('已保存为实时提醒', self.card.saved_status.text())

    def test_new_notice_edits_clear_only_the_save_feedback(self):
        self.card.bind_registry(Registry(shop('douyin', '701', '示例抖音店')))
        self.card.set_saved_status({})
        saved = self.card.saved_status.text()
        for edit in (lambda: self.card.sound_switch.setChecked(True),
                     self.card.radio_realtime.click,
                     self.card._store_rows['701'][2].click):
            self.card.set_save_feedback('消息提醒已保存')
            self.assertIn("消息提醒已保存", self.card.save_btn.accessibleDescription())
            edit()
            self.assertTrue(self.card.save_feedback.isHidden())
            self.assertEqual(self.card.save_btn.accessibleDescription(), self.card.save_btn.toolTip())
            self.assertEqual(self.card.saved_status.text(), saved)

    def test_null_saved_sections_use_the_same_defaults_as_missing_sections(self):
        self.card.set_saved_status({"notifications": None})
        self.assertIn("默认关闭", self.card.saved_status.text())
        self.card.set_saved_status({"notifications": {"sound_enabled": True}, "cross_shop_notice": None})
        self.assertIn("每店 30 分钟一次", self.card.saved_status.text())

        legacy_config = {"notifications": {"sound_enabled": True}, "cross_shop_notice": {"mode": "legacy"}}
        self.card.setConfig(legacy_config)
        self.card.set_saved_status(legacy_config)
        self.assertEqual(self.card.getConfig()["cross_shop_notice"]["mode"], "30min")
        self.assertIn("每店 30 分钟一次", self.card.saved_status.text())
        self.assertIn("待核验", self.card.saved_status.text())
        self.assertNotIn("已保存为", self.card.saved_status.text())

    def test_saved_status_identifies_which_setting_disables_sound(self):
        self.card.set_saved_status({
            "notifications": {"sound_enabled": True},
            "cross_shop_notice": {"mode": "off"},
        })
        self.assertIn("开关开启", self.card.saved_status.text())
        self.assertIn("不提醒", self.card.saved_status.text())
        self.card.set_saved_status({
            "notifications": {"sound_enabled": False},
            "cross_shop_notice": {"mode": "realtime"},
        })
        self.assertIn("开关关闭", self.card.saved_status.text())

    def test_null_notification_values_open_with_defaults(self):
        saved = {"notifications": {"sound_enabled": None, "muted_shops": None}}
        self.card.sound_switch.setChecked(True)
        self.card.setConfig(saved)
        self.card.set_saved_status(saved)
        self.assertEqual(self.card.getConfig()["notifications"], {"sound_enabled": False, "muted_shops": []})
        self.assertIn("默认关闭", self.card.saved_status.text())
        self.assertIn("选择提醒频率", self.card.saved_status.text())

    def test_malformed_saved_choices_are_not_reported_as_verified(self):
        for saved in (
                {"notifications": [True], "cross_shop_notice": "off"},
                {"notifications": {"muted_shops": "701"}},
                {"cross_shop_notice": {"mode": "unknown"}},
                {"notifications": {"sound_enabled": False}, "cross_shop_notice": {"mode": "unknown"}},
                {"notifications": {"sound_enabled": "false", "muted_shops": "701"},
                 "cross_shop_notice": {"mode": ["off"]}}):
            self.card.setConfig(saved)
            self.card.set_saved_status(saved)
            self.assertEqual(self.card.getConfig(), {
                "cross_shop_notice": {"mode": "30min"},
                "notifications": {"sound_enabled": False, "muted_shops": []},
            })
            self.assertIn("待核验", self.card.saved_status.text())

    def test_preview_does_not_enable_the_sound_or_change_saved_choices(self):
        notifier.play_preview_sound = Mock(side_effect=[False, True])
        before = self.card.getConfig()
        self.assertFalse(before['notifications']['sound_enabled'])
        self.card.preview_btn.click()
        self.assertTrue(self.card._preview_error.isVisible())
        self.assertIn("无法播放", self.card.preview_btn.accessibleDescription())
        self.card.preview_btn.click()
        self.assertTrue(self.card._preview_error.isVisible())
        self.assertEqual(self.card._preview_error.text(), "已请求系统播放提示音。")
        self.assertIn("已请求系统播放", self.card.preview_btn.accessibleDescription())
        self.assertNotIn("无法播放", self.card.preview_btn.toolTip())
        self.assertEqual(notifier.play_preview_sound.call_count, 2)
        self.assertEqual(self.card.getConfig(), before)
        self.card.set_saved_status({"notifications": {"sound_enabled": False}})
        saved_status = self.card.saved_status.text()
        self.card.sound_switch.setChecked(True)
        self.assertIn("30 分钟", self.card._notice_effect.text())
        self.assertIn("保存后生效", self.card._notice_effect.text())
        self.card.radio_off.click()
        self.assertIn("不会响铃", self.card._notice_effect.text())
        self.assertTrue(self.card.getConfig()['notifications']['sound_enabled'])
        self.card.radio_realtime.click()
        self.assertIn("实时响铃", self.card._notice_effect.text())
        self.assertEqual(self.card.saved_status.text(), saved_status)
        self.card.setConfig(before)
        self.assertFalse(self.card._preview_error.isVisible())
        self.assertIn("保存后生效", self.card.preview_btn.accessibleDescription())
        self.assertNotIn("已请求系统播放", self.card.preview_btn.toolTip())
        self.assertEqual(notifier.play_preview_sound.call_count, 2)

    def test_review_preview_reports_failure_and_keeps_preferences(self):
        card = mod.HandoffNotifyCard()
        self.addCleanup(card.close)
        card.resize(520, 520)
        card.show()
        app.processEvents()
        switch_y = card.voice_switch.mapTo(card, card.voice_switch.rect().center()).y()
        preview_y = card.try_btn.mapTo(card, card.try_btn.rect().center()).y()
        self.assertLessEqual(abs(switch_y - preview_y), 1)
        notifier.play_preview_sound = Mock(side_effect=[False, True])
        before = card.getConfig()
        card.try_btn.click()
        self.assertTrue(card._preview_error.isVisible())
        self.assertIn("无法播放", card.try_btn.accessibleDescription())
        card.try_btn.click()
        self.assertTrue(card._preview_error.isVisible())
        self.assertEqual(card._preview_error.text(), "已请求系统播放提示音。")
        self.assertIn("已请求系统播放", card.try_btn.accessibleDescription())
        self.assertNotIn("无法播放", card.try_btn.toolTip())
        self.assertEqual(notifier.play_preview_sound.call_count, 2)
        self.assertEqual(card.getConfig(), before)
        card.setConfig(before)
        self.assertFalse(card._preview_error.isVisible())
        card.set_save_feedback("写入失败，已恢复原设置。")
        card.set_note_feedback("备注设置已保存并核对。")
        self.assertIn("已恢复原设置", card.save_btn.accessibleDescription())
        card.voice_switch.setChecked(not card.voice_switch.isChecked())
        self.assertEqual(card.save_btn.accessibleDescription(), card.save_btn.toolTip())
        self.assertIn("已保存并核对", card.note_save_btn.accessibleDescription())
        self.assertNotIn("已恢复原设置", card.note_save_btn.accessibleDescription())
        card.note_switch.setChecked(not card.note_switch.isChecked())
        self.assertEqual(card.note_save_btn.accessibleDescription(), card.note_save_btn.toolTip())
        self.assertIn("保存后生效", card.try_btn.accessibleDescription())
        self.assertNotIn("已请求系统播放", card.try_btn.toolTip())
        self.assertEqual(notifier.play_preview_sound.call_count, 2)

    def test_mute_follows_verified_store_id_and_preserves_legacy_values(self):
        first = shop('douyin', '701', '同名店铺')
        second = shop('pinduoduo', '702', '同名店铺')
        registry = Registry(first, second, shop('douyin', '', '待核验', False),
                            shop('kuaishou', '703', '其他平台'))
        self.card.bind_registry(registry)
        self.card.setConfig({'notifications': {'muted_shops': [701, 999]}})
        self.assertEqual(set(self.card._store_rows), {'701', '702'})
        mute_first = self.card._store_rows['701'][2]
        mute_second = self.card._store_rows['702'][2]
        self.assertTrue(mute_first.isChecked())
        self.assertFalse(mute_second.isChecked())
        mute_first.click()
        self.assertEqual(self.card.getConfig()['notifications']['muted_shops'], [999])
        mute_first.click()
        self.assertEqual(self.card.getConfig()['notifications']['muted_shops'], [701, 999])
        mute_second.click()
        registry.shops[:] = [second, first]
        first['display_name'] = '换了备注的店铺'
        self.card.refresh(); app.processEvents()
        self.assertIs(mute_second, self.card._store_rows['702'][2])
        self.assertTrue(mute_second.isChecked())
        self.assertIn('换了备注的店铺', mute_first.accessibleName())
        self.assertEqual(self.card.getConfig()['notifications']['muted_shops'], [701, 999, '702'])

    def test_shared_platform_id_and_read_failure_keep_draft(self):
        registry = Registry(shop('douyin', '701', '示例抖音店'), shop('pinduoduo', '701', '示例拼多多店'))
        self.card.bind_registry(registry)
        self.card.set_saved_status({})
        self.assertEqual(list(self.card._store_rows), ['701'])
        self.assertTrue(self.card._shared_id_note.isVisible())
        mute = self.card._store_rows['701'][2]
        self.assertIn('示例抖音店', mute.accessibleName())
        self.assertIn('示例拼多多店', mute.accessibleName())
        mute.click()
        registry.unavailable = True
        self.card._refresh_btn.click()
        self.assertFalse(self.card._store_rows)
        self.assertTrue(self.card._refresh_btn.isVisible())
        self.assertTrue(self.card._refresh_btn.isEnabled())
        self.assertIn('请刷新', self.card.empty_label.text())
        self.assertEqual(self.card.getConfig()['notifications']['muted_shops'], ['701'])
        self.assertTrue(self.card.mute_draft_status.isVisible())
        self.assertIn('1 个不在当前店铺列表', self.card.mute_draft_status.text())
        self.assertIn('店铺 ID 701', self.card.mute_draft_status.accessibleDescription())
        registry.unavailable = False
        self.card._refresh_btn.click()
        self.assertIsNot(mute, self.card._store_rows['701'][2])
        self.assertFalse(self.card.empty_label.isVisible())
        mute.setChecked(False)
        self.assertTrue(self.card._store_rows['701'][2].isChecked())
        self.assertEqual(self.card.getConfig()['notifications']['muted_shops'], ['701'])
        self.assertNotIn('不在当前店铺列表', self.card.mute_draft_status.text())
        self.card.set_saved_status(self.card.getConfig())
        self.assertTrue(self.card.mute_draft_status.isHidden())
        self.card._store_rows['701'][2].click()
        self.assertIn('取消静音', self.card.mute_draft_status.accessibleDescription())
        self.assertEqual(self.card.getConfig()['notifications']['muted_shops'], [])

if __name__ == '__main__': unittest.main(verbosity=2)
'''
class CrossShopNoticeIsolatedTests(unittest.TestCase):
    def test_empty_state_two_scales(self):
        source = Path(__file__).resolve().parents[1] / 'ui' / 'onedesk_settings_cards.py'
        with tempfile.TemporaryDirectory(prefix='crossshop-qt-test-') as tmp:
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
                    self.assertIn('Ran 14 tests', run.stderr)
if __name__ == '__main__': unittest.main()
