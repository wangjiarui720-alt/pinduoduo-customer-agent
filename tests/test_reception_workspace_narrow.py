"""Responsive workbench header with mocked shops and browser pages."""
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from unittest.mock import patch

from PyQt6.QtCore import QPoint, Qt
from PyQt6.QtGui import QGuiApplication
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QWidget, QVBoxLayout
from tests import test_reception_workspace_heading as heading_fixture


class WorkspaceNarrowTests(heading_fixture.ReceptionWorkspaceHeadingTests):
    def test_narrow_header_reaches_original_controls_without_zoom_or_page_changes(self):
        ui = self.ui
        page = ui.pages.currentWidget()
        title = ui.workspace_title
        combo = ui.page_zoom
        ui.draft_text.setPlainText('保留草稿')
        ui.source_text.setPlainText('保留客户问题')
        before = (ui.current_session_id, page, combo.currentIndex(), combo.interaction_scope)
        with patch.object(page, 'set_page_zoom', wraps=page.set_page_zoom) as zoom:
            for width in (800, 540, 460, 400, 320, 540, 800):
                ui.resize(width, 480)
                QTest.qWait(35)
                header = ui.workspace_header
                for widget in (title, combo):
                    rect = widget.rect().translated(widget.mapTo(header, QPoint()))
                    self.assertTrue(header.rect().contains(rect), (width, header.size(), rect))
                self.assertGreater(combo.width(), 0)
                self.assertIn('客服页面缩放', combo.accessibleName())
                self.assertIn(combo.currentText(), combo.toolTip())
                self.assertEqual(ui.current_session_id, before[0])
                self.assertIs(ui.pages.currentWidget(), before[1])
                self.assertEqual(combo.currentIndex(), before[2])
                self.assertEqual(combo.interaction_scope, before[3])
                self.assertEqual(ui.draft_text.toPlainText(), '保留草稿')
                self.assertEqual(ui.source_text.toPlainText(), '保留客户问题')
            zoom.assert_not_called()

    def test_popup_scope_and_focus_survive_resize_then_reject_old_store(self):
        ui = self.ui
        combo = ui.page_zoom
        combo.setFocus()
        combo.showPopup()
        self.app.processEvents()
        # Popup 可见性依赖窗口管理器：offscreen 弹层立即上报可见；windows
        # QPA 的后台测试进程没有键盘/鼠标焦点，Qt::Popup 打开即被 WM 关闭
        # （showPopup 无异常、view 容器就绪）。用例核心是 scope 在 resize 与
        # 切店过程中稳定，可见性只在能真实弹出的平台断言。
        if QGuiApplication.platformName() == 'offscreen':
            self.assertTrue(combo.view().isVisible())
        scope = combo.interaction_scope
        self.assertIsNotNone(scope)
        ui.resize(400, 480)
        QTest.qWait(35)
        if QGuiApplication.platformName() == 'offscreen':
            self.assertTrue(combo.view().isVisible())
        self.assertEqual(combo.interaction_scope, scope)
        ui.open_session(self.fx.b['session_id'])
        page_b = ui.browsers[self.fx.b['session_id']]
        with patch.object(page_b, 'set_page_zoom', wraps=page_b.set_page_zoom) as zoom:
            combo.setCurrentIndex(combo.findData(0.9))
            zoom.assert_not_called()

    def test_keyboard_zoom_after_resize_changes_current_browser_once(self):
        ui = self.ui
        page = ui.pages.currentWidget()
        combo = ui.page_zoom
        combo.setFocus()
        self.app.processEvents()
        self.assertTrue(combo.hasFocus())
        with patch.object(page, 'set_page_zoom', wraps=page.set_page_zoom) as zoom:
            ui.resize(400, 480)
            QTest.qWait(35)
            self.assertTrue(combo.hasFocus())
            zoom.assert_not_called()
            QTest.keyClick(combo, Qt.Key.Key_Down)
            zoom.assert_called_once()

    def test_shared_sidebar_and_ai_panel_preserve_page_and_zoom(self):
        ui = self.ui
        # Keep the shared sidebar host alive through the fixture's UI teardown.
        # The production main window likewise owns the sidebar for the UI's
        # lifetime; a temporary host would destroy Qt children prematurely.
        host = self.host = QWidget()
        host_layout = QVBoxLayout(host)
        sidebar = ui.mount_shared_shop_sidebar(host)
        host_layout.addWidget(sidebar)
        host.show()
        page = ui.pages.currentWidget()
        ui.ai_panel.show()
        for width in (800, 460, 320, 800):
            ui.resize(width, 480)
            QTest.qWait(35)
            rect = ui.page_zoom.rect().translated(ui.page_zoom.mapTo(ui.workspace_header, QPoint()))
            self.assertTrue(ui.workspace_header.rect().contains(rect), (width, rect))
            self.assertIs(ui.pages.currentWidget(), page)

    def test_closing_jve_recovers_width_without_losing_draft(self):
        ui = self.ui
        ui.resize(880, 600)
        ui.ai_button.setChecked(False)
        QTest.qWait(35)
        page = ui.pages.currentWidget()
        store = ui.current_session_id
        initial_width = page.width()
        initial_zoom = ui.page_zoom.currentIndex()

        ui.jve_shortcut.click()
        QTest.qWait(35)
        self.assertTrue(ui.ai_panel.isVisible())
        self.assertLess(page.width(), initial_width)
        ui.draft_text.setPlainText('unsent draft')
        self.assertIn('JVE', ui.page_zoom.toolTip())

        ui.jve_shortcut.click()
        QTest.qWait(35)
        self.assertTrue(ui.ai_panel.isHidden())
        self.assertEqual(page.width(), initial_width)
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertEqual(ui.current_session_id, store)
        self.assertEqual(ui.page_zoom.currentIndex(), initial_zoom)
        self.assertEqual(ui.draft_text.toPlainText(), 'unsent draft')

    def test_editor_focus_and_selection_survive_narrow_header_relayout(self):
        ui = self.ui
        ui.ai_panel.show()
        ui.draft_text.setPlainText('保留未发送的文字')
        ui.draft_text.setFocus()
        self.app.processEvents()
        cursor = ui.draft_text.textCursor()
        cursor.setPosition(2)
        cursor.setPosition(6, cursor.MoveMode.KeepAnchor)
        ui.draft_text.setTextCursor(cursor)
        self.assertTrue(ui.draft_text.hasFocus())
        selection = ui.draft_text.textCursor().selectedText()
        page = ui.pages.currentWidget()
        for width in (460, 320, 800):
            ui.resize(width, 480)
            QTest.qWait(35)
            self.assertTrue(ui.draft_text.hasFocus())
            self.assertEqual(ui.draft_text.textCursor().selectedText(), selection)
            self.assertEqual(ui.draft_text.toPlainText(), '保留未发送的文字')
            self.assertIs(ui.pages.currentWidget(), page)


if __name__ == '__main__':
    unittest.main()
