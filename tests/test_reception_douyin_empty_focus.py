"""Pure Node fixtures for empty-workspace selection; no Qt/account/HTTP imports."""
import ast
import json
from pathlib import Path
import shutil
import subprocess
import unittest


ROOT = Path(__file__).resolve().parents[1]
SOURCE = (ROOT / "core/reception_douyin_focus.js").read_text(encoding="utf-8")


def _literal(name, filename):
    tree = ast.parse((ROOT / filename).read_text(encoding="utf-8"))
    for statement in tree.body:
        if isinstance(statement, ast.Assign) and any(
            isinstance(target, ast.Name) and target.id == name for target in statement.targets
        ):
            return ast.literal_eval(statement.value)
    raise AssertionError("fixture literal missing")


SELECTED_HARNESS = _literal("HARNESS", "tests/test_reception_douyin_focus.py")
HARNESS = r"""
const fs=require('fs'),p=JSON.parse(fs.readFileSync(0,'utf8'));
let getters=0,actions=0,reads=0,sends=0,network=0,now=100000;
Date.now=()=>now;
const forbidden=()=>{getters++;throw Error('SECRET_GETTER');};
const scalar=value=>({value_:{storedValue:value}});
function mst(fields){const model={},values_=new Map();for(const key of Object.keys(fields)){
 values_.set(key,scalar(fields[key]));Object.defineProperty(model,key,{get:forbidden,configurable:true});}
 Object.defineProperty(model,Symbol('mobx administration'),{value:{values_},configurable:true});return model;}
const admin=model=>Object.getOwnPropertyDescriptor(model,Object.getOwnPropertySymbols(model)[0]).value.values_;
const leaf=(model,key)=>Map.prototype.get.call(admin(model),key).value_;
const target=mst({id:'conversation-B',buyerId:'buyer-B',serviceEntityId:'shop-fixture'});
const entries=new Map([['conversation-B',scalar(target)]]);
const info=mst({isInitPulling:false,isPullingConversations:false,conversationMap:{data_:entries}});
Object.defineProperty(info,'currentConversation',{get:forbidden});
const buyer=mst({currentTalkingBuyerId:undefined,currentTalkingServiceEntityId:undefined});
const called=[];
Object.defineProperty(buyer,'setCurrentTalkingBuyer',{configurable:true,writable:true,value:function(b,s,o){
 actions++;called.push({buyer:b,service:s,args:arguments.length,undefinedOptions:o===undefined,bound:this===buyer});
 if(p.case==='reentrant')fn(cfg,reader);
 if(p.case==='actionThrow')throw Error('SECRET_ACTION');
 if(p.case==='actionReject')return Promise.reject(Error('SECRET_ACTION'));
}});
const self=mst({id:'operator-fixture',loginExpired:false,networkError:false}),shop=mst({id:'shop-fixture'});
const root=mst({conversationsInfo:info,buyerMap:buyer,selfInfo:self,shopInfo:shop});
globalThis.window={__monaGlobalStore:{data:{initContextData:{Store:{instance:root}}}}};
globalThis.location={protocol:'https:',hostname:'im.jinritemai.com',port:'',pathname:'/pc_seller_v2/main/workspace'};
globalThis.performance={timeOrigin:123456789};
globalThis.fetch=()=>{network++;throw Error('network forbidden');};
const node=(tag='DIV',extra={})=>({tagName:tag,type:'',disabled:false,readOnly:false,isContentEditable:false,
 isConnected:true,style:{display:'block',visibility:'visible'},getClientRects(){return this.rects===false?[]:[{}];},...extra});
let sentinel=node(),placeholders=[sentinel],active=node('BODY'),contained=true;
const nodes=new Map(),controls=[],chatControls=[];
const list=xs=>({length:xs.length,item:i=>xs[i]});
const makeWorkspace=()=>node('DIV',{querySelectorAll(selector){
 if(selector!=='input,textarea,[contenteditable]')throw Error('unexpected workspace selector');
 return list(chatControls);
},contains:element=>contained&&placeholders.includes(element)});
let workspace=makeWorkspace();
globalThis.XPathResult={ORDERED_NODE_SNAPSHOT_TYPE:7};
globalThis.getComputedStyle=element=>element.style;
globalThis.document={get activeElement(){return active;},querySelectorAll(selector){
 if(selector==='input,textarea,[contenteditable]')return list(controls);
 if(selector==='textarea,[contenteditable]')return list([...controls,...chatControls].filter(
  element=>element.tagName==='TEXTAREA'||element.isContentEditable===true));
 if(selector==='#workspace-chat')return list(nodes.get(selector)||[workspace]);
 return list(nodes.get(selector)||[]);
},evaluate(xpath){
 if(xpath!=="//*[text()[normalize-space(.)='请选择会话，与消费者聊天']]")throw Error('unexpected XPath');
 return {snapshotLength:placeholders.length,snapshotItem:i=>placeholders[i]};
}};
const cfg={enabled:p.enabled!==false,platform:'douyin',shop_id:'shop-fixture',operator_id:'operator-fixture',
 buyer_id:'buyer-B',conversation_id:'conversation-B',document_epoch:'123456789',
 nonce:'a'.repeat(32),issued_ms:100000,expires_ms:105000};
const observed=[];
function mutate(name){switch(name){
 case 'missingBuyer':admin(buyer).delete('currentTalkingBuyerId');break;
 case 'missingService':admin(buyer).delete('currentTalkingServiceEntityId');break;
 case 'buyerAccessor':Object.defineProperty(leaf(buyer,'currentTalkingBuyerId'),'storedValue',{get:forbidden});break;
 case 'serviceAccessor':Object.defineProperty(leaf(buyer,'currentTalkingServiceEntityId'),'storedValue',{get:forbidden});break;
 case 'buyerNull':leaf(buyer,'currentTalkingBuyerId').storedValue=null;break;
 case 'serviceNull':leaf(buyer,'currentTalkingServiceEntityId').storedValue=null;break;
 case 'buyerEmpty':leaf(buyer,'currentTalkingBuyerId').storedValue='';break;
 case 'serviceEmpty':leaf(buyer,'currentTalkingServiceEntityId').storedValue='';break;
 case 'buyerBlank':leaf(buyer,'currentTalkingBuyerId').storedValue=' ';break;
 case 'buyerSelected':leaf(buyer,'currentTalkingBuyerId').storedValue='buyer-A';break;
 case 'serviceSelected':leaf(buyer,'currentTalkingServiceEntityId').storedValue='shop-fixture';break;
 case 'missingStored':delete leaf(buyer,'currentTalkingBuyerId').storedValue;break;
 case 'missingScalar':admin(buyer).set('currentTalkingBuyerId',{});break;
 case 'axisEntry':admin(buyer).set('currentTalkingBuyerId',scalar(undefined));break;
 case 'descriptorFlags':Object.defineProperty(leaf(buyer,'currentTalkingBuyerId'),'storedValue',{writable:false});break;
 case 'rootFlags':Object.defineProperty(window.__monaGlobalStore.data.initContextData.Store,'instance',{writable:false});break;
 case 'extraSymbol':Object.defineProperty(buyer,Symbol('other'),{value:{}});break;
 case 'wrongShop':leaf(shop,'id').storedValue='other-shop';break;
 case 'wrongOperator':leaf(self,'id').storedValue='other-operator';break;
 case 'shopAccessor':Object.defineProperty(leaf(shop,'id'),'storedValue',{get:forbidden});break;
 case 'loginExpired':leaf(self,'loginExpired').storedValue=true;break;
 case 'networkError':leaf(self,'networkError').storedValue=true;break;
 case 'pulling':leaf(info,'isPullingConversations').storedValue=true;break;
 case 'initialPulling':leaf(info,'isInitPulling').storedValue=true;break;
 case 'missingPulling':admin(info).delete('isPullingConversations');break;
 case 'noSentinel':placeholders=[];break;
 case 'twoSentinels':placeholders=[sentinel,node()];break;
 case 'hiddenSentinel':sentinel.style.visibility='hidden';break;
 case 'detachedSentinel':sentinel.isConnected=false;break;
 case 'zeroRectSentinel':sentinel.rects=false;break;
 case 'replaceSentinel':placeholders=[node()];break;
 case 'messageList':nodes.set('.messageList',[node()]);break;
 case 'inputBox':nodes.set('#im-input-box',[node()]);break;
 case 'composer':nodes.set("#im-input-box textarea[class*='inputArea_']",[node('TEXTAREA')]);break;
 case 'fileInput':nodes.set('input[type="file"]',[node('INPUT',{type:'file'})]);break;
 case 'attachment':nodes.set('#im-input-box img,#im-input-box video,#im-input-box audio,#im-input-box canvas',[node('IMG')]);break;
 case 'modal':nodes.set('[role="dialog"],.ant-modal',[node()]);break;
 case 'hiddenModal':nodes.set('[role="dialog"],.ant-modal',[node('DIV',{rects:false})]);break;
 case 'manualTextarea':controls.push(node('TEXTAREA',{value:'SECRET_DRAFT'}));break;
 case 'hiddenManualInput':chatControls.push(node('INPUT',{type:'text',rects:false,value:'SECRET_DRAFT'}));break;
 case 'contentEditable':controls.push(node('DIV',{isContentEditable:true}));break;
 case 'backgroundSearch':controls.push(node('INPUT',{type:'text',value:'SECRET_SEARCH'}),node('INPUT',{type:'checkbox'}));break;
 case 'workspaceSearch':chatControls.push(node('INPUT',{type:'text',value:'SECRET_SEARCH'}));break;
 case 'workspaceMissing':nodes.set('#workspace-chat',[]);break;
 case 'workspaceDuplicate':nodes.set('#workspace-chat',[workspace,makeWorkspace()]);break;
 case 'workspaceNoContain':contained=false;break;
 case 'workspaceReplaced':workspace=makeWorkspace();break;
 case 'activeInput':active=node('INPUT',{type:'text'});break;
 case 'activeEditable':active=node('DIV',{isContentEditable:true});break;
 case 'activeChanged':active=node('BODY');break;
 case 'epochMismatch':cfg.document_epoch='different-epoch';break;
 case 'epochChanged':performance.timeOrigin+=1;break;
 case 'epochInvalid':performance.timeOrigin=NaN;break;
 case 'routeChanged':location.pathname='/login/common';break;
 case 'leaseExpired':now+=6000;break;
 case 'rootChanged':window.__monaGlobalStore.data.initContextData.Store.instance=mst({});break;
 case 'wrongTarget':leaf(target,'buyerId').storedValue='other-buyer';break;
 case 'missingTarget':entries.delete('conversation-B');break;
 case 'lazyChildChanged':entries.get('conversation-B').value_._childNodes.buyerId={storedValue:'buyer-B'};break;
 case 'lazyDescriptorChanged':Object.defineProperty(entries.get('conversation-B').value_._childNodes.buyerId,'storedValue',{writable:false});break;
 case 'lazyChildMissing':delete entries.get('conversation-B').value_._childNodes.buyerId;break;
 case 'lazyChildAccessor':Object.defineProperty(entries.get('conversation-B').value_._childNodes,'buyerId',{get:forbidden});break;
}}
function reader(){reads++;
 if(reads===p.mutate_read)mutate(p.case);
 const value={schema_version:1,platform:'douyin',adapter_verified:true,account_identity_verified:true,
 account_diagnostics:[],account_state:{login_expired:false,network_error:false},
 diagnostics:['NATIVE_MESSAGE_LIST_UNAVAILABLE'],identity:{shop_id:'shop-fixture',operator_id:'operator-fixture',
 customer_id:'',conversation_id:''},baseline:{},render_pending:false,composer_empty:false};
 if(p.case==='snapshotAccount')value.account_identity_verified=false;
 if(p.case==='snapshotDiagnostic')value.diagnostics.push('MANUAL_INPUT_PRESENT');
 if(p.case==='snapshotSelected')value.identity.customer_id='buyer-A';
 if(p.case==='snapshotPending')value.render_pending=true;
 observed.push(value);return value;
}
if(p.lazy_target){const entry=entries.get('conversation-B'),node=entry.value_;
 node.storedValue=undefined;node._childNodes=Object.create(p.null_proto?null:Object.prototype);
 for(const key of ['id','buyerId','serviceEntityId'])node._childNodes[key]=leaf(target,key);
 Object.defineProperty(node,'_initialSnapshot',{get:forbidden});
 Object.defineProperty(node,'_snapshotComputed',{get:forbidden});node.getValue=forbidden;
}
if(!p.mutate_read)mutate(p.case);
const fn=eval(p.source),first=fn(cfg,reader);
let replay=null;if(p.replay){cfg.enabled=false;location.pathname='/login/common';now+=6000;replay=fn(cfg,reader);}
process.stdout.write(JSON.stringify({first,replay,actions,reads,called,getters,sends,network,
 unchangedSnapshots:observed.every(x=>x.composer_empty===false&&!Object.hasOwn(x,'attachments_present')&&Object.keys(x.baseline).length===0)}));
"""


@unittest.skipUnless(shutil.which("node"), "Node needed for pure empty-workspace fixtures")
class DouyinEmptyFocusTests(unittest.TestCase):
    def run_case(self, case="ready", *, harness=HARNESS, **options):
        process = subprocess.run([shutil.which("node"), "-e", harness],
            input=json.dumps({"source": SOURCE, "case": case, **options}),
            capture_output=True, encoding="utf-8", timeout=10, check=True)
        data = json.loads(process.stdout)
        self.assertEqual((data["getters"], data["sends"], data["network"]), (0, 0, 0))
        self.assertNotIn("SECRET_", process.stdout)
        self.assertFalse(data["first"]["can_send"])
        self.assertEqual(set(data["first"]), {"schema_version", "status", "invoked", "can_send", "reason"})
        return data

    def test_exact_empty_proof_allows_only_one_original_three_argument_selection(self):
        result = self.run_case(replay=True)
        self.assertEqual((result["first"]["status"], result["actions"], result["reads"]), ("FOCUS_INVOKED", 1, 2))
        self.assertEqual(result["called"], [{"buyer": "buyer-B", "service": "shop-fixture", "args": 3,
            "undefinedOptions": True, "bound": True}])
        self.assertTrue(result["replay"]["invoked"])
        self.assertEqual(result["replay"]["reason"], "FOCUS_ALREADY_INVOKED")
        self.assertTrue(result["unchangedSnapshots"])

    def test_only_present_data_undefined_axes_admit_the_empty_branch(self):
        for case in ("missingBuyer", "missingService", "buyerAccessor", "serviceAccessor", "buyerNull", "serviceNull",
            "buyerEmpty", "serviceEmpty", "buyerBlank", "buyerSelected", "serviceSelected", "missingStored", "missingScalar"):
            with self.subTest(case=case):
                result = self.run_case(case)
                self.assertFalse(result["first"]["invoked"])
                self.assertEqual(result["actions"], 0)

    def test_canonical_account_initialization_epoch_and_target_required(self):
        for case in ("wrongShop", "wrongOperator", "shopAccessor", "loginExpired", "networkError", "pulling",
            "initialPulling", "missingPulling", "epochMismatch", "epochInvalid", "routeChanged", "leaseExpired",
            "wrongTarget", "missingTarget", "snapshotAccount", "snapshotDiagnostic", "snapshotSelected", "snapshotPending"):
            with self.subTest(case=case):
                self.assertFalse(self.run_case(case)["first"]["invoked"])

    def test_sentinel_is_unique_visible_and_all_editor_file_modal_surfaces_absent(self):
        for case in ("noSentinel", "twoSentinels", "hiddenSentinel", "detachedSentinel", "zeroRectSentinel", "messageList",
            "inputBox", "composer", "fileInput", "attachment", "modal", "manualTextarea", "hiddenManualInput",
            "contentEditable", "activeInput", "activeEditable", "workspaceMissing", "workspaceDuplicate", "workspaceNoContain"):
            with self.subTest(case=case):
                self.assertFalse(self.run_case(case)["first"]["invoked"])

    def test_inactive_platform_search_outside_workspace_is_not_a_chat_draft(self):
        self.assertTrue(self.run_case("backgroundSearch")["first"]["invoked"])
        self.assertFalse(self.run_case("workspaceSearch")["first"]["invoked"])
        self.assertTrue(self.run_case("hiddenModal")["first"]["invoked"])

    def test_empty_evidence_must_remain_identical_around_both_snapshot_reads(self):
        for read in (1, 2):
            for case in ("axisEntry", "descriptorFlags", "rootFlags", "extraSymbol", "wrongShop", "wrongOperator",
                "buyerSelected", "pulling", "rootChanged", "replaceSentinel", "hiddenSentinel", "messageList", "inputBox",
                "manualTextarea", "activeInput", "activeChanged", "fileInput", "attachment", "modal", "workspaceReplaced", "epochChanged", "leaseExpired"):
                with self.subTest(read=read, case=case):
                    result = self.run_case(case, mutate_read=read)
                    self.assertEqual(result["actions"], 0)
                    self.assertFalse(result["first"]["invoked"])

    def test_throw_reject_and_reentry_still_consume_once_and_never_send(self):
        for case in ("actionThrow", "actionReject", "reentrant"):
            with self.subTest(case=case):
                result = self.run_case(case, replay=True)
                self.assertEqual(result["actions"], 1)
                self.assertTrue(result["first"]["invoked"])
                self.assertTrue(result["replay"]["invoked"])

    def test_original_selected_page_branch_retains_its_existing_contract(self):
        ready = self.run_case(harness=SELECTED_HARNESS, replay=True)
        self.assertEqual((ready["actions"], ready["reads"]), (1, 2))
        self.assertTrue(ready["first"]["invoked"])
        for case in ("draft", "attachment", "account", "doc", "pending", "badRoute", "badNonce", "wrongBuyer", "wrongConversation",
            "wrongShop", "emptyService", "missingTarget", "initialOnly", "pulling", "rootGetter", "fieldGetter", "actionGetter",
            "inheritedAction", "changeDraft", "changeCustomer", "replaceAtRead", "expireAtRead"):
            with self.subTest(case=case):
                self.assertFalse(self.run_case(case, harness=SELECTED_HARNESS)["first"]["invoked"])

    def test_current_lazy_objectnode_target_does_not_materialize(self):
        for null_proto in (False, True):
            with self.subTest(null_proto=null_proto):
                result = self.run_case(lazy_target=True, null_proto=null_proto)
                self.assertEqual((result["actions"], result["reads"]), (1, 2))
                self.assertEqual(result["first"]["status"], "FOCUS_INVOKED")
                self.assertTrue(result["unchangedSnapshots"])

    def test_lazy_target_current_children_references_and_descriptors_are_required(self):
        for case, read in (("lazyChildChanged", 2), ("lazyDescriptorChanged", 2),
            ("lazyChildMissing", None), ("lazyChildAccessor", None)):
            with self.subTest(case=case):
                result = self.run_case(case, lazy_target=True, mutate_read=read)
                self.assertFalse(result["first"]["invoked"])
                self.assertEqual(result["actions"], 0)


if __name__ == "__main__":
    unittest.main()
