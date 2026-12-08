"""Execute generated JS on a synthetic DOM harness, never a real platform."""
import copy
import json
import shutil
import subprocess
import unittest
import re
from unittest.mock import patch

from core.reception_dom import (build_snapshot_script, build_send_script, normalize_snapshot,
    normalize_send_result, confirm_outbound, validate_profile, build_account_identity_script, normalize_account_identity,
    DEFAULT_PROFILES, send_protocol, build_send_prepare_script, build_send_commit_script, build_send_abort_script)


PROFILE = {
    "verified": True, "revision": "synthetic-v1", "evidence": "Synthetic DOM fixture only, not a production platform selector",
    "identity": {
        "shop_id": {"selector": "#shop", "attribute": "data-shop-id"},
        "operator_id": {"selector": "#operator", "attribute": "data-operator-id"},
        "customer_id": {"selector": "#conversation", "attribute": "data-customer-id"},
        "conversation_id": {"selector": "#conversation", "attribute": "data-conversation-id"},
    },
    "messages": {"scope_selector": "#timeline", "selector": "[data-message-id]",
        "id_attribute": "data-message-id", "id_kind": "platform", "order": "oldest_first",
        "direction_attribute": "data-direction", "inbound_values": ["customer"], "outbound_values": ["merchant"],
        "system_values": ["system"], "type_attribute": "data-kind", "text_values": ["text"], "text_selector": ".message-text"},
    "latest": {"selector": "#timeline", "attribute": "data-at-latest", "values": ["true"]},
    "composer": {"selector": "#composer", "attachments_selector": "#pending-attachments"},
    "send": {"selector": "#send"},
}


FIXTURE_NOW_MS = 1_800_000_000_000


def setUpModule():
    # Each browser subprocess represents a new, independent test document.
    # Give the lease issuer and these synthetic renderers the same clock.
    clock = unittest.enterModuleContext(patch("core.reception_dom.time"))
    clock.time.return_value = FIXTURE_NOW_MS / 1000


HARNESS = r"""
const fs = require('fs');
const p = JSON.parse(fs.readFileSync(0, 'utf8'));
if (Number.isSafeInteger(p.fixtureNowMs)) Date.now = () => p.fixtureNowMs;
class Element {
  constructor(tag='DIV', attrs={}, text='') { this.tagName=tag;this.attrs=attrs;this.textContent=text;
    this.isConnected=true;this.disabled=false;this.readOnly=false;this.hidden=false;this.children={}; }
  getAttribute(key) { return this.attrs[key] ?? null; }
  getClientRects() { return this.hidden ? [] : [{}]; }
  querySelectorAll(selector) { return this.children[selector] || []; }
  dispatchEvent(event) { if(event.type==='input' && p.inputMutation && !this.mutated) {
    this.mutated=true; mutate(p.inputMutation); } return true; }
  click() { clicks++; if(p.echo) { addMessage('outbound-actual-2','merchant',composer.value);
    composer.value=''; } if(p.throwClick) throw Error('uncertain dispatch'); }
}
global.HTMLTextAreaElement=class extends Element {
  constructor(){super('TEXTAREA');this.storedValue='';}
  get value(){return this.storedValue;} set value(value){this.storedValue=value;}
};
global.HTMLInputElement=class extends HTMLTextAreaElement {};
global.Event=class {constructor(type,opts){this.type=type;this.opts=opts;}};
global.getComputedStyle=node=>({display:node.hidden?'none':'block',visibility:'visible'});
global.location={protocol:'https:',hostname:'mms.pinduoduo.com',port:'',pathname:'/chat-merchant/index.html'};
global.performance={timeOrigin:123456789};
const shop=new Element('DIV',{'data-shop-id':'shop-actual-1'});
const operator=new Element('DIV',{'data-operator-id':'operator-actual-1'});
const conversation=new Element('DIV',{'data-customer-id':'customer-actual-1','data-conversation-id':'conversation-actual-1'});
const timeline=new Element('DIV',{'data-at-latest':'true'});
const composer=new HTMLTextAreaElement();
const button=new Element('BUTTON');
global.window={fixtureIdentity:{customerId:'customer-actual-1'}};
shop.__reactProps$fixture={shopId:'shop-actual-1'};
operator.__reactFiber$fixture={memoizedProps:{operatorId:'operator-actual-1'},return:null};
const nodes={'#shop':[shop],'#operator':[operator],'#conversation':[conversation],'#timeline':[timeline],
  '#composer':[composer],'#send':[button],'#pending-attachments':[]};
global.document={querySelectorAll:selector=>nodes[selector]||[]};
let clicks=0;
timeline.children['[data-message-id]']=[];
function addMessage(id,direction,text,kind='text') {
  const node=new Element('DIV',{'data-message-id':id,'data-direction':direction,'data-kind':kind});
  node.children['.message-text']=[new Element('SPAN',{},text)];
  timeline.children['[data-message-id]'].push(node);return node;
}
addMessage('outbound-actual-0','merchant','Earlier reply');
addMessage('inbound-actual-1','customer','Customer question');
function mutate(kind) {
 switch(kind) {
  case 'human': composer.value='Human draft';break;
  case 'attachment':nodes['#pending-attachments']=[new Element()];break;
  case 'identity':conversation.attrs['data-customer-id']='other-customer';break;
  case 'operator':operator.attrs['data-operator-id']='other-operator';break;
  case 'conversation':conversation.attrs['data-conversation-id']='other-conversation';break;
  case 'latest':addMessage('inbound-actual-2','customer','New question');break;
  case 'edit':timeline.children['[data-message-id]'][1].children['.message-text'][0].textContent='Edited question';break;
  case 'outbound':addMessage('outbound-actual-1','merchant','Human replied');break;
  case 'missingId':delete conversation.attrs['data-conversation-id'];break;
  case 'nickname':delete conversation.attrs['data-customer-id'];conversation.textContent='Same nickname';break;
  case 'direction':timeline.children['[data-message-id]'][1].attrs['data-direction']='unclear';break;
  case 'duplicateId':addMessage('inbound-actual-1','customer','duplicate');break;
  case 'nontext':timeline.children['[data-message-id]'][1].attrs['data-kind']='image';break;
  case 'duplicateControl':nodes['#composer'].push(new HTMLTextAreaElement());break;
  case 'disabled':button.disabled=true;break;
  case 'notLatest':timeline.attrs['data-at-latest']='false';break;
  case 'wrongRoute':location.hostname='mms.pinduoduo.com.evil.example';break;
  case 'reload':performance.timeOrigin++;break;
  case 'expireLease':Date.now=()=>Number.MAX_SAFE_INTEGER;break;
  case 'getter':Object.defineProperty(shop.__reactProps$fixture,'shopId',{get(){throw Error('getter must not execute');}});break;
 }
}
if(p.mutation)mutate(p.mutation);
if(p.nativeFixture) {
 location.hostname='im.jinritemai.com';location.pathname='/pc_seller_v2/main/workspace';
 global.window={__mona_store__:{shopId:'shop-actual-1'}};
 global.nativeGetterCalls=0;
 const symbol=Symbol('mobx administration');
 function model(values){
  const item={};const map=new Map();
  for(const [key,value]of Object.entries(values)){
   Object.defineProperty(item,key,{get(){global.nativeGetterCalls++;throw Error('application getter must not run');}});
   map.set(key,{value_:{storedValue:value,_initialSnapshot:'STALE_INITIAL_SNAPSHOT'}});
  }
  item[symbol]={values_:map};return item;
 }
 const models=[
  model({serverId:'server-actual-1',conversationId:'conversation-actual-1',sender:'customer-actual-1',content:'Current first question'}),
  model({serverId:'server-actual-2',conversationId:'conversation-actual-1',sender:'shop-actual-1',content:'Earlier shop reply'}),
  model({serverId:'server-actual-3',conversationId:'conversation-actual-1',sender:'customer-actual-1',content:'Current latest question'})];
 const self=model({id:'operator-actual-1',loginExpired:false,networkError:false});
 const shopInfo=model({id:'shop-actual-1'}),instance=model({selfInfo:self,shopInfo});
 window.__monaGlobalStore={data:{initContextData:{Store:{instance}}}};
 const list=new Element();list.__reactFiber$fixture={return:{memoizedProps:{data:models}}};
 const scroll=new Element();scroll.scrollHeight=1000;scroll.clientHeight=400;scroll.scrollTop=600;
 list.children['.scroller']=[scroll];
 const bubbles=models.map((item,index)=>{
  const bubble=new Element('DIV',{},item[symbol].values_.get('content').value_.storedValue);
  bubble.classList={contains:key=>key===(index===1?'messageIsMe':'messageNotMe')};
  let fiber={memoizedProps:{message:item}};
  for(let i=0;i<4;i++)fiber={return:fiber};
  bubble.__reactFiber$fixture=fiber;return bubble;
 });
 list.children['.leaveMessage']=bubbles;
 // React retains an attached host Fiber while its alternate can be current.
 // Build actual root/current/child/sibling topology, including reused MST models.
 const rootState={};
 function rebuildNativeTree(){
  const a={tag:3,stateNode:rootState,return:null},b={tag:3,stateNode:rootState,return:null};
  a.alternate=b;b.alternate=a;rootState.current=b;
  const pa={tag:0,return:a,memoizedProps:{data:models}},pb={tag:0,return:b,memoizedProps:{data:models}};
  pa.alternate=pb;pb.alternate=pa;a.child=pa;b.child=pb;
  const la={tag:5,stateNode:list,return:pa},lb={tag:5,stateNode:list,return:pb};
  la.alternate=lb;lb.alternate=la;pa.child=la;pb.child=lb;list.__reactFiber$fixture=la;
  let previousA=null,previousB=null;
  for(const bubble of bubbles){
   let old=bubble.__reactFiber$fixture,item;
   for(let depth=0;old&&depth<=6;depth++,old=old.return)if(old.memoizedProps&&old.memoizedProps.message){item=old.memoizedProps.message;break;}
   let fa={tag:0,memoizedProps:{message:item},return:la},fb={tag:0,memoizedProps:{message:item},return:lb};
   fa.alternate=fb;fb.alternate=fa;
   if(previousA)previousA.sibling=fa;else la.child=fa;
   if(previousB)previousB.sibling=fb;else lb.child=fb;
   previousA=fa;previousB=fb;
   for(let depth=0;depth<4;depth++){
    const ca={tag:depth===3?5:0,return:fa},cb={tag:depth===3?5:0,return:fb};
    ca.alternate=cb;cb.alternate=ca;fa.child=ca;fb.child=cb;fa=ca;fb=cb;
   }
   fa.stateNode=bubble;fb.stateNode=bubble;bubble.__reactFiber$fixture=fa;
  }
 }
 const box=new Element();box.children['img,video,audio,canvas']=[];box.children['input[type=file]']=[];
 nodes['#im-input-box']=[box];
 nodes['.messageList']=[list];nodes["textarea[class*='inputArea_']"]=[composer];
 nodes["#im-input-box textarea[class*='inputArea_']"]=[composer];
 global.getComputedStyle=node=>({display:'block',visibility:'visible',overflowY:node===scroll?'auto':'visible'});
 if(p.nativeMutation==='currentContent')models[2][symbol].values_.get('content').value_.storedValue='Edited current state';
 if(p.nativeMutation==='missingShop')instance[symbol].values_.delete('shopInfo');
 if(p.nativeMutation==='missingShopId')shopInfo[symbol].values_.delete('id');
 if(p.nativeMutation==='differentShop')shopInfo[symbol].values_.get('id').value_.storedValue='other-official-shop';
 if(p.nativeMutation==='monaPlaceholder')window.__mona_store__.shopId='99';
 if(p.nativeMutation==='missingMona')delete window.__mona_store__;
 if(p.nativeMutation==='monaGetter')Object.defineProperty(window.__mona_store__,'shopId',{get(){global.nativeGetterCalls++;throw Error('telemetry getter must not run');}});
 if(p.nativeMutation==='shopIdGetter')Object.defineProperty(shopInfo[symbol].values_.get('id').value_,'storedValue',{get(){global.nativeGetterCalls++;throw Error('MST getter must not run');}});
 if(p.nativeMutation==='shopInfoGetter')Object.defineProperty(instance[symbol].values_.get('shopInfo').value_,'storedValue',{get(){global.nativeGetterCalls++;throw Error('MST model getter must not run');}});
 if(p.nativeMutation==='shopIdInitialOnly'){
  const node=shopInfo[symbol].values_.get('id').value_;delete node.storedValue;node._initialSnapshot='shop-actual-1';
  shopInfo._initialSnapshot={id:'shop-actual-1'};
 }
 if(p.nativeMutation==='differentCustomer')models[2][symbol].values_.get('sender').value_.storedValue='other-customer';
 if(p.nativeMutation==='loginExpired')self[symbol].values_.get('loginExpired').value_.storedValue=true;
 if(p.nativeMutation==='networkError')self[symbol].values_.get('networkError').value_.storedValue=true;
 if(p.nativeMutation==='noMessages')nodes['.messageList']=[];
 if(p.nativeMutation==='notLatestPosition')scroll.scrollTop=200;
 if(p.nativeMutation==='unrenderedModelTail')bubbles.pop();
 if(p.nativeMutation==='extremePosition'){scroll.scrollHeight=Number.MAX_VALUE;scroll.clientHeight=1;scroll.scrollTop=-Number.MAX_VALUE;}
 if(p.nativeMutation==='nonfinitePosition'){scroll.scrollHeight=NaN;scroll.scrollTop=Infinity;}
 rebuildNativeTree();
 if(p.nativeSendFixture) {
  const sent=[];let pending='',stateText='',pendingInboundModel=null;
  composer.__reactFiber$fixture={memoizedProps:{value:'',onChange:()=>{}}};
  composer.__reactProps$fixture={value:'',onChange:()=>{}};
  button.textContent='发 送';button.parentElement=box;
  button.__reactFiber$fixture={memoizedProps:{}};
  button.__reactProps$fixture={};
  nodes['#im-input-box div.xyr2h3Spq6gTVjER_ECV.nADeEUpSWFT1d_qFhP8r']=[button];
  const render=()=>{
   const captured=stateText;
   composer.__reactProps$fixture.value=captured;
   button.__reactProps$fixture.onClick=()=>sent.push(captured);
   if(!p.nativeStaleFiber || captured===''){
    composer.__reactFiber$fixture.memoizedProps.value=captured;
    button.__reactFiber$fixture.memoizedProps.onClick=button.__reactProps$fixture.onClick;
   }
  };
  render();
  button.click=()=>{clicks++;button.__reactProps$fixture.onClick();if(p.throwClick)throw Error('after click');};
  const sync=()=>{stateText=pending;render();};
  const change=kind=>{
   if(kind==='human'){composer.value='Human draft';pending=composer.value;sync();}
   if(kind==='identity')for(const item of [models[0],models[2]])item[symbol].values_.get('sender').value_.storedValue='another-customer';
   if(kind==='inbound'){
    const item=model({serverId:'server-new-4',conversationId:'conversation-actual-1',sender:'customer-actual-1',content:'New inbound'});
    models.push(item);const node=new Element('DIV',{},'New inbound');node.classList={contains:key=>key==='messageNotMe'};
    let fiber={memoizedProps:{message:item}};for(let i=0;i<4;i++)fiber={return:fiber};node.__reactFiber$fixture=fiber;bubbles.push(node);
   }
   if(kind==='pendingInboundDom'){
    pendingInboundModel=model({serverId:'server-dom-first-4',conversationId:'conversation-actual-1',sender:'unverified-other-customer',content:'Pending inbound'});
    const node=new Element('DIV',{},'Pending inbound');node.classList={contains:key=>key==='messageNotMe'};
    let fiber={memoizedProps:{message:pendingInboundModel}};for(let i=0;i<4;i++)fiber={return:fiber};
    node.__reactFiber$fixture=fiber;bubbles.push(node);
   }
   if(kind==='confirmInboundData'){
    pendingInboundModel[symbol].values_.get('sender').value_.storedValue='customer-actual-1';
    models.push(pendingInboundModel);pendingInboundModel=null;
   }
   if(kind==='attachment')box.children['img,video,audio,canvas']=[new Element('IMG')];
   if(kind==='disabled')button.disabled=true;
   if(kind==='expiredLogin')self[symbol].values_.get('loginExpired').value_.storedValue=true;
   if(kind==='historyLayout')bubbles.shift();
   if(kind==='pendingModel')models.splice(1,0,model({id:'local-client-only',serverId:'',conversationId:'conversation-actual-1'}));
   if(kind==='staleFiberCandidate')composer.__reactFiber$fixture.memoizedProps.value=pending;
   if(kind==='removeHostProps')delete composer.__reactProps$fixture;
   rebuildNativeTree();
  };
  composer.dispatchEvent=event=>{
   if(event.type==='input'){
    if(p.nativeUpdateEvent!=='change'){
     pending=composer.value;
     if(p.nativeReactImmediate)sync();
    }
    if(p.nativeInputMutation&&!composer.once){composer.once=true;change(p.nativeInputMutation);}
   }
   if(event.type==='change'&&p.nativeUpdateEvent==='change'){
    pending=composer.value;if(p.nativeReactImmediate)sync();
   }
   return true;
  };
  global.fixtureNative={sync,change,sent};
  if(p.nativeHostProps==='missing')delete composer.__reactProps$fixture;
  if(p.nativeHostProps==='ambiguous')composer.__reactProps$other={value:''};
  if(p.nativeHostProps==='accessor')Object.defineProperty(composer,'__reactProps$fixture',{get(){throw Error('host props getter must not execute');}});
  global.getComputedStyle=node=>({display:'block',visibility:'visible',overflowY:node===scroll?'auto':'visible',
    pointerEvents:'auto',cursor:'pointer',opacity:'1'});
 }
 if(p.nativeGeometry) {
  const originalStyle=global.getComputedStyle;
  list.scrollHeight=1000;list.clientHeight=400;list.scrollTop=600;
  global.getComputedStyle=node=>({...originalStyle(node),overflowY:node===list?'scroll':originalStyle(node).overflowY});
  if(p.nativeGeometry!=='ambiguous')list.children['.scroller']=[];
  if(p.nativeGeometry==='short'){
   list.scrollHeight=list.clientHeight;list.scrollTop=0;
   global.getComputedStyle=node=>({...originalStyle(node),overflowY:node===list?'auto':originalStyle(node).overflowY});
  }
  if(p.nativeGeometry==='notBottom')list.scrollTop=200;
  if(p.nativeGeometry==='threshold3')list.scrollTop=597;
  if(p.nativeGeometry==='thresholdOver3')list.scrollTop=596.9;
  if(p.nativeGeometry==='nan')list.scrollHeight=NaN;
  if(p.nativeGeometry==='infinity')list.scrollTop=Infinity;
  if(p.nativeGeometry==='zeroClient')list.clientHeight=0;
  if(p.nativeGeometry==='negativeTop')list.scrollTop=-1;
  if(p.nativeGeometry==='beyondBottom')list.scrollTop=601;
  if(p.nativeGeometry==='composer')list.children['#im-input-box']=[box];
  if(p.nativeGeometry==='noOverflow')global.getComputedStyle=node=>({...originalStyle(node),overflowY:'visible'});
  if(p.nativeGeometry==='ancestorOnly'){
   list.parentElement=scroll;nodes['.scroller']=[scroll];
   global.getComputedStyle=node=>({...originalStyle(node),overflowY:node===scroll?'auto':'visible'});
  }
 }
}
const result=eval(p.script);
process.stdout.write(JSON.stringify({result,clicks,composer:composer.value,
  customer:conversation.attrs['data-customer-id'],nativeSent:global.fixtureNative?global.fixtureNative.sent:[]}));
"""


@unittest.skipUnless(shutil.which("node"), "Node is needed to execute the synthetic DOM contract")
class ReceptionDomTests(unittest.TestCase):
    def run_script(self, script, **options):
        proc = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"script": script, "fixtureNowMs": FIXTURE_NOW_MS, **options}),
            text=True, encoding="utf-8", capture_output=True, timeout=10, check=True)
        return json.loads(proc.stdout)

    def snapshot(self, **options):
        return normalize_snapshot(self.run_script(build_snapshot_script("pinduoduo", PROFILE), **options)["result"], "pinduoduo")

    def test_default_platforms_never_claim_unverified_send_capability(self):
        # Pinduoduo's default is now a deliberately approved embedded-page send
        # profile; it validates and reports send, rather than failing closed.
        verified, errors = validate_profile(DEFAULT_PROFILES["pinduoduo"])
        self.assertEqual(errors, [])
        self.assertFalse(verified["read_only"])
        self.assertTrue(verified["allow_send"])
        douyin = normalize_snapshot(self.run_script(build_snapshot_script("douyin"), nativeFixture=True)["result"], "douyin")
        self.assertFalse(douyin["replyable"])
        self.assertTrue(douyin["read_only"])
        self.assertIn("READ_ONLY_NATIVE_ADAPTER", douyin["diagnostics"])
        self.assertTrue(douyin["account_identity_verified"])
        self.assertIn("SEND_CONTROL_UNVERIFIED", douyin["diagnostics"])

    def test_native_mst_reader_uses_current_server_ids_and_never_calls_getters(self):
        script = build_snapshot_script("douyin")
        current = normalize_snapshot(self.run_script(script, nativeFixture=True)["result"], "douyin")
        self.assertEqual(current["shop_id"], "shop-actual-1")
        self.assertEqual(current["customer_id"], "customer-actual-1")
        self.assertEqual(current["conversation_id"], "conversation-actual-1")
        self.assertEqual(current["operator_id"], "operator-actual-1")
        self.assertEqual([message["message_id"] for message in current["messages"]],
                         ["server-actual-1", "server-actual-2", "server-actual-3"])
        self.assertTrue(current["at_latest"])
        self.assertEqual(current["latest_inbound"]["text"], "Current latest question")
        self.assertNotIn("NATIVE_MST_READ_FAILED", current["diagnostics"])
        changed = self.run_script(script, nativeFixture=True, nativeMutation="currentContent")["result"]
        self.assertEqual(changed["latest_inbound"]["text"], "Edited current state")
        self.assertNotEqual(changed["latest_inbound"]["text"], "STALE_INITIAL_SNAPSHOT")

    def test_native_mst_identity_ambiguity_stays_blocked(self):
        for mutation, key in (("missingShop", "shop_id"), ("differentCustomer", "customer_id")):
            current = normalize_snapshot(self.run_script(build_snapshot_script("douyin"), nativeFixture=True,
                                         nativeMutation=mutation)["result"], "douyin")
            self.assertFalse(current["replyable"])
            self.assertEqual(current[key], "")

    def test_account_identity_is_independent_of_missing_conversation_or_send_controls(self):
        script=build_account_identity_script("douyin")
        raw=self.run_script(script,nativeFixture=True,nativeMutation="noMessages")["result"]
        identity=normalize_account_identity(raw,"douyin")
        self.assertTrue(identity["verified"],identity["diagnostics"])
        self.assertEqual(identity["shop_id"],"shop-actual-1")
        self.assertEqual(identity["user_id"],"operator-actual-1")
        self.assertEqual(raw["messages"],[])
        self.assertNotIn("NATIVE_MESSAGE_LIST_UNAVAILABLE",raw["diagnostics"])
        for mutation in ("loginExpired","networkError","missingShop"):
            raw=self.run_script(script,nativeFixture=True,nativeMutation=mutation)["result"]
            self.assertFalse(normalize_account_identity(raw,"douyin")["verified"])

    def test_canonical_shop_uses_live_mst_and_ignores_different_missing_or_accessor_mona_telemetry(self):
        probe_profile=copy.deepcopy(DEFAULT_PROFILES["douyin"])
        probe_profile.update(reader="douyin_mobx_backing_schema_v1",native_snapshot=True)
        scripts=(build_account_identity_script("douyin"),build_snapshot_script("douyin",probe_profile))
        for script in scripts:
            for mutation in ("monaPlaceholder","missingMona","monaGetter"):
                with self.subTest(reader="probe" if script is scripts[1] else "canonical",mutation=mutation):
                    wrapped="(()=>{const raw="+script+";return {raw,getter_calls:global.nativeGetterCalls};})()"
                    result=self.run_script(wrapped,nativeFixture=True,nativeMutation=mutation)["result"]
                    raw=result["raw"]
                    self.assertTrue(normalize_account_identity(raw,"douyin")["verified"])
                    self.assertEqual(raw["identity"]["shop_id"],"shop-actual-1")
                    source=raw["identity_sources"]["shop_id"]
                    self.assertEqual(source["kind"],"window_mobx_mst")
                    self.assertEqual(source["global_key"],"__monaGlobalStore")
                    self.assertEqual(source["path"],["data","initContextData","Store","instance"])
                    self.assertEqual(source["mobx_fields"],["shopInfo","id"])
                    self.assertEqual(result["getter_calls"],0)

    def test_missing_accessor_or_initial_only_mst_shop_never_falls_back_to_matching_mona(self):
        script=build_account_identity_script("douyin")
        for mutation in ("missingShop","missingShopId","shopIdGetter","shopInfoGetter","shopIdInitialOnly"):
            with self.subTest(mutation=mutation):
                wrapped="(()=>{const raw="+script+";return {raw,getter_calls:global.nativeGetterCalls};})()"
                result=self.run_script(wrapped,nativeFixture=True,nativeMutation=mutation)["result"]
                raw=result["raw"]
                self.assertEqual(raw["identity"]["shop_id"],"")
                self.assertIn("CURRENT_SHOP_ID_UNVERIFIED",raw["account_diagnostics"])
                self.assertFalse(normalize_account_identity(raw,"douyin")["verified"])
                self.assertEqual(result["getter_calls"],0)

    def test_different_live_mst_shop_is_returned_without_relabeling_it_as_saved_mona_shop(self):
        raw=self.run_script(build_account_identity_script("douyin"),nativeFixture=True,
                            nativeMutation="differentShop")["result"]
        account=normalize_account_identity(raw,"douyin")
        self.assertTrue(account["verified"])
        self.assertEqual(account["shop_id"],"other-official-shop")
        self.assertNotEqual(account["shop_id"],"shop-actual-1")

    def test_readonly_profile_cannot_send_even_with_complete_forged_expected(self):
        expected = self.snapshot()
        expected["platform"] = "douyin"
        script = build_send_script("douyin", expected, "Do not send")
        result = self.run_script(script)
        self.assertFalse(result["result"]["submitted"])
        self.assertEqual(result["clicks"], 0)
        self.assertEqual(result["composer"], "")

    def test_snapshot_has_real_attribute_identity_and_baseline(self):
        snapshot = self.snapshot()
        self.assertTrue(snapshot["replyable"], snapshot["diagnostics"])
        self.assertEqual(snapshot["customer_id"], "customer-actual-1")
        self.assertEqual(snapshot["identity_sources"]["customer_id"]["attribute"], "data-customer-id")
        self.assertEqual(snapshot["baseline"]["latest_inbound_id"], "inbound-actual-1")
        self.assertEqual(snapshot["latest_inbound"]["direction"], "inbound")

    def test_framework_identity_paths_read_own_data_without_executing_getters(self):
        profile = copy.deepcopy(PROFILE)
        profile["identity"]["shop_id"] = {"kind": "react_props", "selector": "#shop", "path": ["shopId"]}
        profile["identity"]["operator_id"] = {"kind": "react_fiber", "selector": "#operator", "ancestor": 0,
            "path": ["memoizedProps", "operatorId"]}
        profile["identity"]["customer_id"] = {"kind": "window_descriptor", "global_key": "fixtureIdentity", "path": ["customerId"]}
        script = build_snapshot_script("pinduoduo", profile)
        snapshot = normalize_snapshot(self.run_script(script)["result"], "pinduoduo")
        self.assertTrue(snapshot["replyable"], snapshot["diagnostics"])
        self.assertEqual(snapshot["identity_sources"]["operator_id"]["kind"], "react_fiber")
        blocked = normalize_snapshot(self.run_script(script, mutation="getter")["result"], "pinduoduo")
        self.assertFalse(blocked["replyable"])
        self.assertIn("IDENTITY_VALUE_MISSING:shop_id", blocked["diagnostics"])
        self.assertNotIn("DOM_READ_FAILED", blocked["diagnostics"])

    def test_missing_ids_nicknames_unknown_directions_or_ambiguous_nodes_block(self):
        for mutation in ("missingId", "nickname", "direction", "duplicateId", "duplicateControl", "wrongRoute", "notLatest"):
            with self.subTest(mutation=mutation):
                self.assertFalse(self.snapshot(mutation=mutation)["replyable"])

    def test_existing_human_input_or_attachment_is_never_overwritten(self):
        expected = self.snapshot()
        script = build_send_script("pinduoduo", expected, "AI draft", PROFILE)
        for mutation in ("human", "attachment"):
            result = self.run_script(script, mutation=mutation)
            self.assertEqual(result["clicks"], 0)
            self.assertFalse(result["result"]["submitted"])
        result = self.run_script(script, mutation="human")
        self.assertEqual(result["composer"], "Human draft")

    def test_send_atomically_rechecks_identity_latest_content_and_document(self):
        script = build_send_script("pinduoduo", self.snapshot(), "AI draft", PROFILE)
        for mutation in ("identity", "operator", "conversation", "latest", "edit", "reload", "disabled", "outbound"):
            with self.subTest(mutation=mutation):
                result = self.run_script(script, mutation=mutation)
                self.assertFalse(result["result"]["submitted"])
                self.assertEqual(result["clicks"], 0)

    def test_input_handler_cannot_switch_recipient_or_overwrite_a_new_human_draft(self):
        script = build_send_script("pinduoduo", self.snapshot(), "AI draft", PROFILE)
        for mutation in ("identity", "latest", "human", "duplicateControl"):
            with self.subTest(mutation=mutation):
                result = self.run_script(script, inputMutation=mutation)
                self.assertEqual(result["clicks"], 0)
                self.assertFalse(result["result"]["submitted"])
                self.assertEqual(result["composer"], "Human draft" if mutation == "human" else "")

    def test_click_is_unverified_even_if_button_reports_success(self):
        text = "Literal 'quotes' \\ newline\n</script>"
        script = build_send_script("pinduoduo", self.snapshot(), text, PROFILE)
        result = self.run_script(script)
        self.assertEqual(result["clicks"], 1)
        self.assertEqual(result["composer"], text)
        self.assertEqual(normalize_send_result(result["result"])["status"], "SENT_UNVERIFIED")
        uncertain = self.run_script(script, throwClick=True)
        self.assertEqual(normalize_send_result(uncertain["result"])["status"], "SENT_UNVERIFIED")
        self.assertTrue(uncertain["result"]["submitted"])

    def test_queued_or_input_delayed_dispatch_expires_without_click(self):
        with patch("core.reception_dom.time.time", return_value=1):
            expired = build_send_script("pinduoduo", self.snapshot(), "AI draft", PROFILE)
        result = self.run_script(expired)
        self.assertEqual(result["clicks"], 0)
        self.assertEqual(result["composer"], "")
        self.assertIn("SEND_DISPATCH_LEASE_EXPIRED", result["result"]["diagnostics"])
        current = build_send_script("pinduoduo", self.snapshot(), "AI draft", PROFILE)
        result = self.run_script(current, inputMutation="expireLease")
        self.assertEqual(result["clicks"], 0)
        self.assertEqual(result["composer"], "")

    def test_lease_is_valid_only_between_issue_and_exclusive_expiry(self):
        script = build_send_script("pinduoduo", self.snapshot(), "AI draft", PROFILE)
        for elapsed, clicks in ((-1, 0), (0, 1), (4999, 1), (5000, 0)):
            with self.subTest(elapsed=elapsed):
                out = self.run_script(script, fixtureNowMs=FIXTURE_NOW_MS + elapsed)
                self.assertEqual(out["clicks"], clicks)
                if not clicks:
                    self.assertIn("SEND_DISPATCH_LEASE_EXPIRED", out["result"]["diagnostics"])

    def test_same_queued_command_is_single_use_in_its_document(self):
        script = build_send_script("pinduoduo", self.snapshot(), "AI draft", PROFILE)
        replay = "(() => { const first=" + script + "; composer.value=''; return " + script + "; })()"
        result = self.run_script(replay)
        self.assertEqual(result["clicks"], 1)
        self.assertIn("SEND_DISPATCH_ALREADY_CONSUMED", result["result"]["diagnostics"])
        self.assertTrue(result["result"]["submitted"])

    def test_confirmation_requires_unique_real_new_outbound_id_and_same_context(self):
        expected = self.snapshot()
        result = self.run_script(build_send_script("pinduoduo", expected, "AI draft", PROFILE), echo=True)
        confirmation = confirm_outbound(result["result"]["after"], expected, "AI draft")
        self.assertFalse(confirmation["confirmed"], "optimistic DOM echo alone is not delivery")
        result["result"]["after"].update(observation_source="official_pdd_history", delivery_evidence={
            "source": "same_origin_fresh_history", "account_verified": True, "request_correlated": True,
            "submitted_attempt_matched": True, "outbound_id": "outbound-actual-2",
            "inbound_id": expected["baseline"]["latest_inbound_id"]})
        confirmation = confirm_outbound(result["result"]["after"], expected, "AI draft")
        self.assertTrue(confirmation["confirmed"], confirmation)
        self.assertEqual(confirmation["platform_message_id"], "outbound-actual-2")
        for mutation in ("identity", "latest", "reload"):
            with self.subTest(mutation=mutation):
                self.assertFalse(confirm_outbound(self.snapshot(mutation=mutation), expected, "AI draft")["confirmed"])
        self.assertFalse(confirm_outbound(expected, expected, "AI draft")["confirmed"])

    def test_nontext_or_already_answered_latest_is_not_replyable(self):
        self.assertFalse(self.snapshot(mutation="nontext")["replyable"])
        self.assertFalse(self.snapshot(mutation="outbound")["replyable"])

    def test_invalid_expected_or_text_never_touches_dom(self):
        for expected, text in (({}, "AI draft"), (self.snapshot(), ""), (self.snapshot(), "x" * 2001)):
            result = self.run_script(build_send_script("pinduoduo", expected, text, PROFILE))
            self.assertEqual(result["clicks"], 0)
            self.assertFalse(result["result"]["submitted"])


class ReceptionProfileTests(unittest.TestCase):
    def test_fixture_profile_is_explicitly_synthetic_and_valid(self):
        _, errors = validate_profile(PROFILE)
        self.assertEqual(errors, [])

    def test_missing_evidence_and_guards_are_rejected(self):
        for field in ("identity", "messages", "latest", "composer", "send", "evidence", "revision"):
            profile = copy.deepcopy(PROFILE)
            profile.pop(field)
            self.assertIsNone(validate_profile(profile)[0], field)

    def test_malformed_profile_returns_diagnostics(self):
        for value in (None, [], {"verified": True, "messages": {"inbound_values": [{}]}}):
            self.assertIsNone(validate_profile(value)[0])

    def test_schema_cannot_upgrade_click_result_to_confirmed(self):
        result = normalize_send_result({"submitted": True, "status": "CONFIRMED", "confirmed": True})
        self.assertEqual(result["status"], "SENT_UNVERIFIED")
        self.assertFalse(result["confirmed"])


@unittest.skipUnless(shutil.which("node"), "Node required for synthetic React transaction")
class NativeTwoPhaseSendTests(unittest.TestCase):
    run_script = ReceptionDomTests.run_script
    def setUp(self):
        self.profile=copy.deepcopy(DEFAULT_PROFILES["douyin"])
        self.profile.update(read_only=False,allow_send=True,send_protocol="two_phase_react",
                            evidence="Synthetic React/MST fixture only",revision="synthetic-two-phase-v1")

    def phases(self,text="AI prepared candidate"):
        expected=normalize_snapshot(self.run_script(build_snapshot_script("douyin",self.profile),
            nativeFixture=True,nativeSendFixture=True)["result"],"douyin")
        self.assertTrue(expected["replyable"],expected["diagnostics"])
        prepare=build_send_prepare_script("douyin",expected,text,self.profile)
        operation_id=re.search(r'"operation_id":\s*"([0-9a-f]{32})"',prepare).group(1)
        return (prepare,build_send_commit_script("douyin",operation_id,self.profile),
                build_send_abort_script("douyin",operation_id,self.profile))

    def native_run(self,script,**options):
        return self.run_script(script,nativeFixture=True,nativeSendFixture=True,**options)

    def test_actual_mst_account_change_stays_blocked_even_when_mona_matches_saved_shop(self):
        prepare,_,_=self.phases()
        for mutation in ("differentShop","missingShop","shopIdGetter","shopIdInitialOnly"):
            with self.subTest(mutation=mutation):
                result=self.native_run(prepare,nativeMutation=mutation)
                self.assertEqual(result["result"]["status"],"BLOCKED")
                self.assertFalse(result["result"]["submitted"])
                self.assertEqual(result["composer"],"")
                self.assertEqual(result["clicks"],0)

    def test_position_proof_is_bounded_without_relaxing_latest_guard(self):
        import math
        script=build_snapshot_script("douyin",self.profile)
        expected_fields={"scroller_count","scroll_height","client_height","scroll_top","gap_to_bottom",
            "rendered_tail_matches_model","rendered_message_count","model_count",
            "last_model_server_id_present","rendered_tail_kind"}
        for mutation in (None,"notLatestPosition","unrenderedModelTail","extremePosition","nonfinitePosition"):
            with self.subTest(mutation=mutation):
                raw=self.native_run(script,nativeMutation=mutation)["result"]
                current=normalize_snapshot(raw,"douyin")
                proof=current["position_proof"]
                self.assertEqual(set(proof),expected_fields)
                for key in ("scroll_height","client_height","scroll_top","gap_to_bottom"):
                    value=proof[key]
                    self.assertTrue(value is None or (type(value) in (int,float) and math.isfinite(value) and abs(value)<=1e9))
                for key in ("scroller_count","rendered_message_count","model_count"):
                    self.assertIs(type(proof[key]),int)
                    self.assertTrue(0<=proof[key]<=1000)
                self.assertEqual(current["replyable"],mutation is None)
                self.assertEqual(current["at_latest"],mutation is None)
                self.assertTrue(proof["last_model_server_id_present"])
                self.assertEqual(proof["rendered_tail_kind"],"text")
                self.assertNotIn("server-actual",json.dumps(proof))
                if mutation=="notLatestPosition":self.assertEqual(proof["gap_to_bottom"],400)
                if mutation=="unrenderedModelTail":self.assertFalse(proof["rendered_tail_matches_model"])

    def test_hidden_native_tail_is_observable_but_remains_ineligible_to_reply(self):
        raw=self.native_run(build_snapshot_script("douyin",self.profile),
                            nativeMutation="unrenderedModelTail")["result"]
        self.assertEqual(raw["diagnostics"],[])
        self.assertEqual(raw["eligibility_diagnostics"],["LATEST_POSITION_UNVERIFIED"])
        self.assertTrue(raw["account_identity_verified"])
        self.assertEqual(raw["position_proof"]["gap_to_bottom"],0)
        self.assertFalse(raw["position_proof"]["rendered_tail_matches_model"])
        self.assertEqual(raw["position_proof"]["rendered_message_count"],2)
        self.assertEqual(raw["position_proof"]["model_count"],3)
        self.assertFalse(raw["at_latest"])
        self.assertFalse(raw["replyable"])
        current=normalize_snapshot(raw,"douyin")
        self.assertEqual(current["diagnostics"],[])
        self.assertEqual(current["eligibility_diagnostics"],["LATEST_POSITION_UNVERIFIED"])
        self.assertFalse(current["replyable"])
        forced=copy.deepcopy(raw)
        forced["replyable"]=True
        self.assertFalse(normalize_snapshot(forced,"douyin")["replyable"])

    def test_dom_before_fiber_model_update_preserves_old_baseline_and_accepts_only_confirmed_new_id(self):
        read=build_snapshot_script("douyin",self.profile)
        sequence="(()=>{const stable="+read+";fixtureNative.change('pendingInboundDom');const pending="+read+";" \
            "fixtureNative.change('confirmInboundData');const confirmed="+read+";return {stable,pending,confirmed};})()"
        raw=self.native_run(sequence)["result"]
        stable,pending,confirmed=(normalize_snapshot(raw[phase],"douyin") for phase in ("stable","pending","confirmed"))
        self.assertTrue(stable["replyable"])
        self.assertEqual(pending["diagnostics"],[])
        self.assertIn("NATIVE_RENDER_PENDING",pending["eligibility_diagnostics"])
        self.assertTrue(pending["render_pending"])
        self.assertTrue(pending["position_proof"]["rendered_tail_matches_model"])
        self.assertFalse(pending["at_latest"])
        self.assertFalse(pending["replyable"])
        self.assertEqual(pending["identity"],stable["identity"])
        self.assertEqual(pending["messages"],stable["messages"])
        self.assertEqual(pending["baseline"],stable["baseline"])
        self.assertNotIn("server-dom-first-4",pending["baseline"]["model_message_ids"])
        self.assertEqual(confirmed["diagnostics"],[])
        self.assertFalse(confirmed["render_pending"])
        self.assertTrue(confirmed["replyable"])
        self.assertEqual(confirmed["latest_inbound"]["message_id"],"server-dom-first-4")
        self.assertEqual(set(confirmed["baseline"]["message_ids"])-set(stable["baseline"]["message_ids"]),
                         {"server-dom-first-4"})

    def test_protocol_is_separate_and_default_readonly_is_absolute(self):
        self.assertEqual(send_protocol("douyin"),"two_phase_react")
        self.assertEqual(send_protocol("pinduoduo"),"single")
        expected=normalize_snapshot(self.native_run(build_snapshot_script("douyin",self.profile))["result"],"douyin")
        denied=self.native_run(build_send_prepare_script("douyin",expected,"Do not compose"))
        self.assertFalse(denied["result"]["submitted"])
        self.assertEqual(denied["composer"],"")
        self.assertEqual(denied["clicks"],0)

    def test_prepare_waits_for_real_controlled_state_before_click(self):
        prepare,commit,_=self.phases()
        script="(()=>{const prepare="+prepare+";const wait="+commit+";fixtureNative.sync();const committed="+commit+";return {prepare,wait,committed};})()"
        result=self.native_run(script)
        self.assertEqual(result["result"]["prepare"]["status"],"PREPARED")
        self.assertEqual(result["result"]["wait"]["status"],"WAITING_FOR_REACT")
        self.assertFalse(result["result"]["wait"]["submitted"])
        self.assertEqual(result["result"]["committed"]["status"],"SENT_UNVERIFIED")
        self.assertEqual(result["clicks"],1)
        self.assertEqual(result["nativeSent"],["AI prepared candidate"])

    def test_synthetic_change_driven_control_waits_until_reference_change_event_and_react_sync(self):
        # Recovered OneDesk emits input + change. This is an intentionally
        # change-driven synthetic control, not evidence the live page needs it.
        prepare,commit,_=self.phases()
        script="(()=>{const p="+prepare+";fixtureNative.sync();const before="+commit+";" \
            "composer.dispatchEvent(new Event('change',{bubbles:true}));fixtureNative.sync();" \
            "const after="+commit+";return {before,after};})()"
        result=self.native_run(script,nativeUpdateEvent="change")
        self.assertEqual(result["result"]["before"]["status"],"WAITING_FOR_REACT")
        self.assertFalse(result["result"]["before"]["submitted"])
        self.assertEqual(result["result"]["after"]["status"],"SENT_UNVERIFIED")
        self.assertEqual(result["clicks"],1)
        self.assertEqual(result["nativeSent"],["AI prepared candidate"])

    def test_current_host_props_win_over_stale_fiber_state_in_both_directions(self):
        prepare,commit,_=self.phases()
        stale=self.native_run("(()=>{const p="+prepare+";fixtureNative.sync();return "+commit+";})()",
                              nativeStaleFiber=True)
        self.assertEqual(stale["result"]["status"],"SENT_UNVERIFIED")
        self.assertEqual(stale["nativeSent"],["AI prepared candidate"])
        self.assertEqual(stale["clicks"],1)
        waiting=self.native_run("(()=>{const p="+prepare+";fixtureNative.change('staleFiberCandidate');return "+commit+";})()")
        self.assertEqual(waiting["result"]["status"],"WAITING_FOR_REACT")
        self.assertEqual(waiting["nativeSent"],[])
        self.assertEqual(waiting["clicks"],0)

    def test_missing_ambiguous_or_accessor_host_props_never_fall_back_to_fiber(self):
        prepare,commit,_=self.phases()
        for mode in ("missing","ambiguous","accessor"):
            with self.subTest(mode=mode):
                result=self.native_run(prepare,nativeHostProps=mode)
                self.assertEqual(result["result"]["status"],"BLOCKED")
                self.assertFalse(result["result"]["submitted"])
                self.assertEqual(result["composer"],"")
                self.assertEqual(result["clicks"],0)
        commit_missing=self.native_run("(()=>{const p="+prepare+";fixtureNative.sync();fixtureNative.change('removeHostProps');return "+commit+";})()")
        self.assertEqual(commit_missing["result"]["status"],"BLOCKED")
        self.assertEqual(commit_missing["clicks"],0)

    def test_virtual_history_layout_change_during_input_preserves_source_baseline(self):
        prepare,commit,_=self.phases()
        result=self.native_run("(()=>{const p="+prepare+";fixtureNative.sync();return "+commit+";})()",
                               nativeInputMutation="historyLayout")
        self.assertEqual(result["result"]["status"],"SENT_UNVERIFIED")
        self.assertEqual(result["clicks"],1)
        self.assertEqual(result["nativeSent"],["AI prepared candidate"])

    def test_model_baseline_has_server_ids_only_and_empty_pending_placeholders(self):
        script="(()=>{fixtureNative.change('pendingModel');return "+build_snapshot_script("douyin",self.profile)+";})()"
        current=normalize_snapshot(self.native_run(script)["result"],"douyin")
        self.assertEqual(current["baseline"]["model_message_ids"],
            ["server-actual-1","","server-actual-2","server-actual-3"])
        self.assertEqual(current["baseline"]["model_count"],4)
        self.assertEqual(current["baseline"]["tail_server_id"],"server-actual-3")
        self.assertNotIn("local-client-only",json.dumps(current["baseline"]))

    def test_old_hidden_model_echo_never_confirms_but_new_server_id_can(self):
        expected=normalize_snapshot(self.native_run(build_snapshot_script("douyin",self.profile))["result"],"douyin")
        # Native data may contain older bubbles outside the rendered viewport.
        expected["baseline"]["model_message_ids"].insert(1,"server-hidden-old")
        expected["baseline"]["model_count"]+=1
        self.assertTrue(normalize_snapshot(expected,"douyin")["replyable"])
        def echo(message_id):
            current=copy.deepcopy(expected)
            message=copy.deepcopy(current["messages"][1])
            message.update(message_id=message_id,text="AI prepared candidate")
            current["messages"].append(message)
            current["latest_message"]=message
            current["baseline"]["message_ids"].append(message_id)
            current["baseline"]["latest_message_id"]=message_id
            if message_id!="server-hidden-old":
                current["baseline"]["model_message_ids"].append(message_id)
                current["baseline"]["model_count"]+=1
                current["baseline"]["tail_server_id"]=message_id
            return current
        old=confirm_outbound(echo("server-hidden-old"),expected,"AI prepared candidate")
        self.assertFalse(old["confirmed"])
        self.assertIn("OUTBOUND_ECHO_UNVERIFIED",old["diagnostics"])
        new=confirm_outbound(echo("server-new-real"),expected,"AI prepared candidate")
        self.assertTrue(new["confirmed"],new)

    def test_abort_clears_only_same_target_own_exact_draft(self):
        prepare,_,abort=self.phases()
        for mutation,cleared,expected in ((None,True,""),("human",False,"Human draft"),("identity",False,"AI prepared candidate")):
            with self.subTest(mutation=mutation):
                change="fixtureNative.change("+json.dumps(mutation)+");" if mutation else ""
                result=self.native_run("(()=>{const p="+prepare+";"+change+"return "+abort+";})()")
                self.assertEqual(result["result"]["status"],"ABORTED")
                self.assertEqual(result["result"]["cleared"],cleared)
                self.assertEqual(result["composer"],expected)
                self.assertEqual(result["clicks"],0)

    def test_commit_rechecks_new_inbound_identity_human_attachment_and_auth(self):
        prepare,commit,abort=self.phases()
        for mutation in ("inbound","identity","human","attachment","disabled","expiredLogin"):
            with self.subTest(mutation=mutation):
                script="(()=>{const p="+prepare+";fixtureNative.sync();fixtureNative.change("+json.dumps(mutation)+");const commit="+commit+";const abort="+abort+";return {commit,abort};})()"
                result=self.native_run(script)
                self.assertEqual(result["result"]["commit"]["status"],"BLOCKED")
                self.assertEqual(result["clicks"],0)
                if mutation=="human":self.assertEqual(result["composer"],"Human draft")

    def test_delayed_commit_expires_and_a_dispatched_nonce_never_clicks_twice(self):
        prepare,commit,_=self.phases()
        script="(()=>{const p="+prepare+";fixtureNative.sync();const now=Date.now;Date.now=()=>now()+6000;return "+commit+";})()"
        expired=self.native_run(script)
        self.assertEqual(expired["clicks"],0)
        self.assertEqual(expired["composer"],"")
        self.assertIn("SEND_COMMIT_LEASE_EXPIRED",expired["result"]["diagnostics"])
        replay=self.native_run("(()=>{const p="+prepare+";fixtureNative.sync();const first="+commit+";return "+commit+";})()")
        self.assertEqual(replay["clicks"],1)
        self.assertEqual(replay["result"]["status"],"SENT_UNVERIFIED")
        self.assertTrue(replay["result"]["submitted"])


@unittest.skipUnless(shutil.which("node"), "Node required for synthetic scroll geometry")
class NativeScrollGeometryTests(unittest.TestCase):
    run_script = ReceptionDomTests.run_script

    def setUp(self):
        self.profile = copy.deepcopy(DEFAULT_PROFILES["douyin"])
        self.profile.update(read_only=False, allow_send=True, send_protocol="two_phase_react",
            evidence="Synthetic current-root and geometry fixture only", revision="synthetic-self-scroll-v33")

    def read(self, geometry=None, mutation=None, prefix="", readonly=False):
        profile = copy.deepcopy(self.profile)
        if readonly:
            profile["read_only"] = True
        # Exercise the real public builder and formal reader, with no temp
        # candidate file or source replacement involved in this regression.
        script = "(()=>{" + prefix + ";const snapshot=" + build_snapshot_script("douyin", profile) + ";" \
            "return {snapshot,getter_calls:global.nativeGetterCalls};})()"
        raw = self.run_script(script, nativeFixture=True, nativeSendFixture=True,
            nativeGeometry=geometry, nativeMutation=mutation)
        self.assertEqual(raw["clicks"], 0)
        self.assertEqual(raw["composer"], "")
        self.assertEqual(raw["result"]["getter_calls"], 0)
        return raw["result"]["snapshot"]

    def test_legacy_descendant_and_proven_self_and_short_viewport_are_eligible(self):
        baseline = self.read()
        for geometry in (None, "self", "short"):
            with self.subTest(geometry=geometry):
                current = self.read(geometry)
                self.assertTrue(current["at_latest"])
                self.assertTrue(normalize_snapshot(current, "douyin")["replyable"])
                self.assertEqual(current["identity"], baseline["identity"])
                self.assertEqual(current["baseline"], baseline["baseline"])
                self.assertEqual(current["position_proof"]["scroller_count"], 1)

    def test_union_ambiguity_and_non_scroll_list_do_not_guess_a_viewport(self):
        for geometry, count in (("ambiguous", 2), ("noOverflow", 0)):
            with self.subTest(geometry=geometry):
                current = self.read(geometry)
                self.assertEqual(current["position_proof"]["scroller_count"], count)
                self.assertFalse(current["at_latest"])
                self.assertFalse(current["replyable"])

    def test_finite_positive_geometry_and_no_composer_are_required(self):
        for geometry in ("nan", "infinity", "zeroClient", "negativeTop", "beyondBottom", "composer"):
            with self.subTest(geometry=geometry):
                current = self.read(geometry)
                self.assertTrue(current["position_proof"]["rendered_tail_matches_model"])
                self.assertFalse(current["at_latest"])
                self.assertFalse(current["replyable"])

    def test_existing_three_pixel_threshold_is_unchanged(self):
        self.assertTrue(self.read("threshold3")["at_latest"])
        for geometry in ("notBottom", "thresholdOver3"):
            self.assertFalse(self.read(geometry)["at_latest"])

    def test_official_model_tail_and_pending_dom_guards_are_unchanged(self):
        hidden = self.read("self", "unrenderedModelTail")
        self.assertFalse(hidden["position_proof"]["rendered_tail_matches_model"])
        self.assertFalse(hidden["at_latest"])
        pending = self.read("self", prefix="fixtureNative.change('pendingInboundDom')")
        self.assertTrue(pending["render_pending"])
        self.assertFalse(pending["at_latest"])
        self.assertFalse(pending["replyable"])

    def test_account_customer_and_default_readonly_still_block_sending(self):
        for mutation in ("missingShop", "differentCustomer", "loginExpired"):
            self.assertFalse(self.read("self", mutation)["replyable"])
        current = self.read("self", readonly=True)
        self.assertTrue(current["at_latest"])
        self.assertFalse(current["replyable"])
        self.assertIn("READ_ONLY_NATIVE_ADAPTER", current["diagnostics"])

    def test_ancestor_or_global_scroller_is_not_promoted_without_evidence(self):
        current = self.read("ancestorOnly")
        self.assertTrue(current["position_proof"]["rendered_tail_matches_model"])
        self.assertEqual(current["position_proof"]["scroller_count"], 0)
        self.assertFalse(current["at_latest"])
        self.assertFalse(current["replyable"])


class XiaohongshuCdpProfileTests(unittest.TestCase):
    """小红书 CDP 托管通道的 profile 只允许只读声明。"""

    def test_default_profile_is_read_only_and_approved(self):
        profile = copy.deepcopy(DEFAULT_PROFILES["xiaohongshu"])
        verified, errors = validate_profile(profile)
        self.assertEqual(errors, [])
        self.assertIsNotNone(verified)
        self.assertIs(verified["read_only"], True)
        self.assertIs(verified["allow_send"], False)

    def test_claiming_send_is_rejected_until_a_snapshot_script_exists(self):
        profile = copy.deepcopy(DEFAULT_PROFILES["xiaohongshu"])
        profile.update(read_only=False, allow_send=True)
        verified, errors = validate_profile(profile)
        self.assertIsNone(verified)
        self.assertIn("XHS_CDP_SEND_NOT_VERIFIED", errors)


if __name__ == "__main__":
    unittest.main()
