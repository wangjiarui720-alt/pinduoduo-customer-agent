import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QCheckBox

from tests import test_reception_shop_manager as fixtures


class ShopManagerPolicyNoticeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.ReceptionShopManagerTests.setUpClass()

    def setUp(self):
        self.fixture = fixtures.ReceptionShopManagerTests(
            "test_reference_platform_icons_preserve_row_identity_and_checkbox")
        self.fixture.setUp()
        self.ui = self.fixture.ui
        self.host = self.fixture.host
        self.registry = self.fixture.registry
        self.sid = self.fixture.a["session_id"]
        self.other = self.fixture.b["session_id"]
        self.desired = False
        self.host._fleet_store_text = lambda _state: "未运行"
        self.host.fleet = SimpleNamespace(
            store_metadata=lambda _sid: {"desired": self.desired, "enabled": self.desired},
            metadata=lambda: {"ready": 0, "preparing": 0},
            set_enabled=Mock(), set_ai_enabled=Mock(), pause=Mock())
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()

    def tearDown(self):
        self.fixture.tearDown()

    def switch(self, column):
        row = self.fixture.row(self.sid)
        return self.ui.table.cellWidget(row, column).findChild(QCheckBox)

    def test_setter_error_remains_visible_after_refresh_and_uses_readback(self):
        def partial_change(_sid, _value):
            self.desired = True
            raise RuntimeError("synthetic setter failure")

        self.host.fleet.set_enabled.side_effect = partial_change
        self.switch(3).click()
        self.assertEqual(self.host.fleet.set_enabled.call_count, 1)
        self.assertTrue(self.switch(3).isChecked())
        self.assertIn("结果未确认", self.ui.status_label.text())
        self.assertIn(str(self.ui._local_ids[self.sid]), self.ui.status_label.text())
        self.ui.refresh_sessions()
        self.assertIn("结果未确认", self.ui.status_label.text())
        self.assertTrue(self.switch(3).isChecked())
        self.assertEqual(self.ui.status_label.textFormat(), Qt.TextFormat.PlainText)

    def test_pause_error_does_not_call_setter_and_notice_clears_on_switch(self):
        self.fixture.choose(self.sid)
        self.host.fleet.pause.side_effect = RuntimeError("synthetic pause failure")
        self.switch(5).click()
        self.host.fleet.pause.assert_called_once_with([self.sid])
        self.host.fleet.set_ai_enabled.assert_not_called()
        self.assertIn("结果未确认", self.ui.status_label.text())
        self.fixture.choose(self.other)
        self.ui.refresh_sessions()
        self.assertNotIn("结果未确认", self.ui.status_label.text())

    def test_registry_read_error_reports_and_does_not_call_setter(self):
        original = self.registry.get
        failed = False

        def fail_first(sid):
            nonlocal failed
            if not failed:
                failed = True
                raise OSError("synthetic read failure")
            return original(sid)

        with patch.object(self.registry, "get", side_effect=fail_first):
            self.switch(3).click()
        self.host.fleet.set_enabled.assert_not_called()
        self.assertFalse(self.switch(3).isChecked())
        self.assertIn("店铺记录暂无法核对", self.ui.status_label.text())
        self.ui.refresh_sessions()
        self.assertIn("店铺记录暂无法核对", self.ui.status_label.text())

    def test_read_failure_has_priority_and_notice_returns_after_recovery(self):
        self.host.fleet.set_enabled.side_effect = RuntimeError("synthetic setter failure")
        self.switch(3).click()
        with patch.object(self.registry, "list_sessions", side_effect=OSError("synthetic list failure")):
            self.ui.refresh_sessions()
            self.assertIn("读取失败", self.ui.status_label.text())
        self.ui.refresh_sessions()
        self.assertIn("结果未确认", self.ui.status_label.text())

    def test_failure_of_unselected_row_identifies_its_own_shop(self):
        self.fixture.choose(self.other)
        self.host.fleet.set_enabled.side_effect = RuntimeError("synthetic setter failure")
        self.switch(3).click()
        self.assertEqual(self.ui._selected_sid(), self.other)
        self.assertIn(f"本地店铺 ID {self.ui._local_ids[self.sid]}", self.ui.status_label.text())
        self.assertNotEqual(self.ui._local_ids[self.sid], self.ui._local_ids[self.other])

    def test_selection_change_during_failed_setter_never_attributes_to_new_shop(self):
        self.fixture.choose(self.sid)

        def select_other_and_fail(_sid, _value):
            self.fixture.choose(self.other)
            raise RuntimeError("synthetic setter failure")

        self.host.fleet.set_enabled.side_effect = select_other_and_fail
        self.switch(3).click()
        self.assertEqual(self.ui._selected_sid(), self.other)
        self.assertIn(f"本地店铺 ID {self.ui._local_ids[self.sid]}", self.ui.status_label.text())

    def test_directory_failure_preserves_both_notices_without_stale_id(self):
        self.host.fleet.set_enabled.side_effect = RuntimeError("synthetic setter failure")
        with patch("core.reception_shop_directory.ReceptionShopDirectory.synchronize",
                   side_effect=OSError("synthetic directory failure")):
            self.switch(3).click()
            self.assertIn("本地编号暂不可用", self.ui.status_label.text())
            self.assertIn("原店：店铺开关操作结果未确认", self.ui.status_label.text())
            self.assertNotIn("本地店铺 ID", self.ui.status_label.text())
            self.ui.refresh_sessions()
            self.assertIn("本地编号暂不可用", self.ui.status_label.text())
            self.assertIn("结果未确认", self.ui.status_label.text())
        self.ui.refresh_sessions()
        self.assertIn(f"本地店铺 ID {self.ui._local_ids[self.sid]}", self.ui.status_label.text())
        self.assertIn("结果未确认", self.ui.status_label.text())


if __name__ == "__main__":
    unittest.main()
