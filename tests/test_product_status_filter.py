"""Product status filters reflect the status shown on each product."""
import unittest
from tests import test_knowledge_product_filter as fixture

class ProductStatusFilterTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  fixture.KnowledgeProductFilterTests.setUpClass();cls.app=fixture.KnowledgeProductFilterTests.app
 def setUp(self):
  self.fx=fixture.KnowledgeProductFilterTests('runTest');self.fx.setUp();self.addCleanup(self.fx.tearDown)
  self.ui=self.fx.page
 def statuses(self):
  return [(self.ui.product_table.item(i,0).text(),self.ui.product_table.item(i,4).text()) for i in range(self.ui.product_table.rowCount())]
 def test_each_filter_agrees_with_row_badge(self):
  fx=self.fx; ui=self.ui
  vals=[(201,'learned',''),(202,'learning','legacy content'),(203,'failed',''),(204,'pending',''),(205,None,'legacy content'),(206,None,''),(207,'future-unknown',''),(208,['invalid'],'')]
  fx.products[1]=[]
  for i,state,content in vals:
   p=fixture.product(i,'测试商品',content);p.learn_status=state;fx.products[1].append(p)
  ui._refresh_product_table();self.app.processEvents()
  self.assertEqual(ui.product_table.rowCount(),8)
  expected={'all':[('201','已学习'),('202','学习中'),('203','学习失败'),('204','未学习'),('205','状态待核验'),('206','状态待核验'),('207','状态待核验'),('208','状态待核验')],
            'learned':[('201','已学习')], 'learning':[('202','学习中')],
            'failed':[('203','学习失败')], 'unlearned':[('204','未学习')],
            'unknown':[('205','状态待核验'),('206','状态待核验'),('207','状态待核验'),('208','状态待核验')]}
  for key,want in expected.items():
   idx=ui.product_content_filter.findData(key);self.assertGreaterEqual(idx,0)
   ui.product_content_filter.setCurrentIndex(idx);self.app.processEvents();self.assertEqual(self.statuses(),want,key)
  self.assertEqual(ui.current_shop_id,1)
  fx.service.list_products_by_shop.reset_mock()
  ui.product_content_filter.setCurrentIndex(ui.product_content_filter.findData('learned'))
  fx.service.list_products_by_shop.assert_not_called()
 def test_shop_change_and_search_keep_current_scope(self):
  fx=self.fx;ui=self.ui
  p=fixture.product(202,'相同商品','',shop_id=2);p.learn_status='learning';fx.products[2]=[p]
  ui.product_content_filter.setCurrentIndex(ui.product_content_filter.findData('learning'))
  ui.shop_combo.setCurrentIndex(1);self.app.processEvents()
  self.assertEqual(ui.current_shop_id,2);self.assertEqual(self.statuses(),[('202','学习中')])
  ui.product_name_search.setText('相同');self.assertEqual(ui._product_search_timer.interval(),300)
  ui._product_search_timer.stop();ui._finish_product_search();self.assertEqual(self.statuses(),[('202','学习中')])
  self.assertEqual(ui.product_content_filter.currentData(),'learning')

if __name__=='__main__':unittest.main()
