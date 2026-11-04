"""Synthetic native Map/MST cache reads only; no Qt, accounts or real services."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest


SOURCE = (Path(__file__).resolve().parents[1] / "core" / "reception_douyin_cache_reader.js").read_text(encoding="utf-8")
CODES = {
    "OFFICIAL_WORKSPACE_REQUIRED", "CACHE_NOT_READY", "CACHE_MAP_UNAVAILABLE",
    "CACHE_FIELD_UNVERIFIED", "CACHE_CONVERSATION_CONFLICT", "CACHE_SAMPLE_TRUNCATED",
    "CACHE_OPERATION_BUDGET_EXCEEDED", "CACHE_SYMBOL_BUDGET_EXCEEDED", "CACHE_READ_FAILED",
    "CACHE_NO_CURRENT_MESSAGES", "CACHE_ACCOUNT_UNVERIFIED",
    "CACHE_CURSOR_UNVERIFIED", "CACHE_SWEEP_IN_PROGRESS",
}

HARNESS = r"""
const fs=require('fs'), p=JSON.parse(fs.readFileSync(0,'utf8'));
let getterCalls=0,appCalls=0,domCalls=0,networkCalls=0,sdkCalls=0,sourceCalls=0;
const forbidden=()=>{getterCalls++;throw Error('SECRET_GETTER_VALUE');};
const scalar=value=>({value_:{storedValue:value}});
function mst(fields){
 const m={},values_=new Map();
 for(const name of Object.keys(fields)){
  values_.set(name,scalar(fields[name])); Object.defineProperty(m,name,{get:forbidden});
 }
 Object.defineProperty(m,Symbol('mobx administration'),{value:{values_},configurable:true});
 return m;
}
const admin=m=>m[Object.getOwnPropertySymbols(m)[0]].values_;
const leaf=(m,name)=>admin(m).get(name).value_;
function backing(entries){
 const native=new Map(entries);
 for(const name of ['get','has','entries'])Object.defineProperty(native,name,{value:()=>{appCalls++;throw Error('SECRET_APP_CALL');}});
 Object.defineProperty(native,'size',{get:forbidden});
 return p.case==='directMap'?native:{data_:native};
}
const groupEntries=[], nodes=[];
const groupCount=p.case==='limits'?33:p.case==='empty'?0:2;
const messageCount=p.case==='limits'?33:3;
for(let g=0;g<groupCount;g++){
 const groupId='OBSERVED_CONVERSATION_'+g, entries=[];
 for(let m=0;m<messageCount;m++){
  const model=mst({serverId:'OBSERVED_SERVER_'+g+'_'+m,conversationId:groupId,
   id:'LOCAL_ONLY_MODEL_ID',content:'SECRET_BODY',sender:'SECRET_SENDER',ext:{token:'SECRET_CREDENTIAL'}});
  const node={storedValue:model,identifier:'LOCAL_ONLY_NODE_IDENTIFIER'};
  Object.defineProperty(node,'_initialSnapshot',{get:forbidden,configurable:true});
  Object.defineProperty(node,'_childNodes',{get:forbidden});
  Object.defineProperty(node,'value',{get:forbidden});
  nodes.push({model,node,groupId});
  entries.push(['LOCAL_ONLY_MAP_KEY_'+g+'_'+m,{value_:node}]);
 }
 groupEntries.push([groupId,scalar(mst({map:backing(entries)}))]);
}
const info=mst({isInitPulling:false,isPullingConversations:false,messagesByConversationId:backing(groupEntries)});
const root=mst({conversationsInfo:info});
if(p.case==='pulling')leaf(info,'isInitPulling').storedValue=true;
if(p.case==='pullingOther')leaf(info,'isPullingConversations').storedValue=true;
if(p.case==='unknownReady')leaf(info,'isInitPulling').storedValue='false';
if(p.case==='missingReady')admin(info).delete('isPullingConversations');
if(p.case==='readyAccessor')Object.defineProperty(leaf(info,'isInitPulling'),'storedValue',{get:forbidden});
if(p.case==='messageMissing')for(const {model}of nodes)admin(model).delete('serverId');
if(p.case==='conversationMissing')for(const {model}of nodes)admin(model).delete('conversationId');
if(p.case==='invalidId')leaf(nodes[0].model,'serverId').storedValue=p.invalidId;
if(p.case==='conflict')leaf(nodes[0].model,'conversationId').storedValue='CONFLICTING_CONVERSATION';
if(p.case==='allConflict')for(const {model}of nodes)leaf(model,'conversationId').storedValue='CONFLICTING_CONVERSATION';
if(p.case==='entryAccessor')Object.defineProperty(admin(nodes[0].model).get('serverId'),'value_',{get:forbidden});
if(p.case==='storedAccessor')Object.defineProperty(leaf(nodes[0].model,'serverId'),'storedValue',{get:forbidden});
if(p.case==='nodeAccessor')Object.defineProperty(nodes[0].node,'storedValue',{get:forbidden});
if(p.case==='adminAccessor')Object.defineProperty(nodes[0].model,Object.getOwnPropertySymbols(nodes[0].model)[0],{get:forbidden});
if(p.case==='lazyOnly')for(const {node}of nodes)node.storedValue=undefined;
if(p.case==='initialFallback')for(const {node,model}of nodes){
 admin(model).delete('serverId');
 Object.defineProperty(node,'_initialSnapshot',{value:{serverId:'INITIAL_ONLY_SERVER',conversationId:'INITIAL_ONLY_CONVERSATION'}});
}
if(p.case==='symbols')for(let i=0;i<9;i++)Object.defineProperty(root,Symbol('extra'),{value:i});
if(p.case==='ambiguousAdmin')Object.defineProperty(nodes[0].model,Symbol('another mobx admin'),{value:{values_:new Map()}});
if(p.case==='mapAccessor')Object.defineProperty(leaf(info,'messagesByConversationId').storedValue,'data_',{get:forbidden});
if(p.case==='invalidGroup'){
 const map=leaf(info,'messagesByConversationId').storedValue;
 if(map.data_){Map.prototype.clear.call(map.data_);Map.prototype.set.call(map.data_,' unknown ',scalar(mst({map:backing([])})));}
}
globalThis.window={__monaGlobalStore:{data:{initContextData:{Store:{instance:root},im:{sendText(){sdkCalls++;}}}}}};
if(p.case==='rootAccessor')Object.defineProperty(window,'__monaGlobalStore',{get:forbidden});
globalThis.location={protocol:'https:',hostname:'im.jinritemai.com',port:'',pathname:'/pc_seller_v2/main/workspace',...(p.route||{})};
globalThis.document=new Proxy({},{get(){domCalls++;throw Error('SECRET_DOM');}});
globalThis.fetch=()=>{networkCalls++;throw Error('SECRET_NETWORK');};
Function.prototype.toString=()=>{sourceCalls++;throw Error('SECRET_SOURCE');};
let source=p.source;
if(p.operations!==undefined)source=source.replace('operations:20000','operations:'+p.operations);
if(p.mapCount!==undefined)source=source.replace('map_count:1000000','map_count:'+p.mapCount);
const result=eval(source)();
process.stdout.write(JSON.stringify({result,getterCalls,appCalls,domCalls,networkCalls,sdkCalls,sourceCalls}));
"""


@unittest.skipUnless(shutil.which("node"), "Node required for synthetic cache fixture")
class DouyinCacheReaderTests(unittest.TestCase):
    def read(self, case="ready", **options):
        process = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": SOURCE, "case": case, **options}), capture_output=True,
            encoding="utf-8", timeout=10, check=True)
        raw = json.loads(process.stdout)
        self.assertEqual([raw[name] for name in ("getterCalls", "appCalls", "domCalls", "networkCalls", "sdkCalls", "sourceCalls")], [0]*6)
        result = raw["result"]
        self.assertEqual(set(result), {"schema_version", "platform", "source", "readonly", "status",
            "cache_initialization_ready", "total_groups", "groups", "truncated", "diagnostics"})
        self.assertEqual((result["schema_version"], result["platform"], result["source"], result["readonly"]),
                         (1, "douyin", "loaded_cache_current_model", True))
        self.assertIn(result["status"], {"CACHE_READ", "CACHE_PARTIAL", "UNVERIFIED"})
        self.assertTrue(set(result["diagnostics"]) <= CODES)
        self.assertNotIn("SECRET_", process.stdout)
        self.assertNotIn("LOCAL_ONLY", process.stdout)
        self.assertNotIn("INITIAL_ONLY", process.stdout)
        for group in result["groups"]:
            self.assertEqual(set(group), {"conversation_id", "total_messages", "messages", "truncated"})
            self.assertLessEqual(len(group["messages"]), 32)
            for message in group["messages"]:
                self.assertEqual(set(message), {"observed_server_id", "conversation_id"})
                self.assertEqual(message["conversation_id"], group["conversation_id"])
        self.assertLessEqual(len(result["groups"]), 32)
        return result

    def test_current_model_ids_are_read_without_local_key_identifier_or_body_fallback(self):
        result = self.read()
        self.assertEqual(result["status"], "CACHE_READ")
        self.assertTrue(result["cache_initialization_ready"])
        self.assertEqual(result["total_groups"], 2)
        self.assertFalse(result["truncated"])
        self.assertEqual(result["diagnostics"], [])
        self.assertEqual([g["total_messages"] for g in result["groups"]], [3, 3])
        self.assertEqual(result["groups"][0]["messages"][0],
            {"observed_server_id": "OBSERVED_SERVER_0_0", "conversation_id": "OBSERVED_CONVERSATION_0"})

    def test_native_map_intrinsics_support_direct_maps_and_ignore_overrides(self):
        self.assertEqual(self.read("directMap")["status"], "CACHE_READ")

    def test_initialization_requires_two_explicit_false_current_values(self):
        for case in ("pulling", "pullingOther", "unknownReady", "missingReady", "readyAccessor"):
            with self.subTest(case=case):
                result = self.read(case)
                self.assertEqual(result["status"], "UNVERIFIED")
                self.assertFalse(result["cache_initialization_ready"])
                self.assertEqual(result["groups"], [])
                self.assertIn("CACHE_NOT_READY", result["diagnostics"])

    def test_application_accessors_never_execute_or_promote_a_missing_message(self):
        for case in ("entryAccessor", "storedAccessor", "nodeAccessor", "adminAccessor", "ambiguousAdmin"):
            with self.subTest(case=case):
                result = self.read(case)
                self.assertEqual(result["status"], "CACHE_PARTIAL")
                self.assertTrue(result["truncated"])
                self.assertTrue(result["groups"][0]["truncated"])
                self.assertEqual(len(result["groups"][0]["messages"]), 2)
                self.assertIn("CACHE_FIELD_UNVERIFIED", result["diagnostics"])

    def test_absent_current_fields_and_lazy_nodes_never_use_initial_snapshot_or_local_id(self):
        for case in ("messageMissing", "conversationMissing", "lazyOnly", "initialFallback"):
            with self.subTest(case=case):
                result = self.read(case)
                self.assertEqual(result["status"], "UNVERIFIED")
                self.assertTrue(result["truncated"])
                self.assertTrue(all(not group["messages"] for group in result["groups"]))
                self.assertIn("CACHE_NO_CURRENT_MESSAGES", result["diagnostics"])

    def test_conversation_conflicts_skip_only_the_affected_message_and_remain_partial(self):
        result = self.read("conflict")
        self.assertEqual(result["status"], "CACHE_PARTIAL")
        self.assertEqual(len(result["groups"][0]["messages"]), 2)
        self.assertIn("CACHE_CONVERSATION_CONFLICT", result["diagnostics"])
        self.assertTrue(result["groups"][0]["truncated"])
        result = self.read("allConflict")
        self.assertEqual(result["status"], "UNVERIFIED")

    def test_strict_server_ids_reject_sentinels_control_whitespace_and_non_strings(self):
        for value in (None, True, 123, "", " ", " 123", "123 ", "0", "-1", "none", "NULL", "undefined", "unknown", "a\nb", "a\x7fb", "x"*257):
            with self.subTest(value=value):
                result = self.read("invalidId", invalidId=value)
                self.assertEqual(result["status"], "CACHE_PARTIAL")
                self.assertEqual(len(result["groups"][0]["messages"]), 2)
        result = self.read("invalidId", invalidId="9"*256)
        self.assertEqual(result["status"], "CACHE_READ")
        self.assertEqual(len(result["groups"][0]["messages"][0]["observed_server_id"]), 256)

    def test_group_and_message_limits_report_partial_without_claiming_full_coverage(self):
        result = self.read("limits")
        self.assertEqual(result["total_groups"], 33)
        self.assertEqual(result["status"], "CACHE_PARTIAL")
        self.assertEqual(len(result["groups"]), 32)
        self.assertTrue(all(group["truncated"] and group["total_messages"] == 33 for group in result["groups"]))
        self.assertIn("CACHE_SAMPLE_TRUNCATED", result["diagnostics"])
        self.assertNotIn("CACHE_OPERATION_BUDGET_EXCEEDED", result["diagnostics"])

    def test_operation_symbol_and_map_count_budgets_fail_closed(self):
        result = self.read("limits", operations=280)
        self.assertTrue(result["truncated"])
        self.assertIn("CACHE_OPERATION_BUDGET_EXCEEDED", result["diagnostics"])
        self.assertTrue(result["groups"][-1]["truncated"])
        result = self.read("symbols")
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertIn("CACHE_SYMBOL_BUDGET_EXCEEDED", result["diagnostics"])
        result = self.read(mapCount=2)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertTrue(result["truncated"])
        self.assertIn("CACHE_FIELD_UNVERIFIED", result["diagnostics"])

    def test_unknown_group_keys_map_accessors_and_missing_root_are_not_guessed(self):
        for case in ("invalidGroup", "mapAccessor", "rootAccessor"):
            with self.subTest(case=case):
                result = self.read(case)
                self.assertEqual(result["status"], "UNVERIFIED")
                self.assertEqual(result["groups"], [])

    def test_empty_initialized_cache_is_not_claimed_as_a_current_message(self):
        result = self.read("empty")
        self.assertTrue(result["cache_initialization_ready"])
        self.assertEqual(result["total_groups"], 0)
        self.assertEqual(result["status"], "UNVERIFIED")
        self.assertIn("CACHE_NO_CURRENT_MESSAGES", result["diagnostics"])

    def test_only_exact_official_https_workspace_route_is_read(self):
        for route in ({"protocol":"http:"}, {"hostname":"im.jinritemai.com.invalid"},
                      {"port":"444"}, {"pathname":"/pc_seller_v2/login"}):
            with self.subTest(route=route):
                result = self.read(route=route)
                self.assertEqual(result["status"], "UNVERIFIED")
                self.assertFalse(result["cache_initialization_ready"])
                self.assertEqual(result["diagnostics"], ["OFFICIAL_WORKSPACE_REQUIRED"])
                self.assertIsNone(result["total_groups"])
        self.assertEqual(self.read(route={"port":"443", "pathname":"/pc_seller_v2/main/workspace/"})["status"], "CACHE_READ")


PERSISTENT_RUN = r"""
const fn=eval(source), token='1234567890abcdef1234567890abcdef', other='abcdef1234567890abcdef1234567890';
const slot='__duoduo_readonly_cache_cursor_v1__', frames=[], extra={};
const native=value=>value instanceof Map?value:value.data_;
const groupMap=native(leaf(info,'messagesByConversationId').storedValue);
const read=(t=token)=>fn({token:t,action:'read'});
const cleanup=t=>fn({token:t,action:'cleanup'});
if(p.scenario==='invalidFirstMessages')for(let i=0;i<32;i++)admin(nodes[i].model).delete('serverId');
if(p.scenario==='invalidFirstGroups')for(let i=0;i<32;i++)admin(groupEntries[i][1].value_.storedValue).delete('map');
if(p.scenario==='foreignSlot')Object.defineProperty(window,slot,{value:{brand:'other_owner',token},configurable:true});
if(p.scenario==='slotAccessor')Object.defineProperty(window,slot,{get:forbidden,configurable:true});
if(p.scenario==='badOptions'){
 const bad={action:'read'};Object.defineProperty(bad,'token',{get:forbidden});frames.push(fn(bad));
}else if(p.scenario==='cleanupOnly'){
 extra.cleanup=cleanup(token);extra.hasSlot=Object.prototype.hasOwnProperty.call(window,slot);
}else if(p.scenario==='noOpts'){
 frames.push(fn());frames.push(fn());extra.hasSlot=Object.prototype.hasOwnProperty.call(window,slot);
}else{
 for(let poll=0;poll<(p.polls||3);poll++){
  if(poll===1){
   if(p.scenario==='appendGroups')for(let i=0;i<10;i++)Map.prototype.set.call(groupMap,'APPENDED_CONVERSATION_'+i,
    scalar(mst({map:backing([['LOCAL_ONLY_APPEND',scalar(mst({serverId:'APPENDED_SERVER_'+i,conversationId:'APPENDED_CONVERSATION_'+i}))]])})));
   if(p.scenario==='appendMessages'){
    const group=groupEntries[0][1].value_.storedValue,map=native(leaf(group,'map').storedValue);
    for(let i=0;i<10;i++)Map.prototype.set.call(map,'LOCAL_ONLY_APPEND_'+i,scalar(mst({serverId:'APPENDED_SERVER_'+i,conversationId:'OBSERVED_CONVERSATION_0'})));
   }
   if(p.scenario==='outerEarlyDone')Map.prototype.clear.call(groupMap);
   if(p.scenario==='deleteActive')Map.prototype.delete.call(groupMap,'OBSERVED_CONVERSATION_0');
   if(p.scenario==='replaceActiveMap')leaf(groupEntries[0][1].value_.storedValue,'map').storedValue=backing([
    ['LOCAL_ONLY_REPLACEMENT',scalar(mst({serverId:'REPLACEMENT_SERVER',conversationId:'OBSERVED_CONVERSATION_0'}))]]);
   if(p.scenario==='initRecovery')leaf(info,'isInitPulling').storedValue=true;
   if(p.scenario==='replaceRoot')window.__monaGlobalStore.data.initContextData.Store.instance=mst({conversationsInfo:info});
   if(p.scenario==='replaceInfo')leaf(root,'conversationsInfo').storedValue=mst({isInitPulling:false,isPullingConversations:false,
    messagesByConversationId:leaf(info,'messagesByConversationId').storedValue});
   if(p.scenario==='replaceGroupMap')leaf(info,'messagesByConversationId').storedValue=backing(groupEntries);
   if(p.scenario==='fakeOuter')window[slot].outer={next(){appCalls++;throw Error('SECRET_FAKE_NEXT');}};
   if(p.scenario==='fakeActive')window[slot].active[0].iterator={next(){appCalls++;throw Error('SECRET_FAKE_NEXT');}};
   if(p.scenario==='stateAccessor')Object.defineProperty(window[slot],'passIndex',{get:forbidden});
   if(p.scenario==='stateCounter')window[slot].started=999999;
   if(p.scenario==='wrongToken'){
    extra.before=window[slot];frames.push(read(other));extra.cleanup=cleanup(other);
    extra.sameOwner=extra.before===window[slot];delete extra.before;
   }
   if(p.scenario==='cleanup'){
    location.pathname='/pc_seller_v2/login';extra.cleanup=cleanup(token);
    extra.hasSlot=Object.prototype.hasOwnProperty.call(window,slot);
    location.pathname='/pc_seller_v2/main/workspace';
   }
  }
  if(poll===2&&p.scenario==='initRecovery')leaf(info,'isInitPulling').storedValue=false;
  frames.push(read());
 }
 const descriptor=Object.getOwnPropertyDescriptor(window,slot);
 extra.slotEnumerable=descriptor?descriptor.enumerable:null;
 extra.slotConfigurable=descriptor?descriptor.configurable:null;
 extra.slotWritable=descriptor&&'value'in descriptor?descriptor.writable:null;
}
const result={frames,extra};
"""
PERSISTENT_HARNESS = HARNESS.replace(
    "const groupCount=p.case==='limits'?33:p.case==='empty'?0:2;",
    "const groupCount=p.groups===undefined?2:p.groups;"
).replace("const messageCount=p.case==='limits'?33:3;", "const messageCount=p.messages===undefined?3:p.messages;").replace(
    "const result=eval(source)();",
    "if(p.operations!==undefined)source=source.replaceAll('operations:20000','operations:'+p.operations);\n" + PERSISTENT_RUN)


@unittest.skipUnless(shutil.which("node"), "Node required for bounded persistent cache fixture")
class DouyinPersistentCacheReaderTests(unittest.TestCase):
    def run_cursor(self, scenario="normal", **options):
        process = subprocess.run([shutil.which("node"), "-e", PERSISTENT_HARNESS],
            input=json.dumps({"source": SOURCE, "case": "ready", "scenario": scenario, **options}),
            capture_output=True, text=True, encoding="utf-8", timeout=10, check=True)
        raw = json.loads(process.stdout)
        self.assertEqual([raw[name] for name in ("getterCalls", "appCalls", "domCalls", "networkCalls", "sdkCalls", "sourceCalls")], [0]*6)
        for secret in ("SECRET_", "LOCAL_ONLY", "INITIAL_ONLY", "1234567890abcdef1234567890abcdef"):
            self.assertNotIn(secret, process.stdout)
        result = raw["result"]
        if scenario == "noOpts":
            for item in result["frames"]:
                self.assertEqual(item["schema_version"], 1)
                self.assertNotIn("scan", item)
            return result
        for item in result["frames"]:
            self.assertEqual(set(item), {"schema_version", "platform", "source", "readonly", "status",
                "cache_initialization_ready", "total_groups", "groups", "truncated", "diagnostics", "scan"})
            self.assertEqual((item["schema_version"], item["platform"], item["source"], item["readonly"]),
                             (2, "douyin", "loaded_cache_current_model", True))
            self.assertTrue(set(item["diagnostics"]) <= CODES)
            scan=item["scan"]
            self.assertEqual(set(scan), {"schema_version", "persistent", "pass_index", "batch_index", "groups_target",
                "groups_started", "groups_finished", "messages_examined", "pending_groups", "finished", "reset"})
            self.assertEqual((scan["schema_version"],scan["persistent"]),(1,True))
            self.assertGreaterEqual(scan["pass_index"],1)
            self.assertGreaterEqual(scan["batch_index"],1)
            self.assertLessEqual(scan["groups_finished"],scan["groups_started"])
            self.assertLessEqual(scan["groups_started"],scan["groups_target"])
            self.assertEqual(scan["groups_started"]-scan["groups_finished"],scan["pending_groups"])
            self.assertLessEqual(scan["pending_groups"],32)
            if scan["finished"]:
                self.assertEqual(scan["groups_started"],scan["groups_target"])
                self.assertEqual(scan["pending_groups"],0)
            self.assertLessEqual(len(item["groups"]),32)
            for group in item["groups"]:
                self.assertLessEqual(len(group["messages"]),32)
                for message in group["messages"]:
                    self.assertEqual(set(message),{"observed_server_id","conversation_id"})
                    self.assertEqual(message["conversation_id"],group["conversation_id"])
        return result

    @staticmethod
    def ids(frame):
        return [m["observed_server_id"] for g in frame["groups"] for m in g["messages"]]

    def test_no_options_preserve_v1_without_allocating_a_window_slot(self):
        result=self.run_cursor("noOpts",groups=40,messages=40,polls=2)
        self.assertFalse(result["extra"]["hasSlot"])

    def test_static_33rd_group_and_33rd_message_become_reachable_across_polls(self):
        frames=self.run_cursor(groups=33,messages=33,polls=4)["frames"]
        self.assertFalse(frames[0]["scan"]["finished"])
        self.assertTrue(all(f["scan"]["pass_index"]==1 for f in frames))
        self.assertIn("OBSERVED_SERVER_32_32",self.ids(frames[-1]))
        self.assertTrue(frames[-1]["scan"]["finished"])
        self.assertEqual(frames[-1]["scan"]["groups_finished"],33)
        self.assertEqual(frames[-1]["scan"]["messages_examined"],33*33)
        self.assertEqual(len({x for frame in frames for x in self.ids(frame)}),33*33)
        self.assertTrue(frames[-1]["truncated"])
        self.assertEqual(frames[-1]["status"],"CACHE_PARTIAL")

    def test_new_pass_advances_pass_but_global_batch_never_restarts(self):
        result=self.run_cursor(groups=1,messages=1,polls=3)
        self.assertEqual([f["scan"]["pass_index"] for f in result["frames"]],[1,2,3])
        self.assertEqual([f["scan"]["batch_index"] for f in result["frames"]],[1,2,3])
        self.assertEqual([f["scan"]["reset"] for f in result["frames"]],[True,False,False])
        self.assertEqual((result["extra"]["slotEnumerable"],result["extra"]["slotConfigurable"],result["extra"]["slotWritable"]),(False,True,False))

    def test_invalid_prefix_messages_and_groups_still_consume_their_initial_quota(self):
        for scenario,options in (("invalidFirstMessages",{"groups":1,"messages":33}),
                                 ("invalidFirstGroups",{"groups":33,"messages":1})):
            with self.subTest(scenario=scenario):
                frames=self.run_cursor(scenario,polls=2,**options)["frames"]
                self.assertEqual(self.ids(frames[0]),[])
                self.assertEqual(frames[0]["status"],"CACHE_PARTIAL")
                self.assertNotIn("CACHE_NO_CURRENT_MESSAGES",frames[0]["diagnostics"])
                self.assertEqual(len(self.ids(frames[1])),1)
                self.assertTrue(frames[1]["scan"]["finished"])

    def test_missing_group_maps_keep_valid_scan_progress_through_the_real_normalizer(self):
        from core.reception_cache_observer import BoundedCacheObservationIndex, normalize_cache_frame
        from core.reception_ingress import OwnedIngressScope
        frames=self.run_cursor("invalidFirstGroups",groups=33,messages=1,polls=2)["frames"]
        scope=OwnedIngressScope(platform="douyin",session_id="12345678123442348234123456789abc",
            shop_id="SYNTHETIC_SHOP",operator_id="SYNTHETIC_OPERATOR",document_epoch="SYNTHETIC_DOCUMENT",
            connection_epoch="SYNTHETIC_CACHE_CONNECTION",page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace",
            session_exists=True,identity_verified=True,owned_page=True)
        index=BoundedCacheObservationIndex()
        normalized=[]
        summaries=[]
        for raw in frames:
            raw=dict(raw,account_identity_verified=True,binding_matches=True)
            candidate=normalize_cache_frame(raw,scope,generation=1)
            self.assertTrue(candidate.valid,candidate.reason)
            self.assertFalse(candidate.can_schedule)
            normalized.append(candidate)
            summaries.append(index.accept(candidate).metadata())
        self.assertIn("CACHE_FIELD_UNVERIFIED",frames[0]["diagnostics"])
        self.assertNotIn("CACHE_MAP_UNAVAILABLE",frames[0]["diagnostics"])
        self.assertEqual(normalized[0].records,())
        self.assertEqual(normalized[0].scan.groups_started,32)
        self.assertEqual(normalized[0].scan.groups_finished,32)
        self.assertEqual(len(normalized[1].records),1)
        self.assertEqual(normalized[1].records[0].observed_server_id,"OBSERVED_SERVER_32_0")
        self.assertTrue(normalized[1].scan.finished)
        self.assertFalse(summaries[-1]["can_schedule"])

    def test_empty_groups_are_a_legal_completed_persistent_scan_not_message_qualification(self):
        frames=self.run_cursor(groups=40,messages=0,polls=2)["frames"]
        self.assertEqual([f["scan"]["groups_finished"] for f in frames],[32,40])
        self.assertTrue(frames[-1]["scan"]["finished"])
        self.assertNotIn("CACHE_NO_CURRENT_MESSAGES",frames[-1]["diagnostics"])
        frame=self.run_cursor(groups=0,messages=0,polls=1)["frames"][0]
        self.assertTrue(frame["scan"]["finished"])
        self.assertEqual(frame["status"],"CACHE_READ")

    def test_appended_groups_or_messages_do_not_extend_the_current_pass_quota(self):
        frames=self.run_cursor("appendGroups",groups=33,messages=1,polls=2)["frames"]
        self.assertEqual(frames[1]["scan"]["groups_target"],33)
        self.assertEqual(frames[1]["total_groups"],43)
        self.assertTrue(frames[1]["scan"]["finished"])
        self.assertEqual(len(self.ids(frames[1])),1)
        self.assertFalse(any(x.startswith("APPENDED_") for f in frames for x in self.ids(f)))
        frames=self.run_cursor("appendMessages",groups=1,messages=40,polls=2)["frames"]
        self.assertEqual(frames[1]["scan"]["messages_examined"],40)
        self.assertEqual(len(self.ids(frames[1])),8)
        self.assertTrue(frames[1]["scan"]["finished"])
        self.assertFalse(any(x.startswith("APPENDED_") for x in self.ids(frames[1])))

    def test_outer_early_done_is_unverified_without_fabricated_started_or_finished(self):
        frames=self.run_cursor("outerEarlyDone",groups=40,messages=1,polls=3)["frames"]
        self.assertEqual(frames[1]["status"],"UNVERIFIED")
        self.assertEqual(frames[1]["groups"],[])
        self.assertEqual((frames[1]["scan"]["groups_target"],frames[1]["scan"]["groups_started"],frames[1]["scan"]["groups_finished"]),(40,32,32))
        self.assertFalse(frames[1]["scan"]["finished"])
        self.assertEqual((frames[2]["scan"]["pass_index"],frames[2]["scan"]["groups_target"],frames[2]["scan"]["reset"]),(2,0,True))

    def test_deleted_or_replaced_active_maps_never_emit_stale_remaining_messages(self):
        for scenario in ("deleteActive","replaceActiveMap"):
            with self.subTest(scenario=scenario):
                frames=self.run_cursor(scenario,groups=1,messages=70,polls=3)["frames"]
                self.assertEqual(self.ids(frames[1]),[])
                self.assertTrue(frames[1]["scan"]["finished"])
                self.assertTrue(frames[1]["truncated"])
                self.assertIn("CACHE_FIELD_UNVERIFIED",frames[1]["diagnostics"])
                self.assertNotIn("OBSERVED_SERVER_0_32",self.ids(frames[1]))
                if scenario=="replaceActiveMap":self.assertEqual(self.ids(frames[2]),["REPLACEMENT_SERVER"])

    def test_source_reference_changes_and_initialization_recovery_start_a_reset_pass(self):
        for scenario in ("replaceRoot","replaceInfo","replaceGroupMap"):
            with self.subTest(scenario=scenario):
                frames=self.run_cursor(scenario,groups=1,messages=70,polls=2)["frames"]
                self.assertEqual((frames[1]["scan"]["pass_index"],frames[1]["scan"]["batch_index"],frames[1]["scan"]["reset"]),(2,2,True))
                self.assertIn("OBSERVED_SERVER_0_0",self.ids(frames[1]))
        frames=self.run_cursor("initRecovery",groups=1,messages=70,polls=3)["frames"]
        self.assertEqual(frames[1]["status"],"UNVERIFIED")
        self.assertEqual(frames[1]["groups"],[])
        self.assertEqual((frames[2]["scan"]["pass_index"],frames[2]["scan"]["reset"]),(2,True))

    def test_fake_native_iterators_or_corrupt_owned_state_fail_without_state_function_calls(self):
        for scenario,groups,messages in (("fakeOuter",40,1),("fakeActive",1,70),("stateAccessor",1,70),("stateCounter",1,70)):
            with self.subTest(scenario=scenario):
                frames=self.run_cursor(scenario,groups=groups,messages=messages,polls=2)["frames"]
                self.assertEqual(frames[1]["status"],"UNVERIFIED")
                self.assertEqual(frames[1]["groups"],[])
                self.assertIn("CACHE_CURSOR_UNVERIFIED",frames[1]["diagnostics"])

    def test_other_owner_token_and_accessor_slot_are_never_overwritten_or_deleted(self):
        for scenario in ("foreignSlot","slotAccessor","badOptions"):
            with self.subTest(scenario=scenario):
                frame=self.run_cursor(scenario,polls=1)["frames"][0]
                self.assertEqual(frame["status"],"UNVERIFIED")
                self.assertIn("CACHE_CURSOR_UNVERIFIED",frame["diagnostics"])
        result=self.run_cursor("wrongToken",groups=1,messages=70,polls=2)
        self.assertTrue(result["extra"]["sameOwner"])
        self.assertEqual(result["extra"]["cleanup"],{"schema_version":1,"cleanup_owned":False})
        self.assertEqual(result["frames"][1]["status"],"UNVERIFIED")
        self.assertEqual(result["frames"][2]["scan"]["batch_index"],2)

    def test_cleanup_only_deletes_exact_owned_slot_even_after_route_change(self):
        result=self.run_cursor("cleanup",groups=1,messages=70,polls=2)
        self.assertEqual(result["extra"]["cleanup"],{"schema_version":1,"cleanup_owned":True})
        self.assertFalse(result["extra"]["hasSlot"])
        self.assertTrue(result["frames"][1]["scan"]["reset"])
        self.assertEqual(self.run_cursor("cleanupOnly")["extra"]["cleanup"],{"schema_version":1,"cleanup_owned":False})

    def test_reduced_operation_budget_preserves_every_static_id_across_polls(self):
        frames=self.run_cursor(groups=4,messages=70,polls=40,operations=1000)["frames"]
        first_pass=[f for f in frames if f["scan"]["pass_index"]==1]
        self.assertTrue(any("CACHE_OPERATION_BUDGET_EXCEEDED" in f["diagnostics"] for f in first_pass))
        self.assertTrue(first_pass[-1]["scan"]["finished"])
        ids=[x for frame in first_pass for x in self.ids(frame)]
        self.assertEqual(len(ids),4*70)
        self.assertEqual(len(set(ids)),4*70)
        self.assertEqual(first_pass[-1]["scan"]["messages_examined"],4*70)

    def test_budget_interrupted_chunks_rotate_before_the_first_large_group_finishes(self):
        frames=self.run_cursor(groups=2,messages=500,polls=6,operations=700)["frames"]
        ids=[x for frame in frames for x in self.ids(frame)]
        self.assertTrue(any(x.startswith("OBSERVED_SERVER_0_") for x in ids))
        self.assertTrue(any(x.startswith("OBSERVED_SERVER_1_") for x in ids))
        self.assertTrue(all(f["scan"]["groups_finished"]==0 for f in frames))
        self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual(frames[-1]["scan"]["messages_examined"],len(ids))
        self.assertTrue(any("CACHE_OPERATION_BUDGET_EXCEEDED" in f["diagnostics"] for f in frames))


if __name__ == "__main__":
    unittest.main()
