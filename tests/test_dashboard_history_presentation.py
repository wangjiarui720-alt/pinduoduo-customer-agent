import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import QDate, QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QMouseEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QVBoxLayout, QWidget
from ui.reception_dashboard import ReceptionDashboard, _LineChart, _read_watchdog_history, _watchdog_series


class DashboardHistoryPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_history_window_includes_start_and_excludes_end(self):
        rows = [{'ts': 100, 'alias': 'synthetic', 'candidates': 1},
                {'ts': 199, 'alias': 'synthetic', 'candidates': 2},
                {'ts': 200, 'alias': 'synthetic', 'candidates': 4}]
        self.assertEqual(sum(value for _label, value in _watchdog_series(window=(100, 200), rows=rows)), 3)
        self.assertEqual(sum(value for _label, value in _watchdog_series(window=(200, 300), rows=rows)), 4)

    def test_historical_alias_is_not_mapped_to_current_shop_or_action(self):
        host = QWidget()
        rows = QVBoxLayout(host)
        fake = SimpleNamespace(rank_rows=rows, phase_filter=Mock(), shop_filter=Mock())
        fake.phase_filter.currentText.return_value = '全部客服'
        fake.shop_filter.currentData.return_value = None
        with patch('ui.reception_dashboard._shop_ranking', return_value=[('shop-1', 3)]):
            ReceptionDashboard._refresh_rank(fake)
        row = rows.itemAt(0).widget()
        self.assertIn('历史编号 shop-1', [label.text() for label in row.findChildren(QLabel)])
        self.assertIsNone(row._on_click)
        self.assertNotIn('回', [label.text() for label in row.findChildren(QLabel)])
        host.deleteLater()

    def test_selected_shop_does_not_receive_unbound_history(self):
        fake = SimpleNamespace(shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(), trend_range='today', _refresh_rank=Mock())
        fake.shop_filter.currentData.return_value = 'session-A'
        fake.phase_filter.currentText.return_value = '全部客服'
        with patch('ui.reception_dashboard._watchdog_series') as series:
            ReceptionDashboard._refresh_chart_rank(fake)
        series.assert_not_called()
        self.assertIn('缺少稳定店铺身份', fake.trend_chart.set_series.call_args.args[1])

    def test_rank_does_not_apply_current_phase_to_historical_alias(self):
        host = QWidget()
        rows = QVBoxLayout(host)
        fake = SimpleNamespace(rank_rows=rows, phase_filter=Mock(), shop_filter=Mock())
        fake.phase_filter.currentText.return_value = '示例客服'
        fake.shop_filter.currentData.return_value = None
        with patch('ui.reception_dashboard._shop_ranking', return_value=[('shop-1', 3)]):
            ReceptionDashboard._refresh_rank(fake)
        self.assertIn('无法应用所选筛选', rows.itemAt(0).widget().text())
        host.deleteLater()

    def test_trend_and_rank_use_the_same_half_open_date_range(self):
        fake = SimpleNamespace(shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(),
                               trend_range="yesterday", _refresh_rank=Mock())
        fake.shop_filter.currentData.return_value = None
        fake.phase_filter.currentText.return_value = "全部客服"
        rows = [dict(ts=t, alias="shop-1", candidates=n)
                for t, n in ((99, 90), (100, 2), (199, 3), (200, 95))]
        with patch("ui.reception_dashboard._read_watchdog_history", return_value=(rows, "")), \
             patch("ui.reception_dashboard._day_range", return_value=(100, 200)):
            ReceptionDashboard._refresh_chart_rank(fake)
        fake._refresh_rank.assert_called_once_with(rows[1:3], "")
        self.assertEqual([value for _, value in fake.trend_chart.set_series.call_args.args[0]], [5])

    def test_rank_hides_old_rows_immediately_when_date_changes(self):
        registry = SimpleNamespace(list_sessions=lambda: [])
        rows = [dict(ts=150, alias="today-shop", candidates=3),
                dict(ts=50, alias="yesterday-shop", candidates=12)]
        with patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")), \
             patch("core.reception_dashboard_stats.reply_send_stats", return_value=dict(total=0)), \
             patch("ui.reception_dashboard._read_watchdog_history", return_value=(rows, "")), \
             patch("ui.reception_dashboard._day_range",
                   side_effect=lambda key: (100, 200) if key == "today" else (0, 100)):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=registry))
            self.addCleanup(dashboard.deleteLater)
            dashboard.show()
            self.app.processEvents()
            old_row = dashboard.rank_rows.itemAt(0).widget()
            self.assertTrue(old_row.isVisible())
            dashboard._refresh_chart_rank()
            self.assertIs(dashboard.rank_rows.itemAt(0).widget(), old_row)
            dict(dashboard.trend_range_buttons)["yesterday"].click()
            self.assertTrue(old_row.isHidden())
            self.assertEqual(dashboard.rank_rows.count(), 1)
            self.assertEqual(dashboard.trend_chart._points[0][1], 12)
            dashboard.close()

    def test_custom_date_applies_to_trend_and_ranking_together(self):
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        self.addCleanup(dashboard.deleteLater)
        dashboard.history_date_picker.setDate(QDate(2026, 1, 10))
        self.addCleanup(dashboard.close)
        dashboard.show()
        dashboard.history_date_picker.setFocus()
        self.app.processEvents()
        rows = [
            {"ts": datetime(2026, 1, 10, 23).timestamp(), "alias": "A", "candidates": 7},
            {"ts": datetime(2026, 1, 11).timestamp(), "alias": "B", "candidates": 30},
        ]
        with patch("ui.reception_dashboard._read_watchdog_history", return_value=(rows, "")), \
             patch.object(dashboard, "_refresh_rank", wraps=dashboard._refresh_rank) as rank:
            QTest.keyClick(dashboard.history_date_picker, Qt.Key.Key_Return)
        self.assertEqual(dashboard.trend_chart._points[0][1], 7)
        rank.assert_called_once_with(rows[:1], "")
        self.assertIn("2026-01-10", dashboard.applied_history_date.text())
        dashboard.history_date_picker.setDate(QDate(2026, 1, 11))
        self.assertIn("2026-01-10", dashboard.applied_history_date.text())
        self.assertEqual(dashboard.trend_chart._points[0][1], 7)
        self.assertFalse(any(button.isChecked() for _, button in dashboard.trend_range_buttons))
        with patch("ui.reception_dashboard._read_watchdog_history", return_value=(rows, "")):
            dashboard._refresh_chart_rank()
            self.assertEqual(dashboard.trend_chart._points[0][1], 7)
            today = dict(dashboard.trend_range_buttons)["today"]
            today.click()
        self.assertTrue(today.isChecked())
        self.assertTrue(dashboard.applied_history_date.isHidden())
        self.assertEqual(dashboard.history_date_picker.date(), QDate(2026, 1, 11))
        dashboard.close()

    def test_custom_today_matches_today_shortcut_and_excludes_future_records(self):
        now = datetime(2026, 1, 10, 12)
        rows = [
            {"ts": now.timestamp() - 60, "alias": "A", "candidates": 7},
            {"ts": now.timestamp() + 60, "alias": "B", "candidates": 30},
        ]
        dashboard = SimpleNamespace(
            shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(),
            trend_range="today", _custom_history_date=now.date(), _refresh_rank=Mock(),
        )
        dashboard.shop_filter.currentData.return_value = None
        dashboard.phase_filter.currentText.return_value = "全部客服"
        with patch("ui.reception_dashboard.time.time", return_value=now.timestamp()), \
             patch("ui.reception_dashboard._read_watchdog_history", return_value=(rows, "")):
            ReceptionDashboard._refresh_chart_rank(dashboard)
            dashboard.trend_range = "custom"
            ReceptionDashboard._refresh_chart_rank(dashboard)

        self.assertEqual(len(dashboard._refresh_rank.call_args_list), 2)
        for call in dashboard._refresh_rank.call_args_list:
            self.assertEqual(call.args, (rows[:1], ""))
        first_chart, second_chart = dashboard.trend_chart.set_series.call_args_list
        self.assertEqual(first_chart, second_chart)
        self.assertEqual(first_chart.args[0], [("01-10 11:00", 7)])

    def test_gap_between_sampled_hours_is_not_reported_as_zero(self):
        rows = [{"ts": 3601, "alias": "A", "candidates": 0},
                {"ts": 10801, "alias": "A", "candidates": 7}]
        points = _watchdog_series(rows=rows, window=(3600, 14400), show_gaps=True)
        self.assertEqual([value for _, value in points], [0, None, 7])
        chart = _LineChart("syntheticGap")
        self.addCleanup(chart.deleteLater)
        chart.resize(400, 300)
        chart.set_series(points)
        chart.show()
        self.app.processEvents()
        QTest.mouseMove(chart, QPoint(int(chart._plot_area().center().x()), 80))
        self.app.processEvents()
        self.assertIn("该小时无巡查记录", chart.toolTip())
        chart.close()

    def test_one_point_chart_keeps_value_available(self):
        chart = _LineChart('synthetic')
        chart.resize(300, 180)
        chart.set_series([('12:00', 3)])
        chart.show()
        self.app.processEvents()
        pos = QPointF(150, 80)
        move = QMouseEvent(QEvent.Type.MouseMove, pos, pos,
                                             Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                                             Qt.KeyboardModifier.NoModifier)
        self.app.sendEvent(chart, move)
        self.app.processEvents()
        self.assertIn('3', chart.toolTip())
        chart.set_series([('12:00', 3)])
        self.assertIn('3', chart.toolTip())
        chart.set_series([('13:00', 8)])
        self.assertEqual(chart.toolTip(), '')
        self.app.sendEvent(chart, move)
        self.app.processEvents()
        self.assertIn('13:00', chart.toolTip())
        chart.set_series([], '巡查记录不完整或格式异常，请检查数据文件。')
        self.assertEqual(chart.toolTip(), '')
        chart.grab()
        chart.close()
        chart.deleteLater()

    def test_failed_stats_are_unknown_not_zero(self):
        fake = SimpleNamespace(reply_sent=Mock(), reply_pending=Mock(), reply_failed=Mock(), reply_confirm=Mock(),
                               reply_unverified=Mock())
        with patch('core.reception_dashboard_stats.reply_send_stats', side_effect=RuntimeError('unavailable')):
            ReceptionDashboard._refresh_reply_stats(fake)
        for card in (fake.reply_sent, fake.reply_pending, fake.reply_failed, fake.reply_confirm):
            card.set_value.assert_called_once_with('—')

    def test_quota_notification_updates_on_gui_thread(self):
        from threading import Thread, get_ident

        client = Mock()
        calls = []
        with patch.object(ReceptionDashboard, "refresh"), patch.object(
                ReceptionDashboard, "_refresh_power", side_effect=lambda: calls.append(get_ident())), patch(
                "core.quota_client.quota_client", return_value=client):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
            self.addCleanup(dashboard.deleteLater)
            notify = client.add_listener.call_args.args[0]
            worker = Thread(target=notify, args=(None,))
            worker.start()
            worker.join()
            self.assertEqual(calls, [])
            self.app.processEvents()

        self.assertEqual(calls, [get_ident()])

    def test_quota_partial_snapshot_never_displays_fabricated_remaining(self):
        client = Mock()
        client.logged_in.return_value = True
        dashboard = SimpleNamespace(
            _quota=client, power_remaining=Mock(), power_used=Mock(), power_plan=Mock(),
        )
        client.snapshot.return_value = {"plan": "pro", "daily_limit": 100}
        ReceptionDashboard._refresh_power(dashboard)
        dashboard.power_remaining.set_value.assert_called_once_with("—")
        dashboard.power_used.set_value.assert_called_once_with("—")
        dashboard.power_plan.set_value.assert_called_once_with("pro")

        client.snapshot.return_value = {"plan": "pro", "daily_limit": 100, "used_today": 125}
        ReceptionDashboard._refresh_power(dashboard)
        dashboard.power_remaining.set_value.assert_called_with(0)
        dashboard.power_used.set_value.assert_called_with("125 / 100")

        client.logged_in.return_value = False
        client.snapshot.reset_mock()
        ReceptionDashboard._refresh_power(dashboard)
        client.snapshot.assert_not_called()
        dashboard.power_remaining.set_value.assert_called_with("—")
        dashboard.power_used.set_value.assert_called_with("—")
        dashboard.power_plan.set_value.assert_called_with("—")

    def test_shop_summary_uses_saved_identity_and_rejects_invalid_data(self):
        registry = Mock()
        registry.list_sessions.return_value = [
            {'platform': 'douyin', 'identity_verified': True},
            {'platform': 'pinduoduo', 'identity_verified': False}]
        fake = SimpleNamespace(_reception=SimpleNamespace(registry=registry), shop_total=Mock(),
                               shop_verified=Mock(), platform_total=Mock(), refresh_note=Mock())
        ReceptionDashboard._refresh_shops(fake)
        fake.shop_total.set_value.assert_called_with(2)
        fake.shop_verified.set_value.assert_called_with(1)
        fake.platform_total.set_value.assert_called_with(2)
        registry.list_sessions.return_value = [{'platform': 'douyin', 'identity_verified': 'unknown'}]
        ReceptionDashboard._refresh_shops(fake)
        for card in (fake.shop_total, fake.shop_verified, fake.platform_total):
            card.set_value.assert_called_with('—')

    def test_malformed_history_is_not_reported_as_empty(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'history.jsonl'
            with patch('ui.reception_dashboard._WATCHDOG_PATH', path):
                self.assertEqual(_read_watchdog_history(), ([], ''))
                for line in ('{"ts":1,"alias":"shop-1","candidates":"bad"}',
                             '{"ts":NaN,"alias":"shop-1","candidates":2}',
                             '{"ts":1,"alias":"shop-1","candidates":-1}', '{broken'):
                    path.write_text(line, encoding='utf8')
                    rows, error = _read_watchdog_history()
                    self.assertEqual(rows, [])
                    self.assertIn('格式异常', error)
                path.write_text('{"ts":1,"alias":"shop-1","candidates":2}', encoding='utf8')
                rows, error = _read_watchdog_history()
                self.assertEqual(len(rows), 1)
                self.assertEqual(error, '')

    def test_history_read_error_is_displayed_on_chart_and_ranking(self):
        fake = SimpleNamespace(shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(), trend_range='today', _refresh_rank=Mock())
        fake.shop_filter.currentData.return_value = None
        fake.phase_filter.currentText.return_value = '全部客服'
        with patch('ui.reception_dashboard._read_watchdog_history', return_value=([{'ts': 0}], '巡查记录读取失败')):
            ReceptionDashboard._refresh_chart_rank(fake)
        self.assertIn('读取失败', fake.trend_chart.set_series.call_args.args[1])
        fake._refresh_rank.assert_called_once_with([], '巡查记录读取失败')

    def test_phase_filter_does_not_show_unfiltered_trend(self):
        fake = SimpleNamespace(shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(), trend_range='today', _refresh_rank=Mock())
        fake.shop_filter.currentData.return_value = None
        fake.phase_filter.currentText.return_value = '示例客服'
        with patch('ui.reception_dashboard._watchdog_series') as series:
            ReceptionDashboard._refresh_chart_rank(fake)
        series.assert_not_called()
        self.assertIn('客服归属', fake.trend_chart.set_series.call_args.args[1])

    def test_no_confirmed_sample_does_not_display_fabricated_100_percent(self):
        fake = SimpleNamespace(reply_sent=Mock(), reply_pending=Mock(), reply_failed=Mock(), reply_confirm=Mock(),
                               reply_unverified=Mock())
        with patch('core.reception_dashboard_stats.reply_send_stats', return_value=dict(sent=0, pending=0, failed=0, total=0)):
            ReceptionDashboard._refresh_reply_stats(fake)
        for card in (fake.reply_sent, fake.reply_pending, fake.reply_failed, fake.reply_confirm):
            card.set_value.assert_called_once_with('—')
        fake.reply_confirm.set_value.reset_mock()
        with patch('core.reception_dashboard_stats.reply_send_stats', return_value=dict(sent=0, pending=1, failed=0, total=1)):
            ReceptionDashboard._refresh_reply_stats(fake)
        fake.reply_confirm.set_value.assert_called_once_with('—')

    def test_send_metrics_explain_window_and_non_sent_outcomes(self):
        with patch.object(ReceptionDashboard, 'refresh'), \
             patch('core.quota_client.quota_client', side_effect=RuntimeError('fake')):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        dashboard._refresh_timer.stop()
        self.assertIn('24h', dashboard.reply_pending.title_label.text())
        self.assertIn('24h', dashboard.reply_failed.title_label.text())
        self.assertIn('24h', dashboard.reply_confirm.title_label.text())
        for outcome in ('未发送', '取消', '过期'):
            self.assertIn(outcome, dashboard.reply_failed.toolTip())
            self.assertIn(outcome, dashboard.reply_confirm.toolTip())
        self.assertIn('不含发送结果待核验', dashboard.reply_pending.toolTip())
        dashboard.close()
        dashboard.deleteLater()

    def test_send_metrics_disclose_all_store_scope(self):
        fake = SimpleNamespace(reply_sent=Mock(), reply_pending=Mock(), reply_failed=Mock(), reply_confirm=Mock(),
                               reply_unverified=Mock())
        stats = dict(sent=1, pending=2, failed=1, total=4, unverified=3)
        with patch('core.reception_dashboard_stats.reply_send_stats', return_value=stats):
            ReceptionDashboard._refresh_reply_stats(fake)
        for card in (fake.reply_sent, fake.reply_pending, fake.reply_failed, fake.reply_confirm):
            self.assertIn('全部店铺', card.set_subtitle.call_args.args[0])
            self.assertIn('不含待核验', card.set_subtitle.call_args.args[0])
        fake.reply_confirm.set_value.assert_called_once_with('50%')
        self.assertIn('1 / 2 条', fake.reply_confirm.set_subtitle.call_args.args[0])
        with patch('core.reception_dashboard_stats.reply_send_stats', return_value=dict(sent=0, pending=0, failed=0, total=0)):
            ReceptionDashboard._refresh_reply_stats(fake)
        self.assertIn('全部店铺', fake.reply_sent.set_subtitle.call_args.args[0])
        self.assertIn('数据源待核验', fake.reply_sent.set_subtitle.call_args.args[0])

    def test_inconsistent_reply_counts_are_displayed_as_unavailable(self):
        cards = {name: Mock() for name in (
            "reply_sent", "reply_pending", "reply_failed", "reply_confirm", "reply_unverified",
        )}
        stats = dict(sent=2, pending=0, failed=1, total=0, unverified=0)
        with patch("core.reception_dashboard_stats.reply_send_stats", return_value=stats):
            ReceptionDashboard._refresh_reply_stats(SimpleNamespace(**cards))
        for card in cards.values():
            card.set_value.assert_called_once_with("—")
            self.assertIn("数据读取失败", card.set_subtitle.call_args.args[0])

    def test_unverified_outcomes_are_shown_separately_when_available(self):
        fake = SimpleNamespace(reply_sent=Mock(), reply_pending=Mock(), reply_failed=Mock(),
                               reply_confirm=Mock(), reply_unverified=Mock())
        base = dict(sent=0, pending=0, failed=0, total=0)
        with patch("core.reception_dashboard_stats.reply_send_stats", return_value=base):
            ReceptionDashboard._refresh_reply_stats(fake)
        fake.reply_unverified.set_value.assert_called_with("—")
        with patch("core.reception_dashboard_stats.reply_send_stats",
                   return_value=dict(base, unverified=2)):
            ReceptionDashboard._refresh_reply_stats(fake)
        fake.reply_unverified.set_value.assert_called_with(2)
        fake.reply_sent.set_value.assert_called_with(0)
        fake.reply_confirm.set_value.assert_called_with("—")

    def test_shop_filter_keeps_same_named_accounts_and_retains_selection_on_failure(self):
        combo = QComboBox()
        registry = Mock()
        registry.list_sessions.return_value = [
            {'session_id': 'a', 'display_name': '同名', 'platform': 'douyin'},
            {'session_id': 'b', 'display_name': '同名', 'platform': 'pinduoduo'}]
        fake = SimpleNamespace(shop_filter=combo, _reception=SimpleNamespace(registry=registry))
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake))
        self.assertEqual(combo.count(), 3)
        combo.setCurrentIndex(combo.findData('b'))
        registry.list_sessions.side_effect = RuntimeError('unavailable')
        self.assertFalse(ReceptionDashboard._refresh_shop_filter(fake))
        self.assertEqual(combo.currentData(), 'b')
        self.assertIn('读取失败', combo.toolTip())
        registry.list_sessions.side_effect = None
        registry.list_sessions.return_value = [{'session_id': 'a', 'display_name': '同名', 'platform': 'douyin'}]
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake))
        self.assertEqual(combo.currentData(), 'b')
        self.assertIn('未找到', combo.currentText())
        registry.list_sessions.return_value = [
            {'session_id': 'first-123456', 'display_name': '同名', 'platform': 'douyin'},
            {'session_id': 'second-123456', 'display_name': '同名', 'platform': 'douyin'}]
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake))
        labels = [combo.itemText(combo.findData(sid)) for sid in ('first-123456', 'second-123456')]
        self.assertNotEqual(labels[0], labels[1])
        combo.deleteLater()

    def test_dashboard_keeps_all_shops_option_when_first_shop_read_fails(self):
        registry = Mock()
        registry.list_sessions.side_effect = RuntimeError("unavailable")
        with patch.object(ReceptionDashboard, "refresh"), patch(
                "core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=registry))
        self.addCleanup(dashboard.deleteLater)

        self.assertFalse(dashboard._refresh_shop_filter())
        self.assertEqual(dashboard.shop_filter.currentText(), "全部店铺")
        self.assertIn("读取失败", dashboard.shop_filter.toolTip())
        registry.list_sessions.side_effect = None
        registry.list_sessions.return_value = [{"session_id": "recovered"}]
        self.assertTrue(dashboard._refresh_shop_filter())
        self.assertEqual(dashboard.shop_filter.currentText(), "全部店铺")
        self.assertGreater(dashboard.shop_filter.findData("recovered"), 0)

    def test_shop_filter_refresh_does_not_rebuild_an_open_or_unchanged_list(self):
        combo = QComboBox()
        registry = Mock()
        registry.list_sessions.return_value = [{'session_id': 'a', 'display_name': '店 A', 'platform': 'douyin'}]
        fake = SimpleNamespace(shop_filter=combo, _reception=SimpleNamespace(registry=registry))
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake))
        combo.setCurrentIndex(combo.findData('a'))
        with patch.object(combo, 'clear', wraps=combo.clear) as clear:
            self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake))
            clear.assert_not_called()
            registry.list_sessions.return_value.append({'session_id': 'b', 'display_name': '店 B', 'platform': 'douyin'})
            with patch.object(combo.view(), 'isVisible', return_value=True):
                self.assertFalse(ReceptionDashboard._refresh_shop_filter(fake))
            clear.assert_not_called()
        self.assertEqual(combo.currentData(), 'a')
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake))
        self.assertEqual(combo.currentData(), 'a')
        self.assertGreater(combo.findData('b'), 0)
        combo.blockSignals(True)
        registry.list_sessions.return_value.pop()
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake))
        self.assertTrue(combo.signalsBlocked())
        self.assertEqual(combo.findData('b'), -1)
        self.assertEqual(combo.currentData(), 'a')
        combo.deleteLater()

    def test_small_dashboard_scrolls_to_bottom_without_changing_filter(self):
        with patch.object(ReceptionDashboard, 'refresh'), \
             patch('core.quota_client.quota_client', side_effect=RuntimeError('fake')):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        dashboard._refresh_timer.stop()
        dashboard.resize(720, 500)
        dashboard.show()
        self.app.processEvents()
        scroll = dashboard.dashboard_scroll
        self.assertLessEqual(dashboard.height(), 500)
        self.assertGreater(scroll.verticalScrollBar().maximum(), 0)
        dashboard.shop_filter.addItem('模拟店', 'fake-session')
        with patch.object(dashboard, '_refresh_chart_rank'):
            dashboard.shop_filter.setCurrentIndex(dashboard.shop_filter.findData('fake-session'))
        scroll.ensureWidgetVisible(dashboard.enter_button)
        self.app.processEvents()
        point = dashboard.enter_button.mapTo(scroll.viewport(), dashboard.enter_button.rect().center())
        self.assertTrue(scroll.viewport().rect().contains(point))
        self.assertEqual(dashboard.shop_filter.currentData(), 'fake-session')
        dashboard.close()
        dashboard.deleteLater()

    def test_enter_reception_routes_selected_shop_and_rejects_stale_shop(self):
        registry = Mock()
        registry.list_sessions.return_value = [{"session_id": "shop-2"}]
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=registry))
        self.addCleanup(dashboard.deleteLater)
        generic, selected = Mock(), Mock()
        dashboard.enter_reception.connect(generic)
        dashboard.open_shop.connect(selected)
        dashboard.shop_filter.addItem("示例店铺", "shop-2")
        dashboard.enter_button.click()
        generic.assert_called_once_with()
        dashboard.shop_filter.setCurrentIndex(1)
        dashboard.enter_button.click()
        selected.assert_called_once_with("shop-2")
        for invalid in ({}, [{"session_id": "shop-2"}, {}]):
            registry.list_sessions.return_value = invalid
            dashboard.enter_button.click()
            self.assertIn("无法核对店铺", dashboard.reception_note.text())
            selected.assert_called_once_with("shop-2")
        registry.list_sessions.return_value = []
        dashboard.enter_button.click()
        selected.assert_called_once_with("shop-2")
        generic.assert_called_once_with()
        dashboard._refresh_shops()
        self.assertIn("已不可用", dashboard.reception_note.text())
        self.assertFalse(dashboard.reception_note.isHidden())
        dashboard.shop_filter.setCurrentIndex(0)
        self.assertTrue(dashboard.reception_note.isHidden())

    def test_restore_all_shops_keeps_selected_history_date(self):
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")), \
             patch("ui.reception_dashboard._read_watchdog_history", return_value=([], "")) as read:
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
            self.addCleanup(dashboard.deleteLater)
            dashboard.shop_filter.addItem("示例店铺", "sample")
            dashboard.shop_filter.setCurrentIndex(1)
            self.assertFalse(dashboard.phase_filter.isEnabled())
            self.assertEqual(dashboard.phase_filter.count(), 1)
            self.assertEqual(dashboard.phase_filter.currentText(), "全部客服")
            dict(dashboard.trend_range_buttons)["yesterday"].click()
            self.assertFalse(dashboard.reset_history_scope_button.isHidden())
            read.reset_mock()
            dashboard.reset_history_scope_button.click()
            read.assert_called_once_with()
            self.assertIsNone(dashboard.shop_filter.currentData())
            self.assertEqual(dashboard.phase_filter.currentIndex(), 0)
            self.assertEqual(dashboard.trend_range, "yesterday")
            self.assertTrue(dashboard.reset_history_scope_button.isHidden())

    def test_date_button_selection_remains_exclusive_after_repeat_click(self):
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        self.addCleanup(dashboard.deleteLater)
        buttons = dict(dashboard.trend_range_buttons)
        with patch.object(dashboard, "_refresh_chart_rank") as refresh:
            buttons["today"].click()
            self.assertTrue(buttons["today"].isChecked())
            refresh.assert_not_called()
            buttons["yesterday"].click()
            buttons["yesterday"].click()
            refresh.assert_called_once_with()
        self.assertEqual(dashboard.trend_range, "yesterday")
        self.assertEqual([key for key, button in buttons.items() if button.isChecked()], ["yesterday"])

    def test_learned_products_card_counts_shop_rows_using_the_real_query(self):
        from sqlalchemy import create_engine
        from sqlalchemy.orm import Session
        from core.di_container import container
        from database.knowledge_service import KnowledgeService
        from database.models import ProductKnowledge

        engine = create_engine("sqlite:///:memory:")
        self.addCleanup(engine.dispose)
        ProductKnowledge.__table__.create(engine)
        with Session(engine) as session:
            session.add_all([
                ProductKnowledge(shop_id=shop, goods_id=goods, goods_name="样例商品", learn_status=state)
                for shop, goods, state in (
                    (1, 11, "learned"), (2, 11, "learned"),
                    (1, 12, "failed"), (1, 13, "learning"), (2, 12, "pending"),
                    (2, 13, "unknown"),
                )
            ])
            session.commit()
        service = Mock()
        service.get_session.side_effect = lambda: Session(engine)
        dashboard = SimpleNamespace(learned_products=Mock())
        with patch.object(container, "get", return_value=service) as resolve:
            ReceptionDashboard._refresh_learned_products(dashboard)
        resolve.assert_called_once_with(KnowledgeService)
        dashboard.learned_products.set_value.assert_called_once_with(2)
        dashboard.learned_products.set_subtitle.assert_called_once_with("当前知识库 · 共 6 件")

    def test_learned_products_card_distinguishes_zero_from_read_failure(self):
        from core.di_container import container
        from database.knowledge_service import KnowledgeService

        fake = SimpleNamespace(learned_products=Mock())
        service = Mock()
        from contextlib import nullcontext
        session = Mock()
        service.get_session.return_value = nullcontext(session)
        session.execute.return_value.one.return_value = (0, 0)
        with patch.object(container, "get", return_value=service) as resolve:
            ReceptionDashboard._refresh_learned_products(fake)
            resolve.assert_called_once_with(KnowledgeService)
            fake.learned_products.set_value.assert_called_with(0)
            statement = session.execute.call_args.args[0]
            self.assertIn("learned", statement.compile().params.values())
            session.execute.side_effect = RuntimeError("unreadable")
            ReceptionDashboard._refresh_learned_products(fake)
        fake.learned_products.set_value.assert_called_with("—")

    def test_dashboard_refresh_updates_calendar_limit_without_replacing_date(self):
        today = QDate.currentDate()
        selected = today.addDays(-3)
        picker = Mock()
        picker.maximumDate.return_value = today.addDays(-1)
        dashboard = SimpleNamespace(history_date_picker=picker, _custom_history_date=selected.toPyDate(),
                                    _refresh_shops=Mock(), _refresh_learned_products=Mock(),
                                    _refresh_power=Mock(), _refresh_shop_filter=Mock(),
                                    _refresh_chart_rank=Mock(), _refresh_reply_stats=Mock())
        ReceptionDashboard.refresh(dashboard)
        picker.setMaximumDate.assert_called_once_with(today)
        picker.setDate.assert_not_called()
        self.assertEqual(dashboard._custom_history_date, selected.toPyDate())

    def test_dashboard_refresh_timer_follows_page_visibility(self):
        with patch.object(ReceptionDashboard, "refresh") as refresh, \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
            self.addCleanup(dashboard.deleteLater)
            self.assertFalse(dashboard._refresh_timer.isActive())
            refresh.reset_mock()
            dashboard.show()
            refresh.assert_called_once()
            self.assertTrue(dashboard._refresh_timer.isActive())
            dashboard.hide()
            self.assertFalse(dashboard._refresh_timer.isActive())
            dashboard.show()
            self.assertEqual(refresh.call_count, 2)
            dashboard.close()
            self.assertFalse(dashboard._refresh_timer.isActive())

    def test_narrow_dashboard_stacks_cards_and_charts_without_horizontal_scroll(self):
        with patch.object(ReceptionDashboard, 'refresh'), \
             patch('core.quota_client.quota_client', side_effect=RuntimeError('fake')):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        dashboard._refresh_timer.stop()
        dashboard.shop_filter.addItem('Long storefront name ' * 12, 'long-session')
        dashboard.shop_filter.setCurrentIndex(dashboard.shop_filter.findData('long-session'))
        dashboard.shop_filter.setCurrentIndex(0)
        dashboard._refresh_rank(rows=[{'alias': 'long-reference-' * 30, 'candidates': 42}])
        self.assertEqual(dashboard.rank_rows.count(), 1)
        dashboard.resize(520, 500)
        dashboard.show()
        self.app.processEvents()
        self.assertLessEqual(dashboard.width(), 520)
        viewport = dashboard.dashboard_scroll.viewport()
        rank_row = dashboard.rank_rows.itemAt(0).widget()
        self.assertLess(rank_row.mapTo(viewport, rank_row.rect().topRight()).x(), viewport.width())
        for control in (dashboard.shop_filter, dashboard.phase_filter, dashboard.history_date_picker):
            right_edge = control.mapTo(viewport, control.rect().topRight()).x()
            self.assertLess(right_edge, viewport.width())
        self.assertIs(dashboard._metric_grid.itemAtPosition(1, 1).widget(), dashboard.learned_products)
        self.assertTrue(dashboard.learned_products.isVisible())
        review_requested = Mock()
        dashboard.open_pending_reviews.connect(review_requested)
        dashboard.dashboard_scroll.ensureWidgetVisible(dashboard.review_button, 0, 8)
        self.app.processEvents()
        QTest.mouseClick(dashboard.review_button, Qt.MouseButton.LeftButton)
        review_requested.assert_called_once_with()
        self.assertEqual(dashboard.dashboard_scroll.horizontalScrollBar().maximum(), 0)
        self.assertGreater(dashboard.rank_panel.geometry().top(), dashboard.trend_panel.geometry().top())
        self.assertIs(dashboard._reply_grid.itemAtPosition(1, 0).widget(), dashboard.reply_unverified)
        self.assertIs(dashboard._reply_grid.itemAtPosition(1, 1).widget(), dashboard.reply_failed)
        self.assertIs(dashboard._reply_grid.itemAtPosition(2, 0).widget(), dashboard.reply_confirm)
        self.assertIs(dashboard._reply_grid.itemAtPosition(2, 1).widget(), dashboard.reply_confirm)
        date_button = dashboard.trend_range_buttons[0][1]
        self.assertEqual(date_button.parentWidget(), dashboard.trend_panel.parentWidget())
        self.assertLess(date_button.geometry().bottom(), dashboard.trend_panel.geometry().top())
        dashboard.shop_filter.addItem('模拟店', 'fake-session')
        dashboard.shop_filter.setCurrentIndex(dashboard.shop_filter.findData('fake-session'))
        dashboard.resize(380, 500)
        QTest.qWait(25)
        self.assertEqual(dashboard.width(), 380)
        self.assertLess(dashboard.shop_filter.geometry().top(), dashboard.phase_filter.geometry().top())
        self.assertEqual(dashboard.dashboard_scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(dashboard.shop_filter.currentData(), 'fake-session')
        dashboard.resize(1200, 500)
        self.app.processEvents()
        self.assertEqual(dashboard.rank_panel.geometry().top(), dashboard.trend_panel.geometry().top())
        self.assertEqual(dashboard.shop_filter.geometry().top(), dashboard.phase_filter.geometry().top())
        self.assertIs(dashboard._metric_grid.itemAtPosition(0, 3).widget(), dashboard.learned_products)
        self.assertIs(dashboard._reply_grid.itemAtPosition(0, 2).widget(), dashboard.reply_unverified)
        self.assertIs(dashboard._reply_grid.itemAtPosition(0, 3).widget(), dashboard.reply_failed)
        self.assertIs(dashboard._reply_grid.itemAtPosition(0, 4).widget(), dashboard.reply_confirm)
        self.assertIsNone(dashboard._reply_grid.itemAtPosition(0, 5))
        self.assertEqual(dashboard.dashboard_scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(dashboard.shop_filter.currentData(), 'fake-session')
        dashboard.close()
        dashboard.deleteLater()
