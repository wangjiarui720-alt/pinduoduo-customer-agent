"""Offline checks for independent identity, reception and send warnings."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import QApplication, QPushButton
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI, _ShopElidedLabel


class CombinedShopCardStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.temp.name) / 'sessions.json')
        self.sid = self.registry.create('douyin', '模拟店铺')['session_id']
        self.registry.bind_verified_identity(self.sid, {'success': True, 'platform': 'douyin',
            'shop_id': 'synthetic-shop', 'user_id': 'synthetic-user'})
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
                                    import_legacy=False, enable_identity_probe=False)
        self.ui.open_session(self.sid)
        self.ui.browsers[self.sid].current_route_kind = 'chat_url'
        self.ui.account_states[self.sid] = 'mismatch'
        self.ui.session_filter.setCurrentIndex(2)

    def tearDown(self):
        self.ui.dispose()
        self.ui.deleteLater()
        self.app.processEvents()
        self.temp.cleanup()

    def current_card(self):
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == self.sid)
        card = self.ui.shop_list.itemWidget(item)
        labels = card.findChildren(_ShopElidedLabel)
        return item, next(label for label in labels if label.full_text.startswith(('账号不匹配', '待核验', '未登录', '已登录')))

    def test_mismatch_and_unknown_reception_are_both_visible_to_assistive_tech(self):
        warning = '实时消息接收结果待核验，请检查平台待回复；该提示仅保留至本次软件关闭'
        with patch.object(self.ui, '_receive_display_warning', return_value=warning):
            self.ui.refresh_sessions()
            item, label = self.current_card()
            text = item.data(Qt.ItemDataRole.AccessibleTextRole)
            self.assertEqual(text.count('账号不匹配'), 1)
            self.assertIn(warning, text)
            self.assertIn('接收待核验', text)
            document = QTextDocument(); document.setHtml(item.toolTip())
            self.assertEqual(document.toPlainText(), text)
            self.assertEqual(label.accessibleName(), '账号不匹配 · ' + warning)
            self.assertEqual(label.toolTip(), label.accessibleName())
            self.assertFalse(self.ui._session_flags(self.registry.get(self.sid))['duty'])

    def test_historical_send_warning_survives_receive_warning_and_stays_shop_scoped(self):
        other = self.registry.create('douyin', '另一家模拟店铺')['session_id']
        self.ui.session_filter.setCurrentIndex(2)
        warning = '实时消息接收结果待核验，请检查平台待回复'
        delivery = '最近一次发送结果待核验'
        with patch.object(self.ui, '_receive_display_warning', return_value=warning):
            self.ui.refresh_sessions()
            self.assertNotIn(delivery, self.current_card()[0].toolTip())
            self.ui._auto_status_changed(self.sid, 'SENT_UNVERIFIED', 'synthetic')
            self.ui.refresh_sessions()
            self.assertIn(warning, self.current_card()[0].toolTip())
            self.assertIn(delivery, self.current_card()[0].toolTip())
            other_item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                              if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == other)
            self.assertNotIn(delivery, other_item.toolTip())
            self.ui._auto_status_changed(self.sid, 'SENT', 'synthetic confirmed')
            self.ui.refresh_sessions()
            self.assertNotIn(delivery, self.current_card()[0].toolTip())
            self.assertIn(warning, self.current_card()[0].toolTip())

    def test_accessibility_includes_ai_preference_without_hiding_unverified_send(self):
        self.ui.source_text.setPlainText('模拟客户问题')
        self.ui.draft_text.setPlainText('模拟未发送草稿')
        original_page = self.ui.pages.currentWidget()
        warning = '消息接收状态暂不可读取，请检查平台待回复'
        fleet = SimpleNamespace(store_metadata=Mock(return_value={'phase': 'SEND_UNVERIFIED'}))
        with patch.object(self.ui, 'fleet', fleet), \
             patch.object(self.ui, '_receive_display_warning', return_value=warning):
            for enabled, expected in ((False, 'AI 生成偏好关'), (True, 'AI 生成偏好开')):
                with self.subTest(enabled=enabled):
                    self.registry.set_reply_policy(self.sid, ai_enabled=enabled)
                    self.ui.refresh_sessions()
                    item, _ = self.current_card()
                    text = item.data(Qt.ItemDataRole.AccessibleTextRole)
                    self.assertIn(expected, text)
                    self.assertIn('账号不匹配', text)
                    self.assertIn(warning, text)
                    self.assertIn('已提交结果或停止状态待核验', text)
                    self.assertIn('核对平台，避免重复发送', text)
                    document = QTextDocument(); document.setHtml(item.toolTip())
                    self.assertEqual(document.toPlainText(), text)
                    self.assertEqual(self.ui.current_session_id, self.sid)
                    self.assertIs(self.ui.pages.currentWidget(), original_page)
                    self.assertEqual(self.ui.source_text.toPlainText(), '模拟客户问题')
                    self.assertEqual(self.ui.draft_text.toPlainText(), '模拟未发送草稿')

    def test_pilot_ready_does_not_hide_a_current_identity_mismatch(self):
        fleet = SimpleNamespace(store_metadata=Mock(return_value={
            'enabled': True, 'ready': True, 'phase': 'RUNNING'}))
        pilot = SimpleNamespace(pilot_active=lambda sid: sid == self.sid)
        self.ui._pilot_guard_sid = self.sid
        with patch.object(self.ui, 'fleet', fleet), \
             patch.object(self.ui, '_pilot_core', return_value=pilot), \
             patch.object(self.ui, '_receive_display_warning', return_value=''):
            self.ui.refresh_sessions()
            item, _ = self.current_card()
            card = self.ui.shop_list.itemWidget(item)
            self.assertEqual(card.findChild(QPushButton, 'receptionCardState').text(), '状态待核验')
            self.assertNotIn('实时试运行', item.data(Qt.ItemDataRole.AccessibleTextRole))

    def test_mismatch_preserves_receive_and_delivery_warnings(self):
        warning = '消息接收状态暂不可读取，请检查平台待回复'
        for state, expected in [
            ({'phase': 'SEND_UNVERIFIED'}, '已提交结果或停止状态待核验；请核对平台，避免重复发送'),
            ({'dispatch_pending': True}, '本轮回复等待平台回执 · 尚未确认送达，请核对平台，避免重复发送'),
            ({'dispatch_pending': True, 'reason': 'BACKEND_DELIVERY_PENDING'},
             '本轮接待任务处理中 · 尚未确认送达，请核对平台，避免重复发送'),
            ({'in_flight': True, 'enabled': True}, '本轮消息处理中 · 未确认前请核对平台，避免重复发送'),
        ]:
            with self.subTest(state=state):
                fleet = SimpleNamespace(store_metadata=Mock(return_value=state))
                with patch.object(self.ui, 'fleet', fleet), \
                     patch.object(self.ui, '_receive_display_warning', return_value=warning):
                    self.ui.refresh_sessions()
                    item, label = self.current_card()
                    text = item.data(Qt.ItemDataRole.AccessibleTextRole)
                    self.assertEqual(text.count('账号不匹配'), 1)
                    self.assertIn(warning, text)
                    self.assertIn(expected, text)
                    self.assertIn(expected, label.toolTip())
                    self.assertFalse(self.ui._session_flags(self.registry.get(self.sid))['duty'])

    def test_pause_status_does_not_attribute_scheduler_stop_to_operator(self):
        state = {"phase": "PAUSED", "reason": "EXPLICIT_PAUSE", "enabled": False}
        self.assertIn("接待已暂停", NativeReceptionUI._fleet_store_text(state))
        self.assertNotIn("手动", NativeReceptionUI._fleet_store_text(state))
        state.update(recovery_phase="BLOCKED", recovery_reason="RECOVERY_CLEANUP_UNCONFIRMED")
        self.assertIn("原连接退出未确认", NativeReceptionUI._fleet_store_text(state))

    def test_ready_store_with_draft_surfaces_manual_review(self):
        state = {"phase": "RUNNING", "enabled": True, "ready": True}
        label = NativeReceptionUI._fleet_store_text(state, {"draft_available": True})
        self.assertIn("有回复草稿可供人工核对", label)
        state.update(phase="SEND_UNVERIFIED")
        self.assertIn("结果或停止状态待核验", NativeReceptionUI._fleet_store_text(state, {"draft_available": True}))

    def test_pending_identity_and_actual_login_page_are_distinct(self):
        self.ui.account_states[self.sid] = 'unverified'
        tooltip = self.ui.session_filter.tabToolTip(2)
        for meaning in ('待核验', '未登录', '账号不匹配', '不代表已退出平台'):
            self.assertIn(meaning, tooltip)
        with patch.object(self.ui, '_receive_display_warning', return_value=''):
            self.ui.refresh_sessions()
            item, label = self.current_card()
            self.assertTrue(label.accessibleName().startswith('待核验 · '))
            self.assertNotIn('未登录', item.data(Qt.ItemDataRole.AccessibleTextRole))
            self.ui.browsers[self.sid].current_route_kind = 'login'
            self.ui.refresh_sessions()
            item, label = self.current_card()
            self.assertTrue(label.accessibleName().startswith('未登录 · 待扫码登录'))
            self.assertIn('待扫码登录', label.toolTip())
            self.assertIn('重新扫码登录', label.toolTip())
        warning = '消息接收状态暂不可读取，请检查平台待回复'
        with patch.object(self.ui, '_receive_display_warning', return_value=warning):
            self.ui.refresh_sessions()
            item, label = self.current_card()
            self.assertIn(warning, label.toolTip())
            self.assertIn('重新扫码登录', label.toolTip())
            self.assertIn(warning, item.data(Qt.ItemDataRole.AccessibleTextRole))

    def test_unsupported_platform_uses_visible_state_in_accessibility_text(self):
        with patch('ui.native_reception.auto_reply_platforms', return_value=set()), \
             patch.object(self.ui, '_receive_display_warning', return_value=''):
            self.ui.refresh_sessions()
            item, _ = self.current_card()
            card = self.ui.shop_list.itemWidget(item)
            self.assertEqual(card.findChild(QPushButton, 'receptionCardState').accessibleName(), '自动回复未开')
            self.assertIn('未配置消息接入路径', item.data(Qt.ItemDataRole.AccessibleTextRole))

    def test_unavailable_reader_shows_unknown_and_recovery_rechecks(self):
        with patch('ui.native_reception.auto_reply_platforms', side_effect=ImportError('synthetic')):
            self.ui.refresh_sessions()
            item, _ = self.current_card()
            self.assertIn('接入能力待核验', item.data(Qt.ItemDataRole.AccessibleTextRole))
            self.assertNotIn('仅人工接待', item.data(Qt.ItemDataRole.AccessibleTextRole))
        with patch('ui.native_reception.auto_reply_platforms', return_value={'douyin', 'pinduoduo'}):
            self.ui.refresh_sessions()
            item, _ = self.current_card()
            self.assertNotIn('接入能力待核验', item.data(Qt.ItemDataRole.AccessibleTextRole))

    def test_verified_pdd_backend_and_login_page_are_both_explained(self):
        reference = {'channel_name': 'pinduoduo', 'shop_id': 'pdd-shop', 'user_id': 'pdd-user'}
        sid = self.registry.create('pinduoduo', '模拟拼多多店', legacy_account=reference)['session_id']
        self.registry.bind_verified_identity(sid, {'success': True, 'platform': 'pinduoduo',
            'shop_id': 'pdd-shop', 'user_id': 'pdd-user'})
        self.ui.open_session(sid)
        self.ui.browsers[sid].current_route_kind = 'login'
        self.ui.page_states[sid] = ('ready', '')
        self.ui.account_states[sid] = 'unverified'
        proof = dict(reference, session_id=sid, platform='pinduoduo', identity_verified=True)
        fleet = SimpleNamespace(store_metadata=Mock(return_value={}),
                                pdd=SimpleNamespace(backend_session_binding=Mock(return_value=proof)))
        warning = '消息接收状态暂不可读取，请检查平台待回复'
        with patch.object(self.ui, 'fleet', fleet), \
             patch.object(self.ui, '_receive_display_warning', return_value=warning):
            self.ui.session_filter.setCurrentIndex(1)
            self.ui.refresh_sessions()
            item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                        if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == sid)
            text = item.data(Qt.ItemDataRole.AccessibleTextRole)
            self.assertIn('后台账号已核验 · 接待页待登录', text)
            self.assertIn(warning, text)
            self.assertTrue(self.ui._session_flags(self.registry.get(sid))['verified'])
            tip = self.ui.session_filter.tabToolTip(1)
            self.assertIn('页面或后台账号', tip)
            self.assertIn('不代表自动接待已就绪', tip)
            self.assertNotIn('当前已打开接待页', tip)


if __name__ == '__main__':
    unittest.main()
