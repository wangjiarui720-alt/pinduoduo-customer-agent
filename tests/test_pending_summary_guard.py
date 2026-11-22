from tests.test_reception_pending_ui_status import UIOnlyRegression
class PendingContradictionRegression(UIOnlyRegression):
 def test_impossible_count_stays_unverified(self):
  text=self.render({"phase":"READY","candidate_count":999,"scanned_count":0})
  self.assertIn("待回复状态暂未核实",text);self.assertNotIn("候选 999",text)
 def test_inconsistent_ready_stays_unverified(self):
  text=self.render({"phase":"READY","candidate_count":2,"diagnostics":["PENDING_LATEST_UNVERIFIED"]})
  self.assertIn("待回复状态暂未核实",text);self.assertNotIn("候选 2",text)
 def test_invalid_blocked_count_is_not_published(self):
  text=self.render({"phase":"READY","candidate_count":0,"last_blocked_count":9})
  self.assertNotIn("9 条候选提交受阻",text)
 def test_complete_but_contradictory_ready_does_not_publish_number(self):
  import ui.native_reception as native
  p={'phase':'READY','candidate_count':2,'scanned_count':2,'total_count':2,'read_count':1,'last_blocked_count':0,'skipped':dict.fromkeys(native._PENDING_DETAIL_SKIP_KEYS,0),'diagnostics':['PENDING_LATEST_UNVERIFIED']}
  text=self.render(p);self.assertIn('待回复状态暂未核实',text);self.assertNotIn('待回复候选 2',text)
 def test_complete_valid_batch_keeps_loaded_scope(self):
  import ui.native_reception as native
  p={'phase':'READY','candidate_count':2,'scanned_count':3,'total_count':5,'read_count':1,'last_blocked_count':1,'skipped':dict.fromkeys(native._PENDING_DETAIL_SKIP_KEYS,0),'diagnostics':[]}
  text=self.render(p);self.assertIn('已加载会话待回复候选 2 · 当前队列 0',text);self.assertIn('1 条候选提交受阻',text);self.assertNotIn('全部已回复',text)
