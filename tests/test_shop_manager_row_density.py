import unittest
from unittest.mock import patch
from PyQt6.QtCore import QPoint, Qt, QEvent
from PyQt6 import sip
from PyQt6.QtGui import QFont, QFontDatabase
from pathlib import Path
from PyQt6.QtWidgets import QApplication, QLabel, QPushButton, QScrollArea, QWidget
from tests import test_reception_shop_manager as fixtures

class ShopManagerRowDensityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        chinese_font = Path('C:/Windows/Fonts/msyh.ttc')
        if chinese_font.is_file():
            QFontDatabase.addApplicationFont(str(chinese_font))

    def setUp(self):
        self.case = fixtures.ReceptionShopManagerTests(methodName='test_measured_row_controls_fit_both_switch_sizes_and_actions')
        self.case.app = self.app
        self.case.setUp()
        self.ui, self.a, self.host, self.registry = self.case.ui, self.case.a, self.case.host, self.case.registry

    def tearDown(self):
        self.case.tearDown()

    def row(self, sid):
        return self.case.row(sid)

    def choose(self, sid):
        return self.case.choose(sid)

    def assert_read_only(self):
        return self.case.assert_read_only()

    def test_filter_search_expands_to_use_wide_toolbar(self):
        self.ui.resize(1350, 650)
        self.ui.show()
        self.app.processEvents()
        toolbar = self.ui.filter_scroll
        self.assertEqual(toolbar.horizontalScrollBar().maximum(), 0)
        right = self.ui.reset_button.mapTo(toolbar.viewport(), QPoint(self.ui.reset_button.width(), 0)).x()
        self.assertLessEqual(toolbar.viewport().width() - right, 4)
        self.assert_read_only()

    def test_long_local_id_keeps_status_and_copy_visible_in_wide_layout(self):
        sid = self.a['session_id']
        with patch('core.reception_shop_directory.ReceptionShopDirectory.synchronize',
                   return_value={sid: 1234567890123456789}):
            self.ui.refresh_sessions()
        self.ui.resize(1000, 650); self.ui.show(); self.app.processEvents()
        box = self.ui.table.cellWidget(self.row(sid), 1)
        status = box.findChild(QLabel, 'wide-shop-reception-status')
        copy = next(button for button in box.findChildren(QPushButton) if button.text() == '复制')
        self.assertGreaterEqual(status.width(), status.fontMetrics().horizontalAdvance('接待：…'))
        self.assertTrue(box.rect().contains(copy.geometry()))
        from PyQt6.QtGui import QTextDocument
        document = QTextDocument()
        document.setHtml(status.toolTip())
        self.assertTrue(document.toPlainText().startswith('接待：'))
        self.assert_read_only()

    def test_wide_action_buttons_fit_large_fonts_and_can_be_reached(self):
        self.ui.show(); self.ui.activateWindow(); self.app.processEvents(); self.choose(self.a['session_id'])
        for width in (860, 1000, 1350):
            self.ui.resize(width, 650); self.app.processEvents()
            for pt in (9, 20, 24, 32, 9):
                with self.subTest(width=width, pt=pt):
                    self.ui.setFont(QFont('Microsoft YaHei', pt)); self.app.processEvents()
                    table = self.ui.table
                    row = self.row(self.a['session_id'])
                    table.scrollTo(table.model().index(row, 7)); self.app.processEvents()
                    cell = table.cellWidget(row, 7)
                    buttons = cell.findChildren(QPushButton)
                    self.assertEqual([button.text() for button in buttons], ['设置', '删除'])
                    for button in buttons:
                        table.scrollTo(table.model().index(row, 7)); self.app.processEvents()
                        self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text()))
                        self.assertGreaterEqual(button.height(), button.fontMetrics().height())
                        rect = button.rect().translated(button.mapTo(table.viewport(), QPoint()))
                        self.assertTrue(table.viewport().rect().contains(rect), (width, pt, button.text(), rect))
                        if button.isEnabled():
                            self.ui.search_edit.setFocus(); self.app.processEvents()
                            table.horizontalScrollBar().setValue(0)
                            button.setFocus(); self.app.processEvents(); self.app.processEvents()
                            self.assertTrue(button.hasFocus())
                            rect = button.rect().translated(button.mapTo(table.viewport(), QPoint()))
                            self.assertTrue(table.viewport().rect().contains(rect), ('focus', width, pt, button.text(), rect))
                    self.assertEqual(self.ui._selected_sid(), self.a['session_id'])
        self.assert_read_only()

    def test_wide_action_focus_does_not_override_later_scroll_or_selection(self):
        self.ui.resize(860, 650); self.ui.show(); self.ui.activateWindow(); self.app.processEvents()
        self.choose(self.a['session_id']); self.app.processEvents()
        table = self.ui.table
        button = table.cellWidget(self.row(self.a['session_id']), 7).findChildren(QPushButton)[0]
        bar = table.horizontalScrollBar()
        self.assertGreater(bar.maximum(), 20)
        self.ui.search_edit.setFocus(); self.app.processEvents()
        bar.setValue(0); button.setFocus(); bar.setValue(20)
        self.app.processEvents(); self.app.processEvents()
        self.assertEqual(bar.value(), 20)
        self.ui.search_edit.setFocus(); self.app.processEvents()
        bar.setValue(0); button.setFocus()
        self.choose(self.case.b['session_id'])
        self.app.processEvents(); self.app.processEvents()
        self.assertEqual(bar.value(), 0)
        self.assertEqual(self.ui._selected_sid(), self.case.b['session_id'])
        self.assert_read_only()
    def test_compact_large_font_controls_are_reachable_without_clipping(self):
        self.ui.resize(480, 700); self.ui.show(); self.app.processEvents()
        self.choose(self.a['session_id'])
        for pt in (9, 20, 24, 32, 9):
            self.ui.setFont(QFont('Microsoft YaHei', pt)); self.app.processEvents()
            self.ui.table.doItemsLayout(); self.app.processEvents()
            row = self.row(self.a['session_id'])
            box = self.ui.table.cellWidget(row, 1)
            panel = box._compact_panel
            toolbar = panel.findChild(QScrollArea)
            self.assertIsNotNone(toolbar)
            self.assertGreaterEqual(box.height(), box.minimumSizeHint().height())
            for name in ('compact-shop-auto', 'compact-shop-ai', 'compact-shop-strategy', 'compact-shop-settings', 'compact-shop-delete'):
                control = panel.findChild(QWidget, name)
                self.assertIsNotNone(control)
                if isinstance(control, QPushButton):
                    self.assertGreaterEqual(control.height(), control.fontMetrics().height())
                    self.assertGreaterEqual(control.width(), control.fontMetrics().horizontalAdvance(control.text()))
                toolbar.ensureWidgetVisible(control); self.app.processEvents()
                rect = control.rect().translated(control.mapTo(toolbar.viewport(), QPoint()))
                self.assertTrue(toolbar.viewport().rect().contains(rect), (pt, name, rect))
                if control.isEnabled():
                    toolbar.horizontalScrollBar().setValue(0)
                    control.setFocus(); self.app.processEvents(); self.app.processEvents()
                    rect = control.rect().translated(control.mapTo(toolbar.viewport(), QPoint()))
                    self.assertTrue(toolbar.viewport().rect().contains(rect), (pt, name, rect))
            self.assertEqual(self.ui._selected_sid(), self.a['session_id'])
        self.assert_read_only()

    def test_compact_resizes_settle_without_losing_selection(self):
        self.ui.show(); self.app.processEvents(); self.choose(self.a['session_id'])
        for pt in (9, 20, 32):
            self.ui.setFont(QFont('Microsoft YaHei', pt))
            for width in (320, 480, 849, 1000, 320):
                for height in (300, 650):
                    self.ui.resize(width, height)
                    states = []
                    for _ in range(30):
                        self.app.processEvents()
                        states.append((self.ui.table.viewport().size(), self.ui.table.verticalHeader().defaultSectionSize(),
                                       self.ui.table.verticalScrollBar().maximum()))
                    self.assertTrue(all(x == states[-1] for x in states[-10:]), (pt, width, height))
                    self.assertEqual(self.ui._selected_sid(), self.a['session_id'])
        self.assert_read_only()
    def test_wide_density_font_changes_and_compact_switch_preserve_scope(self):
        self.ui.resize(1350, 650); self.ui.show(); self.app.processEvents()
        sid = self.a['session_id']; self.choose(sid); row = self.row(sid)
        for pt in (9, 20, 24, 32, 9):
            font = QFont('Microsoft YaHei', pt); self.ui.setFont(font); self.app.processEvents()
            self.ui.table.doItemsLayout(); self.app.processEvents()
            box = self.ui.table.cellWidget(row, 1)
            labels = [x for x in box.findChildren(QLabel) if x.isVisibleTo(box)]
            copy = next(x for x in box.findChildren(QPushButton) if x.text() == '复制')
            self.assertGreaterEqual(box.height(), box.minimumSizeHint().height())
            for widget in labels + [copy]:
                self.assertTrue(box.rect().contains(widget.rect().translated(widget.mapTo(box, QPoint()))))
                self.assertGreaterEqual(widget.height(), widget.fontMetrics().height())
            self.assertEqual(self.ui._selected_sid(), sid)
        self.assertEqual(self.ui.table.rowHeight(row), 60)
        self.ui.resize(480, 650); self.app.processEvents()
        self.assertEqual(self.ui.table.rowHeight(row), 160)
        self.ui.resize(1350, 650); self.app.processEvents()
        self.assertEqual(self.ui.table.rowHeight(row), 60)
        self.assertEqual(self.ui._selected_sid(), sid)
        self.assert_read_only()
    def test_font_change_preserves_visible_anchor_and_selection(self):
        for i in range(18): self.registry.create('douyin', '模拟店' + str(i))
        self.ui.refresh_sessions(); self.ui.resize(1350, 520); self.ui.show(); self.app.processEvents()
        sid = self.a['session_id']; self.choose(sid)
        scroll=self.ui.table.verticalScrollBar(); scroll.setValue(scroll.maximum() // 2); self.app.processEvents()
        row=self.ui.table.rowAt(0); offset=-self.ui.table.rowViewportPosition(row)
        self.assertGreaterEqual(row, 0)
        self.ui.setFont(QFont('Microsoft YaHei', 32));self.app.processEvents(); self.ui.table.doItemsLayout();self.app.processEvents()
        self.assertEqual(self.ui.table.rowAt(0),row)
        self.assertEqual(-self.ui.table.rowViewportPosition(row),offset)
        self.assertEqual(self.ui._selected_sid(),sid)
        self.assertEqual(self.host.open_calls, [])

    def test_long_name_is_retained_and_reception_status_not_cut_vertically(self):
        long_name = '测试店名' * 19
        self.registry.rename(self.a['session_id'], long_name)
        before = self.registry.path.read_bytes()
        self.ui.refresh_sessions(); self.ui.resize(1350, 650); self.ui.show();self.app.processEvents()
        self.choose(self.a['session_id']);row=self.row(self.a['session_id'])
        box=self.ui.table.cellWidget(row,1)
        name=box.findChild(QLabel, 'manager-shop-name')
        self.assertIsNotNone(name)
        self.assertEqual(name.accessibleName(), long_name)
        self.assertTrue(name.text().endswith('…'))
        status=next(label for label in box.findChildren(QLabel) if label.objectName()=='wide-shop-reception-status')
        self.assertIn(long_name,name.toolTip())
        self.assertGreaterEqual(name.height(),name.fontMetrics().height())
        self.assertGreaterEqual(status.height(),status.fontMetrics().height())
        self.assertTrue(box.rect().contains(status.rect().translated(status.mapTo(box,QPoint()))))
        self.assertEqual(self.ui._selected_sid(),self.a['session_id'])
        self.assertEqual(self.registry.path.read_bytes(),before)



    def test_reentrant_selection_and_scroll_are_not_overwritten_by_font_change(self):
        for i in range(18):
            self.registry.create('douyin', '模拟店' + str(i))
        self.ui.refresh_sessions(); self.ui.resize(1350, 520); self.ui.show(); self.app.processEvents()
        self.choose(self.a['session_id'])
        table = self.ui.table
        scroll = table.verticalScrollBar()
        scroll.setValue(scroll.maximum() // 3); self.app.processEvents()
        original = table.doItemsLayout
        calls = []
        def switch_and_scroll():
            original()
            if not calls:
                calls.append(True)
                self.choose(self.case.b['session_id'])
                scroll.setValue(scroll.maximum())
        with patch.object(table, 'doItemsLayout', side_effect=switch_and_scroll):
            self.ui.setFont(QFont('Microsoft YaHei', 32))
        self.app.processEvents()
        self.assertTrue(calls)
        self.assertEqual(self.ui._selected_sid(), self.case.b['session_id'])
        self.assertEqual(scroll.value(), scroll.maximum())
        self.assertEqual(self.host.open_calls, [])

    def test_compact_font_change_does_not_restore_wide_scope(self):
        for i in range(18): self.registry.create('douyin', '模拟店' + str(i))
        self.ui.refresh_sessions(); self.ui.resize(480, 520); self.ui.show(); self.app.processEvents()
        self.choose(self.a['session_id'])
        table=self.ui.table; scroll=table.verticalScrollBar(); original=table.doItemsLayout
        scroll.setValue(scroll.maximum() // 3); self.app.processEvents(); calls=[]
        def switch():
            original()
            if not calls:
                calls.append(True); self.ui.resize(1350, 520); self.app.processEvents()
                self.choose(self.case.b['session_id']); scroll.setValue(scroll.maximum())
        with patch.object(table, 'doItemsLayout', side_effect=switch):
            self.ui.setFont(QFont('Microsoft YaHei', 24))
        self.app.processEvents()
        self.assertTrue(calls)
        self.assertEqual(self.ui._selected_sid(), self.case.b['session_id'])
        self.assertEqual(scroll.value(), scroll.maximum())

    def test_width_change_reentrant_selection_and_scroll_win(self):
        for i in range(18): self.registry.create('douyin', '模拟店' + str(i))
        self.ui.refresh_sessions(); self.ui.resize(1350, 520); self.ui.show(); self.app.processEvents()
        self.choose(self.a['session_id'])
        table=self.ui.table; scroll=table.verticalScrollBar(); original=table.doItemsLayout
        scroll.setValue(scroll.maximum() // 3); self.app.processEvents(); calls=[]
        def switch():
            original()
            if not calls:
                self.choose(self.case.b['session_id']); scroll.setValue(scroll.maximum()); calls.append(scroll.value())
        with patch.object(table, 'doItemsLayout', side_effect=switch):
            self.ui.resize(480, 520); self.app.processEvents()
        self.app.processEvents()
        self.assertTrue(calls)
        self.assertEqual(self.ui._selected_sid(), self.case.b['session_id'])
        self.assertEqual(scroll.value(), calls[0])

    def test_reentrant_width_crossing_eventually_uses_actual_width(self):
        self.ui.resize(1350, 520); self.ui.show(); self.app.processEvents()
        table=self.ui.table; original=table.doItemsLayout; calls=[]
        def reverse():
            original()
            if not calls:
                calls.append(True)
                self.ui.resize(1350, 520)
                self.app.processEvents()
                self.ui._fit_name_column()
        with patch.object(table, 'doItemsLayout', side_effect=reverse):
            self.ui.resize(480, 520); self.app.processEvents()
        for _ in range(10): self.app.processEvents()
        self.assertTrue(calls)
        self.assertFalse(self.ui._compact_mode)
        self.assertFalse(table.isColumnHidden(3))

    def test_reentrant_width_retry_is_bounded(self):
        self.ui.resize(1350, 520); self.ui.show(); self.app.processEvents()
        table=self.ui.table; original=table.doItemsLayout; calls=[]
        def reverse():
            original(); calls.append(True)
            self.ui.resize(1350 if self.ui.width() < 850 else 480, 520)
            self.app.processEvents(); self.ui._fit_name_column()
        with patch.object(self.ui, '_queue_fit_name_column', wraps=self.ui._queue_fit_name_column) as queue, \
             patch.object(table, 'doItemsLayout', side_effect=reverse):
            self.ui.resize(480, 520)
            for _ in range(30): self.app.processEvents()
        self.assertLessEqual(queue.call_count, 1)

    def test_dispose_cancels_deferred_width_retry(self):
        self.ui.resize(1350, 520); self.ui.show(); self.app.processEvents()
        with patch.object(self.ui, '_fit_name_column') as fit:
            self.ui._queue_fit_name_column()
            self.assertTrue(self.ui._fit_name_retry_timer.isActive())
            self.ui.dispose()
            for _ in range(5): self.app.processEvents()
            fit.assert_not_called()


    def test_font_change_ignores_deleted_qt_table_only(self):
        self.ui.resize(1350, 520); self.ui.show(); self.app.processEvents()
        table = self.ui.table
        real_isdeleted = sip.isdeleted
        destroyed = []
        def deleted(obj):
            return (bool(destroyed) and obj is table) or real_isdeleted(obj)
        def disappear():
            destroyed.append(True)
            raise RuntimeError('wrapped C/C++ object has been deleted')
        with patch('ui.reception_shop_manager.sip.isdeleted', side_effect=deleted), \
             patch.object(table, 'doItemsLayout', side_effect=disappear):
            self.ui.changeEvent(QEvent(QEvent.Type.FontChange))
        self.assertTrue(destroyed)
        with patch.object(table, 'doItemsLayout', side_effect=RuntimeError('other failure')):
            with self.assertRaisesRegex(RuntimeError, 'other failure'):
                self.ui.changeEvent(QEvent(QEvent.Type.FontChange))
