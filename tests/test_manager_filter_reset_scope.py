"""Resetting shop filters must not switch the active reception account."""
import unittest
from tests import test_reception_shop_manager as fixture


class ManagerResetScopeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ReceptionShopManagerTests.setUpClass()
        cls.app = fixture.ReceptionShopManagerTests.app

    def setUp(self):
        self.fx = fixture.ReceptionShopManagerTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)

    def test_reset_restores_filtered_selected_shop_without_opening_it(self):
        fx = self.fx
        ui = fx.ui
        selected = fx.a['session_id']
        fx.host.open_session(fx.b['session_id'])
        fx.choose(selected)
        before = fx.registry.path.read_bytes()
        opened = list(fx.host.open_calls)
        ui.search_edit.setText('Store B')
        self.assertEqual(ui.table.rowCount(), 1)
        self.assertFalse(ui.open_button.isEnabled())
        ui.reset_button.click()
        self.assertEqual(ui.search_edit.text(), '')
        self.assertEqual(ui.table.rowCount(), 2)
        self.assertEqual(ui._row_action_selected_sid(), selected)
        self.assertEqual(fx.host.current_session_id, fx.b['session_id'])
        self.assertEqual(fx.host.open_calls, opened)
        self.assertEqual(fx.registry.path.read_bytes(), before)
