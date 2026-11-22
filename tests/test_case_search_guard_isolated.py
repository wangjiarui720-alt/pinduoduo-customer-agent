"""Case results cannot be changed while a new search is pending."""
import unittest
from unittest.mock import patch
from tests import test_knowledge_hidden_search_full_isolated as base

EXTRA = r'''
ui.cs_search_edit.clear();ui._switch_to_cs_tab();app.processEvents()
ui._save_cs_draft(1,1,'未提交',{'title':'留存'},ui._current_shop_identity)
drafts=list(ui._cs_drafts)
assert ui.cs_table.isEnabled() and ui.cs_table.rowCount()==3
assert ui.cs_table.item(0,0).data(Qt.ItemDataRole.UserRole)==1
before=rows[0].enabled; service.update_customer_service.reset_mock()
buttons=ui.cs_table.cellWidget(0,5).findChildren(PushButton)
ui.cs_search_edit.setText('does-not-match')
assert ui._cs_search_timer.isActive() and not ui.cs_table.isEnabled()
buttons[1].click();app.processEvents()
assert rows[0].enabled is before and not service.update_customer_service.called
QTest.qWait(450);app.processEvents()
assert ui.cs_table.rowCount()==0 and ui.cs_table.isEnabled()
assert ui._cs_drafts==drafts
ui.cs_search_edit.setText('paired');assert not ui.cs_table.isEnabled()
QTest.qWait(450);app.processEvents()
assert ui.cs_table.isEnabled()
assert [ui.cs_table.item(i,0).data(Qt.ItemDataRole.UserRole) for i in range(ui.cs_table.rowCount())]==[1,3]
# Failed reads stay blocked and retry restores only the verified result.
service.list_customer_service_with_disabled.side_effect=RuntimeError('fake read failure')
ui.cs_search_edit.setText('衣服');QTest.qWait(450);app.processEvents()
assert not ui.cs_table.isEnabled() and not ui.cs_retry_btn.isHidden() and ui.cs_table.rowCount()==0
service.list_customer_service_with_disabled.side_effect=lambda sid:[r for r in rows if r.shop_id==sid]
ui._retry_cs_table();app.processEvents()
assert ui.cs_table.isEnabled() and ui.cs_retry_btn.isHidden()
assert ui.cs_table.item(0,0).data(Qt.ItemDataRole.UserRole)==2
# A view transition during debounce keeps the draft and restores correct results.
ui.cs_search_edit.setText('paired');assert not ui.cs_table.isEnabled()
ui._switch_to_base_rules_tab();QTest.qWait(350);app.processEvents()
assert not ui.cs_table.isEnabled() and ui._cs_drafts==drafts
ui._switch_to_cs_tab();app.processEvents()
assert ui.cs_table.isEnabled() and ui.cs_table.rowCount()==2
assert ui.current_shop_id==1 and ui._cs_drafts==drafts
# New search during a synchronous read must not unlock stale results.
state={'calls':0}
def reentrant(sid):
 state['calls']+=1
 if state['calls']==1:ui.cs_search_edit.setText('衣服')
 return [r for r in rows if r.shop_id==sid]
service.list_customer_service_with_disabled.side_effect=reentrant
ui._refresh_cs_table();app.processEvents()
assert ui._cs_search_timer.isActive() and not ui.cs_table.isEnabled()
QTest.qWait(450);app.processEvents()
assert ui.cs_table.isEnabled() and ui.cs_table.rowCount()==1
assert ui.cs_table.item(0,0).data(Qt.ItemDataRole.UserRole)==2
assert ui._cs_drafts==drafts
# Switching stores while a new search is pending cannot expose prior rows.
ui.cs_search_edit.setText('another');assert not ui.cs_table.isEnabled()
ui.shop_combo.setCurrentIndex(1);app.processEvents()
assert ui.current_shop_id==2 and ui.cs_table.isEnabled()
assert ui.cs_table.rowCount()==1 and ui.cs_table.item(0,0).data(Qt.ItemDataRole.UserRole)==999
assert ui._cs_drafts==drafts
ui.shop_combo.setCurrentIndex(0);app.processEvents()
assert ui.current_shop_id==1 and ui.cs_table.isEnabled()
assert not ui.cs_search_edit.text() and not ui._cs_search_timer.isActive()
assert [ui.cs_table.item(i,0).data(Qt.ItemDataRole.UserRole) for i in range(ui.cs_table.rowCount())]==[1,2,3]
assert ui._cs_drafts==drafts
ui.close();app.processEvents();print('CASE_TAGS_UI_PASS')
'''
class CaseSearchGuardIsolation(unittest.TestCase):
 def test_case_search_stale_actions_at_supported_scales(self):
  anchor='ui._show_message=Mock();ui.show();app.processEvents();ui._switch_to_cs_tab()'
  self.assertEqual(base._RUNNER.count(anchor),1)
  runner=base._RUNNER.split(anchor)[0]+anchor+'\n'+EXTRA
  with patch.object(base,'_RUNNER',runner):
   case=base.KnowledgeHiddenSearchIsolation('test_hidden_search_is_deferred_and_reapplied')
   result=unittest.TestResult();case.run(result)
   self.assertTrue(result.wasSuccessful(),str(result.failures)+str(result.errors))
if __name__=='__main__': unittest.main()

