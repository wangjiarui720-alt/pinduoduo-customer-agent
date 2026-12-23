"""Pure V6 admission tests: real scheduler plus AST runtime methods, no Qt/DB."""
import ast
import copy
from dataclasses import replace
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace as NS
import unittest


ROOT = Path(__file__).resolve().parents[1]


def _pure_module(relative, name, injected=None):
    path = ROOT / relative
    tree = ast.parse(path.read_text("utf-8"), filename=str(path))
    tree.body = [node for node in tree.body if not (
        isinstance(node, ast.ImportFrom) and node.module == "core.reception_ingress")]
    module = ModuleType(name)
    module.__dict__.update(injected or {})
    sys.modules[name] = module  # dataclasses resolves the actual defining module.
    exec(compile(tree, str(path), "exec"), module.__dict__)
    return module


INGRESS = _pure_module("core/reception_ingress.py", "_dual_contract_ingress")
CORE = _pure_module("core/reception_store_dispatch.py", "_dual_contract_dispatch", {
    "OwnedIngressScope": INGRESS.OwnedIngressScope, "_identifier": INGRESS._identifier,
    "_scope_reason": INGRESS._scope_reason,
})
V6 = CORE.CDP_DUAL_DELIVERY_CONTRACT


def _runtime_contracts():
    path = ROOT / "ui/reception_store_runtime.py"
    tree = ast.parse(path.read_text("utf-8"), filename=str(path))
    nodes = [node for node in tree.body if isinstance(node, ast.Assign) and any(
        isinstance(target, ast.Name) and (target.id.startswith("SOURCE_CAPABILITY")
            or target.id == "FOCUS_REJECTION_REASONS") for target in node.targets)]
    owner = next(node for node in tree.body if isinstance(node, ast.ClassDef)
                 and node.name == "StoreReceptionRuntime")
    nodes += [node for node in owner.body if isinstance(node, ast.FunctionDef)
              and node.name in {"_source_contract", "metadata"}]
    scope = {name: getattr(CORE, name) for name in (
        "SDK_DELIVERY_CONTRACT", "CDP_DELIVERY_CONTRACT", "CDP_BINARY_DELIVERY_CONTRACT",
        "CDP_DUAL_DELIVERY_CONTRACT", "PDD_NATIVE_DELIVERY_CONTRACT")}
    exec(compile(ast.Module(body=copy.deepcopy(nodes), type_ignores=[]), str(path), "exec"), scope)
    return scope


RUNTIME = _runtime_contracts()


class DualDeliveryContractTests(unittest.TestCase):
    def setUp(self):
        self.now = 10.0
        self.scope = INGRESS.OwnedIngressScope(
            session_id="00000000000000000000000000000001", shop_id="official-shop",
            operator_id="official-operator", document_epoch="owned-document", connection_epoch="owned-connection",
            page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace",
            session_exists=True, identity_verified=True, owned_page=True)
        self.flow = self.make_flow()

    def make_flow(self):
        return CORE.StoreDispatchScheduler(clock=lambda: self.now)

    def event(self, name="official-message", target="A", sequence=11, format="text", **changes):
        event = CORE.StoreInboundEvent(self.scope, 1,
            CORE.StoreMessageRef("buyer-" + target, "conversation-" + target, name), self.now,
            source="verified_cdp_dual_" + format + "_delivery", direction="buyer",
            message_identity_verified=True, association_verified=True, direction_verified=True,
            generation_verified=True, registration_sequence=sequence, delivery_contract=V6,
            protocol_buyer_verified=True, loaded_id_exclusion_verified=True,
            cdp_delivery_verified=format == "text", cdp_binary_delivery_verified=format == "binary")
        return replace(event, **changes)

    def cut(self, contract=V6, **changes):
        return CORE.StoreCohort(self.scope, 1, self.now,
            source="verified_nonreplaying_registration_cut", generation_verified=True,
            baseline_kind="nonreplaying_registration_cut", registration_sequence=10,
            delivery_contract=contract, **changes)

    def ready(self, flow=None, contract=V6):
        flow = flow or self.flow
        self.assertEqual(flow.arm(self.scope, 1).status, "BASELINE_PENDING")
        self.assertEqual(flow.install_baseline(self.cut(contract)).status, "READY")
        return flow

    def ticket(self):
        request = self.flow.next_target(self.scope, 1)
        proof = CORE.StoreFocusProof(self.scope, 1, request.event.message, self.now,
            account_verified=True, association_verified=True, page_ready=True, observation_complete=True,
            composer_empty=True, attachments_present=False, at_latest=True, is_unreplied=True, manual=False)
        return self.flow.focus_complete(request, proof)

    def test_both_formats_keep_distinct_proofs_and_delegate_same_owned_ticket_path(self):
        for format in ("text", "binary"):
            with self.subTest(format=format):
                self.flow = self.ready(self.make_flow())
                event = self.event(format=format)
                self.assertEqual(CORE.event_delivery_contract(event), V6)
                self.assertEqual(self.flow.observe(event).reason, "VERIFIED_CDP_DUAL_" + format.upper() + "_DELIVERY")
                ticket = self.ticket()
                calls = []
                adapter = NS(submit_target=lambda owned: calls.append(owned) or True, cancel_scope=lambda _: None)
                self.assertEqual(self.flow.handoff(ticket, adapter).status, "DELEGATED")
                self.assertEqual(calls, [ticket])
                self.assertTrue(self.flow.owns_ticket(ticket))
                self.assertEqual(ticket.baseline_kind, "nonreplaying_registration_cut")
                self.assertFalse(ticket.can_send)

    def test_mixed_truthy_missing_or_synthetic_proofs_do_not_mutate_records(self):
        self.ready()
        for format in ("text", "binary"):
            true_flag = "cdp_delivery_verified" if format == "text" else "cdp_binary_delivery_verified"
            false_flag = "cdp_binary_delivery_verified" if format == "text" else "cdp_delivery_verified"
            invalid = ({true_flag: False}, {true_flag: 1}, {false_flag: True}, {false_flag: 0},
                {"sdk_delivery_verified": True}, {"sdk_delivery_verified": 0}, {"realtime_verified": True},
                {"history": False}, {"automated_source": False}, {"suppressed": False},
                {"loaded_id_exclusion_verified": 1}, {"protocol_buyer_verified": False},
                {"message_identity_verified": 1}, {"association_verified": False},
                {"direction_verified": False}, {"generation_verified": False}, {"direction": "unknown"},
                {"source": "cache_first_seen"}, {"source": "verified_cdp_text_delivery"},
                {"source": "verified_cdp_binary_delivery"}, {"source": "verified_sdk_new_delivery"},
                {"source": "verified_cdp_dual_" + ("binary" if format == "text" else "text") + "_delivery"})
            for change in invalid:
                with self.subTest(format=format, change=change):
                    event = self.event(format=format, **change)
                    self.assertIsNone(CORE.event_delivery_contract(event))
                    self.assertEqual(self.flow.observe(event).status, "REJECTED")
        self.assertEqual(self.flow._records, {})
        self.assertEqual(self.flow._shops[("douyin", self.scope.shop_id)].target_sequences, {})

    def test_prior_contracts_and_v6_are_not_interchangeable(self):
        old = ((CORE.SDK_DELIVERY_CONTRACT, "verified_sdk_new_delivery", False, False, True),
               (CORE.CDP_DELIVERY_CONTRACT, "verified_cdp_text_delivery", True, False, False),
               (CORE.CDP_BINARY_DELIVERY_CONTRACT, "verified_cdp_binary_delivery", False, True, False))
        for contract, source, text, binary, sdk in old:
            event = self.event(delivery_contract=contract, source=source,
                cdp_delivery_verified=text, cdp_binary_delivery_verified=binary, sdk_delivery_verified=sdk)
            self.assertEqual(CORE.event_delivery_contract(event), contract)
            flow = self.ready(self.make_flow(), contract)
            self.assertEqual(flow.observe(self.event()).reason, "DELIVERY_CONTRACT_MISMATCH")
            self.assertIsNone(CORE.event_delivery_contract(replace(event, delivery_contract=V6)))
            for format in ("text", "binary"):
                self.assertIsNone(CORE.event_delivery_contract(self.event(format=format, delivery_contract=contract)))
        self.ready()
        self.assertEqual(self.flow.observe(event).reason, "DELIVERY_CONTRACT_MISMATCH")

    def test_single_nonhistorical_cut_rejects_complete_or_partial_cohort_claims(self):
        for change in ({"complete": True}, {"message_identity_verified": True},
                       {"association_verified": True}, {"messages": (self.event().message,)},
                       {"generation_verified": 1}, {"source": "cache_scan_complete"}):
            flow = self.make_flow()
            flow.arm(self.scope, 1)
            self.assertEqual(flow.install_baseline(replace(self.cut(), **change)).status, "BASELINE_PENDING")
        self.ready()
        state = self.flow._shops[("douyin", self.scope.shop_id)]
        self.assertEqual((state.delivery_contract, state.registration_sequence, state.baseline), (V6, 10, {}))

    def test_exact_post_cut_sequence_required_for_both_formats(self):
        self.ready()
        for format in ("text", "binary"):
            for sequence in (True, None, 0, -1, 2147483648):
                with self.subTest(format=format, sequence=sequence):
                    self.assertIsNone(CORE.event_delivery_contract(self.event(format=format, sequence=sequence)))
            self.assertEqual(self.flow.observe(self.event(format=format, sequence=10)).reason,
                             "REGISTRATION_SEQUENCE_UNVERIFIED")
        self.assertEqual(self.flow.metadata(self.scope)["queued"], 0)

    def test_same_official_id_dedupes_across_formats(self):
        self.ready()
        self.assertEqual(self.flow.observe(self.event()).status, "QUEUED")
        self.assertEqual(self.flow.observe(self.event(format="binary", sequence=12)).status, "DUPLICATE")
        self.assertEqual(len(self.flow._records), 1)
        self.assertEqual(self.flow.metadata(self.scope)["queued"], 1)

    def test_older_cross_format_join_cannot_replace_newer_target_sequence(self):
        self.ready()
        self.assertEqual(self.flow.observe(self.event("newer", sequence=12, format="binary")).status, "QUEUED")
        self.assertEqual(self.flow.observe(self.event("older", sequence=11)).status, "SUPERSEDED")
        self.assertEqual(self.flow.next_target(self.scope, 1).event.message.message_id, "newer")

    def test_same_official_id_for_different_buyer_pauses_instead_of_double_reply(self):
        self.ready()
        self.flow.observe(self.event())
        result = self.flow.observe(self.event(target="B", sequence=12, format="binary"))
        self.assertEqual((result.status, result.reason), ("PAUSED", "MESSAGE_ID_CONFLICT"))
        self.assertIsNone(self.flow.next_target(self.scope, 1))

    def test_unknown_handoff_keeps_original_block_against_rearm_and_other_format(self):
        self.ready()
        self.flow.observe(self.event())
        ticket = self.ticket()
        adapter = NS(submit_target=lambda _: True, cancel_scope=lambda _: None)
        self.flow.handoff(ticket, adapter)
        self.assertEqual(self.flow.complete(ticket, "UNVERIFIED").status, "PAUSED")
        self.assertEqual(self.flow.arm(self.scope, 1).reason, "HANDOFF_PENDING")
        self.assertEqual(self.flow.observe(self.event("another", format="binary", sequence=12)).status, "PAUSED")
        self.assertTrue(self.flow.metadata(self.scope)["in_flight"])

    def test_runtime_accepts_only_exact_v6_capability(self):
        capability = RUNTIME["SOURCE_CAPABILITY_CDP_DUAL_V6"]
        expected = (V6, V6, "nonreplaying_registration_cut")
        subject = NS(source=NS(capability=lambda _: copy.deepcopy(capability)))
        self.assertEqual(RUNTIME["_source_contract"](subject, "session"), expected)
        for changes in ({"verified": 1}, {"delivery_origin": "owned_cdp_websocket_binary"},
                        {"history_semantics": "all_new"}, {"complete_cohort": True}, {"extra": True}):
            invalid = {**capability, **changes}
            subject.source.capability = lambda _, value=invalid: value
            self.assertIsNone(RUNTIME["_source_contract"](subject, "session"))
        invalid = dict(capability)
        invalid.pop("loaded_id_exclusion")
        subject.source.capability = lambda _: invalid
        self.assertIsNone(RUNTIME["_source_contract"](subject, "session"))

    def test_runtime_prior_capabilities_keep_exact_existing_contracts(self):
        for name in ("SOURCE_CAPABILITY", "SOURCE_CAPABILITY_V2", "SOURCE_CAPABILITY_V3",
                     "SOURCE_CAPABILITY_CDP_V4", "SOURCE_CAPABILITY_CDP_BINARY_V5"):
            capability = RUNTIME[name]
            subject = NS(source=NS(capability=lambda _, value=capability: value))
            self.assertEqual(RUNTIME["_source_contract"](subject, "session")[0], capability["contract"])

    def test_runtime_v6_metadata_is_default_off_and_preserves_unknown_semantics(self):
        subject = NS(_runs={}, scheduler=self.flow)
        self.assertFalse(RUNTIME["metadata"](subject, "session")["enabled"])
        self.assertEqual(self.flow._shops, {})
        self.ready()
        run = NS(scope=self.scope, enabled=True, source_started=True, phase="RUNNING", reason="BASELINE_READY",
                 focus=None, cleanup_ok=True, held=(V6, "nonreplaying_registration_cut"),
                 last_focus_rejection=None, last_recheck_failure=None, realtime_buyer_callback_count=0)
        subject._runs["session"] = run
        metadata = RUNTIME["metadata"](subject, "session")
        self.assertTrue(metadata["ready"])
        self.assertEqual(metadata["delivery_contract"], V6)
        self.assertEqual(metadata["delivery_origin"], "owned_cdp_websocket_text_or_binary")
        self.assertFalse(metadata["created_after_enable_verified"])
        self.assertFalse(metadata["buyer_human_verified"])
        self.assertTrue(metadata["may_include_offline_delivery"])
        self.assertFalse(metadata["can_send"])
        self.assertNotIn(self.scope.shop_id, str(metadata))
        run.phase, run.enabled = "PAUSED", False
        self.assertFalse(RUNTIME["metadata"](subject, "session")["ready"])


if __name__ == "__main__":
    unittest.main()
