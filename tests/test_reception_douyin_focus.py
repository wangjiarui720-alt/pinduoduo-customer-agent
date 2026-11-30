"""Only synthetic MST objects; no platform action or real account is used."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from core.reception_ingress import OwnedIngressScope
from core.reception_store_dispatch import StoreFocusRequest, StoreInboundEvent, StoreMessageRef
from ui.reception_store_focus import build_focus_script
from tests.test_reception_dom import HARNESS as DOM_HARNESS


SOURCE = (Path(__file__).resolve().parents[1] / "core" / "reception_douyin_focus.js").read_text(encoding="utf-8")
HARNESS = r"""
const fs=require('fs'),p=JSON.parse(fs.readFileSync(0,'utf8'));
let getters=0,sends=0,network=0,actions=0,reads=0,now=100000;
Date.now=()=>now;
const forbidden=()=>{getters++;throw Error('SECRET_GETTER');};
const scalar=value=>({value_:{storedValue:value}});
function mst(fields){const model={},values_=new Map();for(const key of Object.keys(fields)){
 values_.set(key,scalar(fields[key]));Object.defineProperty(model,key,{get:forbidden});}
 Object.defineProperty(model,Symbol('mobx administration'),{value:{values_},configurable:true});return model;}
const admin=m=>Object.getOwnPropertyDescriptor(m,Object.getOwnPropertySymbols(m)[0]).value.values_;
const leaf=(m,key)=>Map.prototype.get.call(admin(m),key).value_;
const target=mst({id:'conversation-B',buyerId:'buyer-B',serviceEntityId:'shop-fixture',content:'SECRET_BODY'});
const entries=new Map([['conversation-B',scalar(target)]]);
const info=mst({isInitPulling:false,isPullingConversations:false,conversationMap:{data_:entries}});
const called=[];
const buyerMap={setCurrentTalkingBuyer:function(buyer,service,options){actions++;
 called.push({buyer,service,args:arguments.length,undefinedOptions:options===undefined,bound:this===buyerMap});
 if(p.case==='reentrant')fn(cfg,reader);
 if(p.case==='actionThrow')throw Error('SECRET_ACTION_EXCEPTION');
 if(p.case==='actionReject')return Promise.reject(Error('SECRET_ACTION_EXCEPTION'));
}};
const root=mst({conversationsInfo:info,buyerMap});
globalThis.window={__monaGlobalStore:{data:{initContextData:{Store:{instance:root},im:{sendText(){sends++;}}}}}};
globalThis.location={protocol:'https:',hostname:'im.jinritemai.com',port:'',pathname:'/pc_seller_v2/main/workspace'};
globalThis.document=new Proxy({},{get(){throw Error('DOM use forbidden outside trusted reader');}});
globalThis.fetch=()=>{network++;throw Error('network forbidden');};
const cfg={enabled:p.enabled!==false,platform:'douyin',shop_id:'shop-fixture',operator_id:'operator-fixture',
 buyer_id:'buyer-B',conversation_id:'conversation-B',document_epoch:'document-fixture',
 nonce:'a'.repeat(32),issued_ms:100000,expires_ms:105000};
const base={schema_version:1,platform:'douyin',adapter_verified:true,account_identity_verified:true,
 account_diagnostics:[],account_state:{login_expired:false,network_error:false},diagnostics:[],
 identity:{shop_id:cfg.shop_id,operator_id:cfg.operator_id,customer_id:'buyer-A',conversation_id:'conversation-A'},
 baseline:{document_epoch:cfg.document_epoch},render_pending:false,composer_empty:true,attachments_present:false};
function reader(){const value=JSON.parse(JSON.stringify(base));reads++;
 if(p.case==='draft')value.composer_empty=false;
 if(p.case==='attachment')value.attachments_present=true;
 if(p.case==='account')value.account_identity_verified=false;
 if(p.case==='doc')value.baseline.document_epoch='new-doc';
 if(p.case==='pending')value.render_pending=true;
 if(p.case==='changeDraft'&&reads===2)value.composer_empty=false;
 if(p.case==='changeCustomer'&&reads===2)value.identity.customer_id='buyer-C';
 if(p.case==='replaceAtRead'&&reads===2)window.__monaGlobalStore.data.initContextData.Store.instance=mst({conversationsInfo:info,buyerMap});
 if(p.case==='expireAtRead'&&reads===2)now+=6000;
 return value;}
if(p.case==='wrongBuyer')leaf(target,'buyerId').storedValue='buyer-C';
if(p.case==='wrongConversation')leaf(target,'id').storedValue='conversation-C';
if(p.case==='wrongShop')leaf(target,'serviceEntityId').storedValue='shop-C';
if(p.case==='emptyService')leaf(target,'serviceEntityId').storedValue='';
if(p.case==='pulling')leaf(info,'isInitPulling').storedValue=true;
if(p.case==='missingTarget')Map.prototype.delete.call(entries,'conversation-B');
if(p.case==='rootGetter')Object.defineProperty(window,'__monaGlobalStore',{get:forbidden});
if(p.case==='fieldGetter')Object.defineProperty(leaf(target,'buyerId'),'storedValue',{get:forbidden});
if(p.case==='actionGetter')Object.defineProperty(buyerMap,'setCurrentTalkingBuyer',{get:forbidden});
if(p.case==='inheritedAction'){const action=buyerMap.setCurrentTalkingBuyer;delete buyerMap.setCurrentTalkingBuyer;Object.setPrototypeOf(buyerMap,{setCurrentTalkingBuyer:action});}
if(p.case==='initialOnly'){Map.prototype.delete.call(admin(target),'buyerId');target._initialSnapshot={buyerId:'buyer-B'};}
if(p.case==='badRoute')location.hostname='example.invalid';
if(p.case==='badNonce')cfg.nonce='not-a-valid-nonce';
if(p.case==='legacyFull'){
 const records=new Map([[cfg.nonce,{invoked:true}]]);
 for(let i=1;i<2048;i++)records.set(i.toString(16).padStart(32,'0'),{invoked:true});
 Object.defineProperty(window,'__duoduo_owned_focus_v1__',{value:{brand:'duoduo-owned-focus-v1',records}});
}
const fn=eval(p.source),first=fn(cfg,reader);
function select(sequence){
 return fn({...cfg,nonce:sequence.toString(16).padStart(32,'0'),issued_ms:now,expires_ms:now+5000},reader);
}
let replay=null,recovered=null,full=null,stillLive=null;
if(p.replay){location.pathname='/login/common';cfg.enabled=false;now+=6000;replay=fn(cfg,reader);}
if(p.case==='capacity'){
 for(let i=1;i<2047;i++)select(i);
 now+=2000;
 const live={...cfg,nonce:(2047).toString(16).padStart(32,'0'),issued_ms:now,expires_ms:now+5000};
 fn(live,reader);
 full=select(2048);
 now+=4000;
 recovered=select(2049);
 stillLive=fn(live,reader);
 now-=6000;
 replay=fn(cfg,reader);
}else if(p.case==='legacyFull'){
 recovered=select(2048);
 replay=fn(cfg,reader);
}
process.stdout.write(JSON.stringify({first,replay,recovered,full,stillLive,getters,sends,network,actions,reads,called}));
"""


@unittest.skipUnless(shutil.which("node"), "Node needed for synthetic focus contract")
class DouyinFocusTests(unittest.TestCase):
    def run_case(self, case="ready", **options):
        completed = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": SOURCE, "case": case, **options}),
            capture_output=True, encoding="utf-8", timeout=10, check=True)
        data = json.loads(completed.stdout)
        self.assertEqual((data["getters"], data["sends"], data["network"]), (0, 0, 0))
        self.assertNotIn("SECRET_", completed.stdout)
        self.assertEqual(set(data["first"]), {"schema_version", "status", "invoked", "can_send", "reason"})
        self.assertIs(data["first"]["can_send"], False)
        return data

    def test_exact_current_conversation_mapping_invokes_owner_once_with_three_arguments(self):
        result = self.run_case()
        self.assertEqual(result["first"]["status"], "FOCUS_INVOKED")
        self.assertEqual(result["actions"], 1)
        self.assertEqual(result["called"], [{"buyer": "buyer-B", "service": "shop-fixture", "args": 3,
            "undefinedOptions": True, "bound": True}])
        self.assertEqual(result["reads"], 2)

    def test_default_permission_never_invokes_or_reads_customer_page(self):
        result = self.run_case(enabled=False)
        self.assertEqual(result["first"]["reason"], "FOCUS_DISABLED")
        self.assertEqual((result["actions"], result["reads"]), (0, 0))

    def test_exact_cache_binding_required_without_split_or_initial_fallback(self):
        for case in ("wrongBuyer", "wrongConversation", "wrongShop", "emptyService", "missingTarget", "initialOnly", "pulling"):
            with self.subTest(case=case):
                result = self.run_case(case)
                self.assertEqual(result["actions"], 0)
                self.assertFalse(result["first"]["invoked"])

    def test_getters_and_inherited_business_action_are_never_called(self):
        for case in ("rootGetter", "fieldGetter", "actionGetter", "inheritedAction"):
            with self.subTest(case=case):
                self.assertEqual(self.run_case(case)["actions"], 0)

    def test_current_manual_account_document_pending_and_route_guards_precede_action(self):
        for case in ("draft", "attachment", "account", "doc", "pending", "badRoute", "badNonce"):
            with self.subTest(case=case):
                self.assertEqual(self.run_case(case)["actions"], 0)

    def test_second_snapshot_and_source_references_are_rechecked_at_commit(self):
        for case in ("changeDraft", "changeCustomer", "replaceAtRead", "expireAtRead"):
            with self.subTest(case=case):
                self.assertEqual(self.run_case(case)["actions"], 0)

    def test_nonce_replay_after_route_permission_and_lease_change_remains_unknown(self):
        result = self.run_case(replay=True)
        self.assertEqual(result["actions"], 1)
        self.assertTrue(result["replay"]["invoked"])
        self.assertEqual(result["replay"]["status"], "FOCUS_UNVERIFIED")
        self.assertEqual(result["reads"], 2)

    def test_selection_capacity_recovers_without_allowing_old_replay_on_clock_rollback(self):
        result = self.run_case("capacity")
        self.assertIs(result["recovered"]["invoked"], True)
        self.assertIs(result["full"]["invoked"], False)
        self.assertEqual(result["stillLive"]["reason"], "FOCUS_ALREADY_INVOKED")
        self.assertIs(result["replay"]["invoked"], False)
        self.assertEqual(result["actions"], 2049)

    def test_full_legacy_page_keeps_replay_protection_and_allows_new_selection(self):
        result = self.run_case("legacyFull")
        self.assertEqual(result["first"]["reason"], "FOCUS_ALREADY_INVOKED")
        self.assertIs(result["recovered"]["invoked"], True)
        self.assertEqual(result["replay"]["reason"], "FOCUS_ALREADY_INVOKED")
        self.assertEqual(result["actions"], 1)

    def test_throw_reject_and_reentry_never_repeat_selection_or_authorize_send(self):
        for case in ("actionThrow", "actionReject", "reentrant"):
            with self.subTest(case=case):
                result = self.run_case(case, replay=True)
                self.assertEqual(result["actions"], 1)
                self.assertTrue(result["first"]["invoked"])
                self.assertTrue(result["replay"]["invoked"])
        self.assertEqual(self.run_case("actionThrow")["first"]["status"], "FOCUS_UNVERIFIED")

    def test_real_builder_uses_original_current_fiber_reader_and_canonical_shop_before_action(self):
        scope = OwnedIngressScope(session_id="synthetic-sid", shop_id="shop-actual-1", operator_id="operator-actual-1",
            document_epoch="3:123456789", connection_epoch="synthetic-connection",
            page_url="https://im.jinritemai.com/pc_seller_v2/main/workspace", session_exists=True,
            identity_verified=True, owned_page=True)
        event = StoreInboundEvent(scope, 1, StoreMessageRef("customer-actual-1", "conversation-actual-1", "server-actual-3"),
            1000.0, source="verified_realtime_event", realtime_verified=True, message_identity_verified=True,
            association_verified=True, direction_verified=True, generation_verified=True,
            direction="buyer", history=False, automated_source=False, suppressed=False)
        request = StoreFocusRequest(event, "b" * 32, 1, 1008.0)
        profile = {"verified": True, "reader": "douyin_native_mst_v1", "read_only": False,
            "allow_send": True, "send_protocol": "native_sdk_v1", "revision": "synthetic",
            "evidence": "Synthetic owned target selection only"}
        script = build_focus_script(request, profile, 3, enabled=True, now_ms=100000)
        setup = r"""
Date.now=()=>100000;let focusCalls=0;
const scalar=value=>({value_:{storedValue:value}});
function focusModel(fields){const model={},values_=new Map();for(const key of Object.keys(fields)){
 values_.set(key,scalar(fields[key]));Object.defineProperty(model,key,{get(){nativeGetterCalls++;throw Error('not read');}});}
 Object.defineProperty(model,Symbol('mobx administration'),{value:{values_}});return model;}
const root=window.__monaGlobalStore.data.initContextData.Store.instance;
const rootValues=root[Object.getOwnPropertySymbols(root)[0]].values_;
const target=focusModel({id:'conversation-actual-1',buyerId:'customer-actual-1',serviceEntityId:'shop-actual-1'});
const info=focusModel({isInitPulling:false,isPullingConversations:false,
 conversationMap:{data_:new Map([['conversation-actual-1',scalar(target)]])}});
rootValues.set('conversationsInfo',scalar(info));
rootValues.set('buyerMap',scalar({setCurrentTalkingBuyer(buyer,service,options){
 if(buyer!=='customer-actual-1'||service!=='shop-actual-1'||options!==undefined)throw Error('wrong target');focusCalls++;}}));
"""
        harness = DOM_HARNESS.replace("const result=eval(p.script);", setup +
            "const result=eval(p.script);result.fixture_focus_calls=focusCalls;result.fixture_getter_calls=nativeGetterCalls;")
        for mutation, invoked in ((None, True), ("missingShopId", False), ("monaPlaceholder", True), ("noMessages", False)):
            with self.subTest(mutation=mutation):
                completed = subprocess.run([shutil.which("node"), "-e", harness], input=json.dumps({"script": script,
                    "nativeFixture": True, "nativeSendFixture": True, "nativeMutation": mutation}),
                    capture_output=True, encoding="utf-8", timeout=10, check=True)
                result = json.loads(completed.stdout)
                self.assertEqual(result["result"]["invoked"], invoked)
                self.assertEqual(result["result"]["fixture_focus_calls"], int(invoked))
                self.assertEqual(result["clicks"], 0)
                self.assertEqual(result["result"]["fixture_getter_calls"], 0)
