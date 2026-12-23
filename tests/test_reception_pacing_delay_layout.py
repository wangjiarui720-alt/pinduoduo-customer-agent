"""Reply delay layout with mocked stores and no platform access."""
import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication
from core.reception_reply_timing import DEFAULT_TIMING, MAX_FALLBACK_CHARS, validate_timing
from ui.reception_pacing_ui import ReceptionPacingUI


class PacingDelayLayoutTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.load = patch('ui.reception_pacing_ui.load_handoff_policy',
                          return_value={'risk_handoff': True, 'risk_words': []})
        self.handoff = patch('ui.reception_pacing_ui.save_handoff_policy')
        self.load.start()
        self.save_handoff = self.handoff.start()
        self.store = Mock()
        self.store.get.return_value = dict(DEFAULT_TIMING)
        self.page = ReceptionPacingUI(timing_store=self.store, shop_lister=lambda: [
            {'platform': 'douyin', 'shop_id': 'demo-shop', 'display_name': '演示店'}])
        self.page.show()
        self.page.first_delay.setValue(2)
        self.page.followup_delay.setValue(4)
        self.page.fallback_text.setPlainText('本地模拟草稿')

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()
        self.handoff.stop()
        self.load.stop()

    def test_fallback_length_matches_store_limit_and_preserves_draft(self):
        draft = "字" * MAX_FALLBACK_CHARS + "🙂"
        self.page.fallback_text.setPlainText(draft)
        self.assertIn("超出 1 字", self.page.fallback_length.text())
        self.assertEqual(self.page.fallback_text.toPlainText(), draft)
        self.assertEqual(self.page.fallback_text.accessibleDescription(), self.page.fallback_length.text())
        self.store.set.assert_not_called()

    def test_step_buttons_and_keyboard_adjust_seconds_without_saving(self):
        field = self.page.first_delay
        self.assertEqual(field.upButton.accessibleName(), "增加首问延时")
        for button in (field.upButton, field.downButton):
            self.assertTrue(field.rect().contains(button.geometry()))
        QTest.mouseClick(field.upButton, Qt.MouseButton.LeftButton)
        self.assertEqual(field.value(), 3)
        field.setFocus()
        QTest.keyClick(field, Qt.Key.Key_Down)
        self.assertEqual(field.value(), 2)
        self.store.save.assert_not_called()

    def test_resize_reflows_distinct_values_without_writing(self):
        group = self.page.first_delay.parentWidget()
        for width, wide in ((480, False), (699, False), (700, True), (1100, True), (480, False)):
            with self.subTest(width=width):
                self.page.resize(width, 650)
                QTest.qWait(30)
                self.assertEqual(self.page.width(), width)
                self.assertEqual(self.page._delays_wide, wide)
                a = self.page.first_delay.mapTo(group, self.page.first_delay.rect().topLeft())
                b = self.page.followup_delay.mapTo(group, self.page.followup_delay.rect().topLeft())
                if wide:
                    self.assertEqual(a.y(), b.y())
                    self.assertGreater(b.x(), a.x())
                else:
                    self.assertGreater(b.y(), a.y())
                for control in (self.page._first_delay_label, self.page.first_delay,
                                self.page._followup_delay_label, self.page.followup_delay):
                    point = control.mapTo(group, control.rect().topLeft())
                    self.assertTrue(group.rect().contains(point + control.rect().bottomRight()))
                self.assertEqual(self.page.first_delay.value(), 2)
                self.assertEqual(self.page.followup_delay.value(), 4)
                self.assertEqual(self.page.fallback_text.toPlainText(), '本地模拟草稿')
                self.assertEqual(self.page.shop_combo.currentData(), ('douyin', 'demo-shop'))
                self.store.save.assert_not_called()
                self.save_handoff.assert_not_called()

    def test_rejected_fallback_save_reveals_editor_and_preserves_draft(self):
        self.page.resize(480, 400)
        self.page.fallback_check.setChecked(True)
        self.page.fallback_text.setPlainText("字" * (MAX_FALLBACK_CHARS + 1))
        self.store.save.side_effect = lambda _platform, _shop, values: validate_timing(values)
        self.page.settings_scroll.verticalScrollBar().setValue(0)
        self.app.processEvents()
        self.assertFalse(self.page.save())
        self.assertTrue(self.page.fallback_text.hasFocus())
        viewport = self.page.settings_scroll.viewport()
        editor = self.page.fallback_text
        self.assertTrue(viewport.rect().contains(editor.rect().translated(editor.mapTo(viewport, editor.rect().topLeft()))))
        self.assertEqual(len(editor.toPlainText()), MAX_FALLBACK_CHARS + 1)
        self.assertIn("高风险识别设置已保存", self.page.status.text())

    def test_existing_save_receives_each_original_value(self):
        self.assertTrue(self.page.save())
        self.store.save.assert_called_once()
        platform, shop, payload = self.store.save.call_args.args
        self.assertEqual((platform, shop), ('douyin', 'demo-shop'))
        self.assertEqual(payload['first_reply_delay_seconds'], 2)
        self.assertEqual(payload['followup_reply_delay_seconds'], 4)
        self.assertEqual(payload['fallback_text'], '本地模拟草稿')
        self.save_handoff.assert_called_once()


if __name__ == '__main__':
    unittest.main()
