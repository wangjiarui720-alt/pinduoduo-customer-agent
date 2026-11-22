import os
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QIcon, QPixmap
from PyQt6.QtWidgets import QApplication, QListWidget, QListWidgetItem, QWidget
from ui.native_reception import NativeReceptionUI, _ShopAvatarLabel, _set_sidebar_avatar_accessibility


class SidebarAvatarReentryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_avatar_accessibility_preserves_store_status_without_duplicate_suffix(self):
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.AccessibleTextRole, '示例店 · 已登录')
        image = QPixmap(5, 5)
        image.fill(Qt.GlobalColor.red)
        _set_sidebar_avatar_accessibility(item, None)
        self.assertEqual(item.data(Qt.ItemDataRole.AccessibleTextRole), '示例店 · 已登录 · 头像占位')
        _set_sidebar_avatar_accessibility(item, image)
        _set_sidebar_avatar_accessibility(item, image)
        self.assertEqual(item.data(Qt.ItemDataRole.AccessibleTextRole), '示例店 · 已登录 · 头像图片已载入')

    def test_logo_change_during_refresh_does_not_show_old_image(self):
        host = QWidget()
        self.addCleanup(host.close)
        host._disposed = False
        host._shop_list_read_failed = False
        host._avatar_dirty_sids = {'store'}
        host._avatar_dirty_keys = set()
        host._avatar_dirty_retry_used = False
        host._schedule_refresh = Mock()
        host.shop_list = QListWidget(host)
        item = QListWidgetItem(host.shop_list)
        item.setData(Qt.ItemDataRole.UserRole, 'store')
        card = QWidget()
        host.shop_list.setItemWidget(item, card)
        card._management_capture = lambda: 'scope'
        card._management_current = lambda scope: scope == 'scope'
        previous = QPixmap(5, 5)
        previous.fill(Qt.GlobalColor.green)
        label = _ShopAvatarLabel(QIcon(), '示例店', previous, card)
        record = {'session_id': 'store', 'platform': 'douyin'}
        host.registry = Mock()
        host.registry.get.return_value = record
        current_url = ['old-logo']
        host._avatar_url_for = lambda _record: current_url[0]
        pixmap = QPixmap(5, 5)
        pixmap.fill(Qt.GlobalColor.red)
        def load(*_args, **_kwargs):
            current_url[0] = 'new-logo'
            return pixmap
        host._avatar_pixmap_for = load
        NativeReceptionUI._refresh_dirty_shop_avatars(host)
        self.assertIsNone(label._avatar_source)
        self.assertEqual(item.data(Qt.ItemDataRole.AccessibleTextRole), '头像占位')
        host._schedule_refresh.assert_called_once()
        host._avatar_pixmap_for = lambda *_args, **_kwargs: pixmap
        with patch('ui.native_reception._sidebar_avatar_bound') as diagnostic:
            NativeReceptionUI._refresh_dirty_shop_avatars(host)
            diagnostic.assert_called_once_with('douyin')
        self.assertIs(label._avatar_source, pixmap)
        self.assertEqual(item.data(Qt.ItemDataRole.AccessibleTextRole), '头像图片已载入')

    def test_changed_logo_with_fetch_failure_hides_previous_image(self):
        host = QWidget()
        self.addCleanup(host.close)
        host._disposed = False
        host._shop_list_read_failed = False
        host._avatar_dirty_sids = {'store'}
        host._avatar_dirty_keys = set()
        host._avatar_dirty_retry_used = False
        host._schedule_refresh = Mock()
        host.shop_list = QListWidget(host)
        item = QListWidgetItem(host.shop_list)
        item.setData(Qt.ItemDataRole.UserRole, 'store')
        card = QWidget()
        host.shop_list.setItemWidget(item, card)
        card._management_capture = lambda: 'scope'
        card._management_current = lambda scope: scope == 'scope'
        card._avatar_key = 'douyin:old-logo'
        previous = QPixmap(5, 5)
        previous.fill(Qt.GlobalColor.green)
        label = _ShopAvatarLabel(QIcon(), '示例店', previous, card)
        host.registry = Mock()
        host.registry.get.return_value = {'session_id': 'store', 'platform': 'douyin'}
        host._avatar_url_for = lambda _record: 'new-logo'
        host._avatar_pixmap_for = Mock(side_effect=RuntimeError('fetch unavailable'))
        NativeReceptionUI._refresh_dirty_shop_avatars(host)
        self.assertIsNone(label._avatar_source)
        host._schedule_refresh.assert_called_once()

    def test_identity_change_during_paint_clears_only_the_stale_image(self):
        host = QWidget()
        self.addCleanup(host.close)
        host._disposed = False
        host._shop_list_read_failed = False
        host._avatar_dirty_sids = {'store'}
        host._avatar_dirty_keys = set()
        host._avatar_dirty_retry_used = False
        host._schedule_refresh = Mock()
        host.shop_list = QListWidget(host)
        item = QListWidgetItem(host.shop_list)
        item.setData(Qt.ItemDataRole.UserRole, 'store')
        card = QWidget()
        host.shop_list.setItemWidget(item, card)
        scope = ['old']
        card._management_capture = lambda: scope[0]
        card._management_current = lambda captured: captured == scope[0]
        card._avatar_key = 'douyin:logo'
        label = _ShopAvatarLabel(QIcon(), '示例店', None, card)
        host.registry = Mock()
        host.registry.get.return_value = {'session_id': 'store', 'platform': 'douyin'}
        host._avatar_url_for = lambda _record: 'logo'
        image = QPixmap(5, 5)
        image.fill(Qt.GlobalColor.red)
        host._avatar_pixmap_for = lambda *_args, **_kwargs: image
        original = label.set_avatar_source
        def change_identity(value):
            original(value)
            if value is image:
                scope[0] = 'new'
        label.set_avatar_source = change_identity
        with patch('ui.native_reception._sidebar_avatar_bound') as diagnostic:
            NativeReceptionUI._refresh_dirty_shop_avatars(host)
            diagnostic.assert_not_called()
        self.assertIsNone(label._avatar_source)
        self.assertEqual(item.data(Qt.ItemDataRole.AccessibleTextRole), '头像占位')
        host._schedule_refresh.assert_called_once()

    def test_identity_change_during_paint_keeps_newer_image(self):
        host = QWidget()
        self.addCleanup(host.close)
        host._disposed = False
        host._shop_list_read_failed = False
        host._avatar_dirty_sids = {'store'}
        host._avatar_dirty_keys = set()
        host._avatar_dirty_retry_used = False
        host._schedule_refresh = Mock()
        host.shop_list = QListWidget(host)
        item = QListWidgetItem(host.shop_list)
        item.setData(Qt.ItemDataRole.UserRole, 'store')
        card = QWidget()
        host.shop_list.setItemWidget(item, card)
        scope = ['old']
        card._management_capture = lambda: scope[0]
        card._management_current = lambda captured: captured == scope[0]
        card._avatar_key = 'douyin:logo'
        label = _ShopAvatarLabel(QIcon(), '示例店', None, card)
        host.registry = Mock()
        host.registry.get.return_value = {'session_id': 'store', 'platform': 'douyin'}
        host._avatar_url_for = lambda _record: 'logo'
        old_image, new_image = QPixmap(5, 5), QPixmap(5, 5)
        old_image.fill(Qt.GlobalColor.red)
        new_image.fill(Qt.GlobalColor.blue)
        host._avatar_pixmap_for = lambda *_args, **_kwargs: old_image
        original = label.set_avatar_source
        def replace_identity(value):
            original(value)
            if value is old_image:
                scope[0] = 'new'
                original(new_image)
        label.set_avatar_source = replace_identity
        with patch('ui.native_reception._sidebar_avatar_bound') as diagnostic:
            NativeReceptionUI._refresh_dirty_shop_avatars(host)
            diagnostic.assert_not_called()
        self.assertIs(label._avatar_source, new_image)
        host._schedule_refresh.assert_called_once()

