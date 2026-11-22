import unittest
from types import SimpleNamespace
from PyQt6.QtCore import Qt
from tests import test_knowledge_shop_state as fixture
class RulesSelectionTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): fixture.KnowledgeShopStateTests.setUpClass();cls.app=fixture.KnowledgeShopStateTests.app
 def setUp(self):
  self.fx=fixture.KnowledgeShopStateTests('runTest');self.fx.setUp();self.addCleanup(self.fx.tearDown);self.p=self.fx.page;self.s=self.fx.service
  self.s.list_base_rules.return_value=[self.rule(1),self.rule(2)];self.p._switch_to_base_rules_tab();self.app.processEvents()
 @staticmethod
 def rule(i):return SimpleNamespace(id=i,section_title='rule'+str(i),scenario='x',aliases='a',answer='b',enabled=True,updated_at=None)
 def sid(self):
  selected=self.p.base_rules_table.selectionModel().selectedRows(0)
  return self.p.base_rules_table.item(selected[0].row(),0).data(Qt.ItemDataRole.UserRole) if selected else None
 def test_reorder_keeps_rule(self):
  self.p.base_rules_table.selectRow(0);self.s.list_base_rules.return_value=[self.rule(2),self.rule(1)];self.assertTrue(self.p._refresh_base_rules_table());self.assertEqual(self.sid(),1)
 def test_removed_clears_selection(self):
  self.p.base_rules_table.selectRow(0);self.s.list_base_rules.return_value=[self.rule(2)];self.assertTrue(self.p._refresh_base_rules_table());self.assertIsNone(self.sid())
 def test_user_clear_remains_clear(self):
  self.p.base_rules_table.selectRow(0);self.p.base_rules_table.clearSelection();self.s.list_base_rules.return_value=[self.rule(2),self.rule(1)];self.assertTrue(self.p._refresh_base_rules_table());self.assertIsNone(self.sid())
 def test_selection_during_render_tracks_identity(self):
  table=self.p.base_rules_table;table.selectRow(0);fired=[]
  def on_item(item):
   if not fired and item.column()==0 and item.data(Qt.ItemDataRole.UserRole)==2:
    fired.append(True);table.selectRow(1)
  table.itemChanged.connect(on_item);self.s.list_base_rules.return_value=[self.rule(2),self.rule(1)]
  try:self.assertTrue(self.p._refresh_base_rules_table())
  finally:table.itemChanged.disconnect(on_item)
  self.assertTrue(fired);self.assertEqual(self.sid(),2)
 def test_reentrant_refresh_retains_newer_result(self):
  table=self.p.base_rules_table;table.selectRow(0);fired=[]
  def on_item(item):
   if not fired and item.column()==0 and item.data(Qt.ItemDataRole.UserRole)==2:
    fired.append(True);self.s.list_base_rules.return_value=[self.rule(3)];self.p._refresh_base_rules_table()
  table.itemChanged.connect(on_item);self.s.list_base_rules.return_value=[self.rule(2),self.rule(1)]
  try:self.assertIsNone(self.p._refresh_base_rules_table())
  finally:table.itemChanged.disconnect(on_item)
  self.assertTrue(fired);self.assertEqual(table.rowCount(),1);self.assertEqual(table.item(0,0).data(Qt.ItemDataRole.UserRole),3);self.assertIsNone(self.sid())
 def test_duplicate_id_clears_selection(self):
  self.p.base_rules_table.selectRow(0);self.s.list_base_rules.return_value=[self.rule(1),self.rule(1)];self.assertTrue(self.p._refresh_base_rules_table());self.assertIsNone(self.sid())
 def test_failure_clears_then_retry_no_stale_selection(self):
  from unittest.mock import patch
  self.p.base_rules_table.selectRow(0);self.s.list_base_rules.side_effect=RuntimeError('synthetic')
  with patch.object(self.p,'_show_message'):self.assertFalse(self.p._refresh_base_rules_table())
  self.assertEqual(self.p.base_rules_table.rowCount(),0);self.assertIsNone(self.sid());self.assertTrue(self.p._base_rules_refresh_required)
  self.s.list_base_rules.side_effect=None;self.s.list_base_rules.return_value=[self.rule(2),self.rule(1)];self.assertTrue(self.p._refresh_base_rules_table());self.assertIsNone(self.sid());self.assertFalse(self.p._base_rules_refresh_required)
 def test_shop_change_does_not_reload_or_change_rule_selection(self):
  self.p.base_rules_table.selectRow(0);self.s.list_base_rules.reset_mock();self.p.shop_combo.setCurrentIndex(1);self.app.processEvents();self.s.list_base_rules.assert_not_called();self.assertEqual(self.sid(),1)
 def test_user_clear_during_render_is_preserved(self):
  table=self.p.base_rules_table;table.selectRow(0);fired=[]
  def on_item(item):
   if not fired and item.column()==0 and item.data(Qt.ItemDataRole.UserRole)==2:
    fired.append(True);table.clearSelection()
  table.itemChanged.connect(on_item);self.s.list_base_rules.return_value=[self.rule(2),self.rule(1)]
  try:self.assertTrue(self.p._refresh_base_rules_table())
  finally:table.itemChanged.disconnect(on_item)
  self.assertTrue(fired);self.assertIsNone(self.sid())
