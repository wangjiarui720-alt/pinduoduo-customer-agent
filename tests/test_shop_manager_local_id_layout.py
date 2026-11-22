"""Shop local ID stays readable and copy targets the correct shop."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from types import MethodType
from unittest.mock import Mock, patch
from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton
from tests import test_shop_manager_compact_rows as compact_fixture
from ui.reception_shop_manager import ReceptionShopManagerUI

class LocalIdLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compact_fixture.ShopManagerCompactRowsTests.setUpClass()
        cls.app = compact_fixture.ShopManagerCompactRowsTests.app

    def setUp(self):
        self.report = patch("core.embedded_sessions._report_shop_binding")
        self.report.start(); self.addCleanup(self.report.stop)
        self.fixture = compact_fixture.ShopManagerCompactRowsTests(methodName="runTest")
        self.fixture.setUp()

    def tearDown(self):
        self.fixture.tearDown()

    def test_long_local_id_is_explicitly_elided_and_copied_without_changing_shop(self):
        f = self.fixture
        for width in (1400, 1024, 850):
            with self.subTest(width=width):
                f.ui.resize(width, 700); self.app.processEvents()
                f.ui.refresh_sessions(); self.app.processEvents()
                self.assertFalse(f.ui._compact_mode)
                sid = f.b["session_id"]; row = f.row(sid)
                number = 9223372036854775807
                f.ui._local_ids[sid] = number
                f.ui._row_controls(row, sid); self.app.processEvents()
                box = f.ui.table.cellWidget(row, 1)
                label = next(x for x in box.findChildren(QLabel) if (x.accessibleName() or x.text()).startswith("本地ID："))
                copy = next(x for x in box.findChildren(QPushButton) if x.accessibleName() == "复制本地店铺ID")
                text_rect = label.rect().translated(label.mapTo(box, QPoint()))
                copy_rect = copy.rect().translated(copy.mapTo(box, QPoint()))
                self.assertTrue(box.rect().contains(text_rect)); self.assertTrue(box.rect().contains(copy_rect))
                self.assertLessEqual(copy.width(), 48)
                self.assertLessEqual(copy_rect.left() - text_rect.right() - 1, 12)
                self.assertGreaterEqual(copy_rect.left() - text_rect.right() - 1, 0)
                tooltip = QTextDocument()
                tooltip.setHtml(label.toolTip())
                expected = "本地ID：" + str(number)
                self.assertEqual(tooltip.toPlainText(), expected)
                self.assertEqual(label.accessibleName(), expected)
                if label.text() != expected: self.assertTrue(label.text().endswith("…"))
                f.ui._copy_local_id = MethodType(ReceptionShopManagerUI._copy_local_id, f.ui)
                f.ui.table.selectRow(row); self.app.processEvents(); selected = f.ui.table.currentRow()
                clipboard = Mock()
                with patch("core.reception_shop_directory.ReceptionShopDirectory") as directory, \
                     patch.object(QApplication, "clipboard", return_value=clipboard):
                    directory.return_value.resolve.return_value = {"session_id": sid}
                    QTest.mouseClick(copy, Qt.MouseButton.LeftButton); self.app.processEvents()
                    directory.return_value.resolve.assert_called_once_with(number)
                    clipboard.setText.assert_called_once_with(str(number))
                    clipboard.reset_mock(); directory.return_value.resolve.return_value = {"session_id": "other"}
                    QTest.mouseClick(copy, Qt.MouseButton.LeftButton); self.app.processEvents()
                    clipboard.setText.assert_not_called()
                self.assertEqual(f.ui.table.currentRow(), selected)
                f.host.fleet.set_enabled.assert_not_called(); f.host.fleet.set_ai_enabled.assert_not_called()

    def test_compact_mode_retains_original_controls(self):
        f = self.fixture
        f.ui.resize(480, 650); self.app.processEvents(); f.ui.refresh_sessions(); self.app.processEvents()
        self.assertTrue(f.ui._compact_mode)
        for sid in (f.a["session_id"], f.b["session_id"]):
            self.assertTrue(f.panel(sid).findChild(QPushButton, "compact-shop-settings").isVisible())
        f.host.fleet.set_enabled.assert_not_called()
