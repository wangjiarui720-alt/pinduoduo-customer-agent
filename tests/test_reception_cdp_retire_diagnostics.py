"""Pure AST/fake retirement diagnostics; no Qt, account, DB or socket IO."""
import ast
import copy
import json
from pathlib import Path
from types import SimpleNamespace as NS
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _methods(path, owner, selected, assignments=(), functions=(), injected=None):
    tree = ast.parse(path.read_text("utf-8"), filename=str(path))
    nodes = [node for node in tree.body if (
        isinstance(node, ast.Assign) and any(isinstance(target, ast.Name) and target.id in assignments
            for target in node.targets)) or isinstance(node, ast.FunctionDef) and node.name in functions]
    cls = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == owner)
    nodes.append(ast.ClassDef(name="Subject", bases=[], keywords=[], decorator_list=[],
        body=[node for node in cls.body if isinstance(node, ast.FunctionDef) and node.name in selected]))
    scope = dict(injected or {})
    compiled = ast.fix_missing_locations(ast.Module(body=copy.deepcopy(nodes), type_ignores=[]))
    exec(compile(compiled, str(path), "exec"), scope)
    return scope


OBSERVER = _methods(ROOT / "ui/reception_cdp_ingress.py", "OwnedPageCdpObserver",
    {"_record_context_retirement", "last_context_retire", "last_owner_comparison", "_retire", "metadata", "_publish"},
    {"CONTEXT_RETIRE_REASONS", "_CONTEXT_RETIRE_FLAGS", "OWNER_COMPARISON_STAGES", "_OWNER_COMPARISON_FLAGS"},
    {"project_context_retire", "project_owner_comparison"})
PROJECT = OBSERVER["project_context_retire"]
MANAGER = _methods(ROOT / "ui/reception_store_cdp_transport.py", "OwnedStoreCdpTransportManager",
    {"_record_transport_retirement", "_ownership_metadata"}, {"_RETIRE_PROOF_LIMIT"},
    injected={"project_context_retire": PROJECT, "OwnedIngressScope": type("Scope", (), {}),
              "CdpConnectionLease": type("Lease", (), {})})


def forbidden(*args, **kwargs):
    raise AssertionError("diagnostic attempted ownership/platform/clock IO")


class Core:
    def __init__(self, observer, lease):
        self.observer, self.lease = observer, lease
        self.page = NS(owner_epoch=lease.owner_epoch, document_epoch=lease.document_epoch)
        self.disconnected = 0
        self.before_disconnect = None

    def disconnect(self):
        self.before_disconnect = self.observer.last_context_retire()
        self.disconnected += 1
        self.lease = None

    def metadata(self):
        return {"network_enabled": self.lease is not None}


class Socket:
    def __init__(self, observer, reenter=False):
        self.observer, self.reenter = observer, reenter
        self.closed = self.deleted = 0

    def close(self):
        self.closed += 1
        if self.reenter:
            self.observer._retire("SOCKET_DISCONNECTED")

    def deleteLater(self):
        self.deleted += 1


class ContextRetireDiagnosticTests(unittest.TestCase):
    def make_observer(self, *, reenter=False, pending=True):
        observer = OBSERVER["Subject"]()
        observer._owner_epoch, observer._document_epoch = "PRIVATE_OWNER", "PRIVATE_DOCUMENT"
        observer._context_retire_sequence, observer._last_context_retire = 0, None
        observer._pending = object() if pending else None
        observer._binary_batch_proof = object()
        observer._disposed = False
        observer._last_core, observer._reasons = {}, {}
        observer._reason = "NETWORK_OBSERVING"
        observer._attempts, observer._observations = 1, 0
        observer._owned = observer._current = observer.clock = forbidden
        observer.host = NS(registry=NS(get=forbidden))
        observer.statuses = []
        observer.status_changed = NS(emit=observer.statuses.append)
        self.attach(observer, reenter=reenter)
        return observer

    @staticmethod
    def attach(observer, reenter=False):
        lease = NS(owner_epoch=observer._owner_epoch, document_epoch=observer._document_epoch,
                   connection_epoch="PRIVATE_CONNECTION")
        core, socket = Core(observer, lease), Socket(observer, reenter)
        observer._context = {"lease": lease, "core": core, "socket": socket}
        return core, socket

    def make_manager(self, observer):
        manager = MANAGER["Subject"]()
        manager._transports = {"sid": NS(observer=observer)}
        manager._ownership_diagnostics = {"sid": {"last_scope_failure": "CONTEXT_MISSING",
            "last_proof_result": "CONTEXT_MISSING", "first_retire": [], "last_retire": None,
            "last_active_retire": None, "retire_dropped": 0}}
        manager._owned = manager._proof = forbidden
        return manager

    @staticmethod
    def record(manager, active=True):
        ctx = NS(run=NS(active=active, acknowledged=True))
        manager._record_transport_retirement("sid", ctx, None, owned_evaluated=False,
            owned=None, owned_equal=None, scope_equal=None, lease_equal=None)

    def test_cause_is_captured_before_disconnect_and_original_cleanup_still_runs(self):
        observer = self.make_observer()
        context = observer._context
        observer._retire("ACCOUNT_CHECK_TIMEOUT")
        evidence = observer.last_context_retire()
        self.assertEqual(context["core"].before_disconnect, evidence)
        self.assertEqual(evidence["reason"], "ACCOUNT_CHECK_TIMEOUT")
        self.assertEqual(evidence["retire_sequence"], 1)
        self.assertTrue(all(evidence[k] for k in OBSERVER["_CONTEXT_RETIRE_FLAGS"]))
        self.assertIsNone(observer._context)
        self.assertIsNone(observer._pending)
        self.assertIsNone(observer._binary_batch_proof)
        self.assertEqual((context["core"].disconnected, context["socket"].closed, context["socket"].deleted), (1, 1, 1))

    def test_close_reentry_and_later_network_status_cannot_replace_real_cause(self):
        observer = self.make_observer(reenter=True)
        observer._retire("STALE_ACCOUNT_CHECK")
        observer._publish("NETWORK_OBSERVING")
        self.assertEqual(observer.metadata()["reason"], "NETWORK_OBSERVING")
        self.assertEqual(observer.last_context_retire()["reason"], "STALE_ACCOUNT_CHECK")
        self.assertEqual(observer.last_context_retire()["retire_sequence"], 1)

    def test_context_absent_noise_does_not_create_or_advance_retirement(self):
        observer = self.make_observer()
        observer._context = None
        observer._retire("DISPOSED")
        self.assertIsNone(observer.last_context_retire())
        self.assertEqual(observer._context_retire_sequence, 0)

    def test_new_real_context_has_independent_retirement_counter(self):
        observer = self.make_observer()
        observer._retire("ACCOUNT_UNVERIFIED")
        first = observer.last_context_retire()
        self.attach(observer)
        observer._retire("SOCKET_ERROR")
        self.assertEqual(observer.last_context_retire()["retire_sequence"], 2)
        self.assertEqual(observer.last_context_retire()["reason"], "SOCKET_ERROR")
        self.assertEqual((first["retire_sequence"], first["reason"]), (1, "ACCOUNT_UNVERIFIED"))

    def test_epoch_comparisons_export_only_booleans(self):
        observer = self.make_observer(pending=False)
        observer._context["lease"].document_epoch = "PRIVATE_CHANGED_DOCUMENT"
        observer._context["core"].page.owner_epoch = "PRIVATE_CHANGED_OWNER"
        observer._retire("OWNERSHIP_CHANGED")
        evidence = observer.last_context_retire()
        self.assertIs(evidence["document_epoch_same"], False)
        self.assertIs(evidence["core_owner_epoch_same"], False)
        self.assertIs(evidence["owner_epoch_same"], True)
        self.assertIs(evidence["pending_present"], False)
        self.assertNotIn("PRIVATE", json.dumps(evidence))

    def test_diagnostic_field_missing_does_not_change_cleanup(self):
        observer = self.make_observer()
        context = observer._context
        del context["core"].page
        observer._retire("SOCKET_ERROR")
        self.assertEqual(context["socket"].closed, 1)
        self.assertIsNone(observer.last_context_retire()["core_owner_epoch_same"])

    def test_accessor_and_metadata_return_independent_copies(self):
        observer = self.make_observer()
        observer._retire("ACCOUNT_CHECK_TIMEOUT")
        first, second = observer.last_context_retire(), observer.metadata()["last_context_retire"]
        first["reason"], second["retire_sequence"] = "PRIVATE", 999
        self.assertEqual(observer.last_context_retire()["reason"], "ACCOUNT_CHECK_TIMEOUT")
        self.assertEqual(observer.last_context_retire()["retire_sequence"], 1)

    def test_projection_rejects_extra_fields_truthy_flags_and_private_reason(self):
        observer = self.make_observer()
        observer._retire("PRIVATE_TOKEN_MUST_NOT_BE_EXPORTED")
        safe = observer.last_context_retire()
        self.assertEqual(safe["reason"], "CONTEXT_RETIRE_UNREPORTED")
        for changes in ({"nonce": "PRIVATE"}, {"schema_version": True}, {"retire_sequence": True},
                        {"retire_sequence": 0}, {"retire_sequence": 1000000001}, {"lease_present": 1}):
            with self.subTest(changes=changes):
                self.assertIsNone(PROJECT({**safe, **changes}))
        self.assertEqual(PROJECT({**safe, "reason": "SECRET_IDENTIFIER"})["reason"], "CONTEXT_RETIRE_UNREPORTED")
        self.assertNotIn("PRIVATE", json.dumps(safe))
        self.assertNotIn("SECRET", json.dumps(PROJECT({**safe, "reason": "SECRET_IDENTIFIER"})))

    def test_active_manager_retirement_freezes_cause_across_observer_reconnect(self):
        observer = self.make_observer()
        observer._retire("ACCOUNT_CHECK_TIMEOUT")
        manager = self.make_manager(observer)
        self.record(manager)
        self.attach(observer)
        observer._retire("SOCKET_ERROR")
        self.record(manager, active=False)
        evidence = manager._ownership_metadata("sid")
        self.assertEqual(evidence["last_active_retire"]["observer_context_retire"]["reason"], "ACCOUNT_CHECK_TIMEOUT")
        self.assertEqual(evidence["last_active_retire"]["observer_context_retire"]["retire_sequence"], 1)
        self.assertEqual(evidence["last_retire"]["observer_context_retire"]["reason"], "SOCKET_ERROR")

    def test_nonmissing_context_failure_cannot_reuse_an_older_observer_reason(self):
        observer = NS(last_context_retire=forbidden)
        manager = self.make_manager(observer)
        manager._ownership_diagnostics["sid"]["last_proof_result"] = "LOCAL_STATE_CHANGED"
        self.record(manager)
        self.assertIsNone(manager._ownership_metadata("sid")["last_active_retire"]["observer_context_retire"])

    def test_manager_nested_evidence_is_copied_and_reprojected_at_each_export(self):
        observer = self.make_observer()
        observer._retire("SOCKET_ERROR")
        manager = self.make_manager(observer)
        self.record(manager)
        first = manager._ownership_metadata("sid")
        first["first_retire"][0]["observer_context_retire"]["reason"] = "PRIVATE"
        first["last_retire"]["observer_context_retire"]["retire_sequence"] = 999
        self.assertEqual(first["last_active_retire"]["observer_context_retire"]["reason"], "SOCKET_ERROR")
        current = manager._ownership_metadata("sid")
        self.assertEqual(current["first_retire"][0]["observer_context_retire"]["reason"], "SOCKET_ERROR")
        self.assertEqual(current["last_retire"]["observer_context_retire"]["retire_sequence"], 1)

    def test_optional_old_or_invalid_observer_accessor_cannot_block_retirement(self):
        for observer in (NS(), NS(last_context_retire=forbidden),
                         NS(last_context_retire=lambda: {"reason": "PRIVATE", "token": "PRIVATE"})):
            with self.subTest(observer=type(observer).__name__):
                manager = self.make_manager(observer)
                self.record(manager)
                evidence = manager._ownership_metadata("sid")["last_active_retire"]
                self.assertTrue(evidence["run_active"])
                self.assertIsNone(evidence["observer_context_retire"])


if __name__ == "__main__":
    unittest.main()
