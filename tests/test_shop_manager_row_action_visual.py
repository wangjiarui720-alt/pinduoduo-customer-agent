"""Offline store-row action visual and identity checks."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class ShopManagerRowActionVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.tmp.name) / 'sessions.json')
        self.a = self.registry.create('douyin', '同名模拟店')
        self.b = self.registry.create('douyin', '同名模拟店')
        self.host = FakeNativeHost(self.registry)
        self.host.tool_requested = Mock()
        self.host.delete_session = Mock()
        self.before = self.registry.path.read_bytes()
        self.ui = ReceptionShopManagerUI(self.host)
        self.ui.show()
        self.ui.activateWindow()
        QTest.qWait(150)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.tmp.cleanup()

    def row(self, sid):
        return next(index for index in range(self.ui.table.rowCount())
                    if self.ui.table.item(index, 0).data(Qt.ItemDataRole.UserRole) == sid)

    def test_focus_visibility_and_same_name_targets_at_both_widths(self):
        for width in (480, 1350):
            with self.subTest(width=width):
                self.ui.resize(width, 650)
                self.ui.table.selectRow(self.row(self.a['session_id']))
                row = self.row(self.b['session_id'])
                self.ui.table.scrollToItem(self.ui.table.item(row, 1 if width < 850 else 7))
                self.app.processEvents()
                cell = (self.ui.table.cellWidget(row, 1)._compact_panel if width < 850
                        else self.ui.table.cellWidget(row, 7))
                actions = {button.text(): button for button in cell.findChildren(QPushButton)
                           if button.text() in ('设置', '删除')}
                self.assertEqual(set(actions), {'设置', '删除'})
                for title, button in actions.items():
                    if width >= 850:
                        self.assertEqual((button.width(), button.height()), (52, 28))
                    self.assertTrue(button.isVisible())
                    self.assertIn('同名模拟店', button.accessibleName())
                    self.assertIn(str(self.ui._local_ids[self.b['session_id']]), button.accessibleName())
                    button.clearFocus()
                    self.app.processEvents()
                    normal = button.grab().toImage()
                    button.setFocus(Qt.FocusReason.TabFocusReason)
                    self.app.processEvents()
                    self.assertTrue(button.hasFocus())
                    self.assertNotEqual(normal, button.grab().toImage(), title)
                actions['设置'].setFocus()
                QTest.keyClick(actions['设置'], Qt.Key.Key_Space)
                self.assertEqual(self.host.settings_session_id, self.b['session_id'])
                self.host.tool_requested.emit.assert_called_with('shop_settings')
                self.ui.table.selectRow(self.row(self.a['session_id']))
                with patch('ui.reception_shop_manager.QMessageBox.question',
                           return_value=QMessageBox.StandardButton.Cancel) as question, \
                     patch.object(self.ui, '_delete_sessions', wraps=self.ui._delete_sessions) as target:
                    actions['删除'].setFocus()
                    QTest.keyClick(actions['删除'], Qt.Key.Key_Space)
                    question.assert_called_once()
                    self.assertEqual(target.call_count, 1)
                    self.assertEqual(target.call_args.args, ([self.b['session_id']],))
                    if width < 850:
                        self.assertTrue(callable(target.call_args.kwargs['guard']))
                    else:
                        self.assertEqual(target.call_args.kwargs, {})
                self.host.delete_session.assert_not_called()
                actions['删除'].setEnabled(False)
                actions['删除'].click()
                self.host.delete_session.assert_not_called()
                actions['删除'].setEnabled(True)
                self.assertEqual(self.registry.path.read_bytes(), self.before)


if __name__ == '__main__':
    unittest.main()
