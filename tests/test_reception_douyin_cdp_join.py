"""CDP/MST correlation in synthetic owned pages; no WebEngine or platform IO."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from tests.test_reception_douyin_native_ingress import HARNESS as NATIVE_HARNESS

SOURCE = (Path(__file__).resolve().parents[1] / "core/reception_douyin_cdp_join.js").read_text("utf-8")
HARNESS = NATIVE_HARNESS.replace("durationMs:30000", "durationMs:30000,leaseMs:30000").replace(
    "results.push(run(a.action,c,account));", "results.push(run(a.action,c,a.candidate||null,account));").replace(
    "if(a.kind==='source'){context.im={...im};continue;}",
    "if(a.kind==='source'){context.Store.instance=mst({conversationsInfo:info});continue;}").replace(
    "if(a.kind==='model'){", "if(a.kind==='otherGroup'){Map.prototype.set.call(groups.data_,'OTHER_CONV',scalar(mst({map:backing([['OTHER_LOCAL',scalar(mst({serverId:'OFFICIAL_MESSAGE_NEW',conversationId:'OTHER_CONV'}))]])})));continue;}\n if(a.kind==='model'){")


def candidate(**changes):
    return dict(message_id="OFFICIAL_MESSAGE_NEW", conversation_id="OFFICIAL_CONVERSATION", shop_id="OFFICIAL_SHOP",
                wire_buyer_id=None, protocol_buyer=True, text="PRIVATE_BODY", sequence=11, **changes)


@unittest.skipUnless(shutil.which("node"), "Node required")
class DouyinCdpJoinTests(unittest.TestCase):
    def read(self, steps, source=SOURCE, harness=HARNESS):
        p = subprocess.run([shutil.which("node"), "-e", harness], input=json.dumps({"source": source, "steps": steps}),
                           encoding="utf-8", capture_output=True, check=True, timeout=10)
        self.assertNotIn("PRIVATE_", p.stdout)
        self.assertNotIn("LOCAL_KEY", p.stdout)
        raw = json.loads(p.stdout)
        self.assertEqual((raw["getters"], raw["business"], raw["subscribeCalls"], raw["unsubscribeCalls"]), (0, 0, 0, 0))
        for r in raw["results"]:
            self.assertEqual((r["schema_version"], r["source"], r["delivery_contract"], r["readonly"], r["can_send"], r["text_exported"]),
                             (1, "owned_cdp_mst_join", "owned_store_cdp_text_delivery_v4", True, False, False))
            if r["event"] is not None:
                self.assertEqual(set(r["event"]), {"shop_id", "buyer_id", "conversation_id", "message_id", "sequence"})
        return raw["results"]

    def test_preflight_no_slot_start_loaded_exclusion_and_original_frame_sequence(self):
        r = self.read([{"action": "preflight"}, {"action": "poll"}, {"action": "start"},
            {"kind": "model"}, {"action": "join", "candidate": candidate()}])
        self.assertEqual([x["status"] for x in r], ["READY", "BLOCKED", "STARTED", "JOINED"])
        self.assertFalse(r[0]["active"] or r[0]["loaded_id_exclusion_verified"])
        self.assertTrue(r[2]["loaded_id_exclusion_verified"])
        self.assertEqual(r[-1]["event"]["sequence"], 11)
        self.assertEqual(r[-1]["event"]["buyer_id"], "OFFICIAL_BUYER")

    def test_old_loaded_ids_and_a_second_delivery_of_one_official_id_are_excluded(self):
        old = candidate()
        old["message_id"] = "OFFICIAL_MESSAGE_OLD"
        r = self.read([{"action": "start"}, {"action": "join", "candidate": old}, {"kind": "model"},
            {"action": "join", "candidate": candidate()}, {"action": "join", "candidate": candidate()}])
        self.assertEqual([x["status"] for x in r], ["STARTED", "EXCLUDED", "JOINED", "EXCLUDED"])

    def test_pending_model_and_boolean_busy_do_not_manufacture_a_join(self):
        r = self.read([{"action": "start"}, {"action": "join", "candidate": candidate()},
            {"kind": "busy", "isInitPulling": True}, {"kind": "model"}, {"action": "join", "candidate": candidate()},
            {"kind": "busy", "isInitPulling": False}, {"action": "join", "candidate": candidate()}])
        self.assertEqual([x["status"] for x in r], ["STARTED", "PENDING", "BUSY", "JOINED"])
        self.assertTrue(all(x["event"] is None for x in r[:-1]))

    def test_duplicate_current_server_id_in_either_group_is_not_unique(self):
        for extra in ({"kind": "model"}, {"kind": "otherGroup"}):
            with self.subTest(extra=extra):
                r = self.read([{"action": "start"}, {"kind": "model"}, extra, {"action": "join", "candidate": candidate()}])
                self.assertEqual(r[-1]["status"], "ERROR")
                self.assertIsNone(r[-1]["event"])

    def test_model_identity_type_text_role_fake_and_wire_buyer_are_all_independent(self):
        changes = [{"fields": {"content": "OTHER_BODY"}}, {"fields": {"type": 7}}, {"fields": {"isFakeMessage": True}},
                   {"ext": {"sender_role": "2"}}, {"ext": {"shop_id": "OTHER_SHOP"}}]
        for change in changes:
            with self.subTest(change=change):
                r = self.read([{"action": "start"}, {"kind": "model", **change}, {"action": "join", "candidate": candidate()}])
                self.assertEqual(r[-1]["status"], "ERROR")
                self.assertIsNone(r[-1]["event"])
        bad = candidate()
        bad["wire_buyer_id"] = "OTHER_BUYER"
        r = self.read([{"action": "start"}, {"kind": "model"}, {"action": "join", "candidate": bad}])
        self.assertEqual(r[-1]["status"], "BLOCKED")

    def test_scope_expiry_stop_and_unknown_cache_flags_fail_closed(self):
        for change in ({"kind": "account", "value": False}, {"kind": "epoch"}, {"kind": "source"},
                       {"kind": "busy", "isPullingConversations": None}, {"kind": "clock", "value": 30001}):
            with self.subTest(change=change):
                r = self.read([{"action": "start"}, change, {"action": "poll"}])
                self.assertIn(r[-1]["status"], {"BLOCKED", "EXPIRED"})
                self.assertFalse(r[-1]["active"])
        r = self.read([{"action": "start"}, {"action": "stop"}, {"action": "poll"}, {"action": "start"}])
        self.assertEqual([x["status"] for x in r], ["STARTED", "STOPPED", "STOPPED", "STOPPED"])

    def test_unverified_candidate_and_historical_busy_start_are_rejected(self):
        c = candidate()
        c["protocol_buyer"] = False
        r = self.read([{"action": "start"}, {"action": "join", "candidate": c}])
        self.assertEqual(r[-1]["status"], "BLOCKED")
        r = self.read([{"kind": "busy", "isPullingConversations": True}, {"action": "start"}])
        self.assertEqual(r[-1]["status"], "BLOCKED")

    def test_same_slot_lease_renews_and_explicit_new_token_reopens_without_old_token_revival(self):
        r = self.read([{"action": "start"}, {"kind": "clock", "value": 29000}, {"action": "poll"},
            {"kind": "clock", "value": 30001}, {"action": "poll"}, {"action": "stop"},
            {"action": "start", "cfg": {"ownerToken": "b" * 32}},
            {"action": "poll"}, {"action": "poll", "cfg": {"ownerToken": "b" * 32}}])
        self.assertEqual([x["status"] for x in r], ["STARTED", "ACTIVE", "ACTIVE", "STOPPED", "STARTED", "BLOCKED", "ACTIVE"])
        self.assertTrue(r[-1]["active"])

    def test_spoofed_or_corrupted_same_brand_slot_never_executes_set_overrides(self):
        inject = """if(a.kind==='corruptSlot'){
 const s=Object.getOwnPropertyDescriptor(window,'__duoduo_cdp_join_v4__').value;
 if(a.mode==='object')s.retired={size:0,has(){business++;return false},[Symbol.iterator](){business++;return [][Symbol.iterator]()}};
 if(a.mode==='override'){Object.defineProperty(s.retired,'has',{value(){business++;return false}});Object.defineProperty(s.retired,Symbol.iterator,{value(){business++;return [][Symbol.iterator]()}});}
 if(a.mode==='accessor')Object.defineProperty(s,'active',{get:forbidden});
 continue;}\n"""
        harness = HARNESS.replace("if(a.kind==='clock')", inject + "if(a.kind==='clock')")
        for mode in ("object", "override", "accessor"):
            with self.subTest(mode=mode):
                r = self.read([{"action": "start"}, {"action": "stop"}, {"kind": "corruptSlot", "mode": mode},
                    {"action": "start", "cfg": {"ownerToken": "b" * 32}}], harness=harness)
                self.assertEqual(r[-1]["status"], "BLOCKED")
                self.assertEqual(r[-1]["diagnostics"], ["CDP_JOIN_SLOT_UNOWNED"])


if __name__ == "__main__":
    unittest.main()
