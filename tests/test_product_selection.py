import unittest
from unittest.mock import patch
from PyQt6.QtCore import Qt
from tests import test_knowledge_product_filter as fx
class FilterSelectionCandidate(unittest.TestCase):
 @classmethod
 def setUpClass(cls): fx.KnowledgeProductFilterTests.setUpClass();cls.app=fx.KnowledgeProductFilterTests.app
 def setUp(self):
  self.f=fx.KnowledgeProductFilterTests('runTest');self.f.setUp();self.addCleanup(self.f.tearDown);self.ui=self.f.page;self.ui.resize(1100,700);self.ui.show();self.app.processEvents()
 def sel(self):
  table=self.ui.product_table; rows=table.selectionModel().selectedRows(0)
  return [(table.item(x.row(),0).data(Qt.ItemDataRole.UserRole),table.item(x.row(),0).text()) for x in rows]
 def test_filtered_out_clears_selected_item(self):
  t=self.ui.product_table;t.selectRow(0);self.assertEqual(self.sel(),[(101,'101')])
  self.ui.product_name_search.setText('Beta');self.ui._product_search_timer.stop();self.ui._finish_product_search();self.app.processEvents()
  self.assertEqual(t.rowCount(),1);self.assertEqual(self.sel(),[]);self.assertEqual(t.item(0,0).text(),'102')
 def test_reorder_keeps_selected_identity(self):
  t=self.ui.product_table;t.selectRow(0);self.f.products[1].reverse();self.ui._refresh_product_table();self.app.processEvents()
  self.assertEqual(self.sel(),[(101,'101')]);self.assertEqual(t.currentRow(),1)
 def test_reentrant_new_selection_and_cancel_are_not_overwritten(self):
  ui=self.ui;t=ui.product_table;self.f.products[1].append(fx.product(103,'Gamma',''));ui._refresh_product_table();t.selectRow(0)
  self.f.products[1]=[self.f.products[1][1],self.f.products[1][0],self.f.products[1][2]]
  original=t.setCellWidget;fired=[]
  def new_selection(row,col,w):
   original(row,col,w)
   if row==2 and col==1 and not fired:
    fired.append(True);t.selectRow(2)
  with patch.object(t,'setCellWidget',side_effect=new_selection):ui._refresh_product_table()
  self.assertTrue(fired);self.assertEqual(self.sel(),[(103,'103')])
  t.selectRow(1);fired.clear()
  def cancel(row,col,w):
   original(row,col,w)
   if row==2 and col==1 and not fired:fired.append(True);t.clearSelection()
  with patch.object(t,'setCellWidget',side_effect=cancel):ui._refresh_product_table()
  self.assertTrue(fired);self.assertEqual(self.sel(),[])
 def test_newer_render_is_not_overwritten_by_old(self):
  ui=self.ui;t=ui.product_table;t.selectRow(0);original=t.setItem;fired=[]
  def reentrant(row,col,item):
   original(row,col,item)
   if row==0 and col==0 and not fired:
    fired.append(True);ui.product_name_search.setText('Beta');ui._product_search_timer.stop();ui._finish_product_search()
  with patch.object(t,'setItem',side_effect=reentrant):ui._render_product_table()
  self.assertTrue(fired);self.assertEqual(t.rowCount(),1);self.assertEqual(t.item(0,0).text(),'102');self.assertEqual(self.sel(),[])
 def test_shop_change_clears_selection(self):
  self.ui.product_table.selectRow(0);self.ui.shop_combo.setCurrentIndex(1);self.app.processEvents();self.assertEqual(self.sel(),[])
 def test_filter_that_keeps_selection_preserves_identity_after_row_moves(self):
  t=self.ui.product_table;t.selectRow(1);self.assertEqual(self.sel(),[(102,'102')])
  self.ui.product_name_search.setText('Beta');self.ui._product_search_timer.stop();self.ui._finish_product_search();self.app.processEvents()
  self.assertEqual(self.sel(),[(102,'102')]);self.assertEqual(t.currentRow(),0)
 def test_shop_switch_reentrant_during_render_leaves_new_shop(self):
  ui=self.ui;t=ui.product_table;t.selectRow(0);original=t.setItem;fired=[]
  def reentrant(row,col,item):
   original(row,col,item)
   if row==0 and col==0 and not fired:
    fired.append(True);ui.shop_combo.setCurrentIndex(1)
  with patch.object(t,'setItem',side_effect=reentrant):ui._render_product_table()
  self.assertTrue(fired);self.assertEqual(ui.current_shop_id,2);self.assertEqual(t.rowCount(),1);self.assertEqual(t.item(0,0).text(),'102');self.assertEqual(t.item(0,1).text(),'另一家店 Beta');self.assertEqual(self.sel(),[])
 def test_explicit_deselect_stays_deselected_after_reorder(self):
  t=self.ui.product_table;t.selectRow(0);t.clearSelection();self.assertEqual(self.sel(),[])
  self.f.products[1].reverse();self.ui._refresh_product_table();self.app.processEvents();self.assertEqual(self.sel(),[])
