"""Pilot mode is captured by the outer press, even across a nested click."""
import os
import unittest
from unittest.mock import patch

from PyQt6.QtWidgets import QCheckBox

from tests import test_shop_manager_compact_rows as fixtures
from tests.manager_policy_test_helpers import pump_policy_inputs


class PilotReentrantPressTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ShopManagerCompactRowsTests.setUpClass()
        cls.app = fixtures.ShopManagerCompactRowsTests.app

    def setUp(self):
        pump_policy_inputs(self, self.app)
        self.environment = patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY': '0'})
        self.environment.start()
        self.fixture = fixtures.ShopManagerCompactRowsTests(methodName='runTest')
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()
        self.environment.stop()

    def _switch(self, wide):
        fixture = self.fixture
        fixture.ui.resize(1300 if wide else 480, 650)
        self.app.processEvents()
        fixture.ui.refresh_sessions()
        self.app.processEvents()
        sid = fixture.b['session_id']
        if wide:
            return fixture.ui.table.cellWidget(fixture.row(sid), 3).findChild(QCheckBox)
        return fixture.panel(sid).findChild(QCheckBox, 'compact-shop-auto')

    def test_nested_press_cannot_replace_outer_pilot_mode(self):
        for wide in (False, True):
            with self.subTest(wide=wide):
                fixture = self.fixture
                fixture.host.fleet.set_enabled.reset_mock()
                switch = self._switch(wide)
                self.assertFalse(switch.isChecked())
                os.environ['VUTIDE_DOUYIN_PILOT_ONLY'] = '1'
                original = fixture.registry.get
                entered = []

                def get(candidate):
                    if candidate == fixture.b['session_id'] and not entered:
                        entered.append(True)
                        os.environ['VUTIDE_DOUYIN_PILOT_ONLY'] = '0'
                        switch.click()
                    return original(candidate)

                with patch.object(fixture.registry, 'get', side_effect=get):
                    switch.click()
                self.assertTrue(entered)
                fixture.host.fleet.set_enabled.assert_not_called()
                self.assertFalse(switch.isChecked())
                os.environ['VUTIDE_DOUYIN_PILOT_ONLY'] = '0'

    def test_nested_press_in_same_mode_preserves_outer_action(self):
        for wide in (False, True):
            with self.subTest(wide=wide):
                fixture = self.fixture
                fixture.host.fleet.set_enabled.reset_mock()
                switch = self._switch(wide)
                original = fixture.registry.get
                entered = []

                def get(candidate):
                    if candidate == fixture.b['session_id'] and not entered:
                        entered.append(True)
                        switch.click()
                    return original(candidate)

                with patch.object(fixture.registry, 'get', side_effect=get):
                    switch.click()
                self.assertTrue(entered)
                fixture.host.fleet.set_enabled.assert_called_once_with(fixture.b['session_id'], True)
