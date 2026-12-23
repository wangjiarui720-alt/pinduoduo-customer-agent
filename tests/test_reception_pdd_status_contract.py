"""Pure AST/fake contracts: no Qt/UI imports, DB, credentials or network."""
import ast
import copy
from functools import lru_cache
from pathlib import Path
from types import MethodType, SimpleNamespace
import unittest
from unittest.mock import Mock


SOURCE = Path(__file__).resolve().parents[1] / "ui/native_reception.py"


@lru_cache(maxsize=1)
def _source_tree():
    return ast.parse(SOURCE.read_text(encoding="utf-8"), filename=str(SOURCE))


def method(name):
    tree = _source_tree()
    ui = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "NativeReceptionUI")
    # Execute the source method with its actual pure dependencies. The narrow
    # class supplies static helper lookup without importing Qt, UI or the DB.
    names = {name, "_fleet_terminal_unknown", "_fleet_desired"}
    nodes = [copy.deepcopy(n) for n in ui.body if isinstance(n, ast.FunctionDef) and n.name in names]
    native = ast.ClassDef(name="NativeReceptionUI", bases=[], keywords=[],
                          body=nodes, decorator_list=[])
    scope = {}
    helper = copy.deepcopy(next(n for n in tree.body
                                if isinstance(n, ast.FunctionDef) and n.name == '_with_ai_preference_notice'))
    module = ast.fix_missing_locations(ast.Module(body=[helper, native], type_ignores=[]))
    exec(compile(module, str(SOURCE), "exec"), scope)
    return getattr(scope["NativeReceptionUI"], name)


def text(state, reply=None):
    return method("_fleet_store_text")(state, reply)


class FakeButton:
    def __init__(self):
        self.checked = None
        self.enabled = None
        self.text = None
        self.calls = []

    def blockSignals(self, value):
        self.calls.append(("signals", value))

    def setChecked(self, value):
        self.checked = value
        self.calls.append(("checked", value))

    def setEnabled(self, value):
        self.enabled = value

    def setText(self, value):
        self.text = value

    def setToolTip(self, value):
        self.tooltip = value

    def setAccessibleDescription(self, value):
        self.accessible_description = value


class PddStatusTextTests(unittest.TestCase):
    def setUp(self):
        self.running = {"phase": "RUNNING", "reason": "ACCOUNT_AND_SOURCE_READY",
                        "requested": True, "enabled": True, "ready": True}
        self.held = {"last_reply_phase": "HELD", "last_reply_reason": "jev_rejected",
                     "draft_available": True, "in_flight": False}

    def test_historical_jve_hold_is_not_presented_as_current_send_gate(self):
        self.assertEqual(text(self.running, self.held),
                         "消息监听运行 · 上条为旧版 JVE 留审记录；当前 JVE 仅提供建议")
        self.assertNotIn("已回复", text(self.running, self.held))
        self.assertNotIn("已获平台", text(self.running, self.held))

    def test_a_missing_or_nonboolean_draft_does_not_claim_a_draft_exists(self):
        for value in (False, None, "true", 1):
            reply = dict(self.held, draft_available=value)
            result = text(self.running, reply)
            self.assertIn("当前 JVE 仅提供建议", result)
            self.assertNotIn("草稿待人工", result)

    def test_missing_metadata_does_not_manufacture_a_hold(self):
        baseline = text(self.running)
        for reply in (None, {}, [], "HELD", {"phase": "HELD", "reason": "jev_rejected"}):
            self.assertEqual(text(self.running, reply), baseline)
        self.assertNotIn("未通过", baseline)
        self.assertNotIn("已获平台", baseline)

    def test_runtime_ready_does_not_mean_a_candidate_passed_or_was_sent(self):
        for reply in ({"last_reply_phase": "RUNNING", "last_reply_reason": "READY"},
                      {"last_reply_phase": "CONFIRMED", "last_reply_reason": "READY"},
                      {"last_reply_phase": "READY", "draft_available": True}):
            result = text(self.running, reply)
            self.assertNotIn("已获平台", result)
            self.assertNotIn("已回复", result)
            self.assertNotIn("已通过", result)

    def test_invalid_running_flags_do_not_report_a_stopped_store(self):
        for changes in ({'enabled':None}, {'enabled':'false'}, {'enabled':1}, {'enabled':False},
                        {'ready':None}, {'ready':1}, {'ready':False}):
            with self.subTest(changes=changes):
                result=text(dict(self.running, **changes))
                self.assertIn('状态待核验', result)
                self.assertNotIn('未开启', result)
                self.assertNotIn('运行中', result)

    def test_invalid_status_fields_fail_to_unknown_without_raising(self):
        for field in ('phase', 'reason', 'last_reply_phase', 'last_reply_reason',
                      'recovery_phase', 'recovery_reason', 'preflight_phase', 'preflight_reason'):
            for value in ([], {}):
                with self.subTest(field=field, value=value):
                    result=text(dict(self.running, **{field:value}))
                    self.assertIn('待核验', result)
                    self.assertNotIn('已获平台', result)
                    self.assertNotIn('自动接待未开启', result)
                    self.assertNotIn('已提交', result)

    def test_invalid_delivery_flags_do_not_imply_a_known_state(self):
        for field in ('stop_unverified', 'unverified_dispatch', 'dispatch_pending', 'in_flight', 'reconnecting'):
            for value in (None, 1, 'false', []):
                with self.subTest(field=field, value=value):
                    result=text(dict(self.running, **{field:value}))
                    self.assertIn('状态待核验', result)
                    self.assertNotIn('已提交', result)
                    self.assertNotIn('运行中', result)

    def test_failed_submission_is_visible_but_does_not_claim_delivery_or_retry(self):
        reply = {"last_reply_phase": "SEND_FAILED", "last_reply_reason": "SUBMISSION_FAILED",
                 "in_flight": False}
        result = text(self.running, reply)
        self.assertIn("上一轮发送结果异常", result)
        self.assertIn("核对平台会话", result)
        self.assertIn("人工跟进", result)
        for forbidden in ("已获平台", "买家已收到", "自动重试"):
            self.assertNotIn(forbidden, result)
        uncertain = text(self.running, dict(reply, last_reply_phase="SEND_UNVERIFIED"))
        self.assertIn("待核验", uncertain)
        self.assertNotIn("上一轮发送结果异常", uncertain)
        busy = text(self.running, dict(reply, in_flight=True))
        self.assertIn("消息处理中", busy)
        self.assertNotIn("上一轮发送结果异常", busy)
        stopped = text(dict(self.running, phase="PAUSED", enabled=False, ready=False), reply)
        self.assertNotIn("消息监听运行", stopped)
        later = text(self.running, {"last_reply_phase": "CONFIRMED",
                                    "last_reply_reason": "SERVER_HISTORY_CONFIRMED"})
        self.assertIn("已获平台历史确认", later)
        self.assertNotIn("上一轮发送结果异常", later)

    def test_pending_recheck_failure_is_distinct_from_jve_rejection(self):
        result = text(self.running, dict(self.held, last_reply_reason="PENDING_FRESH_PROOF_UNVERIFIED"))
        self.assertIn("待回复状态暂未核实", result)
        self.assertIn("未自动发送", result)
        self.assertNotIn("未通过 JVE", result)
        self.assertNotIn("已获平台", result)

    def test_newer_seller_message_does_not_guess_which_actor_replied_or_claim_delivery(self):
        result = text(self.running, dict(self.held, last_reply_reason="SELLER_OUTBOUND_NEWER"))
        self.assertIn("会话已有较新的客服消息", result)
        self.assertIn("本轮未发送", result)
        for claim in ("机器人", "人工已回复", "买家已收到", "草稿待人工", "已获平台"):
            self.assertNotIn(claim, result)

    def test_unknown_dispatch_has_priority_over_hold_inflight_and_ready(self):
        for change in ({"unverified_dispatch": True}, {"stop_unverified": True},
                       {"phase": "SEND_UNVERIFIED"}, {"phase": "STOP_UNVERIFIED"},
                       {"reason": "DELIVERY_UNVERIFIED"}, {"preflight_reason": "STOP_UNVERIFIED"}):
            result = text(dict(self.running, **change), dict(self.held, in_flight=True))
            self.assertIn("待核验", result)
            self.assertIn("核对平台，避免重复发送", result)
            self.assertNotIn("草稿", result)
            self.assertNotIn("正在发送", result)

    def test_backend_final_unknown_phase_cannot_be_hidden_by_cached_running(self):
        for phase in ("SENT_UNVERIFIED", "SEND_UNVERIFIED"):
            result = text(self.running, dict(self.held, last_reply_phase=phase))
            self.assertIn("待核验", result)
            self.assertNotIn("监听运行", result)

    def test_inflight_has_clear_pending_wording_without_claiming_delivery(self):
        result = text(self.running, dict(self.held, in_flight=True))
        # Generic in_flight starts during focus, before any send is proven.
        self.assertIn("消息处理中", result)
        self.assertIn("未确认", result)
        self.assertIn("核对平台，避免重复发送", result)
        self.assertNotIn("正在发送", result)
        self.assertNotIn("核对平台回执", result)
        self.assertNotIn("已获平台", result)

    def test_stopping_an_inflight_attempt_does_not_claim_reception_is_running(self):
        result = text(dict(self.running, enabled=False, ready=False, phase="STOPPING"),
                      dict(self.held, in_flight=True))
        self.assertIn("仍在核对", result)
        self.assertIn("后续接待未启用", result)
        self.assertNotIn("已暂停", result)
        self.assertNotIn("监听运行", result)

    def test_stale_previous_hold_does_not_override_explicit_stop_or_preflight(self):
        for state in ({"phase": "OFF", "enabled": False, "ready": False},
                      {"phase": "PAUSED", "enabled": False, "ready": False},
                      {"phase": "OFF", "enabled": False, "preflight_phase": "CHECKING"}):
            result = text(state, self.held)
            self.assertNotIn("监听运行", result)
            self.assertNotIn("草稿待人工", result)

    def test_only_exact_independent_confirmation_can_show_previous_confirmation(self):
        result = text(self.running, {"last_reply_phase": "CONFIRMED",
                                    "last_reply_reason": "SERVER_HISTORY_CONFIRMED"})
        self.assertIn("已获平台历史确认", result)
        self.assertNotIn("买家已收到", result)

    def test_fixed_other_holds_are_displayed_without_private_reason_passthrough(self):
        for reason in ("knowledge_unavailable", "policy_rejected",
                       "identity_unverified", "synthetic-private-account-content"):
            result = text(self.running, dict(self.held, last_reply_reason=reason))
            self.assertIn("未自动发送", result)
            self.assertNotIn("synthetic-private", result)
            self.assertNotIn("已回复", result)

    def test_historical_jve_errors_do_not_claim_current_block_or_delivery(self):
        for reason in ("jev_unavailable", "jev_error"):
            result = text(self.running, dict(self.held, last_reply_reason=reason))
            self.assertIn("旧版 JVE", result)
            self.assertIn("当前 JVE 仅提供建议", result)
            self.assertNotIn("已获平台", result)
            self.assertNotIn("草稿待人工", result)

    def test_superseded_candidates_are_not_presented_as_safe_manual_drafts(self):
        for reason in ("NEWER_INBOUND_RECEIVED", "SCOPE_CHANGED", "SCOPE_CHANGED_WHILE_QUEUED"):
            result = text(self.running, dict(self.held, last_reply_reason=reason))
            self.assertNotIn("草稿待人工", result)
            self.assertTrue("作废" in result or "取消" in result)

    def test_reply_metadata_cannot_override_base_switches_or_unknown_flags(self):
        state = dict(self.running, unverified_dispatch=True)
        before = copy.deepcopy(state)
        reply = dict(self.held, unverified_dispatch=False, enabled=False, ready=False)
        self.assertIn("待核验", text(state, reply))
        self.assertEqual(state, before)


class PddControlsContractTests(unittest.TestCase):
    def setUp(self):
        self.metadata_calls = []
        self.state = {"phase": "RUNNING", "requested": True, "enabled": True, "ready": True}
        self.reply = {"last_reply_phase": "HELD", "last_reply_reason": "jev_rejected",
                      "draft_available": True, "in_flight": False,
                      "enabled": False, "ready": False, "unverified_dispatch": False,
                      "private": "synthetic-private"}
        def metadata(sid):
            self.metadata_calls.append(sid)
            return self.reply
        self.fake = SimpleNamespace(fleet=SimpleNamespace(store_metadata=lambda sid: dict(self.state),
            pdd=SimpleNamespace(metadata=metadata)), _disposed=False, auto_candidates={},
            auto_reply_button=FakeButton(), ai_generation_button=FakeButton(),
            auto_status_label=FakeButton(), auto_review_button=FakeButton(), reception_review_button=Mock(),
            _fleet_store_text=method("_fleet_store_text"), _refresh_risk_review_badge=Mock(),
            _sync_auto_review_button=Mock())
        self.fake._fleet_desired = MethodType(method("_fleet_desired"), self.fake)
        self.fake._fleet_terminal_unknown = method("_fleet_terminal_unknown")
        self.session = {"session_id": "synthetic-session", "platform": "pinduoduo",
                        "ai_enabled": True, "legacy_account": {"synthetic": "reference"}}
        self.fake.current_session_id = self.session['session_id']
        self.fake._workspace_selection_revision = 0

    def restore(self):
        method("_restore_pdd_fleet_controls")(self.fake, self.session)

    def test_old_store_metadata_return_after_switch_does_not_change_controls(self):
        def switch(_sid):
            self.fake.current_session_id = 'new-session'
            return dict(self.state)
        self.fake.fleet.store_metadata = switch
        self.restore()
        self.assertEqual(self.fake.auto_reply_button.calls, [])
        self.assertEqual(self.fake.ai_generation_button.calls, [])
        self.assertIsNone(self.fake.auto_status_label.text)

    def test_backend_metadata_switch_away_and_back_invalidates_old_read(self):
        def switch(_sid):
            self.fake.current_session_id = 'new-session'
            self.fake._workspace_selection_revision += 1
            self.fake.current_session_id = self.session['session_id']
            self.fake._workspace_selection_revision += 1
            return self.reply
        self.fake.fleet.pdd.metadata = switch
        self.restore()
        self.assertEqual(self.fake.auto_reply_button.calls, [])
        self.assertEqual(self.fake.ai_generation_button.calls, [])
        self.assertIsNone(self.fake.auto_status_label.text)

    def test_store_metadata_failure_marks_controls_unknown(self):
        def fail(_sid):
            raise RuntimeError('synthetic')
        self.fake.fleet.store_metadata = fail
        self.restore()
        self.assertFalse(self.fake.auto_reply_button.enabled)
        self.assertFalse(self.fake.ai_generation_button.enabled)
        self.assertIn('状态待核验', self.fake.auto_status_label.text)
        self.assertIn('状态待核验', self.fake.auto_reply_button.text)

    def test_store_metadata_invalid_shape_marks_controls_unknown(self):
        for value in (None, [], 'RUNNING'):
            with self.subTest(value=value):
                self.fake.fleet.store_metadata = lambda _sid: value
                self.restore()
                self.assertFalse(self.fake.auto_reply_button.enabled)
                self.assertIn('状态待核验', self.fake.auto_status_label.text)

    def test_store_metadata_failure_after_switch_keeps_new_controls(self):
        def switch_and_fail(_sid):
            self.fake.current_session_id = 'new-session'
            raise RuntimeError('synthetic')
        self.fake.fleet.store_metadata = switch_and_fail
        self.restore()
        self.assertEqual(self.fake.auto_reply_button.calls, [])
        self.assertIsNone(self.fake.auto_status_label.text)

    def test_running_with_ai_preference_off_does_not_imply_reply_failure(self):
        self.session["ai_enabled"] = False
        self.restore()
        self.assertFalse(self.fake.ai_generation_button.checked)
        self.assertIn("AI 生成偏好关闭，规则与发送状态需另行核对", self.fake.auto_status_label.text)

    def test_running_with_unknown_ai_preference_reports_unknown(self):
        for value in (None, "false", 1):
            with self.subTest(value=value):
                self.session["ai_enabled"] = value
                self.restore()
                self.assertFalse(self.fake.ai_generation_button.checked)
                self.assertEqual(self.fake.ai_generation_button.text, "AI 生成（待核验）")
                self.assertIn("未能核验", self.fake.ai_generation_button.tooltip)
                self.assertIn("请求暂停本店接待", self.fake.ai_generation_button.tooltip)
                self.assertIn("AI 生成偏好待核验", self.fake.auto_status_label.text)

    def test_restore_reads_only_owned_backend_metadata_and_preserves_switch_state(self):
        before = copy.deepcopy(self.session)
        self.restore()
        self.fake._refresh_risk_review_badge.assert_called_once_with()
        self.assertEqual(self.metadata_calls, ["synthetic-session"])
        self.assertIn("消息监听运行 · 上条为旧版 JVE 留审记录；当前 JVE 仅提供建议",
                      self.fake.auto_status_label.text)
        self.assertIn("待回复扫描详情暂未核验", self.fake.auto_status_label.text)
        self.assertTrue(self.fake.auto_reply_button.checked)
        self.assertTrue(self.fake.ai_generation_button.checked)
        self.assertEqual(self.session, before)
        self.assertFalse(self.fake.auto_review_button.enabled)
        for button in (self.fake.auto_reply_button, self.fake.ai_generation_button):
            self.assertEqual(button.calls, [("signals", True), ("checked", True), ("signals", False)])

    def test_metadata_absent_error_or_unrecognized_shape_is_not_a_new_block(self):
        for backend in (None, SimpleNamespace(metadata=lambda sid: []),
                        SimpleNamespace(metadata=lambda sid: None)):
            self.fake.fleet.pdd = backend
            self.restore()
            self.assertNotIn("未通过", self.fake.auto_status_label.text)
        def failed(sid):
            raise RuntimeError("synthetic-private-error")
        self.fake.fleet.pdd = SimpleNamespace(metadata=failed)
        self.restore()
        self.assertNotIn("synthetic-private", self.fake.auto_status_label.text)
        self.assertNotIn("草稿待人工", self.fake.auto_status_label.text)

    def test_unavailable_or_malformed_reply_metadata_is_reported_without_changing_switch(self):
        def failed(sid):
            raise RuntimeError("synthetic-private-error")
        for backend in (None, SimpleNamespace(metadata=failed),
                        SimpleNamespace(metadata=lambda sid: []),
                        SimpleNamespace(metadata=lambda sid: None),
                        SimpleNamespace(metadata=lambda sid: {}),
                        SimpleNamespace(metadata=lambda sid: {"last_reply_phase": ["private"]}),
                        SimpleNamespace(metadata=lambda sid: {"in_flight": "true"})):
            with self.subTest(backend=backend):
                self.fake.fleet.pdd = backend
                before = copy.deepcopy(self.session)
                self.restore()
                text = self.fake.auto_status_label.text
                self.assertIn("回复及待回复详情暂未核验", text)
                self.assertIn("请核对平台", text)
                self.assertNotIn("synthetic-private", text)
                self.assertNotIn("已获平台", text)
                self.assertTrue(self.fake.auto_reply_button.checked)
                self.assertTrue(self.fake.ai_generation_button.checked)
                self.assertEqual(self.session, before)

    def test_missing_metadata_keeps_delivery_uncertainty_and_stopped_state(self):
        self.fake.fleet.pdd = None
        for state in (dict(self.state, unverified_dispatch=True),
                      dict(self.state, stop_unverified=True),
                      dict(self.state, phase="OFF", enabled=False, ready=False, requested=False)):
            with self.subTest(state=state):
                self.state = state
                self.restore()
                self.assertIn("回复及待回复详情暂未核验", self.fake.auto_status_label.text)
                self.assertNotIn("已获平台", self.fake.auto_status_label.text)
                if state.get("unverified_dispatch") or state.get("stop_unverified"):
                    self.assertIn("避免重复发送", self.fake.auto_status_label.text)
                if state["phase"] == "OFF":
                    self.assertFalse(self.fake.auto_reply_button.checked)

    def test_partial_metadata_is_not_presented_as_complete(self):
        cases = [
            ({"in_flight": False}, "回复及待回复详情暂未核验"),
            ({"draft_available": False}, "回复及待回复详情暂未核验"),
            ({"last_reply_phase": "CONFIRMED", "last_reply_reason": "SERVER_HISTORY_CONFIRMED"},
             "待回复扫描详情暂未核验"),
            ({"pending_replies": {"phase": "READY", "candidate_count": 0}}, "回复详情暂未核验"),
            ({"last_reply_phase": "CONFIRMED", "pending_replies": {"phase": "READY", "candidate_count": 0}},
             "回复详情暂未核验"),
            ({"last_reply_phase": "RUNNING", "last_reply_reason": "READY",
              "pending_replies": {"phase": "READY", "candidate_count": 0}}, "回复详情暂未核验"),
            ({"last_reply_phase": "CONFIRMED", "last_reply_reason": "READY",
              "pending_replies": {"phase": "READY", "candidate_count": 0}}, "回复详情暂未核验"),
            ({"last_reply_phase": "FUTURE_UNKNOWN", "last_reply_reason": "READY",
              "pending_replies": {"phase": "READY", "candidate_count": 0}}, "回复详情暂未核验"),
        ]
        for reply, message in cases:
            with self.subTest(reply=reply):
                self.fake.fleet.pdd = SimpleNamespace(metadata=lambda sid: reply)
                self.restore()
                self.assertIn(message, self.fake.auto_status_label.text)
                self.assertIn("请核对平台", self.fake.auto_status_label.text)
                self.assertTrue(self.fake.auto_reply_button.checked)
                self.assertTrue(self.fake.ai_generation_button.checked)

    def test_valid_reply_and_pending_metadata_do_not_get_unavailable_warning(self):
        self.reply["pending_replies"] = {"phase": "READY", "candidate_count": 3}
        self.restore()
        self.assertNotIn("详情暂未核验", self.fake.auto_status_label.text)

    def test_restore_does_not_enable_a_stopped_account_from_backend_ready(self):
        self.state.update(requested=False, enabled=False, ready=False, phase="OFF")
        self.reply.update(enabled=True, ready=True)
        self.session["ai_enabled"] = False
        self.restore()
        self.assertFalse(self.fake.auto_reply_button.checked)
        self.assertFalse(self.fake.ai_generation_button.checked)
        self.assertNotIn("监听运行", self.fake.auto_status_label.text)

    def test_pending_candidates_keep_historical_jve_advisory_context(self):
        self.reply["pending_replies"] = {"phase": "READY", "candidate_count": 3}
        self.restore()
        result = self.fake.auto_status_label.text
        self.assertIn("当前 JVE 仅提供建议", result)
        self.assertIn("单页候选缓存 3", result)
        self.assertIn("非全店待回复", result)
        self.assertNotIn("已获平台", result)
        self.assertIn("逐页核对平台待回复", self.fake.auto_reply_button.tooltip)
        self.assertIn("不代表全部待回复", self.fake.auto_reply_button.tooltip)

    def test_pending_read_is_not_presented_as_a_send(self):
        self.reply.update(last_reply_phase="RUNNING", last_reply_reason="READY", draft_available=False)
        for phase in ("READING", "VERIFYING", "ADMITTING", "WAIT_IO"):
            self.reply["pending_replies"] = {"phase": phase, "candidate_count": 3, "io_busy": True}
            self.restore()
            result = self.fake.auto_status_label.text
            self.assertIn("正在核对待回复", result)
            self.assertNotIn("正在发送", result)
            self.assertNotIn("已获平台", result)

    def test_excluded_candidates_are_not_presented_as_waiting_to_send(self):
        self.reply["pending_replies"] = {"phase": "WAIT", "candidate_count": 3,
            "reason": "PDD_PENDING_RUNTIME_NO_ELIGIBLE"}
        self.restore()
        self.assertIn("单页候选缓存 3", self.fake.auto_status_label.text)
        self.assertIn("本轮无可入队候选", self.fake.auto_status_label.text)
        self.reply["pending_replies"]["reason"] = "PDD_PENDING_RUNTIME_ELIGIBILITY_REJECTED"
        self.restore()
        self.assertIn("最近一次筛选未入队", self.fake.auto_status_label.text)
        self.assertNotIn("本轮无可入队候选", self.fake.auto_status_label.text)

    def test_waiting_candidate_count_is_cached_and_not_the_store_backlog(self):
        self.reply["pending_replies"] = {"phase": "WAIT", "candidate_count": 0}
        self.restore()
        self.assertIn("单页候选缓存 0", self.fake.auto_status_label.text)
        self.assertIn("请在拼多多接待页查看待回复", self.fake.auto_status_label.text)
        self.assertIn("非全店待回复", self.fake.auto_status_label.text)
        self.assertIn("状态可能变化", self.fake.auto_status_label.text)
        self.assertNotIn("全部已回复", self.fake.auto_status_label.text)

    def test_pending_unknown_and_invalid_counts_do_not_claim_a_current_count(self):
        self.reply["pending_replies"] = {"phase": "UNVERIFIED", "candidate_count": 3}
        self.restore()
        self.assertIn("待回复状态暂未核实", self.fake.auto_status_label.text)
        self.assertNotIn("待回复候选", self.fake.auto_status_label.text)
        for phase in (None, "OFF", "UNKNOWN", []):
            self.reply["pending_replies"] = {"phase": phase, "candidate_count": 3}
            self.restore()
            self.assertIn("待回复状态暂未核实", self.fake.auto_status_label.text)
            self.assertNotIn("单页候选缓存 3", self.fake.auto_status_label.text)
        for count in (True, "3", -1, 101):
            self.reply["pending_replies"] = {"phase": "READY", "candidate_count": count}
            self.restore()
            self.assertIn("待回复状态暂未核实", self.fake.auto_status_label.text)
            self.assertNotIn("单页候选缓存", self.fake.auto_status_label.text)

    def test_pending_metadata_cannot_restore_a_stopped_store(self):
        self.state.update(requested=False, enabled=False, ready=False, phase="OFF")
        self.reply["pending_replies"] = {"phase": "READY", "candidate_count": 3}
        self.restore()
        self.assertFalse(self.fake.auto_reply_button.checked)
        self.assertNotIn("单页候选缓存", self.fake.auto_status_label.text)

    def test_restore_method_has_no_enable_inspect_or_persistence_calls(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        ui = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "NativeReceptionUI")
        fn = next(n for n in ui.body if isinstance(n, ast.FunctionDef) and n.name == "_restore_pdd_fleet_controls")
        forbidden = {"set_enabled", "enable", "inspect", "prepare", "save", "update_preferences",
                     "bind_verified_identity", "send_text", "send_text_ticket"}
        calls = {n.func.attr for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        self.assertFalse(calls & forbidden)

    def test_storelist_status_uses_fleet_state_not_legacy_backend_details(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        ui = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "NativeReceptionUI")
        fn = next(n for n in ui.body if isinstance(n, ast.FunctionDef) and n.name == "refresh_sessions")
        calls = [n for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                 and n.func.attr == "_fleet_store_text"]
        self.assertTrue(calls)
        for call in calls:
            self.assertEqual(len(call.args), 1)
            self.assertIsInstance(call.args[0], ast.Name)
            self.assertEqual(call.args[0].id, "fleet_state")


class FocusPauseTextContractTests(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.focus = {"last_failure": None, "last_read_checks": {"customer_matches": True,
            "conversation_matches": True, "at_latest": True, "is_unreplied": True}}
        self.runtime = {"last_focus_rejection": "FOCUS_CHANGED"}
        def read_focus(sid):
            self.calls.append(("focus", sid))
            return self.focus
        def read_runtime(sid):
            self.calls.append(("runtime", sid))
            return self.runtime
        self.fake = SimpleNamespace(current_session_id="synthetic-session",
            store_focus=SimpleNamespace(metadata=read_focus),
            store_runtime=SimpleNamespace(metadata=read_runtime))

    def pause_text(self):
        return method("_focus_pause_text")(self.fake)

    def test_read_pause_explains_composer_only_after_identity_checks_pass(self):
        self.focus["last_failure"] = {"phase": "READ", "reason": "LOCAL_REVOKED"}
        self.focus["last_read_result"] = "NORMALIZED"
        checks = self.focus["last_read_checks"]
        checks.update(account_verified=True, shop_matches=True, operator_matches=True,
                      document_matches=True, composer_empty=False, manual_absent=False)
        self.assertIn("无法确认输入框为空且无人编辑", self.pause_text())
        for codes, expected in (
                (["COMPOSER_UNAVAILABLE"], "未读取到回复输入框"),
                (["MANUAL_INPUT_PRESENT"], "检测到回复输入框有内容"),
                (["COMPOSER_UNAVAILABLE", "MANUAL_INPUT_PRESENT"], "无法确认输入框")):
            self.focus["last_read_diagnostics"] = codes
            self.assertIn(expected, self.pause_text())
        checks["conversation_matches"] = False
        self.assertNotIn("无法确认输入框", self.pause_text())

    def test_current_page_pause_requires_matching_blocked_action(self):
        self.focus["last_failure"] = {"reason": "LOCAL_REVOKED", "phase": "ACTION"}
        result = {"status": "BLOCKED", "reason": "FOCUS_CURRENT_PAGE_UNVERIFIED"}
        self.focus["last_action_result"] = result
        self.assertNotIn("接待页未通过会话定位校验", self.pause_text())
        result["invoked"] = False
        self.assertIn("接待页未通过会话定位校验", self.pause_text())
        self.focus["last_failure"]["phase"] = "READ"
        self.assertNotIn("接待页未通过会话定位校验", self.pause_text())

    def test_account_pause_requires_explicit_failed_account_check(self):
        self.runtime["last_focus_rejection"] = "ACCOUNT_UNVERIFIED"
        self.assertNotIn("账号复核", self.pause_text())
        self.focus["last_read_checks"]["account_verified"] = False
        self.assertIn("发送前账号复核未通过", self.pause_text())
        self.focus["last_failure"] = {"reason": "DEADLINE_EXPIRED"}
        self.assertIn("会话复核超时", self.pause_text())

    def test_explicit_original_failure_has_priority_and_does_not_query_runtime(self):
        self.focus["last_read_checks"].update(at_latest=False, is_unreplied=False)
        for reason, expected in (("DEADLINE_EXPIRED", "超时"), ("REQUEST_EXPIRED", "超时"),
                                 ("LOCAL_REVOKED", "已变化"), ("STAMP_CHANGED", "已变化"),
                                 ("CAPTURE_FAILED", "状态核验未通过")):
            self.calls.clear()
            self.focus["last_failure"] = {"reason": reason}
            self.assertIn(expected, self.pause_text())
            self.assertEqual(self.calls, [("focus", "synthetic-session")])

    def test_unknown_explicit_failure_does_not_get_replaced_or_leak_private_text(self):
        self.focus["last_failure"] = {"reason": "synthetic-private-failure"}
        self.focus["last_read_checks"]["at_latest"] = False
        result = self.pause_text()
        self.assertIn("会话复核未通过", result)
        self.assertNotIn("聊天位置", result)
        self.assertNotIn("synthetic-private", result)
        self.assertEqual(self.calls, [("focus", "synthetic-session")])

    def test_explicit_position_false_has_readable_pause_and_no_outbound_claim(self):
        self.focus["last_read_checks"].update(at_latest=False, is_unreplied=False)
        result = self.pause_text()
        self.assertIn("聊天位置待核验", result)
        self.assertIn("已暂停", result)
        self.assertIn("本轮未发送", result)
        self.assertNotIn("已有客服出站", result)

    def test_not_unreplied_alone_does_not_invent_who_or_whether_someone_replied(self):
        self.focus["last_read_checks"]["is_unreplied"] = False
        result = self.pause_text()
        self.assertIn("不满足待回复条件", result)
        self.assertIn("本轮未发送", result)
        for forbidden in ("机器人", "人工已回复", "平台已回复", "客服出站", "买家已收到"):
            self.assertNotIn(forbidden, result)

    def test_customer_or_conversation_mismatch_precedes_derivative_position_flags(self):
        self.focus["last_read_checks"].update(customer_matches=False, conversation_matches=False,
                                               at_latest=False, is_unreplied=False)
        self.assertIn("当前客户与待回复客户不一致", self.pause_text())
        self.focus["last_read_checks"]["customer_matches"] = True
        self.assertIn("当前会话与待回复会话不一致", self.pause_text())

    def test_missing_checks_unknown_runtime_or_nonboolean_values_use_generic_fallback(self):
        for checks in (None, {}, [], {"at_latest": 0}, {"at_latest": "false"},
                       {"is_unreplied": 0}, {"customer_matches": None},
                       {"conversation_matches": "false"}):
            self.focus["last_read_checks"] = checks
            self.assertIn("会话复核未通过", self.pause_text())
        self.focus["last_read_checks"] = {"at_latest": False}
        for runtime in ({}, None, [], {"last_focus_rejection": "FOCUS_UNVERIFIED"},
                        {"last_focus_rejection": "synthetic-private-rejection"}):
            self.runtime = runtime
            result = self.pause_text()
            self.assertIn("会话复核未通过", result)
            self.assertNotIn("synthetic-private", result)

    def test_unavailable_metadata_is_generic_and_readonly(self):
        before_focus, before_runtime = copy.deepcopy(self.focus), copy.deepcopy(self.runtime)
        self.pause_text()
        self.assertEqual(self.focus, before_focus)
        self.assertEqual(self.runtime, before_runtime)
        def failed(sid):
            raise RuntimeError("synthetic-private-error")
        self.fake.store_focus.metadata = failed
        self.assertIn("会话复核未通过", self.pause_text())
        self.fake.store_focus = None
        self.fake.store_runtime = None
        self.assertIn("会话复核未通过", self.pause_text())

    def test_focus_wording_only_reads_metadata_without_switch_or_send_calls(self):
        tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
        ui = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "NativeReceptionUI")
        fn = next(n for n in ui.body if isinstance(n, ast.FunctionDef) and n.name == "_focus_pause_text")
        calls = {n.func.attr for n in ast.walk(fn) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
        self.assertFalse(calls & {"set_enabled", "enable", "pause", "set_reply_policy", "inspect",
                                 "send_text", "send_text_ticket", "runJavaScript", "prepare"})


if __name__ == "__main__":
    unittest.main()
