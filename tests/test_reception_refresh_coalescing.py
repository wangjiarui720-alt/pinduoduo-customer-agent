"""Continuous receive signals cannot starve the visible reception status."""
import os
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from ui.native_reception import NativeReceptionUI


class RefreshCoalescingTests(unittest.TestCase):
    def test_busy_source_keeps_original_refresh_deadline(self):
        timer = Mock()
        timer.isActive.side_effect = [False, True, True]
        clock = Mock()
        clock.isValid.return_value = False
        ui = SimpleNamespace(_disposed=False, _refresh_timer=timer, _refresh_pending=False,
                             _last_background_refresh=clock, _displayed_receive_warnings={})
        for _ in range(3):
            NativeReceptionUI._schedule_refresh(ui)
        timer.start.assert_called_once_with(1000)
        self.assertTrue(ui._refresh_pending)

    def test_flush_uses_current_backend_state_without_rescheduling(self):
        metadata={"ready":3,"total":3,"preparing":0}
        ui=SimpleNamespace(_refresh_pending=True,current_session_id="selected",
            refresh_sessions=Mock(),_restore_auto_controls=Mock(),
            _last_background_refresh=Mock(),
            _avatar_dirty_sids=set(), _avatar_dirty_keys=set(),
            _render_fleet_summary=Mock(),fleet=SimpleNamespace(metadata=Mock(return_value=metadata)))
        # This case uses a lightweight fake rather than a QObject; model the
        # existing non-deleted QObject state for its lifecycle guard.
        with patch('PyQt6.sip.isdeleted', return_value=False):
            NativeReceptionUI._flush_scheduled_refresh(ui)
        self.assertFalse(ui._refresh_pending)
        ui._last_background_refresh.start.assert_called_once_with()
        ui.refresh_sessions.assert_called_once_with()
        ui._restore_auto_controls.assert_called_once_with()
        ui._render_fleet_summary.assert_called_once_with(metadata)
        self.assertEqual(ui.current_session_id,"selected")


if __name__=="__main__":
    unittest.main()
