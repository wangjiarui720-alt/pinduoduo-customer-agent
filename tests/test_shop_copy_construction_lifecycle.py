"""Exercise synchronous Qt parent destruction in separate processes."""
import os
import subprocess
import sys
import unittest


SCRIPT = r'''
import sys
from unittest.mock import patch
from PyQt6 import sip
from core.reception_service_profile import DEFAULT_PROFILE
from tests.test_reception_shop_settings_ui import ReceptionShopSettingsUiTests

ReceptionShopSettingsUiTests.setUpClass()
fx = ReceptionShopSettingsUiTests('test_only_verified_shops_are_selectable_and_no_selection_does_not_write_or_arm')
fx.setUp()
try:
    fx.select(fx.a)
    fx.ui._service_profile = {**DEFAULT_PROFILE, 'origins': ['test warehouse']}
    assert fx.ui.save_settings()
    original_get = fx.store.get
    original_sessions = fx.ui._verified_sessions
    mode = sys.argv[1]
    calls = [0]
    def get(*args):
        calls[0] += 1
        if (mode == 'source' and calls[0] == 1) or (mode == 'target' and calls[0] == 2):
            sip.delete(fx.ui)
        return original_get(*args)
    def sessions():
        result = original_sessions()
        sip.delete(fx.ui)
        return result
    def guard():
        sip.delete(fx.ui)
        return True
    with patch.object(fx.store, 'get', side_effect=get), patch.object(fx.ui, '_verified_sessions',
            side_effect=sessions if mode == 'sessions' else original_sessions):
        assert fx.ui.open_basic_copy_dialog(context_guard=guard if mode == 'guard' else None) is False
    assert sip.isdeleted(fx.ui)
    assert fx.changed == [('douyin', 'same-official-id')]
finally:
    if not sip.isdeleted(fx.ui):
        fx.tearDown()
    fx.doCleanups()
'''


class ShopCopyConstructionLifecycleTests(unittest.TestCase):
    def test_destroyed_parent_never_opens_copy_dialog(self):
        env = os.environ.copy()
        env['QT_QPA_PLATFORM'] = 'offscreen'
        env['PYTHONUTF8'] = '1'
        for mode in ('sessions', 'guard', 'source', 'target'):
            with self.subTest(mode=mode):
                result = subprocess.run([sys.executable, '-c', SCRIPT, mode], env=env,
                                        capture_output=True, text=True, encoding='utf-8', timeout=30)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
