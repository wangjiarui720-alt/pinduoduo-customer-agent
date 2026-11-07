"""Shop row separators: real Qt rendering with isolated fake shops."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QPushButton

from tests import test_reception_shop_manager as fixture


class ShopManagerSeparatorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.ReceptionShopManagerTests.setUpClass()

    def setUp(self):
        self.fx = fixture.ReceptionShopManagerTests("runTest")
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui, self.app = self.fx.ui, self.fx.app

    def assert_row_separator(self, row):
        table = self.ui.table
        self.app.processEvents()
        viewport = table.viewport()
        pixmap = viewport.grab()
        image = pixmap.toImage()
        dpr = pixmap.devicePixelRatioF()
        bottom = table.rowViewportPosition(row) + table.rowHeight(row)
        y = round(bottom * dpr) - 1
        self.assertGreaterEqual(y, 0)
        self.assertLess(y, image.height())
        # Check the entire displayed row, including cell widgets, at intervals.
        for x in range(3, image.width() - 3, max(1, round(11 * dpr))):
            self.assertEqual(image.pixelColor(x, y).name(), "#ebeef2", (x, y))

    def test_wide_and_compact_separators_keep_actions_bound_to_shop(self):
        sid = self.fx.a["session_id"]
        for width in (1100, 400, 1100):
            self.ui.resize(width, 700)
            self.ui.show()
            self.app.processEvents()
            self.assertFalse(self.ui.table.showGrid())
            for row in range(self.ui.table.rowCount()):
                self.ui.table.scrollToItem(self.ui.table.item(row, 0))
                self.assert_row_separator(row)
            row = self.fx.row(sid)
            self.ui.table.scrollToItem(self.ui.table.item(row, 0))
            self.ui.table.selectRow(row)
            self.assert_row_separator(row)
            self.assertEqual(self.ui._selected_sid(), sid)
            if width < 850:
                widget = self.ui.table.cellWidget(row, 1)._compact_panel
                button = widget.findChild(QPushButton, "compact-shop-settings")
            else:
                widget = self.ui.table.cellWidget(row, 7)
                button = next(b for b in widget.findChildren(QPushButton) if b.text() == "设置")
            with patch.object(self.ui, "_select_and_act") as action:
                button.click()
                action.assert_called_once()
                self.assertEqual(action.call_args.args, (sid, "settings"))
                if width < 850:
                    self.assertTrue(callable(action.call_args.kwargs.get("guard")))
            self.assertEqual(self.fx.host.open_calls, [])
            self.assertEqual(self.fx.registry.path.read_bytes(), self.fx.before)

    def test_separator_survives_filter_and_selected_row_refresh(self):
        sid = self.fx.a["session_id"]
        self.ui.resize(1100, 700)
        self.ui.show()
        self.ui.table.selectRow(self.fx.row(sid))
        self.ui.search_edit.setText("Store A")
        self.app.processEvents()
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole), sid)
        self.assert_row_separator(0)
        self.ui.search_edit.clear()
        self.app.processEvents()
        self.assertEqual(self.ui._selected_sid(), sid)
        self.assert_row_separator(self.fx.row(sid))
        self.assertEqual(self.fx.registry.path.read_bytes(), self.fx.before)

    def test_separator_tracks_vertical_scroll(self):
        extra = [dict(self.fx.b, session_id=f"{index + 1:032x}", display_name=f"Extra {index}")
                 for index in range(18)]
        read_sessions = self.fx.registry.list_sessions
        with patch.object(self.fx.registry, "list_sessions", side_effect=lambda: read_sessions() + extra):
            self.ui.refresh_sessions()
            self.ui.resize(950, 400)
            self.ui.show()
            self.app.processEvents()
            scroll = self.ui.table.verticalScrollBar()
            scroll.setValue(170)
            self.assertGreater(scroll.value(), 0)
            self.app.processEvents()
            for row in range(self.ui.table.rowCount()):
                bottom = self.ui.table.rowViewportPosition(row) + self.ui.table.rowHeight(row)
                if 1 < bottom < self.ui.table.viewport().height():
                    self.assert_row_separator(row)
                    break
            else:
                self.fail("no visible row boundary after scrolling")
        self.assertEqual(self.fx.registry.path.read_bytes(), self.fx.before)


if __name__ == "__main__":
    unittest.main()
