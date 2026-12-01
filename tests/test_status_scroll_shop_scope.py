from unittest.mock import patch
from PyQt6.QtTest import QTest

from tests.test_workspace_selection_revalidation import WorkspaceSelectionRevalidationTests


class StatusScrollShopScopeTests(WorkspaceSelectionRevalidationTests):
    def setUp(self):
        super().setUp()
        self.ui.reception_status_summary.show()
        self.app.processEvents()

    def test_identical_long_status_resets_real_scroll_position_for_new_shop(self):
        ui = self.ui
        first = self.fx.fx.a['session_id']
        second = self.fx.fx.b['session_id']
        long_status = '接收结果待核验。' * 30
        ui.open_session(second)
        with patch.object(ui, '_restore_auto_controls_for_shop',
                          side_effect=lambda: ui.auto_status_label.setText(long_status)):
            ui._restore_auto_controls()
            QTest.qWait(50)
            bar = ui.reception_status_scroll.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum())
            ui._reception_status_scroll_shop_id = first
            ui._sync_reception_status_summary()
            self.assertEqual(bar.value(), 0)
            self.assertEqual(ui.reception_status_detail.text(), long_status)

    def test_identical_status_resets_scroll_only_when_shop_changes(self):
        ui = self.ui
        first = self.fx.fx.a['session_id']
        second = self.fx.fx.b['session_id']
        ui._shop_switch_faulted = True
        ui._sync_reception_status_summary()
        bar = ui.reception_status_scroll.verticalScrollBar()
        with patch.object(bar, 'setValue', wraps=bar.setValue) as reset:
            ui._sync_reception_status_summary()
            reset.assert_not_called()
        ui.open_session(second)
        ui.draft_text.setPlainText('保留未发送草稿')
        ui._shop_switch_faulted = True
        ui.reception_status_detail.setText('店铺页面状态待核验，请检查平台待回复')
        ui._reception_status_scroll_shop_id = first
        with patch.object(bar, 'setValue', wraps=bar.setValue) as reset:
            ui._sync_reception_status_summary()
            reset.assert_any_call(0)
        self.assertEqual(ui.draft_text.toPlainText(), '保留未发送草稿')
