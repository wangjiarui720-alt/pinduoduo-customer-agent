"""Long target identities remain available without changing selection."""
import os
import unittest
from unittest.mock import Mock

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import Qt, QRect
from PyQt6.QtGui import QFont, QTextDocument
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel
from ui.reception_shop_copy import ReceptionShopCopyDialog


class ShopCopyTargetIdentityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_long_target_identity_keeps_full_text_tooltip_and_selection(self):
        for name in ('W' * 500, '连续店名' * 150, '<b>' + 'W' * 500 + '</b> &amp; <img src=x>'):
            with self.subTest(name=name[:12]):
                scope = ('douyin', '9' * 80)
                blocked_scope = ('pinduoduo', 'blocked-shop')
                label = '抖音 · ' + name + '\n官方店铺 ID：' + scope[1]
                callback = Mock(return_value=True)
                dialog = ReceptionShopCopyDialog('来源店', [
                    {'label': label, 'scope': scope},
                    {'label': '拼多多 · 草稿店\n官方店铺 ID：blocked-shop',
                     'scope': blocked_scope, 'blocked': True},
                    {'label': '抖音 · 其他店\n官方店铺 ID：another',
                     'scope': ('douyin', 'another')},
                ], callback)
                try:
                    dialog.show()
                    item, blocked = dialog.targets.item(0), dialog.targets.item(1)
                    self.assertEqual(item.text(), label)
                    tooltip = QTextDocument()
                    tooltip.setHtml(item.toolTip())
                    self.assertEqual(tooltip.toPlainText(), label)
                    self.assertEqual(item.data(Qt.ItemDataRole.AccessibleTextRole), label)
                    self.assertEqual(item.data(Qt.ItemDataRole.UserRole), scope)
                    self.assertFalse(blocked.flags() & Qt.ItemFlag.ItemIsEnabled)
                    tooltip.setHtml(blocked.toolTip())
                    self.assertIn('有未保存草稿', tooltip.toPlainText())
                    for width in (500, 700, 500):
                        dialog.resize(width, 420)
                        self.app.processEvents()
                        self.app.processEvents()
                        bar = dialog.targets.horizontalScrollBar()
                        self.assertGreater(bar.maximum(), 0)
                        bar.setValue(bar.maximum())
                        self.assertEqual(bar.value(), bar.maximum())
                        bar.setValue(0)
                        button = QRect(dialog.confirm.mapTo(dialog, dialog.confirm.rect().topLeft()), dialog.confirm.size())
                        self.assertTrue(dialog.rect().contains(button))
                        self.assertTrue(dialog.status.isVisible())
                    font = QFont(dialog.targets.font())
                    font.setPointSize(max(font.pointSize() + 3, 13))
                    dialog.targets.setFont(font)
                    self.app.processEvents()
                    self.assertEqual(item.text(), label)
                    tooltip.setHtml(item.toolTip())
                    self.assertEqual(tooltip.toPlainText(), label)
                    dialog._select_all(True)
                    self.assertEqual(dialog.selected_scopes(), [scope, ('douyin', 'another')])
                    self.assertEqual(blocked.checkState(), Qt.CheckState.Unchecked)
                    dialog._select_all(False)
                    self.assertFalse(dialog.confirm.isEnabled())
                    dialog.targets.setCurrentItem(item)
                    dialog.targets.setFocus()
                    QTest.keyClick(dialog.targets, Qt.Key.Key_Space)
                    self.assertEqual(dialog.selected_scopes(), [scope])
                    callback.assert_not_called()
                    dialog.confirm.click()
                    callback.assert_called_once_with([scope])
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    self.app.processEvents()

    def test_same_prefix_special_names_keep_literal_identity_and_cancel(self):
        prefix = '<b>很长同前缀</b>&amp;' * 8
        names = (prefix + '甲', prefix + '乙')
        scopes = (('douyin', 'shop-a'), ('douyin', 'shop-b'))
        commit = Mock(return_value=True)
        dialog = ReceptionShopCopyDialog('来源', [
            {'label': name, 'scope': scope} for name, scope in zip(names, scopes)
        ], commit)
        try:
            self.assertEqual(dialog.selected_scopes(), [])
            self.assertFalse(dialog.confirm.isEnabled())
            for index, (name, scope) in enumerate(zip(names, scopes)):
                item = dialog.targets.item(index)
                document = QTextDocument()
                document.setHtml(item.toolTip())
                self.assertEqual(document.toPlainText(), name)
                self.assertEqual(item.text(), name)
                self.assertEqual(item.data(Qt.ItemDataRole.AccessibleTextRole), name)
                self.assertEqual(item.data(Qt.ItemDataRole.UserRole), scope)
            dialog.targets.item(1).setCheckState(Qt.CheckState.Checked)
            self.assertEqual(dialog.selected_scopes(), [scopes[1]])
            dialog.reject()
            commit.assert_not_called()
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()

    def test_notice_describes_pause_as_request_and_cancel_does_not_copy(self):
        callback = Mock(return_value=True)
        scope = ('douyin', 'shop-a')
        dialog = ReceptionShopCopyDialog('来源', [{'label': '目标店', 'scope': scope}], callback)
        try:
            notice = dialog.findChild(QLabel, 'copy-impact-notice')
            self.assertIsNotNone(notice)
            self.assertIn('请求暂停受影响店铺接待', notice.text())
            self.assertIn('逐店核对实际状态', notice.text())
            self.assertEqual(dialog.selected_scopes(), [])
            dialog.targets.item(0).setCheckState(Qt.CheckState.Checked)
            self.assertEqual(dialog.selected_scopes(), [scope])
            dialog.reject()
            callback.assert_not_called()
        finally:
            dialog.close()
            dialog.deleteLater()
            self.app.processEvents()


if __name__ == '__main__':
    unittest.main()
