import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QTextDocument, QIcon, QPixmap
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea, QStackedWidget, QStyleOptionButton

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.native_reception import NativeReceptionUI, _ShopElidedLabel
from ui.reception_shop_manager import ReceptionShopManagerUI
from tests.test_native_reception import FakeBrowser


class AddShopSidebarTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.old = self.registry.create("pinduoduo", "已有店")
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser, import_legacy=False)
        self.ui.resize(1100, 720)
        self.ui.show()
        self.ui.open_session(self.old["session_id"])
        self.ui.source_text.setPlainText("人工问题草稿")
        self.ui.draft_text.setPlainText("尚未发送的回复")
        self.app.processEvents()

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def platform_button(self, name):
        return next(button for button in self.ui.add_shop_sidebar.findChildren(QPushButton)
                    if button.objectName() == "addShopSidebarPlatform" and button.text() == name)

    def test_literal_platform_name_in_tooltip_keeps_selection(self):
        name = '<b>店铺</b> &amp; 甲'
        with patch.object(self.registry, 'platforms', return_value={'web_a': {'name': name}}), \
             patch('ui.native_reception.auto_reply_platforms', return_value={'web_a'}), \
             patch.object(self.ui, '_add_shop_sidebar_select') as select:
            self.assertTrue(self.ui._show_add_shop_sidebar())
            button = self.platform_button(name)
            document = QTextDocument(); document.setHtml(button.toolTip())
            self.assertTrue(document.toPlainText().startswith(name + '\n'))
            self.assertIn(name, button.accessibleName())
            before = self.ui.current_session_id
            button.click()
            select.assert_called_once_with('web_a')
            self.assertEqual(self.ui.current_session_id, before)
            self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')

    def test_selection_rejects_card_whose_identity_was_rebound(self):
        session = self.registry.create('pinduoduo', '另一家店')
        self.ui.refresh_sessions()
        target = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                      if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == session['session_id'])
        get_original = self.registry.get
        previous_context = self.ui._workspace_context
        def read(sid):
            record = get_original(sid)
            if sid == session['session_id'] and record:
                record['profile_dir'] = 'synthetic-rebound-profile'
            return record
        with patch.object(self.registry, 'get', side_effect=read), \
             patch.object(self.ui, 'open_session') as open_session:
            self.ui.shop_list.setCurrentItem(target)
            self.app.processEvents()
        open_session.assert_not_called()
        self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')
        if previous_context is not None:
            self.assertEqual(self.ui._workspace_context[0], self.old['session_id'])
            self.assertEqual(self.ui._workspace_context[1], self.ui._shop_card_menu_epoch)

    def test_click_and_reactivation_reject_rebound_current_card(self):
        sid = self.old['session_id']
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == sid)
        get_original = self.registry.get
        def read(key):
            record = get_original(key)
            if key == sid and record:
                record['profile_dir'] = 'synthetic-rebound-profile'
            return record
        requests = []
        self.ui.tool_requested.connect(requests.append)
        with patch.object(self.registry, 'get', side_effect=read), \
             patch.object(self.ui, 'open_session') as open_session:
            self.ui._activate_shop_item(item, sid)
            self.ui._request_reception_item(item)
            self.assertIn('待核验', self.ui.workspace_title.text())
            self.assertFalse(self.ui.page_zoom.isEnabled())
        open_session.assert_not_called()
        self.assertEqual(requests, [])
        self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')
        self.assertIn('刷新列表后重新选择', self.ui.status.text())

    def test_selection_rejects_binding_change_during_identity_reads(self):
        session = self.registry.create('pinduoduo', '另一家店')
        self.ui.refresh_sessions()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == session['session_id'])
        original = self.registry.get
        reads = []
        def read(sid):
            record = original(sid)
            if sid == session['session_id'] and record:
                reads.append(sid)
                if len(reads) > 1:
                    record['profile_dir'] = 'synthetic-rebound-profile'
            return record
        with patch.object(self.registry, 'get', side_effect=read), \
             patch.object(self.ui, 'open_session') as open_session:
            self.ui.shop_list.setCurrentItem(item)
            self.app.processEvents()
        self.assertGreaterEqual(len(reads), 2)
        open_session.assert_not_called()
        self.assertEqual(self.ui.current_session_id, self.old['session_id'])
        self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')

    def test_reentrant_new_selection_wins_over_older_validation(self):
        older = self.registry.create('pinduoduo', '较早选择')
        newer = self.registry.create('pinduoduo', '较新选择')
        self.ui.refresh_sessions()
        items = {self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole): self.ui.shop_list.item(i)
                 for i in range(self.ui.shop_list.count())}
        original = self.registry.get
        switched = []
        def read(sid):
            record = original(sid)
            if sid == older['session_id'] and not switched:
                switched.append(True)
                self.ui.shop_list.setCurrentItem(items[newer['session_id']])
            return record
        with patch.object(self.registry, 'get', side_effect=read):
            self.ui.shop_list.setCurrentItem(items[older['session_id']])
            self.app.processEvents()
        self.assertTrue(switched)
        self.assertEqual(self.ui.current_session_id, newer['session_id'])
        self.assertIs(self.ui.pages.currentWidget(), self.ui.browsers[newer['session_id']])

    def test_current_card_click_switches_to_correct_store(self):
        session = self.registry.create('pinduoduo', '另一家店')
        self.ui.refresh_sessions()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == session['session_id'])
        card = self.ui.shop_list.itemWidget(item)
        card.clicked.emit()
        self.app.processEvents()
        self.assertEqual(self.ui.current_session_id, session['session_id'])
        self.assertIs(self.ui.pages.currentWidget(), self.ui.browsers[session['session_id']])
        self.ui.open_session(self.old['session_id'])
        self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')

    def test_keyboard_arrow_switches_to_adjacent_store(self):
        session = self.registry.create('pinduoduo', '另一家店')
        self.ui.refresh_sessions()
        items = {self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole): i
                 for i in range(self.ui.shop_list.count())}
        before = items[self.old['session_id']]
        after = items[session['session_id']]
        self.assertEqual(abs(after - before), 1)
        self.ui.shop_list.setFocus()
        QTest.keyClick(self.ui.shop_list, Qt.Key.Key_Down if after > before else Qt.Key.Key_Up)
        self.app.processEvents()
        self.assertEqual(self.ui.current_session_id, session['session_id'])
        self.assertIs(self.ui.pages.currentWidget(), self.ui.browsers[session['session_id']])

    def test_mouse_click_switches_to_current_card_store(self):
        session = self.registry.create('pinduoduo', '另一家店')
        self.ui.refresh_sessions()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == session['session_id'])
        card = self.ui.shop_list.itemWidget(item)
        observed = []
        card.clicked.connect(lambda: observed.append('clicked'))
        with patch.object(self.ui, 'open_session', wraps=self.ui.open_session) as opened:
            QTest.mouseClick(card, Qt.MouseButton.LeftButton, pos=card.rect().center())
            self.app.processEvents()
        self.assertEqual(observed, ['clicked'])
        self.assertEqual(self.ui.current_session_id, session['session_id'],
                         f'calls={opened.call_args_list} status={self.ui.status.text()}')
        self.assertIs(self.ui.pages.currentWidget(), self.ui.browsers[session['session_id']])

    def test_mouse_click_on_store_name_selects_its_card(self):
        session = self.registry.create('pinduoduo', '另一家店')
        self.ui.refresh_sessions()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == session['session_id'])
        card = self.ui.shop_list.itemWidget(item)
        label = next(label for label in card.findChildren(_ShopElidedLabel)
                     if label.full_text == '另一家店')
        QTest.mouseClick(label, Qt.MouseButton.LeftButton, pos=label.rect().center())
        self.app.processEvents()
        self.assertEqual(self.ui.current_session_id, session['session_id'])

    def test_mouse_click_on_store_avatar_selects_its_card(self):
        session = self.registry.create('pinduoduo', '另一家店')
        self.ui.refresh_sessions()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == session['session_id'])
        card = self.ui.shop_list.itemWidget(item)
        avatar = card.findChild(QLabel, 'shop-card-avatar')
        self.assertIsNotNone(avatar)
        QTest.mouseClick(avatar, Qt.MouseButton.LeftButton, pos=avatar.rect().center())
        self.app.processEvents()
        self.assertEqual(self.ui.current_session_id, session['session_id'])

    def test_mouse_click_on_rebound_store_name_is_rejected(self):
        session = self.registry.create('pinduoduo', '另一家店')
        self.ui.refresh_sessions()
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == session['session_id'])
        card = self.ui.shop_list.itemWidget(item)
        label = next(label for label in card.findChildren(_ShopElidedLabel)
                     if label.full_text == '另一家店')
        avatar = card.findChild(QLabel, 'shop-card-avatar')
        self.assertIsNotNone(avatar)
        original = self.registry.get
        def read(sid):
            record = original(sid)
            if sid == session['session_id'] and record:
                record['profile_dir'] = 'synthetic-rebound-profile'
            return record
        with patch.object(self.registry, 'get', side_effect=read), \
             patch.object(self.ui, 'open_session') as open_session:
            QTest.mouseClick(label, Qt.MouseButton.LeftButton, pos=label.rect().center())
            QTest.mouseClick(avatar, Qt.MouseButton.LeftButton, pos=avatar.rect().center())
            self.app.processEvents()
        open_session.assert_not_called()
        self.assertEqual(self.ui.current_session_id, self.old['session_id'])
        self.assertIn('刷新列表后重新选择', self.ui.status.text())

    def test_literal_store_name_in_tooltip_survives_switch_and_refresh(self):
        names = ('<b>同前缀</b> &amp; 甲', '<b>同前缀</b> &amp; 乙')
        sessions = [self.registry.create('pinduoduo', name) for name in names]
        for session, name in zip(sessions, names):
            self.ui.open_session(session['session_id'])
            self.ui.refresh_sessions(); self.app.processEvents()
            item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                        if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == session['session_id'])
            card = self.ui.shop_list.itemWidget(item)
            label = next(label for label in card.findChildren(_ShopElidedLabel) if label.full_text == name)
            document = QTextDocument(); document.setHtml(label.toolTip())
            self.assertEqual(document.toPlainText(), name)
            self.assertEqual(label.accessibleName(), name)
            document.setHtml(item.toolTip())
            self.assertIn(name, document.toPlainText())
            self.assertIn(name, item.data(Qt.ItemDataRole.AccessibleTextRole))
            self.assertEqual(self.ui.current_session_id, session['session_id'])
        self.ui.open_session(self.old['session_id'])
        self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')

    def test_reader_failure_is_unknown_and_reopening_rechecks(self):
        with patch('ui.native_reception.auto_reply_platforms', side_effect=ImportError('synthetic')):
            self.assertTrue(self.ui._show_add_shop_sidebar())
            button = self.platform_button('抖音飞鸽')
            self.assertIn('接入能力待核验', button.accessibleName())
            self.assertIn('无法核验', button.toolTip())
            self.assertNotIn('人工接待', button.accessibleName())
            self.ui._close_add_shop_sidebar()
        with patch('ui.native_reception.auto_reply_platforms', return_value={'douyin', 'pinduoduo'}):
            self.assertTrue(self.ui._show_add_shop_sidebar())
            button = self.platform_button('抖音飞鸽')
            # 2026-11-18 文案精简：平台名进按钮文本，accessibleName 不再
            # 拼接接收路径描述（tooltip 承载细节）。
            self.assertEqual(button.accessibleName(), '添加抖音飞鸽店铺')
            self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')

    def test_platform_disabled_after_open_does_not_create_shop(self):
        with patch('ui.native_reception.auto_reply_platforms', return_value={'douyin', 'pinduoduo'}) as supported, \
             patch.object(self.ui, 'create_shop') as create:
            self.assertTrue(self.ui._show_add_shop_sidebar())
            button = self.platform_button('抖音飞鸽')
            self.assertTrue(button.isEnabled())
            supported.return_value = {'pinduoduo'}
            button.click()
            create.assert_not_called()
            self.assertIn('暂不可用', self.ui.add_shop_sidebar_status.text())
            self.assertEqual(self.ui.current_session_id, self.old['session_id'])
            self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')

    def test_stale_platform_button_cannot_create_after_reopening(self):
        self.ui._show_add_shop_sidebar()
        old_button = self.platform_button('抖音飞鸽')
        self.ui._close_add_shop_sidebar()
        self.ui._show_add_shop_sidebar()
        with patch.object(self.ui, 'create_shop') as create:
            old_button.click()
        create.assert_not_called()
        self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.add_shop_sidebar)
        self.assertEqual(self.ui.current_session_id, self.old['session_id'])
        self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')

    def test_closing_during_platform_check_cancels_add(self):
        self.ui._show_add_shop_sidebar()
        def close_during_check():
            self.ui._close_add_shop_sidebar()
            return {'douyin', 'pinduoduo'}
        with patch('ui.native_reception.auto_reply_platforms', side_effect=close_during_check), \
             patch.object(self.ui, 'create_shop') as create:
            self.ui._add_shop_sidebar_select('douyin')
        create.assert_not_called()
        self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.shop_sidebar_list)

    def test_unknown_reader_survives_shop_creation_status(self):
        with patch('ui.native_reception.auto_reply_platforms', side_effect=ImportError('synthetic')), \
             patch.object(self.ui, '_remember_added_platform'):
            self.ui._show_add_shop_sidebar()
            self.platform_button('抖音飞鸽').click()
            self.assertIn('接入能力待核验', self.ui.status.text())
            self.assertNotIn('人工接待', self.ui.status.text())
            self.assertNotIn('即可开启', self.ui.status.text())

    def test_old_dialog_unknown_and_configured_statuses_are_not_overpromised(self):
        from PyQt6.QtWidgets import QDialog
        for platforms, expected in ((None, '接入能力待核验'), ({'douyin'}, '核验登录和接待状态'),
                                    (set(), '未配置消息接入路径')):
            with self.subTest(platforms=platforms):
                dialog = Mock()
                dialog.exec.return_value = QDialog.DialogCode.Accepted
                picker = Mock()
                picker.platform.return_value = 'douyin'
                name = Mock()
                name.text.return_value = ''
                failure = ImportError('synthetic') if platforms is None else None
                with patch.object(self.ui, '_build_add_shop_dialog', return_value=(dialog, picker, name)), \
                     patch.object(self.ui, '_remember_added_platform'), \
                     patch.object(self.ui, 'create_shop', return_value={'platform_name': '抖音', 'platform': 'douyin', 'session_id': self.old['session_id']}), \
                     patch('ui.native_reception.auto_reply_platforms', return_value=platforms, side_effect=failure):
                    self.ui.open_add_shop(platform='douyin')
                self.assertIn(expected, self.ui.status.text())
                self.assertNotIn('即可开启自动回复', self.ui.status.text())

    def test_old_dialog_creation_uncertainty_does_not_claim_failure_or_open_page(self):
        from PyQt6.QtWidgets import QDialog
        for result in (None, {'session_id': 'x', 'platform': 'pinduoduo'}, RuntimeError('after creation')):
            with self.subTest(result=result):
                dialog, picker, name = Mock(), Mock(), Mock()
                dialog.exec.return_value = QDialog.DialogCode.Accepted
                picker.platform.return_value = 'douyin'
                name.text.return_value = ''
                with patch.object(self.ui, '_build_add_shop_dialog', return_value=(dialog, picker, name)), \
                     patch.object(self.ui, 'create_shop', side_effect=result if isinstance(result, Exception) else None,
                                  return_value=result) as create:
                    self.ui.open_add_shop(platform='douyin')
                create.assert_called_once_with('douyin', '')
                self.assertIn('创建结果未确认', self.ui.status.text())
                self.assertNotIn('已打开', self.ui.status.text())
                self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')

    def test_old_dialog_does_not_claim_page_open_when_session_not_displayed(self):
        from PyQt6.QtWidgets import QDialog
        dialog, picker, name = Mock(), Mock(), Mock()
        dialog.exec.return_value = QDialog.DialogCode.Accepted
        picker.platform.return_value = 'douyin'
        name.text.return_value = ''
        session = {'session_id': 'not-open', 'platform': 'douyin', 'platform_name': '抖音'}
        with patch.object(self.ui, '_build_add_shop_dialog', return_value=(dialog, picker, name)), \
             patch.object(self.ui, 'create_shop', return_value=session), \
             patch.object(self.ui, '_remember_added_platform'):
            self.ui.open_add_shop(platform='douyin')
        self.assertIn('接待页面未确认', self.ui.status.text())
        self.assertNotIn('已打开', self.ui.status.text())
        self.assertEqual(self.ui.current_session_id, self.old['session_id'])

    def test_compat_add_creation_exception_requires_list_check(self):
        dialog = Mock()
        with patch.object(self.ui, 'create_shop', side_effect=RuntimeError('after creation')) as create:
            self.ui._add_shop_from_platform(dialog, 'douyin')
        dialog.accept.assert_called_once()
        create.assert_called_once_with('douyin', '')
        self.assertIn('创建结果未确认', self.ui.status.text())
        self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')

    def test_compat_add_checks_that_created_page_is_selected(self):
        dialog = Mock()
        session = {'session_id': 'not-open', 'platform': 'douyin'}
        with patch.object(self.ui, 'create_shop', return_value=session):
            self.ui._add_shop_from_platform(dialog, 'douyin')
        self.assertIn('接待页面未确认', self.ui.status.text())
        self.assertEqual(self.ui.current_session_id, self.old['session_id'])

    def test_reference_order_keeps_names_capabilities_and_selection(self):
        definitions = {
            "extra_b": {"name": "额外 B"},
            "tmall": {"name": "天猫"},
            "taobao": {"name": "淘宝"},
            "extra_a": {"name": "额外 A"},
            "pinduoduo": {"name": "拼多多"},
            "weixin_store": {"name": "视频号"},
            "kuaishou": {"name": "快手"},
            "xiaohongshu": {"name": "小红书"},
            "douyin": {"name": "抖音"},
        }
        with patch.object(self.registry, "platforms", return_value=definitions), \
             patch.object(self.ui, "_add_shop_sidebar_select") as select:
            self.assertTrue(self.ui._show_add_shop_sidebar())
            box = self.ui.add_shop_sidebar_platforms
            # 2026-11-18 每行是 row 容器（按钮 + 可选「待开发」角标）。
            rows = [box.itemAt(i).widget() for i in range(box.count())
                    if box.itemAt(i).widget() is not None]
            buttons = [row.findChild(QPushButton) for row in rows]
            self.assertEqual([button.text() for button in buttons], [
                "抖音飞鸽", "拼多多", "快手", "视频号",
                "淘宝", "天猫", "小红书",
                "额外 B", "额外 A",
            ])
            # 未配置消息接入路径的平台：置灰禁用 + 待开发角标，点击无效。
            # 2026-11-18 接入中集合切换：淘宝/天猫回置灰（延后，聊天页为
            # 千牛桌面本地资源）；快手/小红书放开为待核验（内嵌 H5 实测期）。
            self.assertIn("功能待开发", buttons[4].accessibleName())
            self.assertFalse(buttons[4].isEnabled())
            self.assertFalse(buttons[5].isEnabled())
            self.assertTrue(buttons[2].isEnabled())
            self.assertTrue(buttons[6].isEnabled())
            badges = [row.findChild(QLabel) for row in rows]
            # 2026-11-18 微信小店（视频号）由接入中转为已配置：两者均无
            # 角标，badge 列表不变；接入中集合剩小红书。
            self.assertEqual([badge.text() if badge else None for badge in badges],
                             [None, None, None, None, "待开发", "待开发",
                              None, "待开发", "待开发"])

    def test_custom_douyin_name_keeps_its_label_and_platform_key(self):
        definitions = {"douyin": {"name": "自定义抖音入口"}}
        with patch.object(self.registry, "platforms", return_value=definitions), \
             patch.object(self.ui, "_add_shop_sidebar_select") as select:
            self.assertTrue(self.ui._show_add_shop_sidebar())
            self.platform_button("自定义抖音入口").click()
            select.assert_called_once_with("douyin")

    def test_reference_icon_and_missing_resource_fallback(self):
        from ui.native_reception import _reference_platform_icon
        reference = Path(__file__).resolve().parents[1] / 'resources/onedesk_ref/images_kuaishou.png'
        expected = QIcon(str(reference)).pixmap(32, 32).toImage()
        self.assertFalse(expected.isNull())
        fallback = Mock(return_value=QIcon())
        actual = _reference_platform_icon('kuaishou', fallback).pixmap(32, 32).toImage()
        self.assertEqual(actual, expected)
        fallback.assert_not_called()
        self.assertEqual(self.ui._shop_icon('kuaishou').pixmap(32, 32).toImage(), expected)
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.GlobalColor.red)
        fallback = Mock(return_value=QIcon(pixmap))
        with patch('utils.runtime_path.get_resource_path', return_value=Path(self.folder.name) / 'missing.png'):
            actual = _reference_platform_icon('kuaishou', fallback).pixmap(32, 32).toImage()
        fallback.assert_called_once()
        self.assertEqual(actual.pixelColor(16, 16).name(), '#ff0000')

    def test_reference_order_skips_missing_and_appends_extra_in_registry_order(self):
        definitions = {
            "extra_b": {"name": "额外 B"},
            "xiaohongshu": {"name": "小红书"},
            "extra_a": {"name": "额外 A"},
            "taobao": {"name": "淘宝"},
        }
        with patch.object(self.registry, "platforms", return_value=definitions):
            self.assertTrue(self.ui._show_add_shop_sidebar())
            box = self.ui.add_shop_sidebar_platforms
            labels = [box.itemAt(i).widget().findChild(QPushButton).text()
                      for i in range(box.count())
                      if box.itemAt(i).widget() is not None]
            self.assertEqual(labels, ["淘宝", "小红书", "额外 B", "额外 A"])

    def test_onedesk_platform_entries_and_icon_size(self):
        definitions = {
            "jd": {"name": "京东"},
            "douyin": {"name": "抖音"},
            "pinduoduo": {"name": "拼多多"},
            "kuaishou": {"name": "快手"},
            "weixin_store": {"name": "视频号"},
            "taobao": {"name": "淘宝"},
            "tmall": {"name": "天猫"},
            "xiaohongshu": {"name": "小红书"},
        }
        with patch.object(self.registry, "platforms", return_value=definitions), \
             patch.object(self.ui, "_add_shop_sidebar_select"):
            self.assertTrue(self.ui._show_add_shop_sidebar())
            box = self.ui.add_shop_sidebar_platforms
            buttons = [box.itemAt(i).widget().findChild(QPushButton)
                       for i in range(box.count())
                       if box.itemAt(i).widget() is not None]
            # OneDesk 的 8 个入口顺序：京东为最后一项且禁用。
            self.assertEqual([button.text() for button in buttons], [
                "抖音飞鸽", "拼多多", "快手", "视频号", "淘宝", "天猫", "小红书", "京东",
            ])
            self.assertFalse(buttons[-1].isEnabled())
            self.assertTrue(all(button.iconSize().width() == 28
                                and button.iconSize().height() == 28 for button in buttons))

    def test_long_platform_names_remain_reachable_and_identity_is_preserved(self):
        prefix = "相同平台名称" * 9
        names = (prefix + "甲", prefix + "乙")
        definitions = {"web_a": {"name": names[0]}, "web_b": {"name": names[1]}}
        with patch.object(self.registry, "platforms", return_value=definitions), \
             patch('ui.native_reception.auto_reply_platforms', return_value={"web_a", "web_b"}), \
             patch.object(self.ui, "_add_shop_sidebar_select") as select:
            current = self.ui.current_session_id
            page = self.ui.pages.currentWidget()
            self.assertTrue(self.ui._show_add_shop_sidebar())
            self.app.processEvents()
            scroll = self.ui.add_shop_sidebar_scroll
            buttons = [self.platform_button(name) for name in names]
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            self.assertLessEqual(scroll.widget().width(), scroll.viewport().width())
            shown = []
            for button, name in zip(buttons, names):
                scroll.ensureWidgetVisible(button)
                self.app.processEvents()
                self.assertLessEqual(button.width(), scroll.viewport().width())
                self.assertIn(name, button.accessibleName())
                self.assertIn(name, button.toolTip())
                option = QStyleOptionButton()
                button.initStyleOption(option)
                label = button._visible_text(option)
                self.assertIn("…", label)
                shown.append(label)
            self.assertNotEqual(shown[0], shown[1])
            buttons[0].click()
            buttons[1].setFocus()
            QTest.keyClick(buttons[1], Qt.Key.Key_Return)
            self.assertEqual([call.args[0] for call in select.call_args_list], ["web_a", "web_b"])
            self.assertEqual(self.ui.current_session_id, current)
            self.assertIs(self.ui.pages.currentWidget(), page)
            self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送的回复")

    def test_long_platform_buttons_follow_newly_selected_shop(self):
        second = self.registry.create("douyin", "另一家模拟店")
        self.ui.open_session(second["session_id"])
        name = "相同平台名称" * 9 + "乙"
        with patch.object(self.registry, "platforms", return_value={"web_b": {"name": name}}), \
             patch('ui.native_reception.auto_reply_platforms', return_value={"web_b"}), \
             patch.object(self.ui, "_add_shop_sidebar_select") as select:
            page = self.ui.pages.currentWidget()
            self.assertTrue(self.ui._show_add_shop_sidebar())
            self.app.processEvents()
            self.platform_button(name).click()
            select.assert_called_once_with("web_b")
            self.assertEqual(self.ui.current_session_id, second["session_id"])
            self.assertIs(self.ui.pages.currentWidget(), page)

    def test_open_and_cancel_preserve_page_drafts_and_registry(self):
        page = self.ui.pages.currentWidget()
        before = self.registry.path.read_bytes()
        with patch.object(self.ui, "create_shop") as create:
            QTest.mouseClick(self.ui.add_shop_button, Qt.MouseButton.LeftButton)
            self.app.processEvents()
            self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.add_shop_sidebar)
            self.assertIs(self.ui.pages.currentWidget(), page)
            self.assertEqual(self.ui.current_session_id, self.old["session_id"])
            self.ui.add_shop_sidebar_note.setText("临时备注")
            self.ui.add_shop_sidebar_close.click()
            self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.shop_sidebar_list)
            create.assert_not_called()
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertEqual(self.ui.source_text.toPlainText(), "人工问题草稿")
        self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送的回复")

    def test_add_heading_and_close_stay_centered_and_accessible(self):
        for width, height in ((1100, 720), (650, 420)):
            self.ui.resize(width, height)
            self.ui._show_add_shop_sidebar()
            self.app.processEvents()
            panel = self.ui.add_shop_sidebar
            title = panel.findChild(QLabel, "addShopSidebarTitle")
            subtitle = panel.findChild(QLabel, "addShopSidebarSubtitle")
            close = self.ui.add_shop_sidebar_close
            self.assertIsNotNone(title)
            self.assertIsNotNone(subtitle)
            self.assertTrue(title.isVisible())
            self.assertTrue(close.isVisible())
            self.assertEqual(close.text(), "×")
            self.assertEqual(close.accessibleName(), "返回店铺列表")
            self.assertIn("不创建", close.toolTip())
            self.assertTrue(title.alignment() & Qt.AlignmentFlag.AlignHCenter)
            self.assertTrue(subtitle.alignment() & Qt.AlignmentFlag.AlignHCenter)
            self.assertLessEqual(abs(title.geometry().center().x() - panel.rect().center().x()), 1)
            self.assertLess(title.geometry().right(), close.geometry().left())
            self.assertTrue(panel.rect().contains(close.geometry()))
            self.ui._close_add_shop_sidebar()

    def test_small_window_keeps_platform_options_reachable_with_failure_notice(self):
        self.ui.resize(650, 420)
        self.ui._show_add_shop_sidebar()
        self.ui.add_shop_sidebar_status.setText('店铺创建结果未确认，请返回店铺列表核对后再试。')
        self.app.processEvents()
        panel = self.ui.add_shop_sidebar
        scroll = self.ui.add_shop_sidebar_scroll
        status = self.ui.add_shop_sidebar_status
        self.assertGreaterEqual(scroll.viewport().height(), 64)
        self.assertTrue(panel.rect().contains(status.geometry()))
        self.assertGreaterEqual(status.height(), status.heightForWidth(status.width()))
        last = self.ui.add_shop_sidebar_platforms.itemAt(self.ui.add_shop_sidebar_platforms.count() - 2).widget()
        scroll.ensureWidgetVisible(last)
        self.app.processEvents()
        bottom = last.mapTo(scroll.viewport(), last.rect().bottomLeft()).y()
        self.assertLess(bottom, scroll.viewport().height())
        self.assertEqual(self.ui.draft_text.toPlainText(), '尚未发送的回复')

    def test_platform_rows_fill_width_with_full_names(self):
        # 2026-11-18 对齐参考设计：按钮全宽左对齐显示完整平台名（不再
        # 240px 居中窄卡——那会把名字截成"抖..鸽"），行距保持 12px。
        # 面板宽度是响应式的（_update_shops_pane_width：窗口 >=1200 时
        # 280、>=980 时 236、否则 220），因此按面板实际宽度断言填充。
        self.ui._show_add_shop_sidebar()
        self.app.processEvents()
        button = self.platform_button('抖音飞鸽')
        content = self.ui.add_shop_sidebar_scroll.widget()
        self.assertGreater(button.width(), self.ui.add_shop_sidebar.width() - 44)
        self.assertLessEqual(button.width(), content.rect().width())
        next_button = self.platform_button('拼多多')
        # geometry 各自相对 row 容器——统一映射到内容区坐标比较行距。
        button_top = button.mapTo(content, QPoint(0, 0)).y()
        next_top = next_button.mapTo(content, QPoint(0, 0)).y()
        self.assertGreaterEqual(next_top - button_top, 70)
        scroll = self.ui.add_shop_sidebar_scroll
        scroll.setFixedWidth(190)
        self.app.processEvents()
        self.assertLessEqual(button.width(), scroll.viewport().width())

    def test_close_keyboard_returns_without_creating(self):
        self.ui._show_add_shop_sidebar()
        self.ui.add_shop_sidebar_note.setText("临时备注")
        close = self.ui.add_shop_sidebar_close
        close.setFocus()
        self.app.processEvents()
        self.assertTrue(close.hasFocus())
        with patch.object(self.ui, "create_shop") as create:
            QTest.keyClick(close, Qt.Key.Key_Space)
            self.app.processEvents()
            create.assert_not_called()
        self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.shop_sidebar_list)
        self.assertEqual(self.ui.current_session_id, self.old["session_id"])
        self.assertEqual(self.ui.source_text.toPlainText(), "人工问题草稿")
        self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送的回复")

    def test_close_is_disabled_and_cannot_reenter_during_creation(self):
        self.ui._show_add_shop_sidebar()
        close = self.ui.add_shop_sidebar_close
        button = self.platform_button("抖音飞鸽")
        def create_once(platform, note):
            self.assertFalse(close.isEnabled())
            close.click()
            self.ui._close_add_shop_sidebar()
            self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.add_shop_sidebar)
            button.click()
            return {"session_id": "test-session", "platform": platform, "platform_name": "抖音"}
        with patch.object(self.ui, "create_shop", side_effect=create_once) as create, \
                patch.object(self.ui, "_remember_added_platform"):
            button.click()
        create.assert_called_once_with("douyin", "")
        self.assertTrue(close.isEnabled())
        self.assertEqual(self.ui.source_text.toPlainText(), "人工问题草稿")
        self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送的回复")

    def test_select_platform_creates_once_and_keeps_old_draft(self):
        self.ui._show_add_shop_sidebar()
        self.ui.add_shop_sidebar_note.setText("  新店备注  ")
        with patch.object(self.ui, "_remember_added_platform") as remember:
            self.platform_button("抖音飞鸽").click()
        remember.assert_called_once_with("douyin")
        sessions = self.registry.list_sessions()
        self.assertEqual(len(sessions), 2)
        created = next(s for s in sessions if s["session_id"] != self.old["session_id"])
        self.assertEqual(created["platform"], "douyin")
        self.assertEqual(created["display_name"], "新店备注")
        self.assertEqual(self.ui.current_session_id, created["session_id"])
        self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.shop_sidebar_list)
        self.ui.open_session(self.old["session_id"])
        self.assertEqual(self.ui.source_text.toPlainText(), "人工问题草稿")
        self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送的回复")

    def test_partial_failure_is_not_retried_by_repeated_click(self):
        self.ui._show_add_shop_sidebar()
        button = self.platform_button("抖音飞鸽")
        self.ui.add_shop_sidebar_note.setText("保留备注")
        with patch.object(self.ui, "create_shop", side_effect=RuntimeError("unknown outcome")) as create:
            button.click()
            button.click()
            create.assert_called_once_with("douyin", "保留备注")
        self.assertFalse(button.isEnabled())
        self.assertIn("未确认", self.ui.add_shop_sidebar_status.text())
        self.assertEqual(self.ui.add_shop_sidebar_note.text(), "保留备注")
        self.assertTrue(self.ui.add_shop_sidebar_close.isEnabled())

    def test_reentrant_platform_click_does_not_create_twice(self):
        self.ui._show_add_shop_sidebar()
        button = self.platform_button("抖音飞鸽")
        def create_once(platform, note):
            button.click()
            return {"session_id": "test-session", "platform": platform, "platform_name": "抖音"}
        with patch.object(self.ui, "create_shop", side_effect=create_once) as create, \
                patch.object(self.ui, "_remember_added_platform"):
            button.click()
        create.assert_called_once_with("douyin", "")

    def test_remember_failure_does_not_repeat_successful_creation(self):
        self.ui._show_add_shop_sidebar()
        result = {"session_id": "created", "platform": "douyin", "platform_name": "抖音"}
        with patch.object(self.ui, "create_shop", return_value=result) as create, \
                patch.object(self.ui, "_remember_added_platform", side_effect=RuntimeError("settings failed")):
            self.ui._add_shop_sidebar_select("douyin")
            self.ui._add_shop_sidebar_select("douyin")
        create.assert_called_once_with("douyin", "")
        self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.shop_sidebar_list)

    def test_post_creation_presentation_failure_locks_same_attempt(self):
        self.ui._show_add_shop_sidebar()
        result = {"session_id": "created", "platform": "douyin", "platform_name": "抖音"}
        with patch.object(self.ui, "create_shop", return_value=result) as create, \
                patch.object(self.ui, "_remember_added_platform"), \
                patch.object(self.ui.shop_sidebar_stack, "setCurrentWidget", side_effect=RuntimeError("view failed")):
            self.ui._add_shop_sidebar_select("douyin")
            self.ui._add_shop_sidebar_select("douyin")
        create.assert_called_once_with("douyin", "")
        self.assertIn("已创建", self.ui.add_shop_sidebar_status.text())
        self.assertFalse(self.platform_button("抖音飞鸽").isEnabled())

    def test_created_record_without_open_page_is_reported_unverified(self):
        self.ui._show_add_shop_sidebar()
        old_page = self.ui.pages.currentWidget()
        def create_record_only(platform, note):
            return self.registry.create(platform, note)
        with patch.object(self.ui, "create_shop", side_effect=create_record_only) as create, \
                patch.object(self.ui, "_remember_added_platform"):
            self.ui._add_shop_sidebar_select("douyin")
            self.ui._add_shop_sidebar_select("douyin")
        create.assert_called_once_with("douyin", "")
        self.assertIs(self.ui.pages.currentWidget(), old_page)
        self.assertIn("接待页面未确认", self.ui.status.text())
        self.assertNotIn("已请求打开", self.ui.status.text())

    def test_open_when_shops_collapsed_restores_sidebar(self):
        self.ui.shops_button.setChecked(False)
        self.assertTrue(self.ui.shops_panel.isHidden())
        self.ui._show_add_shop_sidebar()
        self.assertFalse(self.ui.shops_panel.isHidden())
        self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.add_shop_sidebar)
        self.assertEqual(self.ui.current_session_id, self.old["session_id"])
        self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送的回复")

    def test_narrow_window_keeps_platforms_and_manual_scope_reachable(self):
        self.ui.resize(650, 420)
        self.ui._show_add_shop_sidebar()
        self.app.processEvents()
        scroll = self.ui.add_shop_sidebar.findChild(QScrollArea)
        button = self.platform_button("快手")
        # 2026-11-18 快语（快手）已完成接入（_READER_FILES 注册，真机验证
        # 通过）：平台转已配置态（可点、无待核验后缀）；淘宝/天猫延后置灰。
        self.assertEqual(button.accessibleName(), "添加快手店铺")
        self.assertTrue(button.isEnabled())
        self.assertFalse(self.platform_button("淘宝").isEnabled())
        scroll.ensureWidgetVisible(button)
        self.app.processEvents()
        self.assertTrue(button.isVisible())
        self.assertGreaterEqual(button.height(), 62)
        self.assertTrue(self.ui.add_shop_sidebar_close.isVisible())
        self.assertEqual(self.ui.current_session_id, self.old["session_id"])
        self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送的回复")

    def test_reopening_chooser_returns_to_primary_platforms_without_changing_drafts(self):
        self.ui.resize(650, 420)
        before = self.registry.path.read_bytes()
        with patch.object(self.ui, "create_shop") as create:
            self.ui._show_add_shop_sidebar()
            self.app.processEvents()
            scroll = self.ui.add_shop_sidebar_scroll
            bar = scroll.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum())
            self.app.processEvents()
            previous = bar.value()
            self.assertGreater(previous, 0)

            # Calling the entry again while it is already open does not erase
            # the operator's place or their draft note.
            self.ui.add_shop_sidebar_note.setText("暂存备注")
            self.assertTrue(self.ui._show_add_shop_sidebar())
            self.assertEqual(bar.value(), previous)
            self.assertEqual(self.ui.add_shop_sidebar_note.text(), "暂存备注")

            # Close and reopen using the keyboard, then allow pending Qt layout
            # events to run before asserting that primary platforms are visible.
            self.ui.add_shop_sidebar_close.setFocus()
            QTest.keyClick(self.ui.add_shop_sidebar_close, Qt.Key.Key_Space)
            self.app.processEvents()
            self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.shop_sidebar_list)
            self.ui.add_shop_button.setFocus()
            QTest.keyClick(self.ui.add_shop_button, Qt.Key.Key_Space)
            self.app.processEvents()
            self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.add_shop_sidebar)
            self.assertEqual(bar.value(), 0)
            for label in ("抖音飞鸽", "拼多多"):
                button = self.platform_button(label)
                rect = button.rect().translated(button.mapTo(scroll.viewport(), button.rect().topLeft()))
                self.assertTrue(scroll.viewport().rect().contains(rect), label)
            create.assert_not_called()
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertEqual(self.ui.current_session_id, self.old["session_id"])
        self.assertEqual(self.ui.source_text.toPlainText(), "人工问题草稿")
        self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送的回复")

    def test_manager_add_routes_same_host_to_sidebar_without_creating(self):
        manager = ReceptionShopManagerUI(self.ui)
        stack = QStackedWidget()
        stack.addWidget(self.ui)
        stack.addWidget(manager)
        stack.setCurrentWidget(manager)
        manager.activate_reception.connect(lambda: stack.setCurrentWidget(self.ui))
        try:
            with patch.object(self.ui, "create_shop") as create:
                manager._add_shop()
                self.assertIs(stack.currentWidget(), self.ui)
                self.assertIs(self.ui.shop_sidebar_stack.currentWidget(), self.ui.add_shop_sidebar)
                self.assertEqual(self.ui.current_session_id, self.old["session_id"])
                self.assertEqual(self.ui.draft_text.toPlainText(), "尚未发送的回复")
                create.assert_not_called()
        finally:
            stack.removeWidget(self.ui)
            self.ui.setParent(None)
            stack.close()
            manager.deleteLater()

    def test_manager_add_does_not_navigate_when_sidebar_unavailable(self):
        manager = ReceptionShopManagerUI(self.ui)
        requests = []
        manager.activate_reception.connect(lambda: requests.append(True))
        try:
            with patch.object(self.ui, "_show_add_shop_sidebar", return_value=False), \
                    patch.object(self.ui, "create_shop") as create:
                manager._add_shop()
                self.assertFalse(requests)
                create.assert_not_called()
                self.assertIn("暂不可用", manager.status_label.text())
        finally:
            manager.close()
            manager.deleteLater()


if __name__ == "__main__":
    unittest.main()
