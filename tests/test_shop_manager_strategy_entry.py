"""The strategy entry must not invent a store's saved strategy state."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication, QPushButton

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class StrategyEntryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        sessions = [self.registry.create("douyin", "同名模拟店"),
                    self.registry.create("pinduoduo", "同名模拟店"),
                    self.registry.create("douyin", "模拟店三"),
                    self.registry.create("douyin", "模拟店四")]
        self.ids = [session["session_id"] for session in sessions]
        self.states = dict(zip(self.ids, [{}, {"strategy_bound": True},
                                          {"strategy_bound": False}, {"strategy_bound": "兜底"}]))
        self.host = FakeNativeHost(self.registry)
        self.host._fleet_store_text = lambda _state: "接待状态待核验"
        self.host.fleet = Mock()
        self.host.fleet.metadata.return_value = {"ready": 0, "total": 4, "preparing": 0, "source_ready": 0}
        self.host.fleet.store_metadata.side_effect = lambda sid: self.states[sid]
        self.host.tool_requested = Mock()
        self.ui = ReceptionShopManagerUI(self.host)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def row(self, sid):
        return next(row for row in range(self.ui.table.rowCount())
                    if self.ui.table.item(row, 0).data(Qt.ItemDataRole.UserRole) == sid)

    def button(self, sid):
        return self.ui.table.cellWidget(self.row(sid), 4).findChild(QPushButton)

    def test_missing_and_any_strategy_field_are_neutral_entries(self):
        for sid in self.ids:
            with self.subTest(state=self.states[sid]):
                button = self.button(sid)
                self.assertEqual(button.text(), "查看策略")
                self.assertIn("不表示", button.toolTip())
                self.assertIn("配置状态未核验", button.accessibleName())

    def test_same_name_entries_select_exact_session(self):
        for sid in self.ids[:2]:
            with self.subTest(sid=sid):
                self.host.tool_requested.emit.reset_mock()
                self.button(sid).click()
                self.assertEqual(self.host.strategy_session_id, sid)
                self.assertEqual(self.ui._selected_sid(), sid)
                self.host.tool_requested.emit.assert_called_once_with("shop_strategy")

    def test_removed_target_cannot_open_or_broaden_strategy(self):
        sid = self.ids[1]
        with patch.object(self.registry, "get", return_value=None):
            self.button(sid).click()
        self.host.tool_requested.emit.assert_not_called()
        self.assertFalse(hasattr(self.host, "strategy_session_id"))
        self.assertIn("仍存在的店铺", self.ui.status_label.text())

    def test_read_failure_disables_entry_and_recovery_preserves_target(self):
        sid = self.ids[1]
        self.ui.table.selectRow(self.row(sid))
        self.ui.table.item(self.row(sid), 0).setCheckState(Qt.CheckState.Checked)
        self.host.fleet.metadata.side_effect = RuntimeError("synthetic read error")
        self.ui.refresh_sessions()
        self.assertTrue(self.ui._read_failed)
        self.assertFalse(self.button(sid).isEnabled())
        self.button(sid).click()
        self.host.tool_requested.emit.assert_not_called()
        self.assertEqual(self.ui._selected_sid(), sid)
        self.assertIn(sid, self.ui._checked_sessions)

        self.host.fleet.metadata.side_effect = None
        self.ui.refresh_sessions()
        self.assertFalse(self.ui._read_failed)
        self.assertEqual(self.ui._selected_sid(), sid)
        self.assertIn(sid, self.ui._checked_sessions)
        self.assertTrue(self.button(sid).isEnabled())
        self.button(sid).click()
        self.assertEqual(self.host.strategy_session_id, sid)
        self.host.tool_requested.emit.assert_called_once_with("shop_strategy")
