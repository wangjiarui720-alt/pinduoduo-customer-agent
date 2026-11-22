"""Case and scene rows retain identity across filtering and reentrant renders."""
import unittest
from unittest.mock import patch
from tests import test_knowledge_hidden_search_full_isolated as base

EXTRA=r'''
ui.cs_search_edit.clear();ui._switch_to_cs_tab();app.processEvents()
ui._save_cs_draft(1,1,'未提交',{'title':'留存'},ui._current_shop_identity); drafts=list(ui._cs_drafts)
ui.cs_table.selectRow(0);app.processEvents()
assert ui.cs_table.item(ui.cs_table.currentRow(),0).data(Qt.ItemDataRole.UserRole)==1
ui.cs_search_edit.setText('衣服');QTest.qWait(450);app.processEvents()
assert ui.cs_table.rowCount()==1 and not ui.cs_table.selectionModel().selectedRows()
ui.cs_search_edit.clear();QTest.qWait(450);app.processEvents()
ui.cs_table.selectRow(0);app.processEvents()
service.list_customer_service_with_disabled.side_effect=lambda sid:list(reversed([r for r in rows if r.shop_id==sid]))
ui._refresh_cs_table();app.processEvents()
selected=ui.cs_table.selectionModel().selectedRows();assert len(selected)==1
assert ui.cs_table.item(selected[0].row(),0).data(Qt.ItemDataRole.UserRole)==1
ui.cs_table.clearSelection();ui._refresh_cs_table();app.processEvents();assert not ui.cs_table.selectionModel().selectedRows()
# A newer selection made during rendering follows its identity, not its old row number.
service.list_customer_service_with_disabled.side_effect=lambda sid:[r for r in rows if r.shop_id==sid]
ui._refresh_cs_table();ui.cs_table.selectRow(0);app.processEvents()
service.list_customer_service_with_disabled.side_effect=lambda sid:list(reversed([r for r in rows if r.shop_id==sid]))
fired_select=[]
def select_case(item):
 if not fired_select:
  fired_select.append(1);ui.cs_table.selectRow(2)
ui.cs_table.itemChanged.connect(select_case);ui._refresh_cs_table();ui.cs_table.itemChanged.disconnect(select_case)
selected=ui.cs_table.selectionModel().selectedRows();assert fired_select and len(selected)==1
assert ui.cs_table.item(selected[0].row(),0).data(Qt.ItemDataRole.UserRole)==3
service.list_customer_service_with_disabled.side_effect=lambda sid:[r for r in rows if r.shop_id==sid]
fired=[]
def case_changed(item):
 if not fired:
  fired.append(1);ui.shop_combo.setCurrentIndex(1)
ui.cs_table.itemChanged.connect(case_changed)
ui._refresh_cs_table();app.processEvents();ui.cs_table.itemChanged.disconnect(case_changed)
assert fired and ui.current_shop_id==2 and ui.cs_table.rowCount()==1
assert ui.cs_table.item(0,0).data(Qt.ItemDataRole.UserRole)==999
assert ui.cs_table.item(0,1).text()=='another'
assert ui._cs_drafts==drafts
ui.shop_combo.setCurrentIndex(0);ui._switch_to_scene_tab();app.processEvents()
def p(i,name,shop):
 return Row(id=i,shop_id=shop,goods_id=i,goods_name=name,extracted_content='',price='',price_min=None,price_max=None,sold_quantity=None,specifications=None,created_at=None,updated_at=None,last_extracted_at=None,thumb_url=None)
service.list_products_by_shop.side_effect=None;service.list_products_by_shop.return_value=[p(201,'Alpha',1),p(202,'Beta',1)]
ui._refresh_scene_products();app.processEvents();ui.scene_product_table.selectRow(0);app.processEvents()
assert ui.scene_product_table.item(0,0).data(Qt.ItemDataRole.UserRole)==201
ui.scene_product_search.setText('Beta');QTest.qWait(450);app.processEvents()
assert ui.scene_product_table.rowCount()==1 and not ui.scene_product_table.selectionModel().selectedRows()
ui.scene_product_search.clear();QTest.qWait(450);app.processEvents()
ui.scene_product_table.selectRow(0);app.processEvents()
service.list_products_by_shop.return_value=[p(202,'Beta',1),p(201,'Alpha',1)]
ui._refresh_scene_products();app.processEvents()
selected=ui.scene_product_table.selectionModel().selectedRows();assert len(selected)==1
assert ui.scene_product_table.item(selected[0].row(),0).data(Qt.ItemDataRole.UserRole)==201
ui.scene_product_table.clearSelection();ui._refresh_scene_products();app.processEvents();assert not ui.scene_product_table.selectionModel().selectedRows()
service.list_products_by_shop.return_value=[p(201,'Alpha',1),p(202,'Beta',1)]
ui._refresh_scene_products();ui.scene_product_table.selectRow(0);app.processEvents()
service.list_products_by_shop.return_value=[p(202,'Beta',1),p(201,'Alpha',1)]
fired_select=[]
def select_scene(item):
 if not fired_select:
  fired_select.append(1);ui.scene_product_table.selectRow(1)
ui.scene_product_table.itemChanged.connect(select_scene);ui._refresh_scene_products();ui.scene_product_table.itemChanged.disconnect(select_scene)
selected=ui.scene_product_table.selectionModel().selectedRows();assert fired_select and len(selected)==1
assert ui.scene_product_table.item(selected[0].row(),0).data(Qt.ItemDataRole.UserRole)==202
service.list_products_by_shop.side_effect=lambda sid:[p(201,'Old A',1)] if sid==1 else [p(202,'New B',2)]
ui._refresh_scene_products();app.processEvents();fired=[]
def scene_changed(item):
 if not fired:
  fired.append(1);ui.shop_combo.setCurrentIndex(1)
ui.scene_product_table.itemChanged.connect(scene_changed)
ui._refresh_scene_products();app.processEvents();ui.scene_product_table.itemChanged.disconnect(scene_changed)
assert fired and ui.current_shop_id==2 and ui.scene_product_table.rowCount()==1
assert ui.scene_product_table.item(0,0).text()=='202' and ui.scene_product_table.item(0,1).text()=='New B'
assert ui._cs_drafts==drafts
# Both views fail closed and recover only after their underlying read succeeds.
service.list_customer_service_with_disabled.side_effect=RuntimeError('fake case read')
ui._switch_to_cs_tab();app.processEvents()
assert ui.cs_table.rowCount()==0 and not ui.cs_table.isEnabled() and not ui.cs_retry_btn.isHidden()
service.list_customer_service_with_disabled.side_effect=lambda sid:[r for r in rows if r.shop_id==sid]
ui._retry_cs_table();app.processEvents()
assert ui.cs_table.isEnabled() and ui.cs_table.rowCount()==1 and ui.cs_table.item(0,0).data(Qt.ItemDataRole.UserRole)==999
service.list_products_by_shop.side_effect=RuntimeError('fake scene read')
ui._switch_to_scene_tab();app.processEvents()
assert ui._scene_read_failed and ui.scene_product_table.rowCount()==0 and not ui.scene_retry_btn.isHidden()
service.list_products_by_shop.side_effect=lambda sid:[p(202,'New B',2)]
ui._retry_product_scene('scene');app.processEvents()
assert not ui._scene_read_failed and ui.scene_product_table.rowCount()==1 and ui.scene_product_table.item(0,0).text()=='202'
assert ui._cs_drafts==drafts
ui.close();app.processEvents();print('CASE_TAGS_UI_PASS')
'''

class CaseSceneSelectionIsolation(unittest.TestCase):
 def test_selection_and_reentry_at_supported_scales(self):
  anchor='ui._show_message=Mock();ui.show();app.processEvents();ui._switch_to_cs_tab()'
  self.assertEqual(base._RUNNER.count(anchor),1)
  runner=base._RUNNER.split(anchor)[0]+anchor+'\n'+EXTRA
  with patch.object(base,'_RUNNER',runner):
   case=base.KnowledgeHiddenSearchIsolation('test_hidden_search_is_deferred_and_reapplied')
   result=unittest.TestResult();case.run(result)
   self.assertTrue(result.wasSuccessful(),str(result.failures)+str(result.errors))

if __name__=='__main__':unittest.main()
