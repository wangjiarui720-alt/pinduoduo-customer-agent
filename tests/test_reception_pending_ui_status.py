import importlib.util, os, sys, unittest
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from types import SimpleNamespace, MethodType
from unittest.mock import Mock, patch
from tests import test_native_reception as fixture
import ui.native_reception as candidate
class UIOnlyRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls): fixture.NativeReceptionTests.setUpClass()
    def setUp(self):
        self.qt=fixture.NativeReceptionTests('runTest'); self.qt.setUp(); self.addCleanup(self.qt.tearDown)
    def render(self,pending, outcome=None):
        ui=self.qt.ui; sid=self.qt.b['session_id']; ui.current_session_id=sid
        runtime={'enabled':True,'ready':True,'phase':'RUNNING','queued':0,'pending_replies':pending}
        fleet={'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'}
        if outcome: ui.auto_outcomes[sid]=outcome
        controller=SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
        with patch.object(ui,'_store_factory_requested',True), patch.object(ui,'fleet',SimpleNamespace(store_metadata=lambda _:fleet)), patch.object(ui,'store_runtime',SimpleNamespace(metadata=lambda _:runtime)), patch.object(ui,'store_source',SimpleNamespace(metadata=lambda _:{})), patch.object(ui,'auto_controller',controller), patch.object(ui,'_auto_capability',return_value={'mode':'send','can_observe':True,'can_send':True}), patch.object(ui,'_restore_auto_controls',MethodType(candidate.NativeReceptionUI._restore_auto_controls,ui)):
            ui._restore_auto_controls(); return ui.auto_status_label.text()
    def test_partial_zero_warns_without_implying_empty_backlog(self):
        text=self.render({'phase':'PARTIAL','candidate_count':0,'diagnostics':['PENDING_LATEST_UNVERIFIED']})
        self.assertIn('部分待回复状态未核实',text); self.assertNotIn('待回复候选 0',text)
        self.assertIn('JVE 仅提供建议',text)
    def test_partial_positive_does_not_imply_count_is_total(self):
        text=self.render({'phase':'PARTIAL','candidate_count':3,'blocked_count':5})
        self.assertIn('部分待回复状态未核实',text); self.assertNotIn('待回复候选 3',text)
        self.assertNotIn('5 条候选未入队',text)
    def test_clean_ready_preserves_existing_candidate_and_not_delivery_success(self):
        text=self.render({'phase':'READY','candidate_count':3,'blocked_count':5})
        self.assertIn('已加载会话待回复候选 3，排队 0',text); self.assertNotIn('未核实',text)
        self.assertNotIn('回复成功',text); self.assertNotIn('未入队',text)
    def test_unverified_timeout_and_source_managed_preserved(self):
        for phase, label in [('UNVERIFIED','待回复状态暂未核实'),('READ_TIMEOUT','待回复状态暂未核实'),('SOURCE_MANAGED','平台页面待回复由消息源逐条核验')]:
            with self.subTest(phase=phase): self.assertIn(label,self.render({'phase':phase,'candidate_count':0}))
    def test_last_confirmed_send_does_not_hide_partial_warning(self):
        text=self.render({'phase':'PARTIAL','candidate_count':0},('SENT','synthetic'))
        self.assertIn('最近一次回复已获平台确认',text); self.assertIn('部分待回复状态未核实',text)

if __name__=='__main__': unittest.main()
