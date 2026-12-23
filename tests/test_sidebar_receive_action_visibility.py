"""Visible next steps for receive warnings, using fake stores and Qt layout."""
import os
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QPushButton

from tests import test_reception_receive_status_ui as fake_reception
from ui.native_reception import _ShopElidedLabel


class SidebarReceiveActionVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fake_reception.Integration.setUpClass()

    def setUp(self):
        self.harness = fake_reception.Integration(
            "test_signal_refreshes_current_card_and_real_table_with_other_shop_unchanged")
        self.harness.setUp()
        self.harness.source.rows[self.harness.sid] = True
        self.harness.ui.resize(1200, 760)
        self.harness.ui.show()

    def tearDown(self):
        self.harness.tearDown()

    def card(self):
        ui = self.harness.ui
        ui.refresh_sessions()
        self.harness.app.processEvents()
        for i in range(ui.shop_list.count()):
            item = ui.shop_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == self.harness.sid:
                return ui.shop_list.itemWidget(item)
        self.fail("fake shop card missing")

    def warning_label(self, card):
        return next(label for label in card.findChildren(_ShopElidedLabel)
                    if "接收结果待核验" in label.full_text)

    def assert_full_evidence_preserved(self, label):
        self.assertIn("接收结果待核验", label.full_text)
        self.assertIn("请检查平台待回复", label.full_text)
        self.assertIn("接收结果待核验", label.toolTip())
        self.assertIn("请检查平台待回复", label.toolTip())
        self.assertIn("接收结果待核验", label.accessibleName())
        self.harness.assert_preserved()

    def test_pending_action_visible_on_normal_receive_warning(self):
        card = self.card()
        label = self.warning_label(card)
        self.assertIn("请检查平台待回复", label.text())
        self.assertEqual(card.findChild(QPushButton, "receptionCardState").text(), "接收待核验")
        self.assert_full_evidence_preserved(label)

    def test_pending_action_does_not_mask_unknown_send_or_stop_badge(self):
        self.harness.rows[self.harness.sid].update(
            phase="STOP_UNVERIFIED", stop_unverified=True, reason="DELIVERY_UNVERIFIED")
        card = self.card()
        label = self.warning_label(card)
        self.assertIn("请检查平台待回复", label.text())
        self.assertEqual(card.findChild(QPushButton, "receptionCardState").text(), "结果待核验")
        self.assertIn("发送结果待核验，停止状态也待核验", label.toolTip())
        self.assert_full_evidence_preserved(label)

    def test_pdd_login_remains_visible_with_unverified_delivery_and_no_receive_warning(self):
        h = self.harness
        h.ui.page_states[h.sid] = ("ready", "")
        h.ui.browsers[h.sid].current_route_kind = "login"
        h.rows[h.sid].update(phase="STOP_UNVERIFIED", stop_unverified=True, reason="DELIVERY_UNVERIFIED")
        h.source.rows[h.sid] = False
        flags = {"duty": False, "verified": True, "pending": False,
                 "observing": False, "login_required": False}
        with patch.object(h.ui, "_session_flags", return_value=flags):
            h.ui.session_filter.setCurrentIndex(1)
            card = self.card()
        label = next(label for label in card.findChildren(_ShopElidedLabel)
                     if "接待页待登录" in label.full_text)
        self.assertIn("接待页待登录", label.text())
        self.assertIn("发送结果待核验，停止状态也待核验", label.toolTip())
        self.assertEqual(card.findChild(QPushButton, "receptionCardState").text(), "结果待核验")

    def test_pdd_chat_login_requirement_remains_visible(self):
        h = self.harness
        h.ui.page_states[h.sid] = ("ready", "")
        h.ui.browsers[h.sid].current_route_kind = "login"
        flags = {"duty": False, "verified": True, "pending": False,
                 "observing": False, "login_required": False}
        with patch.object(h.ui, "_session_flags", return_value=flags):
            h.ui.session_filter.setCurrentIndex(1)
            card = self.card()
            label = self.warning_label(card)
            self.assertIn("接待页待登录", label.text())
            self.assertIn("接待页待登录", label.toolTip())
            self.assert_full_evidence_preserved(label)


if __name__ == "__main__":
    unittest.main()
