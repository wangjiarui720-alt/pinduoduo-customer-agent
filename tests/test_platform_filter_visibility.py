"""Sidebar platform filter follows the full fleet, not the catalog or search."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import unittest
import subprocess
import sys
import textwrap
from unittest.mock import patch

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from tests import test_native_reception as fixture


class PlatformFilterVisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.NativeReceptionTests.setUpClass()
        cls.app = fixture.NativeReceptionTests.app

    def setUp(self):
        self.fx = fixture.NativeReceptionTests("runTest")
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui = self.fx.ui
        self.registry = self.fx.registry
        self.ui.resize(1300, 700)
        self.ui.show()
        self.ui.open_session(self.fx.a["session_id"])
        self.ui.draft_text.setPlainText("保留未发送草稿")
        self.app.processEvents()

    def third(self):
        return self.registry.create("taobao", "第三平台店铺")

    def test_count_uses_shops_not_catalog_and_search_does_not_change_it(self):
        ui = self.ui
        ui.refresh_sessions()
        self.assertTrue(ui.platform_filter.isHidden())
        self.third()
        ui.refresh_sessions()
        self.assertFalse(ui.platform_filter.isHidden())
        page = ui.pages.currentWidget()
        ui.search.setText("测试店铺A")
        self.assertFalse(ui.platform_filter.isHidden())
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertEqual(ui.current_session_id, self.fx.a["session_id"])
        self.assertEqual(ui.draft_text.toPlainText(), "保留未发送草稿")

    def test_active_filter_stays_visible_after_fleet_shrinks(self):
        ui = self.ui
        third = self.third()
        ui.refresh_sessions()
        ui.platform_filter.setCurrentIndex(ui.platform_filter.findData("pinduoduo"))
        self.registry.remove(third["session_id"])
        ui.refresh_sessions()
        self.assertFalse(ui.platform_filter.isHidden())
        self.assertEqual(ui.platform_filter.currentData(), "pinduoduo")
        ui.platform_filter.setCurrentIndex(0)
        ui.refresh_sessions()
        self.assertTrue(ui.platform_filter.isHidden())

    def test_focus_and_popup_delay_hiding(self):
        ui = self.ui
        third = self.third()
        ui.refresh_sessions()
        with patch.object(ui.platform_filter, "hasFocus", return_value=True):
            self.registry.remove(third["session_id"])
            ui.refresh_sessions()
            self.assertFalse(ui.platform_filter.isHidden())
        with patch.object(ui.platform_filter.view(), "isVisible", return_value=True):
            ui.refresh_sessions()
            self.assertFalse(ui.platform_filter.isHidden())
        ui.refresh_sessions()
        self.assertTrue(ui.platform_filter.isHidden())

    def test_real_focus_leave_rechecks_after_fleet_shrinks(self):
        ui = self.ui
        third = self.third()
        ui.refresh_sessions()
        ui.platform_filter.setFocus(Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        self.assertTrue(ui.platform_filter.hasFocus())
        self.registry.remove(third["session_id"])
        ui.refresh_sessions()
        self.assertFalse(ui.platform_filter.isHidden())
        ui.search.setFocus(Qt.FocusReason.OtherFocusReason)
        for _ in range(30):
            if ui.platform_filter.isHidden():
                break
            QTest.qWait(50)
        self.assertTrue(ui.platform_filter.isHidden())
        self.assertTrue(ui.search.hasFocus())
        self.assertEqual(ui.draft_text.toPlainText(), "保留未发送草稿")

    def test_real_popup_close_rechecks_after_fleet_shrinks(self):
        ui = self.ui
        third = self.third()
        ui.refresh_sessions()
        ui.platform_filter.showPopup()
        self.app.processEvents()
        self.assertTrue(ui.platform_filter.view().isVisible())
        self.registry.remove(third["session_id"])
        ui.refresh_sessions()
        self.assertFalse(ui.platform_filter.isHidden())
        ui.platform_filter.hidePopup()
        ui.search.setFocus(Qt.FocusReason.OtherFocusReason)
        for _ in range(30):
            if ui.platform_filter.isHidden():
                break
            QTest.qWait(50)
        self.assertTrue(ui.platform_filter.isHidden())

    def test_failed_row_build_preserves_filter_visibility(self):
        ui = self.ui
        self.assertTrue(ui.platform_filter.isHidden())
        self.third()
        with patch.object(ui, "_platform_group_card", side_effect=RuntimeError("synthetic")):
            ui.refresh_sessions()
        self.assertTrue(ui._shop_list_read_failed)
        self.assertTrue(ui.platform_filter.isHidden())
        ui.refresh_sessions()
        self.assertFalse(ui.platform_filter.isHidden())

    def test_adding_panel_and_collapsed_sidebar_restore_current_visibility(self):
        ui = self.ui
        third = self.third()
        ui.refresh_sessions()
        page = ui.pages.currentWidget()
        ui._show_add_shop_sidebar()
        self.registry.remove(third["session_id"])
        ui.refresh_sessions()
        ui._close_add_shop_sidebar()
        self.assertTrue(ui.platform_filter.isHidden())
        ui.shops_button.click()
        self.third()
        ui.refresh_sessions()
        ui.shops_restore_button.click()
        self.assertFalse(ui.platform_filter.isHidden())
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertEqual(ui.draft_text.toPlainText(), "保留未发送草稿")

    def test_platform_count_change_preserves_scroll_and_active_page(self):
        ui = self.ui
        for i in range(15):
            self.registry.create("pinduoduo", f"测试店铺 {i}")
        third = self.third()
        ui.refresh_sessions()
        self.app.processEvents()
        bar = ui.shop_list.verticalScrollBar()
        self.assertGreater(bar.maximum(), 4)
        position = bar.maximum() // 2
        bar.setValue(position)
        page = ui.pages.currentWidget()
        self.registry.remove(third["session_id"])
        ui.refresh_sessions()
        self.assertEqual(bar.value(), position)
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertEqual(ui.current_session_id, self.fx.a["session_id"])
        self.assertEqual(ui.draft_text.toPlainText(), "保留未发送草稿")

    def test_full_fleet_read_failure_preserves_previous_visibility(self):
        ui = self.ui
        self.third()
        ui.refresh_sessions()
        self.assertFalse(ui.platform_filter.isHidden())
        ui.search.setText("测试店铺A")
        original = self.registry.list_sessions
        def failing(*args, **kwargs):
            if not args and not kwargs:
                raise OSError("synthetic aggregate failure")
            return original(*args, **kwargs)
        with patch.object(self.registry, "list_sessions", side_effect=failing):
            ui.refresh_sessions()
        self.assertFalse(ui.platform_filter.isHidden())
        self.assertFalse(ui._shop_list_read_failed)
        self.assertEqual(ui.draft_text.toPlainText(), "保留未发送草稿")

    def test_reentrant_aggregate_does_not_override_newer_search(self):
        ui = self.ui
        self.third()
        ui.refresh_sessions()
        ui.search.setText("测试店铺A")
        original = self.registry.list_sessions
        called = []
        def reentrant(*args, **kwargs):
            if not args and not kwargs and not called:
                called.append(True)
                ui.search.setText("测试店铺B")
                return []  # stale result from the previous search
            return original(*args, **kwargs)
        with patch.object(self.registry, "list_sessions", side_effect=reentrant):
            ui.refresh_sessions()
        self.assertTrue(called)
        self.assertEqual(ui.search.text(), "测试店铺B")
        self.assertFalse(ui.platform_filter.isHidden())
        self.assertEqual(ui.current_session_id, self.fx.a["session_id"])

    def test_reentrant_count_update_keeps_new_search_counts(self):
        ui = self.ui
        ui._auto_filter_done = True
        tab = ui.session_filter
        original_set_count = tab.set_count
        switched = []
        def flags(session):
            is_a = session['session_id'] == self.fx.a['session_id']
            return {'duty': is_a, 'verified': is_a, 'pending': not is_a,
                    'observing': False, 'login_required': False}
        def set_count(index, count):
            original_set_count(index, count)
            if index == 0 and not switched:
                switched.append(True)
                ui.search.setText('测试店铺B')
        with patch.object(ui, '_session_flags', side_effect=flags):
            ui.search.setText('测试店铺A')
            with patch.object(tab, 'set_count', side_effect=set_count):
                ui.refresh_sessions()
        self.assertEqual(ui.search.text(), '测试店铺B')
        self.assertEqual([tab._counts[i] for i in range(3)], [0, 0, 1])
        self.assertEqual(ui.current_session_id, self.fx.a['session_id'])
        self.assertEqual(ui.draft_text.toPlainText(), '保留未发送草稿')

    def test_filtered_fleet_changes_update_platform_visibility_without_rebuilding_rows(self):
        ui = self.ui
        ui.search.setText("测试店铺A")
        ui.search.setFocus(Qt.FocusReason.OtherFocusReason)
        self.app.processEvents()
        ui.refresh_sessions()
        self.assertTrue(ui.platform_filter.isHidden())
        page = ui.pages.currentWidget()
        generation = ui._shop_card_generation
        self.third()
        ui.refresh_sessions()
        self.assertFalse(ui.platform_filter.isHidden())
        self.assertEqual(ui._shop_card_generation, generation)
        third = next(s for s in self.registry.list_sessions() if s.get("platform") == "taobao")
        self.registry.remove(third["session_id"])
        ui.refresh_sessions()
        self.assertTrue(ui.platform_filter.isHidden())
        self.assertEqual(ui._shop_card_generation, generation)
        self.assertEqual(ui.current_session_id, self.fx.a["session_id"])
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertEqual(ui.draft_text.toPlainText(), "保留未发送草稿")

    def test_closing_with_filter_popup_and_pending_refresh_is_safe(self):
        # Run native Qt lifecycle checks separately so a failure cannot take
        # the test runner down or touch any live browser/profile.
        code = textwrap.dedent("""
            import tempfile
            from pathlib import Path
            from PyQt6 import sip
            from PyQt6.QtCore import QCoreApplication, QEvent
            from PyQt6.QtWidgets import QApplication
            from PyQt6.QtTest import QTest
            from core.embedded_sessions import EmbeddedSessionRegistry
            from tests.test_native_reception import FakeBrowser
            from ui.native_reception import NativeReceptionUI
            app = QApplication.instance() or QApplication([])
            with tempfile.TemporaryDirectory() as root:
                registry = EmbeddedSessionRegistry(Path(root) / 'sessions.json')
                for platform in ('douyin', 'pinduoduo', 'taobao'):
                    registry.create(platform, 'test')
                ui = NativeReceptionUI(registry=registry, browser_factory=FakeBrowser,
                                       import_legacy=False, enable_identity_probe=False)
                ui.show()
                app.processEvents()
                ui.platform_filter.showPopup()
                app.processEvents()
                assert ui.platform_filter.view().isVisible()
                ui._schedule_refresh()
                assert ui._refresh_pending and ui._refresh_timer.isActive()
                ui.close()
                ui.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                app.processEvents()
                assert sip.isdeleted(ui)
                QTest.qWait(350)
        """)
        # Avoid inheriting an unbounded environment block on Windows.
        env = {key: value for key, value in os.environ.items()
               if key.upper() in {'PATH', 'SYSTEMROOT', 'WINDIR', 'TEMP', 'TMP',
                                  'QT_QPA_PLATFORM', 'QT_SCALE_FACTOR'}}
        result = subprocess.run([sys.executable, '-X', 'utf8', '-c', code],
                                capture_output=True, text=True, errors='replace',
                                env=env, timeout=45)
        self.assertEqual(result.returncode, 0, result.stderr[-2500:])


if __name__ == "__main__":
    unittest.main()
