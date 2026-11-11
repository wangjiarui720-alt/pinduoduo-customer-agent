"""Independent pure Node review fixtures. No Qt, platform, DB or network."""
import json
from pathlib import Path
import shutil
import subprocess
import unittest


SOURCE = (Path(__file__).resolve().parents[1] / "core/reception_douyin_pending.js").read_text(encoding="utf-8")
HARNESS = r"""
const fs=require('fs'),p=JSON.parse(fs.readFileSync(0,'utf8'));
let getters=0,network=0,actions=0,reads=0;
const forbidden=()=>{getters++;throw Error('SYNTHETIC_FORBIDDEN_GETTER');};
const scalar=value=>({value_:{storedValue:value}});
function mst(fields){const m={},values_=new Map();for(const [key,value] of Object.entries(fields)){
 values_.set(key,scalar(value));Object.defineProperty(m,key,{get:forbidden});}
 Object.defineProperty(m,Symbol('mobx administration'),{value:{values_}});return m;}
const admin=m=>Object.getOwnPropertyDescriptor(m,Object.getOwnPropertySymbols(m)[0]).value.values_;
const ext={sender_role:'1',shop_id:'fixture-shop',security_conversation_id:'fixture-conv',security_biz_conversation_id:'fixture-conv'};
const message=mst({serverId:'fixture-server',id:'fixture-client',conversationId:'fixture-conv',sender:'fixture-buyer',
 type:1000,isFakeMessage:false,content:'synthetic question',ext});
const conversation=mst({id:'fixture-conv',buyerId:'fixture-buyer',closed:false,chattingWithOther:false,isPullingHistoryMessage:false});
const computed={value_:message,dependenciesState_:0,isComputing_:false};
admin(conversation).set('lastMessage',computed);
const messages=new Map([['fixture-map-key',scalar(message)]]);
const group=mst({id:'fixture-conv',map:{data_:messages}});
const conversations=new Map([['fixture-conv',scalar(conversation)]]),groups=new Map([['fixture-conv',scalar(group)]]);
for(let index=1;index<(p.groups||1);index++){
 const conv='fixture-conv-'+index,buyer='fixture-buyer-'+index;
 const e={sender_role:'1',shop_id:'fixture-shop',security_conversation_id:conv,security_biz_conversation_id:conv};
 const m=mst({serverId:'fixture-server-'+index,id:'fixture-client-'+index,conversationId:conv,sender:buyer,
  type:1000,isFakeMessage:false,content:'synthetic question',ext:e});
 const c=mst({id:conv,buyerId:buyer,closed:false,chattingWithOther:false,isPullingHistoryMessage:false});
 admin(c).set('lastMessage',{value_:m,dependenciesState_:0,isComputing_:false});
 conversations.set(conv,scalar(c));groups.set(conv,scalar(mst({id:conv,map:{data_:new Map([['fixture-key-'+index,scalar(m)]])}})));
}
if(p.closed_head){let count=0;for(const entry of conversations.values()){
 if(count++>=p.closed_head)break;admin(entry.value_.storedValue).get('closed').value_.storedValue=true;}}
const info=mst({isInitPulling:false,isPullingConversations:false,
 conversationMap:{data_:conversations},messagesByConversationId:{data_:groups}});
const root=mst({conversationsInfo:info});
globalThis.window={__monaGlobalStore:{data:{initContextData:{Store:{instance:root}}}}};
globalThis.location={protocol:'https:',hostname:'im.jinritemai.com',port:'',pathname:'/pc_seller_v2/main/workspace'};
globalThis.performance={timeOrigin:12345};
globalThis.fetch=()=>{network++;throw Error('network forbidden');};
if(['missingSecurity','missingSecurityChangedToAccessor','bothMissing'].includes(p.case))delete ext.security_conversation_id;
if(['missingBiz','missingBizChangedToAccessor','bothMissing'].includes(p.case))delete ext.security_biz_conversation_id;
if(p.case==='accessorSecurity')Object.defineProperty(ext,'security_conversation_id',{get:forbidden});
if(p.case==='accessorBiz')Object.defineProperty(ext,'security_biz_conversation_id',{get:forbidden});
if(p.case==='undefinedSecurity')ext.security_conversation_id=undefined;
if(p.case==='undefinedBiz')ext.security_biz_conversation_id=undefined;
if(p.case==='conflictingSecurity')ext.security_conversation_id='fixture-other-conv';
if(p.case==='conflictingBiz')ext.security_biz_conversation_id='fixture-other-conv';
if(p.case==='dirty')computed.dependenciesState_=1;
if(p.case==='busy')computed.isComputing_=true;
if(p.case==='depsAccessor')Object.defineProperty(computed,'dependenciesState_',{get:forbidden});
if(p.case==='valueAccessor')Object.defineProperty(computed,'value_',{get:forbidden});
if(p.case==='duplicateClient'||p.case==='duplicateServer'){
 const second=mst({serverId:p.case==='duplicateServer'?'fixture-server':'fixture-other-server',id:'fixture-client',
  conversationId:'fixture-conv',sender:'fixture-buyer',type:1000,isFakeMessage:false,content:'other synthetic question',ext});
 messages.set('fixture-second-key',scalar(second));
}
function account(){reads++;
 const result={schema_version:1,platform:'douyin',account_identity_verified:true,account_diagnostics:[],
  identity:{shop_id:'fixture-shop',operator_id:'fixture-operator'}};
 if(p.case==='rootChangedDuringPostAccount'&&reads===2)
  window.__monaGlobalStore.data.initContextData.Store.instance=mst({conversationsInfo:info});
 if(p.case==='missingSecurityChangedToAccessor'&&reads===2)
  Object.defineProperty(ext,'security_conversation_id',{get:forbidden});
 if(p.case==='missingBizChangedToAccessor'&&reads===2)
  Object.defineProperty(ext,'security_biz_conversation_id',{get:forbidden});
 return result;
}
const result=eval(p.source)({shopId:'fixture-shop',operatorId:'fixture-operator',documentEpoch:'12345',cursor:p.cursor===undefined?0:p.cursor,diagnosticsVersion:1},account);
process.stdout.write(JSON.stringify({status:result.status,candidates:result.candidates.length,
 candidate_ids:result.candidates.map(candidate=>candidate.message_id),next_cursor:result.next_cursor,scanned_count:result.scanned_count,
 diagnostics:result.diagnostics,can_send:result.can_send,getters,network,actions}));
"""


@unittest.skipUnless(shutil.which("node"), "Node needed for isolated pending review")
class PendingSnapshotReviewTests(unittest.TestCase):
    def read(self, case="ready", **options):
        process = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": SOURCE, "case": case, **options}), encoding="utf-8", capture_output=True,
            check=True, timeout=10)
        result = json.loads(process.stdout)
        self.assertEqual((result["getters"], result["network"], result["actions"]), (0, 0, 0))
        self.assertFalse(result["can_send"])
        return result

    def test_clean_cached_derivation_is_only_a_candidate(self):
        self.assertEqual(self.read()["candidates"], 1)
        for case in ("dirty", "busy", "depsAccessor", "valueAccessor"):
            with self.subTest(case=case):
                self.assertEqual(self.read(case)["candidates"], 0)

    def test_one_namespace_may_be_truly_missing_when_the_other_is_exact_current_data(self):
        # Current official-page evidence has only the business namespace.
        # The reverse missing-axis shape is equally explicit, never a fallback
        # from a present accessor/undefined/conflicting value.
        for case in ("missingSecurity", "missingBiz"):
            with self.subTest(case=case):
                self.assertEqual(self.read(case)["candidates"], 1)

    def test_present_security_axes_must_be_data_and_at_least_one_must_match(self):
        # bothMissing（双命名空间都缺失）不再属于敌意形态：回退到 model 层
        # conversationId 归属证据（历史买家消息实测曾被误判卡死），见下。
        for case in ("accessorSecurity", "accessorBiz", "undefinedSecurity", "undefinedBiz",
            "conflictingSecurity", "conflictingBiz", "missingSecurityChangedToAccessor", "missingBizChangedToAccessor"):
            with self.subTest(case=case):
                self.assertEqual(self.read(case)["candidates"], 0)

    def test_both_namespaces_missing_falls_back_to_model_conversation_identity(self):
        self.assertEqual(self.read("bothMissing")["candidates"], 1)

    def test_server_and_client_identity_conflicts_are_rejected(self):
        for case in ("duplicateServer", "duplicateClient"):
            with self.subTest(case=case):
                self.assertEqual(self.read(case)["candidates"], 0)

    def test_post_account_callback_cannot_publish_an_old_root_candidate(self):
        self.assertEqual(self.read("rootChangedDuringPostAccount")["candidates"], 0)

    def test_cursor_reaches_eligible_tail_after_an_empty_head_and_wraps(self):
        cursor, observed, scans = 0, [], []
        for expected_next, expected_count, expected_candidates in ((32, 32, 0), (64, 32, 32), (0, 6, 6)):
            page = self.read(groups=70, closed_head=32, cursor=cursor)
            self.assertEqual(page["status"], "READ")
            self.assertEqual((page["next_cursor"], page["scanned_count"], page["candidates"]),
                (expected_next, expected_count, expected_candidates))
            self.assertNotIn("PENDING_BATCH_LIMIT", page["diagnostics"])
            observed.extend(page["candidate_ids"])
            scans.append(page["scanned_count"])
            cursor = page["next_cursor"]
        self.assertEqual(sum(scans), 70)
        self.assertEqual(len(observed), len(set(observed)))
        self.assertEqual(set(observed), {"fixture-server-" + str(index) for index in range(32, 70)})

    def test_invalid_cursor_never_yields_a_partial_candidate_page(self):
        for cursor in (-1, 1000000, True, "32", 1.5):
            with self.subTest(cursor=cursor):
                page = self.read(groups=70, cursor=cursor)
                self.assertEqual((page["status"], page["candidates"], page["scanned_count"], page["next_cursor"]),
                    ("UNVERIFIED", 0, 0, 0))


if __name__ == "__main__":
    unittest.main()
