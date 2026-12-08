"""The per-shop reception switch keeps its AI marker legible at each scale."""
import unittest
from unittest.mock import patch
from tests import test_group_count_isolated as base

EXTRA = r"""
   from ui.native_reception import _ShopCard
   current=ui.current_session_id;draft=ui.draft_text.toPlainText()
   for checked in (False,True):
    for width in (200,240,280):
     card=_ShopCard(ui._shop_icon('douyin'),'测试店铺名称',True,'客服在线',False,
                    ai_enabled=not checked,auto_reply_enabled=checked,reception_state='接待已暂停')
     card.setParent(ui);card.resize(width,80);card.show();self.app.processEvents()
     toggle=card.toggle
     self.assertFalse(toggle.isEnabled())
     self.assertEqual(toggle.isChecked(),checked)
     self.assertEqual(toggle.accessibleName(),'本店自动接待已开启' if checked else '本店自动接待已关闭')
     self.assertIn('本店自动接待开关',toggle.toolTip())
     self.assertFalse(any(label.text()=='AI' for label in card.findChildren(QLabel)))
     pix=toggle.grab();ratio=pix.devicePixelRatioF();image=pix.toImage()
     start,end=(3,16) if checked else (22,35)
     light=0
     for x in range(int(start*ratio),int(end*ratio)):
      for y in range(int(4*ratio),int(16*ratio)):
       color=image.pixelColor(x,y)
       if color.red()>245 and color.green()>245 and color.blue()>245:light+=1
     self.assertGreater(light,1,(checked,width,ratio))
     card.close();card.deleteLater()
   for unknown in (None, 'true', 1):
    card=_ShopCard(ui._shop_icon('douyin'),'测试店铺',True,'客服在线',False,ai_enabled=True,auto_reply_enabled=unknown)
    card.setParent(ui);card.resize(240,80);card.show();self.app.processEvents()
    self.assertFalse(card.toggle.isChecked())
    self.assertTrue(card.toggle.property('aiPreferenceUnknown'))
    self.assertEqual(card.toggle.accessibleName(),'本店自动接待待核验')
    self.assertIn('待核验',card.toggle.toolTip())
    card.close();card.deleteLater()
   actions=[]
   card=_ShopCard(ui._shop_icon('douyin'),'测试店铺',True,'客服在线',False,auto_reply_enabled=False,
                  on_auto_reply_toggled=actions.append)
   self.assertTrue(card.toggle.isEnabled())
   card.toggle.click()
   self.assertEqual(actions,[True])
   card.close();card.deleteLater()
   self.assertEqual(ui.current_session_id,current)
   self.assertEqual(ui.draft_text.toPlainText(),draft)
"""

class SidebarAiSwitchIsolation(unittest.TestCase):
 def test_marker_and_status_at_supported_scales(self):
  anchor='   ui.close();self.app.processEvents()'
  self.assertEqual(base._RUNNER.count(anchor),1)
  with patch.object(base,'_RUNNER',base._RUNNER.replace(anchor,EXTRA+anchor)):
   case=base.GroupBadgeIsolation('test_group_count_at_supported_scales')
   result=unittest.TestResult();case.run(result)
   self.assertTrue(result.wasSuccessful(),str(result.failures)+str(result.errors))

if __name__=='__main__': unittest.main()
