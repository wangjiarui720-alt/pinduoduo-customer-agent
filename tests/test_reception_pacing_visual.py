"""Isolated pacing UI layout and load-error handling; no real configuration writes."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
import unittest
from unittest.mock import Mock, patch
from PyQt6.QtCore import QPoint, QPointF
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextCursor, QTextDocument, QWheelEvent
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication
from core.auto_reply_policy import AutoReplyPolicyError
from core.reception_reply_timing import DEFAULT_TIMING, ReceptionReplyTimingError
from ui.reception_pacing_ui import ReceptionPacingUI, _PacingShopCombo


class ReceptionPacingVisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_unfocused_wheel_leaves_shop_and_delay_unchanged(self):
        shop = _PacingShopCombo()
        shop.addItems(['店铺一', '店铺二'])
        shop.setCurrentIndex(1)
        delay = ReceptionPacingUI._seconds_field('首问延时', 0, 60)
        delay.setValue(10)

        for control in (shop, delay):
            event = QWheelEvent(QPointF(), QPointF(), QPoint(), QPoint(0, 120),
                                Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier,
                                Qt.ScrollPhase.NoScrollPhase, False)
            QApplication.sendEvent(control, event)
            self.assertFalse(event.isAccepted())

        self.assertEqual(shop.currentIndex(), 1)
        self.assertEqual(delay.value(), 10)

    def setUp(self):
        self.handoff = patch('ui.reception_pacing_ui.load_handoff_policy',
                             return_value={'risk_handoff': True, 'risk_words': []})
        self.load_handoff = self.handoff.start()
        self.addCleanup(self.handoff.stop)
        save_patch = patch('ui.reception_pacing_ui.save_handoff_policy')
        self.save_handoff = save_patch.start()
        self.addCleanup(save_patch.stop)
        self.store = Mock()
        self.store.get.return_value = dict(DEFAULT_TIMING)
        self.global_settings = {
            'human_coop': {'enabled': True, 'wait': 35},
            'reply_time': {'first': 2, 'normal': 4},
            'global_fallback': {'enabled': True, 'delay': 75, 'content': '示例兜底回复'},
        }
        self.page = ReceptionPacingUI(config_store=self.global_settings, timing_store=self.store, shop_lister=lambda: [
            {'platform': 'douyin', 'shop_id': 'demo-shop', 'display_name': '演示店'}])

    def tearDown(self):
        self.page.close()
        self.page.deleteLater()
        self.app.processEvents()

    def test_compact_scroll_and_footer_preserve_unsaved_input(self):
        self.page.resize(480, 525)
        self.page.show()
        self.page.fallback_text.setPlainText('未保存的演示草稿')
        self.app.processEvents()
        self.assertGreater(self.page.settings_scroll.verticalScrollBar().maximum(), 0)
        self.page.settings_scroll.ensureWidgetVisible(self.page.fallback_text)
        self.app.processEvents()
        self.assertEqual(self.page.fallback_text.toPlainText(), '未保存的演示草稿')
        self.assertTrue(self.page.save_button.isVisible())
        self.assertLessEqual(self.page.save_button.mapTo(self.page, QPoint()).y()
                             + self.page.save_button.height(), self.page.height())
        self.store.save.assert_not_called()
        self.save_handoff.assert_not_called()

    def test_risk_notice_describes_possible_send_and_review(self):
        self.assertIn('可能先自动回复', self.page.risk_note.text())
        self.assertIn('尝试生成待复核记录', self.page.risk_note.text())
        self.assertIn('与转人工规则同时命中', self.page.risk_note.text())
        self.assertIn('识别', self.page.risk_check.text())
        self.store.save.assert_not_called()
        self.save_handoff.assert_not_called()

    def test_fallback_notice_identifies_selected_store_scope(self):
        self.page.resize(480, 525)
        self.page.show()
        self.app.processEvents()
        self.page.settings_scroll.ensureWidgetVisible(self.page.fallback_scope_note)
        self.app.processEvents()
        self.assertTrue(self.page.fallback_scope_note.isVisible())
        self.assertIn('只保存至所选店铺', self.page.fallback_scope_note.text())
        self.assertIn('是否触发由全局兜底设置决定', self.page.fallback_scope_note.text())
        self.assertIn('仍可能使用默认确认语', self.page.fallback_scope_note.text())
        self.assertIn('全局兜底。未答超时 75 秒', self.page.fallback_source_note.text())
        self.assertIn('使用全局固定话术', self.page.fallback_source_note.text())
        self.assertEqual(self.page._current_shop(), ('douyin', 'demo-shop'))
        self.store.save.assert_not_called()
        self.save_handoff.assert_not_called()

    def test_saved_wait_and_timeout_sources_are_independent(self):
        self.assertIn('全局节奏。人工等待 35 秒，首问延时 2 秒，追问延时 4 秒',
                      self.page.pacing_source_note.text())
        self.store.get.return_value = dict(DEFAULT_TIMING, enabled=True, human_wait_seconds=27,
                                           first_reply_delay_seconds=4, followup_reply_delay_seconds=3)
        self.page.load_timing()
        self.assertIn('本店节奏。人工等待 27 秒，首问延时 4 秒，追问延时 3 秒',
                      self.page.pacing_source_note.text())
        self.assertIn('全局兜底。未答超时 75 秒', self.page.fallback_source_note.text())
        self.store.get.return_value = dict(DEFAULT_TIMING, timeout_fallback_enabled=True,
                                           timeout_fallback_seconds=90, fallback_text='店铺固定回复')
        self.page.load_timing()
        self.assertIn('全局节奏', self.page.pacing_source_note.text())
        self.assertIn('本店兜底。未答超时 90 秒', self.page.fallback_source_note.text())
        self.store.save.assert_not_called()

    def test_an_enabled_global_fallback_needs_text(self):
        self.global_settings['global_fallback']['content'] = '  '
        self.page.load_timing()
        self.assertIn('填写固定回复后可用', self.page.fallback_source_note.text())
        self.global_settings['global_fallback']['enabled'] = False
        self.page.load_timing()
        self.assertEqual('当前超时兜底关闭。', self.page.fallback_source_note.text())

    def test_return_from_global_settings_reloads_sources_with_the_local_draft(self):
        self.page.show()
        self.page.fallback_check.setChecked(True)
        self.page.fallback_text.setPlainText('草稿 文字')
        cursor = self.page.fallback_text.textCursor()
        cursor.setPosition(0)
        cursor.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, 2)
        self.page.fallback_text.setTextCursor(cursor)
        requested = QSignalSpy(self.page.global_settings_requested)
        self.page.global_pacing_button.click()
        self.page.global_fallback_button.click()
        self.assertEqual([args[0] for args in requested], ['AI设置', '全局兜底设置'])
        self.page.hide()
        self.global_settings['human_coop']['enabled'] = False
        self.global_settings['global_fallback']['delay'] = 98
        self.page.show()
        self.app.processEvents()
        self.assertIn('全局节奏。人工等待关闭', self.page.pacing_source_note.text())
        self.assertIn('全局兜底。未答超时 98 秒', self.page.fallback_source_note.text())
        self.assertTrue(self.page.fallback_check.isChecked())
        self.assertEqual('草稿 文字', self.page.fallback_text.toPlainText())
        self.assertEqual('草稿', self.page.fallback_text.textCursor().selectedText())
        self.assertEqual(('douyin', 'demo-shop'), self.page._current_shop())
        self.store.save.assert_not_called()

    def test_timing_read_notice_stays_visible_without_changing_state(self):
        for width, height in ((480, 525), (1100, 780)):
            with self.subTest(width=width):
                self.page.resize(width, height)
                self.page.show()
                original_status = '高风险设置写入结果待核验；店铺节奏未提交，请核对配置和接待状态，避免重复操作。'
                self.page.status.setText(original_status)
                self.app.processEvents()
                notice = self.page.timing_read_notice
                self.assertTrue(notice.isVisible())
                self.assertIn('读取异常时可能显示默认值', notice.text())
                self.assertIn('先提交全局高风险设置', notice.text())
                self.assertIn('核对原配置', notice.text())
                self.assertEqual(self.page.status.text(), original_status)
                self.assertGreaterEqual(self.page.status.height(), self.page.status.heightForWidth(self.page.status.width()))
                self.assertLessEqual(notice.mapTo(self.page, QPoint()).y() + notice.height(), self.page.height())
                self.assertTrue(self.page.save_button.isVisible())
        self.store.save.assert_not_called()
        self.save_handoff.assert_not_called()

    def test_wide_settings_keep_controls_bounded_and_drafts_unchanged(self):
        self.page.resize(1100, 780)
        self.page.show()
        self.page.risk_words.setPlainText('未保存风险词')
        self.page.human_wait.setValue(32)
        self.app.processEvents()
        self.assertLessEqual(self.page.shop_combo.width(), 340)
        for control in (self.page.human_wait, self.page.first_delay,
                        self.page.followup_delay, self.page.fallback_seconds):
            self.assertLessEqual(control.width(), 160)
        self.page.resize(480, 525)
        self.app.processEvents()
        self.assertEqual(self.page.risk_words.toPlainText(), '未保存风险词')
        self.assertEqual(self.page.human_wait.value(), 32)
        self.store.save.assert_not_called()
        self.save_handoff.assert_not_called()

    def test_bounded_shop_name_remains_available_in_tooltip(self):
        self.page.shop_lister = lambda: [
            {'platform': 'douyin', 'shop_id': 'one', 'display_name': '演示店铺名称很长' * 8},
            {'platform': 'pinduoduo', 'shop_id': 'two', 'display_name': '另一个演示店铺'},
        ]
        self.page._load_shops()
        document = QTextDocument()
        document.setHtml(self.page.shop_combo.toolTip())
        self.assertIn(self.page.shop_combo.currentText(), document.toPlainText())
        self.assertIn('店铺 ID：demo-shop', document.toPlainText())
        # A previously selected shop removed by refresh remains as a disabled
        # sentinel, so choose the requested shop by scope, not row number.
        index = next(i for i in range(self.page.shop_combo.count())
                     if self.page.shop_combo.itemData(i) == ('pinduoduo', 'two'))
        self.page.shop_combo.setCurrentIndex(index)
        self.page.resize(480, 525)
        self.page.show()
        self.app.processEvents()
        self.assertEqual(self.page.settings_scroll.horizontalScrollBar().maximum(), 0)
        document.setHtml(self.page.shop_combo.toolTip())
        self.assertIn(self.page.shop_combo.itemText(index), document.toPlainText())
        self.assertIn('店铺 ID：two', document.toPlainText())
        self.assertEqual(self.page.shop_combo.currentData(), ('pinduoduo', 'two'))
        self.store.save.assert_not_called()
        self.save_handoff.assert_not_called()

    def test_same_named_shops_show_literal_identity_and_preserve_target(self):
        shops = [
            {'platform': 'douyin', 'shop_id': 'shop-one', 'display_name': '<b>同名  店</b>&amp;'},
            {'platform': 'douyin', 'shop_id': 'shop-two', 'display_name': '<b>同名  店</b>&amp;'},
        ]
        self.page.shop_lister = lambda: list(shops)
        self.assertTrue(self.page._load_shops())
        combo = self.page.shop_combo
        index_a = next(i for i in range(combo.count()) if combo.itemData(i) == ('douyin', 'shop-one'))
        index_b = next(i for i in range(combo.count()) if combo.itemData(i) == ('douyin', 'shop-two'))
        document = QTextDocument()
        for index, shop_id in ((index_a, 'shop-one'), (index_b, 'shop-two')):
            combo.setCurrentIndex(index)
            notice = self.page.timing_read_notice
            self.assertEqual(notice.textFormat(), Qt.TextFormat.PlainText)
            self.assertIn('抖音', notice.text())
            self.assertIn(shop_id[-8:], notice.text())
            self.assertIn(f'店铺 ID：{shop_id}', notice.accessibleDescription())
            self.assertIn('<b>同名  店</b>&amp;', notice.accessibleDescription())
            document.setHtml(combo.toolTip())
            self.assertIn('<b>同名  店</b>&amp;', document.toPlainText())
            self.assertIn('店铺 ID：' + shop_id, document.toPlainText())
            self.assertIn('店铺 ID：' + shop_id, combo.accessibleDescription())
            document.setHtml(combo.itemData(index, Qt.ItemDataRole.ToolTipRole))
            self.assertIn('<b>同名  店</b>&amp;', document.toPlainText())
            self.assertIn('店铺 ID：' + shop_id, document.toPlainText())
        self.page.fallback_text.setPlainText('B 草稿')
        combo.setCurrentIndex(index_a)
        self.page.fallback_text.setPlainText('A 草稿')
        combo.setCurrentIndex(index_b)
        self.assertEqual(self.page.fallback_text.toPlainText(), 'B 草稿')
        self.assertTrue(self.page._load_shops())
        self.assertEqual(self.page._current_shop(), ('douyin', 'shop-two'))
        self.assertEqual(self.page.fallback_text.toPlainText(), 'B 草稿')
        self.assertTrue(self.page.save())
        self.assertEqual(self.store.save.call_args.args[:2], ('douyin', 'shop-two'))
        self.assertIn(combo.currentText(), self.page.status.text())
        self.assertEqual(self.page.status.textFormat(), Qt.TextFormat.PlainText)
        shops.pop()
        self.assertTrue(self.page._load_shops())
        self.assertEqual(self.page._current_shop(), ('douyin', 'shop-two'))
        self.assertIn('来源已移除', combo.accessibleDescription())
        self.assertIn('店铺 ID：shop-two', combo.accessibleDescription())
        self.assertIn('仅保存全局高风险设置', self.page.timing_read_notice.text())

    def test_timing_read_error_disables_save_until_explicit_retry_succeeds(self):
        self.store.get.side_effect = ReceptionReplyTimingError('模拟读取失败')
        self.assertFalse(self.page.load_timing())
        self.assertIn('读取失败', self.page.status.text())
        self.assertIn('待核对', self.page.pacing_source_note.text())
        self.assertIn('待核对', self.page.fallback_source_note.text())
        self.assertFalse(self.page.save_button.isEnabled())
        self.assertFalse(self.page.save())
        self.store.get.side_effect = None
        self.page.reload_button.click()
        self.assertTrue(self.page.save_button.isEnabled())
        self.store.save.assert_not_called()
        self.save_handoff.assert_not_called()

    def test_handoff_read_error_stays_disabled_across_shop_reload(self):
        self.load_handoff.side_effect = AutoReplyPolicyError('模拟配置不可读取')
        self.page.reload_button.click()
        self.assertFalse(self.page.save_button.isEnabled())
        self.assertFalse(self.page.risk_check.isEnabled())
        self.assertIn('读取失败', self.page.status.text())
        self.assertFalse(self.page.save())
        self.page.load_timing()
        self.assertFalse(self.page.save_button.isEnabled())
        self.load_handoff.side_effect = None
        self.page.reload_button.click()
        self.assertTrue(self.page.save_button.isEnabled())
        self.assertTrue(self.page.risk_check.isEnabled())
        self.store.save.assert_not_called()
        self.save_handoff.assert_not_called()

    def test_successful_save_preserves_existing_shop_scope_and_fields(self):
        self.page.risk_words.setPlainText('示例风险词')
        self.page.enabled_check.setChecked(True)
        self.page.first_delay.setValue(3)
        self.page.fallback_text.setPlainText('演示回复')
        self.assertTrue(self.page.save())
        self.save_handoff.assert_called_once_with(risk_handoff=True, risk_words=['示例风险词'],
                                                  config_store=self.global_settings)
        platform, shop_id, values = self.store.save.call_args.args
        self.assertEqual((platform, shop_id), ('douyin', 'demo-shop'))
        self.assertTrue(values['enabled'])
        self.assertEqual(values['first_reply_delay_seconds'], 3)
        self.assertEqual(values['fallback_text'], '演示回复')
        self.assertFalse(values['timeout_fallback_enabled'])
