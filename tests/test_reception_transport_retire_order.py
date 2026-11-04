"""Original methods + synthetic owned protocol; no Qt, DB, JS or socket IO."""
import ast
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

from core.reception_cdp_ingress import CdpConnectionLease
from core.reception_ingress import OwnedIngressScope, _scope_reason
from tests.test_reception_source_retirement import LOADED
from tests import test_reception_source_retirement as source_fixtures
from tests.test_reception_cdp_retire_diagnostics import PROJECT


ROOT = Path(__file__).resolve().parents[1]
_BEFORE_LOAD = set(sys.modules)


def load():
    ingress = ast.parse((ROOT / "ui/reception_cdp_ingress.py").read_text("utf-8"))
    bootstrap = ast.parse((ROOT / "ui/reception_cdp_bootstrap.py").read_text("utf-8"))
    transport = ast.parse((ROOT / "ui/reception_store_cdp_transport.py").read_text("utf-8"))
    base = ast.parse((ROOT / "ui/reception_store_cdp_source.py").read_text("utf-8"))
    nodes = []
    for tree, names in ((ingress, {"CONTEXT_RETIRE_REASONS", "_CONTEXT_RETIRE_FLAGS"}),
                        (bootstrap, {"SCOPE_FAILURE_CODES"}),
                        (transport, {"_SCOPE_FAILURE_PROJECTION", "_RETIRE_PROOF_LIMIT"})):
        nodes += [n for n in tree.body if isinstance(n, ast.Assign)
            and any(isinstance(t, ast.Name) and t.id in names for t in n.targets)]
    for tree, original, name, methods in (
            (ingress, "OwnedPageCdpObserver", "ObserverMethods", {"_remember_transport_proof", "_transport_scope_token",
                "_retirement_for_transport", "_record_context_retirement", "_retire", "last_context_retire"}),
            (transport, "OwnedStoreCdpTransportManager", "ManagerMethods", {"_proof", "_scope_result", "_valid",
                "_remember_proof_context", "_freeze_active_proof_failure", "_record_transport_retirement",
                "_ownership_metadata", "_sync_transport"}),
            (base, "OwnedStoreCdpSource", "BaseMethods", {"_same", "_same_lease"})):
        cls = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == original)
        nodes.append(ast.ClassDef(name=name, bases=[], keywords=[], decorator_list=[], body=[
            n for n in cls.body if isinstance(n, ast.FunctionDef) and n.name in methods]))
    namespace = {"project_context_retire": PROJECT, "OwnedIngressScope": OwnedIngressScope,
        "CdpConnectionLease": CdpConnectionLease, "_scope_reason": _scope_reason, "_integer": LOADED["_integer"]}
    exec(compile(ast.fix_missing_locations(ast.Module(body=copy.deepcopy(nodes), type_ignores=[])),
        "actual-retire-order-methods", "exec"), namespace)
    return namespace


LOADED_ORDER = load()
_LOADER_IMPORTS = set(sys.modules) - _BEFORE_LOAD


class Subject(LOADED_ORDER["ManagerMethods"], LOADED_ORDER["BaseMethods"], LOADED["Subject"]):
    pass


class Observer(LOADED_ORDER["ObserverMethods"]):
    def current_transport_scope(self):
        self.proof_reads += 1
        if self.fail_code:
            raise ValueError(self.fail_code)
        if self._context is None:
            raise ValueError("owned_cdp_scope_context_missing")
        proof = self.scope, self._context["lease"], 7
        self._remember_transport_proof(proof, self._context)
        return proof


class RetireOrderTests(unittest.TestCase):
    SID = "11111111-1111-4111-8111-111111111111"

    def fixture(self):
        original = source_fixtures.SourceRetirementTests().source()
        source = Subject()
        source.__dict__.update(original.__dict__)
        del source._valid  # Use the extracted actual manager guard, not the fixture's IO tripwire.
        original.last_failure = source.last_failure
        ctx = source_fixtures.SourceRetirementTests.attach(source, self.SID)
        ctx.request_action, ctx.generation, ctx.last_sequence = "poll", 17, 7
        url = "https://im.jinritemai.com/pc_seller_v2/main/workspace"
        ctx.owned = (object(), object(), object(), 1, 2, "synthetic-shop", "synthetic-user", url)
        lease = CdpConnectionLease(1, "synthetic-owner", "synthetic-document", "synthetic-connection")
        scope = OwnedIngressScope(session_id=self.SID, shop_id="synthetic-shop", operator_id="synthetic-user",
            document_epoch=lease.document_epoch, connection_epoch=lease.connection_epoch, page_url=url,
            session_exists=True, identity_verified=True, owned_page=True)
        ctx.transport_scope, ctx.lease, ctx.run.scope = scope, lease, scope
        ctx.renderer_epoch = "1234.5"
        source.host = NS(account_states={self.SID: "verified"}, _identity_epochs={self.SID: 1})
        source.controller = NS(_epochs={self.SID: 2})
        source._closing, source._released_sessions, source._blocked, source._syncing = False, set(), set(), set()
        source._proof_contexts, source._ownership_diagnostics = {}, {}
        source._physical_owned = lambda sid, item: True
        source.owned_reads = 0

        def owned(sid):
            source.owned_reads += 1
            return tuple(list(ctx.owned))

        source._owned, source._request_deadline = owned, lambda context: True
        observer = Observer()
        observer.scope, observer.fail_code, observer.proof_reads = scope, None, 0
        observer._owner_epoch, observer._document_epoch = lease.owner_epoch, lease.document_epoch
        observer._context_retire_sequence, observer._last_context_retire = 5, None
        observer._transport_proof_snapshot, observer._transport_retire_snapshot = None, None
        observer._pending, observer._binary_batch_proof, observer._retire_owner_comparison = object(), None, None
        core = NS(lease=lease, page=NS(owner_epoch=lease.owner_epoch, document_epoch=lease.document_epoch))
        core.disconnect = lambda: setattr(core, "lease", None)
        core.metadata = lambda: {"network_enabled": core.lease is not None}
        observer._context = {"core": core, "lease": lease, "socket": NS(close=lambda: None, deleteLater=lambda: None)}
        observer._publish = lambda reason: None
        item = NS(observer=observer, started=True)
        source._transports = {self.SID: item}
        self.assertTrue(source._valid(self.SID, ctx))
        self.assertIn(self.SID, source._proof_contexts)
        old = {"schema_version": 1, "retire_sequence": 5, "reason": "ACCOUNT_CHECK_TIMEOUT",
               **dict.fromkeys(LOADED_ORDER["_CONTEXT_RETIRE_FLAGS"], True), "pending_present": True}
        source._ownership_diagnostics[self.SID]["last_active_retire"] = {"run_active": True,
            "run_acknowledged": True, "proof_failure": "CONTEXT_MISSING", "observer_context_retire": old}
        return NS(source=source, ctx=ctx, observer=observer, item=item, lease=lease, original=original)

    def retire(self, f, reason="ACCOUNT_CHECK_TIMEOUT"):
        f.observer._retire(reason)
        self.assertEqual(f.observer.last_context_retire()["retire_sequence"], 6)

    def poll(self, f):
        f.source._received(self.SID, f.ctx, f.ctx.request, "poll", source_fixtures.SourceRetirementTests.raw())

    def active_sequence(self, f):
        return f.source._ownership_metadata(self.SID)["last_active_retire"]["observer_context_retire"]["retire_sequence"]

    def test_poll_failure_freezes_its_exact_active_cause_before_source_revocation(self):
        f = self.fixture()
        self.retire(f)
        reads = (f.source.owned_reads, f.observer.proof_reads)
        f.observer.last_context_retire = lambda: self.fail("must not borrow latest redacted cause")
        self.poll(f)
        row = f.source._ownership_metadata(self.SID)["last_active_retire"]
        self.assertEqual(row["observer_context_retire"]["retire_sequence"], 6)
        self.assertTrue(row["run_active"] and row["run_acknowledged"])
        self.assertEqual(row["proof_failure"], "CONTEXT_MISSING")
        self.assertEqual((f.source.owned_reads, f.observer.proof_reads), (reads[0] + 1, reads[1] + 1))
        self.assertFalse(f.ctx.run.active)
        self.assertEqual(f.source.last_failure(self.SID)["reason"], "SOURCE_UNVERIFIED")
        self.assertEqual(f.source.requests, [(self.SID, "stop")])

    def test_later_inactive_sync_keeps_the_already_frozen_active_sequence(self):
        f = self.fixture()
        self.retire(f)
        self.poll(f)
        f.source._sync_transport(self.SID, f.item)
        state = f.source._ownership_metadata(self.SID)
        self.assertFalse(state["last_retire"]["run_active"])
        self.assertEqual(self.active_sequence(f), 6)

    def test_sync_before_poll_retains_original_behavior_and_revokes_old_callback(self):
        f = self.fixture()
        old_token = f.ctx.request
        self.retire(f)
        f.source._sync_transport(self.SID, f.item)
        f.source._received(self.SID, f.ctx, old_token, "poll", source_fixtures.SourceRetirementTests.raw())
        self.assertEqual(self.active_sequence(f), 6)
        self.assertEqual(f.source.last_failure(self.SID)["reason"], "TRANSPORT_REPLACED")

    def test_foreign_equal_lease_and_token_are_rejected(self):
        f = self.fixture()
        binding = f.source._proof_contexts[self.SID]
        self.retire(f)
        equal_lease = CdpConnectionLease(f.lease.generation, f.lease.owner_epoch, f.lease.document_epoch, f.lease.connection_epoch)
        self.assertEqual(equal_lease, f.lease)
        self.assertIsNone(f.observer._retirement_for_transport(equal_lease, binding[7], 5))
        self.assertIsNone(f.observer._retirement_for_transport(f.lease, object(), 5))

    def test_same_lease_in_another_context_does_not_authorize_old_source(self):
        f = self.fixture()
        old_context = f.observer._context
        f.observer._context = dict(old_context)
        f.observer.current_transport_scope()
        self.retire(f)
        self.poll(f)
        self.assertEqual(self.active_sequence(f), 5)

    def test_no_successful_binding_or_obsolete_run_generation_cannot_freeze(self):
        for change in ("missing", "run", "generation", "lease", "scope", "owned"):
            with self.subTest(change=change):
                f = self.fixture()
                self.retire(f)
                if change == "missing": f.source._proof_contexts.clear()
                elif change == "run": f.ctx.run = NS(**vars(f.ctx.run))
                elif change == "generation": f.ctx.generation += 1
                elif change == "lease": f.ctx.lease = copy.copy(f.lease)
                elif change == "scope": f.ctx.transport_scope = copy.copy(f.ctx.transport_scope)
                else: f.ctx.owned = tuple(list(f.ctx.owned))
                self.poll(f)
                self.assertEqual(self.active_sequence(f), 5)

    def test_stale_or_later_unrelated_retirement_sequence_is_not_borrowed(self):
        for mode in ("old", "later", "baseline"):
            with self.subTest(mode=mode):
                f = self.fixture()
                self.retire(f)
                if mode == "old": f.observer._context_retire_sequence = 5
                elif mode == "later": f.observer._context_retire_sequence = 7
                else:
                    value = f.source._proof_contexts[self.SID]
                    f.source._proof_contexts[self.SID] = (*value[:8], 4)
                self.poll(f)
                self.assertEqual(self.active_sequence(f), 5)

    def test_old_proof_tuple_is_not_a_context_token_source(self):
        f = self.fixture()
        proof = f.observer.current_transport_scope()
        self.assertIsNotNone(f.observer._transport_scope_token(proof))
        self.assertIsNone(f.observer._transport_scope_token(tuple(list(proof))))
        f.observer.current_transport_scope()
        self.assertIsNone(f.observer._transport_scope_token(proof))

    def test_manual_stop_retires_old_poll_without_creating_active_cause(self):
        f = self.fixture()
        token = f.ctx.request
        self.retire(f)
        self.assertTrue(f.source.stop(self.SID, f.ctx.run.token))
        f.source._received(self.SID, f.ctx, token, "poll", source_fixtures.SourceRetirementTests.raw())
        self.assertEqual(self.active_sequence(f), 5)
        self.assertEqual(f.source.last_failure(self.SID), None)

    def test_changed_current_context_or_transport_is_rejected(self):
        for mode in ("context", "transport", "disposed", "released", "stopping", "not_ready", "not_acknowledged"):
            with self.subTest(mode=mode):
                f = self.fixture()
                self.retire(f)
                if mode == "context": f.source._contexts[self.SID] = NS(**vars(f.ctx))
                elif mode == "transport": f.source._transports[self.SID] = NS(**vars(f.item))
                elif mode == "disposed": f.source._disposed = True
                elif mode == "released": f.source._released_sessions.add(self.SID)
                elif mode == "stopping": f.ctx.stopping = True
                elif mode == "not_ready": f.ctx.ready = False
                else: f.ctx.run.acknowledged = False
                f.source._valid(self.SID, f.ctx)
                self.assertEqual(self.active_sequence(f), 5)

    def test_changed_live_account_epochs_or_canonical_identity_is_rejected(self):
        for mode in ("account", "identity_epoch", "controller_epoch", "shop", "operator"):
            with self.subTest(mode=mode):
                f = self.fixture()
                self.retire(f)
                if mode == "account": f.source.host.account_states[self.SID] = "unverified"
                elif mode == "identity_epoch": f.source.host._identity_epochs[self.SID] += 1
                elif mode == "controller_epoch": f.source.controller._epochs[self.SID] += 1
                else:
                    values = list(f.ctx.owned)
                    values[5 if mode == "shop" else 6] = "different-synthetic"
                    f.ctx.owned = tuple(values)
                self.poll(f)
                self.assertEqual(self.active_sequence(f), 5)

    def test_private_accessor_reentry_cannot_bind_cause_after_local_revocation(self):
        for mode in ("context", "transport", "generation", "manual_pause", "identity_epoch", "account"):
            with self.subTest(mode=mode):
                f = self.fixture()
                self.retire(f)
                getter = f.observer._retirement_for_transport

                def reenter(*args):
                    result = getter(*args)
                    if mode == "context": f.source._contexts[self.SID] = NS(**vars(f.ctx))
                    elif mode == "transport": f.source._transports[self.SID] = NS(**vars(f.item))
                    elif mode == "generation": f.ctx.generation += 1
                    elif mode == "manual_pause": f.source.stop(self.SID, f.ctx.run.token)
                    elif mode == "identity_epoch": f.source.host._identity_epochs[self.SID] += 1
                    else: f.source.host.account_states[self.SID] = "unverified"
                    return result

                f.observer._retirement_for_transport = reenter
                self.poll(f)
                self.assertEqual(self.active_sequence(f), 5)

    def test_other_scope_failures_do_not_read_retirement_or_gain_new_authority(self):
        f = self.fixture()
        f.observer.fail_code = "owned_cdp_scope_local_state_changed"
        f.observer._retirement_for_transport = lambda *args: self.fail("non-missing scope must not borrow a retire")
        self.poll(f)
        self.assertEqual(self.active_sequence(f), 5)

    def test_unknown_or_nontransient_reason_is_only_recorded_never_reclassified(self):
        for reason, expected in (("DOCUMENT_CHANGED", "DOCUMENT_CHANGED"), ("PRIVATE_REASON", "CONTEXT_RETIRE_UNREPORTED")):
            with self.subTest(reason=reason):
                f = self.fixture()
                self.retire(f, reason)
                self.poll(f)
                row = f.source._ownership_metadata(self.SID)["last_active_retire"]
                self.assertEqual(row["observer_context_retire"]["reason"], expected)

    def test_private_references_never_enter_public_metadata_or_mutable_projection(self):
        f = self.fixture()
        binding = f.source._proof_contexts[self.SID]
        self.retire(f)
        row = f.observer._retirement_for_transport(f.lease, binding[7], binding[8])
        row["reason"] = "PRIVATE_MUTATION"
        self.poll(f)
        safe = json.dumps([f.source.metadata(self.SID), f.source._ownership_metadata(self.SID), f.observer.last_context_retire()])
        for value in ("synthetic-shop", "synthetic-user", self.SID, "synthetic-owner", "synthetic-document", "PRIVATE"):
            self.assertNotIn(value, safe)
        self.assertEqual(self.active_sequence(f), 6)

    def test_new_helpers_do_not_call_platform_or_ownership_io(self):
        names = {"_remember_transport_proof", "_transport_scope_token", "_retirement_for_transport",
                 "_remember_proof_context", "_freeze_active_proof_failure"}
        forbidden = {"_owned", "_proof", "clock", "runJavaScript", "current_transport_scope", "current_scope", "_physical_owned"}
        for file in ("ui/reception_cdp_ingress.py", "ui/reception_store_cdp_transport.py"):
            for node in ast.walk(ast.parse((ROOT / file).read_text("utf-8"))):
                if isinstance(node, ast.FunctionDef) and node.name in names:
                    calls = {n.func.attr for n in ast.walk(node) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
                    self.assertFalse(calls & forbidden, node.name)
        self.assertFalse(any(name.startswith("PyQt6") for name in _LOADER_IMPORTS))


if __name__ == "__main__":
    unittest.main()
