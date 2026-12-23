"""Read-only, store-bound pending scan details use fake metadata only."""
import copy
import os
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PyQt6.QtTest import QTest
from tests import test_native_reception as fixture
from ui.native_reception import _PENDING_DETAIL_UNKNOWN, _pending_scan_detail


def snapshot():
    return {'enabled': True, 'ready': True, 'phase': 'RUNNING', 'queued': 0,
            'pending_replies': {'phase': 'PARTIAL', 'scanned_count': 6, 'total_count': 8,
                'candidate_count': 1, 'read_count': 1, 'last_blocked_count': 1,
                'skipped': {'inactive': 1, 'not_buyer': 1, 'conversation_unverified': 1,
                    'latest_unverified': 0, 'unsupported_type': 1, 'message_unverified': 0,
                    'history_unverified': 0, 'history_limit': 0, 'message_ambiguous': 0,
                    'system_tail_unverified': 0}, 'diagnostics': ['PENDING_UNSUPPORTED_TYPE']}}


def ready_snapshot():
    store = snapshot()
    pending = store['pending_replies']
    pending.update(phase='READY', diagnostics=[])
    pending['skipped'].update(conversation_unverified=0, unsupported_type=0)
    return store


class PendingFormatTests(unittest.TestCase):
    def test_format_is_bounded_and_does_not_claim_platform_backlog(self):
        text = _pending_scan_detail(snapshot())
        self.assertIn('非平台全部', text)
        self.assertIn('本批扫描 6', text)
        self.assertIn('候选 1', text)
        self.assertIn('当前页面缓存 8 个会话，其中 2 个未纳入本批', text)
        self.assertIn('会话信息未核实：1', text)
        self.assertIn('消息类型暂不支持：1', text)
        self.assertNotIn('inactive', text)
        self.assertNotIn('not_buyer', text)
        self.assertNotIn('已回复', text)

    def test_last_dispatch_status_is_allowlisted_and_separate_from_delivery(self):
        store = snapshot()
        transitions = [{'status': 'HANDOFF_UNVERIFIED'}, {'status': 'CANCELLED'}]
        store['dispatch_diagnostics'] = {'transitions': transitions}
        text = _pending_scan_detail(store)
        self.assertIn('最近调度记录：任务已取消。平台送达请另行核对。', text)
        self.assertNotIn('交接结果待核验', text)

        transitions.append({'status': 'unknown-private-value'})
        text = _pending_scan_detail(store)
        self.assertNotIn('最近调度记录', text)
        self.assertNotIn('unknown-private-value', text)

    def test_message_evidence_hints_use_fixed_labels_without_changing_candidate_count(self):
        data = snapshot()
        pending = data["pending_replies"]
        pending["skipped"]["message_unverified"] = 1
        pending["diagnostics"].extend(("PENDING_MESSAGE_UNVERIFIED", "PENDING_MESSAGE_SENDER_UNVERIFIED"))
        detail = _pending_scan_detail(data)
        self.assertIn("消息身份未核实：1", detail)
        self.assertIn("买家发送者未核实", detail)
        self.assertIn("候选 1", detail)
        self.assertNotIn("PENDING_MESSAGE_SENDER_UNVERIFIED", detail)

    def test_card_tail_can_block_submission_without_hiding_buyer_scan_detail(self):
        store = snapshot()
        pending = store['pending_replies']
        pending.update(last_submission_count=3, last_blocked_count=3,
                       last_blocked_reasons={'OBLIGATION_NEEDS_HUMAN': 1, 'OBLIGATION_RETRY_WAIT': 1,
                                             'OBLIGATION_AWAITING_BUYER_RECEIPT': 1})
        text = _pending_scan_detail(store)
        self.assertIn('买家候选 1', text)
        self.assertIn('尝试入队 3 条，受阻 3 条', text)
        self.assertIn('2 条来自卡片尾或客服尾', text)
        self.assertIn('需人工复核：1 条', text)
        self.assertIn('等待下一次重试：1 条', text)
        self.assertIn('同一买家的旧回复等待核验：1 条', text)
        pending['last_blocked_reasons']['PRIVATE-CONTEXT'] = 1
        self.assertEqual(_pending_scan_detail(store), _PENDING_DETAIL_UNKNOWN)

    def test_nonfinal_missing_malformed_and_untrusted_are_unknown(self):
        cases = []
        for phase in ('OFF', 'READING', 'UNVERIFIED', 'READ_TIMEOUT', 'SOURCE_MANAGED', []):
            value = snapshot(); value['pending_replies']['phase'] = phase; cases.append(value)
        for key, value in [('read_count', 0), ('last_blocked_count', None), ('scanned_count', True),
                           ('candidate_count', 33), ('total_count', 0), ('diagnostics', ['private-value'])]:
            item = snapshot(); item['pending_replies'][key] = value; cases.append(item)
        for item in cases:
            self.assertEqual(_pending_scan_detail(item), _PENDING_DETAIL_UNKNOWN)

    def test_inactive_and_not_buyer_are_not_reported_as_unanswered(self):
        value = snapshot(); pending = value['pending_replies']
        pending['phase'] = 'READY'; pending['diagnostics'] = []
        pending['skipped']['conversation_unverified'] = 0
        pending['skipped']['unsupported_type'] = 0
        pending['stuck'] = [{'c': 'private-prefix', 's': 'closed'}]
        text = _pending_scan_detail(value)
        self.assertIn('不代表没有待回复', text)
        self.assertIn('平台会话已关闭或由其他客服接待：1', text)
        self.assertIn('1 个末条仍为买家消息的线索', text)
        self.assertIn('平台已关闭 1，其他客服接待 0', text)
        self.assertNotIn('private-prefix', text)
        self.assertIn('末条消息非买家消息：1', text)
        self.assertNotIn('未回复 2', text)


class PendingStatusUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture.NativeReceptionTests.setUpClass()
        cls.app = fixture.NativeReceptionTests.app

    def setUp(self):
        self.fx = fixture.NativeReceptionTests('runTest')
        self.fx.setUp()
        self.addCleanup(self.fx.tearDown)
        self.ui = self.fx.ui
        self.ui.resize(1100, 700)
        self.ui.show()
        self.ui.open_session(self.fx.b['session_id'])
        self.app.processEvents()
        self.ui.reception_status_summary.show()

    def refresh(self, store, *, fleet=None, source=None):
        ui = self.ui
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
        fleet = fleet if fleet is not None else {'enabled': True, 'ready': True, 'phase': 'RUNNING'}
        source = source if source is not None else {'ready': True, 'phase': 'ACTIVE'}
        with patch.object(ui, '_store_factory_requested', True), \
             patch.object(ui, 'fleet', SimpleNamespace(store_metadata=lambda _: fleet)), \
             patch.object(ui, 'store_runtime', SimpleNamespace(metadata=lambda _: store)), \
             patch.object(ui, 'store_source', SimpleNamespace(metadata=lambda _: source)), \
             patch.object(ui, 'auto_controller', controller), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}):
            ui._restore_auto_controls()

    def test_folded_detail_and_scroll_preserve_chat_and_selection(self):
        ui = self.ui
        ui.draft_text.setPlainText('未发送草稿')
        page = ui.pages.currentWidget()
        selected = ui.current_session_id
        self.refresh(snapshot())
        self.assertIn('本批扫描 6', ui.reception_pending_detail.text())
        self.assertFalse(ui.reception_pending_scroll.isVisible())
        ui.reception_pending_toggle.click()
        self.app.processEvents()
        self.assertTrue(ui.reception_pending_scroll.isVisible())
        self.assertGreater(ui.shop_list.viewport().height(), 100)
        self.assertIs(ui.pages.currentWidget(), page)
        self.assertEqual(ui.current_session_id, selected)
        self.assertEqual(ui.draft_text.toPlainText(), '未发送草稿')
        ui.reception_status_toggle.click(); self.app.processEvents()
        self.assertFalse(ui.reception_pending_scroll.isVisible())

    def test_stale_phases_or_blocked_fleet_or_source_clear_old_detail(self):
        ui = self.ui
        ready = ready_snapshot()
        self.refresh(ready)
        self.assertIn('已加载会话待回复候选 1', ui.auto_status_label.text())
        bad = snapshot(); bad['pending_replies']['phase'] = 'READING'
        self.refresh(bad)
        self.assertIn('正在扫描已加载会话', ui.reception_pending_detail.text())
        self.assertIn('当前无本轮扫描统计', ui.reception_pending_detail.text())
        self.refresh(snapshot(), fleet={'enabled':True, 'ready':True, 'phase':'BLOCKED'})
        self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)
        self.refresh(snapshot(), source={'ready':True, 'phase':'ACTIVE', 'receive_result_unverified':True})
        self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)
        self.refresh(ready)
        self.assertIn('本批扫描 6', ui.reception_pending_detail.text())
        self.refresh(ready, source={'ready':True, 'phase':'READY'})
        self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)
        self.assertIn('消息监听待核验', ui.auto_status_label.text())
        self.assertNotIn('已加载会话待回复候选', ui.auto_status_label.text())
        self.refresh(snapshot(), source={'ready':True, 'phase':'ACTIVE', 'receive_result_unverified':'private-value'})
        self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)
        self.assertNotIn('private-value', ui.reception_pending_detail.text())

    def test_page_and_identity_change_do_not_revive_old_batch(self):
        ui = self.ui
        self.refresh(snapshot())
        ui._embedded_page_epoch += 1
        ui._sync_reception_status_summary()
        self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)
        ui.open_session(self.fx.a['session_id'])
        self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)
        ui.open_session(self.fx.b['session_id'])
        self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)

    def test_binding_change_fails_closed_and_same_text_keeps_detail_scroll(self):
        ui = self.ui
        value = snapshot()
        pending = value['pending_replies']
        pending['scanned_count'] = 10
        pending['total_count'] = 10
        pending['skipped']['history_limit'] = 1
        pending['skipped']['system_tail_unverified'] = 1
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
        fleet = SimpleNamespace(store_metadata=lambda _: {'enabled': True, 'ready': True, 'phase': 'RUNNING'})
        runtime = SimpleNamespace(metadata=lambda _: value)
        source = SimpleNamespace(metadata=lambda _: {'ready': True, 'phase': 'ACTIVE'})
        # Keep the same fake sources in place across Qt events. A pending
        # coalesced refresh is allowed to run and must see the same snapshot.
        with patch.object(ui, '_store_factory_requested', True), \
             patch.object(ui, 'fleet', fleet), \
             patch.object(ui, 'store_runtime', runtime), \
             patch.object(ui, 'store_source', source), \
             patch.object(ui, 'auto_controller', controller), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}):
            self.refresh(value)
            ui.reception_pending_toggle.click()
            fired = []
            ui._refresh_timer.timeout.connect(lambda: fired.append(True))
            ui._schedule_refresh()
            ui._refresh_timer.start(1)
            # Allow a bounded interval for queued Qt events under high DPI or
            # a busy test machine; asserting fired prevents a vacuous pass.
            for _ in range(60):
                if fired:
                    break
                QTest.qWait(50)
            self.assertTrue(fired, 'coalesced refresh must actually run while fake sources are active')
            bar = ui.reception_pending_scroll.verticalScrollBar()
            self.assertGreater(bar.maximum(), 0)
            bar.setValue(bar.maximum())
            self.refresh(value)
            self.assertEqual(bar.value(), bar.maximum())
            original = ui._reception_status_binding(ui.current_session_id)
            rebound = tuple('different-store' if i == 8 else part for i, part in enumerate(original))
            with patch.object(ui, '_reception_status_binding', return_value=rebound):
                ui._sync_reception_status_summary()
            self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)
            ui._sync_reception_status_summary()
            self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)

    def test_synchronous_metadata_switch_cannot_write_old_store_details(self):
        ui = self.ui
        sid_b = self.fx.b['session_id']
        switched = [False]
        def get_store(sid):
            if sid == sid_b and not switched[0]:
                switched[0] = True
                ui.open_session(self.fx.a['session_id'])
            return snapshot()
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False), bind_browser=Mock())
        with patch.object(ui, '_store_factory_requested', True), \
             patch.object(ui, 'fleet', SimpleNamespace(store_metadata=lambda _: {'enabled':True,'ready':True,'phase':'RUNNING'})), \
             patch.object(ui, 'store_runtime', SimpleNamespace(metadata=get_store)), \
             patch.object(ui, 'store_source', SimpleNamespace(metadata=lambda _: {'ready':True, 'phase':'ACTIVE'})), \
             patch.object(ui, 'auto_controller', controller), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}):
            ui._restore_auto_controls()
        self.assertEqual(ui.current_session_id, self.fx.a['session_id'])
        self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)

    def test_extra_source_read_switch_cannot_overwrite_new_store_controls(self):
        ui = self.ui
        sid_b = self.fx.b['session_id']
        after_badge = [False]
        changed = [False]
        ui.draft_text.setPlainText('原店草稿')
        def source(sid):
            if sid == sid_b:
                # The extra diagnostic read occurs after the existing status
                # and badge updates; earlier reads belong to the old flow.
                if after_badge[0] and not changed[0]:
                    changed[0] = True
                    ui.open_session(self.fx.a['session_id'])
                    ui.auto_status_label.setText('新店状态')
                    ui.auto_reply_button.setEnabled(False)
            return {'ready': True, 'phase': 'ACTIVE'}
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False), bind_browser=Mock())
        with patch.object(ui, '_store_factory_requested', True), \
             patch.object(ui, 'fleet', SimpleNamespace(store_metadata=lambda _: {'enabled':True,'ready':True,'phase':'RUNNING'})), \
             patch.object(ui, 'store_runtime', SimpleNamespace(metadata=lambda _: snapshot())), \
             patch.object(ui, 'store_source', SimpleNamespace(metadata=source)), \
             patch.object(ui, 'auto_controller', controller), \
             patch.object(ui, '_refresh_risk_review_badge', side_effect=lambda: after_badge.__setitem__(0, True)), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}):
            ui._restore_auto_controls()
        self.assertTrue(changed[0])
        self.assertEqual(ui.current_session_id, self.fx.a['session_id'])
        self.assertEqual(ui.auto_status_label.text(), '新店状态')
        self.assertFalse(ui.auto_reply_button.isEnabled())
        self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)
        ui.open_session(sid_b)
        self.assertEqual(ui.draft_text.toPlainText(), '原店草稿')

    def test_extra_source_read_page_epoch_change_discards_snapshot(self):
        ui = self.ui
        after_badge = [False]
        changed = [False]
        def source(_sid):
            if after_badge[0] and not changed[0]:
                changed[0] = True
                ui._embedded_page_epoch += 1
            return {'ready': True, 'phase': 'ACTIVE'}
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
        with patch.object(ui, '_store_factory_requested', True), \
             patch.object(ui, 'fleet', SimpleNamespace(store_metadata=lambda _: {'enabled':True,'ready':True,'phase':'RUNNING'})), \
             patch.object(ui, 'store_runtime', SimpleNamespace(metadata=lambda _: ready_snapshot())), \
             patch.object(ui, 'store_source', SimpleNamespace(metadata=source)), \
             patch.object(ui, 'auto_controller', controller), \
             patch.object(ui, '_refresh_risk_review_badge', side_effect=lambda: after_badge.__setitem__(0, True)), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}):
            ui._restore_auto_controls()
        self.assertTrue(changed[0])
        self.assertEqual(ui.reception_pending_detail.text(), _PENDING_DETAIL_UNKNOWN)
        self.assertNotIn('已加载会话待回复候选', ui.auto_status_label.text())

    def test_nested_refresh_replaces_older_batch_and_is_not_overwritten(self):
        ui = self.ui
        after_badge = [False]
        nested = [False]
        old = snapshot()
        newer = snapshot()
        newer['pending_replies']['skipped']['conversation_unverified'] = 2
        newer['pending_replies']['skipped']['unsupported_type'] = 0
        def source(_sid):
            if after_badge[0] and not nested[0]:
                nested[0] = True
                ui._restore_auto_controls()
            return {'ready': True, 'phase': 'ACTIVE'}
        controller = SimpleNamespace(has_unverified_dispatch=Mock(return_value=False))
        with patch.object(ui, '_store_factory_requested', True), \
             patch.object(ui, 'fleet', SimpleNamespace(store_metadata=lambda _: {'enabled':True,'ready':True,'phase':'RUNNING'})), \
             patch.object(ui, 'store_runtime', SimpleNamespace(metadata=lambda _: newer if nested[0] else old)), \
             patch.object(ui, 'store_source', SimpleNamespace(metadata=source)), \
             patch.object(ui, 'auto_controller', controller), \
             patch.object(ui, '_refresh_risk_review_badge', side_effect=lambda: after_badge.__setitem__(0, True)), \
             patch.object(ui, '_auto_capability', return_value={'mode':'send','can_observe':True,'can_send':True}):
            ui._restore_auto_controls()
        self.assertTrue(nested[0])
        self.assertIn('会话信息未核实：2', ui.reception_pending_detail.text())
        self.assertNotIn('消息类型暂不支持', ui.reception_pending_detail.text())


if __name__ == '__main__':
    unittest.main()
