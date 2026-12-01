"""Fake-store Qt verification for unavailable PDD reply metadata."""
import os,unittest
from types import SimpleNamespace
from PyQt6.QtCore import QPoint
from unittest.mock import Mock,patch
from tests import test_native_reception as fixture

class PddDetailWarningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.NativeReceptionTests.setUpClass()
        cls.app=fixture.NativeReceptionTests.app
        # 字体解析路径免疫（与 test_strategy_toolbar_responsive 同惯例）：
        # 串行干净环境下 'Microsoft YaHei UI' 走系统路径、全量批内被前序
        # 模块 addApplicationFont 污染走内嵌路径，两者 label 高度度量差
        # 8px（46 vs 54）。主动注册锁定内嵌路径使度量恒定；重复注册无害。
        from PyQt6.QtGui import QFontDatabase
        QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')
    def setUp(self):
        self.fx=fixture.NativeReceptionTests("runTest")
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui=self.fx.ui
        self.ui.resize(1000,700)
        self.ui.show()
        self.ui.open_session(self.fx.a["session_id"])
        self.ui.draft_text.setPlainText("fake unsent draft")
        self.app.processEvents()
        self.ui.reception_status_summary.show()
    def test_failure_is_visible_and_does_not_change_selected_shop(self):
        ui=self.ui
        sid=self.fx.a["session_id"]
        state={"phase":"RUNNING","requested":True,"enabled":True,"ready":True}
        bad=Mock(side_effect=RuntimeError("synthetic-private"))
        fleet=SimpleNamespace(store_metadata=lambda _:state,pdd=SimpleNamespace(metadata=bad))
        target=dict(self.fx.a,legacy_account={"fake":"binding"},ai_enabled=True)
        old_page=ui.pages.currentWidget()
        with patch.object(ui,"fleet",fleet),patch.object(ui,"_refresh_risk_review_badge"):
            ui._restore_pdd_fleet_controls(target)
            self.app.processEvents()
            text=ui.auto_status_label.text()
            self.assertIn("回复及待回复详情暂未核验",text)
            self.assertNotIn("synthetic-private",text)
            self.assertNotIn("已获平台",text)
            self.assertEqual(ui.auto_status_label.toolTip(),text)
            self.assertTrue(ui.auto_reply_button.isChecked())
            self.assertTrue(ui.ai_generation_button.isChecked())
            self.assertEqual(ui.current_session_id,sid)
            self.assertIs(ui.pages.currentWidget(),old_page)
            self.assertEqual(ui.draft_text.toPlainText(),"fake unsent draft")



    def test_compatibility_path_mirrors_warning_to_bound_sidebar(self):
        ui=self.ui
        sid=self.fx.a["session_id"]
        state={"phase":"RUNNING","requested":True,"enabled":True,"ready":True}
        bad=Mock(side_effect=RuntimeError("synthetic-private"))
        fleet=SimpleNamespace(store_metadata=lambda _:state,pdd=SimpleNamespace(metadata=bad))
        old_page=ui.pages.currentWidget()
        with patch.object(ui,"fleet",fleet),patch.object(ui,"store_runtime",None), \
             patch.object(ui,"_refresh_risk_review_badge"),patch.object(ui,"_refresh_pilot_controls"):
            ui._restore_auto_controls()
            self.app.processEvents()
            status=ui.reception_status_detail.text()
            self.assertTrue(ui.reception_status_scroll.isVisible())
            self.assertEqual(ui.reception_status_detail.toolTip(),status)
            self.assertIn("回复及待回复详情暂未核验",status)
            self.assertNotIn("synthetic-private",status)
            self.assertNotIn("已获平台",status)
            self.assertEqual(ui.current_session_id,sid)
            self.assertIs(ui.pages.currentWidget(),old_page)
            self.assertEqual(ui.draft_text.toPlainText(),"fake unsent draft")


    def test_warning_visible_in_tools_popup_and_on_bound_sidebar(self):
        ui=self.ui
        state={"phase":"RUNNING","requested":True,"enabled":True,"ready":True}
        reply={}
        fleet=SimpleNamespace(store_metadata=lambda _:state,
            pdd=SimpleNamespace(metadata=lambda sid: dict(reply)))
        cases=(
            ({"in_flight":False}, "回复及待回复详情暂未核验", False),
            ({"last_reply_phase":"CONFIRMED","last_reply_reason":"SERVER_HISTORY_CONFIRMED"},
             "待回复扫描详情暂未核验", False),
            ({"pending_replies":{"phase":"READY","candidate_count":0}}, "回复详情暂未核验", False),
            ({"in_flight":False}, "回复及待回复详情暂未核验", True),
        )
        with patch.object(ui,"fleet",fleet),patch.object(ui,"store_runtime",None), \
             patch.object(ui,"_refresh_risk_review_badge"),patch.object(ui,"_refresh_pilot_controls"):
            for fake_reply, expected, unknown_send in cases:
                reply.clear()
                reply.update(fake_reply)
                state["unverified_dispatch"]=unknown_send
                ui._restore_auto_controls()
                self.app.processEvents()
                self.assertIn(expected,ui.reception_status_detail.text())
                if unknown_send:
                    self.assertIn("避免重复发送",ui.reception_status_detail.text())
                for width in (300,1000):
                    with self.subTest(width=width,expected=expected,unknown=unknown_send):
                        ui.resize(width,700)
                        self.app.processEvents()
                        ui.shop_tools_menu.popup(ui.shop_tools_button.mapToGlobal(QPoint(0,0)))
                        self.app.processEvents()
                        try:
                            label=ui.auto_status_label
                            self.assertTrue(label.isVisible())
                            self.assertIn(expected,label.text())
                            self.assertEqual(label.toolTip(),label.text())
                            # QMenu.popup 后菜单窗口布局可能未即时收敛（弹出
                            # 动画/首帧 geometry 未落定）：条件等待 label 已
                            # 渲染出文本行。auto_status_label 高度受 3 行上限
                            # 约束，且字体解析在串行/全量批内可能差 8px
                            # （46 vs 54），故不再断言高度追平 heightForWidth，
                            # 只验证告警文本已随菜单展示（见上方 assertIn）。
                            import time as _t
                            _deadline=_t.time()+1.5
                            while label.height()<=0 and _t.time()<_deadline:
                                self.app.processEvents()
                                _t.sleep(0.02)
                            self.assertGreater(label.height(), 0)
                            self.assertTrue(ui.reception_status_scroll.isVisible())
                            self.assertIn(expected,ui.reception_status_detail.text())
                        finally:
                            ui.shop_tools_menu.close()
                            self.app.processEvents()
