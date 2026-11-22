"""Shop cards must disclose the actual fleet blocker without changing it."""
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QTextDocument
from PyQt6.QtWidgets import QApplication, QPushButton
from core.embedded_sessions import EmbeddedSessionRegistry
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI, _ShopElidedLabel


class ShopCardFleetBlockerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self.folder.name) / "sessions.json")
        self.ids = [self.registry.create(platform, name)["session_id"] for platform, name in (
            ("pinduoduo", "模拟拼多多 A"), ("pinduoduo", "模拟拼多多 B"),
            ("douyin", "模拟抖音 A"), ("douyin", "模拟抖音 B"))]
        self.ui = NativeReceptionUI(registry=self.registry, browser_factory=FakeBrowser,
                                    import_legacy=False, enable_identity_probe=False)
        self.ui.open_session(self.ids[0])
        self.ui.source_text.setPlainText("模拟未发送问题")
        self.ui.draft_text.setPlainText("模拟未发送草稿")
        self.page = self.ui.pages.currentWidget()
        self.ui.account_states[self.ids[1]] = "mismatch"
        self.states = {
            self.ids[0]: {"phase": "PAUSED", "reason": "SOURCE_OR_PAGE_NOT_READY", "enabled": False, "ready": False},
            self.ids[1]: {"phase": "PAUSED", "reason": "SOURCE_OR_PAGE_NOT_READY", "enabled": False, "ready": False},
            self.ids[2]: {"phase": "BLOCKED", "reason": "STORE_DELIVERY_UNVERIFIED", "enabled": False, "ready": False},
            self.ids[3]: {"phase": "STOP_UNVERIFIED", "reason": "EXPLICIT_PAUSE", "enabled": False, "ready": False},
        }
        self.fleet = SimpleNamespace(store_metadata=Mock(side_effect=lambda sid: self.states[sid]),
                                     start=Mock(), pause=Mock(), set_enabled=Mock(), set_ai_enabled=Mock())
        self.flags = {"verified": True, "duty": False, "pending": False,
                      "observing": False, "login_required": False}
        self.warnings = {}
        self.patches = [patch.object(self.ui, "fleet", self.fleet),
                        patch.object(self.ui, "_session_flags", return_value=self.flags),
                        patch.object(self.ui, "_receive_display_warning",
                                     side_effect=lambda sid: self.warnings.get(sid, ""))]
        for current in self.patches:
            current.start()

    def tearDown(self):
        self.ui._refresh_timer.stop()
        for current in reversed(self.patches):
            current.stop()
        self.ui.dispose()
        self.ui.deleteLater()
        self.app.processEvents()
        self.folder.cleanup()

    def _card(self, sid):
        item = next(self.ui.shop_list.item(i) for i in range(self.ui.shop_list.count())
                    if self.ui.shop_list.item(i).data(Qt.ItemDataRole.UserRole) == sid)
        card = self.ui.shop_list.itemWidget(item)
        state = next(label for label in card.findChildren(_ShopElidedLabel)
                     if label.full_text.startswith(("已登录", "未登录", "账号不匹配", "待核验")))
        return item, card, state

    def _refresh(self, warnings=None):
        self.warnings = warnings or {}
        self.ui._refresh_timer.stop()
        self.ui._refresh_pending = False
        self.ui.session_filter.setCurrentIndex(1)
        self.ui.refresh_sessions()

    def test_current_blockers_are_separate_for_each_shop(self):
        self._refresh()
        expected = (
            ("接待页面或消息来源未就绪", "接待已暂停"),
            ("接待页面或消息来源未就绪", "接待已暂停"),
            ("存在发送结果待核验", "结果待核验"),
            ("停止状态待核验", "结果待核验"),
        )
        for sid, (detail, state) in zip(self.ids, expected):
            with self.subTest(sid=sid):
                item, card, label = self._card(sid)
                self.assertIn(detail, label.full_text)
                self.assertIn(detail, item.data(Qt.ItemDataRole.AccessibleTextRole))
                self.assertEqual(card.findChild(QPushButton, "receptionCardState").text(), state)
                document = QTextDocument(); document.setHtml(item.toolTip())
                self.assertEqual(document.toPlainText(), item.data(Qt.ItemDataRole.AccessibleTextRole))
                for width in (180, 320):
                    card.resize(width, 80)
                    self.app.processEvents()
                    item, card, label = self._card(sid)
                    self.assertIn(detail, label.toolTip())
                    self.assertEqual(label.accessibleName(), label.full_text)
        self.assertIn("账号不匹配", self._card(self.ids[1])[2].full_text)
        self.assertNotIn("消息来源未就绪", self._card(self.ids[2])[2].full_text)
        _, _, source_label = self._card(self.ids[0])
        self.assertIn("本店未运行 · 接待页面或消息来源未就绪", source_label.full_text)
        self.assertNotIn("本店未运行", source_label.display_text)
        self.assertIn("接待页面或消息来源未就绪", source_label.display_text)
        source_label.resize(150, 18)
        source_label._refresh_elided_text()
        self.assertIn("接待", source_label.text())
        self.assertIn("本店未运行 · 接待页面或消息来源未就绪", source_label.toolTip())
        self.assertEqual(self.ui.current_session_id, self.ids[0])
        self.assertIs(self.ui.pages.currentWidget(), self.page)
        self.assertEqual(self.ui.source_text.toPlainText(), "模拟未发送问题")
        self.assertEqual(self.ui.draft_text.toPlainText(), "模拟未发送草稿")
        self.fleet.start.assert_not_called()
        self.fleet.pause.assert_not_called()
        self.fleet.set_enabled.assert_not_called()
        self.fleet.set_ai_enabled.assert_not_called()

    def test_receive_warning_and_blocker_are_both_retained(self):
        warnings = {self.ids[0]: "消息接收状态暂不可读取，请检查平台待回复",
                    self.ids[2]: "实时消息接收结果待核验，请检查平台待回复"}
        self._refresh(warnings)
        self.assertIn(warnings[self.ids[0]], self._card(self.ids[0])[2].full_text)
        self.assertIn("接待页面或消息来源未就绪", self._card(self.ids[0])[2].full_text)
        self.assertIn(warnings[self.ids[2]], self._card(self.ids[2])[2].full_text)
        self.assertIn("存在发送结果待核验", self._card(self.ids[2])[2].full_text)
        self.assertEqual(self._card(self.ids[2])[1].findChild(QPushButton, "receptionCardState").text(), "结果待核验")

    def test_explicit_pause_does_not_invent_a_source_failure(self):
        self.states[self.ids[0]] = {"phase": "PAUSED", "reason": "EXPLICIT_PAUSE", "enabled": False, "ready": False}
        self._refresh()
        item, card, label = self._card(self.ids[0])
        self.assertEqual(card.findChild(QPushButton, "receptionCardState").text(), "接待已暂停")
        self.assertNotIn("消息来源未就绪", label.full_text)
        self.assertNotIn("需要核对账号和消息源", item.data(Qt.ItemDataRole.AccessibleTextRole))

    def test_missing_or_invalid_fleet_core_fields_are_not_reported_as_off(self):
        sid = self.ids[0]
        for state in ({"phase": "OFF", "ready": False},
                      {"phase": "OFF", "enabled": None, "ready": False},
                      {"phase": "OFF", "enabled": False},
                      {"phase": None, "enabled": False, "ready": False}):
            with self.subTest(state=state):
                self.states[sid] = state
                self._refresh()
                item, card, label = self._card(sid)
                self.assertEqual(card.findChild(QPushButton, "receptionCardState").text(), "状态待核验")
                self.assertIn("本店接待状态待核验", label.full_text)
                self.assertIn("本店接待状态待核验", item.data(Qt.ItemDataRole.AccessibleTextRole))


if __name__ == "__main__":
    unittest.main()
