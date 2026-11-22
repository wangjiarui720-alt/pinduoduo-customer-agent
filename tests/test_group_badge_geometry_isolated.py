"""Platform group count remains readable in compact and wide sidebars."""
import unittest
from unittest.mock import patch
from tests import test_group_count_isolated as base

EXTRA = r"""
   # The count is still the number of stores in the active filter, not online status.
   from PyQt6.QtCore import QPoint
   current=ui.current_session_id; draft=ui.draft_text.toPlainText()
   for count in (0,1,12,100,1000):
    for width in (200,240,280):
     group=ui._platform_group_card('douyin','抖音飞鸽',count,False)
     group.setParent(ui);group.resize(width,52);group.show();self.app.processEvents()
     badge=group.findChild(QLabel,'receptionGroupCount')
     self.assertEqual(badge.text(),str(count))
     self.assertGreaterEqual(badge.width(),22)
     self.assertEqual(badge.height(),22)
     self.assertGreaterEqual(badge.contentsRect().width(),badge.fontMetrics().horizontalAdvance(str(count)))
     self.assertIn(str(count),badge.accessibleName())
     self.assertIn('不代表平台在线状态',badge.accessibleName())
     self.assertLessEqual(badge.mapTo(group,badge.rect().bottomRight()).x(),group.width())
     image=group.grab();ratio=image.devicePixelRatioF();image=image.toImage()
     origin=badge.mapTo(group,QPoint())
     self.assertNotEqual(image.pixelColor(int(origin.x()*ratio),int(origin.y()*ratio)),
                         image.pixelColor(int((origin.x()+3)*ratio),int((origin.y()+11)*ratio)))
     group.close();group.deleteLater()
   self.assertEqual(ui.current_session_id,current)
   self.assertEqual(ui.draft_text.toPlainText(),draft)
"""

class GroupBadgeGeometryIsolation(unittest.TestCase):
 def test_geometry_at_supported_scales(self):
  anchor='   ui.close();self.app.processEvents()'
  self.assertEqual(base._RUNNER.count(anchor),1)
  with patch.object(base,'_RUNNER',base._RUNNER.replace(anchor,EXTRA+anchor)):
   case=base.GroupBadgeIsolation('test_group_count_at_supported_scales')
   result=unittest.TestResult();case.run(result)
   self.assertTrue(result.wasSuccessful(),str(result.failures)+str(result.errors))

if __name__=='__main__': unittest.main()
