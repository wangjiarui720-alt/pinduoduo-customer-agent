import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest.mock import Mock

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest
from ui.reception_multi_select import ReceptionMultiSelect, COMMON_COURIERS


class ReceptionMultiSelectTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def widget(self, *args, **kwargs):
        widget = ReceptionMultiSelect(*args, **kwargs)
        self.addCleanup(widget.deleteLater)
        return widget

    def test_candidates_do_not_select_or_emit_business_changes(self):
        widget = self.widget(options=COMMON_COURIERS, label="物流")
        self.assertEqual(widget.selected_values(), [])
        changed = Mock()
        widget.selection_changed.connect(changed)
        widget.search.setText("顺")
        self.assertEqual(widget.selected_values(), [])
        changed.assert_not_called()

    def test_filter_keeps_hidden_selections_and_unchecking_only_removes_target(self):
        widget = self.widget(["顺丰", "自定义物流"], options=COMMON_COURIERS)
        widget.search.setText("顺丰")
        self.assertEqual(widget.selected_values(), ["顺丰", "自定义物流"])
        self.assertTrue(next(widget.options_list.item(i) for i in range(widget.options_list.count())
                             if widget.options_list.item(i).text() == "自定义物流").isHidden())
        widget.options_list.item(0).setCheckState(Qt.CheckState.Unchecked)
        self.assertEqual(widget.selected_values(), ["自定义物流"])
        widget.search.clear()
        self.assertEqual(widget.selected_values(), ["自定义物流"])

    def test_custom_add_deduplicates_and_can_add_multiple_carriers(self):
        widget = self.widget(options=COMMON_COURIERS, split_commas=True)
        widget.search.setText("顺丰、测试物流,顺丰")
        self.assertTrue(widget.add_search())
        self.assertEqual(widget.selected_values(), ["顺丰", "测试物流"])
        self.assertEqual(widget.search.text(), "")

    def test_address_commas_are_not_split_and_newline_drafts_roundtrip(self):
        widget = self.widget(label="发货地")
        address = "广东省，东莞市，示例仓库"
        widget.search.setText(address)
        widget.add_search()
        self.assertEqual(widget.selected_values(), [address])
        widget.setPlainText(address + "\n浙江仓库")
        self.assertEqual(widget.toPlainText(), address + "\n浙江仓库")

    def test_limits_are_atomic_and_failed_add_keeps_input_and_selection(self):
        values = [f"物流{i}" for i in range(20)]
        widget = self.widget(values, options=["多出的物流"])
        widget.search.setText("新增物流")
        self.assertFalse(widget.add_search())
        self.assertEqual(widget.search.text(), "新增物流")
        self.assertEqual(widget.selected_values(), values)
        widget.options_list.item(0).setCheckState(Qt.CheckState.Checked)
        self.assertEqual(widget.options_list.item(0).checkState(), Qt.CheckState.Unchecked)
        self.assertEqual(widget.selected_values(), values)
        with self.assertRaises(ValueError):
            widget.set_values(["x" * 121])
        self.assertEqual(widget.selected_values(), values)

    def test_disabled_or_hidden_controls_close_popup_and_cannot_reopen(self):
        widget = self.widget(options=COMMON_COURIERS)
        widget.resize(250, 45)
        widget.show()
        self.app.processEvents()
        widget.open_popup()
        self.assertTrue(widget.popup.isVisible())
        widget.setEnabled(False)
        self.assertFalse(widget.popup.isVisible())
        widget.open_popup()
        self.assertFalse(widget.popup.isVisible())
        widget.setEnabled(True)
        widget.open_popup()
        widget.hide()
        self.assertFalse(widget.popup.isVisible())

    def test_escape_closes_only_selector_without_clearing_selection(self):
        widget = self.widget(["顺丰"], options=COMMON_COURIERS)
        widget.show()
        self.app.processEvents()
        widget.open_popup()
        QTest.keyClick(widget.search, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertFalse(widget.popup.isVisible())
        self.assertTrue(widget.isVisible())
        self.assertEqual(widget.selected_values(), ["顺丰"])
        widget.hide()
        widget.open_popup()
        self.assertFalse(widget.popup.isVisible())
