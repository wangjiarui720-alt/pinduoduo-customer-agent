"""Local shop ID copy reports only the clipboard result actually observed."""
import unittest
from unittest.mock import Mock, patch
from tests import test_reception_shop_manager as fixture


class ManagerCopyResultTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ReceptionShopManagerTests.setUpClass()

    def setUp(self):
        self.fx = fixture.ReceptionShopManagerTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)

    def test_clipboard_mismatch_is_not_reported_as_success(self):
        fx = self.fx
        sid = fx.a['session_id']
        number = fx.ui._local_ids[sid]
        clipboard = Mock()
        clipboard.text.return_value = '不同内容'
        before = fx.registry.path.read_bytes()
        with patch('ui.reception_shop_manager.QApplication.clipboard', return_value=clipboard):
            fx.ui._copy_local_id(sid, number)
        clipboard.setText.assert_called_once_with(str(number))
        self.assertIn('复制结果未确认', fx.ui.status_label.text())
        self.assertNotIn('已复制', fx.ui.status_label.text())
        self.assertEqual(fx.registry.path.read_bytes(), before)

    def test_clipboard_confirmed_is_reported_as_success(self):
        fx = self.fx
        sid = fx.a['session_id']
        number = fx.ui._local_ids[sid]
        clipboard = Mock()
        clipboard.text.return_value = str(number)
        with patch('ui.reception_shop_manager.QApplication.clipboard', return_value=clipboard):
            fx.ui._copy_local_id(sid, number)
        self.assertIn('已复制「Store A」的本机编号', fx.ui.status_label.text())
