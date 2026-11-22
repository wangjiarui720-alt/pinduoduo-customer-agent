"""Workbench heading remains readable through font and style changes."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from PyQt6.QtCore import Qt, QPoint
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication, QPushButton, QWidget
from ui.native_reception import _WorkspaceHeader, _WorkspaceTitleLabel, _WorkspaceZoomComboBox

class WorkspaceTitleFontTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])
 def test_font_and_style_change_refit_without_changing_identity(self):
  label=_WorkspaceTitleLabel(); label.setFixedWidth(150); label.setFont(QFont('Microsoft YaHei',9))
  full='店铺备注：<b>测试非常长的服装商店名字</b>'; label.set_heading(full); label.show(); self.app.processEvents()
  try:
   tooltip=label.toolTip(); self.assertIn('&lt;b&gt;',tooltip)
   def check():
    self.app.processEvents(); expected=label.fontMetrics().elidedText(full,Qt.TextElideMode.ElideRight,label.width())
    self.assertEqual(label.text(),expected); self.assertEqual(label.accessibleName(),full); self.assertEqual(label.toolTip(),tooltip)
   for width in (90,150,230):
    label.setFixedWidth(width); label.setFont(QFont('Microsoft YaHei',9)); check()
    before=label.text(); label.setFont(QFont('Microsoft YaHei',18)); check()
    self.assertNotEqual(label.text(),before)
    label.setFont(QFont('Microsoft YaHei',9)); check(); self.assertEqual(label.text(),before)
    label.setStyleSheet('font-size: 26px;'); check(); self.assertNotEqual(label.text(),before)
    label.setStyleSheet(''); check(); self.assertEqual(label.text(),before)
  finally: label.close(); label.deleteLater(); self.app.processEvents()

 def test_jve_and_zoom_remain_inside_narrow_header_at_larger_font(self):
  owner=QWidget(); header=_WorkspaceHeader(); title=_WorkspaceTitleLabel(header)
  zoom=_WorkspaceZoomComboBox(owner); zoom.addItem('适应宽度 (125%)')
  assistant=QPushButton('JVE 辅助'); header.set_contents(title,zoom,assistant)
  header.setFont(QFont('Microsoft YaHei',18)); header.resize(180,160); header.show()
  self.app.processEvents()
  try:
   for width in (180,260,500,180):
    for point_size in (9,18,24):
     header.resize(width,160); header.setFont(QFont('Microsoft YaHei',point_size)); self.app.processEvents()
     self.assertEqual(header.width(),width)
     rects=[]
     for control in (zoom, assistant):
      rect=control.rect().translated(control.mapTo(header,QPoint())); rects.append(rect)
      self.assertTrue(header.rect().contains(rect),(width,point_size,rect,header.rect()))
      self.assertGreaterEqual(control.height(),control.fontMetrics().height())
     self.assertFalse(rects[0].intersects(rects[1]),(width,point_size,rects))
     self.assertGreaterEqual(assistant.width(),assistant.fontMetrics().horizontalAdvance(assistant.text()))
  finally:
   header.close(); header.deleteLater(); owner.deleteLater(); self.app.processEvents()

if __name__=='__main__': unittest.main()
