import unittest
from unittest.mock import patch
from PyQt6.QtCore import QCoreApplication, QEvent, QRect
from PyQt6.QtTest import QSignalSpy
from PyQt6.QtWidgets import QApplication, QWidget
from PyQt6 import sip
from ui.native_reception import _HumanInterventionPopup

class AnchorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.window = QWidget()
        self.window.setGeometry(20, 20, 500, 400)
        self.window.show()
        self.app.processEvents()
        self.popup = _HumanInterventionPopup(self.window)
        self.rows = [{'sid':'fake', 'shop':'fake', 'headline':'fake', 'wait':0}]
        self.popup.set_rows(self.rows)
        self.popup._toggle_rows()  # 默认收起，测试里展开
        self.app.processEvents()

    def tearDown(self):
        if not sip.isdeleted(self.window):
            self.window.close()
            self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()

    def test_move_and_resize_with_identical_data(self):
        before = self.popup.pos()
        self.window.move(200, 150)
        self.window.resize(400, 300)
        self.app.processEvents()
        after = self.popup.pos()
        self.assertNotEqual(before, after)
        self.popup.set_rows(self.rows)
        self.assertEqual(after, self.popup.pos())

    def test_navigation_guard_expires_when_alert_rows_change(self):
        guards = []
        popup = _HumanInterventionPopup(self.window, is_current=lambda row: True,
            on_jump=lambda sid, *, guard, conversation_id, message_id:
                guards.append((sid, guard)))
        rows = [{'sid': 'shop', 'shop': '模拟店', 'headline': '旧提醒', 'wait': 0}]
        popup.set_rows(rows)
        popup._activate_item(popup._model.index(0, 0))
        self.assertEqual(len(guards), 1)
        self.assertTrue(guards[0][1]())
        popup.set_rows([dict(rows[0], headline='新提醒')])
        self.assertFalse(guards[0][1]())

    def test_wait_tick_does_not_cancel_same_clue_navigation(self):
        guards = []
        popup = _HumanInterventionPopup(self.window, is_current=lambda row: True,
            on_jump=lambda sid, *, guard, conversation_id, message_id: guards.append(guard))
        rows = [{'sid': 'shop', 'shop': '模拟店', 'headline': '提醒', 'wait': 0}]
        popup.set_rows(rows)
        popup._activate_item(popup._model.index(0, 0))
        popup.set_rows([dict(rows[0], wait=1)])
        self.assertEqual(len(guards), 1)
        self.assertTrue(guards[0]())

    def test_refresh_of_same_rows_preserves_scroll_position(self):
        rows = [{'sid': 'fake', 'shop': 'fake', 'headline': f'线索 {i}', 'wait': 0}
                for i in range(40)]
        self.popup.set_rows(rows)
        self.app.processEvents()
        bar = self.popup._scroll.verticalScrollBar()
        self.assertGreater(bar.maximum(), 0)
        bar.setValue(bar.maximum() // 2)
        before = bar.value()
        rows = [dict(row, wait=60) for row in rows]
        self.popup.set_rows(rows)
        self.app.processEvents()
        self.assertEqual(bar.value(), before)

    def test_wait_update_keeps_selected_row_without_resetting_model(self):
        rows = [{'sid': 'shop', 'shop': '模拟店', 'headline': f'线索 {i}', 'wait': 0}
                for i in range(40)]
        self.popup.set_rows(rows)
        self.app.processEvents()
        view = self.popup._scroll
        view.setCurrentIndex(self.popup._model.index(20, 0))
        view.scrollTo(view.currentIndex())
        self.app.processEvents()
        before_scroll = view.verticalScrollBar().value()
        resets = QSignalSpy(self.popup._model.modelReset)
        changes = QSignalSpy(self.popup._model.dataChanged)
        self.popup.set_rows([dict(row, wait=60) for row in rows])
        self.app.processEvents()
        self.assertEqual(len(resets), 0)
        self.assertEqual(len(changes), 1)
        self.assertEqual(view.currentIndex().row(), 20)
        self.assertEqual(view.verticalScrollBar().value(), before_scroll)
        self.assertIn('1 分钟前', self.popup._model.index(20, 0).data())

    def test_inserted_row_keeps_same_visible_bound_clue(self):
        rows = [{'sid': 'shop', 'shop': '模拟店', 'headline': f'线索 {i}', 'wait': 0,
                 'conversation_id': f'c-{i}', '_binding': ('shop', 'identity'), '_identity_epoch': 1}
                for i in range(40)]
        self.popup.set_rows(rows)
        self.app.processEvents()
        bar = self.popup._scroll.verticalScrollBar()
        bar.setValue(bar.maximum() // 2)
        old_row = bar.value()
        self.assertGreater(old_row, 0)
        anchor = rows[old_row]['conversation_id']
        new_row = dict(rows[0], conversation_id='new', headline='新线索')
        self.popup.set_rows([new_row] + rows)
        self.app.processEvents()
        visible_row = bar.value()
        self.assertEqual(self.popup._model.rows[visible_row]['conversation_id'], anchor)

    def test_ambiguous_or_rebound_clue_does_not_choose_an_anchor(self):
        rows = [{'sid': 'shop', 'shop': '模拟店', 'headline': f'线索 {i}', 'wait': 0,
                 'conversation_id': f'c-{i}', '_binding': ('shop', 'identity'), '_identity_epoch': 1}
                for i in range(40)]
        for variant in ('duplicate', 'rebound'):
            with self.subTest(variant=variant):
                self.popup.set_rows(rows)
                self.app.processEvents()
                bar = self.popup._scroll.verticalScrollBar()
                bar.setValue(bar.maximum() // 2)
                target = rows[bar.value()]
                replacement = (rows + [dict(target)] if variant == 'duplicate' else
                               [dict(row, _binding=('shop', 'other')) if row == target else row for row in rows])
                with patch.object(self.popup._scroll, 'scrollTo', wraps=self.popup._scroll.scrollTo) as scroll:
                    self.popup.set_rows(replacement)
                    scroll.assert_not_called()

    def test_fold_and_hidden_parent_show(self):
        expanded_height = self.popup.height()
        self.popup._toggle_rows()
        self.assertFalse(self.popup._expanded)
        self.assertFalse(self.popup._scope_note.isVisible())
        self.assertLess(self.popup.height(), expanded_height)
        self.assertIn('不等于待回复客户数量', self.popup._badge.toolTip())
        self.window.hide(); self.window.move(220, 130); self.window.show()
        self.app.processEvents()
        before = self.popup.pos()
        self.window.move(260, 170); self.app.processEvents()
        self.assertNotEqual(before, self.popup.pos())
        self.assertFalse(self.popup._expanded)
        self.assertFalse(self.popup._scroll.isVisible())
        self.popup._toggle_rows()
        self.assertTrue(self.popup._scope_note.isVisible())
        self.assertTrue(self.popup._scroll.isVisible())

    def test_outside_screen_is_clamped(self):
        self.window.move(5000, 5000); self.app.processEvents()
        screen = self.window.screen().availableGeometry()
        self.assertTrue(screen.contains(self.popup.geometry()))

    def test_reparented_reception_tracks_new_top_level(self):
        second = QWidget(); second.setGeometry(100, 100, 500, 400); second.show()
        child = QWidget(self.window); child.show(); self.app.processEvents()
        p = _HumanInterventionPopup(child); p.set_rows(self.rows)
        child.setParent(second); child.show(); self.app.processEvents()
        before = p.pos(); second.move(200, 200); self.app.processEvents()
        self.assertNotEqual(before, p.pos())
        second.close(); second.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.assertTrue(sip.isdeleted(p))

    def test_window_and_popup_deleted(self):
        screen = self.window.screen()
        self.window.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertTrue(sip.isdeleted(self.popup))
        screen.availableGeometryChanged.emit(QRect(0, 0, 600, 400))
        self.app.processEvents()

    def test_popup_deleted_before_window_detaches_listeners(self):
        screen = self.window.screen()
        self.popup.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertTrue(sip.isdeleted(self.popup))
        self.window.move(250, 250)
        screen.geometryChanged.emit(QRect(0, 0, 700, 500))
        self.app.processEvents()

    def test_repeated_moves_do_not_accumulate_screen_connections(self):
        screen = self.window.screen()
        handle = self.window.windowHandle()
        old_screen_count = screen.receivers(screen.availableGeometryChanged)
        old_handle_count = handle.receivers(handle.screenChanged)
        for x in range(100, 140):
            self.window.move(x, 100)
            self.app.processEvents()
        self.assertEqual(old_screen_count, screen.receivers(screen.availableGeometryChanged))
        self.assertEqual(old_handle_count, handle.receivers(handle.screenChanged))

if __name__ == '__main__':
    unittest.main()
