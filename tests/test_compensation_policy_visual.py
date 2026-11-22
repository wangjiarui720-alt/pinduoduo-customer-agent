"""Isolated compact layout and signal contracts for compensation settings."""
import copy
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QApplication, QWidget
from core.merchant_policy import DEFAULT_COMPENSATION_POLICY
from ui.compensation_policy_ui import CompensationPolicyUI


class CompensationPolicyVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.load_patch = patch("ui.compensation_policy_ui.load_compensation_policy", side_effect=lambda _: copy.deepcopy(DEFAULT_COMPENSATION_POLICY))
        self.save_patch = patch("ui.compensation_policy_ui.save_compensation_policy")
        self.load = self.load_patch.start(); self.save = self.save_patch.start()
        self.addCleanup(self.load_patch.stop); self.addCleanup(self.save_patch.stop)
        self.host = QWidget(); self.host.setFixedSize(480, 400)
        self.page = CompensationPolicyUI(self.host); self.page.setGeometry(0, 0, 480, 400)
        self.host.show(); self.app.processEvents()

    def tearDown(self):
        self.host.close(); self.host.deleteLater(); self.app.processEvents()

    def test_compact_scroll_preserves_draft_and_action_visibility(self):
        self.page.shop.setText("demo-shop")
        self.page.level.setCurrentIndex(2)
        self.page.limit.setValue(321)
        self.app.processEvents()
        self.assertGreater(self.page.settings_scroll.verticalScrollBar().maximum(), 0)
        self.assertGreaterEqual(self.page.level.height(), self.page.level.sizeHint().height())
        self.page.settings_scroll.ensureWidgetVisible(self.page.approval)
        self.app.processEvents()
        for button in (self.page.load_button, self.page.save_button):
            position = button.mapTo(self.host, QPoint())
            self.assertTrue(button.isVisible())
            self.assertLessEqual(position.y() + button.height(), self.host.height())
        self.assertEqual((self.page.shop.text(), self.page.level.currentText(), self.page.limit.value()), ("demo-shop", "中", 321))
        self.assertTrue(self.page.approval.isChecked())
        self.assertFalse(self.page.approval.isEnabled())
        self.host.setFixedSize(320, 250); self.page.setGeometry(0, 0, 320, 250)
        self.app.processEvents()
        self.assertEqual((self.page.shop.text(), self.page.level.currentText(), self.page.limit.value()), ("demo-shop", "中", 321))
        for button in (self.page.load_button, self.page.save_button):
            position = button.mapTo(self.host, QPoint())
            self.assertGreaterEqual(position.x(), 0)
            self.assertLessEqual(position.x() + button.width(), self.host.width())
            self.assertLessEqual(position.y() + button.height(), self.host.height())
        self.load.assert_not_called(); self.save.assert_not_called()

    def test_existing_load_and_save_signals_keep_approval(self):
        self.page.shop.setText("demo-shop")
        self.page.level.setCurrentIndex(1)
        self.page.load_button.click()
        self.assertEqual(self.page.limit.value(), 500)
        self.page.limit.setValue(450)
        with patch("ui.compensation_policy_ui.InfoBar.success"):
            self.page.save_button.click()
        saved = self.save.call_args.kwargs
        self.assertEqual(saved["shop_id"], "demo-shop")
        self.assertEqual(saved["policy"]["max_by_customer_value"]["低"], 450)
        self.assertTrue(saved["policy"]["require_human_approval"])


if __name__ == "__main__":
    unittest.main()
