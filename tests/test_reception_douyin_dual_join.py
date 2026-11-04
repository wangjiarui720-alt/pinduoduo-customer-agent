"""V6 exact wire namespaces/current ObjectNodes; pure Node, no live IO."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from tests import test_reception_douyin_binary_join as fixtures


SOURCE = (Path(__file__).resolve().parents[1] / "core/reception_douyin_dual_join.js").read_text("utf-8")
HARNESS = fixtures.HARNESS.replace("__duoduo_cdp_binary_join_v5__", "__duoduo_cdp_dual_join_v6__")
HARNESS = HARNESS.replace(" if(a.kind==='clock')", """
 if(a.kind==='candidateAccessor'){Object.defineProperty(a.candidate,a.field,{get:forbidden});
  results.push(run('join',{...cfg},a.candidate,account));continue;}
 if(a.kind==='clock')""")


def binary_candidate(**changes):
    return {"format": "binary", **fixtures.candidate(**changes)}


def text_candidate(**changes):
    value = {"format": "text", "message_id": "OFFICIAL_MESSAGE_NEW", "conversation_id": "OFFICIAL_CONVERSATION",
        "shop_id": "OFFICIAL_SHOP", "sender_role": "1", "wire_buyer_id": "OFFICIAL_BUYER", "content": "PRIVATE_BODY", "sequence": 11}
    value.update(changes)
    return value


@unittest.skipUnless(shutil.which("node"), "Node required for dual join fixtures")
class DouyinDualJoinTests(unittest.TestCase):
    def read(self, steps, source=SOURCE):
        process = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": source, "steps": steps}), encoding="utf-8", capture_output=True, check=True, timeout=15)
        raw = json.loads(process.stdout)
        self.assertEqual((raw["getters"], raw["business"], raw["subscribeCalls"], raw["unsubscribeCalls"]), (0, 0, 0, 0))
        for private in ("PRIVATE_", "CLIENT_", "LOCAL_KEY", "OTHER_SENDER_NAMESPACE"):
            self.assertNotIn(private, process.stdout)
        for result in raw["results"]:
            self.assertEqual(set(result), fixtures.HEADER)
            self.assertEqual((result["source"], result["delivery_contract"]), ("owned_cdp_mst_dual_join", "owned_store_cdp_dual_delivery_v6"))
            self.assertEqual((result["readonly"], result["text_exported"], result["can_send"], result["private_payload"]), (True, False, False, True))
        return raw["results"]

    def test_text_waits_for_current_mst_and_exports_only_independent_official_event(self):
        rows = self.read([{"action": "start"}, {"action": "join", "candidate": text_candidate()},
            {"kind": "model"}, {"action": "join", "candidate": text_candidate()}])
        self.assertEqual([row["status"] for row in rows], ["STARTED", "PENDING", "JOINED"])
        self.assertEqual(rows[-1]["event"], {"shop_id": "OFFICIAL_SHOP", "buyer_id": "OFFICIAL_BUYER",
            "conversation_id": "OFFICIAL_CONVERSATION", "message_id": "OFFICIAL_MESSAGE_NEW", "sequence": 11})

    def test_binary_and_text_share_one_loaded_and_joined_official_id_set(self):
        for first, second in ((text_candidate(), binary_candidate()), (binary_candidate(), text_candidate())):
            with self.subTest(first=first["format"]):
                rows = self.read([{"action": "start"}, {"kind": "model"}, {"action": "join", "candidate": first},
                    {"action": "join", "candidate": {**second, "sequence": 12}}])
                self.assertEqual([row["status"] for row in rows], ["STARTED", "JOINED", "EXCLUDED"])
                self.assertIsNone(rows[-1]["event"])

    def test_both_formats_exclude_ids_loaded_before_the_shared_start(self):
        rows = self.read([{"action": "start"}, {"action": "join", "candidate": text_candidate(message_id="OFFICIAL_MESSAGE_OLD")},
            {"action": "join", "candidate": binary_candidate(client_message_id="CLIENT_OFFICIAL_MESSAGE_OLD")}])
        self.assertEqual([row["status"] for row in rows], ["STARTED", "EXCLUDED", "EXCLUDED"])

    def test_lazy_current_message_and_conversation_do_not_materialize_or_use_getters(self):
        for candidate in (text_candidate(), binary_candidate()):
            with self.subTest(format=candidate["format"]):
                row = self.read([{"action": "start"}, {"kind": "model"}, {"kind": "lazyModels"},
                    {"kind": "lazyConversation"}, {"action": "join", "candidate": candidate}])[-1]
                self.assertEqual(row["status"], "JOINED")

    def test_official_server_and_binary_client_namespaces_are_never_substituted(self):
        for candidate in (text_candidate(message_id="CLIENT_OFFICIAL_MESSAGE_NEW"),
                          binary_candidate(client_message_id="OFFICIAL_MESSAGE_NEW")):
            with self.subTest(format=candidate["format"]):
                self.assertEqual(self.read([{"action": "start"}, {"kind": "model"}, {"action": "join", "candidate": candidate}])[-1]["status"], "PENDING")

    def test_duplicate_official_server_or_binary_client_is_never_resolved_by_body(self):
        for candidate, duplicate in ((text_candidate(), {"id": "OFFICIAL_MESSAGE_NEW", "fields": {"id": "OTHER_CLIENT"}}),
                                     (binary_candidate(), {"id": "OFFICIAL_OTHER", "fields": {"id": "CLIENT_OFFICIAL_MESSAGE_NEW"}})):
            with self.subTest(format=candidate["format"]):
                row = self.read([{"action": "start"}, {"kind": "model"}, {"kind": "model", **duplicate},
                    {"action": "join", "candidate": candidate}])[-1]
                self.assertEqual(row["status"], "ERROR")
                self.assertIsNone(row["event"])

    def test_target_content_type_fake_shop_and_role_are_rechecked_for_each_format(self):
        for candidate in (text_candidate(), binary_candidate()):
            for change in ({"fields": {"content": "PRIVATE_DIFFERENT"}}, {"fields": {"type": 7}},
                           {"fields": {"isFakeMessage": True}}, {"ext": {"shop_id": "OTHER_SHOP"}}, {"ext": {"sender_role": "2"}}):
                with self.subTest(format=candidate["format"], change=change):
                    self.assertEqual(self.read([{"action": "start"}, {"kind": "model", **change},
                        {"action": "join", "candidate": candidate}])[-1]["status"], "ERROR")

    def test_text_optional_wire_buyer_must_not_conflict_with_current_conversation(self):
        for buyer, status in ((None, "JOINED"), ("OFFICIAL_BUYER", "JOINED"), ("OTHER_BUYER", "ERROR")):
            with self.subTest(buyer=buyer):
                self.assertEqual(self.read([{"action": "start"}, {"kind": "model"},
                    {"action": "join", "candidate": text_candidate(wire_buyer_id=buyer)}])[-1]["status"], status)

    def test_candidate_format_extra_fields_and_accessors_never_invoke_a_getter(self):
        for value in (text_candidate(format="binary"), binary_candidate(format="text"),
                      text_candidate(client_message_id="PRIVATE_CLIENT")):
            row = self.read([{"action": "start"}, {"kind": "model"}, {"action": "join", "candidate": value}])[-1]
            self.assertEqual(row["status"], "BLOCKED")
        for field in ("format", "shop_id", "content"):
            self.assertEqual(self.read([{"action": "start"}, {"kind": "model"},
                {"kind": "candidateAccessor", "field": field, "candidate": text_candidate()}])[-1]["status"], "BLOCKED")

    def test_post_account_model_replacement_or_mutation_invalidates_both_formats(self):
        for candidate in (text_candidate(), binary_candidate()):
            for mode in ("body", "materialize", "conversationChild"):
                with self.subTest(format=candidate["format"], mode=mode):
                    row = self.read([{"action": "start"}, {"kind": "model"}, {"kind": "lazyModels"}, {"kind": "lazyConversation"},
                        {"kind": "mutateDuringAccount", "mode": mode}, {"action": "join", "candidate": candidate}])[-1]
                    self.assertEqual(row["status"], "ERROR")

    def test_same_document_account_root_and_busy_guards_are_preserved(self):
        for change in ({"kind": "account", "value": False}, {"kind": "epoch"}, {"kind": "route"}, {"kind": "source"}):
            row = self.read([{"action": "start"}, {"kind": "model"}, change, {"action": "join", "candidate": text_candidate()}])[-1]
            self.assertNotEqual(row["status"], "JOINED")
        row = self.read([{"action": "start"}, {"kind": "model"}, {"kind": "busy", "isInitPulling": True},
            {"action": "join", "candidate": text_candidate()}])[-1]
        self.assertEqual(row["status"], "BUSY")

    def test_original_operation_budget_and_owner_token_retirement_are_preserved(self):
        limited = SOURCE.replace("ops:500000", "ops:2")
        self.assertEqual(self.read([{"action": "start"}], source=limited)[-1]["diagnostics"], ["CDP_JOIN_BUDGET_EXCEEDED"])
        rows = self.read([{"action": "start"}, {"action": "stop"},
            {"action": "start", "cfg": {"ownerToken": "b" * 32}}, {"action": "start"}])
        self.assertNotEqual(rows[-1]["status"], "STARTED")
