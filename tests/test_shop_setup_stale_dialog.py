"""Shop setup must not overwrite a newer parent-page baseline."""
import copy
import unittest
from unittest.mock import patch

from core.reception_service_profile import DEFAULT_PROFILE
from tests import test_reception_shop_settings_ui as fixture
from tests.test_reception_shop_settings import settings


class ShopSetupStaleDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ReceptionShopSettingsUiTests.setUpClass()

    def setUp(self):
        self.f = fixture.ReceptionShopSettingsUiTests('test_basic_copy_preserves_other_shop_data_and_emits_only_target_scope')
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.addCleanup(self.f.tearDown)
        self.f.select(self.f.a)
        self.f.ui._service_profile = {**DEFAULT_PROFILE, 'origins': ['旧仓']}
        self.assertTrue(self.f.ui.save_settings())
        self.f.changed.clear()
        self.dialog = self.f.ui.build_setup_wizard()
        self.addCleanup(self.dialog.deleteLater)
        self.dialog.set_step(5)

    def test_refreshed_external_change_cannot_be_overwritten(self):
        self.f.store.save('douyin', 'same-official-id', settings(service_profile={**DEFAULT_PROFILE, 'origins': ['新仓']}))
        self.f.ui.refresh_sessions()
        old_draft = copy.deepcopy(self.dialog.values())
        self.assertFalse(self.dialog.save())
        self.assertIn('配置或选择已变化', self.dialog.status.text())
        self.assertEqual(self.dialog.values(), old_draft)
        self.assertEqual(self.f.store.get('douyin', 'same-official-id')['service_profile']['origins'], ['新仓'])
        self.assertEqual(self.f.changed, [])
        self.assertFalse(self.dialog.save())
        self.assertIn('配置或选择已变化', self.dialog.status.text())

    def test_refresh_without_changes_allows_save(self):
        self.f.ui.refresh_sessions()
        self.assertTrue(self.dialog.save())
        self.assertEqual(self.f.store.get('douyin', 'same-official-id')['service_profile']['origins'], ['旧仓'])

    def test_switch_to_another_shop_blocks_save(self):
        self.f.select(self.f.b)
        self.assertFalse(self.dialog.save())
        self.assertIn('配置或选择已变化', self.dialog.status.text())
        self.assertEqual(self.f.changed, [])

    def test_read_failure_does_not_discard_wizard_fields(self):
        with patch.object(self.f.store, 'get', side_effect=RuntimeError('synthetic')):
            self.f.ui.refresh_sessions()
        original = self.dialog.values()
        self.assertFalse(self.dialog.save())
        self.assertEqual(self.dialog.values(), original)
        self.assertIn('配置或选择已变化', self.dialog.status.text())

    def test_interleaved_wizards_cannot_overwrite_first_save(self):
        second = self.f.ui.build_setup_wizard()
        self.addCleanup(second.deleteLater)
        different = {**DEFAULT_PROFILE, 'origins': ['先保存的仓']}
        self.assertTrue(second.save_callback(different, second.style_combo.currentText()))
        self.assertFalse(self.dialog.save())
        self.assertEqual(self.f.store.get('douyin', 'same-official-id')['service_profile']['origins'], ['先保存的仓'])

    def test_generic_save_failure_still_shows_generic_message(self):
        with patch.object(self.f.store, 'save', side_effect=RuntimeError('synthetic')):
            self.assertFalse(self.dialog.save())
        # 7999833 起，写结果不明的失败按"操作结果未确认"口径呈现
        # （fail-closed：无法证明未写入 → 引导人工核对，草稿保留）。
        self.assertIn('操作结果未确认', self.dialog.status.text())
        self.assertIn('草稿保留', self.dialog.status.text())


if __name__ == '__main__':
    unittest.main()


def setUpModule():
    # 合成状态机套件与真实凭据/网络/真实 config 解耦：会员配额与营业时间门禁
    # 一律放行（先例：test_native_auto_reply 2026-11-09，网络故障下 fail-closed
    # 门禁把 prepare 全部 CANCELLED 成 quota_exhausted，与被测行为无关）。
    from unittest.mock import patch
    from core.reception_auto_reply import ReceptionAutoReply

    def _allow(*_args, **_kwargs):
        return None

    for _gate in ("_quota_block_reason", "_business_hours_block_reason"):
        _p = patch.object(ReceptionAutoReply, _gate, staticmethod(_allow))
        _p.start()
        unittest.addModuleCleanup(_p.stop)
