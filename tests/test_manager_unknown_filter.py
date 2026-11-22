import unittest
from unittest.mock import patch
from tests import test_reception_shop_manager as fx
class ManagerUnknownFilterTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): fx.ReceptionShopManagerTests.setUpClass()
 def setUp(self): self.c=fx.ReceptionShopManagerTests("runTest");self.c.setUp();self.addCleanup(self.c.tearDown)
 def test_unknown_fleet_status_preserves_and_disables_until_recovered(self):
  c=self.c;u=c.ui;c.choose(c.a["session_id"]); before=c.registry.path.read_bytes();page=c.host.current_session_id
  for key in ("duty","verified","pending"):
   def good(s): return {"verified":True,"pending":True,"duty":True,"_status_read_failed":False}
   def bad(s): return {"verified":True,"pending":True,"duty":False,"_status_read_failed":True}
   with patch.object(c.host,"_session_flags",side_effect=good,create=True) as flag:
    u.status_filter.setCurrentIndex(u.status_filter.findData(key));u.refresh_sessions();self.assertFalse(u._read_failed);self.assertEqual(u.table.rowCount(),2);selected=u._selected_sid();
    original_controls={(r,k):u.table.cellWidget(r,k).isEnabled() for r in range(u.table.rowCount()) for k in (1,3,4,5,7) if u.table.cellWidget(r,k) is not None}
    flag.side_effect=bad;u.refresh_sessions();self.assertTrue(u._read_failed);self.assertEqual(u.table.rowCount(),2);self.assertEqual(u._selected_sid(),selected);self.assertFalse(u.open_button.isEnabled());self.assertIn("店铺状态读取失败",u.status_label.text());self.assertIn("操作已禁用",u.status_label.text());self.assertNotIn("private",u.status_label.text());
    for r,k in original_controls:self.assertFalse(u.table.cellWidget(r,k).isEnabled())
    flag.side_effect=good;u.refresh_sessions();self.assertFalse(u._read_failed);self.assertEqual(u.table.rowCount(),2);self.assertEqual(u._selected_sid(),selected);self.assertTrue(u.open_button.isEnabled());
    for (r,k),enabled in original_controls.items():self.assertEqual(u.table.cellWidget(r,k).isEnabled(),enabled)
  self.assertEqual(c.registry.path.read_bytes(),before);self.assertEqual(c.host.current_session_id,page)
 def test_reentrant_newer_filter_and_draft_are_not_overwritten(self):
  from PyQt6.QtWidgets import QPlainTextEdit
  c=self.c;u=c.ui;c.host.open_session(c.a['session_id']);c.host.draft=QPlainTextEdit();c.host.draft.setPlainText('未发送草稿');before=c.registry.path.read_bytes()
  fired=[]
  def flags(s):
   if not fired:
    fired.append(True);u.status_filter.setCurrentIndex(u.status_filter.findData('verified'))
    return {'duty':False,'verified':False,'pending':False,'_status_read_failed':True}
   return {'duty':True,'verified':True,'pending':True,'_status_read_failed':False}
  with patch.object(c.host,'_session_flags',side_effect=flags,create=True):
   u.status_filter.setCurrentIndex(u.status_filter.findData('duty'))
   self.assertEqual(u.status_filter.currentData(),'verified');self.assertFalse(u._read_failed);self.assertEqual(u.table.rowCount(),2)
   self.assertNotIn('读取失败',u.status_label.text());self.assertEqual(c.host.draft.toPlainText(),'未发送草稿')
   self.assertEqual(c.host.current_session_id,c.a['session_id']);self.assertEqual(c.registry.path.read_bytes(),before)
  c.host.draft.close()
