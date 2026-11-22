"""A newer shop menu must survive reentry while the old menu is reordered."""
import unittest
from unittest.mock import patch
from PyQt6.QtWidgets import QMenu
from tests import test_shop_card_context_menu as fixture


class ShopMenuOrderReentryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ShopCardContextMenuTests.setUpClass()

    def setUp(self):
        self.fx = fixture.ShopCardContextMenuTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)

    def test_new_shop_menu_wins_during_old_menu_reorder(self):
        fx = self.fx
        original_insert = QMenu.insertAction
        newer = []
        def insert(menu, before, action):
            result = original_insert(menu, before, action)
            if not newer:
                newer.append(None)
                newer[0] = fx.menu(fx.b['session_id'])
            return result
        with patch.object(QMenu, 'insertAction', new=insert):
            fx.menu(fx.a['session_id'])
        self.assertIs(fx.ui._shop_card_menu, newer[0])
        self.assertTrue(newer[0].isVisible())
        self.assertEqual(fx.ui.current_session_id, fx.a['session_id'])
        self.assertEqual(fx.ui.draft_text.toPlainText(), '原店草稿')
        fx.trigger(newer[0], 'shop_manager')
        self.assertEqual(fx.ui.management_session_id, fx.b['session_id'])
