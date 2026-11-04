"""Actual source methods via AST; no Qt, socket, account or platform IO."""
import ast
from collections import OrderedDict, deque
import copy
import json
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
import uuid

from core.reception_ingress import _identifier


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "ui/reception_store_binary_source.py"
BASE = ROOT / "ui/reception_store_cdp_source.py"


def _load():
    original, base = ast.parse(SOURCE.read_text("utf-8")), ast.parse(BASE.read_text("utf-8"))
    dispatch = ast.parse((ROOT / "core/reception_store_dispatch.py").read_text("utf-8"))
    base_cls = next(n for n in base.body if isinstance(n, ast.ClassDef) and n.name == "OwnedStoreCdpSource")
    source_cls = next(n for n in original.body if isinstance(n, ast.ClassDef) and n.name == "OwnedStoreBinarySource")
    assignments = {"_STATUSES", "_DIAGNOSTICS", "_HEADER"}
    nodes = [n for n in dispatch.body if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "CDP_BINARY_DELIVERY_CONTRACT" for t in n.targets)]
    nodes += [n for n in base.body if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id in assignments for t in n.targets)]
    nodes += [n for n in base.body if isinstance(n, ast.FunctionDef) and n.name == "_integer"]
    nodes += [n for n in original.body if isinstance(n, ast.Assign)
        and any(isinstance(t, ast.Name) and (t.id.startswith("SOURCE_RUN_")
            or t.id == "_SOURCE_RUN_NONFAILURE_REASONS") for t in n.targets)]
    nodes.append(ast.ClassDef(name="Base", bases=[], keywords=[], decorator_list=[],
        body=[n for n in base_cls.body if isinstance(n, ast.FunctionDef) and n.name in {"_retire", "stop"}]))
    methods = {"_track_source_run", "_record_source_retirement", "_source_run_retirement", "last_failure",
               "_retire", "_received", "_parse", "metadata", "_startup_retry_metadata", "_startup_cache_rejected"}
    nodes.append(ast.ClassDef(name="Subject", bases=[ast.Name(id="Base", ctx=ast.Load())],
        keywords=[], decorator_list=[], body=[n for n in source_cls.body
            if isinstance(n, ast.FunctionDef) and n.name in methods
            or isinstance(n, ast.Assign) and any(isinstance(t, ast.Name)
                and t.id in {"_delivery_contract", "_join_source"} for t in n.targets)]))
    request = copy.deepcopy(next(n for n in source_cls.body if isinstance(n, ast.FunctionDef) and n.name == "_request"))
    request.name = "actual_request"
    nodes.append(request)
    scope = {"copy": copy, "uuid": uuid, "_identifier": _identifier}
    exec(compile(ast.fix_missing_locations(ast.Module(body=copy.deepcopy(nodes), type_ignores=[])), str(SOURCE), "exec"), scope)
    return scope


_BEFORE_LOAD = set(sys.modules)
LOADED = _load()
_LOADER_IMPORTS = set(sys.modules) - _BEFORE_LOAD


def forbidden(*args, **kwargs):
    raise AssertionError("diagnostics attempted new ownership, clock or platform IO")


class SourceRetirementTests(unittest.TestCase):
    def source(self):
        source = LOADED["Subject"]()
        source._source_run_retire_records, source._source_run_retire_sequence = {}, 0
        source._contexts, source._binary_pending = {}, OrderedDict()
        source._binary_cleanup, source._binary_bytes, source._binary_diagnostics = {}, 0, {}
        source._decoder_failed, source._disposed = False, False
        source._ready_reason = "CDP_BINARY_DELIVERY_READY"
        source.states, source.published, source.statuses, source.requests, source.released = {}, [], [], [], []
        source._thread = lambda: None
        source.clock = source._owned = source._ownership = source.current_scope = forbidden
        source._valid = source._request_deadline = source._decoder_ready = forbidden
        source.host = NS(registry=NS(get=forbidden), view=NS(runJavaScript=forbidden))

        def request(sid, ctx, action):
            source.requests.append((sid, action))
            ctx.request, ctx.request_action = object(), action

        def release(item):
            source.released.append(source.last_failure(item.sid))
            source._binary_pending.pop(id(item), None)

        source._request, source._release = request, release
        source._publish = lambda *args: source.published.append(args)
        source.status = NS(emit=lambda *args: source.statuses.append(args))
        source._diagnostic_count = lambda name: None
        source._pump_decoder = lambda: None
        return source

    @staticmethod
    def attach(source, sid="PRIVATE_SID"):
        run = NS(token=object(), active=True, acknowledged=True, scope=object())
        ctx = NS(run=run, ready=True, stopping=False, request=object(), request_action="join",
                 queue=deque(["PRIVATE_CUSTOMER_BODY"]), binary_request_item=None)
        source._contexts[sid] = ctx
        item = NS(context=ctx, sid=sid)
        source._binary_pending[id(item)] = item
        return ctx

    @staticmethod
    def raw(**changes):
        row = {"schema_version": 1, "platform": "douyin", "source": "owned_cdp_mst_binary_join",
            "delivery_contract": LOADED["CDP_BINARY_DELIVERY_CONTRACT"], "private_payload": True,
            "readonly": True, "text_exported": False, "can_send": False, "action": "poll",
            "status": "ACTIVE", "document_epoch": "1234.5", "account_verified": True,
            "source_verified": True, "document_matches": True, "active": True,
            "loaded_id_exclusion_verified": True, "loaded_id_count": 1, "event": None, "diagnostics": []}
        row.update(changes)
        return row

    def test_first_failure_precedes_release_and_original_retirement(self):
        source = self.source()
        ctx = self.attach(source)
        source._retire("PRIVATE_SID", ctx, "SCOPE_CHANGED")
        row = source.last_failure("PRIVATE_SID")
        self.assertEqual(row["reason"], "SCOPE_CHANGED")
        self.assertEqual(row["stage"], "SOURCE_RETIRE")
        self.assertTrue(all(row[k] for k in ("run_present", "run_active", "run_acknowledged", "context_ready", "request_pending")))
        self.assertFalse(row["context_stopping"])
        self.assertEqual((row["queue_count"], row["binary_pending_count"]), (1, 1))
        self.assertEqual(source.released, [row])
        self.assertFalse(ctx.ready or ctx.run.active)
        self.assertFalse(ctx.queue)
        self.assertEqual(source.requests, [("PRIVATE_SID", "stop")])
        self.assertEqual(source.statuses, [("PRIVATE_SID", ctx.run.token, "STOPPED")])

    def test_repeated_stop_dispose_and_cleanup_keep_first_failure(self):
        source = self.source()
        ctx = self.attach(source)
        source._retire("PRIVATE_SID", ctx, "REQUEST_TIMEOUT")
        first, cleanup_token = source.last_failure("PRIVATE_SID"), ctx.request
        self.assertTrue(source.stop("PRIVATE_SID", ctx.run.token))
        source._retire("PRIVATE_SID", ctx, "DISPOSED")
        source._retire("PRIVATE_SID", ctx, "SESSION_RELEASED")
        self.assertEqual(source.last_failure("PRIVATE_SID"), first)
        self.assertIs(ctx.request, cleanup_token)
        self.assertEqual(source._source_run_retirement("PRIVATE_SID")["retire_count"], 4)
        self.assertEqual(len(source.requests), 1)

    def test_explicit_cleanup_alone_is_not_an_operational_failure(self):
        for reason in ("EXPLICIT_STOP", "DISPOSED", "SESSION_RELEASED"):
            with self.subTest(reason=reason):
                source = self.source()
                ctx = self.attach(source)
                source._retire("PRIVATE_SID", ctx, reason)
                metadata = source._source_run_retirement("PRIVATE_SID")
                self.assertIsNone(source.last_failure("PRIVATE_SID"))
                self.assertEqual(metadata["first_retire"]["reason"], reason)

    def test_new_run_resets_via_actual_start_request_before_any_io(self):
        source = self.source()
        ctx = self.attach(source)
        source._retire("PRIVATE_SID", ctx, "SCOPE_CHANGED")
        first_sequence = source._source_run_retirement("PRIVATE_SID")["run_sequence"]
        ctx.run = NS(token=object(), active=True, acknowledged=False, scope=object())
        # The actual _request start hook runs even when an existing request
        # makes the original function return before all platform/clock calls.
        LOADED["actual_request"](source, "PRIVATE_SID", ctx, "start")
        metadata = source._source_run_retirement("PRIVATE_SID")
        self.assertEqual(metadata["run_sequence"], first_sequence + 1)
        self.assertTrue(metadata["current_run"])
        self.assertEqual(metadata["retire_count"], 0)
        self.assertIsNone(metadata["first_failure"])

    def test_obsolete_context_cannot_replace_current_run_diagnostic(self):
        source = self.source()
        old = self.attach(source)
        source._retire("PRIVATE_SID", old, "SCOPE_CHANGED")
        current = self.attach(source)
        source._track_source_run("PRIVATE_SID", current)
        before = source._source_run_retirement("PRIVATE_SID")
        source._retire("PRIVATE_SID", old, "REQUEST_TIMEOUT", response_observed=True,
            response={"status": "EXPIRED", "diagnostics": ["CDP_JOIN_TOKEN_RETIRED"]}, response_action="poll")
        self.assertEqual(source._source_run_retirement("PRIVATE_SID"), before)
        self.assertTrue(current.run.active)

    def test_current_callback_records_fixed_raw_status_on_rejected_header(self):
        source = self.source()
        ctx = self.attach(source)
        ctx.request_action = "poll"
        source._request_deadline = lambda context: True
        raw = {"status": "EXPIRED", "diagnostics": ["CDP_JOIN_TOKEN_RETIRED"],
               "PRIVATE_FIELD": "PRIVATE_VALUE"}
        source._received("PRIVATE_SID", ctx, ctx.request, "poll", raw)
        row = source.last_failure("PRIVATE_SID")
        self.assertEqual(row["reason"], "SOURCE_UNVERIFIED")
        self.assertEqual((row["response_status"], row["first_diagnostic"], row["response_action"]),
                         ("EXPIRED", "CDP_JOIN_TOKEN_RETIRED", "poll"))
        self.assertTrue(row["response_observed"])
        self.assertFalse(row["request_pending"])
        self.assertFalse(ctx.run.active)
        self.assertNotIn("PRIVATE", json.dumps(row))

    def test_valid_header_with_blocked_scope_still_retires_and_records_response(self):
        source = self.source()
        ctx = self.attach(source)
        ctx.request_action = "poll"
        source._request_deadline = lambda context: True
        scope_checks = []
        source._valid = lambda sid, context: (scope_checks.append(context) or True)
        source._received("PRIVATE_SID", ctx, ctx.request, "poll",
            self.raw(status="BLOCKED", account_verified=False, diagnostics=["CDP_JOIN_ACCOUNT_CHANGED"]))
        row = source.last_failure("PRIVATE_SID")
        self.assertEqual((row["response_status"], row["first_diagnostic"]), ("BLOCKED", "CDP_JOIN_ACCOUNT_CHANGED"))
        self.assertFalse(ctx.run.active)
        self.assertEqual(source.statuses[-1][-1], "STOPPED")
        self.assertEqual(scope_checks, [ctx])

    def test_late_callback_cannot_add_old_response_to_new_context(self):
        source = self.source()
        old = self.attach(source)
        token = old.request
        current = self.attach(source)
        source._track_source_run("PRIVATE_SID", current)
        source._received("PRIVATE_SID", old, token, "poll", self.raw(status="EXPIRED"))
        self.assertEqual(source._source_run_retirement("PRIVATE_SID")["retire_count"], 0)
        self.assertTrue(current.run.active)

    def test_no_response_never_reuses_an_earlier_successful_response(self):
        source = self.source()
        ctx = self.attach(source)
        ctx.request_action, ctx.renderer_epoch = "poll", "1234.5"
        source._request_deadline = source._decoder_ready = lambda *args: True
        source._valid = lambda *args: True
        source.current_scope = lambda sid: (ctx.run.scope, None)
        source._received("PRIVATE_SID", ctx, ctx.request, "poll", self.raw())
        self.assertTrue(ctx.run.active)
        self.assertIsNone(source.last_failure("PRIVATE_SID"))
        source._record_source_retirement("PRIVATE_SID", ctx, "REQUEST_TIMEOUT")
        row = source.last_failure("PRIVATE_SID")
        self.assertFalse(row["response_observed"])
        self.assertEqual([row[k] for k in ("response_status", "response_action", "first_diagnostic")], ["NOT_OBSERVED"] * 3)

    def test_raw_none_unknown_codes_and_bad_types_are_redacted(self):
        class Hostile(str):
            def __hash__(self):
                raise AssertionError("untrusted string subclass used as a code")

        cases = [None, {"status": "PRIVATE_STATUS", "diagnostics": ["PRIVATE_BODY"]},
                 {"status": Hostile("ACTIVE"), "diagnostics": [Hostile("CDP_JOIN_ACCOUNT_CHANGED")]},
                 {"status": [], "diagnostics": "PRIVATE_BODY"}]
        for raw in cases:
            with self.subTest(raw_type=type(raw).__name__):
                source = self.source()
                ctx = self.attach(source)
                ctx.request_action = Hostile("join")
                source._record_source_retirement("PRIVATE_SID", ctx, Hostile("SCOPE_CHANGED"),
                    response=raw, response_action="PRIVATE_ACTION", response_observed=True)
                row = source.last_failure("PRIVATE_SID")
                self.assertEqual(row["reason"], "SOURCE_RETIRE_UNREPORTED")
                self.assertEqual(row["request_action"], "UNREPORTED")
                self.assertEqual(row["response_action"], "UNREPORTED")
                self.assertEqual(row["response_status"], "UNREPORTED")
                self.assertEqual(row["first_diagnostic"], "UNREPORTED")
                self.assertNotIn("PRIVATE", json.dumps(row))

    def test_every_fixed_response_status_and_first_diagnostic_is_bounded(self):
        for status in LOADED["_STATUSES"]:
            source = self.source()
            ctx = self.attach(source)
            source._record_source_retirement("PRIVATE_SID", ctx, "SOURCE_UNVERIFIED", response_observed=True,
                response_action="join", response={"status": status, "diagnostics": []})
            row = source.last_failure("PRIVATE_SID")
            self.assertEqual(row["response_status"], status)
            self.assertEqual(row["first_diagnostic"], "NONE")
        for code in LOADED["_DIAGNOSTICS"]:
            source = self.source()
            ctx = self.attach(source)
            source._record_source_retirement("PRIVATE_SID", ctx, "SOURCE_UNVERIFIED", response_observed=True,
                response_action="poll", response={"status": "ERROR", "diagnostics": [code, "PRIVATE_SECOND"]})
            self.assertEqual(source.last_failure("PRIVATE_SID")["first_diagnostic"], code)
            self.assertNotIn("PRIVATE_SECOND", json.dumps(source.last_failure("PRIVATE_SID")))

    def test_metadata_accessor_and_first_rows_are_independent_copies(self):
        source = self.source()
        ctx = self.attach(source)
        source._retire("PRIVATE_SID", ctx, "SCOPE_CHANGED")
        result = source.metadata("PRIVATE_SID")["source_run_retirement"]
        result["first_failure"]["reason"] = "PRIVATE_MUTATION"
        result["first_retire"]["queue_count"] = 999
        last = source.last_failure("PRIVATE_SID")
        last["run_sequence"] = 999
        current = source._source_run_retirement("PRIVATE_SID")
        self.assertEqual(current["first_failure"]["reason"], "SCOPE_CHANGED")
        self.assertEqual(current["first_retire"]["queue_count"], 1)
        self.assertEqual(current["run_sequence"], 1)
        ctx.run = None
        self.assertFalse(source._source_run_retirement("PRIVATE_SID")["current_run"])
        self.assertEqual(source.last_failure("PRIVATE_SID")["reason"], "SCOPE_CHANGED")

    def test_no_run_and_unknown_session_have_no_retirement(self):
        source = self.source()
        ctx = self.attach(source)
        ctx.run = None
        source._record_source_retirement("PRIVATE_SID", ctx, "REQUEST_TIMEOUT")
        self.assertIsNone(source.last_failure("PRIVATE_SID"))
        self.assertEqual(source._source_run_retirement("PRIVATE_SID")["run_sequence"], 0)
        self.assertEqual(source._source_run_retirement("missing")["retire_count"], 0)

    def test_history_is_bounded_and_does_not_evict_a_held_current_context(self):
        source = self.source()
        for index in range(64):
            ctx = self.attach(source, str(index))
            source._track_source_run(str(index), ctx)
        extra = self.attach(source, "extra")
        self.assertIsNone(source._track_source_run("extra", extra))
        self.assertEqual(len(source._source_run_retire_records), 64)
        source._contexts.pop("0")
        self.assertIsNotNone(source._track_source_run("extra", extra))
        self.assertEqual(len(source._source_run_retire_records), 64)
        self.assertNotIn("0", source._source_run_retire_records)

    def test_retire_count_remains_bounded(self):
        source = self.source()
        ctx = self.attach(source)
        source._track_source_run("PRIVATE_SID", ctx)["retire_count"] = 1000000000
        source._record_source_retirement("PRIVATE_SID", ctx, "REQUEST_TIMEOUT")
        self.assertEqual(source._source_run_retirement("PRIVATE_SID")["retire_count"], 1000000000)

    def test_all_existing_literal_retire_reasons_are_in_explicit_codebook(self):
        actual = set()
        for path in (BASE, SOURCE, ROOT / "ui/reception_store_cdp_transport.py", ROOT / "ui/reception_store_dual_source.py"):
            for node in ast.walk(ast.parse(path.read_text("utf-8"))):
                if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "_retire"
                        and len(node.args) >= 3 and isinstance(node.args[2], ast.Constant)
                        and type(node.args[2].value) is str):
                    actual.add(node.args[2].value)
        self.assertTrue(actual)
        self.assertLessEqual(actual, LOADED["SOURCE_RUN_RETIRE_REASONS"])

    def test_diagnostic_helpers_do_not_read_ownership_page_or_clock(self):
        tree = ast.parse(SOURCE.read_text("utf-8"))
        names = {"_track_source_run", "_record_source_retirement", "_source_run_retirement", "last_failure"}
        forbidden_names = {"_valid", "_owned", "_ownership", "_proof", "clock", "runJavaScript", "current_scope", "_request"}
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef) and node.name in names:
                calls = {call.func.attr for call in ast.walk(node) if isinstance(call, ast.Call)
                    and isinstance(call.func, ast.Attribute)}
                self.assertFalse(calls & forbidden_names, node.name)

    def test_no_qt_or_source_module_import_and_dual_uses_inherited_callback(self):
        self.assertNotIn("ui.reception_store_binary_source", _LOADER_IMPORTS)
        self.assertFalse(any(name.startswith("PyQt6") for name in _LOADER_IMPORTS))
        tree = ast.parse((ROOT / "ui/reception_store_dual_source.py").read_text("utf-8"))
        dual = next(node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "OwnedStoreDualSource")
        self.assertNotIn("_received", {n.name for n in dual.body if isinstance(n, ast.FunctionDef)})


if __name__ == "__main__":
    unittest.main()
