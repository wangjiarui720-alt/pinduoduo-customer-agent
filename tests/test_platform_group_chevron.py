"""Font-independent group arrows and their existing expand/collapse behavior."""
import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from tests import test_native_reception as fixtures
from ui.native_reception import _PlatformGroupChevron


class PlatformGroupChevronTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        fixtures.NativeReceptionTests.setUp(self)
        self.ui.open_session(self.a["session_id"])
        self.ui.resize(850, 650)
        self.ui.show()
        self.app.processEvents()

    def tearDown(self):
        fixtures.NativeReceptionTests.tearDown(self)

    def group(self, platform):
        for index in range(self.ui.shop_list.count()):
            item = self.ui.shop_list.item(index)
            if item.data(Qt.ItemDataRole.UserRole) == "group:" + platform:
                return item
        self.fail("platform group was not rendered")

    def indicator(self, item):
        return self.ui.shop_list.itemWidget(item).findChild(_PlatformGroupChevron)

    @staticmethod
    def ink(image):
        return {(x, y) for x in range(image.width()) for y in range(image.height())
                if image.pixelColor(x, y).alpha() > 0
                and all(value < 210 for value in image.pixelColor(x, y).getRgb()[:3])}

    def test_indicator_is_drawn_and_changes_direction_without_font_glyphs(self):
        group = self.group("pinduoduo")
        expanded = self.indicator(group)
        self.assertEqual(expanded.accessibleName(), "已展开")
        expanded_ink = self.ink(expanded.grab().toImage())
        self.assertGreater(len(expanded_ink), 3)

        self.ui._toggle_platform_group("pinduoduo")
        self.app.processEvents()
        collapsed = self.indicator(self.group("pinduoduo"))
        self.assertEqual(collapsed.accessibleName(), "已折叠")
        collapsed_ink = self.ink(collapsed.grab().toImage())
        self.assertGreater(len(collapsed_ink), 3)
        self.assertNotEqual(expanded_ink, collapsed_ink)

    def test_group_mouse_click_preserves_current_shop_and_draft(self):
        sid = self.ui.current_session_id
        page = self.ui.pages.currentWidget()
        self.ui.draft_text.setPlainText("保留的店铺草稿")
        self.ui.shop_list.scrollToItem(self.group("pinduoduo"))
        item = self.group("pinduoduo")
        point = self.ui.shop_list.visualItemRect(item).center()
        QTest.mouseClick(self.ui.shop_list.viewport(), Qt.MouseButton.LeftButton, pos=point)
        self.app.processEvents()
        self.assertIn("pinduoduo", self.ui._collapsed_platforms)
        self.assertEqual(self.ui.current_session_id, sid)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.draft_text.toPlainText(), "保留的店铺草稿")
        self.ui._request_reception_item(self.group("pinduoduo"))
        self.assertNotIn("pinduoduo", self.ui._collapsed_platforms)

    def test_keyboard_group_activation_updates_accessible_state(self):
        sid = self.ui.current_session_id
        page = self.ui.pages.currentWidget()
        self.ui.draft_text.setPlainText("保留的店铺草稿")
        self.ui.shop_list.setFocus()
        QTest.keyClick(self.ui.shop_list, Qt.Key.Key_Home)
        item = self.ui.shop_list.currentItem()
        self.assertEqual(item.data(Qt.ItemDataRole.UserRole), "group:douyin")
        self.assertIn("抖音飞鸽", item.data(Qt.ItemDataRole.AccessibleTextRole))
        self.assertIn("已展开", item.data(Qt.ItemDataRole.AccessibleTextRole))
        QTest.keyClick(self.ui.shop_list, Qt.Key.Key_Return)
        self.app.processEvents()
        item = self.group("douyin")
        self.assertIn("已折叠", item.data(Qt.ItemDataRole.AccessibleTextRole))
        self.assertEqual(self.ui.current_session_id, sid)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.draft_text.toPlainText(), "保留的店铺草稿")
        self.ui.shop_list.setFocus()
        QTest.keyClick(self.ui.shop_list, Qt.Key.Key_Home)
        QTest.keyClick(self.ui.shop_list, Qt.Key.Key_Return)
        self.app.processEvents()
        self.assertIn("已展开", self.group("douyin").data(Qt.ItemDataRole.AccessibleTextRole))


if __name__ == "__main__":
    unittest.main()
