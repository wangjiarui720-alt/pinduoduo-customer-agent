"""Pure AST tests for diagnostic preservation; no Qt/DB/page is imported."""
import ast
import copy
from dataclasses import dataclass, field
from pathlib import Path
from types import MethodType, SimpleNamespace as NS
import unittest

from core.reception_store_dispatch import StoreFocusAnswer, StoreFocusFailure


_SOURCE = Path(__file__).resolve().parents[1] / "ui" / "reception_store_runtime.py"


def _contracts():
    tree = ast.parse(_SOURCE.read_text(encoding="utf-8"), filename=str(_SOURCE))
    owner = next(node for node in tree.body
                 if isinstance(node, ast.ClassDef) and node.name == "StoreReceptionRuntime")
    nodes = [node for node in tree.body if
             isinstance(node, ast.ClassDef) and node.name == "_Run" or
             isinstance(node, ast.Assign) and any(isinstance(target, ast.Name)
                and target.id == "FOCUS_REJECTION_REASONS" for target in node.targets)]
    nodes += [node for node in owner.body if isinstance(node, ast.FunctionDef)
              and node.name in {"_focused", "_pause", "metadata", "_focus_backoff"}]
    scope = {"dataclass": dataclass, "field": field, "StoreFocusFailure": StoreFocusFailure,
             "StoreFocusAnswer": StoreFocusAnswer,
             "__name__": __name__, "SDK_DELIVERY_CONTRACT": "sdk",
             "CDP_DELIVERY_CONTRACT": "text", "CDP_BINARY_DELIVERY_CONTRACT": "binary",
             "CDP_DUAL_DELIVERY_CONTRACT": "dual", "PDD_NATIVE_DELIVERY_CONTRACT": "pdd",
             # The extracted functions trace to temp files through this helper.
             # This harness stays pure (no Qt/DB/page), so it gets a no-op.
             "store_trace": lambda *args, **kwargs: None}
    exec(compile(ast.Module(body=copy.deepcopy(nodes), type_ignores=[]), str(_SOURCE), "exec"), scope)
    return scope


class Scheduler:
    def __init__(self, reason="FOCUS_CHANGED", *, paused=True, ticket=None):
        self.state = {"status": "PAUSED" if paused else "READY", "reason": reason,
                      "queued": 1, "in_flight": False}
        self.ticket = ticket
        self.handoffs = 0
    def focus_complete(self, request, proof):
        return self.ticket
    def metadata(self, scope):
        return dict(self.state)
    def pause(self, scope, reason):
        self.state.update(status="PAUSED", reason=reason, queued=0)
    def handoff(self, ticket, controller):
        self.handoffs += 1
        return NS(status="DELEGATED", reason="EXISTING_CONTROLLER_OWNS_REPLY")


class FocusRejectionDiagnosticTests(unittest.TestCase):
    def setUp(self):
        self.contract = _contracts()
        self.request = NS(event=NS(message=NS(buyer_id="fake-buyer", conversation_id="fake-conversation")))
        self.proof = object()
        self.run = self.contract["_Run"]("fake-session", object(), 1, object(), ("", "cohort"),
                                         phase="RUNNING", reason="FOCUS_PENDING", source_started=True,
                                         focus=self.request)
        self.scheduler = Scheduler()
        self.revoked = []
        self.runtime = NS(_runs={self.run.sid: self.run}, scheduler=self.scheduler,
            _assert_ui=lambda: None, _recheck=lambda _: True, _pausing=set(),
            _current=lambda run: self.runtime._runs.get(run.sid) is run and run.enabled,
            _focus_enabled=lambda *_: None, _publish=lambda _: None,
            source=NS(stop=lambda *_: None), controller=NS(
                set_enabled=lambda *_: None, _revoke_pilot=self.revoked.append),
            focus_adapter=NS(cancel=lambda *_: None))
        self.runtime._pause = MethodType(self.contract["_pause"], self.runtime)
        self.runtime.metadata = MethodType(self.contract["metadata"], self.runtime)
        self.runtime.clock = lambda: 0.0
        self.runtime._focus_backoff = MethodType(self.contract["_focus_backoff"], self.runtime)

    def focused(self):
        self.contract["_focused"](self.runtime, self.run, self.request, self.proof)

    def test_every_fixed_focus_reason_survives_cleanup_scheduler_overwrite(self):
        for reason in self.contract["FOCUS_REJECTION_REASONS"] - {"FOCUS_REJECTION_UNREPORTED"}:
            with self.subTest(reason=reason):
                self.setUp()
                self.scheduler.state["reason"] = reason
                self.focused()
                self.assertFalse(self.run.enabled)
                self.assertEqual(self.run.reason, "FOCUS_RECHECK_REJECTED")
                self.assertEqual(self.scheduler.state["reason"], "EXPLICIT_PAUSE")
                self.assertEqual(self.runtime.metadata(self.run.sid)["last_focus_rejection"], reason)
                self.assertEqual(self.scheduler.handoffs, 0)
                self.assertEqual(self.revoked, [self.run.sid])

    def test_cleanup_reentry_and_late_callback_cannot_overwrite_first_cause(self):
        self.runtime.source.stop = lambda *_: self.runtime._pause(self.run, "SOURCE_NOT_READY")
        self.focused()
        self.scheduler.state["reason"] = "ACCOUNT_UNVERIFIED"
        self.runtime._pause(self.run, "EXPLICIT_PAUSE")
        self.focused()
        self.assertEqual(self.run.last_focus_rejection, "FOCUS_CHANGED")
        self.assertEqual(self.run.reason, "FOCUS_RECHECK_REJECTED")
        self.assertEqual(self.revoked, [self.run.sid])

    def test_existing_first_cause_is_not_replaced(self):
        self.run.last_focus_rejection = "MANUAL_INTERVENTION"
        self.focused()
        self.assertEqual(self.runtime.metadata(self.run.sid)["last_focus_rejection"], "MANUAL_INTERVENTION")

    def test_unknown_or_private_scheduler_reason_becomes_fixed_fallback(self):
        for reason in ("PRIVATE_CUSTOMER_123", ["not-a-code"], None):
            with self.subTest(reason=reason):
                self.setUp()
                self.scheduler.state["reason"] = reason
                self.focused()
                self.assertEqual(self.run.last_focus_rejection, "FOCUS_REJECTION_UNREPORTED")
                self.assertNotIn("PRIVATE_CUSTOMER", repr(self.runtime.metadata(self.run.sid)))

    def test_new_explicit_run_defaults_to_no_previous_rejection(self):
        self.focused()
        fresh = self.contract["_Run"](self.run.sid, object(), 2, object(), ("", "cohort"))
        self.runtime._runs[self.run.sid] = fresh
        self.assertIsNone(self.runtime.metadata(self.run.sid)["last_focus_rejection"])
        self.assertEqual(self.run.last_focus_rejection, "FOCUS_CHANGED")

    def test_missing_run_and_old_injected_run_have_none_default(self):
        self.assertIsNone(self.runtime.metadata("missing")["last_focus_rejection"])
        old = NS(**{key: value for key, value in vars(self.run).items()
                    if key != "last_focus_rejection"})
        self.runtime._runs[self.run.sid] = old
        self.assertIsNone(self.runtime.metadata(self.run.sid)["last_focus_rejection"])

    def test_superseded_focus_stays_unpaused_and_is_not_recorded_as_rejection(self):
        self.scheduler.state.update(status="READY", reason="FOCUS_SUPERSEDED")
        self.focused()
        self.assertTrue(self.run.enabled)
        self.assertEqual(self.run.reason, "FOCUS_SUPERSEDED_OR_REJECTED")
        self.assertIsNone(self.run.last_focus_rejection)

    def test_accepted_focus_preserves_handoff_and_has_no_rejection(self):
        self.scheduler.ticket = object()
        self.scheduler.state.update(status="READY", reason="READY")
        self.focused()
        self.assertTrue(self.run.enabled)
        self.assertEqual(self.run.reason, "EXISTING_CONTROLLER_OWNS_REPLY")
        self.assertEqual(self.scheduler.handoffs, 1)
        self.assertIsNone(self.run.last_focus_rejection)


if __name__ == "__main__":
    unittest.main()
