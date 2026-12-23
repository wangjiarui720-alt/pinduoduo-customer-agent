import importlib.util, os, sys, unittest
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
from types import SimpleNamespace, MethodType
from unittest.mock import Mock, patch
from tests import test_native_reception as fixture
import ui.native_reception as candidate
class UIOnlyRegression(unittest.TestCase):
    @classmethod
    def setUpClass(cls): fixture.NativeReceptionTests.setUpClass()
    def setUp(self):
        self.qt=fixture.NativeReceptionTests('runTest'); self.qt.setUp(); self.addCleanup(self.qt.tearDown)
    def render(self,pending, outcome=None, runtime_extra=None, fleet_present=True, fleet_extra=None):
        ui=self.qt.ui; sid=self.qt.b['session_id']; ui.current_session_id=sid
        runtime={'enabled':True,'ready':True,'phase':'RUNNING','queued':0,'pending_replies':pending}
        runtime.update(runtime_extra or {})
        fleet={'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'}
        fleet.update(fleet_extra or {})
        if outcome: ui.auto_outcomes[sid]=outcome
        controller=SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
        fleet_object=SimpleNamespace(store_metadata=lambda _:fleet) if fleet_present else None
        with patch.object(ui,'_store_factory_requested',True), patch.object(ui,'fleet',fleet_object), patch.object(ui,'store_runtime',SimpleNamespace(metadata=lambda _:runtime)), patch.object(ui,'store_source',SimpleNamespace(metadata=lambda _:{})), patch.object(ui,'auto_controller',controller), patch.object(ui,'_auto_capability',return_value={'mode':'send','can_observe':True,'can_send':True}), patch.object(ui,'_restore_auto_controls',MethodType(candidate.NativeReceptionUI._restore_auto_controls,ui)):
            ui._restore_auto_controls(); return ui.auto_status_label.text()
    def test_partial_zero_warns_without_implying_empty_backlog(self):
        text=self.render({'phase':'PARTIAL','candidate_count':0,'diagnostics':['PENDING_LATEST_UNVERIFIED']})
        self.assertIn('部分待回复状态未核实',text); self.assertNotIn('待回复候选 0',text)
        self.assertIn('JVE 仅提供建议',text)
        fleet_text = candidate.NativeReceptionUI._fleet_store_text(
            {'phase': 'RUNNING', 'enabled': True, 'ready': True})
        self.assertIn('生成及送达需另行验证', fleet_text)
    def test_partial_positive_does_not_imply_count_is_total(self):
        text=self.render({'phase':'PARTIAL','candidate_count':3,'blocked_count':5})
        self.assertIn('部分待回复状态未核实',text); self.assertNotIn('待回复候选 3',text)
        self.assertNotIn('5 条候选未入队',text)
    def test_clean_ready_preserves_existing_candidate_and_not_delivery_success(self):
        pending={'phase':'READY','candidate_count':3,'scanned_count':3,'total_count':3,'read_count':1, 'last_blocked_count':0, 'diagnostics':[], 'skipped':{key:0 for key in candidate._PENDING_DETAIL_SKIP_KEYS}}
        text=self.render(pending)
        self.assertIn('已加载会话待回复候选 3 · 当前队列 0',text); self.assertNotIn('未核实',text)
        self.assertNotIn('回复成功',text); self.assertNotIn('未入队',text)
    def test_unverified_timeout_and_source_managed_preserved(self):
        for phase, label in [('UNVERIFIED','待回复状态暂未核实'),('READ_TIMEOUT','待回复状态暂未核实'),('SOURCE_MANAGED','平台页面待回复由消息源逐条核验')]:
            with self.subTest(phase=phase): self.assertIn(label,self.render({'phase':phase,'candidate_count':0}))
    def test_last_confirmed_send_does_not_hide_partial_warning(self):
        text=self.render({'phase':'PARTIAL','candidate_count':0},('SENT','synthetic'))
        self.assertIn('最近一次回复已获平台确认',text); self.assertIn('部分待回复状态未核实',text)
        self.assertIn('待回复覆盖范围待核验',text)

    def test_last_confirmed_send_does_not_imply_unsupported_pending_coverage(self):
        text=self.render(None,('SENT','synthetic'))
        self.assertIn('最近一次回复已获平台确认',text)
        self.assertIn('待回复覆盖范围待核验',text)

    def test_in_flight_receipt_does_not_reuse_old_confirmed_status(self):
        text=self.render(None, ('SENT','old confirmation'), fleet_extra={'dispatch_pending':True})
        self.assertIn('等待平台回执',text)
        self.assertIn('尚未确认送达',text)
        self.assertNotIn('最近一次回复已获平台确认',text)

    def test_terminal_unknown_fleet_state_overrides_stale_running_metadata(self):
        for fleet_extra in ({'phase':'SEND_UNVERIFIED'}, {'stop_unverified':True},
                            {'phase':[]}, {'reason':{}}):
            with self.subTest(fleet_extra=fleet_extra):
                text=self.render(None, ('SENT','old confirmation'), fleet_extra=fleet_extra)
                self.assertIn('待核验', text)
                self.assertNotIn('最近一次回复已获平台确认', text)

    def test_processing_states_keep_coverage_warning(self):
        for extra, expected in [({'focus_pending':True}, '正在核对客户会话'),
                                ({'in_flight':True}, '消息处理中')]:
            with self.subTest(extra=extra):
                text=self.render(None, runtime_extra=extra)
                self.assertIn(expected,text)
                self.assertIn('待回复覆盖范围待核验',text)

    def test_invalid_runtime_flags_are_not_presented_as_stopped_or_starting(self):
        for extra in ({'enabled': None}, {'enabled': 'false'},
                      {'enabled': 1}, {'ready': None}, {'ready': 1}):
            with self.subTest(extra=extra):
                text = self.render(None, runtime_extra=extra)
                self.assertIn('接待状态待核验', text)
                self.assertNotIn('自动接待未开启', text)
                self.assertNotIn('本店接待启动中', text)

    def test_explicit_disabled_and_starting_flags_remain_distinct(self):
        self.assertIn('自动接待未开启', self.render(None, runtime_extra={'enabled': False}))
        self.assertIn('本店接待启动中', self.render(None, runtime_extra={'ready': False}))

    def test_soft_pause_preserves_intent_while_listener_status_is_unverified(self):
        text = self.render(None, ('SENT', 'old confirmation'),
                           runtime_extra={'ready': False, 'source_started': False})
        self.assertIn('接待已开启 · 消息监听待核验', text)
        self.assertNotIn('正在建立消息监听', text)
        self.assertNotIn('最近一次回复已获平台确认', text)
        self.assertTrue(self.qt.ui.auto_reply_button.isChecked())

    def test_uncertain_platform_result_still_takes_priority_over_disabled_runtime(self):
        text = self.render(None, ('SENT', 'old confirmation'), runtime_extra={'enabled': False},
                           fleet_extra={'phase': 'SEND_UNVERIFIED'})
        self.assertIn('待核验', text)
        self.assertNotIn('最近一次回复已获平台确认', text)

    def test_invalid_enabled_value_does_not_check_button_without_fleet_state(self):
        for value in ('false', 1, ['enabled']):
            with self.subTest(value=value):
                text=self.render(None, runtime_extra={'enabled':value}, fleet_present=False)
                self.assertIn('接待状态待核验', text)
                self.assertFalse(self.qt.ui.auto_reply_button.isChecked())
                self.assertEqual(self.qt.ui.auto_reply_button.text(), '本店状态待核验')
                self.assertIn('不代表已关闭', self.qt.ui.auto_reply_button.toolTip())

    def test_valid_enabled_value_still_controls_button_without_fleet_state(self):
        for value in (True, False):
            with self.subTest(value=value):
                self.render(None, runtime_extra={'enabled':value}, fleet_present=False)
                self.assertEqual(self.qt.ui.auto_reply_button.isChecked(), value)
                self.assertEqual(self.qt.ui.auto_reply_button.text(), '本店自动接待')

    def test_fleet_intent_does_not_mask_unknown_store_runtime_state(self):
        text=self.render(None, runtime_extra={'enabled':None})
        button=self.qt.ui.auto_reply_button
        self.assertIn('接待状态待核验', text)
        self.assertTrue(button.isChecked())  # fleet intent remains visible
        self.assertEqual(button.text(), '本店状态待核验')
        self.assertIn('仅反映可获取的请求状态', button.toolTip())
        self.assertEqual(button.accessibleDescription(), button.toolTip())

    def test_failed_control_read_replaces_stale_button_descriptions(self):
        ui=self.qt.ui
        ui.current_session_id=self.qt.b['session_id']
        for button in (ui.auto_reply_button, ui.ai_generation_button):
            button.setToolTip('旧店铺状态')
            button.setAccessibleDescription('旧店铺状态')
        with patch.object(ui, '_auto_capability', side_effect=RuntimeError('unavailable')):
            candidate.NativeReceptionUI._restore_auto_controls_for_shop(ui)
        for button in (ui.auto_reply_button, ui.ai_generation_button):
            self.assertFalse(button.isEnabled())
            self.assertIn('状态暂不可用', button.toolTip())
            self.assertEqual(button.accessibleDescription(), button.toolTip())
        self.assertEqual(ui.auto_reply_button.text(), '本店状态待核验')
        self.assertEqual(ui.ai_generation_button.text(), 'AI 生成（待核验）')

    def test_failure_from_old_shop_does_not_overwrite_new_shop_controls(self):
        ui=self.qt.ui
        ui.current_session_id=self.qt.b['session_id']
        for button in (ui.auto_reply_button, ui.ai_generation_button):
            button.setEnabled(True)
            button.setToolTip('新店保留')
        def switch_and_fail():
            ui.current_session_id=self.qt.a['session_id']
            raise RuntimeError('old shop failed')
        with patch.object(ui, 'fleet', None), \
             patch.object(ui, '_refresh_pilot_controls'), \
             patch.object(ui, '_auto_capability', side_effect=switch_and_fail):
            candidate.NativeReceptionUI._restore_auto_controls_for_shop(ui)
        for button in (ui.auto_reply_button, ui.ai_generation_button):
            self.assertTrue(button.isEnabled())
            self.assertEqual(button.toolTip(), '新店保留')

    def test_legacy_pdd_status_callback_cannot_overwrite_new_shop(self):
        ui=self.qt.ui; pdd=self.qt.a
        ui.current_session_id=pdd['session_id']
        def switch(_sid):
            ui.current_session_id=self.qt.b['session_id']
            ui.auto_reply_button.setToolTip('新店操作')
            ui.auto_status_label.setText('新店状态')
            return {'enabled':True,'ready':True,'phase':'RUNNING'}
        fleet=SimpleNamespace(store_metadata=switch)
        with patch.object(ui, 'fleet', fleet):
            candidate.NativeReceptionUI._restore_pdd_fleet_controls(ui, pdd)
        self.assertEqual(ui.auto_reply_button.toolTip(), '新店操作')
        self.assertEqual(ui.auto_status_label.text(), '新店状态')

    def test_legacy_pdd_status_error_shows_unknown_on_actual_controls(self):
        ui=self.qt.ui; pdd=self.qt.a
        ui.current_session_id=pdd['session_id']
        fleet=SimpleNamespace(store_metadata=Mock(side_effect=RuntimeError('unavailable')))
        with patch.object(ui, 'fleet', fleet):
            candidate.NativeReceptionUI._restore_pdd_fleet_controls(ui, pdd)
        self.assertIn('状态待核验', ui.auto_status_label.text())
        self.assertEqual(ui.auto_reply_button.text(), '本店状态待核验')
        self.assertFalse(ui.auto_reply_button.isEnabled())
        self.assertEqual(ui.auto_reply_button.accessibleDescription(), ui.auto_reply_button.toolTip())

    def test_success_from_old_shop_does_not_overwrite_new_shop_controls(self):
        ui=self.qt.ui
        ui.current_session_id=self.qt.b['session_id']
        for button in (ui.auto_reply_button, ui.ai_generation_button):
            button.setEnabled(True)
            button.setToolTip('新店保留')
        def switch_and_return():
            ui.current_session_id=self.qt.a['session_id']
            return {'mode':'send','can_observe':True,'can_send':True}
        runtime=SimpleNamespace(metadata=lambda sid:{'enabled':True,'ready':True,'phase':'RUNNING'})
        controller=SimpleNamespace(is_enabled=lambda sid:True, has_unverified_dispatch=lambda sid:False)
        with patch.object(ui, 'fleet', None), patch.object(ui, 'store_runtime', runtime), \
             patch.object(ui, 'auto_controller', controller), patch.object(ui, '_refresh_pilot_controls'), \
             patch.object(ui, '_auto_capability', side_effect=switch_and_return):
            candidate.NativeReceptionUI._restore_auto_controls_for_shop(ui)
        for button in (ui.auto_reply_button, ui.ai_generation_button):
            self.assertTrue(button.isEnabled())
            self.assertEqual(button.toolTip(), '新店保留')

    def test_unverified_callback_switch_does_not_overwrite_new_shop(self):
        ui=self.qt.ui
        ui.current_session_id=self.qt.b['session_id']
        def switch(_sid):
            ui.current_session_id=self.qt.a['session_id']
            ui.auto_status_label.setText('新店状态')
            ui.auto_reply_button.setToolTip('新店操作')
            return True
        runtime=SimpleNamespace(metadata=lambda sid:{'enabled':True,'ready':True,'phase':'RUNNING'})
        controller=SimpleNamespace(has_unverified_dispatch=switch)
        fleet=SimpleNamespace(store_metadata=lambda sid:{'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'})
        with patch.object(ui, 'fleet', fleet), patch.object(ui, 'store_runtime', runtime), \
             patch.object(ui, 'auto_controller', controller), patch.object(ui, '_refresh_pilot_controls'), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}):
            candidate.NativeReceptionUI._restore_auto_controls_for_shop(ui)
        self.assertEqual(ui.auto_status_label.text(), '新店状态')
        self.assertEqual(ui.auto_reply_button.toolTip(), '新店操作')

    def test_receive_status_callback_switch_does_not_overwrite_new_shop(self):
        ui=self.qt.ui
        ui.current_session_id=self.qt.b['session_id']
        def switch(_sid, _text, **_kwargs):
            ui.current_session_id=self.qt.a['session_id']
            ui.auto_status_label.setText('新店状态')
            return '旧店状态'
        runtime=SimpleNamespace(metadata=lambda sid:{'enabled':True,'ready':True,'phase':'RUNNING'})
        controller=SimpleNamespace(has_unverified_dispatch=lambda sid:False)
        fleet=SimpleNamespace(store_metadata=lambda sid:{'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'})
        with patch.object(ui, 'fleet', fleet), patch.object(ui, 'store_runtime', runtime), \
             patch.object(ui, 'auto_controller', controller), patch.object(ui, '_refresh_pilot_controls'), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}), \
             patch.object(ui, '_receive_display_text', side_effect=switch):
            candidate.NativeReceptionUI._restore_auto_controls_for_shop(ui)
        self.assertEqual(ui.auto_status_label.text(), '新店状态')

    def test_new_unverified_send_during_refresh_is_not_shown_as_confirmed(self):
        ui=self.qt.ui; sid=self.qt.b['session_id']; ui.current_session_id=sid
        ui.auto_outcomes[sid]=('SENT', 'confirmed earlier')
        runtime=SimpleNamespace(metadata=lambda shop:{'enabled':True,'ready':True,'phase':'RUNNING'})
        controller=SimpleNamespace(has_unverified_dispatch=Mock(side_effect=[False, True]))
        fleet=SimpleNamespace(store_metadata=lambda shop:{'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'})
        with patch.object(ui, 'fleet', fleet), patch.object(ui, 'store_runtime', runtime), \
             patch.object(ui, 'auto_controller', controller), patch.object(ui, '_refresh_pilot_controls'), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}), \
             patch.object(ui, '_receive_display_text', side_effect=lambda shop, text, **kwargs:'接收状态待核验；'+text):
            candidate.NativeReceptionUI._restore_auto_controls_for_shop(ui)
        self.assertIn('结果待核验', ui.auto_status_label.text())
        self.assertNotIn('最近一次回复已获平台确认', ui.auto_status_label.text())
        self.assertIn('接收状态待核验', ui.auto_status_label.text())

    def test_late_unverified_query_switch_does_not_overwrite_new_shop(self):
        ui=self.qt.ui; sid=self.qt.b['session_id']; ui.current_session_id=sid
        def switch(_sid):
            ui.current_session_id=self.qt.a['session_id']
            ui.auto_status_label.setText('新店状态')
            return True
        runtime=SimpleNamespace(metadata=lambda shop:{'enabled':True,'ready':True,'phase':'RUNNING'})
        calls=[]
        def query(shop):
            calls.append(shop)
            return False if len(calls) == 1 else switch(shop)
        controller=SimpleNamespace(has_unverified_dispatch=Mock(side_effect=query))
        fleet=SimpleNamespace(store_metadata=lambda shop:{'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'})
        with patch.object(ui, 'fleet', fleet), patch.object(ui, 'store_runtime', runtime), \
             patch.object(ui, 'auto_controller', controller), patch.object(ui, '_refresh_pilot_controls'), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}), \
             patch.object(ui, '_receive_display_text', side_effect=lambda shop, text, **kwargs:text):
            candidate.NativeReceptionUI._restore_auto_controls_for_shop(ui)
        self.assertEqual(ui.auto_status_label.text(), '新店状态')

    def test_pilot_restriction_remains_disabled_after_late_unverified_send(self):
        ui=self.qt.ui; ui.current_session_id=self.qt.b['session_id']
        runtime=SimpleNamespace(metadata=lambda shop:{'enabled':True,'ready':True,'phase':'RUNNING'})
        controller=SimpleNamespace(has_unverified_dispatch=Mock(side_effect=[False, True]))
        fleet=SimpleNamespace(store_metadata=lambda shop:{'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'})
        with patch.dict(os.environ, {'VUTIDE_DOUYIN_PILOT_ONLY':'1'}), \
             patch.object(ui, 'fleet', fleet), patch.object(ui, 'store_runtime', runtime), \
             patch.object(ui, 'auto_controller', controller), patch.object(ui, '_refresh_pilot_controls'), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}), \
             patch.object(ui, '_receive_display_text', side_effect=lambda shop, text, **kwargs:text):
            candidate.NativeReceptionUI._restore_auto_controls_for_shop(ui)
        self.assertIn('结果待核验', ui.auto_status_label.text())
        self.assertFalse(ui.auto_reply_button.isEnabled())

    def test_invalid_unverified_send_result_never_proves_delivery(self):
        ui=self.qt.ui; sid=self.qt.b['session_id']; ui.current_session_id=sid
        ui.auto_outcomes[sid]=('SENT', 'confirmed earlier')
        runtime=SimpleNamespace(metadata=lambda shop:{'enabled':True,'ready':True,'phase':'RUNNING'})
        fleet=SimpleNamespace(store_metadata=lambda shop:{'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'})
        for value in (None, 'false', 0, 1):
            with self.subTest(value=value):
                controller=SimpleNamespace(has_unverified_dispatch=Mock(return_value=value))
                with patch.object(ui, 'fleet', fleet), patch.object(ui, 'store_runtime', runtime), \
                     patch.object(ui, 'auto_controller', controller), patch.object(ui, '_refresh_pilot_controls'), \
                     patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}), \
                     patch.object(ui, '_receive_display_text', side_effect=lambda shop, text, **kwargs:text):
                    candidate.NativeReceptionUI._restore_auto_controls_for_shop(ui)
                self.assertIn('发送状态待核验', ui.auto_status_label.text())
                self.assertNotIn('最近一次回复已获平台确认', ui.auto_status_label.text())

    def test_missing_unverified_send_query_does_not_imply_confirmed(self):
        ui=self.qt.ui; sid=self.qt.b['session_id']; ui.current_session_id=sid
        ui.auto_outcomes[sid]=('SENT', 'confirmed earlier')
        runtime=SimpleNamespace(metadata=lambda shop:{'enabled':True,'ready':True,'phase':'RUNNING'})
        fleet=SimpleNamespace(store_metadata=lambda shop:{'enabled':True,'ready':True,'desired':True,'phase':'RUNNING'})
        with patch.object(ui, 'fleet', fleet), patch.object(ui, 'store_runtime', runtime), \
             patch.object(ui, 'auto_controller', SimpleNamespace()), patch.object(ui, '_refresh_pilot_controls'), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}), \
             patch.object(ui, '_receive_display_text', side_effect=lambda shop, text, **kwargs:text):
            candidate.NativeReceptionUI._restore_auto_controls_for_shop(ui)
        self.assertIn('发送状态待核验', ui.auto_status_label.text())
        self.assertNotIn('最近一次回复已获平台确认', ui.auto_status_label.text())

if __name__=='__main__': unittest.main()
