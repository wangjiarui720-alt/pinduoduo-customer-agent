"""Independent pure callback-revocation review; no Qt/client/DB/network."""
import ast
import copy
from pathlib import Path
from types import MethodType, SimpleNamespace as NS
import unittest
from unittest.mock import ANY, patch

from core.reception_store_dispatch import StoreDispatchOutcome, StoreMessageRef, StorePendingCandidate
from tests.test_reception_pending import FakeRuntime, result, scope
from ui.reception_pending import PendingReplyScanner


ROOT = Path(__file__).resolve().parents[1]


def runtime_method(name):
    tree = ast.parse((ROOT / "ui/reception_store_runtime.py").read_text("utf-8"))
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "StoreReceptionRuntime")
    function = copy.deepcopy(next(node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name == name))
    values = {}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[function], type_ignores=[])), "<runtime-review>", "exec"), values)
    return values[name]


class PendingLifecycleReviewTests(unittest.TestCase):
    def setUp(self):
        self.runtime = FakeRuntime()
        self.scanner = PendingReplyScanner(self.runtime, clock=lambda: self.runtime.now)
        self.sid = scope().session_id
        mocked = patch("ui.reception_pending.build_pending_script", return_value="PURE_READ_ONLY_FIXTURE")
        self.build_mock = mocked.start()
        self.addCleanup(mocked.stop)

    def callback(self):
        previous_count = len(self.runtime.callbacks)
        self.scanner.tick()
        self.assertEqual(len(self.runtime.callbacks), previous_count + 1)
        return self.runtime.callbacks[-1]

    def test_context_callback_disposal_cannot_write_late_read_state(self):
        callback = self.callback()
        stopped = []
        def dispose():
            self.scanner.dispose()
            stopped.append(self.scanner.metadata(self.sid))
        self.runtime.context_hook = dispose
        callback(result("fixture-message"))
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata(self.sid), stopped[-1])

    def test_last_admission_pause_or_disposal_cannot_publish_ready(self):
        for mode in ("pause", "dispose"):
            with self.subTest(mode=mode):
                runtime = FakeRuntime()
                scanner = PendingReplyScanner(runtime, clock=lambda: runtime.now)
                scanner.tick()
                stopped = []
                def stop():
                    runtime.run.enabled = False
                    if mode == "dispose":
                        scanner.dispose()
                    stopped.append(scanner.metadata(self.sid))
                runtime.admit_hook = stop
                raw = result("fixture-message")
                raw.update(next_cursor=32, scanned_count=32, total_count=128)
                runtime.callbacks[-1](raw)
                self.assertEqual(len(runtime.accepted), 1)
                self.assertNotEqual(scanner.metadata(self.sid)["phase"], "READY")
                self.assertNotEqual(scanner._cursors.get(self.sid), 32)
                if mode == "dispose":
                    self.assertEqual(scanner.metadata(self.sid), stopped[-1])

    def test_dispose_during_tick_context_read_cannot_create_new_read_state(self):
        stopped = []
        def dispose():
            self.scanner.dispose()
            stopped.append(self.scanner.metadata(self.sid))
        self.runtime.context_hook = dispose
        self.scanner.tick()
        self.assertEqual(self.runtime.scripts, [])
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata(self.sid), stopped[-1])
        self.assertEqual(self.scanner._pending, {})

    def test_runtime_cannot_forward_old_candidate_after_context_replaces_run(self):
        current_scope = scope()
        old_token, new_token = object(), object()
        old = NS(scope=current_scope, generation=1, token=old_token, enabled=True, held=(None, object()))
        new = NS(scope=current_scope, generation=2, token=new_token, enabled=True, held=(None, object()))
        forwarded = []
        runtime = NS(current=old)
        runtime._source_run = lambda _sid, token: old if token is old_token and old.enabled and runtime.current is old else None
        def context(_sid):
            old.enabled = False
            runtime.current = new
            return new.scope, new.generation, new.token, new.held[1]
        runtime.pending_context = context
        runtime._current = lambda run, token=None: runtime.current is run and run.enabled and (token is None or run.token is token)
        runtime.scheduler = NS(observe_pending=lambda candidate: (forwarded.append(candidate), StoreDispatchOutcome("QUEUED", "FIXTURE"))[1])
        runtime._pause = lambda *_: None
        runtime._publish = lambda *_: None
        candidate = StorePendingCandidate(current_scope, 1, StoreMessageRef("fixture-buyer", "fixture-conv", "fixture-message"), 10.,
            account_verified=True, message_identity_verified=True, association_verified=True, direction_verified=True,
            generation_verified=True, latest_incoming_verified=True, pending_reply_verified=True, observation_complete=True)
        outcome = MethodType(runtime_method("submit_pending"), runtime)(self.sid, old_token, candidate)
        self.assertEqual(forwarded, [])
        self.assertEqual(outcome.status, "REJECTED")

    def test_runtime_tick_stops_if_the_scanner_synchronously_disposes_it(self):
        expired = []
        runtime = NS(_disposed=False, _runs={}, _cursor=0, _assert_ui=lambda: None,
            scheduler=NS(expire=lambda: expired.append(True)))
        runtime.pending_scanner = NS(tick=lambda: setattr(runtime, "_disposed", True))
        MethodType(runtime_method("tick"), runtime)()
        self.assertEqual(expired, [])

    def test_read_mixing_benign_and_fatal_diagnostics_rejects_the_entire_tail_page(self):
        for fatal in ("PENDING_ACCOUNT_UNVERIFIED", "PENDING_CACHE_NOT_READY", "PENDING_STATE_CHANGED",
            "PENDING_BUDGET_EXCEEDED", "PENDING_BATCH_LIMIT"):
            with self.subTest(fatal=fatal):
                runtime = FakeRuntime()
                scanner = PendingReplyScanner(runtime, clock=lambda: runtime.now)
                scanner.tick()
                head = result()
                head.update(next_cursor=32, scanned_count=32, total_count=128)
                runtime.callbacks[-1](head)
                self.assertEqual(scanner._cursors[self.sid], 32)
                runtime.now += scanner.interval
                scanner.tick()
                self.assertEqual(len(runtime.callbacks), 2)
                tail = result("fixture-tail-one", "fixture-tail-two")
                tail.update(next_cursor=64, scanned_count=32, total_count=128,
                    diagnostics=["PENDING_LATEST_UNVERIFIED", fatal])
                runtime.callbacks[-1](tail)
                self.assertEqual(runtime.accepted, [])
                self.assertEqual(scanner._cursors[self.sid], 32)
                self.assertEqual(scanner.metadata(self.sid)["phase"], "UNVERIFIED")

    def test_old_callback_cannot_advance_a_new_run_pagination_cursor(self):
        head_callback = self.callback()
        head = result()
        head.update(next_cursor=32, scanned_count=32, total_count=128)
        head_callback(head)
        self.assertEqual(self.scanner._cursors[self.sid], 32)
        self.runtime.now += self.scanner.interval
        old_callback = self.callback()
        self.runtime.context = (self.runtime.context[0], 2, object(), self.runtime.page)
        self.runtime.now += 1.0
        fresh_callback = self.callback()
        self.build_mock.assert_called_with(self.runtime.context[0], cursor=32, history_offset=ANY)
        self.assertEqual(self.scanner._cursors[self.sid], 32)
        old = result("fixture-old-run")
        old.update(next_cursor=99, scanned_count=32, total_count=128)
        old_callback(old)
        self.assertEqual(self.scanner._cursors[self.sid], 32)
        self.assertEqual(self.runtime.accepted, [])
        self.assertEqual(self.scanner.metadata(self.sid)["phase"], "READING")
        fresh = result("fixture-fresh-run")
        fresh.update(next_cursor=64, scanned_count=32, total_count=128)
        fresh_callback(fresh)
        self.assertEqual(self.scanner._cursors[self.sid], 64)
        self.assertEqual([candidate.message.message_id for candidate in self.runtime.accepted], ["fixture-fresh-run"])


if __name__ == "__main__":
    unittest.main()
