"""Shop login display must not depend on automatic reception being enabled."""
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtCore import Qt, QPoint
from PyQt6.QtTest import QTest
from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import QApplication, QLabel

from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_reception_shop_manager import FakeNativeHost
from ui.reception_shop_manager import ReceptionShopManagerUI


class ShopManagerLoginStatusTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.session = self.registry.create("pinduoduo", "Synthetic store")
        self.sid = self.session["session_id"]
        self.registry.bind_verified_identity(self.sid, {
            "success": True, "platform": "pinduoduo", "shop_id": "shop-A", "user_id": "user-A"})
        self.host = FakeNativeHost(self.registry)
        self.host.open_session(self.sid)
        self.host.account_states[self.sid] = "verified"
        self.host._session_flags = Mock(return_value={"verified": True})
        self.host._fleet_store_text = lambda _state: "自动接待未运行"
        self.host.fleet = Mock()
        self.host.fleet.store_metadata.return_value = {"ready": False, "enabled": False}
        self.host.fleet.metadata.return_value = {"ready": 0, "preparing": 0}
        self.host.fleet.pdd.backend_session_binding.return_value = {"identity_verified": True}
        self.before = self.registry.path.read_bytes()
        self.ui = ReceptionShopManagerUI(self.host)

    def tearDown(self):
        self.ui.close()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def displayed(self):
        box = self.ui.table.cellWidget(0, 6)
        labels = box.findChildren(QLabel)
        return labels[-1].text(), box

    def test_verified_login_is_visible_even_when_reception_is_stopped(self):
        text, box = self.displayed()
        self.assertEqual(text, "已登录")
        item = self.ui.table.item(0, 6)
        self.assertIn("当前账号已核验", item.text())
        self.assertEqual(item.foreground().color().alpha(), 0)
        tooltip = QTextDocument()
        tooltip.setHtml(box.toolTip())
        self.assertTrue(tooltip.toPlainText().startswith(item.text() + '\n'))
        self.assertIn('不代表平台客服在线或自动接待正在运行', tooltip.toPlainText())
        self.assertEqual(box.accessibleName(), item.text())
        self.assertIn('不代表平台客服在线或自动接待正在运行', box.accessibleDescription())
        self.assertEqual(self.registry.path.read_bytes(), self.before)
        self.host.fleet.set_enabled.assert_not_called()

    def test_unknown_or_login_page_is_not_mislabeled_by_ready_flag(self):
        self.host._session_flags.return_value = {"verified": False}
        self.host.fleet.store_metadata.return_value = {"ready": True, "enabled": True}
        self.ui.refresh_sessions()
        self.assertEqual(self.displayed()[0], "待核验")
        self.assertIn("页面待核验", self.ui.table.item(0, 6).text())
        self.host.browsers[self.sid].current_route_kind = "login"
        self.ui.refresh_sessions()
        self.assertEqual(self.displayed()[0], "未登录")
        self.host.account_states[self.sid] = "mismatch"
        self.ui.refresh_sessions()
        self.assertEqual(self.displayed()[0], "账号不匹配")

    def test_expired_feige_session_identifies_the_store_to_reauthenticate(self):
        session = self.registry.create("douyin", "过期示例店")
        sid = session["session_id"]
        self.host.open_session(sid)
        self.host.account_states[sid] = "unverified"
        self.host._session_flags.side_effect = lambda store: (
            {"verified": False, "login_expired": True} if store["session_id"] == sid else {"verified": True})
        self.ui.refresh_sessions()
        row = next(i for i in range(self.ui.table.rowCount()) if self.ui._row_is_current(i, sid))
        box = self.ui.table.cellWidget(row, 6)
        self.assertEqual(box.findChildren(QLabel)[-1].text(), "登录过期")
        self.assertIn("重新登录", box.accessibleName())
        self.host.fleet.set_enabled.assert_not_called()

    def test_login_header_and_compact_account_explain_scope(self):
        header = self.ui.table.horizontalHeaderItem(6)
        self.assertEqual(header.text(), '在线状态')
        self.assertIn('不代表平台客服在线或自动接待正在运行', header.toolTip())
        self.ui.resize(480, 450)
        self.ui.show()
        self.app.processEvents()
        account = self.ui.table.cellWidget(0, 1)._compact_panel.findChild(QLabel, 'compact-shop-account')
        self.assertEqual(account.text(), '账号：已登录')
        self.assertIn('不代表平台客服在线或自动接待正在运行', account.toolTip())
        self.assertIn('不代表平台客服在线或自动接待正在运行', account.accessibleDescription())
        self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole), self.sid)
        self.assertEqual(self.registry.path.read_bytes(), self.before)
        self.host.fleet.set_enabled.assert_not_called()

    def test_pending_filter_keeps_existing_scope_and_explains_unknown(self):
        other = self.registry.create('douyin', 'Synthetic second')
        self.before = self.registry.path.read_bytes()
        self.host._session_flags.side_effect = lambda session: {
            'verified': session['session_id'] == self.sid,
            'pending': session['session_id'] != self.sid,
            'duty': False,
        }
        pending_index = self.ui.status_filter.findData('pending')
        self.assertEqual(self.ui.status_filter.itemText(pending_index), '未通过核验')
        for attr in (self.ui.status_filter.toolTip(), self.ui.status_filter.accessibleDescription(),
                     self.ui.status_filter.itemData(pending_index, Qt.ItemDataRole.ToolTipRole)):
            self.assertIn('未登录、待核验和账号不匹配', attr)
            self.assertIn('不代表已退出平台', attr)
        self.ui.status_filter.setCurrentIndex(pending_index)
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole), other['session_id'])
        self.assertEqual(self.ui.status_filter.currentData(), 'pending')
        self.assertEqual(self.registry.path.read_bytes(), self.before)
        self.host.fleet.set_enabled.assert_not_called()

    def test_status_updates_preserve_selected_shop_and_do_not_trust_partial_backend(self):
        self.host.account_states[self.sid] = "unverified"
        self.host._session_flags.return_value = {"verified": False}
        self.ui.refresh_sessions()
        self.ui.table.selectRow(0)
        self.assertNotIn("原消息引擎账号已核验", self.ui.table.item(0, 6).text())
        self.host._session_flags.return_value = {"verified": True}
        self.ui.refresh_sessions()
        self.assertEqual(self.displayed()[0], "已登录")
        self.assertEqual(self.ui._selected_sid(), self.sid)
        self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole), self.sid)
        self.assertEqual(self.registry.path.read_bytes(), self.before)

    def test_visible_account_mismatch_overrides_verified_backend(self):
        self.host._session_flags.return_value = {"verified": True}
        self.host.account_states[self.sid] = "mismatch"
        self.ui.refresh_sessions()
        self.assertEqual(self.displayed()[0], "账号不匹配")
        self.assertIn("账号不匹配", self.ui.table.item(0, 6).text())

    def test_login_page_error_and_ready_login_have_distinct_row_details(self):
        self.host.account_states[self.sid] = "unverified"
        self.host._session_flags.return_value = {"verified": False}
        self.host.browsers[self.sid].current_route_kind = "login"
        for state, detail, account in (("error", "登录页异常", "待核验"),
                                       ("ready", "登录页面", "未登录")):
            with self.subTest(state=state):
                self.host.page_states[self.sid] = (state, "")
                self.ui.refresh_sessions()
                displayed, box = self.displayed()
                self.assertEqual(displayed, account)
                self.assertIn(detail, box.toolTip())
                compact = self.ui.table.cellWidget(0, 1)._compact_panel.findChild(
                    QLabel, "compact-shop-account")
                self.assertIn(detail, compact.toolTip())
                self.ui.table.selectRow(0)
                self.ui._update_controls()
                self.assertEqual(self.ui.open_button.text(), "打开登录" if state == "ready" else "进入接待")
                if state == "ready":
                    self.assertIn("当前平台登录页", self.ui.open_button.accessibleDescription())
                    self.assertIn("当前二维码可用", self.ui.login_button.accessibleDescription())
        self.assertEqual(self.registry.path.read_bytes(), self.before)
        self.host.fleet.set_enabled.assert_not_called()

    def test_account_mismatch_does_not_claim_pause_without_receipt(self):
        self.host.account_states[self.sid] = "mismatch"
        self.host._fleet_store_text = lambda state: {
            "STOP_UNVERIFIED": "接待停止结果待核验",
            "PAUSED": "本店接待已暂停",
            "RUNNING": "自动接待运行中",
        }[state["phase"]]
        session = self.registry.get(self.sid)
        for phase, expected in (("STOP_UNVERIFIED", "接待停止结果待核验"),
                                ("PAUSED", "本店接待已暂停"),
                                ("RUNNING", "自动接待运行中")):
            with self.subTest(phase=phase):
                self.host.fleet.store_metadata.return_value = {
                    "phase": phase, "ready": phase == "RUNNING", "enabled": phase == "RUNNING"}
                row = self.ui._row(session)
                self.assertIn("账号不匹配", row[7])
                self.assertNotIn("已暂停", row[7])
                self.assertEqual(row[4], expected)
        self.assertEqual(self.registry.path.read_bytes(), self.before)
        self.host.fleet.set_enabled.assert_not_called()

    def test_mismatch_status_is_fully_visible_at_narrow_and_wide_widths(self):
        self.host.account_states[self.sid] = "mismatch"
        self.ui.show()
        self.ui.refresh_sessions()
        for width in (480, 1350):
            with self.subTest(width=width):
                self.ui.resize(width, 450)
                QTest.qWait(100)
                label = self.ui.table.cellWidget(0, 6).findChildren(QLabel)[-1]
                self.assertEqual(label.text(), "账号不匹配")
                self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
                self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole), self.sid)
                self.assertTrue(self.ui.table.item(0, 0).flags() & Qt.ItemFlag.ItemIsUserCheckable)
                if width == 480:
                    self.assertEqual(self.ui.table.horizontalScrollBar().maximum(), 0)
                    self.assertTrue(self.ui.table.isColumnHidden(6))
                    label = self.ui.table.cellWidget(0, 1)._compact_panel.findChild(QLabel, 'compact-shop-account')
                    self.assertEqual(label.text(), "账号：账号不匹配")
                    self.assertIn("账号：账号不匹配", label.toolTip())
                    self.assertGreaterEqual(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
                else:
                    self.assertFalse(self.ui.table.isColumnHidden(6))
                self.assertTrue(label.isVisible())
                viewport = self.ui.table.viewport()
                rect = label.rect().translated(label.mapTo(viewport, QPoint()))
                self.assertTrue(viewport.rect().contains(rect))

    def test_failed_identity_probe_is_unknown_not_logged_out(self):
        self.host.browsers[self.sid].current_route_kind = "login"
        self.host._session_flags.side_effect = RuntimeError("offline")
        self.ui.refresh_sessions()
        self.assertEqual(self.displayed()[0], "待核验")
        self.host._session_flags.side_effect = None
        for value in (None, {}, {"verified": None}):
            self.host._session_flags.return_value = value
            self.ui.refresh_sessions()
            self.assertEqual(self.displayed()[0], "待核验")

    def test_status_refresh_preserves_selection_and_scroll(self):
        for number in range(18):
            self.registry.create("douyin", f"Synthetic {number}")
        self.ui.resize(1000, 360)
        self.ui.show()
        self.ui.refresh_sessions()
        self.app.processEvents()
        row = next(i for i in range(self.ui.table.rowCount())
                   if self.ui.table.item(i, 0).data(Qt.ItemDataRole.UserRole) == self.sid)
        self.ui.table.selectRow(row)
        scroll = self.ui.table.verticalScrollBar()
        self.assertGreater(scroll.maximum(), 0)
        scroll.setValue(scroll.maximum() // 2)
        before = scroll.value()
        self.host._session_flags.return_value = {"verified": False}
        self.ui.refresh_sessions()
        self.assertEqual(self.ui._selected_sid(), self.sid)
        self.assertEqual(scroll.value(), before)

    def test_platform_header_keeps_checkbox_and_identity_on_narrow_page(self):
        self.ui.resize(480, 360)
        self.ui.show()
        self.app.processEvents()
        self.assertEqual(self.ui.table.horizontalHeaderItem(0).text(), "平台")
        platform = self.ui.table.item(0, 0)
        self.assertEqual(platform.data(Qt.ItemDataRole.UserRole), self.sid)
        self.assertTrue(platform.flags() & Qt.ItemFlag.ItemIsUserCheckable)


if __name__ == "__main__":
    unittest.main()
