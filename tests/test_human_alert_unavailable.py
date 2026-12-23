"""Human alerts retain source uncertainty and exact store ownership."""
import io, tempfile, unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QLabel
from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_reply_obligation import obligation_store_key
from tests.test_native_reception import FakeBrowser
from ui.native_reception import NativeReceptionUI

class HumanAlertUnavailableTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls): cls.app=QApplication.instance() or QApplication([])
    def setUp(self):
        # These tests must also be safe under `python -m unittest`, without
        # the optional isolated runner. Do not consult live account/avatars,
        # open the real database, register shops, or write switch traces.
        self.isolation=ExitStack(); self.addCleanup(self.isolation.close)
        self.binding_report=self.isolation.enter_context(patch('core.embedded_sessions._report_shop_binding'))
        self.isolation.enter_context(patch.object(NativeReceptionUI,'_load_avatar_store',return_value={}))
        self.isolation.enter_context(patch.object(NativeReceptionUI,'_load_shop_logos',return_value={}))
        self.isolation.enter_context(patch('ui.native_reception.open',create=True,side_effect=lambda *a,**k:io.StringIO()))
        self.isolation.enter_context(patch('sqlite3.connect',side_effect=AssertionError('unexpected database access')))
        self.risk_items = []
        self.isolation.enter_context(patch(
            'core.reception_risk_review.RiskReviewStore.list_items', return_value=self.risk_items))
        self.isolation.enter_context(patch('socket.socket.connect',side_effect=AssertionError('unexpected network access')))
        self.isolation.enter_context(patch('socket.create_connection',side_effect=AssertionError('unexpected network access')))
        self.isolation.enter_context(patch('socket.getaddrinfo',side_effect=AssertionError('unexpected network access')))
        self.folder=tempfile.TemporaryDirectory()
        self.registry=EmbeddedSessionRegistry(Path(self.folder.name)/'sessions.json')
        self.a=self.registry.create('douyin','<b>假店A</b>')['session_id']
        self.b=self.registry.create('pinduoduo','假店B')['session_id']
        self.ui=NativeReceptionUI(registry=self.registry,browser_factory=FakeBrowser,
                                  enable_auto_reply=False,enable_identity_probe=False,import_legacy=False)
        self.ui._human_alert_refresh_interval=0; self.ui._human_alert_refresh_due=0
        self.failed=set()
        self.rows={self.a:[{'h':'<b>买家A</b>','c':'buyer-a','r':'b','t':'text','first_seen':5}],
                   self.b:[{'h':'买家B','c':'buyer-b','r':'b','t':'text','first_seen':5}]}
        def metadata(sid):
            if sid in self.failed: raise RuntimeError('fake metadata read failure')
            return {'enabled':True,'phase':'RUNNING','ready':True,'pending_replies':{'phase':'READY','watchdog':self.rows[sid],'watchdog_clock':100}}
        self.metadata=metadata
        self.ui.store_runtime=SimpleNamespace(metadata=metadata)
        self.flags=patch.object(self.ui, '_session_flags', return_value={'all':True,'duty':False,'verified':False,
                     'pending':True,'observing':False,'login_required':False,'_status_read_failed':False})
        self.flags.start(); self.ui.show(); self.ui.refresh_sessions(); self.app.processEvents()
        self.ui._human_popup._toggle_rows()  # 默认收起，测试里展开
    def tearDown(self):
        self.flags.stop(); self.ui.store_runtime=None
        self.ui.close(); self.ui.deleteLater(); self.app.processEvents(); self.folder.cleanup()
    def item_for(self, sid, stale=False):
        popup=self.ui._human_popup
        index=next(i for i,row in enumerate(popup._rows) if row['sid']==sid and row.get('_stale',False)==stale)
        return popup._scroll.item(index)
    def click_item(self, item):
        view=self.ui._human_popup._scroll; view.scrollToItem(item); self.app.processEvents()
        QTest.mouseClick(view.viewport(),Qt.MouseButton.LeftButton,pos=view.visualItemRect(item).center())

    def test_question_save_rejection_keeps_edit_and_reports_recovery(self):
        popup = self.ui._human_popup
        case = {'case_key': 'case-1'}
        save = Mock(side_effect=[False, True])
        popup.edit_staff_question(case, save)
        field = popup._staff_question
        field.setText('想咨询面料')
        field.setModified(True)
        popup._save_staff_question()
        self.assertTrue(field.isModified())
        self.assertIn('暂未保存', field.accessibleDescription())
        self.assertEqual(popup.staff_question('case-1'), '想咨询面料')
        popup._save_staff_question()
        self.assertFalse(field.isModified())
        self.assertEqual(field.accessibleDescription(), '')
        save.assert_called_with(case, '想咨询面料')

    def test_unsaved_question_survives_switch_without_crossing_cases(self):
        popup = self.ui._human_popup
        first = {'case_key': 'case-1', 'learned_question': '已保存的问题'}
        second = {'case_key': 'case-2', 'learned_question': '另一条问题'}
        save = Mock(return_value=False)
        popup.edit_staff_question(first, save)
        field = popup._staff_question
        field.setText('尚未保存的问题')
        field.setModified(True)
        popup.edit_staff_question(second, save)
        self.assertEqual(field.text(), '另一条问题')
        self.assertEqual(popup.staff_question('case-1'), '')
        popup.edit_staff_question(first, save)
        self.assertEqual(field.text(), '尚未保存的问题')
        self.assertTrue(field.isModified())
        save.return_value = True
        popup._save_staff_question()
        self.assertNotIn('case-1', popup._staff_question_drafts)

    def test_unresolved_fallback_remains_clickable_after_platform_scan_clears(self):
        sid = self.b
        self.registry.bind_verified_identity(sid, {"success":True, "platform":"pinduoduo", "shop_id":"10", "user_id":"20"})
        self.ui.account_states[sid] = "verified"
        self.rows[self.a] = self.rows[sid] = []
        case = dict(case_key="case-1", platform="pinduoduo", shop_id="10", operator_id="20", buyer_id="30",
                    conversation_id="30", source_id="40", reason="buyer_video", delivery="SENT", created=1)
        store = Mock()
        store.pending.return_value = [case]
        store.get.return_value = case
        with patch.object(NativeReceptionUI, "_fallback_followups", return_value=store):
            self.ui._refresh_human_intervention()
            popup = self.ui._human_popup
            self.assertIn("待人工跟进 1 条", popup._badge.text())
            index, row = next((i, r) for i, r in enumerate(popup._rows) if r.get("_case_key") == "case-1")
            self.assertIn("兜底已送达",popup._model.index(index,0).data())
            self.assertTrue(self.ui._human_intervention_row_current(row))
            jump = Mock()
            popup._on_jump = jump
            popup._activate_item(popup._model.index(index,0))
            self.assertEqual(jump.call_args.args, (sid,))
            self.assertEqual(jump.call_args.kwargs["conversation_id"], "30")
            self.assertEqual(jump.call_args.kwargs["case_key"], "case-1")
            self.assertTrue(jump.call_args.kwargs["guard"]())
            self.assertTrue(any(r.get("_case_key") == "case-1" for r in popup._rows))
            popup._toggle_rows()
            self.assertTrue(self.ui.show_human_followups())
            self.assertIs(self.ui._human_popup, popup)
            self.assertTrue(popup._expanded)
            popup._activate_item(popup._model.index(index, 0))
            self.assertEqual(jump.call_count, 2)
            store.get.return_value = dict(case, operator_id="different")
            self.assertFalse(self.ui._human_intervention_row_current(row))
            store.get.return_value = None
            store.pending.return_value = []
            self.ui._refresh_human_intervention()
            self.assertFalse(self.ui._human_intervention_row_current(row))
            self.assertFalse(any(r.get("_case_key") for r in popup._rows))

    def test_platform_answers_use_original_account_and_open_the_read_only_route(self):
        for platform, sid in (("douyin", self.a), ("pinduoduo", self.b)):
            self.registry.bind_verified_identity(sid, {"success": True, "platform": platform,
                                                        "shop_id": "10", "user_id": "20"})
            self.ui.account_states[sid] = "verified"
            self.rows[sid] = []
        douyin = dict(case_key="d" * 64, platform="douyin", shop_id="10", operator_id="20",
                      buyer_id="30", conversation_id="40", source_id="50",
                      delivery="ANSWER_PRESENT", reason="answer_unclear", created=1)
        pdd = dict(douyin, case_key="b" * 64, platform="pinduoduo")
        archived = dict(pdd, case_key="a" * 64, operator_id="archived-operator")
        cases = {row["case_key"]: row for row in (douyin, pdd, archived)}
        store = SimpleNamespace(pending=lambda _: list(cases.values()), get=cases.get)

        with (
            patch.object(NativeReceptionUI, "_fallback_followups", return_value=store),
            patch.object(self.ui, "_notify_new_handoff_cases") as notify,
            patch("ui.reception_ledger_navigation.open_ledger_conversation") as open_thread,
        ):
            self.ui._refresh_human_intervention()
            popup = self.ui._human_popup
            self.assertTrue(popup.isHidden())
            notify.assert_called_once_with([])
            popup._on_jump = Mock()
            self.assertTrue(self.ui.show_human_followups())
            self.assertTrue(popup.isVisible())
            self.assertEqual(popup._model.rowCount(), 0)
            popup._list_tabs.setCurrentIndex(1)
            self.assertIn("3", popup._list_tabs.tabText(1))
            cross_platform = popup._model.index(0, 0)
            popup._filter_buttons["pinduoduo"].click()
            popup._activate_item(cross_platform)
            open_thread.assert_not_called()
            self.assertEqual(popup._model.rowCount(), 2)
            self.assertIn("可尝试定位原会话 1 条，待核验 1 条。打开前会再次核验会话。", popup._scope_note.text())
            self.assertTrue(popup._clear.isHidden())
            orphan = popup._model.index(1, 0)
            self.assertIn("原客服账号未匹配", orphan.data())
            self.assertFalse(bool(orphan.flags() & Qt.ItemFlag.ItemIsEnabled))
            popup._activate_item(orphan)
            open_thread.assert_not_called()

            popup._scroll.setCurrentIndex(popup._model.index(0, 0))
            QTest.keyClick(popup._scroll, Qt.Key.Key_Return)
            open_thread.assert_called_once()
            host, link, current = open_thread.call_args.args
            self.assertIs(host, self.ui)
            self.assertEqual((link.target.platform, link.target.message_key, link.operator_id),
                             ("pinduoduo", pdd["case_key"], "20"))
            self.assertEqual((link.target.customer_uid, link.conversation_id, link.source_id),
                             ("30", "40", "50"))
            self.assertTrue(current())
            with patch.object(self.ui, "_disposed", True):
                self.assertFalse(current())
            cases[pdd["case_key"]] = dict(pdd, buyer_id="other-buyer")
            self.assertFalse(current())
            popup._on_jump.assert_not_called()

    def test_failed_answered_case_read_keeps_visible_records_disabled(self):
        self.registry.bind_verified_identity(self.b, {"success": True, "platform": "pinduoduo",
                                                       "shop_id": "10", "user_id": "20"})
        self.ui.account_states[self.b] = "verified"
        case = dict(case_key="b" * 64, platform="pinduoduo", shop_id="10", operator_id="20",
                    buyer_id="30", conversation_id="40", source_id="50",
                    delivery="ANSWER_PRESENT", reason="answer_unclear", created=1)
        store = Mock()
        store.pending.return_value = [case]
        store.get.return_value = case
        with (
            patch.object(NativeReceptionUI, "_fallback_followups", return_value=store),
            patch("ui.reception_ledger_navigation.open_ledger_conversation") as open_thread,
        ):
            self.assertTrue(self.ui.show_human_followups())
            popup = self.ui._human_popup
            popup._list_tabs.setCurrentIndex(1)
            popup._activate_item(popup._model.index(0, 0))
            callback = open_thread.call_args.args[2]
            self.assertTrue(callback())
            store.pending.side_effect = OSError("fixture read error")
            self.ui._refresh_human_intervention()
            self.assertFalse(callback())
            unavailable = popup._model.index(0, 0)
            self.assertIn("记录待核验", unavailable.data())
            self.assertFalse(bool(unavailable.flags() & Qt.ItemFlag.ItemIsEnabled))
            self.assertIn("暂时无法核验", popup._scope_note.text())
            popup._activate_item(unavailable)
            open_thread.assert_called_once()
            store.pending.side_effect = None
            self.ui._refresh_human_intervention()
            self.assertTrue(bool(popup._model.index(0, 0).flags() & Qt.ItemFlag.ItemIsEnabled))

    def test_confirmed_followup_rechecks_session_and_case_before_opening(self):
        from hashlib import sha256

        from ui.reply_quality_history import ConfirmedFollowup

        self.ui.open_session(self.a)
        self.ui.draft_text.setPlainText("当前草稿")
        page = self.ui.pages.currentWidget()
        sid = self.b
        self.registry.bind_verified_identity(sid, {
            "success": True, "platform": "pinduoduo", "shop_id": "10", "user_id": "20",
        })
        self.ui.account_states[sid] = "verified"
        case = dict(case_key="a" * 64, platform="pinduoduo", shop_id="10", operator_id="20",
                    buyer_id="30", conversation_id="conversation", source_id="40",
                    reason="generation_unavailable", delivery="SENT", fallback="好的，收到～",
                    fallback_id="", handled=None, created=1)
        link = ConfirmedFollowup(
            case["case_key"], "pinduoduo", "10", "20", "30", "conversation", "40",
            "official-outgoing", sha256(case["fallback"].encode("utf-8")).hexdigest(),
            case["reason"], False,
        )
        store = Mock()
        store.pending.return_value = []
        with (patch.object(NativeReceptionUI, "_fallback_followups", return_value=store),
              patch("ui.reception_human_followup.HumanFollowup") as watch):
            store.get.return_value = dict(case, buyer_id="wrong-buyer")
            self.ui.open_confirmed_followup(link)
            self.assertEqual(self.ui.current_session_id, self.a)
            self.assertIs(self.ui.pages.currentWidget(), page)
            self.assertEqual(self.ui.draft_text.toPlainText(), "当前草稿")
            watch.assert_not_called()
            store.get.return_value = dict(case, handled=120)
            self.ui.open_confirmed_followup(link)
            watch.assert_not_called()

            store.get.return_value = case
            self.ui.account_states[sid] = "unknown"
            self.ui.open_confirmed_followup(link)
            watch.assert_not_called()
            self.assertIn("尚未核验", self.ui.status.text())
            self.ui.account_states[sid] = "verified"

            self.ui.open_confirmed_followup(link)
            watch.assert_called_once_with(
                self.ui, sid, dict(case, fallback_id="official-outgoing"), store,
            )
            watch.return_value.start.assert_called_once_with()
            self.assertEqual(self.ui.current_session_id, sid)
            self.assertEqual(case["fallback_id"], "")

    def test_persistent_reviews_stay_visible_without_current_scan_and_recheck_navigation(self):
        for sid, platform in ((self.a, 'douyin'), (self.b, 'pinduoduo')):
            self.registry.bind_verified_identity(sid, {'success': True, 'platform': platform,
                'shop_id': 'shop-' + platform, 'user_id': 'operator-' + platform})
            self.ui.account_states[sid] = 'verified'
            self.rows[sid] = []
        self.ui.open_session(self.b)
        self.ui.account_states[self.b] = 'verified'
        self.ui.source_text.setPlainText('当前店草稿')
        page = self.ui.pages.currentWidget()
        keys = {platform: obligation_store_key(platform, 'shop-' + platform)
                for platform in ('douyin', 'pinduoduo')}
        reasons = {keys['douyin']: {'delivery_unverified': 1, 'duplicate_message': 1, 'manual_review': 1},
                   keys['pinduoduo']: {'focus_timeout': 1, 'silent_recommendation_review': 1}}
        reader = Mock(side_effect=lambda selected: {key: reasons[key] for key in selected if key in reasons})
        self.ui.store_runtime.scheduler = SimpleNamespace(pending_review_reasons=reader,
            pending_review_counts=lambda selected: {key: sum(reasons[key].values()) for key in selected})
        def source_managed(sid):
            status = self.metadata(sid)
            if sid == self.b:
                status['pending_replies'] = {'phase': 'SOURCE_MANAGED'}
            return status
        self.ui.store_runtime.metadata = source_managed
        self.ui._refresh_human_intervention()

        popup = self.ui._human_popup
        self.assertTrue(popup.isVisible())
        self.assertEqual(popup._review_badge.text(), '人工复核 5')
        self.assertEqual(popup._rows, [])
        self.assertEqual([row['sid'] for row in popup._unknown_stores], [self.b])
        self.assertEqual({row['sid']: row['_review_count'] for row in popup._review_stores},
                         {self.a: 3, self.b: 2})
        self.app.processEvents()
        self.assertFalse(popup._subtitle.isVisible())  # 「待人工跟进/人工复核」文字已去掉
        popup._toggle_rows()
        self.assertFalse(popup._review_badge.isVisible())
        self.assertFalse(popup._scroll.isVisible())
        popup._toggle_rows()
        popup._on_jump = Mock()
        index = next(i for i, row in enumerate(popup._review_stores) if row['sid'] == self.a)
        item = popup._model.index(index, 0)
        self.assertIn('发送待核验 1 · 去重拦截待核对 1 · 人工确认 1', item.data(Qt.ItemDataRole.DisplayRole))
        self.assertIn('核对平台会话和发送记录', item.data(Qt.ItemDataRole.ToolTipRole))
        pdd_index = next(i for i, row in enumerate(popup._review_stores) if row['sid'] == self.b)
        pdd_item = popup._model.index(pdd_index, 0)
        self.assertIn('发送前会话定位超时 1', pdd_item.data(Qt.ItemDataRole.DisplayRole))
        self.assertIn('在平台「待回复」列表中查找', pdd_item.data(Qt.ItemDataRole.ToolTipRole))
        self.assertIn('平台限制回复 1', pdd_item.data(Qt.ItemDataRole.DisplayRole))
        popup._activate_item(item)
        popup._on_jump.assert_called_once()
        call = popup._on_jump.call_args
        self.assertEqual(call.args, (self.a,))
        self.assertIsNone(call.kwargs['conversation_id'])
        guard = call.kwargs['guard']
        self.assertTrue(guard())
        reasons[keys['douyin']] = {}
        self.assertFalse(guard())
        self.assertEqual(self.ui.current_session_id, self.b)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.source_text.toPlainText(), '当前店草稿')

    def test_review_read_failure_and_rebound_store_do_not_reuse_previous_counts(self):
        self.registry.bind_verified_identity(self.b, {'success': True, 'platform': 'pinduoduo',
            'shop_id': 'shop-pinduoduo', 'user_id': 'operator-pinduoduo'})
        self.rows[self.b] = []
        self.ui.account_states[self.b] = 'verified'
        key = obligation_store_key('pinduoduo', 'shop-pinduoduo')
        reader = Mock(return_value={key: {'focus_timeout': 2}})
        self.ui.store_runtime.scheduler = SimpleNamespace(pending_review_reasons=reader)
        self.ui._refresh_human_intervention()
        popup = self.ui._human_popup
        self.assertEqual(popup._review_badge.text(), '人工复核 2')
        self.ui.account_states[self.b] = 'mismatch'
        self.ui._refresh_human_intervention()
        self.assertTrue(popup._review_stores[0]['_stale'])
        self.assertFalse(bool(popup._model.index(len(popup._rows), 0).flags() & Qt.ItemFlag.ItemIsEnabled))
        self.ui.account_states[self.b] = 'verified'

        reader.return_value = {key: {'unexpected legacy payload': 2}}
        self.ui._refresh_human_intervention()
        self.assertEqual(popup._review_stores, [])
        self.assertEqual(popup._review_badge.text(), '人工复核待核验')

        reader.side_effect = RuntimeError('fake ledger unavailable')
        self.ui._refresh_human_intervention()
        self.assertEqual(popup._review_stores, [])
        self.assertEqual(popup._review_badge.text(), '人工复核待核验')

        def rebound(_):
            self.ui._identity_epochs[self.b] = self.ui._identity_epochs.get(self.b, 0) + 1
            return {key: {'focus_timeout': 2}}
        reader.side_effect = rebound
        self.ui._refresh_human_intervention()
        self.assertEqual(popup._review_stores, [])
        self.assertEqual(popup._review_badge.text(), '人工复核待核验')
    def test_unavailable_status_names_only_affected_store_without_fabricating_buyer(self):
        self.ui._human_intervention_cache={}
        self.failed.add(self.a)
        self.ui.search.setText('假店B'); self.ui.refresh_sessions(); self.app.processEvents()
        popup=self.ui._human_popup
        visible=[popup._scroll.item(i) for i in range(popup._scroll.count())]
        statuses=[idx for idx in visible if '假店A' in (idx.data() or '') and '读取异常' in (idx.data() or '')]
        self.assertEqual(len(statuses),1, 'missing the affected store in the human-facing list')
        idx=statuses[0]
        status=popup._unknown_stores[0]
        self.assertEqual(status['sid'], self.a)
        self.assertNotIn('conversation_id', status)
        self.assertIn('店铺记录', idx.data())
        self.assertFalse(bool(idx.flags() & Qt.ItemFlag.ItemIsEnabled))
        popup._on_jump=Mock(); self.click_item(idx); popup._on_jump.assert_not_called()
        self.assertTrue(any(r['sid']==self.b and not r['_stale'] for r in popup._rows))

    def test_store_unknown_disappears_only_after_current_status_recovers(self):
        self.failed.add(self.a); self.ui.refresh_sessions()
        self.assertEqual([r['sid'] for r in self.ui._human_popup._unknown_stores], [self.a])
        self.failed.clear(); self.ui.refresh_sessions()
        self.assertEqual(self.ui._human_popup._unknown_stores, [])
        self.assertTrue(any(r['sid']==self.a and not r['_stale'] for r in self.ui._human_popup._rows))

    def test_status_does_not_transfer_during_identity_change_and_global_failure(self):
        self.failed.add(self.a); original=self.registry.list_sessions; calls=[]
        def rebound(*args,**kwargs):
            items=original(*args,**kwargs); calls.append(1)
            if len(calls)==2:
                self.ui._identity_epochs[self.a] = self.ui._identity_epochs.get(self.a,0)+1
            return items
        with patch.object(self.registry, 'list_sessions', side_effect=rebound):
            self.ui._refresh_human_intervention()
        popup=self.ui._human_popup
        self.assertFalse(any(r['sid']==self.a for r in popup._unknown_stores))
        self.assertIn('待核验',popup._badge.text())
        with patch.object(self.registry,'list_sessions',side_effect=RuntimeError('fake list error')):
            self.ui._refresh_human_intervention()
        self.assertEqual(popup._unknown_stores, [])
        self.assertIn('待核验',popup._badge.text())

    def test_unidentified_partial_shows_store_but_not_fake_buyer_and_keeps_unknown(self):
        self.rows[self.a].append({'c':'', 'r':'walk', 't':'missing', 'h':''})
        self.ui.refresh_sessions()
        popup=self.ui._human_popup
        self.assertIn('会话身份待核验', popup._unknown_stores[0]['headline'])
        self.assertNotIn('conversation_id', popup._unknown_stores[0])
        self.rows[self.a].pop(); self.ui.refresh_sessions()
        self.assertTrue(any(r['sid']==self.a for r in popup._unknown_stores))
        self.ui._identity_epochs[self.a] = self.ui._identity_epochs.get(self.a,0)+1
        self.ui.refresh_sessions()
        self.assertFalse(any(r['sid']==self.a for r in popup._unknown_stores))

    def test_partial_scan_and_unknown_conversation_keep_both_reasons(self):
        self.rows[self.a].append({'c':'', 'r':'walk', 't':'missing', 'h':''})
        def metadata(sid):
            data = self.metadata(sid)
            if sid == self.a:
                data['pending_replies']['phase'] = 'PARTIAL'
            return data
        self.ui.store_runtime.metadata = metadata
        self.ui.refresh_sessions()
        status = next(row for row in self.ui._human_popup._unknown_stores if row['sid'] == self.a)
        self.assertIn('扫描不完整', status['headline'])
        self.assertIn('会话身份待核验', status['headline'])
        self.assertNotIn('conversation_id', status)
        self.assertTrue(any(row['sid'] == self.a and not row.get('_stale')
                            for row in self.ui._human_popup._rows))

    def test_risk_review_coexists_with_live_scan_and_survives_filter_changes(self):
        self.risk_items.append({
            'key': 'review-buyer', 'platform': 'douyin', 'customer_uid': 'risk-buyer',
            'reply_text': '待复核的测试回复', 'sent_at': 100, 'send_status': 'SENT_UNVERIFIED',
        })
        self.ui._refresh_human_intervention()
        popup = self.ui._human_popup
        self.assertTrue(popup._rows)
        self.assertEqual(len(popup._risk_conversations), 1)
        for platform, expected in (('pinduoduo', False), ('douyin', True), (None, True)):
            popup._set_filter(platform)
            visible = [popup._model.index(i, 0).data() for i in range(popup._model.rowCount())]
            self.assertEqual(any('待复核的测试回复' in str(row) for row in visible), expected)
            if expected:
                self.assertTrue(any('抖音 · 未命名店铺 · r***r' in str(row) for row in visible))
                self.assertTrue(any('发送结果待核验 · 待复核的测试回复' in str(row) for row in visible))
        popup._on_jump = Mock()
        popup._activate_item(popup._model.index(0, 0))
        popup._on_jump.assert_called_once()
        self.assertEqual(sum(bool(row.get('_risk_review')) for row in popup._model.rows), 1)
        popup._clear_rows()
        self.assertFalse(popup._rows)
        self.assertEqual(len(popup._risk_conversations), 1)
        popup._on_review = Mock()
        popup._activate_item(popup._model.index(0, 0))
        popup._on_review.assert_called_once_with(review_key='review-buyer')

    def test_empty_conversation_identity_keeps_other_current_reminders_and_signals_unknown(self):
        # The scanner contract allows c='' and then omits first_seen.
        self.rows[self.a].append({'c':'', 'r':'walk', 't':'missing', 'h':''})
        self.ui.refresh_sessions(); self.app.processEvents()
        popup=self.ui._human_popup
        current=[row for row in popup._rows if row['sid']==self.a and not row.get('_stale')]
        self.assertEqual(len(current),1)
        self.assertEqual(current[0]['conversation_id'],'buyer-a')
        self.assertIn('待核验',popup._badge.text())
        self.assertTrue(self.ui._human_intervention_row_current(current[0]))
        # The next batch not mentioning the unknown conversation does not
        # prove that conversation was resolved.
        self.rows[self.a].pop()
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertIn('待核验',popup._badge.text())

    def test_unidentified_history_does_not_transfer_to_rebound_store_identity(self):
        self.rows[self.a].append({'c':'', 'r':'walk', 't':'missing', 'h':''})
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertIn('待核验',self.ui._human_popup._badge.text())
        self.rows[self.a].pop()
        self.ui._identity_epochs[self.a] = self.ui._identity_epochs.get(self.a,0)+1
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertNotIn('状态待核验',self.ui._human_popup._badge.text())
        self.assertNotIn(self.a, self.ui._human_intervention_unidentified)
        self.assertFalse(any(row['sid']==self.a for row in self.ui._human_popup._unknown_stores))

    def test_only_empty_conversation_identity_is_unknown_and_never_navigates(self):
        self.ui._human_intervention_cache={}
        self.rows[self.a]=[{'c':'', 'r':'walk', 't':'missing', 'h':''}]
        self.ui.refresh_sessions(); self.app.processEvents()
        popup=self.ui._human_popup
        self.assertFalse(any(row['sid']==self.a for row in popup._rows))
        self.assertIn('待核验',popup._badge.text())
        session=self.registry.get(self.a)
        fabricated={'sid':self.a, '_binding':self.ui._shop_card_binding(session),
                    '_identity_epoch':self.ui._identity_epochs.get(self.a,0),
                    'conversation_id':'', 'headline':'未读会话', '_stale':False}
        self.assertFalse(self.ui._human_intervention_row_current(fabricated))

    def test_empty_identity_with_bad_shape_does_not_enable_other_rows(self):
        self.rows[self.a].append({'c':'', 'r':'walk', 't':'missing', 'h':'', 'extra':True})
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertFalse(any(row['sid']==self.a and not row.get('_stale') for row in self.ui._human_popup._rows))
        self.assertIn('待核验',self.ui._human_popup._badge.text())

    def test_partial_failure_retains_stale_disables_jump_and_shows_fresh_other(self):
        popup=self.ui._human_popup
        self.assertEqual(len(popup._rows),2)
        popup._on_jump=Mock()
        self.failed.add(self.a); self.rows[self.b][0]['h']='B 新提醒'
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertTrue(popup.isVisible()); self.assertGreaterEqual(len(popup._rows),2)
        self.assertIn('待核验',popup._badge.text())
        stale=next(r for r in popup._rows if r['sid']==self.a)
        self.assertTrue(stale['_stale'])
        self.assertEqual(next(r for r in popup._rows if r['sid']==self.b)['headline'],'B 新提醒')
        item=self.item_for(self.a,stale=True)
        self.assertFalse(bool(item.flags() & Qt.ItemFlag.ItemIsEnabled))
        self.click_item(item); popup._on_jump.assert_not_called()
    def test_binding_report_is_patched_in_test_fixture(self):
        from core import embedded_sessions
        self.assertIs(embedded_sessions._report_shop_binding,self.binding_report)
    def test_first_complete_failure_is_not_silently_hidden(self):
        self.ui._human_intervention_cache={}; self.failed.update((self.a,self.b))
        self.ui.refresh_sessions(); self.app.processEvents()
        popup=self.ui._human_popup
        self.assertTrue(popup.isVisible()); self.assertEqual(popup._rows,[])
        self.assertIn('待核验',popup._badge.text())
    def test_sidebar_search_and_platform_filters_do_not_drop_other_store(self):
        self.ui.search.setText('假店B'); self.ui.refresh_sessions(); self.app.processEvents()
        self.assertEqual({r['sid'] for r in self.ui._human_popup._rows},{self.a,self.b})
        index=self.ui.platform_filter.findData('douyin'); self.ui.platform_filter.setCurrentIndex(index)
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertEqual({r['sid'] for r in self.ui._human_popup._rows},{self.a,self.b})
    def test_unchanged_store_signature_still_updates_alert_contents(self):
        self.rows[self.a][0]['h']='同数新的提醒'
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertEqual(next(r for r in self.ui._human_popup._rows if r['sid']==self.a)['headline'],'同数新的提醒')
    def test_invalid_metadata_does_not_clear_or_claim_empty(self):
        self.ui.store_runtime.metadata=lambda sid: {'enabled':True,'phase':'RUNNING','ready':True,'pending_replies':{'watchdog':'bad'}} if sid==self.a else self.metadata(sid)
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertTrue(next(r for r in self.ui._human_popup._rows if r['sid']==self.a)['_stale'])
        self.assertIn('待核验',self.ui._human_popup._badge.text())
    def test_unknown_off_source_does_not_claim_empty(self):
        self.ui.store_runtime.metadata=lambda sid: {'enabled':True,'phase':'RUNNING','ready':True,'pending_replies':{'phase':'OFF','watchdog':[]}} if sid==self.a else self.metadata(sid)
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertTrue(next(r for r in self.ui._human_popup._rows if r['sid']==self.a)['_stale'])
        self.assertIn('待核验',self.ui._human_popup._badge.text())
    def test_non_ready_and_invalid_phase_never_makes_cached_rows_current(self):
        for phase in ('READING', 'UNVERIFIED', 'READ_TIMEOUT', 'SOURCE_MANAGED', None, [], {}):
            with self.subTest(phase=phase):
                self.ui.store_runtime.metadata=lambda sid: {'enabled':True,'phase':'RUNNING','ready':True,'pending_replies':{'phase':phase,'watchdog':[{'c':'x','h':'旧提醒'}]}} if sid==self.a else self.metadata(sid)
                self.ui.refresh_sessions(); self.app.processEvents()
                row=next(r for r in self.ui._human_popup._rows if r['sid']==self.a)
                self.assertTrue(row['_stale']); self.assertIn('待核验',self.ui._human_popup._badge.text())
                self.assertFalse(self.ui._human_intervention_row_current(row))

    def test_source_managed_without_history_discloses_unknown_coverage(self):
        self.ui._human_intervention_cache = {}
        self.rows[self.a] = []
        self.ui.store_runtime.metadata = lambda sid: (
            {'enabled': True, 'phase': 'RUNNING', 'ready': True,
             'pending_replies': {'phase': 'SOURCE_MANAGED'}} if sid == self.b else self.metadata(sid))
        self.ui._refresh_human_intervention()
        self.app.processEvents()
        popup = self.ui._human_popup
        state = next(row for row in popup._unknown_stores if row['sid'] == self.b)
        self.assertIn('覆盖范围待核验', state['headline'])
        self.assertNotIn('conversation_id', state)
        self.assertFalse(any(row['sid'] == self.b for row in popup._rows))
        self.assertFalse(self.ui._human_intervention_row_current(state))
    def test_paused_or_blocked_store_shows_unknown_coverage_until_recovery(self):
        self.ui._human_intervention_cache = {}
        self.rows[self.b] = []
        for phase in ("PAUSED", "BLOCKED"):
            with self.subTest(phase=phase):
                self.ui.store_runtime.metadata = lambda sid: (
                    {"enabled": False, "ready": False, "phase": phase}
                    if sid == self.b else self.metadata(sid))
                self.ui._refresh_human_intervention()
                row = next(r for r in self.ui._human_popup._unknown_stores if r["sid"] == self.b)
                self.assertIn("接待未运行", row["headline"])
                self.assertFalse(self.ui._human_intervention_row_current(row))
        self.ui.store_runtime.metadata = self.metadata
        self.ui._refresh_human_intervention()
        self.assertFalse(any(r["sid"] == self.b for r in self.ui._human_popup._unknown_stores))

    def test_unscanned_stores_without_history_do_not_raise_empty_popup(self):
        self.ui._human_intervention_cache={}
        self.ui.store_runtime.metadata=lambda sid: {'enabled':True,'phase':'RUNNING','ready':True,'pending_replies':{'phase':'OFF'}}
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertFalse(self.ui._human_popup.isVisible())
        self.ui.store_runtime.metadata=lambda sid: {'enabled':False,'phase':'OFF','ready':False,'reason':'NOT_ENABLED'}
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertFalse(self.ui._human_popup.isVisible())
    def test_stale_scanner_ready_is_not_current_when_run_paused(self):
        active=self.metadata(self.a)
        for patch_status in ({'enabled':False,'phase':'PAUSED','ready':False},
                             {'enabled':True,'phase':'STARTING','ready':False},
                             {'enabled':True,'phase':'RUNNING','ready':False}):
            with self.subTest(patch_status=patch_status):
                paused=dict(active,**patch_status)
                self.ui.store_runtime.metadata=lambda sid: paused if sid==self.a else self.metadata(sid)
                self.ui.refresh_sessions()
                row=next(r for r in self.ui._human_popup._rows if r['sid']==self.a)
                self.assertTrue(row['_stale']); self.assertFalse(self.ui._human_intervention_row_current(row))
    def test_malformed_outer_status_is_unknown_not_empty(self):
        for status in ({'phase':'RUNNING','ready':True},
                       {'enabled':'yes','phase':'RUNNING','ready':True},
                       {'enabled':True,'phase':'garbage','ready':True}):
            with self.subTest(status=status):
                self.ui.store_runtime.metadata=lambda sid: status if sid==self.a else self.metadata(sid)
                self.ui.refresh_sessions()
                row=next(r for r in self.ui._human_popup._rows if r['sid']==self.a)
                self.assertTrue(row['_stale']); self.assertIn('待核验',self.ui._human_popup._badge.text())
    def test_multibatch_history_is_bounded_and_overflow_remains_unknown(self):
        for batch in range(10):
            self.rows[self.a]=[{'h':f'批{batch}项{i}','c':f'c{batch}-{i}',
                               'r':'b','t':'text','first_seen':5} for i in range(8)]
            self.ui._refresh_human_intervention()
        self.assertEqual(len(self.ui._human_intervention_cache[self.a][2]),64)
        self.assertIn(self.a,self.ui._human_intervention_overflow)
        self.rows[self.a]=[]; self.ui._refresh_human_intervention()
        self.assertIn(self.a,self.ui._human_intervention_overflow)
        self.assertIn('待核验',self.ui._human_popup._badge.text())
        self.assertIn('未完整列出',self.ui._human_popup._scope_note.text())
    def test_prefix_collision_does_not_discard_different_old_summary(self):
        self.rows[self.a][0]['h']='另一条摘要'; self.ui._refresh_human_intervention()
        rows=[r for r in self.ui._human_popup._rows if r['sid']==self.a]
        self.assertEqual(len(rows),2); self.assertTrue(any(r['_stale'] for r in rows))
        self.assertIn('前缀',self.ui._human_popup._badge.toolTip())
    def test_empty_ready_batch_retains_previously_found_row_as_history(self):
        self.rows[self.a]=[]
        self.ui.refresh_sessions(); self.app.processEvents()
        row=next(r for r in self.ui._human_popup._rows if r['sid']==self.a)
        self.assertTrue(row['_stale']); self.assertEqual(row['_reason'],'本批未见')
        self.assertIn('本批扫描',self.ui._human_popup._badge.text())
    def test_bad_watchdog_does_not_claim_current_results(self):
        normal=self.rows[self.a][0]
        for rows in ([dict(normal) for _ in range(9)], [dict(normal,c='x'*17)],
                     [dict(normal,r='x'*5)], [dict(normal,t='x'*9)],
                     [dict(normal,h='x'*25)], [dict(normal,m='x'*25)], [dict(normal,m=12)],
                     [dict(normal,first_seen=float('nan'))]):
            with self.subTest(rows=rows):
                self.ui.store_runtime.metadata=lambda sid: {'enabled':True,'phase':'RUNNING','ready':True,'pending_replies':{'phase':'READY','watchdog':rows,'watchdog_clock':100}} if sid==self.a else self.metadata(sid)
                self.ui.refresh_sessions()
                self.assertTrue(next(r for r in self.ui._human_popup._rows if r['sid']==self.a)['_stale'])
                self.assertIn('待核验',self.ui._human_popup._badge.text())

    def test_message_anchor_is_accepted_and_a_changed_anchor_invalidates_the_old_row(self):
        self.rows[self.a][0]['m'] = 'platform-message-one'
        self.ui._refresh_human_intervention()
        row = next(r for r in self.ui._human_popup._rows if r['sid'] == self.a)
        self.assertFalse(row['_stale'])
        self.assertEqual(row['message_id'], 'platform-message-one')
        self.assertTrue(self.ui._human_intervention_row_current(row))
        self.rows[self.a][0]['m'] = 'platform-message-two'
        self.assertFalse(self.ui._human_intervention_row_current(row))
    def test_missing_invalid_or_regressing_scan_clock_is_unknown(self):
        for clock in (None,'100',float('nan'),4):
            with self.subTest(clock=clock):
                current=self.metadata(self.a); current['pending_replies']['watchdog_clock']=clock
                self.ui.store_runtime.metadata=lambda sid: current if sid==self.a else self.metadata(sid)
                self.ui.refresh_sessions()
                row=next(r for r in self.ui._human_popup._rows if r['sid']==self.a)
                self.assertTrue(row['_stale']); self.assertFalse(self.ui._human_intervention_row_current(row))
    def test_collapsed_rows_stay_collapsed_after_update(self):
        popup=self.ui._human_popup; popup._toggle_rows()
        self.rows[self.a][0]['h']='更新的提醒'; self.ui.refresh_sessions(); self.app.processEvents()
        self.assertFalse(popup._expanded); self.assertFalse(popup._scroll.isVisible())
        self.assertEqual(popup._toggle.text(),'展开'); self.assertIn('待核验线索',popup._badge.text())
    def test_platform_browse_watchdog_is_a_clue_not_confirmed_human_work(self):
        # Shape comes from the fake JS scanner unknownTextTail fixture. It can
        # represent a platform browse notice even when no card reply is sent.
        self.rows[self.a] = [{'c':'conv-one','r':'4','t':'1000',
                              'h':'消费者刚刚查看了商品693126','first_seen':5}]
        self.ui.refresh_sessions(); self.app.processEvents()
        popup = self.ui._human_popup
        self.assertIn('待核验线索', popup._badge.text())
        self.assertNotIn('待人工', popup._badge.text())
        self.assertEqual(popup._badge.accessibleName(), popup._badge.text())
        self.assertIn('平台通知', popup._scope_note.text())
        self.assertIn('不一定需要回复', popup._scope_note.text())
        self.assertIn('需要人工回复', popup._scope_note.text())
        self.assertIn('需要人工回复', popup._badge.toolTip())
        self.assertIn('不等于待回复客户数量', popup._badge.toolTip())
        # A known source can still open its store after the existing guard.
        popup._on_jump=Mock(); self.click_item(self.item_for(self.a))
        popup._on_jump.assert_called_once()

    def test_identical_platform_cards_remain_clues_not_customer_counts(self):
        # Different sources may expose the same truncated platform content.
        # Do not infer customer identities or confirmed unanswered counts.
        self.rows[self.a]=[{'c':'conv-A','r':'4','t':'1000','h':'【卡片消息】','first_seen':5},
                           {'c':'conv-B','r':'4','t':'1000','h':'【卡片消息】','first_seen':5}]
        self.ui.refresh_sessions(); self.app.processEvents()
        popup=self.ui._human_popup
        self.assertEqual(len([row for row in popup._rows if row['sid']==self.a and not row['_stale']]),2)
        self.assertIn('待核验线索',popup._badge.text())
        self.assertNotIn('待人工',popup._badge.text())
        self.assertIn('不等于待回复客户数量',popup._badge.toolTip())

    def test_clue_tag_fits_the_default_shop_sidebar(self):
        from PyQt6.QtCore import QPoint
        from PyQt6.QtGui import QIcon
        from ui.native_reception import _ShopCard
        for count in (2,40):
            with self.subTest(count=count):
                card=_ShopCard(QIcon(),'假店',True,'',False,backlog=count)
                try:
                    card.resize(280,100); card.show(); self.app.processEvents()
                    clue=card.findChild(QLabel,'receptionCardScanClues')
                    self.assertEqual(card.width(),280)
                    self.assertLessEqual(clue.mapTo(card,QPoint(0,0)).x()+clue.width(),280)
                    self.assertIn('扫描线索',clue.accessibleName())
                finally:
                    card.close(); card.deleteLater(); self.app.processEvents()

    def test_unknown_registry_status_does_not_claim_one_store(self):
        with patch.object(self.registry, 'list_sessions', side_effect=RuntimeError('fake failure')):
            self.ui._refresh_human_intervention()
        badge=self.ui._human_popup._badge
        self.assertIn('状态待核验',badge.text())
        self.assertNotIn('1 店',badge.text())
        self.assertEqual(badge.accessibleName(),badge.text())

    def test_many_rows_use_scroll_with_bounded_height(self):
        from ui.native_reception import _HumanInterventionPopup
        # Use an independent real view while the parent reception page refreshes
        # its own popup, so that the fixture's 40 rows remain the tested data.
        popup=_HumanInterventionPopup(self.ui)
        popup._toggle_rows()  # 默认收起，展开以便测滚动区
        rows=[{'sid':'s','shop':'假店','headline':'假提醒','wait':0} for _ in range(40)]
        self.ui._refresh_pending=True; self.ui._refresh_timer.start(0)
        popup.set_rows(rows); self.app.processEvents(); popup.reposition(); self.app.processEvents()
        self.assertEqual(popup._scroll.count(),40)
        self.assertLessEqual(popup._scroll.maximumHeight(),480)
        self.assertGreater(popup._scroll.verticalScrollBar().maximum(),0,
                           (popup.size().height(),popup._scroll.size().height(),popup._scroll.isVisible()))
    def test_guard_failure_after_registry_read_keeps_previous_shop_and_draft(self):
        self.ui.open_session(self.b)
        self.ui.source_text.setPlainText('临时草稿')
        before=self.ui.pages.currentWidget()
        guard=Mock(side_effect=[True,False])
        result=self.ui.open_session(self.a,guard=guard)
        self.assertFalse(result); self.assertEqual(self.ui.current_session_id,self.b)
        self.assertIs(self.ui.pages.currentWidget(),before)
        self.assertEqual(self.ui.source_text.toPlainText(),'临时草稿')
    def test_guarded_switch_refuses_to_stop_previous_pilot(self):
        self.ui.open_session(self.b); self.ui._pilot_guard_sid=self.b
        with patch.object(self.ui,'_stop_douyin_pilot') as stop:
            self.assertFalse(self.ui.open_session(self.a,guard=lambda: True))
            stop.assert_not_called(); self.assertEqual(self.ui.current_session_id,self.b)
    def test_binding_reentry_inside_open_preserves_previous_shop(self):
        self.ui.open_session(self.b); self.ui.refresh_sessions()
        row=next(r for r in self.ui._human_popup._rows if r['sid']==self.a)
        original=self.registry.get; calls=[]
        def rebind(sid):
            record=original(sid); calls.append(sid)
            if len(calls)==3:
                self.ui._identity_epochs[sid]=self.ui._identity_epochs.get(sid,0)+1
            return record
        with patch.object(self.registry,'get',side_effect=rebind):
            result=self.ui.open_session(self.a,guard=lambda:self.ui._human_intervention_row_current(row))
        self.assertFalse(result); self.assertGreaterEqual(len(calls),3)
        self.assertEqual(self.ui.current_session_id,self.b)
    def test_binding_changes_during_final_refresh_rolls_back(self):
        self.ui.open_session(self.b); self.ui.refresh_sessions()
        row=next(r for r in self.ui._human_popup._rows if r['sid']==self.a and not r['_stale'])
        page=self.ui.pages.currentWidget(); self.ui.source_text.setPlainText('原草稿')
        def rebound(): self.ui._identity_epochs[self.a]=self.ui._identity_epochs.get(self.a,0)+1
        with patch.object(self.ui,'refresh_sessions',side_effect=rebound):
            result=self.ui.open_session(self.a,guard=lambda:self.ui._human_intervention_row_current(row))
        self.assertFalse(result); self.assertEqual(self.ui.current_session_id,self.b)
        self.assertIs(self.ui.pages.currentWidget(),page); self.assertEqual(self.ui.source_text.toPlainText(),'原草稿')

    def test_popup_refresh_during_guarded_navigation_preserves_page_and_draft(self):
        self.ui.open_session(self.b); self.ui.refresh_sessions()
        popup = self.ui._human_popup
        item = self.item_for(self.a)
        page = self.ui.pages.currentWidget()
        self.ui.source_text.setPlainText('原草稿')
        def replace_rows():
            popup.set_rows([dict(row, headline=row['headline'] + '已变化') for row in popup._rows])
        with patch.object(self.ui, 'refresh_sessions', side_effect=replace_rows):
            popup._activate_item(item)
        self.assertEqual(self.ui.current_session_id, self.b)
        self.assertIs(self.ui.pages.currentWidget(), page)
        self.assertEqual(self.ui.source_text.toPlainText(), '原草稿')

    def test_wait_tick_during_guarded_navigation_still_opens_the_shop(self):
        self.ui.open_session(self.b); self.ui.refresh_sessions()
        popup = self.ui._human_popup
        item = self.item_for(self.a)
        def update_wait():
            popup.set_rows([dict(row, wait=row['wait'] + 1) for row in popup._rows])
        with patch.object(self.ui, 'refresh_sessions', side_effect=update_wait):
            popup._activate_item(item)
        self.assertEqual(self.ui.current_session_id, self.a)
    def test_final_refresh_does_not_undo_new_user_selection(self):
        self.ui.open_session(self.b); self.ui.refresh_sessions()
        old_page=self.ui.pages.currentWidget()
        def third_shop():
            self.ui.current_session_id='third'; self.ui.pages.setCurrentWidget(old_page)
        with patch.object(self.ui,'refresh_sessions',side_effect=third_shop):
            result=self.ui.open_session(self.a,guard=lambda: True)
        self.assertFalse(result); self.assertEqual(self.ui.current_session_id,'third')
        self.assertIs(self.ui.pages.currentWidget(),old_page)
    def test_reentrant_switch_at_three_early_boundaries_keeps_new_shop_and_draft(self):
        for stage in ('save','registry','browser'):
            with self.subTest(stage=stage):
                third=self.registry.create('douyin','第三假店')['session_id']
                self.ui.open_session(self.b)
                old_save=self.ui._save_ai_state; old_get=self.registry.get
                old_ensure=self.ui.ensure_session_browser; fired=[]
                def switch():
                    if fired: return
                    fired.append(True); self.ui.open_session(third)
                    self.ui.source_text.setPlainText('第三店新草稿')
                def save():
                    old_save()
                    if stage=='save': switch()
                def get(sid):
                    record=old_get(sid)
                    if stage=='registry' and sid==self.a: switch()
                    return record
                def ensure(sid):
                    result=old_ensure(sid)
                    if stage=='browser' and sid==self.a: switch()
                    return result
                with patch.object(self.ui,'_save_ai_state',side_effect=save), \
                     patch.object(self.registry,'get',side_effect=get), \
                     patch.object(self.ui,'ensure_session_browser',side_effect=ensure):
                    result=self.ui.open_session(self.a,guard=lambda:True)
                self.assertTrue(fired); self.assertFalse(result)
                self.assertEqual(self.ui.current_session_id,third)
                self.assertIs(self.ui.pages.currentWidget(),self.ui.browsers[third])
                self.assertEqual(self.ui.source_text.toPlainText(),'第三店新草稿')
    def test_reentrant_switch_then_import_error_does_not_rollback_new_shop(self):
        third=self.registry.create('douyin','第三假店')['session_id']
        self.ui.open_session(self.b); original=self.ui.ensure_session_browser
        def ensure(sid):
            if sid==self.a:
                self.ui.open_session(third); self.ui.source_text.setPlainText('第三店新草稿')
                raise ImportError('fake unavailable module')
            return original(sid)
        with patch.object(self.ui,'ensure_session_browser',side_effect=ensure):
            result=self.ui.open_session(self.a,guard=lambda:True)
        self.assertFalse(result); self.assertEqual(self.ui.current_session_id,third)
        self.assertIs(self.ui.pages.currentWidget(),self.ui.browsers[third])
        self.assertEqual(self.ui.source_text.toPlainText(),'第三店新草稿')
    def test_keyboard_activation_and_drag_cancel(self):
        popup=self.ui._human_popup; popup._on_jump=Mock(); item=self.item_for(self.a)
        view=popup._scroll; view.setCurrentItem(item); view.setFocus(); self.app.processEvents()
        QTest.keyClick(view,Qt.Key.Key_Return)
        self.assertEqual(popup._on_jump.call_args.args,(self.a,)); popup._on_jump.reset_mock()
        rect=view.visualItemRect(item); QTest.mousePress(view.viewport(),Qt.MouseButton.LeftButton,pos=rect.center())
        from PyQt6.QtCore import QPoint
        QTest.mouseRelease(view.viewport(),Qt.MouseButton.LeftButton,pos=QPoint(-5,-5))
        popup._on_jump.assert_not_called()
    def test_keyboard_repeat_and_modified_shortcuts_do_not_reopen_store(self):
        from PyQt6.QtCore import QEvent
        from PyQt6.QtGui import QKeyEvent
        popup=self.ui._human_popup; popup._on_jump=Mock()
        view=popup._scroll; view.setCurrentItem(self.item_for(self.a))
        for key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            view.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key,
                                         Qt.KeyboardModifier.NoModifier, '', True, 2))
            view.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, key,
                                         Qt.KeyboardModifier.ControlModifier))
        popup._on_jump.assert_not_called()
        view.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Enter,
                                     Qt.KeyboardModifier.KeypadModifier))
        self.assertEqual(popup._on_jump.call_count, 1)
        self.assertEqual(popup._on_jump.call_args.args, (self.a,))
    def test_rebind_between_read_and_verification_never_attaches_old_row(self):
        original=self.registry.list_sessions
        calls=[]
        def rebound(*args,**kwargs):
            records=original(*args,**kwargs); calls.append(True)
            if len(calls)==2:
                return [dict(record, shop_id='changed-shop') if record['session_id']==self.a else record for record in records]
            return records
        with patch.object(self.registry,'list_sessions',side_effect=rebound):
            self.ui.refresh_sessions()
            self.assertNotIn(self.a,{r['sid'] for r in self.ui._human_popup._rows})
            self.assertIn('待核验',self.ui._human_popup._badge.text())
    def test_epoch_roundtrip_during_read_drops_old_alert(self):
        changed=[]
        def metadata(sid):
            result=self.metadata(sid)
            if sid==self.a and not changed:
                changed.append(True); self.ui._identity_epochs[sid]=self.ui._identity_epochs.get(sid,0)+2
            return result
        self.ui.store_runtime.metadata=metadata
        self.ui.refresh_sessions()
        self.assertTrue(changed); self.assertNotIn(self.a,{r['sid'] for r in self.ui._human_popup._rows})
        self.assertIn('待核验',self.ui._human_popup._badge.text())
    def test_deleted_store_old_alert_not_reassigned(self):
        self.registry.remove(self.a); self.ui.refresh_sessions(); self.app.processEvents()
        self.assertNotIn(self.a,{r['sid'] for r in self.ui._human_popup._rows})
    def test_click_rechecks_runtime_and_old_frames_are_inert(self):
        popup=self.ui._human_popup; popup._on_jump=Mock()
        self.rows[self.a][0]['h']='新内容'; self.ui.refresh_sessions()
        item=self.item_for(self.a)
        self.failed.add(self.a)
        popup._activate_item(item)
        popup._on_jump.assert_not_called(); self.assertIn('核对',popup._badge.text())
    def test_live_row_navigates_only_after_current_evidence_recheck(self):
        popup=self.ui._human_popup; popup._on_jump=Mock()
        self.rows[self.a][0]['h']='仍需核对'; self.ui.refresh_sessions()
        item=self.item_for(self.a)
        self.click_item(item)
        self.assertEqual(popup._on_jump.call_args.args,(self.a,))
        self.assertTrue(callable(popup._on_jump.call_args.kwargs['guard']))
    def test_mouse_press_refresh_release_never_uses_retired_item(self):
        popup=self.ui._human_popup; popup._on_jump=Mock(); item=self.item_for(self.a)
        view=popup._scroll; point=view.visualItemRect(item).center()
        QTest.mousePress(view.viewport(),Qt.MouseButton.LeftButton,pos=point)
        self.rows[self.a][0]['h']='刷新后不同提醒'; self.ui.refresh_sessions(); self.app.processEvents()
        QTest.mouseRelease(view.viewport(),Qt.MouseButton.LeftButton,pos=point)
        popup._on_jump.assert_not_called()

    def test_mouse_press_wait_tick_release_keeps_same_clue_clickable(self):
        popup=self.ui._human_popup; popup._on_jump=Mock(); item=self.item_for(self.a)
        view=popup._scroll; point=view.visualItemRect(item).center()
        QTest.mousePress(view.viewport(),Qt.MouseButton.LeftButton,pos=point)
        popup.set_rows([dict(row, wait=row['wait'] + 1) for row in popup._rows])
        self.app.processEvents()
        QTest.mouseRelease(view.viewport(),Qt.MouseButton.LeftButton,pos=point)
        popup._on_jump.assert_called_once()
    def test_retired_frame_cannot_navigate(self):
        popup=self.ui._human_popup; popup._on_jump=Mock()
        self.rows[self.a][0]['h']='先前版本'; self.ui.refresh_sessions()
        generation=popup._generation
        self.rows[self.a][0]['h']='后续版本'; self.ui.refresh_sessions()
        popup._activate_item(SimpleNamespace(data=lambda role:(generation,0)))
        popup._on_jump.assert_not_called()
    def test_partial_scan_is_not_reported_as_complete(self):
        self.ui.store_runtime.metadata=lambda sid: {'enabled':True,'phase':'RUNNING','ready':True,'pending_replies':{'phase':'PARTIAL','watchdog':[],'watchdog_clock':100}} if sid==self.a else self.metadata(sid)
        self.ui.refresh_sessions(); self.app.processEvents()
        self.assertIn('待核验',self.ui._human_popup._badge.text())
        self.assertEqual({row['sid'] for row in self.ui._human_popup._rows},{self.a,self.b})
        self.assertTrue(next(row for row in self.ui._human_popup._rows if row['sid']==self.a)['_stale'])
    def test_duplicate_store_ids_do_not_produce_active_rows(self):
        original=self.registry.list_sessions
        def duplicate(*args,**kwargs):
            rows=original(*args,**kwargs)
            return rows+[rows[0]] if rows and not args and not kwargs else rows
        with patch.object(self.registry,'list_sessions',side_effect=duplicate):
            self.ui.refresh_sessions()
            self.assertIn('待核验',self.ui._human_popup._badge.text())
            self.assertTrue(all(row['_stale'] for row in self.ui._human_popup._rows))
    def test_alert_refresh_uses_two_store_snapshots_not_per_store_reads(self):
        with patch.object(self.registry,'list_sessions',wraps=self.registry.list_sessions) as lists, \
             patch.object(self.registry,'get',wraps=self.registry.get) as get:
            self.ui._refresh_human_intervention()
        self.assertEqual(lists.call_count,2); get.assert_not_called()
    def test_ui_alert_refresh_is_throttled_without_changing_store_scanning(self):
        self.ui._human_alert_refresh_interval=10; self.ui._human_alert_refresh_due=0
        with patch.object(self.ui,'_refresh_human_intervention',wraps=self.ui._refresh_human_intervention) as refresh:
            self.ui.refresh_sessions(); self.ui.refresh_sessions(); self.ui.refresh_sessions()
            self.assertEqual(refresh.call_count,1)
            self.ui._human_alert_refresh_due=0; self.ui.refresh_sessions()
            self.assertEqual(refresh.call_count,2)
    def test_reentrant_last_identity_read_does_not_navigate(self):
        popup=self.ui._human_popup; popup._on_jump=Mock()
        self.rows[self.a][0]['h']='核验后跳转'; self.ui.refresh_sessions()
        item=self.item_for(self.a)
        original=self.registry.get; guard_reads=[]; background_reads=[]
        original_check=popup._is_current; in_guard=[False]; invalidated=[]
        def check_in_scope(row):
            in_guard[0]=True
            try:
                return original_check(row)
            finally:
                in_guard[0]=False
        popup._is_current=check_in_scope
        def reenter(sid):
            record=original(sid)
            if in_guard[0]:
                guard_reads.append(sid)
                if len(guard_reads)==2:
                    self.ui._human_intervention_revision+=1
                    invalidated.append(True)
            else:
                background_reads.append(sid)
            return record
        # Reproduce the realistic pending refresh that can fire inside
        # click_item's processEvents before the actual click. It must not
        # consume the two reads intended for the click's identity guard.
        self.ui._shop_list_signature=None
        self.ui._refresh_pending=True
        self.ui._refresh_timer.start(0)
        with patch.object(self.registry,'get',side_effect=reenter):
            self.click_item(item)
        self.assertTrue(background_reads, 'the pending background refresh must run')
        self.assertEqual(guard_reads,[self.a,self.a])
        self.assertEqual(invalidated,[True])
        self.assertFalse(in_guard[0])
        popup._on_jump.assert_not_called()
    def test_plain_text_and_registry_failure_keep_history_non_actionable(self):
        popup=self.ui._human_popup
        item=self.item_for(self.a)
        self.assertIn('<b>',item.data())
        with patch.object(self.registry,'list_sessions',side_effect=RuntimeError('fake list failure')):
            self.ui.refresh_sessions(); self.app.processEvents()
        self.assertIn('待核验',popup._badge.text()); self.assertEqual(len(popup._rows),2)
        self.assertTrue(all(r['_stale'] for r in popup._rows))
        self.assertTrue(all(not bool(popup._scroll.item(i).flags() & Qt.ItemFlag.ItemIsEnabled) for i in range(popup._scroll.count())))

