"""Long platform group names remain identifiable in the sidebar."""
import unittest
from unittest.mock import patch
from tests import test_group_count_isolated as base

EXTRA = r"""
   # Use a temporary registry and a nonstandard platform name; no login or network.
   long_name='<b>特别长的自定义平台名称用于核对完整名称显示</b>'
   definitions=reg.platforms();definitions['pinduoduo']['name']=long_name
   with patch.object(reg,'platforms',return_value=definitions), patch.object(ui,'_session_flags',side_effect=flags):
    idx=next(i for i in range(ui.session_filter.count()) if ui.session_filter.tabData(i)=='duty')
    ui.session_filter.setCurrentIndex(idx)
    for width in (200,240,280):
     ui.shop_sidebar_list.setFixedWidth(width);ui.refresh_sessions();self.app.processEvents()
     group=next(ui.shop_list.item(i) for i in range(ui.shop_list.count()) if ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole)=='group:pinduoduo')
     row=ui.shop_list.itemWidget(group);title=row.findChild(QLabel,'receptionGroupName');badge=row.findChild(QLabel,'receptionGroupCount')
     self.assertTrue(title.text().endswith('…'), (width,title.text(),title.width()))
     self.assertEqual(title.full_text,long_name);self.assertEqual(title.accessibleName(),long_name)
     self.assertIn(long_name,group.data(Qt.ItemDataRole.AccessibleTextRole))
     self.assertIn('&lt;b&gt;',group.toolTip());self.assertNotIn('<b>',group.toolTip())
     self.assertIn('不代表平台在线状态',group.toolTip());self.assertEqual(badge.text(),'1')
     self.assertLessEqual(badge.mapTo(row,badge.rect().bottomRight()).x(),row.width())
     self.assertEqual(ui.current_session_id,a['session_id']);self.assertIs(ui.pages.currentWidget(),page)
     self.assertEqual(ui.draft_text.toPlainText(),'unsent draft')
    # The header remains clickable through its transparent child row.
    ui.shop_list.scrollToItem(group);self.app.processEvents()
    QTest.mouseClick(ui.shop_list.viewport(),Qt.MouseButton.LeftButton,pos=ui.shop_list.visualItemRect(group).center());self.app.processEvents()
    self.assertIn('pinduoduo',ui._collapsed_platforms);self.assertEqual(ui.current_session_id,a['session_id'])
    group=next(ui.shop_list.item(i) for i in range(ui.shop_list.count()) if ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole)=='group:pinduoduo')
    self.assertIn('已折叠',group.data(Qt.ItemDataRole.AccessibleTextRole));ui.shop_list.scrollToItem(group);self.app.processEvents()
    QTest.mouseClick(ui.shop_list.viewport(),Qt.MouseButton.LeftButton,pos=ui.shop_list.visualItemRect(group).center());self.app.processEvents()
    self.assertNotIn('pinduoduo',ui._collapsed_platforms);self.assertEqual(ui.current_session_id,a['session_id'])
    self.assertEqual(ui.draft_text.toPlainText(),'unsent draft')
"""

class LongPlatformGroupIsolation(unittest.TestCase):
 def test_narrow_names_at_supported_scales(self):
  anchor='   ui.close();self.app.processEvents()'
  self.assertEqual(base._RUNNER.count(anchor),1)
  with patch.object(base,'_RUNNER',base._RUNNER.replace(anchor,EXTRA+anchor)):
   case=base.GroupBadgeIsolation('test_group_count_at_supported_scales')
   result=unittest.TestResult();case.run(result)
   self.assertTrue(result.wasSuccessful(),str(result.failures)+str(result.errors))

if __name__ == '__main__': unittest.main()
