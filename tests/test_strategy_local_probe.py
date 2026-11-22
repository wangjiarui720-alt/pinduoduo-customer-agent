import unittest
from unittest.mock import patch
from tests import test_reception_strategy_editor as fixture
class Probe(unittest.TestCase):
 @classmethod
 def setUpClass(cls): fixture.ReceptionStrategyEditorTests.setUpClass()
 def setUp(self):
  self.fx=fixture.ReceptionStrategyEditorTests('runTest');self.fx.setUp();self.addCleanup(self.fx.doCleanups);self.ui=self.fx.ui;self.host=self.fx.host
 def test_verified_location_disappears_before_filter(self):
  session={'session_id':'temp-shop','platform':'douyin','shop_id':'official-one','identity_verified':True,'display_name':'示例'}
  self.ui.local_shop_id_edit.setText('1')
  with patch('core.reception_shop_directory.ReceptionShopDirectory') as d:
   d.return_value.resolve.return_value=session
   self.host.registry.list_sessions=lambda: []
   result=self.ui.locate_local_shop()
  self.assertFalse(result, 'locate must fail when shop no longer available')
  self.assertIn('未核验', self.ui.status.text())
  self.assertNotIn('已按本地编号定位', self.ui.status.text())
 def test_verified_location_rebound_before_filter(self):
  session={'session_id':'temp-shop','platform':'douyin','shop_id':'official-one','user_id':'u1','identity_verified':True,'display_name':'示例','created_at':1}
  new=dict(session,shop_id='official-two',user_id='u2')
  self.ui.local_shop_id_edit.setText('1')
  with patch('core.reception_shop_directory.ReceptionShopDirectory') as d:
   d.return_value.resolve.return_value=session
   self.host.registry.list_sessions=lambda:[new]
   result=self.ui.locate_local_shop()
  self.assertFalse(result,'locate must fail when binding changes')
  self.assertNotEqual(self.ui._list_shop_scope,('douyin','official-two'))
  self.assertNotIn('已按本地编号定位',self.ui.status.text())

 def test_resolve_reentry_preserves_newer_search_and_draft(self):
  session={'session_id':'temp-shop','platform':'douyin','shop_id':'official-one','user_id':'u1','identity_verified':True,'display_name':'示例','created_at':1}
  self.ui.local_shop_id_edit.setText('1');self.ui.reply_edit.setPlainText('未提交草稿')
  def changed(*args,**kwargs):
   self.ui.search.setText('新的查询');self.ui.status.setText('较新的操作');return session
  with patch('core.reception_shop_directory.ReceptionShopDirectory') as d:
   d.return_value.resolve.side_effect=changed;self.host.registry.list_sessions=lambda:[session]
   result=self.ui.locate_local_shop()
  self.assertFalse(result);self.assertEqual(self.ui.search.text(),'新的查询')
  self.assertEqual(self.ui.status.text(),'较新的操作');self.assertEqual(self.ui.reply_edit.toPlainText(),'未提交草稿')
 def test_registry_read_reentry_preserves_newer_search_and_draft(self):
  session={'session_id':'temp-shop','platform':'douyin','shop_id':'official-one','user_id':'u1','identity_verified':True,'display_name':'示例','created_at':1}
  self.ui.local_shop_id_edit.setText('1');self.ui.reply_edit.setPlainText('未提交草稿')
  def changed():
   self.ui.search.setText('新的查询');self.ui.status.setText('较新的操作');return [session]
  with patch('core.reception_shop_directory.ReceptionShopDirectory') as d:
   d.return_value.resolve.return_value=session;self.host.registry.list_sessions=changed
   result=self.ui.locate_local_shop()
  self.assertFalse(result);self.assertEqual(self.ui.search.text(),'新的查询')
  self.assertEqual(self.ui.status.text(),'较新的操作');self.assertEqual(self.ui.reply_edit.toPlainText(),'未提交草稿')
 def test_clear_search_reentry_preserves_newer_search(self):
  session={'session_id':'temp-shop','platform':'douyin','shop_id':'official-one','user_id':'u1','identity_verified':True,'display_name':'示例','created_at':1}
  self.ui.local_shop_id_edit.setText('1');self.ui.search.setText('旧查询');self.ui.reply_edit.setPlainText('未提交草稿')
  def changed(value):
   if not value:
    self.ui.search.setText('新的查询');self.ui.status.setText('较新的操作')
  self.ui.search.textChanged.connect(changed)
  try:
   with patch('core.reception_shop_directory.ReceptionShopDirectory') as d:
    d.return_value.resolve.return_value=session;self.host.registry.list_sessions=lambda:[session]
    result=self.ui.locate_local_shop()
  finally:self.ui.search.textChanged.disconnect(changed)
  self.assertFalse(result);self.assertEqual(self.ui.search.text(),'新的查询')
  self.assertEqual(self.ui.status.text(),'较新的操作');self.assertEqual(self.ui.reply_edit.toPlainText(),'未提交草稿')
 def test_resolve_failure_after_reentry_preserves_newer_notice(self):
  self.ui.local_shop_id_edit.setText('1');self.ui.reply_edit.setPlainText('未提交草稿')
  def changed(*args,**kwargs):
   self.ui.search.setText('新的查询');self.ui.status.setText('较新的操作');raise OSError('private')
  with patch('core.reception_shop_directory.ReceptionShopDirectory') as d:
   d.return_value.resolve.side_effect=changed
   result=self.ui.locate_local_shop()
  self.assertFalse(result);self.assertEqual(self.ui.search.text(),'新的查询')
  self.assertEqual(self.ui.status.text(),'较新的操作');self.assertEqual(self.ui.reply_edit.toPlainText(),'未提交草稿')


 def test_changed_number_during_resolve_does_not_locate(self):
  session={'session_id':'temp-shop','platform':'douyin','shop_id':'official-one','user_id':'u1','identity_verified':True,'display_name':'示例','created_at':1}
  self.ui.local_shop_id_edit.setText('1');self.ui.reply_edit.setPlainText('未提交草稿')
  def changed(*args,**kwargs):
   self.ui.local_shop_id_edit.setText('2');self.ui.status.setText('较新的操作');return session
  with patch('core.reception_shop_directory.ReceptionShopDirectory') as d:
   d.return_value.resolve.side_effect=changed;self.host.registry.list_sessions=lambda:[session]
   result=self.ui.locate_local_shop()
  self.assertFalse(result);self.assertEqual(self.ui.local_shop_id_edit.text(),'2')
  self.assertEqual(self.ui.status.text(),'较新的操作');self.assertEqual(self.ui.reply_edit.toPlainText(),'未提交草稿')
 def test_operator_and_profile_rebinds_are_rejected(self):
  session={'session_id':'temp-shop','platform':'douyin','shop_id':'official-one','user_id':'u1','identity_verified':True,'display_name':'示例','created_at':1,'profile_dir':'a'}
  self.ui.local_shop_id_edit.setText('1')
  for updates in ({'user_id':'u2'},{'profile_dir':'b'},{'created_at':2},{'identity_verified':False}):
   new=dict(session,**updates)
   with self.subTest(updates=updates),patch('core.reception_shop_directory.ReceptionShopDirectory') as d:
    d.return_value.resolve.return_value=session;self.host.registry.list_sessions=lambda:[new]
    result=self.ui.locate_local_shop()
    self.assertFalse(result);self.assertNotIn('已按本地编号定位',self.ui.status.text())
 def test_in_place_binding_mutation_does_not_change_expected_snapshot(self):
  session={'session_id':'temp-shop','platform':'douyin','shop_id':'official-one','user_id':'u1','identity_verified':True,'display_name':'示例','created_at':1}
  self.ui.local_shop_id_edit.setText('1')
  def changed():session['user_id']='u2';return [session]
  with patch('core.reception_shop_directory.ReceptionShopDirectory') as d:
   d.return_value.resolve.return_value=session;self.host.registry.list_sessions=changed
   result=self.ui.locate_local_shop()
  self.assertFalse(result);self.assertNotIn('已按本地编号定位',self.ui.status.text())
