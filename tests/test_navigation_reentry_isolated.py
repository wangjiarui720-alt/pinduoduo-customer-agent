"""Shell navigation cannot apply stale settings after a newer route."""
import unittest
from unittest.mock import patch
from tests import test_main_navigation_isolated as base

_EXTRA = r'''
from PyQt6.QtWidgets import QLineEdit
from unittest.mock import Mock

def reentry_probe(self):
 window=self.window
 reception=window.native_reception_view
 settings=window.reception_shop_settings_view
 strategy=window.reception_strategy_editor_view
 model=window.settingInterface
 manual=window.manual_view
 model.llm_config_card=type('Card',(),{'model_name_edit':object()})()
 model._section_pages=(('更多功能', None, '', (model.llm_config_card,)),)
 model._focus_settings_field=Mock()
 draft=QLineEdit(settings);draft.setText('未保存的内容')
 focus_target=QLineEdit(manual);focus_target.show()

 def action_for(key):
  return strategy.show_shop_rules if key=='shop_strategy' else model._focus_settings_field if key=='model_settings' else settings.select_current_shop
 def destination_for(key):return strategy if key=='shop_strategy' else model if key=='model_settings' else settings
 def open_route(key):
  if key=='shop_settings':reception.settings_session_id='fake-shop'
  if key=='shop_strategy':reception.strategy_session_id='fake-shop'
  return window.open_tool(key)
 for key in ('ai_settings','shop_settings','shop_strategy','model_settings'):
  target=destination_for(key); action=action_for(key)
  window.switchTo(reception); action.reset_mock()
  def redirect(index):
   if window.stackedWidget.currentWidget() is target:
    window.switchTo(manual)
    focus_target.setFocus();self.app.processEvents()
  window.stackedWidget.currentChanged.connect(redirect)
  try: open_route(key)
  finally: window.stackedWidget.currentChanged.disconnect(redirect)
  self.assertIs(window.stackedWidget.currentWidget(),manual)
  self.assertTrue(focus_target.hasFocus(),'newer page focus lost')
  self.assertEqual(action.call_count,0,'stale '+key)
  self.assertEqual(draft.text(),'未保存的内容')
  # Normal route and repeated navigation to the already-current page still work.
  action.reset_mock(); open_route(key); self.assertIs(window.stackedWidget.currentWidget(),target)
  self.assertEqual(action.call_count,1,'normal '+key)
  open_route(key); self.assertEqual(action.call_count,2,'same page '+key)
  self.assertEqual(draft.text(),'未保存的内容')
 # Closing suppresses deferred state changes even if the shell target is visible.
 for key in ('ai_settings','shop_settings','shop_strategy','model_settings'):
  target=destination_for(key); action=action_for(key)
  window.switchTo(reception); action.reset_mock(); window._closing=True
  try: open_route(key)
  finally: window._closing=False
  self.assertEqual(action.call_count,0,'closing '+key)
  self.assertEqual(draft.text(),'未保存的内容')

m.MainNavigationTests.test_more_menu_excludes_obsolete_login_and_shop_pages=reentry_probe
'''

class ReentrantRouteIsolation(unittest.TestCase):
 def test_reentrant_navigation_two_scales(self):
  # runner 的 suite 构建已改为多行列表；注入锚点取 suite 首行（顶层缩进，
  # probe 代码插在 suite 构建前，与原单行 needle 的注入位置等价）。
  needle="suite=unittest.TestSuite(["
  self.assertEqual(base._EXTRA.count(needle),1)
  with patch.object(base,'_EXTRA',base._EXTRA.replace(needle,_EXTRA+'\n'+needle)):
   case=base.MainNavigationIsolatedTests('test_more_menu_routes_at_standard_and_high_dpi')
   result=unittest.TestResult();case.run(result)
   self.assertTrue(result.wasSuccessful(),str(result.failures)+str(result.errors))

if __name__=='__main__':unittest.main()

