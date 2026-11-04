"""V5 binary private candidates/current ObjectNodes, synthetic pages only."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from tests.test_reception_douyin_native_ingress import HARNESS as BASE_HARNESS

SOURCE = (Path(__file__).resolve().parents[1] / "core/reception_douyin_binary_join.js").read_text("utf-8")
SLOT = "__duoduo_cdp_binary_join_v5__"
HEADER = {"schema_version", "platform", "source", "delivery_contract", "private_payload", "readonly", "text_exported", "can_send",
          "action", "status", "document_epoch", "account_verified", "source_verified", "document_matches", "active",
          "loaded_id_exclusion_verified", "loaded_id_count", "event", "diagnostics"}
HARNESS = BASE_HARNESS.replace("durationMs:30000", "leaseMs:30000").replace(
    "mst({serverId:id,", "mst({id:'CLIENT_'+id,sender:'OTHER_SENDER_NAMESPACE',serverId:id,").replace(
    "serviceEntityId:shop", "serviceEntityId:''", 1).replace(
    "Map.prototype.set.call(models.data_,key,scalar(o));", "const e=scalar(o);Object.defineProperty(e.value_,'_initialSnapshot',{get:forbidden});Map.prototype.set.call(models.data_,key,e);").replace(
    "results.push(run(a.action,c,account));", "results.push(run(a.action,c,a.candidate||null,account));").replace(
    "if(a.kind==='source'){context.im={...im};continue;}",
    "if(a.kind==='source'){context.Store.instance=mst({conversationsInfo:info});continue;}")
HARNESS = HARNESS.replace("const account=()=>({", r"""
let accountMutation=null,mutationCalls=0;
const admin=o=>o[Object.getOwnPropertySymbols(o)[0]].values_;
const messageNode=index=>Map.prototype.get.call(models.data_,'LOCAL_KEY_'+index).value_;
function lazy(entry,original,names){const node=entry.value_;node._childNodes={};
 for(const name of names)if(Map.prototype.has.call(admin(original),name))node._childNodes[name]=Map.prototype.get.call(admin(original),name).value_;
 node.storedValue=undefined;Object.defineProperty(node,'_snapshotComputed',{get:forbidden});
 node.getValue=()=>{business++;throw Error('PRIVATE_MATERIALIZE');};return node;}
const account=()=>{if(accountMutation&&++mutationCalls===(accountMutation.at||2)){
 const a=accountMutation;accountMutation=null;
 if(a.mode==='sameChild'){const node=messageNode(held.length-1);node._childNodes.id={storedValue:'CLIENT_OFFICIAL_MESSAGE_NEW'};}
 if(a.mode==='materialize')messageNode(held.length-1).storedValue=held[held.length-1];
 if(a.mode==='conversationChild'){const node=Map.prototype.get.call(conversations.data_,conv).value_;node._childNodes.buyerId={storedValue:buyer};}
 if(a.mode==='lateDuplicate')model('OFFICIAL_OTHER_SERVER',{id:'CLIENT_OFFICIAL_MESSAGE_NEW'});
 if(a.mode==='body')leaf(held[held.length-1],'content').storedValue='PRIVATE_CHANGED_BODY';
 if(a.mode==='clock')now=30001;
 if(a.mode==='stop')run('stop',{...cfg},null,account);
 if(a.mode==='otherStart')run('start',{...cfg,ownerToken:'b'.repeat(32)},null,account);
 if(a.mode==='root')context.Store.instance=mst({conversationsInfo:info});
 }return ({""").replace("identity:{shop_id:shop,operator_id:operator}});", "identity:{shop_id:shop,operator_id:operator}});};", 1)
EXTRA_STEPS = r"""
 if(a.kind==='lazyModels'){let count=0;for(const entry of Map.prototype.values.call(models.data_)){
  if(a.count!==undefined&&count>=a.count)break;count++;if(entry.value_.storedValue!==undefined)
   lazy(entry,entry.value_.storedValue,['id','serverId','conversationId','content','sender','type','isFakeMessage','ext']);}continue;}
 if(a.kind==='lazyConversation'){const entry=Map.prototype.get.call(conversations.data_,conv);lazy(entry,conversation,['id','buyerId','serviceEntityId']);continue;}
 if(a.kind==='deleteField'){const index=a.index===undefined?held.length-1:a.index,node=messageNode(index);
  if(node.storedValue===undefined)delete node._childNodes[a.field];else Map.prototype.delete.call(admin(held[index]),a.field);continue;}
 if(a.kind==='extDelete'){delete leaf(held[held.length-1],'ext').storedValue[a.field];continue;}
 if(a.kind==='extAccessor'){Object.defineProperty(leaf(held[held.length-1],'ext').storedValue,a.field,{get:forbidden});continue;}
 if(a.kind==='mutateDuringAccount'){accountMutation=a;mutationCalls=0;continue;}
 if(a.kind==='otherGroup'){
  const m=mst({id:a.client||'OTHER_CLIENT',serverId:a.server||'OFFICIAL_OTHER_SERVER',conversationId:'OTHER_CONV'});
  Map.prototype.set.call(groups.data_,'OTHER_CONV',scalar(mst({map:backing([['OTHER_LOCAL',scalar(m)]])})));continue;}
 if(a.kind==='corruptSlot'){const s=Object.getOwnPropertyDescriptor(window,'__duoduo_cdp_binary_join_v5__').value;
  if(a.mode==='object')s.retired={has(){business++;return false;}};
  if(a.mode==='accessor')Object.defineProperty(s,'active',{get:forbidden});continue;}
 if(a.kind==='accessorSlot'){Object.defineProperty(window,'__duoduo_cdp_binary_join_v5__',{get:forbidden,configurable:true});continue;}
"""
HARNESS = HARNESS.replace(" if(a.kind==='clock')", EXTRA_STEPS + " if(a.kind==='clock')")


def candidate(**changes):
    value = dict(client_message_id="CLIENT_OFFICIAL_MESSAGE_NEW", shop_id="OFFICIAL_SHOP", sender_role="1",
                 security_conversation_id="OFFICIAL_CONVERSATION", security_biz_conversation_id="OFFICIAL_CONVERSATION",
                 wire_type="text", content="PRIVATE_BODY", sequence=11)
    value.update(changes)
    return value


@unittest.skipUnless(shutil.which("node"), "Node required for pure binary join fixtures")
class DouyinBinaryJoinTests(unittest.TestCase):
    def read(self, steps, source=SOURCE, **options):
        process = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": source, "steps": steps, **options}),
            encoding="utf-8", capture_output=True, check=True, timeout=15)
        for private in ("PRIVATE_", "CLIENT_", "LOCAL_KEY", "OTHER_SENDER_NAMESPACE"):
            self.assertNotIn(private, process.stdout)
        raw = json.loads(process.stdout)
        self.assertEqual((raw["getters"], raw["business"], raw["subscribeCalls"], raw["unsubscribeCalls"]), (0, 0, 0, 0))
        for result in raw["results"]:
            self.assertEqual(set(result), HEADER)
            self.assertEqual((result["schema_version"], result["platform"], result["source"], result["delivery_contract"]),
                (1, "douyin", "owned_cdp_mst_binary_join", "owned_store_cdp_binary_delivery_v5"))
            self.assertEqual((result["readonly"], result["text_exported"], result["can_send"], result["private_payload"]), (True, False, False, True))
            if result["event"] is not None:
                self.assertEqual(set(result["event"]), {"shop_id", "buyer_id", "conversation_id", "message_id", "sequence"})
                self.assertEqual(result["status"], "JOINED")
        return raw["results"]

    def joined(self, extra=(), changes=None):
        return self.read([{"action": "start"}, {"kind": "model"}, *extra,
                          {"action": "join", "candidate": candidate(**(changes or {}))}])[-1]

    def test_preflight_is_passive_and_join_emits_independent_official_ids_only(self):
        results = self.read([{"action": "preflight"}, {"action": "poll"}, {"action": "start"},
                             {"kind": "model"}, {"action": "join", "candidate": candidate()}])
        self.assertEqual([r["status"] for r in results], ["READY", "BLOCKED", "STARTED", "JOINED"])
        self.assertFalse(results[0]["active"] or results[0]["loaded_id_exclusion_verified"])
        self.assertEqual(results[-1]["event"], dict(shop_id="OFFICIAL_SHOP", buyer_id="OFFICIAL_BUYER",
            conversation_id="OFFICIAL_CONVERSATION", message_id="OFFICIAL_MESSAGE_NEW", sequence=11))

    def test_loaded_official_ids_and_repeat_delivery_are_excluded(self):
        results = self.read([{"action": "start"}, {"action": "join", "candidate": candidate(client_message_id="CLIENT_OFFICIAL_MESSAGE_OLD")},
            {"kind": "model"}, {"action": "join", "candidate": candidate()}, {"action": "join", "candidate": candidate(sequence=12)}])
        self.assertEqual([r["status"] for r in results], ["STARTED", "EXCLUDED", "JOINED", "EXCLUDED"])

    def test_current_lazy_messages_and_conversation_work_without_sender_or_service_equalities(self):
        result = self.joined([{"kind": "lazyModels"}, {"kind": "lazyConversation"}, {"kind": "deleteField", "field": "sender"}])
        self.assertEqual(result["status"], "JOINED")
        # The fixture service is empty and sender uses another namespace; neither is inferred.
        self.assertEqual(result["event"]["buyer_id"], "OFFICIAL_BUYER")

    def test_one_missing_model_ext_conversation_is_allowed_but_no_matching_one_is_not(self):
        for key in ("security_conversation_id", "security_biz_conversation_id"):
            with self.subTest(key=key):
                self.assertEqual(self.joined([{"kind": "extDelete", "field": key}])["status"], "JOINED")
        result = self.joined([{"kind": "extDelete", "field": key} for key in ("security_conversation_id", "security_biz_conversation_id")])
        self.assertEqual(result["status"], "ERROR")

    def test_present_ext_empty_conflicting_or_accessor_fields_are_rejected(self):
        for key in ("security_conversation_id", "security_biz_conversation_id"):
            for value in ("", None, "OTHER_CONVERSATION"):
                with self.subTest(key=key, value=value):
                    result = self.read([{"action": "start"}, {"kind": "model", "ext": {key: value}}, {"action": "join", "candidate": candidate()}])[-1]
                    self.assertEqual(result["status"], "ERROR")
            self.assertEqual(self.joined([{"kind": "extAccessor", "field": key}])["status"], "ERROR")

    def test_candidate_exact_keys_roles_types_scope_and_original_sequence_are_required(self):
        for key, value in (("client_message_id", "unknown"), ("shop_id", "OTHER_SHOP"), ("sender_role", "2"),
                           ("security_conversation_id", "OTHER_CONVERSATION"), ("wire_type", "image"),
                           ("content", ""), ("sequence", True), ("sequence", 0), ("sequence", 1.2)):
            with self.subTest(key=key, value=value):
                self.assertEqual(self.joined(changes={key: value})["status"], "BLOCKED")
        self.assertEqual(self.joined(changes={"message_id": "FORGED_OFFICIAL_ID"})["status"], "BLOCKED")

    def test_client_and_official_id_duplicates_in_other_groups_reject_atomically(self):
        for extra in ({"kind": "otherGroup", "client": "CLIENT_OFFICIAL_MESSAGE_NEW"},
                      {"kind": "otherGroup", "server": "OFFICIAL_MESSAGE_NEW"}):
            with self.subTest(extra=extra):
                result = self.joined([extra])
                self.assertEqual(result["status"], "ERROR")
                self.assertIsNone(result["event"])

    def test_target_body_type_fake_extshop_role_and_current_buyer_remain_required(self):
        for change in ({"fields": {"content": "OTHER_BODY"}}, {"fields": {"type": 7}}, {"fields": {"isFakeMessage": True}},
                       {"ext": {"shop_id": "OTHER_SHOP"}}, {"ext": {"sender_role": "2"}}):
            with self.subTest(change=change):
                result = self.read([{"action": "start"}, {"kind": "model", **change}, {"action": "join", "candidate": candidate()}])[-1]
                self.assertEqual(result["status"], "ERROR")
        self.assertEqual(self.joined([{"kind": "buyer", "value": ""}])["status"], "PENDING")

    def test_full_scan_still_requires_every_current_id_server_and_conversation(self):
        for field in ("id", "serverId", "conversationId"):
            with self.subTest(field=field):
                result = self.read([{"kind": "deleteField", "index": 0, "field": field}, {"action": "start"}])[-1]
                self.assertEqual(result["status"], "ERROR")
                self.assertFalse(result["active"])
                self.assertEqual(self.joined([{"kind": "lazyModels"}, {"kind": "deleteField", "index": 0, "field": field}])["status"], "ERROR")

    def test_pending_and_boolean_busy_never_manufacture_a_delivery(self):
        results = self.read([{"action": "start"}, {"action": "join", "candidate": candidate()},
            {"kind": "busy", "isInitPulling": True}, {"kind": "model"}, {"action": "join", "candidate": candidate()},
            {"kind": "busy", "isInitPulling": False}, {"action": "join", "candidate": candidate()}])
        self.assertEqual([r["status"] for r in results], ["STARTED", "PENDING", "BUSY", "JOINED"])
        self.assertTrue(all(r["event"] is None for r in results[:-1]))

    def test_account_document_route_source_unknown_flags_and_expiry_retire(self):
        for change in ({"kind": "account", "value": False}, {"kind": "epoch"}, {"kind": "route"}, {"kind": "source"},
                       {"kind": "busy", "isPullingConversations": None}, {"kind": "clock", "value": 30001}):
            with self.subTest(change=change):
                result = self.read([{"action": "start"}, change, {"action": "poll"}])[-1]
                self.assertIn(result["status"], {"BLOCKED", "EXPIRED"})
                self.assertFalse(result["active"])

    def test_lease_renewal_and_tombstones_do_not_revive_old_tokens(self):
        results = self.read([{"action": "start"}, {"kind": "clock", "value": 29000}, {"action": "poll"},
            {"kind": "clock", "value": 30001}, {"action": "poll"}, {"action": "stop"}, {"action": "start"},
            {"action": "start", "cfg": {"ownerToken": "b" * 32}}, {"action": "poll"},
            {"action": "poll", "cfg": {"ownerToken": "b" * 32}}])
        self.assertEqual([r["status"] for r in results], ["STARTED", "ACTIVE", "ACTIVE", "STOPPED", "STOPPED", "STARTED", "BLOCKED", "ACTIVE"])

    def test_slot_corruption_and_accessor_do_not_invoke_application_code(self):
        for mode in ("object", "accessor"):
            with self.subTest(mode=mode):
                result = self.read([{"action": "start"}, {"kind": "corruptSlot", "mode": mode}, {"action": "poll"}])[-1]
                self.assertEqual(result["diagnostics"], ["CDP_JOIN_SLOT_UNOWNED"])
        self.assertEqual(self.read([{"kind": "accessorSlot"}, {"action": "start"}])[-1]["diagnostics"], ["CDP_JOIN_SLOT_UNOWNED"])

    def test_same_value_child_replacement_materialization_and_conversation_change_reject(self):
        for mode in ("sameChild", "materialize", "conversationChild", "lateDuplicate", "body", "root"):
            with self.subTest(mode=mode):
                result = self.joined([{"kind": "lazyModels"}, {"kind": "lazyConversation"}, {"kind": "mutateDuringAccount", "mode": mode}])
                self.assertIn(result["status"], {"ERROR", "BLOCKED"})
                self.assertIsNone(result["event"])

    def test_post_account_expiry_and_synchronous_stop_cannot_publish(self):
        self.assertEqual(self.joined([{"kind": "mutateDuringAccount", "mode": "clock"}])["status"], "EXPIRED")
        result = self.joined([{"kind": "mutateDuringAccount", "mode": "stop"}])
        self.assertEqual(result["status"], "STOPPED")
        self.assertIsNone(result["event"])

    def test_reentrant_start_cannot_overwrite_the_new_owner_slot(self):
        results = self.read([{"kind": "mutateDuringAccount", "mode": "otherStart", "at": 1},
                             {"action": "start"}, {"action": "poll", "cfg": {"ownerToken": "b" * 32}}])
        self.assertEqual([r["status"] for r in results], ["BLOCKED", "ACTIVE"])
        self.assertEqual(results[0]["diagnostics"], ["CDP_JOIN_SLOT_UNOWNED"])
        self.assertFalse(results[0]["active"])
        self.assertTrue(results[1]["active"])

    def test_budget_and_configuration_fail_closed_without_partial_loaded_proof(self):
        limited = SOURCE.replace("ops:500000", "ops:50")
        self.assertEqual(self.read([{"action": "start"}], source=limited)[-1]["diagnostics"], ["CDP_JOIN_BUDGET_EXCEEDED"])
        for cfg in ({"leaseMs": True}, {"documentEpoch": None}, {"extra": "PRIVATE_CREDENTIAL"}):
            with self.subTest(cfg=cfg):
                self.assertEqual(self.read([{"action": "start", "cfg": cfg}])[-1]["diagnostics"], ["CDP_JOIN_CONFIG_INVALID"])


if __name__ == "__main__":
    unittest.main()
