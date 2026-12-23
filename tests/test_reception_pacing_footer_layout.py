"""Responsive pacing footer preserves conflict messages and unsaved fields."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import Mock, patch
from PyQt6.QtCore import QPoint, QRect, Qt
from PyQt6.QtWidgets import QApplication
from PyQt6.QtTest import QTest
from core.reception_reply_timing import DEFAULT_TIMING
from ui.reception_pacing_ui import ReceptionPacingUI


class PacingFooterLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.store = Mock()
        self.store.get.return_value = dict(DEFAULT_TIMING)
        self.load_patch = patch('ui.reception_pacing_ui.load_handoff_policy',
                                return_value={'risk_handoff': True, 'risk_words': []})
        self.load_patch.start()
        self.addCleanup(self.load_patch.stop)
        self.page = ReceptionPacingUI(timing_store=self.store, shop_lister=lambda: [
            {'platform': 'douyin', 'shop_id': 'shop-a', 'display_name': '演示店'}])
        self.page.show()
        self.page.risk_words.setPlainText('未保存的风险词')
        self.page.fallback_text.setPlainText('未保存的兜底草稿')
        self.page._timing_conflict = True
        self.page._update_save_availability()
        self.page.status.setText('店铺节奏设置已在外部变化；草稿仍保留，请先复制草稿，再重读放弃修改。')

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_narrow_status_reflows_and_controls_remain_accessible(self):
        for width in (320, 480, 1100, 320):
            with self.subTest(width=width):
                self.page.resize(width, 600)
                self.app.processEvents()
                self.assertEqual(self.page.width(), width)
                status, reload_button, save = self.page.status, self.page.reload_button, self.page.save_button
                for widget in (status, reload_button, save):
                    self.assertTrue(widget.isVisible())
                    top = widget.mapTo(self.page, QPoint())
                    self.assertGreaterEqual(top.x(), 0)
                    self.assertLessEqual(top.x() + widget.width(), self.page.width())
                    self.assertLessEqual(top.y() + widget.height(), self.page.height())
                status_top = status.mapTo(self.page, QPoint()).y()
                button_top = save.mapTo(self.page, QPoint()).y()
                if width < 600:
                    self.assertGreaterEqual(status.width(), width - 48)
                    self.assertLessEqual(status_top + status.height(), button_top)
                else:
                    self.assertEqual(status_top, button_top)
                text_bounds = status.fontMetrics().boundingRect(
                    QRect(0, 0, status.width(), 10000), int(Qt.TextFlag.TextWordWrap), status.text())
                self.assertLessEqual(text_bounds.height(), status.height())
                self.assertFalse(save.isEnabled())
                self.assertEqual(self.page.risk_words.toPlainText(), '未保存的风险词')
                self.assertEqual(self.page.fallback_text.toPlainText(), '未保存的兜底草稿')
        self.store.save.assert_not_called()

    def test_footer_stacks_when_button_size_hints_exceed_available_width(self):
        reload_button, save = self.page.reload_button, self.page.save_button
        font = save.font()
        font.setPixelSize(24)
        save.setFont(font)
        save.setText('仅保存高风险设置')
        self.page.resize(300, 600)
        self.app.processEvents()
        self.assertLess(reload_button.y(), save.y())
        self.assertLessEqual(save.geometry().right(), self.page.width() - 24)
        self.page.resize(900, 600)
        self.app.processEvents()
        self.assertLess(reload_button.geometry().right(), save.geometry().left())
        self.assertLessEqual(reload_button.y(), save.geometry().center().y())
        self.assertGreaterEqual(reload_button.geometry().bottom(), save.geometry().center().y())
        self.store.save.assert_not_called()

    def test_narrow_checkboxes_keep_full_wording_and_keyboard_behavior(self):
        expected = (('enabled_check', '使用本店节奏（人工优先等待和延时）'),
                    ('fallback_check', '使用本店超时兜底（每条消息最多一次）'))
        for width in (320, 480, 1100, 320):
            self.page.resize(width, 600)
            self.app.processEvents()
            for attr, text in expected:
                check = getattr(self.page, attr)
                self.assertEqual(check.text().replace('\n', ''), text)
                self.assertEqual(check.accessibleName(), text)
                for line in check.text().split('\n'):
                    self.assertLessEqual(check.fontMetrics().horizontalAdvance(line), check.width() - 30)
                self.assertGreaterEqual(check.height(), check.fontMetrics().height() * len(check.text().split('\n')))
        check = self.page.enabled_check
        self.page.settings_scroll.ensureWidgetVisible(check)
        check.setFocus()
        self.app.processEvents()
        before = check.isChecked()
        QTest.keyClick(check, Qt.Key.Key_Space)
        self.assertNotEqual(check.isChecked(), before)
        QTest.keyClick(check, Qt.Key.Key_Space)
        self.assertEqual(check.isChecked(), before)
        QTest.mouseClick(check, Qt.MouseButton.LeftButton,
                         pos=QPoint(min(check.width() - 1, 35), check.height() - 4))
        self.assertNotEqual(check.isChecked(), before)
        self.store.save.assert_not_called()


if __name__ == '__main__':
    unittest.main()
