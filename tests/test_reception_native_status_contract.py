"""Exercise native status wording without importing Qt, the UI or the DB."""
import ast
import copy
from pathlib import Path
import unittest


_SOURCE = Path(__file__).resolve().parents[1] / "ui" / "native_reception.py"


def _native_method(name):
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"), filename=str(_SOURCE))
    native = next(node for node in tree.body
                  if isinstance(node, ast.ClassDef) and node.name == "NativeReceptionUI")
    return next(node for node in native.body
                if isinstance(node, ast.FunctionDef) and node.name == name)


def _status_text(state, reply_state=None):
    # Keep the actual helper and its class lookup while omitting Qt bases and
    # unrelated UI methods. Both static methods come from the current source.
    methods = [copy.deepcopy(_native_method(name)) for name in
               ("_fleet_terminal_unknown", "_fleet_store_text")]
    native = ast.ClassDef(name="NativeReceptionUI", bases=[], keywords=[],
                          body=methods, decorator_list=[])
    module = ast.fix_missing_locations(ast.Module(body=[native], type_ignores=[]))
    scope = {}
    exec(compile(module, str(_SOURCE), "exec"), scope)
    return scope["NativeReceptionUI"]._fleet_store_text(state, reply_state)


def _attribute_path(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return _attribute_path(node.value) + "." + node.attr
    return ""


class NativeReceptionStatusContractTests(unittest.TestCase):
    def test_controller_pause_reason_is_visible_without_masking_delivery_warning(self):
        state = {"phase": "PAUSED", "reason": "CONTROLLER_PAUSED"}
        self.assertIn("接待控制器已暂停", _status_text(state))
        self.assertIn("避免重复发送", _status_text(dict(state, unverified_dispatch=True)))

    def test_live_identity_blocker_names_current_login(self):
        state = {"phase": "BLOCKED", "reason": "LIVE_IDENTITY_UNVERIFIED"}
        self.assertIn("当前页面的登录身份未通过核验", _status_text(state))
        self.assertIn("避免重复发送", _status_text(dict(state, stop_unverified=True)))

    def test_login_required_describes_waiting_without_assuming_expiration(self):
        state = {"phase": "BLOCKED", "reason": "LOGIN_REQUIRED"}
        self.assertIn("等待平台登录核验", _status_text(state))
        self.assertNotIn("过期", _status_text(state))

    def test_partial_reply_snapshot_does_not_borrow_previous_confirmation(self):
        state = {'phase': 'RUNNING', 'enabled': True, 'ready': True,
                 'last_reply_phase': 'CONFIRMED', 'last_reply_reason': 'SERVER_HISTORY_CONFIRMED'}
        for reply in ({'last_reply_phase': 'CONFIRMED'},
                      {'last_reply_reason': 'SERVER_HISTORY_CONFIRMED'},
                      {'last_reply_phase': 'CONFIRMED', 'last_reply_reason': None}):
            with self.subTest(reply=reply):
                text = _status_text(state, reply)
                self.assertIn('回复详情待核验', text)
                self.assertNotIn('已获平台历史确认', text)
                self.assertIn('等待平台回执', _status_text(dict(state, dispatch_pending=True), reply))
        self.assertIn('待核验', _status_text(state, {'last_reply_phase': 'SENT_UNVERIFIED'}))
        self.assertIn('已获平台历史确认', _status_text(
            {'phase': 'RUNNING', 'enabled': True, 'ready': True},
            {'last_reply_phase': 'CONFIRMED', 'last_reply_reason': 'SERVER_HISTORY_CONFIRMED'}))

    def test_conflicting_reply_snapshots_are_not_reported_as_confirmation(self):
        state = {'phase': 'RUNNING', 'enabled': True, 'ready': True,
                 'last_reply_phase': 'HELD', 'last_reply_reason': 'policy_rejected'}
        reply = {'last_reply_phase': 'CONFIRMED', 'last_reply_reason': 'SERVER_HISTORY_CONFIRMED'}
        text = _status_text(state, reply)
        self.assertIn('回复状态来源不一致', text)
        self.assertNotIn('已获平台历史确认', text)
        self.assertIn('等待平台回执', _status_text(dict(state, dispatch_pending=True), reply))
        self.assertIn('已获平台历史确认', _status_text(
            dict(state, last_reply_phase='CONFIRMED', last_reply_reason='SERVER_HISTORY_CONFIRMED'), reply))
        self.assertIn('未自动发送', _status_text(state, {}))

    def test_reply_snapshot_cannot_erase_fleet_inflight_or_unverified(self):
        state = {'phase': 'RUNNING', 'enabled': True, 'ready': True, 'in_flight': True}
        stale_reply = {'in_flight': False, 'last_reply_phase': 'CONFIRMED',
                       'last_reply_reason': 'SERVER_HISTORY_CONFIRMED'}
        text = _status_text(state, stale_reply)
        self.assertIn('消息处理', text)
        self.assertNotIn('已获平台历史确认', text)
        text = _status_text(dict(state, in_flight=False), {'in_flight': True})
        self.assertIn('消息处理', text)
        text = _status_text(dict(state, in_flight='invalid'), stale_reply)
        self.assertIn('状态待核验', text)
        state.update(in_flight=False, last_reply_phase='SENT_UNVERIFIED')
        text = _status_text(state, stale_reply)
        self.assertIn('待核验', text)
        self.assertNotIn('已获平台历史确认', text)

    def assert_unknown(self, state):
        text = _status_text(state)
        self.assertIn("待核验", text)
        self.assertIn("核对平台，避免重复发送", text)
        self.assertNotIn("可开启", text)
        self.assertNotIn("运行中", text)

    def test_unknown_phase_takes_priority_over_source_checking(self):
        self.assert_unknown({"phase": "STOP_UNVERIFIED", "enabled": False,
                             "ready": False, "preflight_phase": "CHECKING"})

    def test_unknown_stop_flag_takes_priority_over_checked_source(self):
        self.assert_unknown({"phase": "OFF", "stop_unverified": True,
                             "enabled": False, "preflight_phase": "CHECKED", "preflight_ready": True})

    def test_unknown_dispatch_flag_takes_priority_over_cached_enabled_and_ready(self):
        self.assert_unknown({"phase": "RUNNING", "enabled": True, "ready": True,
                             "unverified_dispatch": True})

    def test_send_unverified_phase_takes_priority_over_cached_enabled_and_ready(self):
        self.assert_unknown({"phase": "SEND_UNVERIFIED", "enabled": True, "ready": True})

    def test_unknown_failure_reason_takes_priority_over_preflight_failure(self):
        for reason in ("STOP_UNVERIFIED", "DELIVERY_UNVERIFIED"):
            with self.subTest(reason=reason):
                self.assert_unknown({"phase": "BLOCKED", "reason": reason, "enabled": False,
                                     "preflight_phase": "FAILED", "preflight_reason": "PREFLIGHT_FAILED"})

    def test_unknown_preflight_reason_is_not_rewritten_as_an_ordinary_block(self):
        self.assert_unknown({"phase": "OFF", "enabled": False, "preflight_phase": "FAILED",
                             "preflight_reason": "STOP_UNVERIFIED", "preflight_ready": False})

    def test_checked_source_is_distinct_from_running_reception(self):
        checked = _status_text({"phase": "OFF", "enabled": False, "ready": False,
                                "preflight_phase": "CHECKED", "preflight_ready": True})
        running = _status_text({"phase": "RUNNING", "enabled": True, "ready": True,
                                "unverified_dispatch": False, "stop_unverified": False})
        self.assertIn("可开启", checked)
        self.assertNotIn("运行中", checked)
        self.assertIn("运行中", running)

    def test_non_running_phase_overrides_stale_enabled_and_ready_flags(self):
        for phase in ("PAUSED", "BLOCKED", "PREPARING", "STARTING", "OFF", "STOPPING"):
            with self.subTest(phase=phase):
                status = _status_text({"phase": phase, "reason": "SOURCE_OR_PAGE_NOT_READY",
                                       "enabled": True, "ready": True})
                self.assertNotIn("运行中", status)

    def test_stopped_report_is_written_before_another_instance_can_take_the_host_lock(self):
        method = _native_method("dispose")
        calls = {_attribute_path(node.func): node.lineno for node in ast.walk(method)
                 if isinstance(node, ast.Call)}
        self.assertLess(calls["self.status_reporter.stop"], calls["self._host_lock.unlock"])
        closed = next(node.lineno for node in ast.walk(method)
                      if isinstance(node, ast.Assign)
                      and any(_attribute_path(target) == "self._resources_disposed" for target in node.targets)
                      and isinstance(node.value, ast.Constant) and node.value.value is True)
        self.assertLess(closed, calls["self.status_reporter.stop"])
        self.assertLess(calls["browser.dispose"], calls["self.status_reporter.stop"])


if __name__ == "__main__":
    unittest.main()
