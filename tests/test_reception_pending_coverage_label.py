"""Offline UI checks: loaded pending candidates do not imply a cleared backlog."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from tests import test_native_reception as fixtures
from ui.native_reception import NativeReceptionUI


class PendingCoverageLabelTests(TestCase):
    @classmethod
    def setUpClass(cls):
        fixtures.NativeReceptionTests.setUpClass()

    def setUp(self):
        self.fixture = fixtures.NativeReceptionTests("runTest")
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.ui = self.fixture.ui

    def render(self, session, pending, *, queue=0, unverified=False):
        sid = session["session_id"]
        self.ui.current_session_id = sid
        state = {"enabled": True, "ready": True, "phase": "RUNNING",
                 "queued": queue, "pending_replies": pending}
        fleet = {"enabled": True, "ready": True, "desired": True, "phase": "RUNNING"}
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=unverified))
        with patch.object(self.ui, "_store_factory_requested", True), \
                patch.object(self.ui, "fleet", SimpleNamespace(store_metadata=lambda _: fleet)), \
                patch.object(self.ui, "store_runtime", SimpleNamespace(metadata=lambda _: state)), \
                patch.object(self.ui, "store_source", SimpleNamespace(metadata=lambda _: {})), \
                patch.object(self.ui, "auto_controller", controller), \
                patch.object(self.ui, "_auto_capability", return_value={"mode": "send", "can_observe": True, "can_send": True}):
            NativeReceptionUI._restore_auto_controls(self.ui)
        return self.ui.auto_status_label.text()

    def test_pdd_source_managed_explicitly_limits_scope(self):
        text = self.render(self.fixture.a, {"phase": "SOURCE_MANAGED", "can_send": False})
        self.assertIn("待回复覆盖范围待核验", text)
        self.assertIn("平台页面待回复由消息源逐条核验（仅已加载部分）", text)
        self.assertNotIn("新咨询和待回复自动处理", text)
        self.assertNotIn("全部已回复", text)

    def test_ready_counts_are_limited_to_loaded_conversations_on_both_platforms(self):
        for shop in (self.fixture.a, self.fixture.b):
            with self.subTest(platform=shop["platform"]):
                text = self.render(shop, {"phase": "READY", "candidate_count": 0})
                self.assertIn("已加载会话待回复候选 0，排队 0", text)
                self.assertIn("待回复覆盖范围待核验", text)
                self.assertNotIn("全部已回复", text)

    def test_partial_and_unverified_never_show_stale_counts(self):
        for phase, expected in (("PARTIAL", "部分待回复状态未核实"),
                                ("UNVERIFIED", "待回复状态暂未核实"),
                                ("READ_TIMEOUT", "待回复状态暂未核实")):
            with self.subTest(phase=phase):
                text = self.render(self.fixture.a, {"phase": phase, "candidate_count": 3}, queue=2)
                self.assertIn(expected, text)
                self.assertNotIn("待回复候选 3", text)
                self.assertNotIn("待回复自动处理", text)

    def test_invalid_or_missing_fields_do_not_turn_into_zero_or_old_counts(self):
        for pending, queue in (({}, 0), ({"phase": None, "candidate_count": 3}, 2),
                               ({"phase": [], "candidate_count": 3}, 2),
                               ({"phase": {}, "candidate_count": 3}, 2),
                               ({"phase": "READY", "candidate_count": True}, 0),
                               ({"phase": "READY", "candidate_count": 3}, True)):
            with self.subTest(pending=pending, queue=queue):
                text = self.render(self.fixture.a, pending, queue=queue)
                self.assertIn("已加载会话待回复状态暂未核实", text)
                self.assertNotIn("待回复候选 3", text)
                self.assertNotIn("接待设置暂不可用", text)

    def test_unverified_delivery_is_not_turned_into_confirmed(self):
        sid = self.fixture.a["session_id"]
        self.ui.auto_outcomes[sid] = ("SENT", "旧回复已确认")
        text = self.render(self.fixture.a, {"phase": "SOURCE_MANAGED"}, unverified=True)
        self.assertIn("结果待核验", text)
        self.assertNotIn("已获平台确认", text)
