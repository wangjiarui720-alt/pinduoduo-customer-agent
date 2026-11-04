"""Owner differences are fixed local diagnostics, never a new ownership proof."""
import ast
import copy
import json
import math
from pathlib import Path
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[1]
PATH = ROOT / "ui/reception_cdp_ingress.py"
tree = ast.parse(PATH.read_text("utf-8"))
assignments = {"CONTEXT_RETIRE_REASONS", "_CONTEXT_RETIRE_FLAGS", "OWNER_COMPARISON_STAGES", "_OWNER_COMPARISON_FLAGS"}
functions = {"project_context_retire", "project_owner_comparison"}
methods = {"_account_received", "_account_request_timeout", "_prepare_owner_comparison", "_record_context_retirement",
           "_retire", "last_owner_comparison", "last_context_retire", "metadata", "_same",
           "_binary_proof_failure_reason", "_mark_business_connection_healthy"}
owner = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "OwnedPageCdpObserver")
cls = ast.ClassDef(name="OwnedPageCdpObserver", bases=[], keywords=[], decorator_list=[], body=[n for n in owner.body
    if isinstance(n, ast.FunctionDef) and n.name in methods])
nodes = [n for n in tree.body if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id in assignments for t in n.targets)
         or isinstance(n, ast.FunctionDef) and n.name in functions]
space = {"math": math}
exec(compile(ast.fix_missing_locations(ast.Module(body=copy.deepcopy(nodes + [cls]), type_ignores=[])), str(PATH), "exec"), space)
Base = space["OwnedPageCdpObserver"]
bootpath = ROOT / "ui/reception_cdp_bootstrap.py"
boot = next(n for n in ast.parse(bootpath.read_text("utf-8")).body if isinstance(n, ast.ClassDef) and n.name == "PreloadedOwnedPageCdpObserver")
child = ast.ClassDef(name="PreloadedOwnedPageCdpObserver", bases=[ast.Name(id="OwnedPageCdpObserver", ctx=ast.Load())],
    keywords=[], decorator_list=[], body=[n for n in boot.body if isinstance(n, ast.FunctionDef) and n.name in {"_account_received", "_same"}])
exec(compile(ast.fix_missing_locations(ast.Module(body=[child], type_ignores=[])), str(bootpath), "exec"), space)
Child = space["PreloadedOwnedPageCdpObserver"]


def forbidden(*args, **kwargs):
    raise AssertionError("diagnostic attempted an extra ownership/clock/registry/JS read")


class Case:
    def __init__(self, child=False):
        self.o = (Child if child else Base)()
        o = self.o
        self.held = (object(), object(), object(), 1, ("PRIVATE_SHOP", "PRIVATE_USER"),
                     "PRIVATE_URL", "PRIVATE_ENDPOINT", "PRIVATE_TARGET")
        self.current = self.held
        o._owner_epoch, o._document_epoch = "owner", "document"
        self.context = self.context_for(self.held)
        self.token = object()
        self.pending = (self.token, self.held, 100.0, self.context, ())
        o._pending, o._context, o._disposed, o.timeout = self.pending, self.context, False, 5.0
        o._binary_batch_proof, o._retain_binary_payload = None, False
        o._retire_owner_comparison = o._last_owner_comparison = None
        o._context_retire_sequence, o._last_context_retire = 0, None
        o._reason, o._attempts, o._observations, o._reasons, o._last_core = "OBSERVING", 1, 0, {}, {}
        o._publish = lambda reason: setattr(o, "_reason", reason)
        self.owned_reads, self.clock_reads = 0, 0
        def owned():
            self.owned_reads += 1
            return self.current
        def clock():
            self.clock_reads += 1
            return 101.0
        o._owned, o.clock = owned, clock
        o._normal_login_transport = False
        o._account_bound = True
        o._discard_initial_wait = lambda _: False
        o._mark_business_connection_healthy = lambda *_: False
        o.host, o.sid = NS(page_states={"synthetic": ("ready", "ready")}), "synthetic"
        o._drain = forbidden
    @staticmethod
    def context_for(owned):
        lease = NS(owner_epoch="owner", document_epoch="document")
        core = NS(lease=lease, page=NS(owner_epoch="owner", document_epoch="document"), metadata=lambda: {})
        core.disconnect = lambda: setattr(core, "lease", None)
        return {"owned": owned, "lease": lease, "core": core,
                "socket": NS(close=lambda: None, deleteLater=lambda: None)}
    def receive(self):
        self.o._account_received(self.token, {"account_identity_verified": True, "binding_matches": True, "document_ready": True})


class OwnerComparisonTests(unittest.TestCase):
    def test_base_owned_mismatch_records_exact_host_epoch_diff_and_same_retire_sequence(self):
        c = Case()
        c.current = (*c.held[:3], 2, *c.held[4:])
        c.receive()
        row = c.o.last_owner_comparison()
        self.assertEqual(row["stage"], "ACCOUNT_OWNED_COMPARE")
        self.assertEqual(row["retire_sequence"], c.o.last_context_retire()["retire_sequence"])
        self.assertIs(row["host_identity_epoch_same"], False)
        self.assertIs(row["browser_same"], True)
        self.assertIs(row["binding_same"], True)
        self.assertIs(row["pending_token_current"], True)
        self.assertIsNone(row["controller_epoch_same"])
        self.assertEqual((c.owned_reads, c.clock_reads), (1, 1))
        self.assertFalse(c.o.last_context_retire()["pending_present"])

    def test_bootstrap_compares_existing_local_stamp_without_new_reads(self):
        c = Case(child=True)
        c.current = (*c.held[:5], "PRIVATE_NEW_URL", *c.held[6:])
        c.receive()
        row = c.o.last_owner_comparison()
        self.assertEqual(row["stage"], "BOOTSTRAP_ACCOUNT_COMPARE")
        self.assertIs(row["url_same"], False)
        self.assertIs(row["host_identity_epoch_same"], True)
        self.assertIs(row["context_same"], True)
        self.assertEqual((c.owned_reads, c.clock_reads), (1, 1))

    def test_each_local_owned_field_is_compared_without_exporting_its_value(self):
        mapping = {0: "browser_same", 1: "page_same", 2: "profile_same", 3: "host_identity_epoch_same",
                   4: "binding_same", 5: "url_same", 6: "endpoint_same", 7: "target_same"}
        for index, flag in mapping.items():
            with self.subTest(flag=flag):
                c = Case()
                values = list(c.held)
                values[index] = object() if index < 3 else 2 if index == 3 else ("OTHER", "OTHER") if index == 4 else "OTHER"
                c.current = tuple(values)
                c.receive()
                self.assertIs(c.o.last_owner_comparison()[flag], False)
                self.assertNotIn("PRIVATE", json.dumps(c.o.last_owner_comparison()))

    def test_context_replacement_binds_to_actual_retired_context_not_pending_old_one(self):
        c = Case()
        replacement = c.context_for(c.held)
        def changed():
            c.owned_reads += 1
            c.o._context = replacement
            return c.held
        c.o._owned = changed
        c.receive()
        self.assertEqual(c.o.last_owner_comparison()["stage"], "ACCOUNT_CONTEXT_COMPARE")
        self.assertIs(c.o.last_owner_comparison()["context_same"], False)
        self.assertEqual(c.o.last_owner_comparison()["retire_sequence"], 1)

    def test_staged_different_context_or_reason_never_attaches_to_retirement(self):
        for mode in ("context", "reason"):
            c = Case()
            c.o._prepare_owner_comparison(c.context, "ACCOUNT_OWNED_COMPARE", "STALE_ACCOUNT_CHECK",
                c.held, c.current, context_same=True, token_current=True)
            if mode == "context": c.o._context = c.context_for(c.held)
            c.o._retire("SOCKET_ERROR" if mode == "reason" else "STALE_ACCOUNT_CHECK")
            self.assertIsNone(c.o.last_owner_comparison())

    def test_cleanup_and_status_never_replace_frozen_first_comparison(self):
        c = Case(); c.current = (*c.held[:3], 2, *c.held[4:]); c.receive()
        expected = c.o.last_owner_comparison()
        c.o._publish("NETWORK_OBSERVING")
        c.o._retire("DISPOSED")
        self.assertEqual(c.o.last_owner_comparison(), expected)
        c.o._context = c.context_for(c.held)
        c.o._retire("DISPOSED")
        self.assertEqual(c.o.last_context_retire()["retire_sequence"], 2)
        self.assertEqual(c.o.last_owner_comparison(), expected)

    def test_metadata_and_projection_copy_without_any_new_reads(self):
        c = Case(); c.current = (*c.held[:3], 2, *c.held[4:]); c.receive()
        c.o._owned = c.o.clock = forbidden
        c.o.host = NS(registry=NS(get=forbidden))
        first = c.o.metadata()["last_owner_comparison"]
        first["browser_same"] = False
        self.assertIs(c.o.last_owner_comparison()["browser_same"], True)
        self.assertNotIn("PRIVATE", json.dumps(c.o.metadata()))

    def test_projection_rejects_unknown_fields_truthy_booleans_stages_and_unsupported_controller_claim(self):
        c = Case(); c.current = (*c.held[:3], 2, *c.held[4:]); c.receive()
        row = c.o.last_owner_comparison()
        for changes in ({"stage": "PRIVATE_STAGE"}, {"reason": "PRIVATE_REASON"}, {"retire_sequence": True},
                        {"retire_sequence": 0}, {"retire_sequence": 1000000001}, {"schema_version": True},
                        {"browser_same": 1}, {"browser_same": "true"}, {"controller_epoch_same": True},
                        {"PRIVATE_KEY": "PRIVATE_VALUE"}):
            self.assertIsNone(space["project_owner_comparison"]({**row, **changes}))
        missing = dict(row); del missing["stage"]
        self.assertIsNone(space["project_owner_comparison"](missing))

    def test_missing_owned_is_present_false_and_diffs_unknown_without_guessing(self):
        c = Case(); c.current = None; c.receive()
        row = c.o.last_owner_comparison()
        self.assertIs(row["current_owned_present"], False)
        self.assertIs(row["current_shape_valid"], False)
        self.assertIsNone(row["host_identity_epoch_same"])
        self.assertIsNone(row["binding_same"])
    def test_binary_stage_uses_existing_helper_locals_without_diagnostic_io(self):
        for stage in ("BINARY_BEFORE_EMIT", "BINARY_AFTER_EMIT"):
            with self.subTest(stage=stage):
                c = Case()
                c.o._pending = None
                c.o._current = lambda context: c.o._context is context
                c.context["core"].metadata = lambda: {"network_enabled": True}
                frames = (object(),)
                proof = (c.context, frames, 100.0, 105.0)
                c.o._binary_batch_proof = proof
                def clock():
                    c.clock_reads += 1
                    return 106.0
                c.o.clock = clock
                reason = c.o._binary_proof_failure_reason(proof, c.context, frames, c.context["lease"], stage=stage)
                self.assertEqual(reason, "ACCOUNT_CHECK_TIMEOUT")
                self.assertEqual((c.owned_reads, c.clock_reads), (1, 1))
                c.o._retire(reason)
                self.assertEqual(c.o.last_owner_comparison()["stage"], stage)
                self.assertEqual(c.o.last_owner_comparison()["retire_sequence"], 1)
                self.assertIsNone(c.o.last_owner_comparison()["pending_token_current"])

    def test_zero_budget_skips_health_reset_reads_and_has_no_side_effect(self):
        c = Case()
        c.o._attempts = 0
        c.o._current = c.o._owned = c.o.clock = forbidden
        self.assertFalse(Base._mark_business_connection_healthy(c.o, c.pending, c.context, 5.0))
        self.assertEqual(c.o._attempts, 0)
        self.assertIs(c.o._context, c.context)
        self.assertIs(c.o._pending, c.pending)


if __name__ == "__main__":
    unittest.main()
