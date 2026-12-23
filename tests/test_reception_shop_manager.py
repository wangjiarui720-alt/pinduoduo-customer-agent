import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt, QPoint, QTimer, QSignalBlocker
from PyQt6.QtGui import QFont
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton, QLabel, QCheckBox

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.reception_shop_manager import ReceptionShopManagerUI, _confirm_delete, _ElidingLabel
from ui.onedesk_theme import SIZE_CAPTION
from tests.manager_policy_test_helpers import pump_policy_inputs


class FakeBrowser:
    def __init__(self, session):
        self.session = session
        self.current_route_kind = "chat_url"
        self.login_calls = 0

    def login(self):
        self.login_calls += 1
        self.current_route_kind = "login"


class FakeNativeHost:
    def __init__(self, registry):
        self.registry = registry
        self.browsers = {}
        self.page_states = {}
        self.account_states = {}
        self.current_session_id = ""
        self.pages = SimpleNamespace(currentWidget=lambda: self.browsers.get(self.current_session_id))
        self._deleting_sessions = set()
        self._shop_switch_faulted = False
        self.navigation_calls = []
        self.open_calls = []
        self.add_calls = 0
        self.refresh_calls = 0
        self.fail_open = False
        self.create_on_add = False
        self.dispose = Mock()

    def open_session(self, sid):
        self.open_calls.append(sid)
        if self.fail_open:
            return
        session = self.registry.get(sid)
        if session is None:
            return
        self.current_session_id = sid
        self.browsers.setdefault(sid, FakeBrowser(session))
        self.page_states[sid] = ("ready", "synthetic page")

    def open_add_shop(self):
        self.add_calls += 1
        if self.create_on_add:
            session = self.registry.create("douyin", "Added shop")
            self.open_session(session["session_id"])

    def refresh_sessions(self):
        self.refresh_calls += 1

    def _navigate_platform(self, action, context_guard=None):
        if context_guard is not None and context_guard() is not True:
            return "NOT_REQUESTED"
        self.navigation_calls.append((self.current_session_id, action))
        if action == "login":
            self.browsers[self.current_session_id].login()
        return "REQUESTED"


class ReceptionShopManagerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        pump_policy_inputs(self, self.app)
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.a = self.registry.create("pinduoduo", "Store A")
        self.b = self.registry.create("douyin", "Store B")
        self.registry.set_reply_policy(self.a["session_id"], ai_enabled=True, auto_reply_enabled=True)
        self.registry.set_reply_policy(self.b["session_id"], ai_enabled=False, auto_reply_enabled=False)
        self.registry.bind_verified_identity(self.a["session_id"], {
            "success": True, "platform": "pinduoduo", "shop_id": "official-A", "user_id": "operator-A",
        })
        self.host = FakeNativeHost(self.registry)
        self.before = self.registry.path.read_bytes()
        self.ui = ReceptionShopManagerUI(self.host)
        self.activated = []
        self.ui.activate_reception.connect(lambda: self.activated.append(True))

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()
        # Some UI tests reuse this case as a fixture and call tearDown()
        # directly, outside unittest's normal cleanup phase.
        self.doCleanups()

    def row(self, sid):
        return next(index for index in range(self.ui.table.rowCount())
                    if self.ui.table.item(index, 0).data(Qt.ItemDataRole.UserRole) == sid)

    def test_reference_platform_icons_preserve_row_identity_and_checkbox(self):
        for session in (self.a, self.b):
            item = self.ui.table.item(self.row(session["session_id"]), 0)
            self.assertFalse(item.icon().isNull())
            self.assertEqual(item.data(Qt.ItemDataRole.UserRole), session["session_id"])
            self.assertTrue(item.flags() & Qt.ItemFlag.ItemIsUserCheckable)
        self.assertFalse(self.ui.table.showGrid())
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def choose(self, sid):
        self.ui.table.selectRow(self.row(sid))

    def test_reconciliation_uses_the_displayed_shop_identity_and_preserves_reception(self):
        first, second = self.a["session_id"], self.b["session_id"]
        self.host.open_session(second)
        self.host.open_calls.clear()
        requests = []
        self.ui.store_reconciliation_requested.connect(lambda scope, guard: requests.append((scope, guard)))
        self.choose(second)
        self.assertFalse(self.ui.reconciliation_button.isEnabled())
        self.choose(first)
        self.assertTrue(self.ui.reconciliation_button.isEnabled())
        self.assertIn("所选店铺", self.ui.reconciliation_button.accessibleDescription())
        self.ui.reconciliation_button.click()
        scope, guard = requests[0]
        self.assertEqual(scope.shop, ("pinduoduo", "official-A"))
        self.assertIsNone(scope.operator_id)
        self.assertTrue(guard())

        original = self.registry.get
        with patch.object(self.registry, "get", side_effect=lambda sid: (
                dict(original(first), shop_id="different-shop") if sid == first else original(sid))):
            self.assertFalse(guard())
            self.ui.reconciliation_button.click()
            self.assertEqual(len(requests), 1)
            self.assertIn("身份", self.ui.status_label.text())
        self.choose(second)
        self.choose(first)
        self.assertFalse(guard())
        self.assertEqual(self.host.current_session_id, second)
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_reload_failed_page_targets_only_the_selected_owned_browser(self):
        from ui.native_reception import NativeReceptionUI

        first, failed = self.a['session_id'], self.b['session_id']
        self.host.open_session(first)
        self.host.open_session(failed)
        self.host.page_states[failed] = ('error', 'synthetic failed page')
        self.host._shop_context_blocked = lambda: False
        self.host.reload_page = lambda context_guard: NativeReceptionUI.reload_page(self.host, context_guard)
        self.host.browsers[first].reload = Mock()
        self.host.browsers[failed].reload = Mock()
        self.ui.refresh_sessions()
        self.choose(first)
        self.assertTrue(self.ui.reload_button.isHidden())
        self.choose(failed)
        self.assertFalse(self.ui.reload_button.isHidden())
        self.assertTrue(self.ui.reload_button.isEnabled())

        def select_owned(sid, *, guard):
            self.assertTrue(guard())
            self.host.current_session_id = sid

        with patch.object(self.host, 'open_session', side_effect=select_owned):
            self.ui.reload_button.click()
        self.host.browsers[first].reload.assert_not_called()
        self.host.browsers[failed].reload.assert_called_once_with()
        self.assertEqual(self.activated, [True])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

        self.host.page_states[failed] = ('ready', 'synthetic recovered page')
        self.ui.refresh_sessions()
        self.assertTrue(self.ui.reload_button.isHidden())

    def test_loading_page_can_reload_only_after_confirmed_idle_startup_timeout(self):
        from ui.native_reception import NativeReceptionUI

        sid = self.b['session_id']
        self.host.open_session(sid)
        self.host.browsers[sid].current_route_kind = 'chat_url'
        self.host.page_states[sid] = ('loading', 'synthetic loading page')
        self.host.reload_page = Mock()
        self.host.fleet = Mock()
        self.host._fleet_store_text = NativeReceptionUI._fleet_store_text
        self.host.store_runtime = Mock()
        fleet = dict(enabled=False, requested=False, desired=False, reconnecting=False,
                     stop_unverified=False, dispatch_pending=False, phase='OFF', ready=False, reason='NOT_ENABLED',
                     recovery_phase='BLOCKED', recovery_reason='STARTUP_WAIT_RETRY')
        runtime = dict(enabled=False, in_flight=False, focus_pending=False, source_started=False, queued=0)
        self.host.fleet.store_metadata.return_value = fleet
        self.host.fleet.metadata.return_value = {"total": 2, "ready": 0, "preparing": 0, "reconnecting": 0}
        self.host.store_runtime.metadata.return_value = runtime
        with patch.object(self.host, '_receive_display_text', create=True,
                          side_effect=lambda _sid, summary, **_: summary), patch.object(
                              self.host, '_preserve_delivery_status', create=True, return_value=False):
            for page, account, detail in (
                    ('error', 'unverified', '接待页加载失败'),
                    ('ready', 'verified', '接待页已加载，接待仍未启动'),
                    ('ready', 'unverified', '当前账号尚未核验'),
                    ('ready', 'mismatch', '请核对登录账号')):
                with (self.subTest(page=page, account=account),
                      patch.dict(self.host.page_states, {sid: (page, '')}),
                      patch.dict(self.host.account_states, {sid: account})):
                    self.assertIn(detail, self.ui._row_reception_text(sid, fleet))
        self.assertIs(self.ui._reloadable_browser(sid), self.host.browsers[sid])
        for field in ('requested', 'desired', 'stop_unverified', 'dispatch_pending'):
            with self.subTest(field=field), patch.dict(fleet, {field: True}):
                self.assertIsNone(self.ui._reloadable_browser(sid))
        with patch.dict(runtime, {'queued': 1}):
            self.assertIsNone(self.ui._reloadable_browser(sid))
        self.host.browsers[sid].current_route_kind = 'login'
        self.assertIsNone(self.ui._reloadable_browser(sid))
        self.host.browsers[sid].current_route_kind = 'chat_url'
        no_runtime = dict(enabled=False, phase='OFF', reason='NOT_ENABLED', ready=False, can_send=False)
        self.host.store_runtime.metadata.return_value = no_runtime
        self.assertIs(self.ui._reloadable_browser(sid), self.host.browsers[sid])
        with patch.dict(no_runtime, {'in_flight': True}):
            self.assertIsNone(self.ui._reloadable_browser(sid))
        self.ui.refresh_sessions()
        self.choose(sid)
        self.assertTrue(self.ui.reload_button.isEnabled(), self.ui.status_label.text())

        def select_owned(target, *, guard):
            self.assertTrue(guard())
            self.assertEqual(target, sid)
            self.host.current_session_id = target

        with patch.object(self.host, 'open_session', side_effect=select_owned):
            self.ui.reload_button.click()
        self.host.reload_page.assert_called_once()
        self.assertEqual(self.activated, [True])

        def connect_while_selecting(target, *, guard):
            select_owned(target, guard=guard)
            fleet['requested'] = True
            self.assertFalse(guard())

        self.host.reload_page.reset_mock()
        self.activated.clear()
        with patch.object(self.host, 'open_session', side_effect=connect_while_selecting):
            self.ui.reload_button.click()
        self.host.reload_page.assert_not_called()
        self.assertEqual(self.activated, [])
        self.ui.refresh_sessions()
        self.assertTrue(self.ui.reload_button.isHidden())

    def test_reload_does_not_act_after_the_owned_browser_or_selection_changes(self):
        original, failed = self.a['session_id'], self.b['session_id']
        self.host.open_session(original)
        self.host.open_session(failed)
        self.host.page_states[failed] = ('error', 'synthetic failed page')
        self.host.reload_page = Mock()
        self.ui.refresh_sessions()
        self.choose(failed)

        def replace_browser(sid, *, guard):
            self.assertTrue(guard())
            self.host.browsers[sid] = FakeBrowser(self.registry.get(sid))
            self.assertFalse(guard())

        with patch.object(self.host, 'open_session', side_effect=replace_browser):
            self.ui.reload_button.click()
        self.host.reload_page.assert_not_called()
        self.assertEqual(self.activated, [])

        with patch.object(self.host, 'open_session', side_effect=lambda sid, guard: self.choose(original)):
            self.ui.reload_button.click()
        self.host.reload_page.assert_not_called()
        self.assertEqual(self.activated, [])
        self.assertEqual(self.ui._selected_sid(), original)

    def test_compact_login_hint_tracks_the_current_page(self):
        sid = self.b["session_id"]
        self.host.open_session(sid)
        browser = self.host.browsers[sid]
        browser.current_route_kind = "login"
        self.ui.resize(480, 525)
        self.ui.show()
        self.app.processEvents()
        self.ui.refresh_sessions()
        self.choose(sid)
        self.assertEqual(self.ui.open_button.text(), "打开登录")
        self.assertIn("继续使用当前平台登录页", self.ui.open_button.accessibleDescription())
        self.assertIn("重新请求平台登录", self.ui.login_button.accessibleDescription())
        row = self.row(sid)
        account = self.ui.table.cellWidget(row, 1).findChild(QLabel, "compact-shop-account")
        self.assertIn("双击打开平台登录页", account.accessibleDescription())

        browser.current_route_kind = "chat_url"
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.open_button.text(), "进入接待")
        self.assertIn("为所选店铺请求平台扫码登录", self.ui.login_button.accessibleDescription())
        row = self.row(sid)
        account = self.ui.table.cellWidget(row, 1).findChild(QLabel, "compact-shop-account")
        self.assertNotIn("双击打开平台登录页", account.accessibleDescription())
        self.assertEqual(self.host.navigation_calls, [])

    def test_reception_attention_filter_shows_current_blockers_and_preserves_selection(self):
        from ui.native_reception import NativeReceptionUI

        a, b = self.a["session_id"], self.b["session_id"]
        login = self.registry.create("douyin", "Login shop")["session_id"]
        reconnect = self.registry.create("pinduoduo", "Recovering shop")["session_id"]
        stopped = {"phase": "OFF", "reason": "NOT_ENABLED", "enabled": False, "ready": False}
        states = {a: stopped, b: stopped, login: dict(stopped, phase="BLOCKED", reason="LOGIN_REQUIRED"),
                  reconnect: dict(stopped, phase="RECONNECTING", reconnecting=True, desired=True)}
        fleet = self.host.fleet = Mock()
        fleet.store_metadata.side_effect = states.__getitem__
        fleet.metadata.return_value = {"total": 4, "ready": 0, "preparing": 0, "reconnecting": 1}
        self.host._fleet_store_text = NativeReceptionUI._fleet_store_text
        before = self.registry.path.read_bytes()

        def identifiers():
            return {self.ui.table.item(i, 0).data(Qt.ItemDataRole.UserRole) for i in range(self.ui.table.rowCount())}

        self.choose(a)
        self.ui.show_reception_attention()
        self.assertEqual(self.ui.status_filter.currentText(), "接待待核对")
        self.assertEqual(identifiers(), {a, login, reconnect})
        self.assertIn('重连', self.ui.table.item(self.row(reconnect), 3).text())
        self.assertEqual(self.ui._selected_sid(), a)
        self.assertIn("等待平台登录核验", self.ui.table.item(self.row(login), 3).text())
        wide = self.ui.table.cellWidget(self.row(login), 1).findChild(QLabel, "wide-shop-reception-status")
        self.assertIn("等待平台登录核验", wide.toolTip())

        self.host.browsers[login] = SimpleNamespace(current_route_kind="login")
        self.host.page_states[login] = ("ready", "")
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.table.item(self.row(login), 7).text(), "双击打开平台登录页")
        self.assertIn("在当前平台登录页完成店铺核验", self.ui.table.item(self.row(login), 6).text())
        self.assertEqual(self.host.navigation_calls, [])

        self.host._session_flags = lambda session: {
            "verified": False, "login_expired": session["session_id"] == login
        }
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.table.item(self.row(login), 7).text(), "双击打开平台登录页")
        self.assertIn("登录过期", self.ui.table.item(self.row(login), 6).text())
        self.assertEqual(self.host.navigation_calls, [])
        del self.host._session_flags

        self.host.browsers[login].current_route_kind = 'chat_url'
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.table.item(self.row(login), 7).text(), '双击进入接待')
        page_status = self.ui.table.item(self.row(login), 6).text()
        self.assertIn('接待等待登录核验', page_status)
        self.assertIn('扫码登录', page_status)
        self.assertNotIn('登录过期', page_status)
        self.assertEqual(self.host.navigation_calls, [])

        states[login] = dict(stopped, phase="PAUSED", reason="RECEIVE_RESULT_UNVERIFIED")
        self.ui.refresh_sessions()
        wide = self.ui.table.cellWidget(self.row(login), 1).findChild(QLabel, "wide-shop-reception-status")
        self.assertIn("接收结果待核验", wide.accessibleDescription())

        states[a] = dict(stopped, phase="RUNNING", reason="BACKEND_READY", enabled=True, ready=True, platform="douyin")
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.table.item(self.row(a), 3).text(), "接待状态待核验")
        self.assertEqual(self.ui._selected_sid(), a)

        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData("douyin"))
        self.assertEqual(identifiers(), {login})
        self.choose(login)
        self.ui.search_edit.setText("Login")
        self.assertEqual(identifiers(), {login})
        self.assertEqual(self.ui._selected_sid(), login)

        self.registry.bind_verified_identity(login, {
            "success": True, "platform": "douyin", "shop_id": "official-login", "user_id": "operator-login",
        })
        before = self.registry.path.read_bytes()
        states[login] = dict(stopped, phase="RUNNING", reason="BACKEND_READY", enabled=True, ready=True)
        self.ui.refresh_sessions()
        self.assertEqual(identifiers(), set())
        self.assertIn("当前筛选范围内没有待核对的店铺", self.ui.status_label.text())
        self.host.account_states[login] = 'unverified'
        self.ui.refresh_sessions()
        self.assertEqual(identifiers(), {login})
        self.assertIn("当前账号待核验", self.ui.table.item(self.row(login), 3).text())
        self.host.account_states[login] = 'verified'
        self.ui.refresh_sessions()
        self.assertEqual(identifiers(), set())
        self.assertEqual(self.registry.path.read_bytes(), before)
        self.assertEqual(self.host.open_calls, [])

        self.ui.show_reception_attention()
        self.assertEqual(self.ui.platform_filter.currentIndex(), 0)
        self.assertEqual(self.ui.search_edit.text(), "")
        self.assertIn(reconnect, identifiers())
        self.assertIn(f"显示 {len(identifiers())} 家待核对店铺", self.ui.status_label.text())

        visible = identifiers()
        self.host.fleet = None
        self.ui.refresh_sessions()
        self.assertEqual(identifiers(), visible)
        self.assertTrue(self.ui._read_failed)
        self.host.fleet = fleet

        fleet.store_metadata.side_effect = OSError("synthetic fleet read failure")
        self.ui.refresh_sessions()
        self.assertEqual(identifiers(), visible)
        self.assertTrue(self.ui._read_failed)
        self.assertIn("店铺状态读取失败，筛选结果待核验", self.ui.status_label.text())
        self.assertIn(f"「{self.ui.refresh_button.text()}」", self.ui.status_label.text())
        fleet.store_metadata.side_effect = states.__getitem__
        self.ui.refresh_button.click()
        self.assertEqual(self.ui.status_filter.currentData(), "reception_attention")
        self.assertFalse(self.ui._read_failed)
        self.assertEqual(identifiers(), visible)

        for name in ("start", "pause", "set_enabled", "preflight"):
            getattr(fleet, name).assert_not_called()

    def test_long_shop_name_elides_and_preserves_identity_and_selection(self):
        sid = self.a['session_id']
        name = '长店铺名称用于显示验证' * 6
        self.registry.rename(sid, name)
        expected = self.registry.path.read_bytes()
        self.ui.refresh_sessions()
        self.choose(sid)
        self.ui.resize(480, 525)
        self.ui.show()
        self.app.processEvents()
        box = self.ui.table.cellWidget(self.row(sid), 1)
        label = box.findChild(QLabel, 'manager-shop-name')
        self.assertIsNotNone(label)
        self.assertLess(len(label.text()), len(name))
        self.assertEqual(label.accessibleName(), name)
        self.assertIn(name, label.toolTip())
        self.assertEqual(self.ui._selected_sid(), sid)
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.registry.path.read_bytes(), expected)

    def test_elided_shop_name_remeasures_when_font_changes_without_resize(self):
        name = '示例店铺名称用于验证长文本' * 3
        label = _ElidingLabel(name)
        label.setFixedWidth(160)
        small = QFont(label.font())
        small.setPixelSize(10)
        label.setFont(small)
        label.show()
        self.addCleanup(label.close)
        self.app.processEvents()
        old_text = label.text()
        large = QFont(small)
        large.setPixelSize(22)
        label.setFont(large)
        expected = label.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, label.width())
        self.assertNotEqual(old_text, expected)
        self.assertEqual(label.text(), expected)
        self.assertEqual(label.accessibleName(), name)

    def test_compact_table_keeps_name_number_and_copy_usable_without_changing_shop(self):
        self.choose(self.a["session_id"])
        self.ui.show()
        for width in (480, 1000, 480):
            self.ui.resize(width, 525)
            self.app.processEvents()
            self.assertGreaterEqual(self.ui.table.columnWidth(1), 200)
            box = self.ui.table.cellWidget(self.row(self.a["session_id"]), 1)
            copy = next(button for button in box.findChildren(QPushButton) if button.text() == "复制")
            number = next(label for label in box.findChildren(QLabel) if label.text().startswith("本机编号："))
            self.assertGreaterEqual(copy.width(), copy.sizeHint().width())
            self.assertGreaterEqual(number.width(), number.fontMetrics().horizontalAdvance(number.text()))
            self.assertTrue(box.rect().contains(copy.rect().translated(copy.mapTo(box, QPoint()))))
            scroll = self.ui.table.horizontalScrollBar()
            scroll.setValue(scroll.maximum())
            self.app.processEvents()
            if width < 850:
                self.assertTrue(self.ui.table.isColumnHidden(7))
                self.assertEqual(scroll.maximum(), 0)
                compact = box._compact_panel
                self.ui.table.scrollToItem(self.ui.table.item(self.row(self.a['session_id']), 1))
                self.app.processEvents()
                for name in ('compact-shop-strategy', 'compact-shop-settings', 'compact-shop-delete'):
                    button = compact.findChild(QPushButton, name)
                    self.assertTrue(button.isVisible())
                    self.assertTrue(self.ui.table.viewport().rect().contains(
                        button.rect().translated(button.mapTo(self.ui.table.viewport(), QPoint()))))
            else:
                self.assertLessEqual(self.ui.table.columnViewportPosition(7) + self.ui.table.columnWidth(7),
                                     self.ui.table.viewport().width())
            self.assertEqual(self.ui._selected_sid(), self.a["session_id"])
            self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_narrow_configuration_pane_keeps_all_tools_reachable_without_changing_shop(self):
        self.choose(self.a["session_id"])
        self.ui.resize(480, 525)
        self.ui.show()
        self.app.processEvents()
        self.assertEqual(self.ui.width(), 480)
        self.assertLessEqual(self.ui.minimumSizeHint().width(), 480)
        self.assertGreater(self.ui.table.viewport().height(), 68)
        for scroll, controls in (
            (self.ui.filter_scroll, (self.ui.platform_filter, self.ui.search_edit,
                                    self.ui.status_filter, self.ui.refresh_button, self.ui.reset_button)),
            (self.ui.actions_scroll, (self.ui.add_button, self.ui.open_button, self.ui.login_button,
                                     self.ui.rename_button, self.ui.settings_button, self.ui.strategy_button)),
        ):
            for control in controls:
                scroll.ensureWidgetVisible(control, 0, 0)
                self.app.processEvents()
                rect = control.rect().translated(control.mapTo(scroll.viewport(), QPoint()))
                self.assertTrue(scroll.viewport().rect().contains(rect), control.text() if hasattr(control, "text") else type(control).__name__)
            self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
        # The narrow filter now wraps to show the same controls without scrolling.
        self.assertEqual(self.ui.filter_scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(self.ui._selected_sid(), self.a["session_id"])
        self.assert_read_only()

    def test_narrow_shop_table_can_reach_last_row_actions_without_switching_reception(self):
        for index in range(12):
            self.registry.create("douyin", f"Synthetic shop {index:02}")
        before = self.registry.path.read_bytes()
        self.ui.refresh_sessions()
        self.ui.resize(480, 525)
        self.ui.show()
        self.app.processEvents()
        table = self.ui.table
        self.assertEqual(table.rowCount(), 14)
        self.assertGreater(table.verticalScrollBar().maximum(), 0)
        self.choose(self.a["session_id"])
        last_row = table.rowCount() - 1
        table.scrollToBottom()
        self.app.processEvents()
        actions = table.cellWidget(last_row, 1)._compact_panel
        for name in ("compact-shop-strategy", "compact-shop-settings", "compact-shop-delete"):
            button = actions.findChild(QPushButton, name)
            bounds = button.rect().translated(button.mapTo(table.viewport(), QPoint()))
            self.assertTrue(table.viewport().rect().contains(bounds), name)
        self.assertEqual(self.ui._selected_sid(), self.a["session_id"])
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.registry.path.read_bytes(), before)

    def test_measured_row_controls_fit_both_switch_sizes_and_actions(self):
        self.ui.resize(1000, 525)
        self.ui.show()
        self.app.processEvents()
        row = self.row(self.a["session_id"])
        self.assertGreaterEqual(self.ui.table.rowHeight(row), 60)
        for column, size in ((3, (36, 20)), (5, (40, 22))):
            switch = self.ui.table.cellWidget(row, column).findChild(QCheckBox)
            self.assertEqual((switch.width(), switch.height()), size)
        strategy = self.ui.table.cellWidget(row, 4).findChild(QPushButton)
        self.assertLessEqual(strategy.width(), 110)
        self.assertGreaterEqual(strategy.height(), 28)
        self.assertTrue(strategy.parentWidget().rect().contains(strategy.geometry()))
        self.assertEqual(strategy.font().pixelSize(), 12)
        copy = self.ui.table.cellWidget(row, 1).findChild(QPushButton)
        self.assertEqual(copy.font().pixelSize(), SIZE_CAPTION)
        actions = self.ui.table.cellWidget(row, 7)
        for button in actions.findChildren(QPushButton):
            self.assertEqual((button.width(), button.height()), (52, 28))
            self.assertTrue(actions.rect().contains(button.geometry()))
        self.assert_read_only()

    def assert_read_only(self):
        self.assertEqual(self.registry.path.read_bytes(), self.before)
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.host.browsers, {})
        self.assertEqual(self.host.current_session_id, "")

    def test_delete_confirmation_renders_literal_name_and_escape_cancels(self):
        text = "确认删除？\n• 平台 · <b>店铺</b>\n记录 <img src=x>"
        observed = {}

        def inspect_and_escape():
            dialog = QApplication.activeModalWidget()
            observed['dialog'] = isinstance(dialog, QMessageBox)
            if not observed['dialog']:
                return
            observed['text'] = dialog.text()
            observed['format'] = dialog.textFormat()
            observed['buttons'] = dialog.standardButtons()
            observed['default'] = dialog.standardButton(dialog.defaultButton())
            observed['escape'] = dialog.standardButton(dialog.escapeButton())
            QTest.keyClick(dialog, Qt.Key.Key_Escape)

        QTimer.singleShot(0, inspect_and_escape)
        answer = _confirm_delete(self.ui, "删除店铺", text,
                                 QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
                                 QMessageBox.StandardButton.Cancel)
        self.assertTrue(observed['dialog'])
        self.assertEqual(observed['text'], text)
        self.assertEqual(observed['format'], Qt.TextFormat.PlainText)
        self.assertEqual(observed['buttons'], QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel)
        self.assertEqual(observed['default'], QMessageBox.StandardButton.Cancel)
        self.assertEqual(observed['escape'], QMessageBox.StandardButton.Cancel)
        self.assertEqual(answer, QMessageBox.StandardButton.Cancel)

    def test_row_strategy_routes_exact_store_without_opening_chat(self):
        self.host.tool_requested = Mock()
        self.ui.table.cellWidget(self.row(self.b["session_id"]), 4).findChild(QPushButton).click()
        self.assertEqual(self.host.strategy_session_id, self.b["session_id"])
        self.host.tool_requested.emit.assert_called_once_with("shop_strategy")
        self.assert_read_only()

    def test_strategy_dialog_close_does_not_navigate_after_selection_round_trip(self):
        self.host.tool_requested = Mock()
        target = self.a["session_id"]
        self.choose(target)

        def change_selection(_sid):
            self.choose(self.b["session_id"])
            self.choose(target)

        self.ui.store_binding_requested.connect(change_selection)
        self.ui.strategy_selected()
        self.host.tool_requested.emit.assert_not_called()
        self.assertEqual(self.ui._selected_sid(), target)
        self.assert_read_only()

    def test_copy_local_number_uses_sidecar_not_official_identity(self):
        sid = self.a["session_id"]
        self.registry.rename(self.b["session_id"], self.a["display_name"])
        self.before = self.registry.path.read_bytes()
        self.ui.refresh_sessions()
        self.ui.search_edit.setText(self.a["display_name"])
        self.assertEqual(self.ui.table.rowCount(), 2)
        number = self.ui._local_ids[sid]
        self.ui._copy_local_id(sid, number)
        self.assertEqual(QApplication.clipboard().text(), str(number))
        self.assertIn(f"「{self.a['display_name']}」的本机编号 {number}", self.ui.status_label.text())
        self.assertNotEqual(QApplication.clipboard().text(), "official-A")
        self.ui.search_edit.setText(str(number))
        QTest.keyClick(self.ui.search_edit, Qt.Key.Key_Return)
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole), sid)
        self.assert_read_only()

    def test_search_uses_exact_official_id_with_optional_platform_filter(self):
        self.registry.bind_verified_identity(self.b['session_id'], {
            'success': True, 'platform': 'douyin', 'shop_id': 'official-A', 'user_id': 'operator-B',
        })
        self.before = self.registry.path.read_bytes()
        self.ui.refresh_sessions()
        fleet = Mock()
        fleet.metadata.return_value = {'total': 2, 'ready': 0, 'preparing': 0, 'reconnecting': 0}
        with patch.object(self.host, 'fleet', fleet, create=True):
            self.ui.search_edit.setText('official-a')
            self.assertEqual(self.ui.table.rowCount(), 0)
            local_result, fleet_result = self.ui.status_label.text().splitlines()
            self.assertIn('没有符合当前筛选条件', local_result)
            self.assertTrue(fleet_result.startswith('全部店铺：'))
        self.ui.search_edit.setText('official-A')
        self.assertEqual(self.ui.table.rowCount(), 2)
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData('douyin'))
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole), self.b['session_id'])
        self.assertEqual(self.host.navigation_calls, [])
        self.assert_read_only()

    def test_broken_number_file_does_not_hide_shops_or_overwrite_file(self):
        from core.reception_shop_directory import ReceptionShopDirectory
        path = ReceptionShopDirectory(self.registry).path
        path.write_bytes(b"broken")
        self.ui.refresh_sessions()
        self.assertFalse(self.ui._read_failed)
        self.assertEqual(self.ui.table.rowCount(), 2)
        self.assertEqual(self.ui._local_ids, {})
        self.assertIn("本地编号暂不可用", self.ui.status_label.text())
        self.assertEqual(path.read_bytes(), b"broken")
        self.assert_read_only()

    def test_row_delete_skips_account_bound_during_confirmation(self):
        self.host.delete_session = Mock()
        sid = self.b["session_id"]
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        buttons = self.ui.table.cellWidget(self.row(sid), 7).findChildren(QPushButton)

        def confirm(*_args):
            self.registry.bind_verified_identity(sid, {
                "success": True, "platform": "douyin", "shop_id": "new-shop", "user_id": "new-operator",
            })
            return QMessageBox.StandardButton.Yes

        with patch("ui.reception_shop_manager._confirm_delete", side_effect=confirm):
            next(b for b in buttons if b.text() == "删除").click()
        self.host.delete_session.assert_not_called()
        self.assertIn("身份或状态已变化", self.ui.status_label.text())

    def test_delete_submit_exception_reports_result_unknown(self):
        sid = self.b['session_id']
        self.host.delete_session = Mock(side_effect=RuntimeError('synthetic'))
        with patch('ui.reception_shop_manager._confirm_delete', return_value=QMessageBox.StandardButton.Yes):
            self.ui._delete_sessions([sid])
        self.host.delete_session.assert_called_once_with(sid)
        self.assertIn('结果待核验', self.ui.status_label.text())
        self.assertIn('检查', self.ui.status_label.text())
        self.assertNotIn('已删除', self.ui.status_label.text())

    def test_delete_without_result_is_not_reported_as_submitted(self):
        sid = self.b['session_id']
        for result in (None, False, {}, {'status':[], 'deleted':False, 'retryable':False},
                       {'status':'BLOCKED', 'deleted':False, 'retryable':'yes'}):
            with self.subTest(result=result):
                self.host.delete_session = Mock(return_value=result)
                with patch('ui.reception_shop_manager._confirm_delete', return_value=QMessageBox.StandardButton.Yes):
                    self.ui._delete_sessions([sid])
                self.host.delete_session.assert_called_once_with(sid)
                self.assertIn('结果待核验', self.ui.status_label.text())
                self.assertNotIn('已提交 1', self.ui.status_label.text())

    def test_delete_batch_reports_known_and_unknown_results_separately(self):
        ids = sorted([self.a['session_id'], self.b['session_id']])
        self.host.delete_session = Mock(side_effect=[{'status':'BLOCKED', 'deleted':False, 'retryable':True}, None])
        with patch('ui.reception_shop_manager._confirm_delete', return_value=QMessageBox.StandardButton.Yes):
            self.ui._delete_sessions(ids)
        self.assertEqual(self.host.delete_session.call_count, 2)
        self.assertIn('已提交 1', self.ui.status_label.text())
        self.assertIn('1 个店铺的删除请求结果待核验', self.ui.status_label.text())

    def test_delete_rechecks_binding_after_reentrant_guard(self):
        self.host.delete_session = Mock()
        sid = self.b["session_id"]
        checks = []

        def guard():
            checks.append(True)
            if len(checks) == 2:
                self.registry.bind_verified_identity(sid, {
                    "success": True, "platform": "douyin", "shop_id": "new-shop", "user_id": "new-operator",
                })
            return True

        with patch("ui.reception_shop_manager._confirm_delete", return_value=QMessageBox.StandardButton.Yes):
            self.ui._delete_sessions([sid], guard=guard)
        self.assertEqual(len(checks), 2)
        self.host.delete_session.assert_not_called()
        self.assertIn("身份或状态已变化", self.ui.status_label.text())

    def test_rename_rejects_silent_selection_roundtrip_in_dialog(self):
        self.choose(self.a['session_id'])
        def dialog(*_args, **_kwargs):
            with QSignalBlocker(self.ui.table):
                self.ui.table.selectRow(self.row(self.b['session_id']))
                self.ui.table.selectRow(self.row(self.a['session_id']))
            return '旧范围备注', True
        with patch('ui.reception_shop_manager.QInputDialog.getText', side_effect=dialog), \
                patch.object(self.registry, 'rename') as rename:
            self.ui.rename_selected()
        rename.assert_not_called()

    def test_rename_rejects_account_rebind_in_dialog(self):
        self.choose(self.a['session_id'])
        def dialog(*_args, **_kwargs):
            self.registry._update(self.a['session_id'],
                                  lambda item: item.update(shop_id='other-shop', user_id='other-user'))
            return '旧账号备注', True
        with patch('ui.reception_shop_manager.QInputDialog.getText', side_effect=dialog), \
                patch.object(self.registry, 'rename') as rename:
            self.ui.rename_selected()
        rename.assert_not_called()

    def test_rename_selected_saves_the_chosen_shop(self):
        sid = self.a['session_id']
        self.choose(sid)
        with patch('ui.reception_shop_manager.QInputDialog.getText', return_value=('新店铺备注', True)):
            self.ui.rename_selected()
        self.assertEqual(self.registry.get(sid)['display_name'], '新店铺备注')
        self.assertEqual(self.registry.get(self.b['session_id'])['display_name'], 'Store B')

    def test_rename_selected_rejects_nested_dialog(self):
        self.choose(self.a['session_id'])
        def dialog(*_args, **_kwargs):
            self.ui.rename_selected()
            return '新店铺备注', True
        with patch('ui.reception_shop_manager.QInputDialog.getText', side_effect=dialog) as prompt:
            self.ui.rename_selected()
        prompt.assert_called_once()
        self.assertEqual(self.registry.get(self.a['session_id'])['display_name'], '新店铺备注')

    def test_rename_selected_reports_uncertain_write(self):
        self.choose(self.a['session_id'])
        with patch('ui.reception_shop_manager.QInputDialog.getText', return_value=('新店铺备注', True)), \
                patch.object(self.registry, 'rename', side_effect=RuntimeError('unknown')):
            self.ui.rename_selected()
        self.assertIn('待核验', self.ui.status_label.text())

    def test_delete_rejects_incomplete_requested_target_set(self):
        self.host.delete_session = Mock()
        with patch("ui.reception_shop_manager._confirm_delete", return_value=QMessageBox.StandardButton.Yes) as confirm:
            self.ui._delete_sessions([self.a["session_id"], "missing-store"])
        confirm.assert_not_called()
        self.host.delete_session.assert_not_called()
        self.assertIn("重新选择", self.ui.status_label.text())

    def test_delete_rejects_reentrant_list_refresh_before_confirmation(self):
        self.host.delete_session = Mock()
        original_get = self.registry.get
        refreshed = []
        def read(sid):
            session = original_get(sid)
            if not refreshed:
                refreshed.append(True)
                self.ui.refresh_sessions()
            return session
        with patch.object(self.registry, 'get', side_effect=read), \
                patch("ui.reception_shop_manager._confirm_delete") as confirm:
            self.ui._delete_sessions([self.a["session_id"]])
        confirm.assert_not_called()
        self.host.delete_session.assert_not_called()
        self.assertIn("重新选择", self.ui.status_label.text())

    def test_platform_and_live_status_filters_do_not_open_or_mutate_shops(self):
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData("douyin"))
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole), self.b["session_id"])
        self.ui.status_filter.setCurrentIndex(self.ui.status_filter.findData("verified"))
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.ui.search_edit.setText("Store")
        QTest.keyClick(self.ui.search_edit, Qt.Key.Key_Return)
        self.assertEqual(self.ui.table.rowCount(), 0)
        QTest.keyClick(self.ui.reset_button, Qt.Key.Key_Space)
        self.assertEqual(self.ui.table.rowCount(), 2)
        self.assertEqual(self.ui.search_edit.text(), "")
        self.assert_read_only()

    def test_login_filter_requires_positive_evidence_and_does_not_open_sessions(self):
        first, second = self.a["session_id"], self.b["session_id"]
        self.host._session_flags = lambda session: {
            "verified": False, "login_required": session["session_id"] == second, "pending": True,
        }
        self.ui.show_reception_attention(login_only=True)
        self.assertEqual(self.ui.status_filter.currentData(), "login_required")
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.row(second), 0)
        self.host.account_states[second] = "mismatch"
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.ui.status_filter.setCurrentIndex(self.ui.status_filter.findData("pending"))
        self.assertEqual(self.ui.table.rowCount(), 2)
        self.assertNotEqual(self.row(first), self.row(second))
        self.assert_read_only()

    def test_card_management_target_is_selected_without_switching_chat(self):
        self.choose(self.a["session_id"])
        self.host.management_session_id = self.b["session_id"]
        self.ui.search_edit.setText("Store A")
        self.ui.select_current_shop(self.host.management_session_id)
        self.assertEqual(self.ui._selected_sid(), self.b["session_id"])
        self.assert_read_only()

    def test_row_switch_targets_only_its_shop_and_rendering_has_no_side_effect(self):
        from PyQt6.QtWidgets import QCheckBox
        from unittest.mock import Mock
        from types import SimpleNamespace
        calls = []
        self.host.fleet = SimpleNamespace(
            store_metadata=lambda sid: {"enabled": False, "desired": False},
            metadata=lambda: {"ready": 0, "preparing": 0},
            pdd=SimpleNamespace(backend_session_binding=lambda sid: None),
            set_enabled=Mock(side_effect=lambda sid, value: calls.append(("auto", sid, value))),
            set_ai_enabled=Mock(side_effect=lambda sid, value: calls.append(("ai", sid, value))),
            pause=Mock(side_effect=lambda sids: calls.append(("pause", sids))))
        self.host._fleet_store_text = lambda state: "未运行"
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.assertEqual(calls, [])
        self.ui.table.cellWidget(self.row(self.b["session_id"]), 3).findChild(QCheckBox).click()
        self.assertEqual(calls, [("auto", self.b["session_id"], True)])
        self.assertEqual(self.host.current_session_id, "")
        calls.clear()
        self.ui.table.cellWidget(self.row(self.a["session_id"]), 5).findChild(QCheckBox).click()
        self.assertEqual(calls, [("pause", [self.a["session_id"]]), ("ai", self.a["session_id"], False)])
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.host.add_calls, 0)
        self.assertEqual(self.host.refresh_calls, 0)
        self.assertEqual(self.activated, [])

    def test_blocked_identity_and_unverified_delivery_render_on_their_own_rows(self):
        from ui.native_reception import NativeReceptionUI

        states = {
            self.a["session_id"]: {"phase": "BLOCKED", "reason": "LIVE_IDENTITY_UNVERIFIED",
                                   "enabled": False, "ready": False},
            self.b["session_id"]: {"phase": "PAUSED", "reason": "DELIVERY_UNVERIFIED",
                                   "enabled": False, "ready": False},
        }
        self.host.fleet = SimpleNamespace(
            store_metadata=lambda sid: dict(states[sid]),
            metadata=lambda: {"ready": 0, "preparing": 0},
            pdd=SimpleNamespace(backend_session_binding=lambda sid: None),
        )
        self.host._fleet_store_text = NativeReceptionUI._fleet_store_text
        self.ui.show()
        for width in (1100, 480):
            with self.subTest(width=width):
                self.ui.resize(width, 525)
                self.ui.refresh_sessions()
                self.app.processEvents()
                identity = self.ui.table.item(self.row(self.a["session_id"]), 3).text()
                delivery = self.ui.table.item(self.row(self.b["session_id"]), 3).text()
                self.assertIn("当前页面的登录身份未通过核验", identity)
                self.assertNotIn("避免重复发送", identity)
                self.assertIn("避免重复发送", delivery)
                self.assertNotIn("当前页面的登录身份未通过核验", delivery)
                if width == 480:
                    self.assertTrue(self.ui._compact_mode)
                    for sid, expected in ((self.a["session_id"], identity),
                                          (self.b["session_id"], delivery)):
                        cell = self.ui.table.cellWidget(self.row(sid), 1)
                        status = cell.findChild(QLabel, "compact-shop-status")
                        self.assertIsNotNone(status)
                        self.assertFalse(status.isHidden())
                        self.assertIn(expected, status.toolTip())
                        self.assertIn(expected, status.accessibleDescription())
        self.assert_read_only()

    def test_paused_row_retains_last_unverified_outcome_for_its_shop_only(self):
        from ui.native_reception import NativeReceptionUI

        self.host._fleet_store_text = NativeReceptionUI._fleet_store_text
        self.host.auto_outcomes = {self.a["session_id"]: ("SENT_UNVERIFIED", "internal detail")}
        self.host._auto_outcome_identity_epochs = {self.a["session_id"]: 1}
        self.host._identity_epochs = {self.a["session_id"]: 1}
        paused = {"phase": "PAUSED", "reason": "EXPLICIT_PAUSE"}
        text = self.ui._row_reception_text(self.a["session_id"], paused)
        self.assertIn("本店未运行", text)
        self.assertIn("最近一次发送结果待核验", text)
        self.assertNotIn("internal detail", text)
        self.assertNotIn("最近一次发送结果待核验", self.ui._row_reception_text(self.b["session_id"], paused))
        self.host._identity_epochs[self.a["session_id"]] = 2
        self.assertNotIn("最近一次发送结果待核验", self.ui._row_reception_text(self.a["session_id"], paused))

    def test_unknown_ai_preference_is_visible_in_wide_and_compact_rows(self):
        self.host.fleet = SimpleNamespace(
            store_metadata=lambda sid: {"enabled": False, "desired": False},
            metadata=lambda: {"ready": 0, "preparing": 0},
            pdd=SimpleNamespace(backend_session_binding=lambda sid: None),
            set_enabled=Mock(), set_ai_enabled=Mock(), pause=Mock())
        self.host._fleet_store_text = lambda state: "未运行"
        original = self.registry.list_sessions()
        lookup = self.registry.get
        for value in (None, 'false', 1):
            sessions = [dict(s, ai_enabled=value) if s['session_id'] == self.a['session_id'] else s
                        for s in original]
            def get_session(sid):
                result = lookup(sid)
                return dict(result, ai_enabled=value) if result and sid == self.a['session_id'] else result
            with self.subTest(value=value), patch.object(self.registry, 'list_sessions', return_value=sessions), \
                    patch.object(self.registry, 'get', side_effect=get_session):
                for width in (1100, 480):
                    self.ui.resize(width, 525)
                    self.ui._row_snapshot = None
                    self.ui.refresh_sessions()
                    self.app.processEvents()
                    row = self.row(self.a['session_id'])
                    self.assertEqual(self.ui.table.item(row, 5).text(), '偏好待核验')
                    box = self.ui.table.cellWidget(row, 1 if self.ui._compact_mode else 5)
                    switches = box.findChildren(QCheckBox)
                    matching = [s for s in switches if s.property('aiPreferenceUnknown') is True]
                    self.assertTrue(matching, (width, self.ui._compact_mode,
                                               [(s.objectName(), s.property('aiPreferenceUnknown')) for s in switches]))
                    switch = matching[0]
                    self.assertFalse(switch.isChecked())
                    self.assertEqual(switch.accessibleName(), 'AI 生成偏好待核验')
                    self.assertIn('待核验', switch.toolTip())
                    self.assertIn('请求暂停本店接待', switch.toolTip())
                    self.assertEqual(switch.accessibleDescription(), switch.toolTip())
        self.host.fleet.set_ai_enabled.assert_not_called()
        self.host.fleet.pause.assert_not_called()

    def test_conflicting_ai_reads_disable_both_switches_until_consistent_refresh(self):
        self.host.fleet = SimpleNamespace(
            store_metadata=lambda sid: {"enabled": False, "desired": False},
            metadata=lambda: {"ready": 0, "preparing": 0},
            pdd=SimpleNamespace(backend_session_binding=lambda sid: None),
            set_enabled=Mock(), set_ai_enabled=Mock(), pause=Mock())
        self.host._fleet_store_text = lambda state: "未运行"
        sessions = [dict(s, ai_enabled=False) if s['session_id'] == self.a['session_id'] else s
                    for s in self.registry.list_sessions()]
        with patch.object(self.registry, 'list_sessions', return_value=sessions):
            self.ui._row_snapshot = None
            self.ui.refresh_sessions()
            row = self.row(self.a['session_id'])
            self.assertEqual(self.ui.table.item(row, 5).text(), '偏好待核验')
            for col in (1, 5):
                box = self.ui.table.cellWidget(row, col)
                ai = next(s for s in box.findChildren(QCheckBox)
                          if s.property('aiPreferenceUnknown') is True)
                self.assertFalse(ai.isEnabled())
                ai.click()
            self.assertIsNone(self.ui._row_snapshot)
            self.host.fleet.set_ai_enabled.assert_not_called()
            self.host.fleet.pause.assert_not_called()
        self.ui.refresh_sessions()
        row = self.row(self.a['session_id'])
        self.assertEqual(self.ui.table.item(row, 5).text(), '开启（偏好）')
        switch = self.ui.table.cellWidget(row, 5).findChild(QCheckBox)
        self.assertTrue(switch.isChecked())
        self.assertTrue(switch.isEnabled())

    def test_stale_ai_switch_does_not_change_preference_before_refresh(self):
        self.host.fleet = SimpleNamespace(
            store_metadata=lambda sid: {"enabled": False, "desired": False},
            metadata=lambda: {"ready": 0, "preparing": 0},
            pdd=SimpleNamespace(backend_session_binding=lambda sid: None),
            set_enabled=Mock(), set_ai_enabled=Mock(), pause=Mock())
        self.host._fleet_store_text = lambda state: "未运行"
        for width in (1100, 480):
            with self.subTest(width=width):
                self.registry.set_reply_policy(self.a['session_id'], ai_enabled=True)
                self.ui.resize(width, 525)
                self.ui.show()
                self.app.processEvents()
                self.ui._row_snapshot = None
                self.ui.refresh_sessions()
                row = self.row(self.a['session_id'])
                box = self.ui.table.cellWidget(row, 1 if self.ui._compact_mode else 5)
                switch = (box.findChild(QCheckBox, 'compact-shop-ai') if self.ui._compact_mode
                          else box.findChild(QCheckBox))
                self.assertTrue(switch.isChecked())
                self.registry.set_reply_policy(self.a['session_id'], ai_enabled=False)
                switch.click()
                self.assertTrue(switch.isChecked())
                self.assertIsNone(self.ui._row_snapshot)
                self.host.fleet.set_ai_enabled.assert_not_called()
                self.host.fleet.pause.assert_not_called()

    def test_ai_preference_changed_during_press_is_not_submitted(self):
        self.host.fleet = SimpleNamespace(
            store_metadata=lambda sid: {"enabled": False, "desired": False},
            metadata=lambda: {"ready": 0, "preparing": 0},
            pdd=SimpleNamespace(backend_session_binding=lambda sid: None),
            set_enabled=Mock(), set_ai_enabled=Mock(), pause=Mock())
        self.host._fleet_store_text = lambda state: "未运行"
        for width in (1100, 480):
            with self.subTest(width=width):
                self.registry.set_reply_policy(self.a['session_id'], ai_enabled=True)
                self.ui.resize(width, 525)
                self.ui.show()
                self.app.processEvents()
                self.ui._row_snapshot = None
                self.ui.refresh_sessions()
                row = self.row(self.a['session_id'])
                box = self.ui.table.cellWidget(row, 1 if self.ui._compact_mode else 5)
                switch = (box.findChild(QCheckBox, 'compact-shop-ai') if self.ui._compact_mode
                          else box.findChild(QCheckBox))
                QTest.mousePress(switch, Qt.MouseButton.LeftButton)
                self.assertIsNotNone(switch._press_scope)
                self.registry.set_reply_policy(self.a['session_id'], ai_enabled=False)
                QTest.mouseRelease(switch, Qt.MouseButton.LeftButton)
                self.assertTrue(switch.isChecked())
                self.assertIsNone(self.ui._row_snapshot)
                self.host.fleet.set_ai_enabled.assert_not_called()
                self.host.fleet.pause.assert_not_called()

    def test_constructor_and_timer_only_list_existing_profiles_and_saved_preferences(self):
        self.assertIs(self.ui.registry, self.host.registry)
        self.assertEqual(self.ui.table.rowCount(), 2)
        self.assertEqual(self.ui.table.item(self.row(self.a["session_id"]), 0).text(), "拼多多")
        self.assertEqual(self.ui.table.item(self.row(self.b["session_id"]), 0).text(), "抖音飞鸽")
        self.assertEqual(self.ui.table.item(self.row(self.a["session_id"]), 5).text(), "开启（偏好）")
        self.assertEqual(self.ui.table.item(self.row(self.b["session_id"]), 5).text(), "关闭（偏好）")
        self.assertIn("待页面核验", self.ui.table.item(self.row(self.a["session_id"]), 6).text())
        self.ui.refresh_timer.timeout.emit()
        self.ui.refresh_button.click()
        self.assert_read_only()

    def test_search_and_row_selection_never_open_change_active_shop_or_saved_flags(self):
        self.ui.search_edit.setText("Store B")
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.choose(self.b["session_id"])
        self.assertEqual(self.ui._selected_sid(), self.b["session_id"])
        self.ui.search_edit.setText("Store B")
        self.assert_read_only()

    def test_filtered_out_selection_restores_same_sid_without_falling_back_to_first_row(self):
        self.choose(self.a["session_id"])
        self.ui.search_edit.setText("Store B")
        self.assertEqual(self.ui._selected_sid(), "")
        self.assertFalse(self.ui.open_button.isEnabled())
        self.ui.search_edit.clear()
        self.assertEqual(self.ui._selected_sid(), self.a["session_id"])
        self.assert_read_only()

    def test_ctrl_deselected_row_cannot_dispatch_or_return_after_refresh(self):
        sid = self.a["session_id"]
        table = self.ui.table
        self.ui.resize(1320, 520)
        self.ui.show()
        self.app.processEvents()
        self.choose(sid)
        item = table.item(self.row(sid), 0)
        QTest.mouseClick(table.viewport(), Qt.MouseButton.LeftButton,
                         Qt.KeyboardModifier.ControlModifier, table.visualItemRect(item).center())
        self.assertEqual(table.selectionModel().selectedRows(), [])
        self.assertFalse(self.ui.settings_button.isEnabled())
        with patch.object(self.host, "tool_requested", create=True) as requested:
            self.ui.settings_selected()
            requested.emit.assert_not_called()
        self.registry.rename(self.b["session_id"], "Updated synthetic shop")
        self.before = self.registry.path.read_bytes()
        self.ui.refresh_sessions()
        self.assertEqual(table.selectionModel().selectedRows(), [])
        self.assertFalse(self.ui.open_button.isEnabled())
        self.assertTrue(self.ui.add_button.isEnabled())
        self.assert_read_only()

    def test_keyboard_column_survives_changed_shop_table(self):
        sid = self.a["session_id"]
        table = self.ui.table
        self.ui.resize(1320, 520)
        self.ui.show()
        self.ui.activateWindow()
        self.choose(sid)
        table.setFocus()
        self.app.processEvents()
        for _ in range(4):
            QTest.keyClick(table, Qt.Key.Key_Right)
        self.assertTrue(table.hasFocus())
        self.assertEqual(table.currentColumn(), 4)

        self.registry.rename(self.b["session_id"], "Updated synthetic shop")
        self.before = self.registry.path.read_bytes()
        self.ui.refresh_sessions()
        self.assertEqual(self.ui._row_action_selected_sid(), sid)
        self.assertEqual(table.currentColumn(), 4)
        self.assertTrue(table.hasFocus())
        self.assert_read_only()

    def test_changed_refresh_preserves_selected_sid_and_vertical_scroll(self):
        # Extra rows exercise scrolling, not repeated registry atomic writes.
        # Keep the actual selected sessions and touch/reorder in the temp registry.
        extra_rows = [dict(self.b, session_id=f"{index + 1:032x}", display_name=f"Extra {index}")
                      for index in range(40)]
        read_sessions = self.registry.list_sessions
        with patch.object(self.registry, "list_sessions", side_effect=lambda: read_sessions() + extra_rows):
            self.ui.refresh_sessions()
            self.ui.resize(950, 320)
            self.ui.show()
            self.app.processEvents()
            self.choose(self.a["session_id"])
            self.ui.table.verticalScrollBar().setValue(170)
            scroll = self.ui.table.verticalScrollBar().value()
            self.assertGreater(scroll, 0)
            self.registry.touch(self.a["session_id"])
            self.before = self.registry.path.read_bytes()
            self.host.account_states[self.a["session_id"]] = "verified"
            self.ui.refresh_sessions()
            self.assertEqual(self.ui._selected_sid(), self.a["session_id"])
            self.assertEqual(self.ui.table.verticalScrollBar().value(), scroll)
            self.assertIn("当前账号已核验", self.ui.table.item(self.row(self.a["session_id"]), 6).text())

            self.ui.hide()
            self.host.account_states[self.a["session_id"]] = "unverified"
            with patch.object(self.ui, "refresh_sessions", wraps=self.ui.refresh_sessions) as refresh:
                self.ui.show()
                self.app.processEvents()
                refresh.assert_called()
            self.assertEqual(self.ui._selected_sid(), self.a["session_id"])
            self.assertEqual(self.ui.table.verticalScrollBar().value(), scroll)
            self.assert_read_only()

    def test_enter_opens_only_exact_selected_sid_and_emits_activation_without_login(self):
        self.choose(self.b["session_id"])
        self.ui.open_button.click()
        self.assertEqual(self.host.open_calls, [self.b["session_id"]])
        self.assertEqual(self.host.current_session_id, self.b["session_id"])
        self.assertEqual(self.host.browsers[self.b["session_id"]].login_calls, 0)
        self.assertEqual(self.activated, [True])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_login_is_explicit_and_only_targets_selected_browser(self):
        self.host.open_session(self.a["session_id"])
        self.host.open_calls.clear()
        self.choose(self.b["session_id"])
        self.ui.refresh_timer.timeout.emit()
        self.assertEqual(self.host.browsers[self.a["session_id"]].login_calls, 0)
        self.ui.login_button.click()
        self.assertEqual(self.host.open_calls, [self.b["session_id"]])
        self.assertEqual(self.host.browsers[self.a["session_id"]].login_calls, 0)
        self.assertEqual(self.host.browsers[self.b["session_id"]].login_calls, 1)
        self.assertEqual(self.host.navigation_calls, [(self.b["session_id"], "login")])
        self.assertEqual(self.activated, [True])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_failed_target_open_cannot_login_or_activate_another_current_shop(self):
        self.host.open_session(self.a["session_id"])
        self.host.open_calls.clear()
        self.host.fail_open = True
        self.choose(self.b["session_id"])
        self.ui.login_selected()
        self.assertEqual(self.host.current_session_id, self.a["session_id"])
        self.assertEqual(self.host.open_calls, [self.b["session_id"]])
        self.assertEqual(self.host.browsers[self.a["session_id"]].login_calls, 0)
        self.assertEqual(self.activated, [])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_rename_uses_selected_sid_preserves_identities_profiles_policies_and_current_host(self):
        self.host.current_session_id = self.a["session_id"]
        self.host.browsers = {sid: FakeBrowser(self.registry.get(sid))
                              for sid in (self.a["session_id"], self.b["session_id"])}
        self.choose(self.b["session_id"])
        a_before = self.registry.get(self.a["session_id"])
        b_before = self.registry.get(self.b["session_id"])
        with patch("ui.reception_shop_manager.QInputDialog.getText", return_value=("Renamed B", True)):
            self.ui.rename_button.click()
        after = self.registry.get(self.b["session_id"])
        self.assertEqual(after["display_name"], "Renamed B")
        for key in ("session_id", "shop_id", "user_id", "identity_verified", "profile_dir", "cache_dir",
                    "auto_reply_enabled", "ai_enabled", "legacy_account"):
            self.assertEqual(after.get(key), b_before.get(key), key)
        self.assertEqual(self.registry.get(self.a["session_id"]), a_before)
        self.assertEqual(self.host.browsers[self.a["session_id"]].session["display_name"], "Store A")
        self.assertEqual(self.host.browsers[self.b["session_id"]].session["display_name"], "Renamed B")
        self.assertEqual(self.host.current_session_id, self.a["session_id"])
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.host.refresh_calls, 1)
        self.assertEqual(self.ui._selected_sid(), self.b["session_id"])

    def test_cancelled_or_invalid_remark_has_no_registry_side_effect(self):
        self.choose(self.b["session_id"])
        for answer in (("Ignored", False), ("", True), ("x" * 81, True)):
            with self.subTest(answer=answer), patch("ui.reception_shop_manager.QInputDialog.getText", return_value=answer):
                self.ui.rename_selected()
                self.assertEqual(self.registry.path.read_bytes(), self.before)
        self.assertEqual(self.host.refresh_calls, 0)
        self.assertEqual(self.host.open_calls, [])

    def test_add_delegates_to_same_host_and_cancel_does_not_open_or_activate(self):
        self.ui.add_button.click()
        self.assertEqual(self.host.add_calls, 1)
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.host.browsers, {})
        self.assertEqual(self.activated, [])
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_accepted_add_shows_new_host_page_without_second_manager_browser(self):
        self.host.create_on_add = True
        self.ui.add_button.click()
        self.assertEqual(self.host.add_calls, 1)
        self.assertEqual(len(self.host.open_calls), 1)
        self.assertEqual(self.ui.table.rowCount(), 3)
        self.assertEqual(self.activated, [True])
        self.assertIs(self.ui.registry, self.host.registry)

    def test_stale_selection_does_not_fall_back_or_open_login_dialog(self):
        self.choose(self.b["session_id"])
        with patch.object(self.registry, "get", return_value=None), \
                patch("ui.reception_shop_manager.QInputDialog.getText") as dialog:
            self.ui.open_selected()
            self.ui.login_selected()
            self.ui.rename_selected()
        dialog.assert_not_called()
        self.assert_read_only()

    def test_newly_verified_store_requires_reselection_after_filtering_old_row(self):
        sid = self.b["session_id"]
        self.host.tool_requested = SimpleNamespace(emit=Mock())
        self.choose(sid)
        self.assertTrue(self.ui.settings_button.isEnabled())
        with patch("core.embedded_sessions._report_shop_binding"):
            self.registry.bind_verified_identity(sid, {
                "success": True, "platform": "douyin", "shop_id": "official-A", "user_id": "operator-B",
            })
        verified_registry = self.registry.path.read_bytes()

        self.ui.settings_button.click()
        self.ui.open_button.click()
        self.host.tool_requested.emit.assert_not_called()
        self.assertEqual(self.host.open_calls, [])
        self.assertIn("重新选择", self.ui.status_label.text())

        self.ui.search_edit.setText("Store A")
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.ui.search_edit.clear()
        self.assertEqual(self.ui.table.rowCount(), 2)
        self.assertEqual(self.ui._row_action_selected_sid(), "")
        self.assertFalse(self.ui.settings_button.isEnabled())
        self.assertFalse(self.ui.open_button.isEnabled())
        self.ui.refresh_sessions()
        self.assertEqual(self.ui._row_action_selected_sid(), "")

        def visible_feedback():
            return "\n".join(label.text() for label in self.ui.findChildren(QLabel)
                             if label.isVisibleTo(self.ui))

        self.assertIn("重新选择", visible_feedback())
        self.assertIn("抖音飞鸽 · Store B", visible_feedback())
        self.ui.search_edit.setText("Store A")
        self.assertIn("不在当前筛选结果", visible_feedback())
        self.ui.search_edit.clear()
        self.assertIn("抖音飞鸽 · Store B", visible_feedback())
        with patch.object(self.registry, "list_sessions", side_effect=OSError("synthetic read failure")):
            self.ui.refresh_sessions()
            self.assertNotIn("绑定已变化", visible_feedback())
        self.ui.refresh_sessions()
        self.assertIn("抖音飞鸽 · Store B", visible_feedback())

        self.choose(sid)
        self.assertNotIn("绑定已变化", visible_feedback())
        self.ui.settings_button.click()
        self.assertEqual(self.host.settings_session_id, sid)
        self.host.tool_requested.emit.assert_called_once_with("shop_settings")
        self.ui.open_button.click()
        self.assertEqual(self.host.open_calls, [sid])
        self.assertEqual(self.registry.path.read_bytes(), verified_registry)

    def test_registry_read_failure_retains_table_selection_and_disables_actions_until_retry(self):
        self.choose(self.b["session_id"])
        with patch.object(self.registry, "list_sessions", side_effect=ValueError("synthetic private error")):
            self.ui.refresh_sessions()
            self.assertEqual(self.ui.table.rowCount(), 2)
            self.assertEqual(self.ui._selected_sid(), self.b["session_id"])
            self.assertFalse(self.ui.open_button.isEnabled())
            self.assertNotIn("private", self.ui.status_label.text())
        self.ui.refresh_sessions()
        self.assertTrue(self.ui.open_button.isEnabled())
        self.assert_read_only()

    def test_registry_replacement_follows_host_and_dispose_only_stops_own_timer(self):
        replacement = EmbeddedSessionRegistry(Path(self.folder.name) / "replaced.json")
        replacement.create("douyin", "Replacement")
        self.host.registry = replacement
        expected = replacement.path.read_bytes()
        self.ui.refresh_sessions()
        self.assertIs(self.ui.registry, replacement)
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(replacement.path.read_bytes(), expected)
        self.ui.dispose()
        self.assertFalse(self.ui.refresh_timer.isActive())
        self.host.dispose.assert_not_called()
        self.assertEqual(self.host.open_calls, [])


if __name__ == "__main__":
    unittest.main()
