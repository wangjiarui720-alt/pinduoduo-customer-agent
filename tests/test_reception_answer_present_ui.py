"""The current store's observed answer must replace an older send status."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtWidgets import QApplication
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI


class AnswerPresentUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("douyin", "模拟店 A")
        self.b = self.registry.create("douyin", "模拟店 B")
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser, import_legacy=False)
        self.ui.open_session(self.a["session_id"])

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def test_only_the_verified_current_ticket_clears_the_old_display_warning(self):
        a, b = self.a["session_id"], self.b["session_id"]
        warn = "上条回复待确认"
        for sid in (a, b):
            self.ui._auto_status_changed(sid, "SENT_UNVERIFIED", warn)
        self.ui._auto_status_changed(a, "RECEIPT_CONFIRMED", "另一次历史回复")
        self.assertEqual(self.ui.auto_outcomes[a][0], "SENT_UNVERIFIED")
        self.ui._auto_status_changed(a, "STORE_RECEIPT_CONFIRMED", "原问题已有平台答复")
        for transient in ("PAUSED", "ARMED", "BASELINE"):
            self.ui._auto_status_changed(a, transient, "接待状态变化")
            self.assertEqual(self.ui.auto_outcomes[a][0], "ANSWER_PRESENT")
            self.assertFalse(self.ui._has_recent_unverified_outcome(a))
        self.assertTrue(self.ui._has_recent_unverified_outcome(b))
        self.ui._auto_status_changed(a, "GENERATING", "处理下一位买家")
        self.ui._auto_status_changed(a, "STORE_RECEIPT_CONFIRMED", "迟到提示")
        self.assertEqual(self.ui.auto_outcomes[a][0], "GENERATING")
        self.ui._identity_epochs[b] = self.ui._identity_epochs.get(b, 0) + 1
        self.ui._auto_status_changed(b, "STORE_RECEIPT_CONFIRMED", "上次店铺登录的回执")
        self.assertNotEqual(self.ui.auto_outcomes[b][0], "ANSWER_PRESENT")

    def test_answer_present_replaces_old_sent_and_stays_scoped_to_shop(self):
        a, b = self.a["session_id"], self.b["session_id"]
        runtime = {"enabled": True, "ready": True, "phase": "RUNNING", "in_flight": False}
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False), bind_browser=Mock())
        with patch.object(self.ui, "store_runtime", SimpleNamespace(metadata=lambda _: runtime)), \
             patch.object(self.ui, "store_source", SimpleNamespace(metadata=lambda _: {"receive_result_unverified": False})), \
             patch.object(self.ui, "auto_controller", controller), \
             patch.object(self.ui, "_auto_capability", return_value={"mode": "send", "can_observe": True, "can_send": True}):
            self.ui._auto_status_changed(a, "SENT", "平台新增消息 ID 已确认")
            self.assertIn("最近一次回复已获平台确认", self.ui.auto_status_label.text())
            self.assertIn("平台出站，买家收件待核对", self.ui.auto_status_label.text())
            self.ui._auto_status_changed(a, "ANSWER_PRESENT", "平台历史已确认存在回复，发送方未核实")
            self.assertEqual(self.ui.auto_outcomes[a][0], "ANSWER_PRESENT")
            self.assertIn("平台已有回复，发送方未核实", self.ui.auto_status_label.text())
            self.assertNotIn("最近一次回复已获平台确认", self.ui.auto_status_label.text())
            self.ui._auto_status_changed(b, "SENT", "另一店的回复已确认")
            self.assertIn("发送方未核实", self.ui.auto_status_label.text())
            self.ui.open_session(b)
            self.assertEqual(self.ui.current_session_id, b)
            self.assertIn("最近一次回复已获平台确认", self.ui.auto_status_label.text())
            self.ui.open_session(a)
            self.assertEqual(self.ui.current_session_id, a)
            self.assertIn("发送方未核实", self.ui.auto_status_label.text())
            runtime["in_flight"] = True
            self.ui._restore_auto_controls()
            self.assertIn("消息处理中", self.ui.auto_status_label.text())
            self.assertNotIn("最近一次回复已获平台确认", self.ui.auto_status_label.text())
            runtime["in_flight"] = False
            self.ui._restore_auto_controls()
            self.assertIn("发送方未核实", self.ui.auto_status_label.text())
            # An independent late receipt may refer to another ticket and must
            # not replace this current outcome.
            self.ui._auto_status_changed(a, "RECEIPT_CONFIRMED", "较早的历史回复存在")
            self.assertEqual(self.ui.auto_outcomes[a][0], "ANSWER_PRESENT")
            self.assertIn("发送方未核实", self.ui.auto_status_label.text())
            controller.has_unverified_dispatch.return_value = True
            self.ui._auto_status_changed(a, "SENT_UNVERIFIED", "发送结果待核验")
            self.assertIn("待核验", self.ui.auto_status_label.text())
            self.assertNotIn("最近一次回复已获平台确认", self.ui.auto_status_label.text())
            controller.has_unverified_dispatch.return_value = False
            self.ui._auto_status_changed(a, "STORE_RECEIPT_CONFIRMED", "原问题已有平台答复")
            self.ui._auto_status_changed(a, "ARMED", "本店接待恢复")
            self.assertIn("平台已有回复，发送方未核实", self.ui.auto_status_label.text())
            self.assertNotIn("最近一次发送或保护结果待核验", self.ui.auto_status_label.text())


if __name__ == "__main__":
    unittest.main()
