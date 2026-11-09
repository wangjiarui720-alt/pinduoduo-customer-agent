import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtCore import Qt, QPoint, QTimer
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QMessageBox, QPushButton, QLabel, QCheckBox

from core.embedded_sessions import EmbeddedSessionRegistry
from ui.reception_shop_manager import ReceptionShopManagerUI, _confirm_delete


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

    def test_compact_table_keeps_name_number_and_copy_usable_without_changing_shop(self):
        self.choose(self.a["session_id"])
        self.ui.show()
        for width in (480, 1000, 480):
            self.ui.resize(width, 525)
            self.app.processEvents()
            self.assertGreaterEqual(self.ui.table.columnWidth(1), 200)
            box = self.ui.table.cellWidget(self.row(self.a["session_id"]), 1)
            copy = next(button for button in box.findChildren(QPushButton) if button.text() == "复制")
            number = next(label for label in box.findChildren(QLabel) if label.text().startswith("本地ID"))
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
            (self.ui.batch_scroll, (self.ui.add_button, self.ui.delete_button,
                                   self.ui.start_all_button, self.ui.pause_all_button)),
            (self.ui.actions_scroll, (self.ui.open_button, self.ui.login_button, self.ui.rename_button,
                                     self.ui.settings_button, self.ui.strategy_button)),
        ):
            for control in controls:
                scroll.ensureWidgetVisible(control, 0, 0)
                self.app.processEvents()
                rect = control.rect().translated(control.mapTo(scroll.viewport(), QPoint()))
                self.assertTrue(scroll.viewport().rect().contains(rect), control.text() if hasattr(control, "text") else type(control).__name__)
            self.assertEqual(scroll.verticalScrollBar().maximum(), 0)
        header = self.ui.table.horizontalHeader().viewport()
        self.assertIs(self.ui.select_all_check.parentWidget(), header)
        self.assertTrue(header.rect().contains(self.ui.select_all_check.geometry()))
        # The narrow filter now wraps to show the same controls without scrolling.
        self.assertEqual(self.ui.filter_scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(self.ui._selected_sid(), self.a["session_id"])
        self.assert_read_only()

    def test_measured_row_controls_fit_both_switch_sizes_and_actions(self):
        self.ui.resize(1000, 525)
        self.ui.show()
        self.app.processEvents()
        row = self.row(self.a["session_id"])
        self.assertGreaterEqual(self.ui.table.rowHeight(row), 68)
        for column, size in ((3, (36, 20)), (5, (40, 22))):
            switch = self.ui.table.cellWidget(row, column).findChild(QCheckBox)
            self.assertEqual((switch.width(), switch.height()), size)
        strategy = self.ui.table.cellWidget(row, 4).findChild(QPushButton)
        self.assertLessEqual(strategy.width(), 110)
        self.assertGreaterEqual(strategy.height(), 28)
        self.assertEqual(strategy.font().pixelSize(), 12)
        copy = self.ui.table.cellWidget(row, 1).findChild(QPushButton)
        self.assertEqual(copy.font().pixelSize(), 11)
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

    def test_delete_cancel_has_no_host_or_registry_side_effect(self):
        self.host.delete_session = Mock()
        self.ui._check_visible(True)
        with patch("ui.reception_shop_manager._confirm_delete", return_value=QMessageBox.StandardButton.Cancel) as question:
            self.ui.delete_checked()
        self.assertIn("Store A", question.call_args.args[2])
        self.assertIn("Store B", question.call_args.args[2])
        self.assertIn("删除可能暂时无法完成", question.call_args.args[2])
        self.assertIn("请先核对平台状态", question.call_args.args[2])
        self.host.delete_session.assert_not_called()
        self.assert_read_only()

    def test_row_strategy_routes_exact_store_without_opening_chat(self):
        self.host.tool_requested = Mock()
        self.ui.table.cellWidget(self.row(self.b["session_id"]), 4).findChild(QPushButton).click()
        self.assertEqual(self.host.strategy_session_id, self.b["session_id"])
        self.host.tool_requested.emit.assert_called_once_with("shop_strategy")
        self.assert_read_only()

    def test_copy_local_number_uses_sidecar_not_official_identity(self):
        sid = self.a["session_id"]
        number = self.ui._local_ids[sid]
        self.ui._copy_local_id(sid, number)
        self.assertEqual(QApplication.clipboard().text(), str(number))
        self.assertNotEqual(QApplication.clipboard().text(), "official-A")
        self.ui.search_edit.setText(str(number))
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole), sid)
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

    def test_batch_delete_excludes_hidden_selection_and_preserves_active_chat(self):
        self.host.delete_session = Mock()
        self.ui._check_visible(True)
        self.host.current_session_id = self.b["session_id"]
        self.ui.search_edit.setText("Store A")
        with patch("ui.reception_shop_manager._confirm_delete", return_value=QMessageBox.StandardButton.Yes) as question:
            self.ui.delete_checked()
        self.assertNotIn("Store B", question.call_args.args[2])
        self.host.delete_session.assert_called_once_with(self.a["session_id"])
        self.assertEqual(self.host.current_session_id, self.b["session_id"])
        self.assertEqual(self.host.open_calls, [])
        self.assertEqual(self.registry.path.read_bytes(), self.before)
        self.assertIn("尚未完成", self.ui.status_label.text())

    def test_batch_delete_skips_account_bound_during_confirmation(self):
        self.host.delete_session = Mock()
        self.ui._check_visible(True)
        original = self.b["session_id"]

        def confirm(*_args):
            self.registry.bind_verified_identity(original, {
                "success": True, "platform": "douyin", "shop_id": "new-shop", "user_id": "new-operator",
            })
            return QMessageBox.StandardButton.Yes

        with patch("ui.reception_shop_manager._confirm_delete", side_effect=confirm):
            self.ui.delete_checked()
        self.host.delete_session.assert_called_once_with(self.a["session_id"])
        self.assertIn(original, self.ui._checked_sessions)
        self.assertNotIn(self.a["session_id"], self.ui._checked_sessions)
        self.assertIn("1 个店铺身份或状态已变化", self.ui.status_label.text())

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

    def test_delete_binding_read_failure_does_not_submit(self):
        self.host.delete_session = Mock()
        self.ui.table.item(self.row(self.a["session_id"]), 0).setCheckState(Qt.CheckState.Checked)

        def confirm(*_args):
            self.registry.get = Mock(side_effect=OSError("synthetic failure"))
            return QMessageBox.StandardButton.Yes

        with patch("ui.reception_shop_manager._confirm_delete", side_effect=confirm):
            self.ui.delete_checked()
        self.host.delete_session.assert_not_called()
        self.assertIn(self.a["session_id"], self.ui._checked_sessions)
        self.assertIn("未完成删除", self.ui.status_label.text())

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

    def test_row_delete_targets_clicked_row_even_when_another_row_checked(self):
        self.host.delete_session = Mock()
        self.ui._row_snapshot = None
        self.ui.refresh_sessions()
        self.ui.table.item(self.row(self.a["session_id"]), 0).setCheckState(Qt.CheckState.Checked)
        buttons = self.ui.table.cellWidget(self.row(self.b["session_id"]), 7).findChildren(QPushButton)
        with patch("ui.reception_shop_manager._confirm_delete", return_value=QMessageBox.StandardButton.Yes):
            next(b for b in buttons if b.text() == "删除").click()
        self.host.delete_session.assert_called_once_with(self.b["session_id"])
        self.assertIn(self.a["session_id"], self.ui._checked_sessions)
        self.assert_read_only()

    def test_checkbox_survives_row_refresh_and_select_all_only_changes_visible_rows(self):
        self.ui.table.item(self.row(self.a["session_id"]), 0).setCheckState(Qt.CheckState.Checked)
        self.host.page_states[self.a["session_id"]] = ("loading", "")
        self.ui.refresh_sessions()
        self.assertEqual(self.ui.table.item(self.row(self.a["session_id"]), 0).checkState(), Qt.CheckState.Checked)
        self.ui.search_edit.setText("Store B")
        self.ui._check_visible(True)
        self.ui._check_visible(False)
        self.assertEqual(self.ui._checked_sessions, {self.a["session_id"]})
        self.ui.reset_filters()
        self.assertEqual(self.ui.select_all_check.checkState(), Qt.CheckState.PartiallyChecked)
        self.assert_read_only()

    def test_platform_and_live_status_filters_do_not_open_or_mutate_shops(self):
        self.ui.platform_filter.setCurrentIndex(self.ui.platform_filter.findData("douyin"))
        self.assertEqual(self.ui.table.rowCount(), 1)
        self.assertEqual(self.ui.table.item(0, 0).data(Qt.ItemDataRole.UserRole), self.b["session_id"])
        self.ui.status_filter.setCurrentIndex(self.ui.status_filter.findData("verified"))
        self.assertEqual(self.ui.table.rowCount(), 0)
        self.ui.reset_filters()
        self.assertEqual(self.ui.table.rowCount(), 2)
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

    def test_constructor_and_timer_only_list_existing_profiles_and_saved_preferences(self):
        self.assertIs(self.ui.registry, self.host.registry)
        self.assertEqual(self.ui.table.rowCount(), 2)
        self.assertEqual(self.ui.table.item(self.row(self.a["session_id"]), 0).text(), "拼多多")
        self.assertEqual(self.ui.table.item(self.row(self.b["session_id"]), 0).text(), "抖音")
        self.assertEqual(self.ui.table.item(self.row(self.a["session_id"]), 5).text(), "开启（偏好）")
        self.assertEqual(self.ui.table.item(self.row(self.b["session_id"]), 5).text(), "关闭（偏好）")
        self.assertIn("待页面核验", self.ui.table.item(self.row(self.a["session_id"]), 6).text())
        self.ui.refresh_timer.timeout.emit()
        self.ui.refresh_button.click()
        self.assert_read_only()

    def test_search_and_row_selection_never_open_change_active_shop_or_saved_flags(self):
        self.ui.search_edit.setText("抖音")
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
