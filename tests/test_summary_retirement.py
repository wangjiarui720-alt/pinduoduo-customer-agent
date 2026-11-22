import unittest
from unittest.mock import patch
from tests.test_workspace_selection_revalidation import WorkspaceSelectionRevalidationTests
class SummaryRetirementTests(WorkspaceSelectionRevalidationTests):
 def test_reentrant_selection_retires_status_and_pending_detail(self):
  ui=self.ui
  self.assertIsNotNone(ui._workspace_context)
  ui.reception_status_detail.setText('旧店状态')
  ui.reception_status_detail.setToolTip('旧店状态')
  ui.reception_pending_detail.setText('旧店待回复详情')
  ui.reception_pending_detail.setToolTip('旧店待回复详情')
  def invalidate(*args):ui._shop_card_menu_epoch+=1
  with patch.object(ui,'_revalidate_unchanged_workspace',side_effect=invalidate):
   ui._selection_changed(self.item('group:douyin'),None)
  self.assertNotIn('旧店',ui.reception_status_detail.toolTip())
  self.assertNotIn('旧店',ui.reception_pending_detail.text())
  self.assertNotIn('旧店',ui.reception_pending_detail.toolTip())
  self.assertEqual(ui.draft_text.toPlainText(),'保留未发送草稿')
