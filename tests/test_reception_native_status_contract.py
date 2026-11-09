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


def _status_text(state):
    # Keep the actual helper and its class lookup while omitting Qt bases and
    # unrelated UI methods. Both static methods come from the current source.
    methods = [copy.deepcopy(_native_method(name)) for name in
               ("_fleet_terminal_unknown", "_fleet_store_text")]
    native = ast.ClassDef(name="NativeReceptionUI", bases=[], keywords=[],
                          body=methods, decorator_list=[])
    module = ast.fix_missing_locations(ast.Module(body=[native], type_ignores=[]))
    scope = {}
    exec(compile(module, str(_SOURCE), "exec"), scope)
    return scope["NativeReceptionUI"]._fleet_store_text(state)


def _attribute_path(node):
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return _attribute_path(node.value) + "." + node.attr
    return ""


class NativeReceptionStatusContractTests(unittest.TestCase):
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
