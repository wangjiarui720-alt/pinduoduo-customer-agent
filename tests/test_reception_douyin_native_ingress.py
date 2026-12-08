"""Owned native Subject/MST fixtures only. No Qt, profiles, model or network."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest


SOURCE = (Path(__file__).resolve().parents[1] / "core" / "reception_douyin_native_ingress_v2.js").read_text(encoding="utf-8")
HEADER = {
    "schema_version", "platform", "source", "delivery_contract", "private_payload", "readonly", "text_exported", "can_send",
    "action", "status", "owner_token", "document_epoch", "account_verified", "source_verified", "document_matches", "active",
    "subscription_installed", "handle_verified", "unsubscribe_called", "cleanup_verified", "start_acknowledged",
    "loaded_id_exclusion_verified", "loaded_id_count", "registration_cut", "last_sequence", "pending_count", "events",
    "diagnostics", "cleanup_reason",
}

HARNESS = r"""
const fs=require('fs'),p=JSON.parse(fs.readFileSync(0,'utf8'));
let getters=0,business=0,subscribeCalls=0,unsubscribeCalls=0,now=0,timerId=0,accountOk=true,callback=null,oldCallback=null;
const timers=new Map(),held=[];
const forbidden=()=>{getters++;throw Error('PRIVATE_GETTER_BODY');};
const scalar=value=>({value_:{storedValue:value}});
function mst(fields){const o={},values_=new Map();for(const k of Object.keys(fields)){
 values_.set(k,scalar(fields[k]));Object.defineProperty(o,k,{get:forbidden});}
 Object.defineProperty(o,Symbol('mobx administration'),{value:{values_}});return o;}
const leaf=(o,k)=>o[Object.getOwnPropertySymbols(o)[0]].values_.get(k).value_;
function backing(entries){const m=new Map(entries);Object.defineProperty(m,'get',{value:()=>{business++;throw Error('BUSINESS');}});
 Object.defineProperty(m,'size',{get:forbidden});return {data_:m};}
const shop='OFFICIAL_SHOP',operator='OFFICIAL_OPERATOR',conv='OFFICIAL_CONVERSATION',buyer='OFFICIAL_BUYER';
const ext=()=>({shop_id:shop,sender_role:'1',security_conversation_id:conv,security_biz_conversation_id:conv});
const models=backing([]),groups=backing([[conv,scalar(mst({map:models}))]]),conversation=mst({id:conv,buyerId:buyer,serviceEntityId:shop});
const conversations=backing([[conv,scalar(conversation)]]);
const info=mst({isInitPulling:false,isPullingConversations:false,conversationMap:conversations,messagesByConversationId:groups});
const root=mst({conversationsInfo:info});
function model(id,over={},lazy=false){const o=mst({serverId:id,conversationId:conv,content:'PRIVATE_BODY',type:1000,isFakeMessage:false,ext:ext(),...over});
 const key='LOCAL_KEY_'+held.length;
 Map.prototype.set.call(models.data_,key,scalar(o));
 if(lazy){const node=Map.prototype.get.call(models.data_,key).value_;
  node._childNodes=Object.fromEntries(Object.getOwnPropertyNames(o).map(k=>[k,leaf(o,k)]));
  node.storedValue=undefined;}
 held.push(o);return o;}
model('OFFICIAL_MESSAGE_OLD',{},p.initialLazy===true);
const stream={closed:false,isStopped:false,observers:[]};
const streamProto={
 _subscribe(x){if(this.closed)throw Error('closed');return this.hasError?x.error(this.thrownError):this.isStopped?x.complete():(this.observers.push(x),{});},
 subscribe(fn){subscribeCalls++;callback=fn;if(p.installCallback)fn(raw('OFFICIAL_MESSAGE_SYNC'));
  if(p.busyDuringInstall)leaf(info,'isPullingConversations').storedValue=true;
  if(p.subscribeThrows)throw Error('PRIVATE_SUBSCRIBE_ERROR');
  if(p.invalidHandle)return {};
  const handle={closed:false,unsubscribe(){unsubscribeCalls++;if(p.unsubscribeThrows)throw Error('PRIVATE_UNSUBSCRIBE_ERROR');
   if(p.unsubscribeCallback)fn(raw('OFFICIAL_MESSAGE_LATE'));if(!p.unclosedHandle)this.closed=true;}};
  if(p.handleGetter)Object.defineProperty(handle,'unsubscribe',{get:forbidden});return handle;}
};Object.setPrototypeOf(stream,streamProto);
const im={_message$:stream,pigeonIM:{},
 createUser(){this.pigeonIM.onMessageReceive(e=>this._message$.next(e));},
 pullMessages(){business++;throw Error('BUSINESS');},sendText(){business++;throw Error('BUSINESS');}};
const context={Store:{instance:root},im};
globalThis.window={__monaGlobalStore:{data:{initContextData:context}}};
globalThis.location={protocol:'https:',hostname:'im.jinritemai.com',port:'',pathname:'/pc_seller_v2/main/workspace'};
globalThis.performance={timeOrigin:1700000000000,now:()=>now};
globalThis.setTimeout=(fn,ms)=>{const n=++timerId;timers.set(n,{fn,ms});return n;};
globalThis.clearTimeout=n=>timers.delete(n);
globalThis.fetch=()=>{business++;throw Error('NETWORK');};
globalThis.document=new Proxy({},{get(){business++;throw Error('DOM');}});
const account=()=>({schema_version:1,platform:'douyin',account_identity_verified:accountOk,account_diagnostics:[],identity:{shop_id:shop,operator_id:operator}});
const cfg={shopId:shop,operatorId:operator,ownerToken:'a'.repeat(32),durationMs:30000,documentEpoch:String(performance.timeOrigin)};
function raw(id,over={}){return {serverId:id,content:'PRIVATE_BODY',type:1000,ext:ext(),...over};}
if(p.case==='streamGetter')Object.defineProperty(im,'_message$',{get:forbidden});
if(p.case==='bridgeString')im.createUser=function(){return 'this.pigeonIM.onMessageReceive(e=>this._message$.next(e))';};
if(p.case==='bridgeComment')im.createUser=function(){/*this.pigeonIM.onMessageReceive(e=>this._message$.next(e))*/};
if(p.case==='replayPrimitive')streamProto._subscribe=function(fn){this._buffer.forEach(fn);this.observers.push(fn);};
if(p.case==='unknownReady')leaf(info,'isInitPulling').storedValue=undefined;
if(['coldEmpty','missingGroupsWithConversations','opaqueColdGroups'].includes(p.case)){
 if(p.case!=='missingGroupsWithConversations')Map.prototype.clear.call(conversations.data_);
 leaf(info,'messagesByConversationId').storedValue=undefined;
 if(p.case==='opaqueColdGroups')Object.defineProperty(leaf(info,'messagesByConversationId'),'storedValue',{get:forbidden});
}
if(p.case==='missingLoadedMap')leaf(Map.prototype.get.call(groups.data_,conv).value_.storedValue,'map').storedValue=undefined;
if(p.case==='invalidOldId')leaf(held[0],'serverId').storedValue=' unknown ';
if(p.case==='rootGetter')Object.defineProperty(window,'__monaGlobalStore',{get:forbidden});
const run=eval(p.source),results=[];
for(const a of (p.steps||[{action:'preflight'}])){
 if(a.kind==='legacyStart'){eval(p.legacySource)('start',{...cfg,...a.cfg},account);continue;}
 if(a.kind==='clock'){now=a.value;continue;}
 if(a.kind==='account'){accountOk=a.value;continue;}
 if(a.kind==='epoch'){performance.timeOrigin+=1;continue;}
 if(a.kind==='route'){location.pathname='/login/common';continue;}
 if(a.kind==='source'){context.im={...im};continue;}
 if(a.kind==='ready'){leaf(info,'isInitPulling').storedValue=a.value;continue;}
 if(a.kind==='busy'){for(const k of ['isInitPulling','isPullingConversations'])if(Object.hasOwn(a,k))leaf(info,k).storedValue=a[k];continue;}
 if(a.kind==='hydrate'){
  Map.prototype.set.call(conversations.data_,conv,scalar(conversation));
  leaf(info,'messagesByConversationId').storedValue=groups;continue;}
 if(a.kind==='replaceGroups'){leaf(info,'messagesByConversationId').storedValue=backing([]);continue;}
 if(a.kind==='holdCallback'){oldCallback=callback;continue;}
 if(a.kind==='oldCallback'){if(oldCallback)oldCallback(raw('OFFICIAL_MESSAGE_OLD_OWNER'));continue;}
 if(a.kind==='timer'){for(const t of [...timers.values()])t.fn();continue;}
 if(a.kind==='diagnosticTamper'){const s=Object.getOwnPropertyDescriptor(window,'__duoduo_native_ingress_v3__').value;
  Object.defineProperty(s.diagnostic_counters,'invalid_server',{value:0,writable:false});continue;}
 if(a.kind==='callback'){
  const over={...a.raw};if(a.ext)over.ext={...ext(),...a.ext};if(a.rawAccessor){over.ext=ext();Object.defineProperty(over.ext,a.rawAccessor,{get:forbidden});}
  if(a.omitExt){over.ext=over.ext||ext();for(const k of a.omitExt)delete over.ext[k];}
  if(a.undefinedExt){over.ext=over.ext||ext();over.ext[a.undefinedExt]=undefined;}
  if(callback)callback(raw(a.id||'OFFICIAL_MESSAGE_NEW',over));continue;}
 if(a.kind==='model'){
  const over={...a.fields};if(a.ext)over.ext={...ext(),...a.ext};
  if(a.omitExt){over.ext=over.ext||ext();for(const k of a.omitExt)delete over.ext[k];}
  if(a.extAccessor){over.ext=over.ext||ext();Object.defineProperty(over.ext,a.extAccessor,{get:forbidden});}
  const m=model(a.id||'OFFICIAL_MESSAGE_NEW',over,a.lazy===true);
  if(a.accessor)Object.defineProperty(leaf(m,a.accessor),'storedValue',{get:forbidden});continue;}
 if(a.kind==='buyer'){leaf(conversation,'buyerId').storedValue=a.value;continue;}
 const c={...cfg,...a.cfg};results.push(run(a.action,c,account));
}
const state=Object.getOwnPropertyDescriptor(window,'__duoduo_native_ingress_v3__')?.value;
const counts=state?.diagnostic_counters||null;
process.stdout.write(JSON.stringify({results,getters,business,subscribeCalls,unsubscribeCalls,timerCount:timers.size,counts}));
"""


@unittest.skipUnless(shutil.which("node"), "Node required for native ingress fixtures")
class DouyinNativeIngressTests(unittest.TestCase):
    def test_delayed_numbered_replay_keeps_owned_listener_alive_without_consuming_twice(self):
        for original_has_event in (False, True):
            with self.subTest(original_has_event=original_has_event):
                first = ([{"kind": "callback", "id": "OFFICIAL_MESSAGE_FIRST"},
                          {"kind": "model", "id": "OFFICIAL_MESSAGE_FIRST"}]
                         if original_has_event else [])
                out = self.run_case([
                    {"action": "start", "cfg": {"pollId": 0}}, *first,
                    {"action": "poll", "cfg": {"pollId": 1}},
                    {"kind": "clock", "value": 25000},
                    {"action": "poll", "cfg": {"pollId": 1}},
                    {"kind": "clock", "value": 31000}, {"kind": "timer"},
                    {"kind": "callback", "id": "OFFICIAL_MESSAGE_SECOND"},
                    {"kind": "model", "id": "OFFICIAL_MESSAGE_SECOND"},
                    {"action": "poll", "cfg": {"pollId": 2}},
                    {"action": "poll", "cfg": {"pollId": 3}},
                    {"action": "stop"},
                ])
                start, original, replay, following, idle, stopped = out["results"]
                self.assertEqual(original, replay)
                self.assertEqual(following["status"], "ACTIVE")
                self.assertEqual(following["poll_id"], 2)
                self.assertEqual([e["message_id"] for e in following["events"]],
                                 ["OFFICIAL_MESSAGE_SECOND"])
                self.assertEqual(idle["events"], [])
                self.assertEqual(stopped["exported_count"], 1 + int(original_has_event))
                self.assertEqual(stopped["registration_cut"], start["registration_cut"])
                self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"]), (1, 1))

    def test_rejected_numbered_replay_never_renews_the_listener(self):
        cases = (
            ([{"kind": "busy", "isPullingConversations": True}],
             {"pollId": 1}, "INGRESS_CACHE_NOT_READY"),
            ([], {"pollId": 3}, "INGRESS_CONFIG_INVALID"),
            ([], {"pollId": 1, "durationMs": 300001}, "INGRESS_CONFIG_INVALID"),
        )
        for changes, replay_cfg, diagnostic in cases:
            with self.subTest(diagnostic=diagnostic, cfg=replay_cfg):
                out = self.run_case([
                    {"action": "start", "cfg": {"pollId": 0}},
                    {"kind": "callback"}, {"kind": "model"},
                    {"action": "poll", "cfg": {"pollId": 1}},
                    {"kind": "clock", "value": 25000}, *changes,
                    {"action": "poll", "cfg": replay_cfg},
                    {"kind": "busy", "isPullingConversations": False},
                    {"kind": "clock", "value": 30000}, {"kind": "timer"},
                    {"action": "poll", "cfg": {"pollId": 2}},
                ])
                self.assertIn(diagnostic, out["results"][2]["diagnostics"])
                self.assertEqual(out["results"][-1]["status"], "EXPIRED")
                self.assertEqual(out["unsubscribeCalls"], 1)

    def test_numbered_replay_never_revives_expired_or_changed_ownership(self):
        for change in ({"kind": "clock", "value": 30000},
                       {"kind": "account", "value": False}, {"kind": "epoch"},
                       {"kind": "route"}, {"kind": "source"}):
            with self.subTest(change=change):
                out = self.run_case([
                    {"action": "start", "cfg": {"pollId": 0}},
                    {"action": "poll", "cfg": {"pollId": 1}}, change,
                    {"action": "poll", "cfg": {"pollId": 1}},
                ])
                rejected = out["results"][-1]
                self.assertFalse(rejected["active"])
                self.assertEqual(rejected["events"], [])
                self.assertIsNone(rejected["poll_id"])
                self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"]), (1, 1))

    def test_numbered_poll_replays_the_same_result_until_the_next_poll(self):
        out = self.run_case([
            {"action": "start", "cfg": {"pollId": 0}},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_FIRST"},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_FIRST"},
            {"action": "poll", "cfg": {"pollId": 1}},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_SECOND"},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_SECOND"},
            {"action": "poll", "cfg": {"pollId": 1}},
            {"action": "poll", "cfg": {"pollId": 3}},
            {"action": "poll", "cfg": {"pollId": 2}},
            {"action": "stop"},
        ])
        start, original, replay, skipped, following, stopped = out["results"]
        self.assertEqual(start["poll_replay"], "owned-poll-replay-v1")
        self.assertEqual(original["poll_id"], 1)
        self.assertEqual(original, replay)
        self.assertEqual([e["message_id"] for e in original["events"]], ["OFFICIAL_MESSAGE_FIRST"])
        self.assertEqual(skipped["events"], [])
        self.assertEqual(following["poll_id"], 2)
        self.assertEqual([e["message_id"] for e in following["events"]], ["OFFICIAL_MESSAGE_SECOND"])
        self.assertEqual(stopped["exported_count"], 2)

    def test_numbered_poll_cannot_replay_after_account_change(self):
        out = self.run_case([
            {"action": "start", "cfg": {"pollId": 0}},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_X"},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_X"},
            {"action": "poll", "cfg": {"pollId": 1}},
            {"kind": "account", "value": False},
            {"action": "poll", "cfg": {"pollId": 1}},
        ])
        self.assertEqual(len(out["results"][1]["events"]), 1)
        self.assertEqual(out["results"][-1]["events"], [])
        self.assertIn("INGRESS_ACCOUNT_CHANGED", out["results"][-1]["diagnostics"])

    def test_expired_numbered_poll_has_no_number_but_stop_reports_durable_handoff_shape(self):
        out = self.run_case([
            {"action": "start", "cfg": {"pollId": 0}},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_X"},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_X"},
            {"action": "poll", "cfg": {"pollId": 1}},
            {"kind": "clock", "value": 31001},
            {"action": "poll", "cfg": {"pollId": 2}},
            {"action": "stop", "cfg": {"inspectExpiredStop": True}},
        ])
        exported, expired, stopped = out["results"][1:]
        self.assertEqual(len(exported["events"]), 1)
        self.assertEqual((expired["status"], expired["cleanup_reason"], expired["poll_id"]),
                         ("EXPIRED", "expired", None))
        self.assertEqual(expired["diagnostics"], [])
        self.assertEqual((stopped["status"], stopped["cleanup_reason"], stopped["exported_count"], stopped["pending_count"]),
                         ("STOPPED", "expired", 1, 0))
        self.assertEqual(stopped["stop_inspection"], "owned-expired-stop-inspection-v3")
        self.assertTrue(stopped["cleanup_verified"])

    def test_expired_stop_rechecks_the_current_account_and_source(self):
        for change, field in (({"kind": "account", "value": False}, "account_verified"),
                              ({"kind": "source"}, "source_verified")):
            with self.subTest(field=field):
                out = self.run_case([
                    {"action": "start", "cfg": {"pollId": 0}},
                    {"kind": "clock", "value": 31001},
                    {"kind": "timer"},
                    change,
                    {"action": "stop", "cfg": {"inspectExpiredStop": True}},
                ])
                stop = out["results"][-1]
                self.assertEqual(stop["cleanup_reason"], "expired")
                self.assertFalse(stop[field])
                self.assertEqual(stop["stop_inspection"], "owned-stop-inspection-v2")
                self.assertEqual(out["unsubscribeCalls"], 1)

    def test_expired_stop_for_old_caller_keeps_v2_response(self):
        out = self.run_case([
            {"action": "start", "cfg": {"pollId": 0}},
            {"kind": "clock", "value": 31001},
            {"kind": "timer"},
            {"action": "stop"},
        ])
        self.assertEqual(out["results"][-1]["stop_inspection"], "owned-stop-inspection-v2")

    def test_stop_counts_removed_exports_separately_from_ignored_callbacks(self):
        out = self.run_case([{"action": "start"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_X"},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_X"}, {"action": "poll"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_OLD"}, {"action": "poll"}, {"action": "stop"}])
        start, exported, idle, stopped = out["results"]
        self.assertEqual(len(exported["events"]), 1)
        self.assertEqual(idle["events"], [])
        self.assertGreater(stopped["last_sequence"] - start["registration_cut"], 1)
        self.assertEqual(stopped["exported_count"], 1)
        self.assertEqual(stopped["pending_count"], 0)
        self.assertTrue(stopped["cleanup_verified"])

    def test_pending_duplicate_with_changed_text_is_rejected(self):
        out = self.run_case([{"action": "start"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_X"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_X", "raw": {"content": "PRIVATE_BODY_CHANGED"}},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_X"}, {"action": "poll"}])
        self.assertEqual(out["results"][-1]["status"], "ERROR")
        self.assertIn("INGRESS_MESSAGE_CONFLICT", out["results"][-1]["diagnostics"])
        self.assertEqual(out["results"][-1]["events"], [])

    def test_pending_duplicate_with_changed_conversation_is_rejected(self):
        out = self.run_case([{"action": "start"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_X"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_X", "ext": {
                "security_conversation_id": "OTHER_CONVERSATION",
                "security_biz_conversation_id": "OTHER_CONVERSATION"}},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_X"}, {"action": "poll"}])
        self.assertEqual(out["results"][-1]["status"], "ERROR")
        self.assertIn("INGRESS_MESSAGE_CONFLICT", out["results"][-1]["diagnostics"])
        self.assertEqual(out["results"][-1]["events"], [])

    def test_identical_pending_duplicate_is_still_deduplicated(self):
        out = self.run_case([{"action": "start"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_X"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_X"},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_X"}, {"action": "poll"}])
        self.assertEqual(out["results"][-1]["status"], "ACTIVE")
        self.assertEqual(len(out["results"][-1]["events"]), 1)
        self.assertEqual(out["counts"]["known"], 1)

    def test_broken_counter_does_not_stop_or_admit_messages(self):
        out = self.run_case([{"action": "start"}, {"kind": "diagnosticTamper"},
            {"kind": "callback", "raw": {"serverId": ""}}, {"kind": "callback"},
            {"kind": "model"}, {"action": "poll"}])
        self.assertEqual(out["results"][-1]["status"], "ACTIVE")
        self.assertEqual(len(out["results"][-1]["events"]), 1)
        self.assertEqual(out["counts"]["invalid_server"], 0)
        self.assertEqual(out["counts"]["accepted"], 1)

    def test_counters_classify_rejections_and_preserve_delivery_contract(self):
        out = self.run_case([{"action": "start"},
            {"kind": "callback", "raw": {"serverId": ""}},
            {"kind": "callback", "omitExt": ["security_conversation_id", "security_biz_conversation_id"]},
            {"kind": "callback", "ext": {"shop_id": "OTHER"}},
            {"kind": "callback", "ext": {"sender_role": "2"}},
            {"kind": "callback", "raw": {"type": 2000}},
            {"kind": "callback", "raw": {"content": ""}},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_OLD"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_NEW"},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_NEW"}, {"action": "poll"}])
        self.assertEqual(out["counts"], {"invalid_server": 1, "invalid_conversation": 1,
            "shop_mismatch": 1, "role_mismatch": 1, "type_mismatch": 1, "invalid_content": 1,
            "known": 1, "accepted": 1})
        self.assertEqual(out["results"][-1]["status"], "ACTIVE")
        self.assertEqual(out["results"][-1]["events"], [{"shop_id": "OFFICIAL_SHOP",
            "buyer_id": "OFFICIAL_BUYER", "conversation_id": "OFFICIAL_CONVERSATION",
            "message_id": "OFFICIAL_MESSAGE_NEW", "seq": 8}])

    def test_single_official_namespace_joins_independent_model_and_dedupes(self):
        sec, biz = "security_conversation_id", "security_biz_conversation_id"
        for raw_omit, model_omit in (([sec], [sec]), ([biz], [biz]), ([], [sec]), ([sec], [biz])):
            with self.subTest(raw=raw_omit, model=model_omit):
                out = self.run_case([{"action": "start"}, {"kind": "callback", "omitExt": raw_omit},
                    {"kind": "model", "omitExt": model_omit}, {"action": "poll"},
                    {"kind": "callback", "omitExt": raw_omit}, {"action": "poll"}])
                self.assertEqual(len(out["results"][1]["events"]), 1)
                self.assertEqual(out["results"][1]["events"][0]["conversation_id"], "OFFICIAL_CONVERSATION")
                self.assertEqual(out["results"][2]["events"], [])

    def test_optional_namespace_is_absent_only_not_invalid_or_accessor(self):
        sec, biz = "security_conversation_id", "security_biz_conversation_id"
        cases = [{"omitExt": [sec, biz]}]
        for key in (sec, biz):
            cases.extend(({"ext": {key: None}}, {"ext": {key: ""}},
                          {"undefinedExt": key}, {"rawAccessor": key}))
        for change in cases:
            with self.subTest(change=change):
                out = self.run_case([{"action": "start"}, {"kind": "callback", **change},
                    {"kind": "model"}, {"action": "poll"}])
                self.assertEqual(out["results"][-1]["events"], [])
                self.assertEqual(out["results"][-1]["pending_count"], 0)
        for key in (sec, biz):
            out = self.run_case([{"action": "start"}, {"kind": "callback"},
                {"kind": "model", "extAccessor": key}, {"action": "poll"}])
            self.assertEqual(out["results"][-1]["status"], "ERROR")
            self.assertEqual(out["results"][-1]["events"], [])

    def run_case(self, steps=None, **options):
        p = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": SOURCE, "steps": steps, **options}), capture_output=True,
            encoding="utf-8", timeout=10, check=True)
        out = json.loads(p.stdout)
        self.assertEqual((out["getters"], out["business"]), (0, 0))
        self.assertNotIn("PRIVATE_", p.stdout)
        self.assertNotIn("LOCAL_KEY", p.stdout)
        for r in out["results"]:
            self.assertEqual(set(r), HEADER | ({"stop_inspection", "exported_count"} if r["action"] == "stop" else set()) | ({"start_inspection", "poll_replay"} if r["action"] == "start" else set()) | ({"poll_id"} if r["action"] == "poll" else set()))
            if r["action"] == "stop":
                inspections = ("owned-stop-inspection-v2",)
                if r["cleanup_reason"] == "expired":
                    inspections += ("owned-expired-stop-inspection-v3",)
                self.assertIn(r["stop_inspection"], (None, *inspections))
                if r["status"] == "STOPPED" and r["subscription_installed"] and r["cleanup_reason"] != "not_started":
                    self.assertIn(r["stop_inspection"], inspections)
            self.assertEqual((r["schema_version"], r["platform"], r["source"], r["delivery_contract"]),
                             (1, "douyin", "native_sdk_new_delivery", "owned_store_sdk_delivery_v3"))
            self.assertEqual((r["readonly"], r["text_exported"], r["can_send"]), (True, False, False))
            self.assertLessEqual(len(r["events"]), 16)
            for e in r["events"]:
                self.assertEqual(set(e), {"shop_id", "buyer_id", "conversation_id", "message_id", "seq"})
                self.assertGreater(e["seq"], r["registration_cut"])
        return out

    def test_preflight_is_capability_only_with_no_slot_or_subscription(self):
        out = self.run_case([{"action": "preflight"}, {"action": "poll"}, {"action": "stop"}])
        r = out["results"][0]
        self.assertEqual(r["status"], "READY")
        self.assertTrue(r["account_verified"] and r["source_verified"] and r["document_matches"])
        self.assertFalse(r["loaded_id_exclusion_verified"] or r["subscription_installed"])
        self.assertIsNone(r["registration_cut"])
        self.assertEqual(out["subscribeCalls"], 0)
        self.assertEqual(out["results"][1]["diagnostics"], ["INGRESS_NOT_STARTED"])

    def test_verified_cold_empty_shop_listens_and_excludes_ids_loaded_at_hydration(self):
        out = self.run_case([{"action": "preflight"}, {"action": "start"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_COLD"}, {"action": "poll"},
            {"kind": "hydrate"}, {"action": "poll"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_OLD"},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_COLD"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_COLD"}, {"action": "poll"},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_NEW"}, {"kind": "callback"}, {"action": "poll"}],
            case="coldEmpty")
        preflight, start, cold, hydrated, replay, live = out["results"]
        self.assertEqual(preflight["status"], "READY")
        self.assertEqual(start["status"], "STARTED")
        self.assertEqual(start["loaded_id_count"], 0)
        self.assertTrue(start["loaded_id_exclusion_verified"])
        self.assertEqual((cold["status"], cold["events"], cold["pending_count"]), ("ACTIVE", [], 0))
        self.assertEqual((hydrated["status"], hydrated["events"]), ("ACTIVE", []))
        self.assertEqual(hydrated["loaded_id_count"], 1)
        self.assertEqual(replay["events"], [])
        self.assertEqual([event["message_id"] for event in live["events"]], ["OFFICIAL_MESSAGE_NEW"])
        self.assertEqual(out["subscribeCalls"], 1)
        self.assertEqual({result["registration_cut"] for result in (start, cold, hydrated, live)}, {0})

    def test_missing_groups_are_not_empty_when_conversations_exist_or_storage_is_opaque(self):
        for case in ("missingGroupsWithConversations", "opaqueColdGroups"):
            with self.subTest(case=case):
                out = self.run_case([{"action": "preflight"}, {"action": "start"}], case=case)
                self.assertEqual(out["subscribeCalls"], 0)
                self.assertTrue(all(r["status"] == "BLOCKED" for r in out["results"]))

    def test_cold_cache_cannot_rebind_to_a_replaced_group_map_while_hydrating(self):
        out = self.run_case([{"action": "start"}, {"kind": "hydrate"},
            {"kind": "busy", "isPullingConversations": True}, {"action": "poll"},
            {"kind": "replaceGroups"}, {"kind": "busy", "isPullingConversations": False}, {"action": "poll"}],
            case="coldEmpty")
        self.assertEqual(out["results"][1]["status"], "ACTIVE")
        self.assertEqual(out["results"][-1]["status"], "BLOCKED")
        self.assertEqual(out["results"][-1]["events"], [])

    def test_start_has_real_handle_cut_and_empty_delivery_then_unique_model_event(self):
        out = self.run_case([{"action": "start"}, {"kind": "callback"}, {"action": "poll"},
                             {"kind": "model"}, {"action": "poll"}, {"action": "poll"}])
        start, pending, event, empty = out["results"]
        self.assertEqual(start["status"], "STARTED")
        self.assertTrue(all(start[k] for k in ("active", "subscription_installed", "handle_verified", "start_acknowledged", "loaded_id_exclusion_verified")))
        self.assertEqual(start["events"], [])
        self.assertEqual(pending["pending_count"], 1)
        self.assertEqual(event["events"], [{"shop_id": "OFFICIAL_SHOP", "buyer_id": "OFFICIAL_BUYER",
            "conversation_id": "OFFICIAL_CONVERSATION", "message_id": "OFFICIAL_MESSAGE_NEW", "seq": 1}])
        self.assertEqual(empty["events"], [])
        self.assertEqual(out["subscribeCalls"], 1)

    def test_install_synchronous_callbacks_and_all_loaded_ids_are_excluded(self):
        out = self.run_case([{"action": "start"}, {"kind": "model", "id": "OFFICIAL_MESSAGE_SYNC"},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_SYNC"}, {"kind": "callback", "id": "OFFICIAL_MESSAGE_OLD"},
            {"action": "poll"}], installCallback=True)
        self.assertIsNone(out["results"][0]["registration_cut"])
        self.assertEqual(out["results"][0]["status"], "BLOCKED")
        self.assertIn("INGRESS_START_CALLBACK_UNVERIFIED", out["results"][0]["diagnostics"])
        self.assertTrue(out["results"][0]["unsubscribe_called"])
        self.assertTrue(out["results"][0]["cleanup_verified"])
        self.assertEqual(out["results"][1]["events"], [])
        self.assertEqual(out["results"][1]["pending_count"], 0)

    def test_poll_renews_same_handle_past_original_deadline_without_changing_cut(self):
        out = self.run_case([{"action": "start"}, {"kind": "clock", "value": 29000}, {"action": "poll"},
            {"kind": "clock", "value": 31000}, {"kind": "callback"}, {"kind": "model"}, {"action": "poll"}])
        self.assertEqual(out["results"][-1]["status"], "ACTIVE")
        self.assertEqual(len(out["results"][-1]["events"]), 1)
        self.assertEqual([r["registration_cut"] for r in out["results"]], [0, 0, 0])
        self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"], out["timerCount"]), (1, 0, 1))

    def test_absolute_expiry_before_timer_rejects_callback_and_cannot_renew(self):
        out = self.run_case([{"action": "start"}, {"kind": "clock", "value": 30001},
            {"kind": "callback"}, {"action": "poll"}, {"action": "start"}])
        for r in out["results"][1:]:
            self.assertEqual(r["status"], "EXPIRED")
            self.assertFalse(r["active"])
            self.assertEqual(r["last_sequence"], 0)
            self.assertEqual(r["events"], [])
        self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"]), (1, 1))

    def test_explicit_stop_is_idempotent_and_late_unsubscribe_callback_is_ignored(self):
        out = self.run_case([{"action": "start"}, {"action": "stop"}, {"action": "stop"},
            {"kind": "callback"}, {"action": "poll"}, {"action": "start"}], unsubscribeCallback=True)
        self.assertTrue(out["results"][1]["cleanup_verified"])
        self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"]), (1, 1))
        self.assertEqual(out["results"][-1]["status"], "STOPPED")
        self.assertFalse(out["results"][-1]["active"])

    def test_scope_changes_retire_instead_of_accepting_or_silently_rebinding(self):
        for kind in ("account", "epoch", "route", "source"):
            with self.subTest(kind=kind):
                change = {"kind": kind, "value": False if kind == "account" else True}
                out = self.run_case([{"action": "start"}, {"kind": "callback"}, change, {"action": "poll"}])
                r = out["results"][-1]
                self.assertEqual(r["status"], "BLOCKED")
                self.assertFalse(r["active"])
                self.assertEqual(r["events"], [])
                self.assertEqual(out["unsubscribeCalls"], 1)

    def test_each_boolean_busy_flag_keeps_the_same_handle_cut_and_pending_then_delivers_once(self):
        for flags in ({"isInitPulling": True}, {"isPullingConversations": True},
                      {"isInitPulling": True, "isPullingConversations": True}):
            with self.subTest(flags=flags):
                out = self.run_case([{"action": "start"}, {"kind": "clock", "value": 29000},
                    {"kind": "busy", **flags}, {"kind": "callback"}, {"kind": "model"}, {"action": "poll"},
                    {"kind": "clock", "value": 31000}, {"action": "poll"},
                    {"kind": "busy", "isInitPulling": False, "isPullingConversations": False},
                    {"action": "poll"}, {"action": "poll"}])
                start, busy_one, busy_two, ready, duplicate = out["results"]
                for result in (busy_one, busy_two):
                    self.assertEqual(result["status"], "ACTIVE")
                    self.assertTrue(result["source_verified"] and result["active"])
                    self.assertEqual((result["events"], result["pending_count"]), ([], 1))
                self.assertEqual([r["registration_cut"] for r in out["results"]], [0] * 5)
                self.assertEqual([r["last_sequence"] for r in out["results"]], [0, 1, 1, 1, 1])
                self.assertEqual(len(ready["events"]), 1)
                self.assertEqual(duplicate["events"], [])
                self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"]), (1, 0))

    def test_busy_never_bypasses_pending_age_or_loaded_id_exclusion(self):
        out = self.run_case([{"action": "start"}, {"kind": "busy", "isInitPulling": True},
            {"kind": "callback", "id": "OFFICIAL_MESSAGE_OLD"}, {"kind": "callback"}, {"kind": "model"},
            {"kind": "clock", "value": 5001}, {"action": "poll"},
            {"kind": "busy", "isInitPulling": False}, {"action": "poll"}])
        self.assertEqual(out["results"][1]["status"], "ACTIVE")
        self.assertEqual(out["results"][1]["pending_count"], 0)
        self.assertIn("INGRESS_JOIN_EXPIRED", out["results"][1]["diagnostics"])
        self.assertEqual(out["results"][-1]["events"], [])
        self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"]), (1, 0))

    def test_unknown_cache_flags_and_owned_ref_change_still_retire_while_busy(self):
        for flag in ("isInitPulling", "isPullingConversations"):
            for value in (None, 1, "false"):
                with self.subTest(flag=flag, value=value):
                    out = self.run_case([{"action": "start"}, {"kind": "busy", flag: value}, {"action": "poll"}])
                    self.assertEqual(out["results"][-1]["status"], "BLOCKED")
                    self.assertEqual(out["results"][-1]["diagnostics"], ["INGRESS_SOURCE_CHANGED"])
                    self.assertEqual(out["unsubscribeCalls"], 1)
        out = self.run_case([{"action": "start"}, {"kind": "busy", "isInitPulling": True},
            {"kind": "source"}, {"kind": "callback"}, {"action": "poll"}])
        self.assertFalse(out["results"][-1]["active"])
        self.assertEqual(out["unsubscribeCalls"], 1)

    def test_busy_preflight_and_start_never_install_or_assert_a_registration_cut(self):
        for flags in ({"isInitPulling": True}, {"isPullingConversations": True},
                      {"isInitPulling": True, "isPullingConversations": True}):
            with self.subTest(flags=flags):
                out = self.run_case([{"kind": "busy", **flags}, {"action": "preflight"}, {"action": "start"}])
                for result in out["results"]:
                    self.assertEqual(result["status"], "BLOCKED")
                    self.assertEqual(result["diagnostics"], ["INGRESS_CACHE_NOT_READY"])
                    self.assertIsNone(result["registration_cut"])
                self.assertEqual(out["results"][1]["start_inspection"], "owned-start-cache-not-installed-v1")
                self.assertTrue(out["results"][1]["account_verified"] and out["results"][1]["document_matches"])
                self.assertEqual(out["subscribeCalls"], 0)
        occupied = self.run_case([{"action": "start"}, {"kind": "busy", "isInitPulling": True}, {"action": "start"}])
        self.assertIsNone(occupied["results"][-1]["start_inspection"])
        self.assertEqual(occupied["subscribeCalls"], 1)
        out = self.run_case([{"action": "start"}], busyDuringInstall=True)
        result = out["results"][0]
        self.assertEqual(result["status"], "BLOCKED")
        self.assertEqual(result["diagnostics"], ["INGRESS_CACHE_NOT_READY"])
        self.assertEqual(result["start_inspection"], "owned-start-inspection-v2")
        self.assertIsNone(result["registration_cut"])
        self.assertFalse(result["start_acknowledged"] or result["loaded_id_exclusion_verified"])
        self.assertTrue(result["cleanup_verified"])
        self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"]), (1, 1))

    def test_raw_role_shop_type_secure_conversation_and_text_are_not_inferred(self):
        bad = [dict(ext={"sender_role": "2"}), dict(ext={"sender_role": 1}), dict(ext={"shop_id": "OTHER_SHOP"}),
            dict(ext={"security_biz_conversation_id": "OTHER_CONV"}), dict(raw={"type": "1000"}),
            dict(raw={"type": 1001}), dict(raw={"content": ""}), dict(raw={"serverId": " unknown "}),
            dict(rawAccessor="sender_role")]
        for changes in bad:
            with self.subTest(changes=changes):
                out = self.run_case([{"action": "start"}, {"kind": "callback", **changes}, {"kind": "model"}, {"action": "poll"}])
                self.assertEqual(out["results"][-1]["events"], [])
                self.assertEqual(out["results"][-1]["pending_count"], 0)

    def test_model_content_and_authoritative_fields_must_all_match_independently(self):
        cases = [{"fields": {"content": "OTHER_PRIVATE_TEXT"}}, {"fields": {"type": 1001}},
            {"fields": {"isFakeMessage": True}}, {"fields": {"conversationId": "OTHER_CONV"}},
            {"ext": {"sender_role": "2"}}, {"ext": {"shop_id": "OTHER_SHOP"}},
            {"ext": {"security_biz_conversation_id": "OTHER_CONV"}}]
        for changes in cases:
            with self.subTest(changes=changes):
                out = self.run_case([{"action": "start"}, {"kind": "callback"}, {"kind": "model", **changes}, {"action": "poll"}])
                self.assertEqual(out["results"][-1]["events"], [])
                self.assertEqual(out["results"][-1]["status"], "ERROR")
                self.assertEqual(out["unsubscribeCalls"], 1)

    def test_model_sender_is_not_a_guessed_buyer_source(self):
        out = self.run_case([{"action": "start"}, {"kind": "callback"},
                             {"kind": "model", "fields": {"sender": None}}, {"action": "poll"}])
        self.assertEqual(out["results"][-1]["events"][0]["buyer_id"], "OFFICIAL_BUYER")

    def test_duplicate_model_official_id_is_ambiguous_even_when_text_agrees(self):
        out = self.run_case([{"action": "start"}, {"kind": "callback"}, {"kind": "model"},
                             {"kind": "model"}, {"action": "poll"}])
        self.assertEqual(out["results"][-1]["status"], "ERROR")
        self.assertEqual(out["results"][-1]["events"], [])

    def test_current_lazy_message_joins_once_in_sequence_and_replays_the_same_poll(self):
        out = self.run_case([
            {"action": "start", "cfg": {"pollId": 0}},
            {"kind": "callback", "id": "FIRST"}, {"kind": "callback", "id": "SECOND"},
            {"kind": "model", "id": "SECOND"}, {"kind": "model", "id": "FIRST", "lazy": True},
            {"kind": "clock", "value": 6000}, {"action": "poll", "cfg": {"pollId": 1}},
            {"action": "poll", "cfg": {"pollId": 1}}, {"kind": "callback", "id": "FIRST"},
            {"action": "poll", "cfg": {"pollId": 2}}, {"action": "stop"},
        ])
        _, received, replay, idle, stop = out["results"]
        self.assertEqual([(e["message_id"], e["seq"]) for e in received["events"]],
                         [("FIRST", 1), ("SECOND", 2)])
        self.assertEqual(received["diagnostics"], [])
        self.assertEqual(received, replay)
        self.assertEqual(idle["events"], [])
        self.assertEqual(stop["exported_count"], 2)

    def test_preloaded_lazy_id_is_excluded_even_after_materialization(self):
        for case in (None, "coldEmpty"):
            with self.subTest(case=case):
                steps = [{"action": "start"}]
                if case:
                    steps.extend([{"kind": "hydrate"}, {"action": "poll"}])
                steps.extend([{"kind": "model", "id": "OFFICIAL_MESSAGE_OLD"},
                              {"kind": "callback", "id": "OFFICIAL_MESSAGE_OLD"}, {"action": "poll"}])
                out = self.run_case(steps, initialLazy=True, case=case)
                baseline, replay = out["results"][-2:]
                self.assertEqual(baseline["loaded_id_count"], 1)
                self.assertEqual((replay["status"], replay["events"], replay["pending_count"]),
                                 ("ACTIVE", [], 0))

    def test_lazy_message_cannot_hide_a_duplicate_or_substitute_a_different_buyer_message(self):
        first = [{"action": "start"}, {"kind": "callback"}]
        for extra in (
                [{"kind": "model"}, {"kind": "model", "lazy": True}],
                [{"kind": "model", "lazy": True}, {"kind": "model", "lazy": True}],
                [{"kind": "model", "lazy": True, "fields": {"isFakeMessage": True}}],
                [{"kind": "model", "lazy": True, "fields": {"content": "DIFFERENT"}}],
                [{"kind": "model", "lazy": True, "fields": {"conversationId": "OTHER"}}],
                [{"kind": "model", "lazy": True, "ext": {"shop_id": "OTHER"}}],
                [{"kind": "model", "lazy": True, "ext": {"sender_role": "2"}}],
                [{"kind": "model", "lazy": True, "accessor": "content"}]):
            with self.subTest(extra=extra):
                result = self.run_case(first + extra + [{"action": "poll"}])["results"][-1]
                self.assertEqual((result["status"], result["events"]), ("ERROR", []))

    def test_old_listener_without_lazy_history_baseline_cannot_admit_lazy_replay(self):
        old = (Path(__file__).parent / "fixtures/reception_douyin_start_v0.js").read_text(encoding="utf-8")
        out = self.run_case([{"kind": "legacyStart"}, {"kind": "callback", "id": "OFFICIAL_MESSAGE_OLD"},
                             {"kind": "clock", "value": 6000}, {"action": "poll"}],
                            initialLazy=True, legacySource=old)
        self.assertEqual(out["results"][0]["events"], [])
        self.assertIn("INGRESS_JOIN_EXPIRED", out["results"][0]["diagnostics"])

    def test_delayed_poll_joins_an_already_hydrated_message_once(self):
        for poll_at in (5000, 5001, 29000):
            with self.subTest(poll_at=poll_at):
                out = self.run_case([
                    {"action": "start", "cfg": {"pollId": 0}},
                    {"kind": "callback"}, {"kind": "model"},
                    {"kind": "clock", "value": poll_at},
                    {"action": "poll", "cfg": {"pollId": 1}},
                    {"action": "poll", "cfg": {"pollId": 1}},
                    {"kind": "callback"},
                    {"action": "poll", "cfg": {"pollId": 2}},
                    {"action": "stop"},
                ])
                start, received, replay, following, stopped = out["results"]
                self.assertEqual(received["status"], "ACTIVE")
                self.assertEqual(len(received["events"]), 1)
                self.assertEqual(received["events"][0]["seq"], 1)
                self.assertEqual(received["pending_count"], 0)
                self.assertEqual(received["diagnostics"], [])
                self.assertEqual(replay, received)
                self.assertEqual(following["events"], [])
                self.assertEqual(stopped["exported_count"], 1)
                self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"]), (1, 1))
                self.assertEqual(start["registration_cut"], stopped["registration_cut"])

    def test_pending_can_finish_hydrating_before_the_next_delayed_poll(self):
        out = self.run_case([
            {"action": "start"}, {"kind": "callback"},
            {"kind": "clock", "value": 1000}, {"action": "poll"},
            {"kind": "clock", "value": 6000}, {"kind": "model"},
            {"action": "poll"}, {"action": "poll"},
        ])
        self.assertEqual(out["results"][1]["pending_count"], 1)
        self.assertEqual(len(out["results"][2]["events"]), 1)
        self.assertEqual(out["results"][2]["diagnostics"], [])
        self.assertEqual(out["results"][3]["events"], [])

    def test_completed_cache_pull_is_checked_before_expiring_pending_delivery(self):
        out = self.run_case([
            {"action": "start"}, {"kind": "busy", "isInitPulling": True},
            {"kind": "callback"}, {"kind": "model"},
            {"kind": "clock", "value": 4000}, {"action": "poll"},
            {"kind": "clock", "value": 6000},
            {"kind": "busy", "isInitPulling": False},
            {"action": "poll"}, {"action": "poll"},
        ])
        self.assertEqual(out["results"][1]["pending_count"], 1)
        self.assertEqual(len(out["results"][2]["events"]), 1)
        self.assertEqual(out["results"][2]["diagnostics"], [])
        self.assertEqual(out["results"][3]["events"], [])

    def test_delayed_join_still_checks_the_model_and_current_scope(self):
        cases = [
            {"kind": "model", "fields": {"content": "DIFFERENT_BODY"}},
            {"kind": "model", "ext": {"shop_id": "OTHER_SHOP"}},
            {"kind": "model", "ext": {"sender_role": "2"}},
        ]
        for changed_model in cases:
            with self.subTest(changed_model=changed_model):
                out = self.run_case([
                    {"action": "start"}, {"kind": "callback"}, changed_model,
                    {"kind": "clock", "value": 6000}, {"action": "poll"},
                ])
                self.assertEqual(out["results"][-1]["status"], "ERROR")
                self.assertEqual(out["results"][-1]["events"], [])
                self.assertIn("INGRESS_READ_FAILED", out["results"][-1]["diagnostics"])
                self.assertEqual(out["unsubscribeCalls"], 1)
        for changed_scope in ({"kind": "account", "value": False}, {"kind": "source"},
                              {"kind": "epoch"}, {"kind": "route"}):
            with self.subTest(changed_scope=changed_scope):
                out = self.run_case([
                    {"action": "start"}, {"kind": "callback"}, {"kind": "model"},
                    {"kind": "clock", "value": 6000}, changed_scope, {"action": "poll"},
                ])
                self.assertEqual(out["results"][-1]["status"], "BLOCKED")
                self.assertEqual(out["results"][-1]["events"], [])

    def test_two_hydrated_overdue_callbacks_keep_the_original_order(self):
        out = self.run_case([
            {"action": "start"}, {"kind": "callback", "id": "FIRST_NEW"},
            {"kind": "callback", "id": "SECOND_NEW"},
            {"kind": "model", "id": "SECOND_NEW"},
            {"kind": "model", "id": "FIRST_NEW"},
            {"kind": "clock", "value": 6000}, {"action": "poll"},
        ])
        received = out["results"][-1]
        self.assertEqual([event["seq"] for event in received["events"]], [1, 2])
        self.assertEqual([event["message_id"] for event in received["events"]],
                         ["FIRST_NEW", "SECOND_NEW"])
        self.assertEqual(received["diagnostics"], [])

    def test_pending_has_bounded_age_and_duplicate_never_resurrects_it(self):
        out = self.run_case([{"action": "start"}, {"kind": "callback"}, {"kind": "clock", "value": 5001},
            {"action": "poll"}, {"kind": "model"}, {"kind": "callback"}, {"action": "poll"}])
        self.assertEqual(out["results"][-1]["events"], [])
        self.assertIn("INGRESS_JOIN_EXPIRED", out["results"][-1]["diagnostics"])

    def test_later_hydrated_message_cannot_overtake_an_earlier_pending_sequence(self):
        out = self.run_case([{"action": "start"}, {"kind": "callback", "id": "FIRST_NEW"},
            {"kind": "callback", "id": "SECOND_NEW"}, {"kind": "model", "id": "SECOND_NEW"}, {"action": "poll"},
            {"kind": "model", "id": "FIRST_NEW"}, {"action": "poll"}])
        self.assertEqual(out["results"][1]["events"], [])
        self.assertEqual(out["results"][1]["pending_count"], 2)
        self.assertEqual([e["seq"] for e in out["results"][2]["events"]], [1, 2])

    def test_timer_expiry_and_early_timer_recheck_keep_the_same_single_subscription(self):
        out = self.run_case([{"action": "start"}, {"kind": "clock", "value": 29999}, {"kind": "timer"},
            {"kind": "clock", "value": 30001}, {"kind": "timer"}, {"action": "poll"}])
        self.assertEqual(out["results"][-1]["status"], "EXPIRED")
        self.assertTrue(out["results"][-1]["cleanup_verified"])
        self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"], out["timerCount"]), (1, 1, 0))

    def test_invalid_identifiers_epoch_or_actions_never_create_a_subscription(self):
        for change in ({"shopId": " unknown "}, {"operatorId": "0"}, {"durationMs": 300001},
                       {"documentEpoch": "PRIVATE_EPOCH"}, {"documentEpoch": "1700000000001"}):
            with self.subTest(change=change):
                out = self.run_case([{"action": "start", "cfg": change}])
                self.assertEqual(out["results"][0]["status"], "BLOCKED")
                self.assertEqual(out["subscribeCalls"], 0)
        out = self.run_case([{"action": "unsupported"}])
        self.assertEqual(out["results"][0]["diagnostics"], ["INGRESS_ACTION_INVALID"])

    def test_unverified_handle_or_cleanup_blocks_a_successor_token(self):
        for option in ("invalidHandle", "handleGetter", "unsubscribeThrows", "unclosedHandle", "subscribeThrows"):
            with self.subTest(option=option):
                out = self.run_case([{"action": "start"}, {"action": "stop"},
                    {"action": "start", "cfg": {"ownerToken": "b" * 32}}], **{option: True})
                self.assertFalse(out["results"][1]["cleanup_verified"])
                self.assertEqual(out["results"][-1]["diagnostics"], ["INGRESS_SLOT_NOT_OWNED"])
                self.assertEqual(out["subscribeCalls"], 1)

    def test_old_token_stop_does_not_touch_a_successfully_started_successor(self):
        out = self.run_case([{"action": "start"}, {"action": "stop"},
            {"action": "start", "cfg": {"ownerToken": "b" * 32}}, {"action": "stop"},
            {"action": "poll", "cfg": {"ownerToken": "b" * 32}}])
        self.assertEqual(out["results"][-2]["diagnostics"], ["INGRESS_SLOT_NOT_OWNED"])
        self.assertTrue(out["results"][-1]["active"])
        self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"]), (2, 1))

    def test_explicit_off_on_has_new_cut_and_handle_but_old_token_and_callback_stay_retired(self):
        out = self.run_case([{"action": "start"}, {"kind": "holdCallback"}, {"kind": "callback"}, {"action": "stop"},
            {"action": "start", "cfg": {"ownerToken": "b" * 32}}, {"kind": "oldCallback"},
            {"kind": "model", "id": "OFFICIAL_MESSAGE_OLD_OWNER"}, {"action": "poll", "cfg": {"ownerToken": "b" * 32}},
            {"action": "stop", "cfg": {"ownerToken": "b" * 32}}, {"action": "start"}])
        a, stopped, b, polled, stopped_b, old_start = out["results"]
        self.assertEqual((a["registration_cut"], stopped["last_sequence"]), (0, 1))
        self.assertEqual((b["status"], b["registration_cut"], b["last_sequence"]), ("STARTED", 0, 0))
        self.assertEqual((polled["last_sequence"], polled["events"]), (0, []))
        self.assertTrue(stopped_b["cleanup_verified"])
        self.assertEqual(old_start["diagnostics"], ["INGRESS_TOKEN_RETIRED"])
        self.assertEqual((out["subscribeCalls"], out["unsubscribeCalls"]), (2, 2))

    def test_source_requires_code_bridge_and_nonreplay_subject_primitive(self):
        for case in ("streamGetter", "bridgeString", "bridgeComment", "replayPrimitive", "rootGetter"):
            with self.subTest(case=case):
                out = self.run_case([{"action": "preflight"}, {"action": "start"}], case=case)
                self.assertTrue(all(r["status"] == "BLOCKED" for r in out["results"]))
                self.assertEqual(out["subscribeCalls"], 0)

    def test_not_ready_and_unreadable_loaded_map_never_install_a_subscription(self):
        for case in ("unknownReady", "missingLoadedMap"):
            with self.subTest(case=case):
                out = self.run_case([{"action": "start"}], case=case)
                self.assertEqual(out["results"][0]["status"], "BLOCKED")
                self.assertEqual(out["subscribeCalls"], 0)

    def test_current_model_accessor_never_executes_or_becomes_an_identity_source(self):
        out = self.run_case([{"action": "start"}, {"kind": "callback"},
                             {"kind": "model", "accessor": "serverId"}, {"action": "poll"}])
        self.assertEqual(out["results"][-1]["events"], [])
        self.assertEqual(out["results"][-1]["pending_count"], 1)

    def test_pending_capacity_is_bounded_and_retires_before_overflow(self):
        steps = [{"action": "start"}] + [{"kind": "callback", "id": f"OFFICIAL_NEW_{i}"} for i in range(33)] + [{"action": "poll"}]
        out = self.run_case(steps)
        self.assertEqual(out["results"][-1]["status"], "ERROR")
        self.assertEqual(out["results"][-1]["pending_count"], 0)
        self.assertEqual(out["unsubscribeCalls"], 1)


if __name__ == "__main__":
    unittest.main()
