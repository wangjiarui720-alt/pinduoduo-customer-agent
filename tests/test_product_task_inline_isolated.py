"""Product task control stays reachable across responsive layouts."""
import unittest
from unittest.mock import patch
from tests import test_knowledge_hidden_search_full_isolated as base

EXTRA = r'''
ui._show_message=Mock();ui.show();ui.activateWindow();QTest.qWait(50);app.processEvents()
def example_product(i):return Row(id=i,shop_id=ui.current_shop_id,goods_id=i,goods_name='new',extracted_content='',price='',price_min=None,price_max=None,sold_quantity=None,specifications=None,created_at=None,updated_at=None,last_extracted_at=None,thumb_url=None)
service.list_products_by_shop.side_effect=None
service.list_products_by_shop.return_value=[example_product(999)]
ui._switch_to_product_tab();ui._refresh_product_table();ui.activateWindow();QTest.qWait(50);app.processEvents()
ui.product_name_search.setText('99')
assert ui._product_search_timer.interval()==300 and ui._product_search_timer.isSingleShot()
QTest.qWait(340);app.processEvents()
shop=ui.current_shop_id
receiver_count=ui.task_progress_btn.receivers(ui.task_progress_btn.clicked)
assert receiver_count>0
ui.task_progress_btn.setFocus();app.processEvents()
assert ui.task_progress_btn.hasFocus(),(ui.task_progress_btn.isEnabled(),ui.task_progress_btn.isVisible(),ui.isActiveWindow())
ui._cs_drafts.append({'synthetic':'keep'})
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QPushButton
catalog=ui.product_tab.findChild(QPushButton,'productCatalogButton')
for width,inline in ((300,False),(850,False),(1099,False),(1100,True),(1300,True),(300,False)):
 ui.resize(width,700);app.processEvents();QTest.qWait(35)
 btn=ui.task_progress_btn
 assert btn.isVisible() and ui.product_tab.isAncestorOf(btn),(width,btn.isVisible())
 p=btn.mapTo(ui,QPoint(0,0));assert ui.rect().contains(p) and ui.rect().contains(p+btn.rect().bottomRight()),(width,p,btn.size(),ui.size())
 c=catalog.mapTo(ui,QPoint(0,0));assert catalog.isVisible() and ui.rect().contains(c+catalog.rect().bottomRight()),(width,c)
 if not inline:assert p.x()+btn.width()<=c.x(),(width,p,c)
 b=btn.mapTo(ui,QPoint(0,0)).y();s=ui.product_id_search.mapTo(ui,QPoint(0,0)).y()
 assert (abs(b-s)<=2 if inline else b>s),(width,b,s)
 if width>=850:
  from PyQt6.QtCore import QRect
  controls=(ui.product_id_search,ui.product_name_search,ui.product_content_filter,ui.product_hint_label,btn)
  rectangles=[QRect(c.mapTo(ui,QPoint(0,0)),c.size()) for c in controls]
  for r in rectangles:assert ui.rect().contains(r),(width,r,ui.rect())
  if inline:
   for r in rectangles[:-1]:assert not r.intersects(rectangles[-1]),(width,r,rectangles[-1])
 assert btn.hasFocus() and btn.receivers(btn.clicked)==receiver_count
 assert ui.current_shop_id==shop and ui.product_name_search.text()=='99'
 assert ui._cs_drafts[-1]=={'synthetic':'keep'}
 assert ui._product_toolbar.indexOf(ui.batch_learn_btn)<0
assert ui._product_search_timer.interval()==300 and ui._product_search_timer.isSingleShot()
ui._cs_drafts.pop()
'''

class ProductTaskInlineIsolation(unittest.TestCase):
 def test_responsive_task_control_at_supported_scales(self):
  anchor='ui._show_message=Mock();ui.show();app.processEvents();ui._switch_to_cs_tab()'
  self.assertEqual(base._RUNNER.count(anchor),1)
  runner=base._RUNNER.split(anchor)[0]+EXTRA+'\nui.close();app.processEvents();print("CASE_TAGS_UI_PASS")'
  with patch.object(base,'_RUNNER',runner):
   case=base.KnowledgeHiddenSearchIsolation('test_hidden_search_is_deferred_and_reapplied')
   result=unittest.TestResult();case.run(result)
   self.assertTrue(result.wasSuccessful(),str(result.failures)+str(result.errors))

if __name__=='__main__':unittest.main()


