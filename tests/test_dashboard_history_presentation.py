import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
import tempfile
import math
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import QDate, QElapsedTimer, QEvent, QPoint, QPointF, Qt
from PyQt6.QtGui import QFontMetrics, QMouseEvent, QWheelEvent
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QComboBox, QLabel, QPushButton, QVBoxLayout, QWidget
from ui.reception_dashboard import (ReceptionDashboard, _LineChart, _RankRow,
                                    _read_dashboard_sessions, _read_watchdog_history, _watchdog_series, _shop_ranking)


class DashboardHistoryPresentationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def _ranking_dashboard(self, sessions):
        registry = Mock()
        registry.list_sessions.return_value = sessions
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("isolated")):
            page = ReceptionDashboard(SimpleNamespace(registry=registry))
            page.resize(320, 600)
            page.show()
        self.addCleanup(page.deleteLater)
        self.addCleanup(page.close)
        page._refresh_timer.stop()
        page._refresh_shop_filter(sessions)
        return page, registry

    def test_history_window_includes_start_and_excludes_end(self):
        rows = [{'ts': 100, 'alias': 'synthetic', 'candidates': 1},
                {'ts': 199, 'alias': 'synthetic', 'candidates': 2},
                {'ts': 200, 'alias': 'synthetic', 'candidates': 4}]
        self.assertEqual(sum(value for _label, value in _watchdog_series(window=(100, 200), rows=rows)), 3)
        self.assertEqual(sum(value for _label, value in _watchdog_series(window=(200, 300), rows=rows)), 4)

    def test_today_drilldown_keeps_displayed_date_until_the_next_refresh(self):
        page, _ = self._ranking_dashboard([])
        routes = []
        page.open_confirmed_replies.connect(routes.append)
        previous = (datetime(2026, 12, 15).timestamp(), datetime(2026, 12, 16).timestamp())
        current = (previous[1], datetime(2026, 12, 17).timestamp())
        with patch("ui.reception_dashboard._history_interval", return_value=previous) as interval, \
                patch("ui.reception_dashboard._day_stats", return_value={"by_hour": [0] * 24, "by_shop": []}):
            page._refresh_chart_rank()
            interval.return_value = current
            page.confirmed_history_button.click()
            self.assertEqual((routes[-1].start, routes[-1].end), previous)
            self.assertIn("2026-12-15", page.rank_date_range.text())
            page._refresh_chart_rank()
            page.confirmed_history_button.click()
            self.assertEqual((routes[-1].start, routes[-1].end), current)
            self.assertIn("2026-12-16", page.rank_date_range.text())

    def test_confirmed_reply_drilldown_uses_applied_day_and_rechecks_operator(self):
        same_id = dict(shop_id="same-shop", display_name="同名店铺", identity_verified=True)
        sessions = [
            dict(same_id, session_id="source", platform="douyin", user_id="operator-A"),
            dict(same_id, session_id="another", platform="pinduoduo", user_id="operator-A"),
        ]
        page, registry = self._ranking_dashboard(sessions)
        routes, scoped_reviews, pending_reviews = [], [], []
        page.open_confirmed_replies.connect(routes.append)
        page.open_scoped_reconciliation.connect(scoped_reviews.append)
        page.open_pending_reviews.connect(lambda: pending_reviews.append(True))
        with patch("ui.reception_dashboard._day_stats", return_value={"by_hour": [0] * 24, "by_shop": []}) as stats:
            page._refresh_chart_rank()
            page.confirmed_history_button.click()
            page.scoped_review_button.click()
            self.assertEqual((routes[-1].start, routes[-1].end), stats.call_args.args[1:])
            self.assertIsNone(routes[-1].shop)
            self.assertEqual(scoped_reviews, routes)
            page.shop_filter.setCurrentIndex(page.shop_filter.findData("source"))
            operator = ("douyin", "same-shop", "operator-A")
            index = next(i for i in range(page.phase_filter.count()) if page.phase_filter.itemData(i) == operator)
            page.phase_filter.setCurrentIndex(index)
            day = QDate(2026, 10, 28)
            page.history_date_picker.setDate(day)
            page._apply_history_date()
            page.history_date_picker.setDate(day.addDays(1))
            page.confirmed_history_button.click()
            page.scoped_review_button.click()
            self.assertEqual(scoped_reviews, routes)

            scope = routes[-1]
            self.assertEqual((scope.shop, scope.operator_id), (("douyin", "same-shop"), "operator-A"))
            self.assertEqual((scope.start, scope.end), stats.call_args.args[1:])
            self.assertIn("2026-10-28", scope.description())
            self.assertNotIn("2026-10-29", scope.description())

            registry.list_sessions.return_value = [dict(sessions[0], user_id="new-account"), sessions[1]]
            page.confirmed_history_button.click()
            page.scoped_review_button.click()
            self.assertEqual(len(routes), 2)
            self.assertEqual(scoped_reviews, routes)
            self.assertIn("绑定待核验", page.rank_action_note.text())
            self.assertIn("绑定待核验", page.review_action_note.text())
            page.review_button.click()
            self.assertEqual(pending_reviews, [True])

    def test_history_routes_wait_for_a_successful_stats_read(self):
        page, _ = self._ranking_dashboard([])
        routes = []
        page.open_confirmed_replies.connect(routes.append)
        page.open_scoped_reconciliation.connect(routes.append)

        with patch("ui.reception_dashboard._day_stats", side_effect=OSError):
            page._refresh_chart_rank()
        page.confirmed_history_button.click()
        page.scoped_review_button.click()
        self.assertEqual(routes, [])
        self.assertIn("请刷新看板", page.rank_action_note.text())
        self.assertIn("请刷新看板", page.review_action_note.text())

        with patch("ui.reception_dashboard._day_stats", return_value={"by_hour": [0] * 24, "by_shop": []}):
            page._refresh_chart_rank()
        page.confirmed_history_button.click()
        page.scoped_review_button.click()
        self.assertEqual(len(routes), 2)
        self.assertEqual(routes[0], routes[1])

    def test_rank_rows_show_shop_identity_and_both_counts(self):
        host = QWidget()
        rows = QVBoxLayout(host)
        fake = SimpleNamespace(rank_rows=rows, phase_filter=Mock(), shop_filter=Mock())
        fake.phase_filter.currentText.return_value = '全部客服'
        fake.shop_filter.currentData.return_value = None
        stats = {"by_shop": [(("pinduoduo", "店铺一"), 5, 3)]}
        ReceptionDashboard._refresh_rank(fake, stats)
        row = rows.itemAt(0).widget()
        labels = [label.text() for label in row.findChildren(QLabel)]
        self.assertIn('店铺一', labels)
        self.assertIn('收 5', labels)
        self.assertIn('回 3', labels)
        self.assertIsNone(row._on_click)
        host.deleteLater()

    def test_full_ranking_uses_the_current_snapshot_and_preserves_date(self):
        sessions = [dict(session_id=f"s-{i}", platform="pinduoduo", shop_id=f"shop-{i}",
                         display_name="同名店铺" if i in (0, 11) else f"示例店铺{i}", identity_verified=True)
                    for i in range(12)]
        page, _ = self._ranking_dashboard(sessions)
        rows = [(("pinduoduo", s["shop_id"]), 30 - i, 20 - i) for i, s in enumerate(sessions)]
        with patch("ui.reception_dashboard._day_stats", return_value=dict(by_shop=rows, by_day={})) as request:
            dict(page.trend_range_buttons)["week"].click()
            period = page.rank_date_range.text()
            self.assertEqual(page.rank_rows.count(), 8)
            self.assertIn("12 家", page.rank_more_button.text())
            first_label = page.rank_rows.itemAt(0).widget()._name_label.text()
            self.assertIn("编号", first_label)
            page.dashboard_scroll.ensureWidgetVisible(page.rank_more_button)
            page.rank_more_button.setFocus()
            QTest.keyClick(page.rank_more_button, Qt.Key.Key_Space)
            QTest.qWait(60)
            self.assertEqual(page.rank_rows.count(), 12)
            self.assertEqual(page.rank_rows.itemAt(0).widget()._name_label.text(), first_label)
            self.assertEqual(page.rank_rows.itemAt(11).widget()._rank_shop, rows[-1][0])
            self.assertEqual(page.rank_date_range.text(), period)
            self.assertEqual(page.dashboard_scroll.horizontalScrollBar().maximum(), 0)
            for index in range(page.rank_rows.count()):
                row = page.rank_rows.itemAt(index).widget()
                for label in row._count_labels:
                    self.assertLess(label.geometry().bottom(), row.height(), label.text())
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()), label.text())
            self.assertTrue(page.rank_more_button.hasFocus())
            self.assertIn("当前显示 12 家，共 12 家", page.rank_more_button.accessibleDescription())
            QTest.keyClick(page.rank_more_button, Qt.Key.Key_Space)
            self.assertEqual(page.rank_rows.count(), 8)
            request.assert_called_once()

    def test_rank_keyboard_activation_filters_exact_platform_without_opening_reception(self):
        sessions = [dict(session_id=sid, platform=platform, shop_id="same-shop-id",
                         display_name="同名店铺", identity_verified=True)
                    for sid, platform in (("pdd", "pinduoduo"), ("dy", "douyin"))]
        page, registry = self._ranking_dashboard(sessions)
        rows = [(("pinduoduo", "same-shop-id"), 7, 5), (("douyin", "same-shop-id"), 6, 4)]
        reception = Mock()
        page.enter_reception.connect(reception)
        page.open_shop.connect(reception)
        with patch("ui.reception_dashboard._day_stats", return_value=dict(by_shop=rows, by_hour=[0] * 24)) as read:
            dict(page.trend_range_buttons)["yesterday"].click()
            row = page.rank_rows.itemAt(1).widget()
            period = page.rank_date_range.text()
            read.reset_mock()
            registry.list_sessions.reset_mock()
            page.dashboard_scroll.ensureWidgetVisible(row)
            row.setFocus()
            QTest.keyClick(row, Qt.Key.Key_Return)
            self.assertEqual(page.shop_filter.currentData(), "dy")
            self.assertEqual(read.call_args.kwargs["shop_id"], ("douyin", "same-shop-id"))
            self.assertEqual(page.rank_rows.count(), 1)
            self.assertEqual(page.rank_date_range.text(), period)
            registry.list_sessions.assert_called_once()
            reception.assert_not_called()

    def test_rank_never_selects_a_rebound_or_ambiguous_account(self):
        session = dict(session_id="saved", platform="pinduoduo", shop_id="old-shop",
                       display_name="示例店铺", identity_verified=True)
        page, registry = self._ranking_dashboard([session])
        stats = dict(by_shop=[(("pinduoduo", "old-shop"), 3, 2)])
        page._refresh_rank(stats)
        row = page.rank_rows.itemAt(0).widget()
        for changed in ([dict(session, shop_id="new-shop")], [session, dict(session, session_id="same-shop")]):
            with self.subTest(session_count=len(changed)):
                registry.list_sessions.return_value = changed
                page.dashboard_scroll.ensureWidgetVisible(row)
                self.app.processEvents()
                QTest.mouseClick(row, Qt.MouseButton.LeftButton)
                QTest.qWait(15)
                self.assertIsNone(page.shop_filter.currentData())
                self.assertIn("绑定待核验", page.rank_action_note.text())
                self.app.processEvents()
                viewport = page.dashboard_scroll.viewport()
                self.assertTrue(viewport.rect().contains(
                    page.rank_action_note.mapTo(viewport, page.rank_action_note.rect().center())))
        page._refresh_shop_filter(registry.list_sessions())
        page._refresh_rank(stats)
        self.assertIsNone(page.rank_rows.itemAt(0).widget()._on_click)

    def test_ranking_refresh_restores_focus_by_shop_during_reorder(self):
        sessions = [dict(session_id=f"s-{i}", platform="douyin", shop_id=f"shop-{i}",
                         display_name=f"示例店铺{i}", identity_verified=True) for i in range(2)]
        page, _ = self._ranking_dashboard(sessions)
        page._refresh_rank(dict(by_shop=[(("douyin", "shop-0"), 6, 5), (("douyin", "shop-1"), 4, 3)]))
        self.app.processEvents()
        original = page.rank_rows.itemAt(0).widget()
        page.dashboard_scroll.ensureWidgetVisible(original)
        original.setFocus()
        self.app.processEvents()
        self.assertTrue(original.hasFocus())
        page._refresh_rank(dict(by_shop=[(("douyin", "shop-1"), 8, 7), (("douyin", "shop-0"), 7, 6)]))
        self.assertTrue(page.rank_rows.itemAt(1).widget().hasFocus())
        self.assertEqual(page.rank_rows.itemAt(1).widget()._rank_shop, ("douyin", "shop-0"))
        page._refresh_rank(dict(by_shop=[(("douyin", "shop-1"), 8, 7)]))
        self.app.processEvents()
        self.assertTrue(page.shop_filter.hasFocus())
        self.assertIsNone(page.shop_filter.currentData())
        viewport = page.dashboard_scroll.viewport()
        self.assertTrue(viewport.rect().contains(
            page.shop_filter.mapTo(viewport, page.shop_filter.rect().center())))

    def test_rank_uses_verified_store_names_within_each_platform(self):
        registry = Mock()

        def session(sid, shop_id, name, *, platform="pinduoduo", verified=True):
            return dict(session_id=sid, display_name=name, shop_id=shop_id,
                        platform=platform, identity_verified=verified)

        verified = session("s1", "101", "示例店铺 <A>")
        registry.list_sessions.return_value = [
            verified, session("s2", "101", "另一平台同 ID", platform="douyin"),
            session("s3", "102", "未核验", verified=False),
            session("s4", "103", "同店客服一"), session("s5", "103", "同店客服二"),
            session("s6", "104", "同店同名"), session("s7", "104", "同店同名"),
        ]
        with patch.object(ReceptionDashboard, "refresh"), patch(
                "core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=registry))
        self.addCleanup(dashboard.deleteLater)

        stats = {"by_shop": [(("pinduoduo", "101"), 9, 5), (("douyin", "101"), 8, 4),
                             (("pinduoduo", "102"), 8, 4), (("pinduoduo", "103"), 7, 3),
                             (("pinduoduo", "104"), 6, 2), (("pinduoduo", "105"), 5, 1)]}
        def current_labels():
            return [dashboard.rank_rows.itemAt(i).widget()._name_label
                    for i in range(dashboard.rank_rows.count())]

        dashboard._refresh_shop_filter(_read_dashboard_sessions(registry))
        dashboard._refresh_rank(stats)
        labels = current_labels()
        self.assertEqual([label.text() for label in labels],
                         ["示例店铺 <A>", "另一平台同 ID", "102", "103", "同店同名", "105"])
        self.assertIn("101", labels[0].toolTip())
        self.assertIn("&lt;A&gt;", labels[0].toolTip())
        row = dashboard.rank_rows.itemAt(0).widget()
        self.assertEqual([label.text() for label in row._count_labels], ["收 9", "回 5"])

        verified["display_name"] = "修订后名称"
        dashboard._refresh_shop_filter(_read_dashboard_sessions(registry))
        dashboard._refresh_rank(stats)
        self.assertEqual(current_labels()[0].text(), "修订后名称")
        registry.list_sessions.side_effect = RuntimeError("unavailable")
        dashboard._refresh_shop_filter(_read_dashboard_sessions(registry))
        dashboard._refresh_rank(stats)
        self.assertEqual(current_labels()[0].text(), "101 · 拼多多")

    def test_rank_distinguishes_different_same_named_shops_on_one_platform(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        keys = [("pinduoduo", "12123456"), ("pinduoduo", "34123456"),
                ("pinduoduo", "56565656"), ("douyin", "12123456")]
        page = SimpleNamespace(rank_rows=QVBoxLayout(host), phase_filter=QComboBox(),
                               shop_filter=QComboBox(), _receipt_shop_names=dict.fromkeys(keys, "同名店铺"))
        stats = {"by_shop": [(key, 6, rank) for key, rank in zip(keys, (5, 4, 3, 2))]}
        ReceptionDashboard._refresh_rank(page, stats)
        labels = [page.rank_rows.itemAt(i).widget()._name_label.text() for i in range(len(keys))]
        self.assertEqual(labels, ["编号 12123456 · 同名店铺 · 拼多多", "编号 34123456 · 同名店铺 · 拼多多",
                                  "编号 565656 · 同名店铺 · 拼多多", "同名店铺 · 飞鸽"])

    def test_selected_shop_does_not_receive_unscoped_stats(self):
        fake = SimpleNamespace(shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(), trend_range='today', _refresh_rank=Mock())
        fake.shop_filter.currentData.return_value = 'session-A'
        fake.phase_filter.currentText.return_value = '全部客服'
        with patch('ui.reception_dashboard._day_stats') as day_stats:
            ReceptionDashboard._refresh_chart_rank(fake)
        day_stats.assert_not_called()
        self.assertIn('筛选', fake.trend_chart.set_series.call_args.args[1])

    def test_verified_platform_shop_scopes_trend_and_rank_and_loses_access_on_failed_refresh(self):
        registry = Mock()
        registry.list_sessions.return_value = [
            dict(session_id='pdd', shop_id='123', platform='pinduoduo', identity_verified=True),
            dict(session_id='dy', shop_id='123', platform='douyin', identity_verified=True),
            dict(session_id='pending', shop_id='123', platform='pinduoduo', identity_verified=False),
        ]
        all_stats = {"by_hour": [4, 6] + [0] * 22,
                     "by_shop": [(('pinduoduo', '234'), 6, 4), (('pinduoduo', '123'), 4, 2)], "received": 10,
                     "by_day": {"2026-11-28": 10}}
        pdd_shop = ('pinduoduo', '123')
        dy_shop = ('douyin', '123')
        shop_stats = {"by_hour": [4] + [0] * 23, "by_shop": [(pdd_shop, 4, 2)], "received": 4,
                      "by_day": {"2026-11-22": 2, "2026-11-28": 2}}
        douyin_stats = {"by_hour": [2] + [0] * 23, "by_shop": [(dy_shop, 2, 1)], "received": 2,
                        "by_day": {"2026-11-28": 2}}

        def stats_for_scope(_root, _start, _end, *, shop_id=None):
            return {None: all_stats, pdd_shop: shop_stats, dy_shop: douyin_stats}[shop_id]

        with patch.object(ReceptionDashboard, 'refresh'), patch(
                'core.quota_client.quota_client', side_effect=RuntimeError('fake')), patch(
                'ui.reception_dashboard._day_stats', side_effect=stats_for_scope) as query:
            dashboard = ReceptionDashboard(SimpleNamespace(registry=registry))
            self.addCleanup(dashboard.deleteLater)
            dashboard._refresh_shop_filter(_read_dashboard_sessions(registry))
            dashboard.shop_filter.setCurrentIndex(dashboard.shop_filter.findData('pdd'))
            self.assertEqual(query.call_args.kwargs, {'shop_id': pdd_shop})
            self.assertEqual(dashboard.trend_chart._points, [('00:00', 4)])
            self.assertEqual(dashboard.rank_rows.count(), 1)
            self.assertEqual(dashboard.rank_rows.itemAt(0).widget()._name_label.text(), '123')

            query.reset_mock()
            now = datetime(2026, 11, 28, 12).timestamp()
            with patch('ui.reception_dashboard.time.time', return_value=now):
                dashboard._on_trend_range('week')
            query.assert_called_once()
            self.assertEqual(query.call_args.kwargs, {'shop_id': pdd_shop})
            self.assertEqual([value for _, value in dashboard.trend_chart._points], [2, 0, 0, 0, 0, 0, 2])

            dashboard.shop_filter.setCurrentIndex(dashboard.shop_filter.findData('dy'))
            self.assertEqual(query.call_args.kwargs, {'shop_id': dy_shop})
            dy_row = dashboard.rank_rows.itemAt(0).widget()
            self.assertEqual([label.text() for label in dy_row._count_labels], ["收 2", "回 1"])
            query.reset_mock()
            dashboard.shop_filter.setCurrentIndex(dashboard.shop_filter.findData('pending'))
            query.assert_not_called()
            self.assertIn('筛选', dashboard.rank_rows.itemAt(0).widget().text())

            dashboard.shop_filter.setCurrentIndex(dashboard.shop_filter.findData('pdd'))
            registry.list_sessions.side_effect = RuntimeError('registry unavailable')
            query.reset_mock()
            dashboard._refresh_shop_filter(_read_dashboard_sessions(registry))
            dashboard._refresh_chart_rank()
            query.assert_not_called()
            self.assertEqual(dashboard.shop_filter.currentData(), 'pdd')
            self.assertIn('筛选', dashboard.rank_rows.itemAt(0).widget().text())

            dashboard._reset_history_scope()
            self.assertEqual(query.call_args.kwargs, {})
            self.assertEqual(dashboard.rank_rows.count(), 2)

    def test_rank_does_not_apply_current_phase_to_shop_ranking(self):
        host = QWidget()
        rows = QVBoxLayout(host)
        fake = SimpleNamespace(rank_rows=rows, phase_filter=Mock(), shop_filter=Mock())
        fake.phase_filter.currentText.return_value = '示例客服'
        fake.shop_filter.currentData.return_value = None
        ReceptionDashboard._refresh_rank(fake)
        self.assertIn('筛选', rows.itemAt(0).widget().text())
        host.deleteLater()

    def test_trend_and_rank_use_the_same_half_open_date_range(self):
        fake = SimpleNamespace(shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(),
                               trend_range="yesterday", _refresh_rank=Mock())
        fake.shop_filter.currentData.return_value = None
        fake.phase_filter.currentText.return_value = "全部客服"
        stats = {"by_shop": [(("pinduoduo", "shop-1"), 5, 5)], "by_hour": [0] * 24,
                 "received": 5, "replied": 5, "ai_avg_seconds": None}
        stats["by_hour"][1] = 5
        with patch("ui.reception_dashboard._day_range", return_value=(100, 200)), \
             patch("ui.reception_dashboard._day_stats", return_value=stats) as day_stats:
            ReceptionDashboard._refresh_chart_rank(fake)
        day_stats.assert_called_once()
        self.assertEqual(day_stats.call_args.args[1:], (100, 200))
        fake._refresh_rank.assert_called_once_with(stats)
        self.assertEqual([value for _, value in fake.trend_chart.set_series.call_args.args[0]], [5])

    def test_week_rank_uses_the_full_window_and_trend_uses_daily_buckets(self):
        first_day = datetime(2026, 1, 10)
        start = first_day.timestamp()
        now = (first_day + timedelta(days=7, microseconds=-250_000)).timestamp()
        end = math.nextafter(now, math.inf)
        week_stats = {"by_shop": [(("pinduoduo", "shop-1"), 9, 4)], "received": 9,
                      "by_day": {"2026-01-10": 5, "2026-01-16": 4}}
        page = SimpleNamespace(shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(),
                               trend_range="week", _refresh_rank=Mock())
        page.shop_filter.currentData.return_value = None
        page.phase_filter.currentText.return_value = "全部客服"

        with patch("ui.reception_dashboard.time.time", return_value=now), \
             patch("ui.reception_dashboard._day_stats", return_value=week_stats) as day_stats:
            ReceptionDashboard._refresh_chart_rank(page)

        page._refresh_rank.assert_called_once_with(week_stats)
        day_stats.assert_called_once()
        self.assertEqual(day_stats.call_args.args[1:], (start, end))
        points = page.trend_chart.set_series.call_args.args[0]
        self.assertEqual([value for _, value in points], [5, 0, 0, 0, 0, 0, 4])

    def test_rank_hides_old_rows_immediately_when_date_changes(self):
        registry = SimpleNamespace(list_sessions=lambda: [])
        stats_today = {"by_shop": [(("pinduoduo", "today-shop"), 3, 3)], "by_hour": [0] * 24,
                       "received": 3, "replied": 3, "ai_avg_seconds": None}
        stats_today["by_hour"][12] = 3
        stats_yesterday = {"by_shop": [(("pinduoduo", "yesterday-shop"), 12, 12)], "by_hour": [0] * 24,
                           "received": 12, "replied": 12, "ai_avg_seconds": None}
        stats_yesterday["by_hour"][1] = 12
        with patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")), \
             patch("core.reception_dashboard_stats.reply_send_stats", return_value=dict(total=0)), \
             patch("ui.reception_dashboard._day_stats",
                   side_effect=lambda root, start, end:
                       stats_today if start >= 100 else stats_yesterday), \
             patch("ui.reception_dashboard._day_range",
                   side_effect=lambda key: (100, 200) if key == "today" else (0, 100)):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=registry))
            self.addCleanup(dashboard.deleteLater)
            dashboard.show()
            self.app.processEvents()
            old_row = dashboard.rank_rows.itemAt(0).widget()
            self.assertTrue(old_row.isVisible())
            self.assertIn("today-shop",
                          [label.text() for label in old_row.findChildren(QLabel)])
            dashboard._refresh_chart_rank()
            self.assertIs(dashboard.rank_rows.itemAt(0).widget(), old_row)
            dict(dashboard.trend_range_buttons)["yesterday"].click()
            self.assertTrue(old_row.isHidden())
            self.assertEqual(dashboard.rank_rows.count(), 1)
            self.assertEqual(dashboard.trend_chart._points[0][1], 12)
            dashboard.close()

    def test_a_late_date_read_cannot_replace_the_last_selected_day(self):
        page, _ = self._ranking_dashboard([])
        dates = dict(page.trend_range_buttons)
        today = datetime(2026, 12, 11).timestamp()
        yesterday = datetime(2026, 12, 10).timestamp()
        ranges = {'today': (today, today + 60), 'yesterday': (yesterday, today)}

        def stats_for_day(_root, start, _end):
            if start == yesterday:
                dates['today'].click()
                return dict(by_shop=[(('pinduoduo', 'yesterday-shop'), 8, 6)],
                            by_hour=[8] + [0] * 23)
            return dict(by_shop=[(('douyin', 'today-shop'), 2, 2)], by_hour=[2] + [0] * 23)

        with patch('ui.reception_dashboard._day_range', side_effect=ranges.__getitem__), \
             patch('ui.reception_dashboard._day_stats', side_effect=stats_for_day):
            dates['yesterday'].click()
        self.assertTrue(dates['today'].isChecked())
        self.assertEqual(page.trend_chart._points, [('00:00', 2)])
        self.assertEqual(page.rank_rows.itemAt(0).widget()._rank_shop, ('douyin', 'today-shop'))
        self.assertEqual(page.rank_date_range.text(), '统计日期 2026-12-11')

    def test_custom_date_applies_to_trend_and_ranking_together(self):
        stats = {"by_shop": [(("pinduoduo", "A"), 7, 7)], "by_hour": [0] * 24,
                 "received": 7, "replied": 7, "ai_avg_seconds": None}
        stats["by_hour"][23] = 7
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        self.addCleanup(dashboard.deleteLater)
        dashboard.history_date_picker.setDate(QDate(2026, 1, 10))
        self.addCleanup(dashboard.close)
        dashboard.show()
        dashboard.history_date_picker.setFocus()
        self.app.processEvents()
        with patch("ui.reception_dashboard._day_stats", return_value=stats), \
             patch.object(dashboard, "_refresh_rank", wraps=dashboard._refresh_rank) as rank:
            QTest.keyClick(dashboard.history_date_picker, Qt.Key.Key_Return)
        self.assertEqual(dashboard.trend_chart._points[0][1], 7)
        rank.assert_called_once_with(stats)
        self.assertIn("2026-01-10", dashboard.applied_history_date.text())
        dashboard.history_date_picker.setDate(QDate(2026, 1, 11))
        self.assertIn("2026-01-10", dashboard.applied_history_date.text())
        self.assertEqual(dashboard.trend_chart._points[0][1], 7)
        self.assertFalse(any(button.isChecked() for _, button in dashboard.trend_range_buttons))
        with patch("ui.reception_dashboard._day_stats", return_value=stats):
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
        stats = {"by_shop": [(("pinduoduo", "A"), 7, 7)], "by_hour": [0] * 24,
                 "received": 7, "replied": 7, "ai_avg_seconds": None}
        stats["by_hour"][11] = 7
        dashboard = SimpleNamespace(
            shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(),
            trend_range="today", _custom_history_date=now.date(), _refresh_rank=Mock(),
        )
        dashboard.shop_filter.currentData.return_value = None
        dashboard.phase_filter.currentText.return_value = "全部客服"
        with patch("ui.reception_dashboard.time.time", return_value=now.timestamp()), \
             patch("ui.reception_dashboard._day_stats", return_value=stats) as day_stats:
            ReceptionDashboard._refresh_chart_rank(dashboard)
            dashboard.trend_range = "custom"
            ReceptionDashboard._refresh_chart_rank(dashboard)

        self.assertEqual(len(dashboard._refresh_rank.call_args_list), 2)
        for call in dashboard._refresh_rank.call_args_list:
            self.assertEqual(call.args, (stats,))
        first, second = day_stats.call_args_list
        self.assertEqual(first.args, second.args)
        self.assertEqual(first.args[2], math.nextafter(now.timestamp(), math.inf))
        first_chart, second_chart = dashboard.trend_chart.set_series.call_args_list
        self.assertEqual(first_chart, second_chart)
        self.assertEqual(first_chart.args[0], [("11:00", 7)])

    def test_calendar_uses_the_earliest_supported_ledger_day(self):
        from datetime import timedelta

        with patch.object(ReceptionDashboard, "refresh"), patch(
                "core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        self.addCleanup(dashboard.deleteLater)
        first = dashboard.history_date_picker.minimumDate()
        self.assertEqual(first.toPyDate(), datetime.fromtimestamp(0).date())
        dashboard.history_date_picker.setDate(first)
        stats = dict(by_shop=[], by_hour=[0] * 24, received=0, replied=0)
        with patch("ui.reception_dashboard._day_stats", return_value=stats) as read:
            dashboard._apply_history_date()
        args = read.call_args.args
        self.assertEqual(args[1], 0.0)
        self.assertEqual(datetime.fromtimestamp(args[2]), datetime.combine(
            first.toPyDate() + timedelta(days=1), datetime.min.time()))
        self.assertIn(first.toString("yyyy-MM-dd"), dashboard.trend_note.text())
        self.assertIn("买家消息 0 条 · 已确认有答复 0 条", dashboard.trend_note.text())

    def test_rank_shows_applied_date_after_scrolling_and_updates_at_midnight(self):
        stats = {"by_shop": [(("pinduoduo", "示例店铺"), 5, 3)], "by_hour": [0] * 24, "received": 5}
        midnight = datetime(2026, 1, 1)
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        self.addCleanup(dashboard.deleteLater)
        dashboard.resize(320, 500)
        dashboard.show()
        self.addCleanup(dashboard.close)
        caption = dashboard.rank_panel.findChild(QLabel, "dashboardRankDateRange")
        self.assertIsNotNone(caption)

        with patch("ui.reception_dashboard._day_stats", return_value=stats), \
             patch("ui.reception_dashboard.time.time", return_value=midnight.timestamp()) as clock:
            dashboard._refresh_chart_rank()
            self.assertEqual(caption.text(), "统计日期 2026-01-01")
            buttons = dict(dashboard.trend_range_buttons)
            buttons["yesterday"].click()
            self.assertEqual(caption.text(), "统计日期 2025-12-31")
            buttons["week"].click()
            self.assertEqual(caption.text(), "统计日期 2025-12-26 至 2026-01-01")
            original_row = dashboard.rank_rows.itemAt(0).widget()
            clock.return_value += 24 * 60 * 60
            dashboard._refresh_chart_rank()
            self.assertEqual(caption.text(), "统计日期 2025-12-27 至 2026-01-02")
            self.assertIs(dashboard.rank_rows.itemAt(0).widget(), original_row)
            dashboard.history_date_picker.setDate(QDate(2025, 12, 29))
            self.assertEqual(caption.text(), "统计日期 2025-12-27 至 2026-01-02")
            dashboard.findChild(QPushButton, "dashboardApplyHistoryDate").click()
            self.assertEqual(caption.text(), "统计日期 2025-12-29")

        self.app.processEvents()
        scroll = dashboard.dashboard_scroll
        vertical = scroll.verticalScrollBar()
        vertical.setValue(caption.mapTo(scroll.widget(), caption.rect().topLeft()).y() - 12)
        self.app.processEvents()
        viewport = scroll.viewport()
        caption_bounds = caption.rect().translated(caption.mapTo(viewport, caption.rect().topLeft()))
        self.assertTrue(viewport.rect().contains(caption_bounds),
                        f"Rank calendar {caption_bounds} is outside {viewport.rect()} "
                        f"with scroll {vertical.value()}/{vertical.maximum()}")
        self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)

        with patch("ui.reception_dashboard._day_stats", side_effect=FileNotFoundError):
            dashboard._refresh_chart_rank()
        self.assertEqual(caption.text(), "统计日期 2025-12-29")
        self.assertIn("尚未建立", dashboard.rank_rows.itemAt(0).widget().text())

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
        hover = QPoint(int(chart._plot_area().center().x()), 80)
        # windows 真窗口下 QTest.mouseMove 依赖 OS 异步光标回报不可靠，
        # 与下方既有用例一致改用同步 sendEvent。
        self.app.sendEvent(chart, QMouseEvent(
            QEvent.Type.MouseMove, QPointF(hover), QPointF(hover),
            Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
            Qt.KeyboardModifier.NoModifier))
        self.app.processEvents()
        self.assertIn("该时段无回执记录", chart.toolTip())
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

    def test_chart_reserves_space_for_large_integer_ticks_and_keeps_plot_hover(self):
        chart = _LineChart("dashboardAxis")
        self.addCleanup(chart.deleteLater)
        chart.resize(240, 300)
        chart.set_series([("09:00", 1)])
        self.assertEqual(chart._axis_ticks(), (0, 1))
        small_left = chart._plot_area().left()

        peak = 1_500_000_001
        chart.set_series([("09:00", 1), ("10:00", peak), ("11:00", 7_000_000)])
        self.assertEqual(chart._axis_ticks(), (0, 750_000_000, peak))
        area = chart._plot_area()
        self.assertGreater(area.left(), small_left)
        self.assertGreaterEqual(area.left() - 10,
                                QFontMetrics(chart._axis_font, chart).horizontalAdvance(str(peak)))
        self.assertGreaterEqual(area.width(), 64)
        chart.show()
        self.addCleanup(chart.close)
        self.assertFalse(chart.grab().isNull())

        pos = QPointF(area.center().x(), area.top())
        move = QMouseEvent(QEvent.Type.MouseMove, pos, pos,
                           Qt.MouseButton.NoButton, Qt.MouseButton.NoButton,
                           Qt.KeyboardModifier.NoModifier)
        self.app.sendEvent(chart, move)
        self.assertEqual(chart.toolTip(), f"10:00\n买家消息 {peak} 条")

    def test_chart_exposes_points_and_empty_states_to_keyboard_users(self):
        host = QWidget()
        layout = QVBoxLayout(host)
        previous = QPushButton("今天")
        chart = _LineChart("keyboardTrend")
        following = QPushButton("进入客户接待")
        for widget in (previous, chart, following):
            layout.addWidget(widget)
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        chart.set_series([("09:00", 2), ("10:00", None), ("11:00", 0)])
        host.show()
        previous.setFocus()
        self.app.processEvents()

        QTest.keyClick(previous, Qt.Key.Key_Tab)
        self.assertTrue(chart.hasFocus())
        self.assertIn("09:00 买家消息 2 条", chart.accessibleDescription())
        QTest.keyClick(chart, Qt.Key.Key_Right)
        self.assertIn("10:00 该时段无回执记录", chart.accessibleDescription())
        QTest.keyClick(chart, Qt.Key.Key_End)
        self.assertIn("11:00 买家消息 0 条", chart.accessibleDescription())

        chart.set_series([("10:00", None), ("11:00", 4), ("12:00", 3)])
        self.assertIn("11:00 买家消息 4 条", chart.accessibleDescription())
        QTest.keyClick(chart, Qt.Key.Key_Home)
        self.assertIn("10:00 该时段无回执记录", chart.accessibleDescription())
        self.assertFalse(chart.grab().isNull())
        chart.set_series([], "收发统计读取失败")
        self.assertEqual(chart.accessibleDescription(), "收发统计读取失败")
        QTest.keyClick(chart, Qt.Key.Key_Tab)
        self.assertTrue(following.hasFocus())

    def test_chart_time_labels_keep_endpoints_without_crowding(self):
        chart = _LineChart("timeAxis")
        self.addCleanup(chart.deleteLater)
        self.addCleanup(chart.close)
        chart.set_series([(f"{hour:02d}:00", 2_000_000_000 if hour == 11 else 1)
                          for hour in range(10, 14)])
        chart._axis_font.setPixelSize(20)
        metrics = QFontMetrics(chart._axis_font, chart)

        for width, expected in ((240, ["10:00", "13:00"]),
                                (720, ["10:00", "12:00", "13:00"]),
                                (240, ["10:00", "13:00"])):
            with self.subTest(width=width):
                chart.resize(width, 300)
                area = chart._plot_area()
                labels = chart._time_axis_labels(area, metrics)
                self.assertEqual([text for text, _ in labels], expected)
                previous_right = 0
                for text, rect in labels:
                    self.assertGreaterEqual(rect.left() - previous_right, 8)
                    self.assertLessEqual(rect.right(), chart.width() - 8)
                    self.assertLessEqual(rect.bottom(), chart.height() - 6)
                    self.assertGreaterEqual(rect.width(), metrics.horizontalAdvance(text))
                    previous_right = rect.right()

        chart.show()
        chart.setFocus()
        self.app.processEvents()
        QTest.keyClick(chart, Qt.Key.Key_Right)
        self.assertIn("11:00 买家消息 2000000000 条", chart.accessibleDescription())
        self.assertFalse(chart.grab().isNull())

    def test_failed_stats_are_unknown_not_zero(self):
        fake = SimpleNamespace(reply_sent=Mock(), reply_pending=Mock(), reply_failed=Mock(), reply_confirm=Mock(),
                               reply_unverified=Mock(), _refresh_totals=Mock())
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
            _quota=client, power_remaining=Mock(), power_used=Mock(), power_plan=Mock(), power_status=Mock(),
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

    def test_submission_latency_is_not_labeled_platform_confirmation(self):
        page = SimpleNamespace(total_replied=Mock(), total_received=Mock(), ai_avg_latency=Mock())
        now = datetime(2026, 1, 10, 12).timestamp()
        with patch("ui.reception_dashboard.time.time", return_value=now), patch(
            "core.reception_dashboard_stats.overview_message_stats", return_value={
            "received": 1, "replied": 0, "ai_avg_seconds": 20.0, "source": "ready",
        }) as day_stats, patch("ui.reception_dashboard.confirmation_response_stats", return_value={
            "source": "ready", "samples_by_platform": {"pinduoduo": 0, "douyin": 0},
            "average_seconds": None,
        }):
            ReceptionDashboard._refresh_totals(page)
        self.assertEqual(day_stats.call_args.args[1:], (0.0, math.nextafter(now, math.inf)))
        self.assertEqual(page.total_replied.set_value.call_args.args, (0,))
        self.assertEqual(page.ai_avg_latency.set_value.call_args.args, ("—",))
        self.assertEqual(page.ai_avg_latency.set_subtitle.call_args.args, ("累计确认样本 · 拼多多暂无样本 · 飞鸽暂无样本",))

    def test_response_time_card_explains_the_confirmation_timestamp(self):
        with patch.object(ReceptionDashboard, "refresh"), patch(
                "core.quota_client.quota_client", side_effect=RuntimeError("no quota in fixture")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        self.addCleanup(dashboard.deleteLater)
        self.assertEqual(dashboard.ai_avg_latency.title_label.text(), "平均确认耗时")
        self.assertIn("从首次收到买家消息到平台确认出站", dashboard.ai_avg_latency.toolTip())
        self.assertIn("也包含符合条件的兜底回复", dashboard.ai_avg_latency.toolTip())

    def test_shop_summary_uses_saved_identity_and_rejects_invalid_data(self):
        registry = Mock()
        registry.list_sessions.return_value = [
            {'platform': 'douyin', 'identity_verified': True},
            {'platform': 'pinduoduo', 'identity_verified': False}]
        fake = SimpleNamespace(_reception=SimpleNamespace(registry=registry), shop_total=Mock(),
                               shop_verified=Mock(), platform_total=Mock(), refresh_note=Mock(),
                               shop_attention_button=Mock())
        ReceptionDashboard._refresh_shops(fake, _read_dashboard_sessions(registry))
        fake.shop_total.set_value.assert_called_with(2)
        fake.shop_verified.set_value.assert_called_with(1)
        fake.platform_total.set_value.assert_called_with(2)
        registry.list_sessions.return_value = [{'platform': 'douyin', 'identity_verified': 'unknown'}]
        ReceptionDashboard._refresh_shops(fake, _read_dashboard_sessions(registry))
        for card in (fake.shop_total, fake.shop_verified, fake.platform_total):
            card.set_value.assert_called_with('—')

    def test_shop_total_shows_only_current_verified_fleet_readiness(self):
        registry = Mock()
        registry.list_sessions.return_value = [
            {'session_id': 'dy-shop', 'platform': 'douyin', 'identity_verified': True, 'auto_reply_enabled': False},
            {'session_id': 'pdd-shop', 'platform': 'pinduoduo', 'identity_verified': True, 'auto_reply_enabled': False},
        ]
        fleet = Mock()
        page = SimpleNamespace(_reception=SimpleNamespace(registry=registry, fleet=fleet),
                               shop_total=Mock(), shop_verified=Mock(), platform_total=Mock(),
                               refresh_note=Mock(), shop_attention_button=Mock())
        running = {'phase': 'RUNNING', 'reason': 'BACKEND_READY', 'enabled': True, 'ready': True}
        off = {'phase': 'OFF', 'reason': 'NOT_ENABLED', 'enabled': False, 'ready': False}
        report = {'phase': 'PARTIAL', 'total': 2, 'ready': 1, 'reconnecting': 1,
                  'stores': {'dy-shop': running, 'pdd-shop': dict(off, phase='RECONNECTING', reconnecting=True)}}
        fleet.metadata.return_value = report

        ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))

        page.shop_total.set_value.assert_called_with(2)
        page.shop_total.set_subtitle.assert_called_with('接待就绪 1 店 · 重连中 1 店')
        page.shop_attention_button.setText.assert_called_with('核对 1 家店铺')
        for live_identity in ('mismatch', 'unverified'):
            with self.subTest(live_identity=live_identity):
                page._reception.account_states = {'dy-shop': live_identity}
                ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
                page.shop_total.set_subtitle.assert_called_with('接待就绪 0 店 · 重连中 1 店 · 待核对 1 店')
                page.shop_attention_button.setText.assert_called_with('核对 2 家店铺')
        page._reception.account_states['dy-shop'] = 'verified'
        running.update(in_flight=True, dispatch_pending=True)
        ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
        page.shop_total.set_subtitle.assert_called_with('接待就绪 1 店 · 重连中 1 店\n有接待任务处理中 1 店')
        running.pop('in_flight')
        running.pop('dispatch_pending')
        page.shop_verified.set_value.assert_called_with(2)
        page.shop_attention_button.setVisible.assert_called_with(True)

        waiting = dict(off, phase='BLOCKED', reason='LOGIN_REQUIRED', platform='douyin')
        fleet.metadata.return_value = dict(report, stores={'dy-shop': waiting, 'pdd-shop': running})
        page._reception.account_states['dy-shop'] = 'unverified'
        ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
        page.shop_total.set_subtitle.assert_called_with('接待就绪 1 店 · 待核对 1 店\n其中 1 店等待平台登录核验')
        page.shop_attention_button.setText.assert_called_with('核对 1 家店铺')
        page._reception.account_states['dy-shop'] = 'mismatch'
        ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
        page.shop_total.set_subtitle.assert_called_with('接待就绪 1 店 · 待核对 1 店')
        page._reception.account_states['dy-shop'] = 'verified'

        fleet.metadata.return_value = dict(report, phase='OFF', ready=0, reconnecting=0,
                                           stores={'dy-shop': off, 'pdd-shop': off})
        ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
        page.shop_total.set_subtitle.assert_called_with('接待就绪 0 店 · 未接待 2 店')
        page.shop_attention_button.setVisible.assert_called_with(False)

        preparing = dict(off, phase='PREPARING', reason='LOGIN_AND_SOURCE_CHECK')
        page._reception._receive_display_warning = lambda sid: '接收结果待核验' if sid == 'dy-shop' else ''
        fleet.metadata.return_value = dict(report, ready=0, reconnecting=0,
                                           stores={'dy-shop': preparing, 'pdd-shop': preparing})
        ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
        page.shop_total.set_subtitle.assert_called_with('接待就绪 0 店 · 准备中 1 店 · 待核对 1 店')
        page.shop_attention_button.setVisible.assert_called_with(True)
        page._reception._receive_display_warning = lambda sid: ''
        ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
        page.shop_total.set_subtitle.assert_called_with('接待就绪 0 店 · 准备中 2 店')
        page.shop_attention_button.setVisible.assert_called_with(False)

        fleet.metadata.return_value = dict(report, total=1, ready=1, reconnecting=0,
                                           stores={'dy-shop': dict(running, enabled=False)})
        fleet.store_metadata.return_value = dict(off, phase="PAUSED", reason="RECEIVE_RESULT_UNVERIFIED")
        ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
        fleet.store_metadata.assert_called_once_with("pdd-shop")
        page.shop_total.set_subtitle.assert_called_with("接待就绪 0 店 · 待核对 2 店\n其中 1 店接收结果待核验")
        page.shop_attention_button.setText.assert_called_with('核对 2 家店铺')
        page.shop_attention_button.setVisible.assert_called_with(True)

        invalid_reports = (
            dict(report, stores={'dy-shop': {}, 'removed-shop': {}}),
            dict(report, phase='DISPOSED'),
            dict(report, ready=True),
            dict(report, total=1),
            dict(report, reconnecting=3),
        )
        for invalid in invalid_reports:
            with self.subTest(report=invalid):
                page.shop_total.reset_mock()
                fleet.metadata.return_value = invalid
                ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
                page.shop_total.set_value.assert_called_with(2)
                page.shop_total.set_subtitle.assert_called_with('接待状态待核验')
                page.shop_attention_button.setVisible.assert_called_with(False)

        fleet.metadata.side_effect = RuntimeError('fleet unavailable')
        page.shop_total.reset_mock()
        ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
        page.shop_total.set_value.assert_called_with(2)
        page.shop_total.set_subtitle.assert_called_with('接待状态待核验')

        registry.list_sessions.side_effect = RuntimeError('registry unavailable')
        fleet.metadata.reset_mock()
        ReceptionDashboard._refresh_shops(page, _read_dashboard_sessions(registry))
        page.shop_total.set_value.assert_called_with('—')
        fleet.metadata.assert_not_called()

    def test_unknown_watchdog_count_preserves_other_history(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'history.jsonl'
            path.write_text('{"ts":1,"alias":"shop-1","candidates":2}\n'
                            '{"ts":2,"alias":"shop-2","candidates":null}\n', encoding='utf8')
            with patch('ui.reception_dashboard._WATCHDOG_PATH', path):
                rows, error = _read_watchdog_history()
            self.assertEqual(error, '')
            self.assertEqual(len(rows), 2)
            self.assertIsNone(rows[1]['candidates'])

    def test_unknown_samples_are_gaps_instead_of_zero_or_partial_totals(self):
        rows = [{'ts': 3601, 'alias': 'shop-1', 'candidates': 2},
                {'ts': 3602, 'alias': 'shop-2', 'candidates': None},
                {'ts': 7201, 'alias': 'shop-1', 'candidates': 3},
                {'ts': 10801, 'alias': 'shop-2', 'candidates': None}]
        self.assertEqual([v for _, v in _watchdog_series(rows=rows)], [None, 3, None])
        self.assertEqual([v for _, v in _watchdog_series(rows=rows, alias_filter='shop-1')], [2, 3])
        self.assertEqual(_shop_ranking(rows=rows), [('shop-1', 3)])

    def test_stale_watchdog_rows_cannot_supply_current_counts(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'history.jsonl'
            with patch('ui.reception_dashboard._WATCHDOG_PATH', path):
                path.write_text('{"ts":1,"alias":"shop-1","candidates":null,'
                                '"snapshot_state":"stale"}', encoding='utf8')
                rows, error = _read_watchdog_history()
                self.assertEqual(error, '')
                self.assertEqual(len(rows), 1)
                path.write_text('{"ts":1,"alias":"shop-1","candidates":2,'
                                '"snapshot_state":"stale"}', encoding='utf8')
                rows, error = _read_watchdog_history()
                self.assertEqual(rows, [])
                self.assertIn('格式异常', error)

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
        with patch('ui.reception_dashboard._day_stats', side_effect=RuntimeError('unreadable')):
            ReceptionDashboard._refresh_chart_rank(fake)
        self.assertIn('读取失败', fake.trend_chart.set_series.call_args.args[1])
        fake._refresh_rank.assert_called_once()
        self.assertIn('读取失败', fake._refresh_rank.call_args.kwargs.get('error', ''))

    def test_receipt_ledger_status_updates_trend_ranking_and_totals(self):
        fake = SimpleNamespace(
            shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(), trend_range="today",
            _refresh_rank=Mock(), total_replied=Mock(), total_received=Mock(), ai_avg_latency=Mock(),
        )
        fake.shop_filter.currentData.return_value = None
        fake.phase_filter.currentText.return_value = "全部客服"
        stats = dict(by_shop=[], by_hour=[0] * 24, received=0, replied=0, ai_avg_seconds=None)
        with patch("core.reception_dashboard_stats.overview_message_stats") as read_stats, \
             patch("ui.reception_dashboard.confirmation_response_stats") as read_timing:
            for source, message in (("missing", "回执账本尚未建立"), ("error", "读取失败"),
                                    ("ready", "暂无可显示的回执记录")):
                with self.subTest(source=source):
                    read_stats.return_value = {**stats, "source": source}
                    read_timing.return_value = {"source": source, "samples_by_platform": {}, "average_seconds": None}
                    ReceptionDashboard._refresh_chart_rank(fake)
                    ReceptionDashboard._refresh_totals(fake)
                    self.assertIn(message, fake.trend_chart.set_series.call_args.args[1])
                    if source == "ready":
                        fake._refresh_rank.assert_called_with(read_stats.return_value)
                        fake.total_replied.set_value.assert_called_with(0)
                        fake.total_received.set_value.assert_called_with(0)
                        fake.ai_avg_latency.set_value.assert_called_with("—")
                    else:
                        self.assertIn(message, fake._refresh_rank.call_args.kwargs["error"])
                        for card in (fake.total_replied, fake.total_received):
                            card.set_value.assert_called_with("—")
                            self.assertIn(message, card.set_subtitle.call_args.args[0])
                        fake.ai_avg_latency.set_value.assert_called_with("—")
                        self.assertIn("尚未建立" if source == "missing" else "读取失败",
                                      fake.ai_avg_latency.set_subtitle.call_args.args[0])

    def test_overview_distinguishes_platform_answer_from_our_send(self):
        view = SimpleNamespace(registry=Mock())
        view.registry.list_sessions.return_value = []
        receipts = dict(source="ready", by_shop=[(("pinduoduo", "示例店铺"), 1, 1)], by_hour=[0] * 24,
                        received=1, replied=1, ai_avg_seconds=None)
        sends = dict(source="ready", sent=0, pending=0, failed=0, total=0, unverified=0)
        with patch("ui.reception_dashboard._day_stats", return_value=receipts), patch(
                "core.reception_dashboard_stats.reply_send_stats", return_value=sends):
            dashboard = ReceptionDashboard(view)
        self.addCleanup(dashboard.deleteLater)
        self.assertEqual(dashboard.reply_sent.value_label.text(), "0")
        self.assertEqual(dashboard.total_replied.value_label.text(), "1")
        self.assertEqual(dashboard.total_replied.title_label.text(), "累计已确认答复")
        self.assertIn("发送方可能未知", dashboard.total_replied.sub_label.text())
        explanations = [label.text() for label in dashboard.rank_panel.findChildren(QLabel)]
        self.assertIn("回 1", explanations)
        self.assertTrue(any("本地账本关联" in label and "回为平台已确认有答复" in label
                            and "发送方可能未知" in label for label in explanations))

    def test_ranking_date_discloses_partial_ledger_coverage_until_it_recovers(self):
        with patch.object(ReceptionDashboard, "refresh"), patch(
                "core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        self.addCleanup(dashboard.deleteLater)
        today = datetime(2026, 1, 10, 12).timestamp()
        stats = dict(by_shop=[(("pinduoduo", "示例店"), 2, 1)], by_hour=[0] * 24)
        stats["by_hour"][10] = 2
        with patch("ui.reception_dashboard.time.time", return_value=today), patch(
                "ui.reception_dashboard._day_stats") as read:
            note = "飞鸽账本尚未建立。"
            read.return_value = {**stats, "missing_platforms": ("douyin",)}
            dashboard._refresh_chart_rank()
            self.assertIn(note, dashboard.trend_note.text())
            self.assertIn("统计日期 2026-01-10", dashboard.trend_note.text())
            self.assertIn(note, dashboard.rank_date_range.text())
            self.assertIn("统计日期 2026-01-10", dashboard.rank_date_range.text())
            row = dashboard.rank_rows.itemAt(0).widget()
            self.assertEqual([label.text() for label in row._count_labels], ["收 2", "回 1"])

            read.return_value = {**stats, "missing_platforms": ()}
            dashboard._refresh_chart_rank()
            self.assertNotIn(note, dashboard.trend_note.text())
            self.assertEqual(dashboard.rank_date_range.text(), "统计日期 2026-01-10")
            self.assertIs(dashboard.rank_rows.itemAt(0).widget(), row)

    def test_phase_filter_does_not_show_unfiltered_trend(self):
        fake = SimpleNamespace(shop_filter=Mock(), phase_filter=Mock(), trend_chart=Mock(), trend_range='today', _refresh_rank=Mock())
        fake.shop_filter.currentData.return_value = None
        fake.phase_filter.currentText.return_value = '示例客服'
        with patch('ui.reception_dashboard._day_stats') as day_stats:
            ReceptionDashboard._refresh_chart_rank(fake)
        day_stats.assert_not_called()
        self.assertIn('筛选', fake.trend_chart.set_series.call_args.args[1])

    def test_no_confirmed_sample_does_not_display_fabricated_100_percent(self):
        fake = SimpleNamespace(reply_sent=Mock(), reply_pending=Mock(), reply_failed=Mock(), reply_confirm=Mock(),
                               reply_unverified=Mock(), _refresh_totals=Mock())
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
        self.assertIn('按账本更新时间', dashboard.findChild(QLabel, 'dashboardSummaryScope').text())
        dashboard.close()
        dashboard.deleteLater()

    def test_send_metrics_disclose_all_store_scope(self):
        fake = SimpleNamespace(reply_sent=Mock(), reply_pending=Mock(), reply_failed=Mock(), reply_confirm=Mock(),
                               reply_unverified=Mock(), _refresh_totals=Mock())
        stats = dict(sent=1, pending=2, failed=1, total=4, unverified=3)
        with patch('core.reception_dashboard_stats.reply_send_stats', return_value=stats):
            ReceptionDashboard._refresh_reply_stats(fake)
        for card in (fake.reply_sent, fake.reply_pending, fake.reply_failed, fake.reply_confirm):
            self.assertIn('全部店铺', card.set_subtitle.call_args.args[0])
            self.assertIn('不含待核验', card.set_subtitle.call_args.args[0])
        fake.reply_confirm.set_value.assert_called_once_with('50%')
        self.assertIn('1 / 2 条', fake.reply_confirm.set_subtitle.call_args.args[0])
        self.assertIn('待处理记录', fake.reply_confirm.set_subtitle.call_args.args[0])
        with patch('core.reception_dashboard_stats.reply_send_stats', return_value=dict(sent=0, pending=0, failed=0, total=0)):
            ReceptionDashboard._refresh_reply_stats(fake)
        self.assertIn('全部店铺', fake.reply_sent.set_subtitle.call_args.args[0])
        self.assertIn('数据源待核验', fake.reply_sent.set_subtitle.call_args.args[0])

    def test_inconsistent_reply_counts_are_displayed_as_unavailable(self):
        cards = {name: Mock() for name in (
            "reply_sent", "reply_pending", "reply_failed", "reply_confirm", "reply_unverified",
        )}
        cards["_refresh_totals"] = Mock()
        stats = dict(sent=2, pending=0, failed=1, total=0, unverified=0)
        with patch("core.reception_dashboard_stats.reply_send_stats", return_value=stats):
            ReceptionDashboard._refresh_reply_stats(SimpleNamespace(**cards))
        for name in ("reply_sent", "reply_pending", "reply_failed", "reply_confirm",
                     "reply_unverified"):
            card = cards[name]
            card.set_value.assert_called_once_with("—")
            self.assertIn("数据读取失败", card.set_subtitle.call_args.args[0])

    def test_unverified_outcomes_are_shown_separately_when_available(self):
        fake = SimpleNamespace(reply_sent=Mock(), reply_pending=Mock(), reply_failed=Mock(),
                               reply_confirm=Mock(), reply_unverified=Mock(),
                               _refresh_totals=Mock())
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

        self.assertIn("2 条待核验", fake.reply_confirm.set_subtitle.call_args.args[0])
        with patch("core.reception_dashboard_stats.reply_send_stats",
                   return_value=dict(base, pending=3, total=3, unverified=2)):
            ReceptionDashboard._refresh_reply_stats(fake)
        fake.reply_confirm.set_value.assert_called_with("—")
        self.assertIn("3 条待处理、2 条待核验", fake.reply_confirm.set_subtitle.call_args.args[0])

    def test_reply_metrics_distinguish_an_empty_ledger_from_unavailable_data(self):
        fake = SimpleNamespace(reply_sent=Mock(), reply_pending=Mock(), reply_failed=Mock(),
                               reply_confirm=Mock(), reply_unverified=Mock(), _refresh_totals=Mock())
        base = dict(sent=0, pending=0, failed=0, total=0, unverified=0)
        for source, value, subtitle in (
                ("ready", 0, "暂无发送账本记录"),
                ("missing", "—", "发送账本尚未建立"),
                ("error", "—", "数据读取失败")):
            with self.subTest(source=source), patch("core.reception_dashboard_stats.reply_send_stats",
                                                    return_value=dict(base, source=source)):
                ReceptionDashboard._refresh_reply_stats(fake)
                fake.reply_sent.set_value.assert_called_with(value)
                fake.reply_unverified.set_value.assert_called_with(value)
                fake.reply_confirm.set_value.assert_called_with("—")
                self.assertIn(subtitle, fake.reply_sent.set_subtitle.call_args.args[0])
                if source == "ready":
                    self.assertIn("暂无待核验发送", fake.reply_unverified.set_subtitle.call_args.args[0])
        self.assertEqual(fake._refresh_totals.call_count, 3)

    def test_shop_filter_keeps_same_named_accounts_and_retains_selection_on_failure(self):
        combo = QComboBox()
        registry = Mock()
        registry.list_sessions.return_value = [
            {'session_id': 'a', 'display_name': '同名', 'platform': 'douyin'},
            {'session_id': 'b', 'display_name': '同名', 'platform': 'pinduoduo'}]
        fake = SimpleNamespace(shop_filter=combo, _reception=SimpleNamespace(registry=registry))
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake, _read_dashboard_sessions(registry)))
        self.assertEqual(combo.count(), 3)
        combo.setCurrentIndex(combo.findData('b'))
        registry.list_sessions.side_effect = RuntimeError('unavailable')
        self.assertFalse(ReceptionDashboard._refresh_shop_filter(fake, _read_dashboard_sessions(registry)))
        self.assertEqual(combo.currentData(), 'b')
        self.assertIn('读取失败', combo.toolTip())
        registry.list_sessions.side_effect = None
        registry.list_sessions.return_value = [{'session_id': 'a', 'display_name': '同名', 'platform': 'douyin'}]
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake, _read_dashboard_sessions(registry)))
        self.assertEqual(combo.currentData(), 'b')
        self.assertIn('未找到', combo.currentText())
        registry.list_sessions.return_value = [
            {'session_id': 'first-123456', 'display_name': '同名', 'platform': 'douyin'},
            {'session_id': 'second-123456', 'display_name': '同名', 'platform': 'douyin'}]
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake, _read_dashboard_sessions(registry)))
        labels = [combo.itemText(combo.findData(sid)) for sid in ('first-123456', 'second-123456')]
        self.assertNotEqual(labels[0], labels[1])
        combo.deleteLater()

    def test_overview_uses_one_shop_snapshot_per_refresh_and_recovers_from_read_failure(self):
        registry = Mock()
        first = dict(session_id='first', display_name='示例店 A', platform='douyin',
                     identity_verified=True, shop_id='10001')
        second = dict(session_id='second', display_name='示例店 B', platform='pinduoduo',
                      identity_verified=True, shop_id='20001')
        registry.list_sessions.side_effect = [[first], OSError('temporary'), [first, second]]
        with patch.object(ReceptionDashboard, 'refresh'), patch(
                'core.quota_client.quota_client', side_effect=RuntimeError('fake')):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=registry))
        self.addCleanup(dashboard.deleteLater)
        with patch.object(dashboard, '_refresh_learned_products'), patch.object(
                dashboard, '_refresh_reply_stats'), patch(
                'ui.reception_dashboard._day_stats', return_value={
                    'by_hour': [1] + [0] * 23, 'by_shop': [(('douyin', '10001'), 1, 1)],
                }) as query:
            dashboard.refresh()
            registry.list_sessions.assert_called_once_with()
            self.assertEqual(dashboard.shop_total.value_label.text(), '1')
            self.assertEqual(dashboard.shop_filter.count(), 2)
            dashboard.shop_filter.setCurrentIndex(dashboard.shop_filter.findData('first'))
            self.assertEqual(query.call_args.kwargs, {'shop_id': ('douyin', '10001')})

            query.reset_mock()
            dashboard.refresh()
            self.assertEqual(registry.list_sessions.call_count, 2)
            self.assertEqual(dashboard.shop_total.value_label.text(), '—')
            self.assertEqual(dashboard.shop_filter.currentData(), 'first')
            self.assertIn('读取失败', dashboard.shop_filter.toolTip())
            query.assert_not_called()

            dashboard.refresh()
            self.assertEqual(registry.list_sessions.call_count, 3)
            self.assertEqual(dashboard.shop_total.value_label.text(), '2')
            self.assertEqual(dashboard.shop_filter.count(), 3)
            self.assertEqual(dashboard.shop_filter.currentData(), 'first')
            self.assertEqual(query.call_args.kwargs, {'shop_id': ('douyin', '10001')})

    def test_open_shop_filter_keeps_rebound_account_out_of_the_previous_scope(self):
        original = dict(session_id='saved', display_name='旧店铺', platform='douyin',
                        identity_verified=True, shop_id='old-shop', user_id='seller-a')
        rebound = dict(original, display_name='新店铺', shop_id='new-shop', user_id='seller-b')
        page, registry = self._ranking_dashboard([original])

        def stats_for_scope(_root, _start, _end, *, shop_id):
            count = 3 if shop_id == ('douyin', 'old-shop') else 9
            return dict(by_hour=[count] + [0] * 23, by_shop=[(shop_id, count, count)])

        with patch('ui.reception_dashboard._day_stats', side_effect=stats_for_scope) as query, \
             patch.object(page, '_refresh_learned_products'), patch.object(page, '_refresh_reply_stats'):
            page.shop_filter.setCurrentIndex(page.shop_filter.findData('saved'))
            self.assertEqual(page.trend_chart._points, [('00:00', 3)])
            page.shop_filter.showPopup()
            self.assertTrue(page.shop_filter.view().isVisible())
            try:
                registry.list_sessions.return_value = [rebound]
                query.reset_mock()
                page.refresh()
                self.assertEqual(page.shop_filter.currentText(), '旧店铺 · 飞鸽')
                query.assert_not_called()
                self.assertEqual(page.trend_chart._points, [])
                self.assertIn('绑定', page.rank_rows.itemAt(0).widget().text())
                notice = page.findChild(QLabel, 'dashboardShopBindingNotice')
                self.assertIsNotNone(notice)
                self.assertTrue(notice.isVisible())
                self.assertIn('重新选择', notice.text())
            finally:
                page.shop_filter.hidePopup()

            page.refresh()
            self.assertIn('新店铺', page.shop_filter.currentText())
            query.assert_not_called()
            page.shop_filter.showPopup()
            view = page.shop_filter.view()
            index = page.shop_filter.model().index(page.shop_filter.findData('saved'), 0)
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(index).center())
            query.assert_called_once()
            self.assertEqual(query.call_args.kwargs['shop_id'], ('douyin', 'new-shop'))
            self.assertEqual(page.trend_chart._points, [('00:00', 9)])
            self.assertFalse(notice.isVisible())

    def test_dashboard_keeps_all_shops_option_when_first_shop_read_fails(self):
        registry = Mock()
        registry.list_sessions.side_effect = RuntimeError("unavailable")
        with patch.object(ReceptionDashboard, "refresh"), patch(
                "core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=registry))
        self.addCleanup(dashboard.deleteLater)

        self.assertFalse(dashboard._refresh_shop_filter(_read_dashboard_sessions(registry)))
        self.assertEqual(dashboard.shop_filter.currentText(), "全部店铺")
        self.assertIn("读取失败", dashboard.shop_filter.toolTip())
        registry.list_sessions.side_effect = None
        registry.list_sessions.return_value = [{"session_id": "recovered"}]
        self.assertTrue(dashboard._refresh_shop_filter(_read_dashboard_sessions(registry)))
        self.assertEqual(dashboard.shop_filter.currentText(), "全部店铺")
        self.assertGreater(dashboard.shop_filter.findData("recovered"), 0)

    def test_shop_filter_refresh_does_not_rebuild_an_open_or_unchanged_list(self):
        combo = QComboBox()
        registry = Mock()
        registry.list_sessions.return_value = [{'session_id': 'a', 'display_name': '店 A', 'platform': 'douyin'}]
        fake = SimpleNamespace(shop_filter=combo, _reception=SimpleNamespace(registry=registry))
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake, _read_dashboard_sessions(registry)))
        combo.setCurrentIndex(combo.findData('a'))
        with patch.object(combo, 'clear', wraps=combo.clear) as clear:
            self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake, _read_dashboard_sessions(registry)))
            clear.assert_not_called()
            registry.list_sessions.return_value.append({'session_id': 'b', 'display_name': '店 B', 'platform': 'douyin'})
            with patch.object(combo.view(), 'isVisible', return_value=True):
                self.assertFalse(ReceptionDashboard._refresh_shop_filter(fake, _read_dashboard_sessions(registry)))
            clear.assert_not_called()
        self.assertEqual(combo.currentData(), 'a')
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake, _read_dashboard_sessions(registry)))
        self.assertEqual(combo.currentData(), 'a')
        self.assertGreater(combo.findData('b'), 0)
        combo.blockSignals(True)
        registry.list_sessions.return_value.pop()
        self.assertTrue(ReceptionDashboard._refresh_shop_filter(fake, _read_dashboard_sessions(registry)))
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
        self.app.processEvents()
        scroll.ensureWidgetVisible(dashboard.enter_button)
        self.app.processEvents()
        point = dashboard.enter_button.mapTo(scroll.viewport(), dashboard.enter_button.rect().center())
        self.assertTrue(scroll.viewport().rect().contains(point), (point, scroll.viewport().rect()))
        self.assertEqual(dashboard.shop_filter.currentData(), 'fake-session')
        dashboard.close()
        dashboard.deleteLater()

    def test_wheel_over_dashboard_filters_scrolls_without_editing_selection(self):
        with patch.object(ReceptionDashboard, 'refresh'), \
             patch('core.quota_client.quota_client', side_effect=RuntimeError('fake')):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        self.addCleanup(dashboard.deleteLater)
        self.addCleanup(dashboard.close)
        dashboard.resize(320, 480)
        dashboard.show()
        dashboard._refresh_timer.stop()
        self.app.processEvents()
        shop = dashboard.shop_filter
        date = dashboard.history_date_picker
        shop.addItem('示例店铺', 'shop-1')
        selected_date = QDate(2026, 10, 26)
        date.setDate(selected_date)
        scroll = dashboard.dashboard_scroll
        bar = scroll.verticalScrollBar()

        for label, control in (('店铺', shop), ('日期', date), ('日期输入框', date.lineEdit())):
            with self.subTest(control=label):
                scroll.ensureWidgetVisible(control, 0, 0)
                control.setFocus()
                self.app.processEvents()
                before = bar.value()
                pos = control.rect().center()
                event = QWheelEvent(QPointF(pos), QPointF(control.mapToGlobal(pos)),
                                    QPoint(), QPoint(0, -120), Qt.MouseButton.NoButton,
                                    Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
                QApplication.sendEvent(control, event)
                self.app.processEvents()
                self.assertIsNone(shop.currentData())
                self.assertEqual(date.date(), selected_date)
                self.assertGreater(bar.value(), before)

        with patch.object(dashboard, '_refresh_chart_rank'):
            shop.setFocus()
            QTest.keyClick(shop, Qt.Key.Key_Down)
            self.assertEqual(shop.currentData(), 'shop-1')
            date.setFocus()
            date.setCurrentSection(date.Section.DaySection)
            QTest.keyClick(date, Qt.Key.Key_Up)
            self.assertEqual(date.date(), selected_date.addDays(1))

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
        dashboard._refresh_shop_filter(registry.list_sessions())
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
        dashboard._refresh_shops(_read_dashboard_sessions(registry))
        self.assertIn("已不可用", dashboard.reception_note.text())
        self.assertFalse(dashboard.reception_note.isHidden())
        dashboard.shop_filter.setCurrentIndex(0)
        self.assertTrue(dashboard.reception_note.isHidden())

    def test_enter_reception_rechecks_the_operator_even_when_the_shop_name_is_unchanged(self):
        first = dict(session_id='saved', platform='douyin', shop_id='shop-100',
                     display_name='同一家店', user_id='first-operator', identity_verified=True)
        page, registry = self._ranking_dashboard([first])
        open_shop = Mock()
        page.open_shop.connect(open_shop)
        with patch('ui.reception_dashboard._day_stats', return_value=dict(by_hour=[0] * 24, by_shop=[])):
            page.shop_filter.setCurrentIndex(page.shop_filter.findData('saved'))
            page.enter_button.click()
            open_shop.assert_called_once_with('saved')
            registry.list_sessions.return_value = [dict(first, user_id='second-operator')]
            page.enter_button.click()
            open_shop.assert_called_once_with('saved')
            self.assertIn('绑定待核验', page.reception_note.text())
            self.assertEqual(page.shop_filter.currentData(), 'saved')

            page.shop_filter.showPopup()
            view = page.shop_filter.view()
            index = page.shop_filter.model().index(page.shop_filter.findData('saved'), 0)
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualRect(index).center())
            page.enter_button.click()
            self.assertEqual(open_shop.call_count, 2)

    def test_restore_all_shops_keeps_selected_history_date(self):
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")), \
             patch("ui.reception_dashboard._day_stats",
                   return_value={"by_shop": [], "by_hour": [0] * 24, "received": 0,
                                 "replied": 0, "ai_avg_seconds": None}) as day_stats:
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
            self.addCleanup(dashboard.deleteLater)
            dashboard.shop_filter.addItem("示例店铺", "sample")
            dashboard.shop_filter.setCurrentIndex(1)
            self.assertFalse(dashboard.phase_filter.isEnabled())
            self.assertEqual(dashboard.phase_filter.count(), 1)
            self.assertEqual(dashboard.phase_filter.currentText(), "全部客服")
            dict(dashboard.trend_range_buttons)["yesterday"].click()
            self.assertFalse(dashboard.reset_history_scope_button.isHidden())
            self.assertEqual(dashboard.reset_history_scope_button.text(), "重置店铺和客服")
            day_stats.reset_mock()
            dashboard.reset_history_scope_button.click()
            day_stats.assert_called_once()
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
        dashboard.learned_products.set_subtitle.assert_called_once_with("全部日期 · 知识库共 6 件")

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
                                    _reception=SimpleNamespace(registry=Mock()),
                                    _refresh_shops=Mock(), _refresh_learned_products=Mock(),
                                    _refresh_power=Mock(), _refresh_shop_filter=Mock(),
                                    _refresh_operator_filter=Mock(),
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

    def test_dashboard_keeps_calendar_and_large_rank_counts_visible_at_320_px(self):
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("fake")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
            dashboard.resize(1280, 540)
            dashboard.show()
        self.addCleanup(dashboard.deleteLater)
        self.addCleanup(dashboard.close)
        dashboard._refresh_timer.stop()
        date = QDate.currentDate().addDays(-3)
        dashboard.history_date_picker.setDate(date)
        dashboard._refresh_rank({"by_shop": [(("pinduoduo", "示例店铺" * 18), 1500000000, 1200000000)]})
        row = dashboard.rank_rows.itemAt(0).widget()
        controls = [dashboard.history_date_picker,
                    dashboard.findChild(QPushButton, "dashboardApplyHistoryDate")]
        controls.extend(label for label in row.findChildren(QLabel)
                        if label.text() in ("收 1500000000", "回 1200000000"))
        self.assertEqual(len(controls), 4)

        for width in (320, 1280, 320):
            dashboard.resize(width, 540)
            scroll = dashboard.dashboard_scroll
            timer = QElapsedTimer()
            timer.start()
            while timer.elapsed() < 3000:
                stacked_counts = controls[2].y() != controls[3].y()
                if stacked_counts == (width == 320) and scroll.horizontalScrollBar().maximum() == 0:
                    break
                QTest.qWait(20)
            viewport = scroll.viewport()
            self.assertEqual(dashboard.width(), width)
            self.assertEqual(controls[2].y() != controls[3].y(), width == 320)
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            self.assertEqual(dashboard.history_date_picker.date(), date)
            self.assertIs(dashboard.rank_rows.itemAt(0).widget(), row)
            for control in controls:
                self.assertLess(control.mapTo(viewport, control.rect().topRight()).x(), viewport.width())

    def test_rank_layout_uses_its_own_width_and_keeps_long_values_readable(self):
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("isolated")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        self.addCleanup(dashboard.deleteLater)
        self.addCleanup(dashboard.close)
        dashboard.resize(1280, 600)
        dashboard.show()
        dashboard._refresh_timer.stop()
        name = "synthetic_platform_shop_identifier_" * 3
        received, replied = 1234567890, 123456789
        dashboard._refresh_rank({"by_shop": [(("pinduoduo", name), received, replied)]})
        row = dashboard.rank_rows.itemAt(0).widget()
        labels = {label.text(): label for label in row.findChildren(QLabel)}
        identity = labels[name]
        self.assertIn(name, identity.toolTip())
        self.assertIn("拼多多", identity.toolTip())
        for width in (1280, 805, 320, 1280):
            with self.subTest(width=width):
                dashboard.resize(width, 600)
                QTest.qWait(50)
                self.assertIs(dashboard.rank_rows.itemAt(0).widget(), row)
                self.assertEqual(dashboard.dashboard_scroll.horizontalScrollBar().maximum(), 0)
                self.assertGreaterEqual(identity.width(), identity.fontMetrics().horizontalAdvance("店铺"))
                self.assertEqual(labels[f"收 {received}"].y() != labels[f"回 {replied}"].y(), width <= 805)
                for text in (f"收 {received}", f"回 {replied}"):
                    label = labels[text]
                    self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))

        large = (2**63) - 1
        dashboard.resize(320, 600)
        dashboard._refresh_rank({"by_shop": [(("pinduoduo", name), large, large)]})
        QTest.qWait(50)
        self.assertEqual(dashboard.dashboard_scroll.horizontalScrollBar().maximum(), 0)
        row = dashboard.rank_rows.itemAt(0).widget()
        for label in row.findChildren(QLabel):
            if label.text() in (f"收 {large}", f"回 {large}"):
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))

    def test_rank_row_reserves_wrapped_height_during_resize(self):
        host = QWidget()
        self.addCleanup(host.deleteLater)
        self.addCleanup(host.close)
        host.resize(480, 480)
        row = _RankRow(1, "示例店铺", 1234567890, 123456789, None, host)
        row.resize(448, 1)
        host.show()
        self.app.processEvents()
        row.resize(448, row.minimumSizeHint().height())
        wide_height = row.height()

        row.resize(258, wide_height)
        self.assertGreater(row.height(), wide_height)
        for label in row._count_labels:
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))

        row.resize(448, wide_height)
        self.assertEqual(row.minimumHeight(), wide_height)

    def test_metric_values_wrap_at_narrow_width_without_truncating_counts(self):
        with patch.object(ReceptionDashboard, "refresh"), \
             patch("core.quota_client.quota_client", side_effect=RuntimeError("isolated")):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
            self.addCleanup(dashboard.deleteLater)
            self.addCleanup(dashboard.close)
            dashboard.resize(320, 560)
            dashboard.show()
        dashboard._refresh_timer.stop()
        metrics = {
            dashboard.total_received: "1234567890",
            dashboard.power_remaining: "765432110",
            dashboard.power_used: "1234567890 / 2000000000",
            dashboard.power_plan: "旗舰版跨平台多店铺服务套餐",
        }
        for card, value in metrics.items():
            card.set_value(value)

        for width in (320, 1280, 320):
            dashboard.resize(width, 560)
            QTest.qWait(25)
            scroll = dashboard.dashboard_scroll
            self.assertEqual(scroll.horizontalScrollBar().maximum(), 0)
            for card, value in metrics.items():
                label = card.value_label
                self.assertEqual(label.text(), value)
                self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
            self.assertEqual(dashboard.power_used.x() == dashboard.power_remaining.x(), width == 320)
            if width == 320:
                label = dashboard.power_used.value_label
                self.assertGreater(label.heightForWidth(label.width()), label.fontMetrics().height())

    def test_narrow_dashboard_stacks_cards_and_charts_without_horizontal_scroll(self):
        with patch.object(ReceptionDashboard, 'refresh'), \
             patch('core.quota_client.quota_client', side_effect=RuntimeError('fake')):
            dashboard = ReceptionDashboard(SimpleNamespace(registry=Mock()))
        dashboard._refresh_timer.stop()
        dashboard.shop_filter.addItem('Long storefront name ' * 12, 'long-session')
        dashboard.shop_filter.setCurrentIndex(dashboard.shop_filter.findData('long-session'))
        dashboard.shop_filter.setCurrentIndex(0)
        dashboard._refresh_rank({"by_shop": [(("pinduoduo", "long-reference-" * 10), 0, 42)]})
        self.assertEqual(dashboard.rank_rows.count(), 1)
        dashboard.resize(520, 500)
        dashboard.show()
        self.app.processEvents()
        self.assertLessEqual(dashboard.width(), 520)
        self.assertLess(dashboard.shop_filter.geometry().top(), dashboard.phase_filter.geometry().top())
        self.assertIs(dashboard._power_grid.itemAtPosition(1, 1).widget(), dashboard.power_plan)
        viewport = dashboard.dashboard_scroll.viewport()
        rank_row = dashboard.rank_rows.itemAt(0).widget()
        self.assertLess(rank_row.mapTo(viewport, rank_row.rect().topRight()).x(), viewport.width())
        for control in (dashboard.shop_filter, dashboard.phase_filter, dashboard.history_date_picker):
            self.assertTrue(viewport.rect().contains(control.mapTo(viewport, control.rect().center())))
        for control in (dashboard.shop_filter, dashboard.phase_filter, dashboard.history_date_picker):
            right_edge = control.mapTo(viewport, control.rect().topRight()).x()
            self.assertLess(right_edge, viewport.width())
        apply_date = dashboard.findChild(QPushButton, "dashboardApplyHistoryDate")
        self.assertLess(dashboard.history_date_picker.geometry().right(), apply_date.geometry().left())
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
        def sample_week_stats(_root, start, _end):
            return {"by_day": {datetime.fromtimestamp(start).date().isoformat(): 7},
                    "by_shop": [], "received": 7}

        with patch("ui.reception_dashboard._day_stats", side_effect=sample_week_stats):
            dict(dashboard.trend_range_buttons)["week"].click()
        chart = dashboard.trend_chart
        self.assertEqual(len(chart._points), 7)
        dashboard.dashboard_scroll.ensureWidgetVisible(chart, 0, 12)
        chart.setFocus(Qt.FocusReason.TabFocusReason)
        QTest.keyClick(chart, Qt.Key.Key_End)
        self.app.processEvents()
        self.assertLess(dashboard.trend_chart.geometry().bottom(), dashboard.trend_panel.height())
        self.assertLess(dashboard.trend_panel.geometry().bottom(), dashboard.rank_panel.geometry().top())
        self.assertIs(dashboard._reply_grid.itemAtPosition(1, 0).widget(), dashboard.reply_unverified)
        self.assertIs(dashboard._reply_grid.itemAtPosition(1, 1).widget(), dashboard.reply_failed)
        self.assertIs(dashboard._reply_grid.itemAtPosition(2, 0).widget(), dashboard.reply_confirm)
        # reply_confirm 跨双列：(2,1) 仍返回该跨列项
        self.assertIs(dashboard._reply_grid.itemAtPosition(2, 1).widget(), dashboard.reply_confirm)
        self.assertIs(dashboard._reply_grid.itemAtPosition(3, 0).widget(), dashboard.total_replied)
        self.assertIs(dashboard._reply_grid.itemAtPosition(3, 1).widget(), dashboard.total_received)
        self.assertIs(dashboard._reply_grid.itemAtPosition(4, 0).widget(), dashboard.ai_avg_latency)
        self.assertIs(dashboard._reply_grid.itemAtPosition(4, 1).widget(), dashboard.ai_avg_latency)
        date_button = dashboard.trend_range_buttons[0][1]
        self.assertIs(date_button.parentWidget(), dashboard.trend_panel)
        self.assertLess(date_button.geometry().bottom(), dashboard.trend_chart.geometry().top())
        self.assertLess(dashboard.history_date_picker.mapTo(viewport, dashboard.history_date_picker.rect().bottomLeft()).y(),
                        dashboard.trend_panel.mapTo(viewport, dashboard.trend_panel.rect().topLeft()).y())
        self.assertLess(dashboard.rank_panel.mapTo(viewport, dashboard.rank_panel.rect().bottomLeft()).y(),
                        dashboard.shop_total.mapTo(viewport, dashboard.shop_total.rect().topLeft()).y())
        dashboard.shop_filter.addItem('模拟店', 'fake-session')
        dashboard.shop_filter.setCurrentIndex(dashboard.shop_filter.findData('fake-session'))
        dashboard.resize(380, 500)
        QTest.qWait(25)
        self.assertEqual(dashboard.width(), 380)
        self.assertLess(dashboard.shop_filter.geometry().top(), dashboard.phase_filter.geometry().top())
        self.assertEqual(dashboard.dashboard_scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(dashboard.shop_filter.currentData(), 'fake-session')
        dashboard.resize(800, 500)
        self.app.processEvents()
        self.assertEqual(dashboard.dashboard_scroll.horizontalScrollBar().maximum(), 0)
        dashboard.resize(1200, 500)
        self.app.processEvents()
        self.assertEqual(dashboard.rank_panel.geometry().top(), dashboard.trend_panel.geometry().top())
        self.assertEqual(dashboard.shop_filter.geometry().top(), dashboard.phase_filter.geometry().top())
        self.assertIs(dashboard._power_grid.itemAtPosition(0, 2).widget(), dashboard.power_plan)
        self.assertIs(dashboard._metric_grid.itemAtPosition(0, 3).widget(), dashboard.learned_products)
        self.assertIs(dashboard._reply_grid.itemAtPosition(0, 2).widget(), dashboard.reply_unverified)
        self.assertIs(dashboard._reply_grid.itemAtPosition(0, 3).widget(), dashboard.reply_failed)
        self.assertIs(dashboard._reply_grid.itemAtPosition(1, 0).widget(), dashboard.reply_confirm)
        self.assertIs(dashboard._reply_grid.itemAtPosition(1, 1).widget(), dashboard.total_replied)
        self.assertIs(dashboard._reply_grid.itemAtPosition(1, 2).widget(), dashboard.total_received)
        self.assertIs(dashboard._reply_grid.itemAtPosition(1, 3).widget(), dashboard.ai_avg_latency)
        self.assertIsNone(dashboard._reply_grid.itemAtPosition(0, 4))
        self.assertEqual(dashboard.dashboard_scroll.horizontalScrollBar().maximum(), 0)
        self.assertEqual(dashboard.shop_filter.currentData(), 'fake-session')
        dashboard.close()
        dashboard.deleteLater()
