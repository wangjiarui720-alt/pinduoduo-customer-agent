"""Store conflicts discovered during modal save must be visible in the modal."""
import copy
import unittest
from unittest.mock import patch

from core.reception_service_profile import DEFAULT_PROFILE
from tests import test_reception_shop_settings_ui as fixture
from tests.test_reception_shop_settings import settings


class ShopSetupConflictMessageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ReceptionShopSettingsUiTests.setUpClass()

    def setUp(self):
        self.f = fixture.ReceptionShopSettingsUiTests(
            'test_basic_copy_preserves_other_shop_data_and_emits_only_target_scope')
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

    def test_external_change_without_refresh_is_explained_in_wizard(self):
        f = self.f
        f.store.save('douyin', 'same-official-id', settings(
            service_profile={**DEFAULT_PROFILE, 'origins': ['新仓']}))
        draft = copy.deepcopy(self.dialog.values())
        self.assertFalse(self.dialog.save())
        self.assertIn('外部变化', self.dialog.status.text())
        self.assertIn('保留', self.dialog.status.text())
        self.assertEqual(self.dialog.values(), draft)
        self.assertEqual(f.store.get('douyin', 'same-official-id')['service_profile']['origins'], ['新仓'])
        self.assertEqual(f.changed, [])
        self.assertFalse(self.dialog.save())
        self.assertIn('放弃本店草稿并重读', self.dialog.status.text())
        self.assertEqual(self.dialog.values(), draft)

    def test_non_conflict_failure_keeps_generic_explanation(self):
        with patch.object(self.f.store, 'get', side_effect=RuntimeError('unavailable')):
            draft = copy.deepcopy(self.dialog.values())
            self.assertFalse(self.dialog.save())
        self.assertIn('保存未完成', self.dialog.status.text())
        self.assertEqual(self.dialog.values(), draft)
        self.assertEqual(self.f.changed, [])


if __name__ == '__main__':
    unittest.main()
