import os, unittest
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PyQt6.QtWidgets import QToolButton
from PyQt6.QtTest import QSignalSpy
from tests import test_native_reception as fixture
class SessionTabsRefreshTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  fixture.NativeReceptionTests.setUpClass();cls.app=fixture.NativeReceptionTests.app
 def setUp(self):
  self.fx=fixture.NativeReceptionTests('runTest');self.fx.setUp();self.addCleanup(self.fx.tearDown)
  self.ui=self.fx.ui;self.ui.resize(1100,700);self.ui.show();self.app.processEvents()
  self.ui._auto_filter_done=True;self.tab=self.ui.session_filter;self.tab.setFixedWidth(120);self.tab.setCurrentIndex(0);self.app.processEvents()
 def test_refresh_keeps_scroll_selection_and_shop(self):
  ui=self.ui;tab=self.tab;right=tab.findChild(QToolButton,'ScrollRightButton');self.assertIsNotNone(right);self.assertTrue(right.isVisible())
  for _ in range(5): right.click();self.app.processEvents()
  before=[tab.tabRect(i) for i in range(3)];self.assertLess(before[0].x(),0)
  shop=ui.current_session_id;texts=[tab.tabText(i) for i in range(3)];spy=QSignalSpy(tab.currentChanged)
  ui.refresh_sessions();self.app.processEvents()
  self.assertEqual([tab.tabRect(i) for i in range(3)],before)
  self.assertEqual(tab.currentIndex(),0);self.assertEqual(ui.current_session_id,shop);self.assertEqual(len(spy),0)
  self.assertEqual([tab.tabText(i) for i in range(3)],texts)
  for i in range(3):self.assertEqual(tab.accessibleTabName(i),tab.tabText(i))
 def test_changed_count_updates_without_selecting_a_filter(self):
  ui=self.ui;tab=self.tab;selected=tab.currentIndex();spy=QSignalSpy(tab.currentChanged)
  self.fx.registry.create('douyin','新店')
  ui.refresh_sessions();self.app.processEvents()
  self.assertEqual(tab.currentIndex(),selected);self.assertEqual(len(spy),0)
  for i in range(3):
   text=tab.tabText(i);self.assertEqual(tab.accessibleTabName(i),text)
   self.assertEqual(int(text.rsplit(' ',1)[1]),tab._counts[i])
  self.assertIn('3',tab.tabText(2))
