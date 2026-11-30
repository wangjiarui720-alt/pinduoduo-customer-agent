"""Target SDK reads must not depend on the selected customer or DOM bubbles."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from core.reception_dom import (normalize_snapshot, confirm_outbound, build_snapshot_script,
                                build_sdk_send_script, sdk_target_profile, build_douyin_attempt_read_script)
from core.reception_douyin_answer_proof import assess_answer_presence
from core.reception_douyin_attempts import DouyinUnresolvedAttempt
from tests.test_reception_douyin_pending import HARNESS as PENDING_HARNESS
from tests.test_reception_douyin_sdk_send import PROFILE
from tests.test_reception_pending import scope as pending_scope
from ui.reception_pending import build_pending_script

SOURCE = (Path(__file__).resolve().parents[1] / 'core/reception_douyin_target.js').read_text('utf-8')
SETUP = PENDING_HARNESS.split('const account=()=>')[0]
HARNESS = SETUP + r'''
const source={kind:'window_mobx_mst',global_key:'__monaGlobalStore',path:['data','initContextData','Store','instance'],mobx_fields:['selfInfo','id'],evidence:'synthetic account'};
const account=()=>{accountCalls++;
 if(mode==='bodyChange'&&accountCalls===2)store(message,'content','CHANGED');
 if(mode==='nativeBuyerAliasAddedDuringRead'&&accountCalls===2)
  values.get(message).get('ext').value_.storedValue.security_conversation_id='conv-one';
 if(mode==='freightMutatedHeader'&&accountCalls===2)freightExt.card_header=JSON.stringify({cardSourceScene:'other',templateType:'pigeon_guarantee_card',cardEntityType:'plan_button_dynamic'});
 return {schema_version:1,platform:'douyin',account_identity_verified:mode!=='account'&&
   !((mode==='buyerConflictAccountChanged'||mode==='receiptRefreshAccountChanged')&&accountCalls>1),account_diagnostics:[],
 account_state:{login_expired:false,network_error:false},identity:{shop_id:'shop-one',operator_id:'operator-one'},
 identity_sources:{shop_id:source,operator_id:source}};};
const sorted=values.get(group).get('sortedMessages')||{value_:[message],dependenciesState_:0,isComputing_:false};values.get(group).set('sortedMessages',sorted);
class NativeSdk{sendText(){actions++;throw Error('must not send');}checkCanSendMessage(){actions++;throw Error('must not invoke');}}
window.__monaGlobalStore.data.initContextData.im=new NativeSdk();
const selected={value:'',textContent:''};let domReads=[];
document.querySelectorAll=selector=>{domReads.push(selector);if(!selector.startsWith('#im-input-box '))throw Error('no chat DOM allowed');
 return selector.includes('textarea')?[selected]:[];};
if(mode==='draft')selected.value='Human draft';
if(mode==='boundHistoryLoading')store(conversation,'isPullingHistoryMessage',true);
if(mode==='unmaterialized')values.get(group).delete('sortedMessages');
if(mode==='sortedDirty')sorted.dependenciesState_=1;
if(mode==='imagePlaceholder')store(message,'content','[图片]');
if(mode==='wrongTarget')store(conversation,'buyerId','another-buyer');
if(mode.startsWith('nativeBuyer')){
 const ext={sender_role:'1',shop_id:'shop-one'};
 if(mode==='nativeBuyerAliasUndefined')ext.security_conversation_id=undefined;
 if(mode==='nativeBuyerAliasNull')ext.security_biz_conversation_id=null;
 if(mode==='nativeBuyerAliasConflict')ext.security_conversation_id='other-conversation';
 if(mode==='nativeBuyerAliasAccessor')Object.defineProperty(ext,'security_conversation_id',
  {get(){getters++;throw Error('alias getter must not run');}});
 if(mode==='nativeBuyerWrongShop')ext.shop_id='other-shop';
 store(message,'ext',ext);
 if(mode==='nativeBuyerWrongSender')store(message,'sender','another-buyer');
 if(mode==='nativeBuyerEmptySender')store(message,'sender','');
 if(mode==='nativeBuyerWrongConversation')store(message,'conversationId','other-conversation');
 if(mode==='nativeBuyerFake')store(message,'isFakeMessage',true);
}
if(mode==='buyerConflictAccountChanged')store(message,'sender','another-buyer');
if(mode==='noSdk')delete window.__monaGlobalStore.data.initContextData.im;
if(mode==='unconfirmed')store(message,'serverId','');
if(mode==='detached')messages.clear();
if(mode==='opaqueTail')store(message,'ext',{sender_role:'platform-event'});
if(mode==='opaqueHistory'){
 // MobX 6 契约下按 Map 插入序读取：不透明系统通知是更早的历史，必须
 // 重排在买家消息之前（不再依赖 MobX 5 的 sortedMessages 顺序）。
 const notification=model({id:'system-client',serverId:'system-server',conversationId:'conv-one',sender:'platform',
 content:'unclassified event',type:1005,isFakeMessage:false,ext:{sender_role:'3'}});
 messages.clear();messages.set('sys',wrap(notification));messages.set('cache-key',wrap(message));
 sorted.value_=[notification,message];
}
if(['noticeTail','robotTail','timeoutNotice','timeoutWithSystemCard','nearTimeoutNotice'].includes(mode)){
 const notice=model({id:'notice-client',serverId:'notice-server',conversationId:'conv-one',sender:'platform',
 content:mode==='noticeTail'?'[用户正在浏览订单卡片]':mode==='nearTimeoutNotice'?'当前会话已长时间未回复，机器人已代答':
  mode.startsWith('timeout')?'当前会话已长时间未回复，若后续仍未回复，平台可能主动介入处理。':'平台机器人已回复',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
 const rows=[message];
 if(mode==='timeoutWithSystemCard'){const card=model({id:'card-client',serverId:'card-server',conversationId:'conv-one',sender:'platform',
  content:'【卡片消息】',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});messages.delete('card');messages.set('card',wrap(card));rows.push(card);}
 // MobX 6 契约下 reader 按 group.map 插入序遍历（不再读 sortedMessages）：
 // delete+set 强制卡在通知前，与 rows 语义一致。
 rows.push(notice);messages.delete('notice');messages.set('notice',wrap(notice));sorted.value_=rows;computed.value_=notice;
}
const cfg={platform:'douyin',profile:{...input.profile,sdk_target:{shop_id:'shop-one',operator_id:'operator-one',
 buyer_id:'buyer-one',conversation_id:'conv-one',document_epoch:'1000'}}};
if(mode.startsWith('missingHistory')){
 const baseExt={sender_role:'1',shop_id:'shop-one',security_conversation_id:'conv-one'};
 const opaqueExt={...baseExt};
 if(mode==='missingHistoryAccessor')
  Object.defineProperty(opaqueExt,'security_sender_id',{get(){getters++;return 'buyer-one';}});
 if(mode==='missingHistoryWrongShop')opaqueExt.shop_id='other-shop';
 if(mode==='missingHistoryImage')opaqueExt.imageUrl='https://p3-pigeon-sign.ecombdimg.com/synthetic-old-image';
 const old=model({id:'old-client',serverId:mode==='missingHistoryNewerId'?'301':'200',
  conversationId:'conv-one',sender:mode==='missingHistoryConflict'?'other-buyer':'',
  content:mode==='missingHistoryImage'?'[图片]':'UNATTRIBUTED_HISTORY',type:1000,isFakeMessage:false,ext:opaqueExt});
 store(message,'serverId','300');
 store(message,'ext',baseExt);
 cfg.profile.sdk_target.source_message_id=mode==='missingHistoryWrongAnchor'?'999':'300';
 if(mode==='missingHistoryAnchor')store(message,'sender','');
 messages.clear();
 if(mode==='missingHistoryAfterAnchor'){
   messages.set('anchor',wrap(message));messages.set('old',wrap(old));
 }else{
   messages.set('old',wrap(old));messages.set('anchor',wrap(message));
 }
 if(mode==='missingHistoryAdvanced'){
  const next=model({id:'next-client',serverId:'400',conversationId:'conv-one',sender:'buyer-one',
   content:'newer buyer text',type:1000,isFakeMessage:false,ext:baseExt});
  messages.set('later',wrap(next));
 }
 if(mode==='missingHistoryNotice'){
  const notice=model({id:'notice-client',serverId:'400',conversationId:'conv-one',sender:'platform',
    content:'synthetic opaque platform entry',type:1000,isFakeMessage:false,ext:{sender_role:'4'}});
  messages.set('notice',wrap(notice));
 }
 if(mode==='missingHistoryAnswered'){
  const reply=model({id:'reply-client',serverId:'400',conversationId:'conv-one',sender:'operator-one',
    content:'synthetic human reply',type:1000,isFakeMessage:false,ext:{...baseExt,sender_role:'2'}});
  messages.set('reply',wrap(reply));
 }
}
if(mode==='readonlyEmpty'){
 messages.clear();cfg.profile.read_only=true;
 window.__monaGlobalStore.data.initContextData.im.pullMessagesByConversationId=()=>{actions++;};
}
if(mode==='preflightEmpty'){
 messages.clear();
 cfg.suppress_history_requests=true;
 window.__monaGlobalStore.data.initContextData.im.pullMessagesByConversationId=()=>{actions++;};
}
if(mode.startsWith('missingHistoryReceipt')){
 const add=(id,role,sender,content)=>messages.set(id,wrap(model({id:'client-'+id,serverId:id,
   conversationId:'conv-one',sender,content,type:1000,isFakeMessage:false,
   ext:{sender_role:role,shop_id:'shop-one',security_conversation_id:'conv-one'}})));
 if(mode==='missingHistoryReceiptIntervening')add('350','1','buyer-one','another request');
 add('400','2','operator-one','matching answer');
 add('500','1','buyer-one','newest unrelated request');
}
if(mode==='receiptConversationMissing')conversations.delete('conv-one');
let historyRequests=[];
if(mode.startsWith('receiptRefresh')){
 class ReceiptSdk{
  pullMessagesByConversationId(conversationId){
   historyRequests.push(conversationId);
   return Promise.resolve(null);
  }
 }
 const ctx=window.__monaGlobalStore.data.initContextData;
 ctx.im=new ReceiptSdk();
 if(mode==='receiptRefreshEmpty'){messages.clear();cfg.profile.read_only=true;}
 if(mode==='receiptRefreshMissingConversation')conversations.delete('conv-one');
 if(mode==='receiptRefreshWrongBuyer')store(conversation,'buyerId','other-buyer');
 if(mode==='receiptRefreshOwnMethod')Object.defineProperty(ctx.im,'pullMessagesByConversationId',
  {get(){actions++;throw Error('must not invoke accessor');}});
}
if(mode==='lateHistoryInsertion'){
 const ext={sender_role:'1',shop_id:'shop-one',security_conversation_id:'conv-one'};
 store(message,'serverId','9007199254740992');store(message,'ext',ext);
 const newer=model({id:'newer-client',serverId:'9007199254740993',conversationId:'conv-one',sender:'buyer-one',
  content:'newer question',type:1000,isFakeMessage:false,ext});
 messages.clear();messages.set('newer',wrap(newer));messages.set('older',wrap(message));
}
const insertionKeys=JSON.stringify([...messages.keys()]);
const run=eval(input.source),before=run(cfg,'snapshot',account);
if(mode==='ack'){
 const reply=model({id:'client-reply',serverId:'official-reply',conversationId:'conv-one',sender:'operator-one',
 content:'ANSWER',type:1000,isFakeMessage:false,ext:{sender_role:'2',shop_id:'shop-one',security_biz_conversation_id:'conv-one'}});
 messages.set('reply',wrap(reply));sorted.value_=[message,reply];computed.value_=reply;
 delete values.get(reply).get('ext').value_.storedValue.security_biz_conversation_id;
}
const after=mode==='ack'?run(cfg,'snapshot',account):null;
const pending=input.pending?eval(input.pending):null;
process.stdout.write(JSON.stringify({before,after,pending,getters,actions,domReads,historyRequests,
 modelKeysUnchanged:insertionKeys===JSON.stringify([...messages.keys()])}));
'''


@unittest.skipUnless(shutil.which('node'), 'Node required')
class TargetReaderTests(unittest.TestCase):
    def test_backfilled_old_message_does_not_replace_the_latest_official_source(self):
        result = self.read('lateHistoryInsertion')
        frame = result['before']
        self.assertEqual(frame['diagnostics'], [])
        self.assertEqual(frame['latest_inbound']['message_id'], '9007199254740993')
        self.assertEqual(frame['latest_message']['message_id'], '9007199254740993')
        self.assertEqual(frame['baseline']['model_message_ids'], ['9007199254740992', '9007199254740993'])
        self.assertTrue(frame['replyable'])
        self.assertTrue(result['modelKeysUnchanged'])
        self.assertEqual(result['actions'], 0)

    def receipt_read(self, mode, anchor="300", *, refresh=False):
        context = {"platform": "douyin", "shop_id": "shop-one", "operator_id": "operator-one",
                   "conversation_id": "conv-one", "customer_id": "buyer-one",
                   "source_message_id": anchor, "baseline_message_ids": [anchor],
                   "candidate_sha256": hashlib.sha256(b"matching answer").hexdigest()}
        # Keep the real target reader and stub just the page's account reader.
        target = "function(cfg,mode){return (" + SOURCE + ")(cfg,mode,account);}"
        with patch("core.reception_dom._target_reader_source", return_value=target), patch(
                "core.reception_dom.build_account_identity_script", return_value="account()"):
            script = build_douyin_attempt_read_script(PROFILE, context, refresh_missing_history=refresh)
        return self.read(mode, pending=script), DouyinUnresolvedAttempt("key", "reservation", context, 100.)

    def test_recovery_uses_original_anchor_even_after_a_newer_buyer_message(self):
        identity = {"verified": True, "document_epoch": "1000", "shop_id": "shop-one",
                    "operator_id": "operator-one"}
        outcome, attempt = self.receipt_read("missingHistoryReceipt")
        live = outcome["before"]
        self.assertEqual(live["diagnostics"], ["SDK_TARGET_BUYER_CHANGED"])
        self.assertFalse(live["replyable"])
        historical = outcome["pending"]["snapshot"]
        self.assertEqual(historical["diagnostics"], [])
        self.assertFalse(historical["replyable"])
        self.assertEqual(historical["baseline"]["model_message_ids"], ["200", "300", "400", "500"])
        self.assertEqual(historical["messages"][0]["text"], "")
        result = assess_answer_presence(attempt, historical, identity, identity, reader_verified=True)
        self.assertEqual((result["status"], result["outgoing_message_id"]), ("ANSWER_PRESENT", "400"))

        for mode, anchor in (("missingHistoryReceiptIntervening", "300"),
                             ("missingHistoryReceipt", "999"), ("missingHistoryConflict", "300")):
            with self.subTest(mode=mode, anchor=anchor):
                output, candidate = self.receipt_read(mode, anchor)
                proof = assess_answer_presence(candidate, output["pending"]["snapshot"],
                                              identity, identity, reader_verified=True)
                self.assertEqual(proof["status"], "UNVERIFIED")

    def test_recovery_distinguishes_missing_conversation_from_wrong_buyer(self):
        output, _ = self.receipt_read("receiptConversationMissing")
        self.assertEqual(output["before"]["diagnostics"], ["SDK_TARGET_ASSOCIATION_CHANGED"])
        self.assertEqual(output["pending"]["snapshot"]["diagnostics"],
                         ["SDK_TARGET_CONVERSATION_NOT_CACHED"])
        output, _ = self.receipt_read("wrongTarget")
        self.assertEqual(output["pending"]["snapshot"]["diagnostics"], ["SDK_TARGET_ASSOCIATION_CHANGED"])

    def test_recovery_reads_only_the_saved_nonce_in_the_original_document(self):
        nonce = "a" * 32
        context = {"platform": "douyin", "shop_id": "shop-one", "operator_id": "operator-one",
                   "conversation_id": "conv-one", "customer_id": "buyer-one",
                   "source_message_id": "300", "dispatch_nonce": nonce, "document_epoch": "1000"}
        target = "function(cfg,mode){return (" + SOURCE + ")(cfg,mode,account);}"
        for epoch, stored_nonce, present in (("1000", nonce, True), ("2000", nonce, False),
                                              ("1000", "b" * 32, False)):
            with self.subTest(epoch=epoch, stored_nonce=stored_nonce), patch(
                    "core.reception_dom._target_reader_source", return_value=target), patch(
                    "core.reception_dom.build_account_identity_script", return_value="account()"):
                script = build_douyin_attempt_read_script(PROFILE, dict(context, document_epoch=epoch))
                seeded = """(()=>{window.__jveNativeSdkSendV1={version:1,records:new Map([[
                    %s,{status:'SENT_UNVERIFIED',sdk_outcome:'fulfilled',sdk_receipt_id:'400'}
                    ]])};return %s;})()""" % (json.dumps(stored_nonce), script)
                output = self.read("missingHistoryReceipt", pending=seeded)["pending"]
                self.assertEqual(output["sdk_receipt"],
                    {"dispatch_nonce": nonce, "outgoing_message_id": "400"} if present else None)

    def test_read_only_recovery_never_fetches_history_for_empty_model(self):
        result = self.read("readonlyEmpty")
        self.assertEqual(result["actions"], 0)
        self.assertIn("SDK_TARGET_MODEL_PENDING", result["before"]["diagnostics"])

    def test_send_preflight_never_fetches_history_for_empty_model(self):
        result = self.read("preflightEmpty")
        self.assertEqual(result["actions"], 0)
        self.assertIn("SDK_TARGET_MODEL_PENDING", result["before"]["diagnostics"])

    def test_preflight_distinguishes_active_target_history_load_from_an_empty_model(self):
        code = "(() => {cfg.suppress_history_requests=true;return run(cfg,'snapshot',account)})()"
        for mode, reason in [('boundHistoryLoading', 'SDK_TARGET_HISTORY_LOADING'),
                             ('pulling', 'SDK_TARGET_MODEL_PENDING'), ('preflightEmpty', 'SDK_TARGET_MODEL_PENDING')]:
            with self.subTest(mode=mode):
                result = self.read(mode, pending=code)
                self.assertEqual(result['pending']['diagnostics'], [reason])
                self.assertFalse(result['pending']['replyable'])
                self.assertEqual(result['actions'], 0)

    def test_receipt_refresh_requests_history_only_for_verified_missing_anchor(self):
        for mode in ("receiptRefresh", "receiptRefreshEmpty"):
            with self.subTest(mode=mode):
                result, _ = self.receipt_read(mode, refresh=True)
                self.assertEqual(result["historyRequests"], ["conv-one"])
                snapshot = result["pending"]["snapshot"]
                self.assertTrue(snapshot["receipt_history_requested"])
                self.assertEqual(snapshot["diagnostics"], ["SDK_TARGET_RECEIPT_HISTORY_REQUESTED"])
                self.assertFalse(snapshot["replyable"])

        for mode, refresh, anchor in (
            ("receiptRefresh", False, "300"),
            ("receiptRefresh", True, "message-one"),
            ("receiptRefreshMissingConversation", True, "300"),
            ("receiptRefreshWrongBuyer", True, "300"),
            ("receiptRefreshOwnMethod", True, "300"),
            ("receiptRefreshAccountChanged", True, "300"),
        ):
            with self.subTest(mode=mode, refresh=refresh, anchor=anchor):
                result, _ = self.receipt_read(mode, anchor, refresh=refresh)
                self.assertEqual(result["historyRequests"], [])
                self.assertNotIn("receipt_history_requested", result["pending"]["snapshot"])

    def test_empty_sender_requires_exact_official_security_sender(self):
        self.assertTrue(normalize_snapshot(self.read('secureSenderValid')['before'], 'douyin')['replyable'])
        for mode in ('secureSenderMissing', 'secureSenderWrong', 'secureSenderAccessor', 'secureSenderConflict',
                     'secureSenderNull', 'secureSenderUndefined'):
            with self.subTest(mode=mode):
                self.assertFalse(normalize_snapshot(self.read(mode)['before'], 'douyin')['replyable'])

    def read(self, mode='valid', *, pending=None):
        p = subprocess.run([shutil.which('node'), '-e', HARNESS], input=json.dumps(
            {'source': SOURCE, 'profile': PROFILE, 'mode': mode, 'pending': pending}), capture_output=True,
            text=True, encoding='utf-8', timeout=15, check=True)
        result = json.loads(p.stdout)
        self.assertEqual((result['getters'], result['actions']), (0, 0))
        return result

    def test_background_target_is_readable_without_bubbles_selection_or_scroll(self):
        raw = self.read()['before']
        self.assertTrue(normalize_snapshot(raw, 'douyin')['replyable'])
        self.assertEqual(raw['identity']['customer_id'], 'buyer-one')
        self.assertEqual(raw['observation_source'], 'native_sdk_target')
        self.assertEqual(raw['position_proof']['kind'], 'native_ordered_conversation_tail')

    def test_native_buyer_message_without_redundant_security_aliases_is_scoped_by_model(self):
        for mode in ('nativeBuyerNoAliases', 'bothMissing'):
            with self.subTest(mode=mode):
                raw = self.read(mode)['before']
                self.assertEqual(raw['diagnostics'], [])
                self.assertTrue(normalize_snapshot(raw, 'douyin')['replyable'])
                self.assertEqual(raw['identity']['customer_id'], 'buyer-one')
                self.assertEqual(raw['latest_inbound']['message_id'], 'message-one')

    def test_native_buyer_alias_absence_never_rescues_a_conflicting_or_changed_scope(self):
        for mode in ('nativeBuyerWrongSender', 'nativeBuyerEmptySender', 'nativeBuyerWrongShop',
                     'nativeBuyerWrongConversation', 'nativeBuyerFake', 'nativeBuyerAliasUndefined',
                     'nativeBuyerAliasNull', 'nativeBuyerAliasConflict', 'nativeBuyerAliasAccessor',
                     'nativeBuyerAliasAddedDuringRead'):
            with self.subTest(mode=mode):
                raw = self.read(mode)['before']
                self.assertFalse(normalize_snapshot(raw, 'douyin')['replyable'])
                self.assertTrue(raw['diagnostics'])

    def test_buyer_conflict_only_carries_document_proof_when_account_still_matches(self):
        conflict = self.read('buyer')['before']
        self.assertEqual(conflict['diagnostics'], ['SDK_TARGET_BUYER_CHANGED'])
        self.assertEqual(conflict['target_read_document_epoch'], '1000')
        self.assertEqual(conflict['baseline'], {})
        self.assertFalse(conflict['replyable'])
        switched = self.read('buyerConflictAccountChanged')['before']
        self.assertEqual(switched['diagnostics'], ['SDK_TARGET_BUYER_CHANGED'])
        self.assertNotIn('target_read_document_epoch', switched)

    def test_missing_historical_sender_does_not_hide_a_verified_current_anchor(self):
        for variant in ("missingHistory", "missingHistoryNotice", "missingHistoryImage"):
            with self.subTest(variant=variant):
                raw = self.read(variant)["before"]
                self.assertEqual(raw["diagnostics"], [])
                self.assertTrue(raw["replyable"])
                self.assertTrue(raw["position_proof"]["verified_sender_history"])
                self.assertEqual(raw["latest_inbound"]["message_id"], "300")
                self.assertIn("200", raw["baseline"]["model_message_ids"])
                self.assertEqual(raw["messages"][0]["direction"], "system")
                self.assertEqual(raw["messages"][0]["kind"], "unverified")
                self.assertNotIn("UNATTRIBUTED_HISTORY", json.dumps(raw))
                self.assertNotIn("synthetic-old-image", json.dumps(raw))
                if variant == "missingHistoryNotice":
                    self.assertFalse(normalize_snapshot(raw, "douyin")["replyable"])
                    self.assertTrue(normalize_snapshot(dict(raw, pending_reply_signoff=True), "douyin")["replyable"])

    def test_owned_pending_scan_proves_only_the_exact_current_sender_history_review(self):
        for anchors, expected in (((("conv-one", "300"),), ["300"]),
                                  ((("conv-one", "999"),), None),
                                  ((("different-conversation", "300"),), None)):
            with self.subTest(anchors=anchors):
                script = build_pending_script(pending_scope(), account_script="account()",
                                              sender_review_anchors=anchors)
                batch = self.read("missingHistory", pending=script)["pending"]
                self.assertEqual(batch["status"], "READ")
                self.assertEqual([row["message_id"] for row in batch["candidates"]], ["300"])
                self.assertEqual(batch.get("verified_sender_history"), expected)
                self.assertNotIn("UNATTRIBUTED_HISTORY", json.dumps(batch))

    def test_new_operator_message_supersedes_even_a_previously_verified_pending_candidate(self):
        stale_batch = """
            () => ({status:'READ',account_verified:true,document_matches:true,total_count:1,candidates:[
                {conversation_id:'conv-one',buyer_id:'buyer-one',message_id:'300'}]})
        """
        script = build_pending_script(pending_scope(), account_script="account()", reader_source=stale_batch,
                                      sender_review_anchors=(("conv-one", "300"),))
        result = self.read("missingHistoryAnswered", pending=script)
        self.assertTrue(result["before"]["position_proof"]["verified_sender_history"])
        self.assertEqual(result["before"]["latest_message"]["direction"], "outbound")
        self.assertEqual(result["pending"]["status"], "READ")
        self.assertNotIn("verified_sender_history", result["pending"])

    def test_sender_history_probes_rotate_when_returning_to_the_same_page(self):
        two_page_batch = """
            () => ({status:'READ',account_verified:true,document_matches:true,total_count:64,candidates:[
                {conversation_id:'conv-one',buyer_id:'buyer-one',message_id:'300'},
                {conversation_id:'not-in-model',buyer_id:'some-buyer',message_id:'400'}]})
        """
        for sweep, expected in ((1, None), (2, ["300"])):
            with self.subTest(sweep=sweep):
                script = build_pending_script(pending_scope(), history_offset=sweep, account_script="account()",
                    reader_source=two_page_batch, sender_review_anchors=(("conv-one", "300"), ("not-in-model", "400")))
                batch = self.read("missingHistory", pending=script)["pending"]
                self.assertEqual(batch.get("verified_sender_history"), expected)

    def test_production_profile_carries_the_original_anchor_into_the_target_reader(self):
        scope = SimpleNamespace(platform="douyin", shop_id="shop-one", operator_id="operator-one",
                                document_epoch="4:1000")
        message = SimpleNamespace(buyer_id="buyer-one", conversation_id="conv-one", message_id="300")
        profile = sdk_target_profile(PROFILE, scope, message, 4)
        self.assertEqual(profile["sdk_target"]["source_message_id"], "300")
        self.assertIn('"source_message_id": "300"', build_snapshot_script("douyin", profile))

    def test_backfilled_older_sender_history_stays_before_the_verified_anchor(self):
        raw = self.read('missingHistoryAfterAnchor')['before']
        self.assertTrue(raw['replyable'])
        self.assertEqual(raw['baseline']['model_message_ids'], ['200', '300'])
        self.assertEqual(raw['latest_inbound']['message_id'], '300')

    def test_missing_historical_sender_never_rescues_an_invalid_or_changed_anchor(self):
        for variant in ("missingHistoryAccessor", "missingHistoryWrongShop", "missingHistoryNewerId",
                        "missingHistoryConflict", "missingHistoryWrongAnchor", "missingHistoryAnchor",
                        "missingHistoryAdvanced"):
            with self.subTest(variant=variant):
                raw = self.read(variant)["before"]
                self.assertFalse(raw["replyable"])
                self.assertTrue(raw["diagnostics"])
                self.assertEqual(raw["baseline"], {})

    def test_account_target_dirty_model_and_detached_models_are_blocked(self):
        # 2026-11-20 MobX 6 适配后真实页面无 sortedMessages computed 与
        # dependenciesState 脏标记（MobX 5 概念），dirty/sortedDirty/
        # unmaterialized 三场景随之退役；读取期间一致性改由 field() 的
        # checks 幂等校验（SDK_TARGET_CHANGED_DURING_READ）承担（bodyChange）。
        for mode in ('account', 'wrongTarget', 'detached',
                     'pulling', 'fake', 'wrongShop', 'buyer', 'bizAccessor', 'unconfirmed', 'bodyChange'):
            with self.subTest(mode=mode):
                raw = self.read(mode)['before']
                self.assertFalse(normalize_snapshot(raw, 'douyin')['replyable'])

    def test_drafts_closed_other_agent_media_and_absent_sdk_do_not_send(self):
        for mode in ('draft', 'closed', 'otherAgent', 'imagePlaceholder', 'media', 'noSdk', 'opaqueTail', 'robotTail'):
            with self.subTest(mode=mode):
                self.assertFalse(normalize_snapshot(self.read(mode)['before'], 'douyin')['replyable'])

    def test_official_warning_signoff_releases_robot_tail_for_sdk_send(self):
        """官方预警（pending）权威收尾：尾部是平台机器人代答、买家消息带文本时，
        只有 Python 侧注入 pending_reply_signoff 才放行 SDK 发送；普通观察
        （无授权标记）保持拦截。"""
        raw = self.read('robotTail')['before']
        self.assertFalse(normalize_snapshot(raw, 'douyin')['replyable'])
        signed = dict(raw, pending_reply_signoff=True)
        self.assertTrue(normalize_snapshot(signed, 'douyin')['replyable'])
        self.assertNotIn('EXPECTED_SNAPSHOT_OR_TEXT_INVALID', build_sdk_send_script('douyin', signed, '您好', PROFILE))

    def test_opaque_official_history_is_kept_for_dedupe_but_not_used_as_prompt(self):
        raw = self.read('opaqueHistory')['before']
        self.assertTrue(normalize_snapshot(raw, 'douyin')['replyable'])
        self.assertIn('system-server', raw['baseline']['model_message_ids'])
        self.assertEqual((raw['messages'][0]['direction'], raw['messages'][0]['kind'], raw['messages'][0]['text']),
                         ('system', 'unverified', ''))

    def test_verified_notification_does_not_hide_latest_buyer_question(self):
        raw = self.read('noticeTail')['before']
        self.assertTrue(normalize_snapshot(raw, 'douyin')['replyable'])
        self.assertEqual(raw['baseline']['tail_server_id'], 'notice-server')
        self.assertEqual(raw['baseline']['business_tail_server_id'], 'message-one')
        self.assertEqual(raw['baseline']['ignored_notification_tail_ids'], ['notice-server'])
        self.assertIn('notice-server', raw['baseline']['model_message_ids'])

    def test_observed_elapsed_notice_is_ignored_with_ids_preserved_for_send_recheck(self):
        raw = self.read('timeoutNotice')['before']
        self.assertTrue(normalize_snapshot(raw, 'douyin')['replyable'])
        self.assertEqual(raw['baseline']['ignored_notification_tail_ids'], ['notice-server'])
        self.assertEqual(raw['baseline']['business_tail_server_id'], 'message-one')
        self.assertEqual(raw['baseline']['model_message_ids'], ['message-one', 'notice-server'])

    def test_elapsed_notice_never_hides_unknown_system_card_or_near_match(self):
        for mode in ('timeoutWithSystemCard', 'nearTimeoutNotice'):
            raw = self.read(mode)['before']
            self.assertFalse(normalize_snapshot(raw, 'douyin')['replyable'])
            self.assertEqual(raw['latest_message']['direction'], 'system')
            if mode == 'timeoutWithSystemCard':
                self.assertEqual(raw['baseline']['ignored_notification_tail_ids'], ['notice-server'])
                self.assertEqual(raw['baseline']['business_tail_server_id'], 'card-server')

    def test_card_reply_mark_only_releases_real_system_tail(self):
        """card_reply 标记（store 控制器按 kind='card' 注入）只对真实系统卡尾放行：
        尾部 direction=system 才放行，买家伪造卡（direction=inbound）不放行。"""
        for mode in ('timeoutWithSystemCard', 'nearTimeoutNotice'):
            raw = self.read(mode)['before']
            self.assertFalse(normalize_snapshot(raw, 'douyin')['replyable'])
            marked = dict(raw)
            marked['card_reply'] = True
            self.assertTrue(normalize_snapshot(marked, 'douyin')['replyable'])
        # 买家伪造的系统卡（role=1，direction=inbound）：card_reply 也不放行。
        forged = self.read('freightRole1')['before']
        forged['card_reply'] = True
        self.assertFalse(normalize_snapshot(forged, 'douyin')['replyable'])

    def test_exact_freight_notice_signature_is_shared_by_pending_and_precommit_reader(self):
        for mode in ('freightTail', 'freightWithTimeout'):
            raw = self.read(mode)['before']
            self.assertTrue(normalize_snapshot(raw, 'douyin')['replyable'])
            ignored = ['card-server'] + (['notice-server'] if mode == 'freightWithTimeout' else [])
            self.assertEqual(raw['baseline']['ignored_notification_tail_ids'], ignored)
            self.assertEqual(raw['baseline']['model_message_ids'], ['message-one'] + ignored)
            self.assertEqual(raw['baseline']['business_tail_server_id'], 'message-one')

    def test_unknown_mutated_oversized_or_buyer_forged_freight_card_remains_blocked(self):
        for mode in ('freightWrongScene','freightWrongTemplate','freightWrongEntity','freightWrongExtType',
                     'freightWrongImRole','freightWrongSystemHint','freightWrongUnread','freightOversized',
                     'freightInvalidJson','freightHeaderObject','freightHeaderAccessor','freightRole1','freightMutatedHeader'):
            with self.subTest(mode=mode):
                raw = self.read(mode)['before']
                self.assertFalse(normalize_snapshot(raw, 'douyin')['replyable'])

    def test_new_native_outbound_id_confirms_without_rendered_echo(self):
        result = self.read('ack')
        receipt = confirm_outbound(result['after'], result['before'], 'ANSWER')
        self.assertTrue(receipt['confirmed'])
        self.assertEqual(receipt['platform_message_id'], 'official-reply')
        self.assertFalse(normalize_snapshot(result['after'], 'douyin')['replyable'])

    def test_target_reader_is_embedded_in_both_snapshot_and_sdk_precommit(self):
        profile = dict(PROFILE, sdk_target={'shop_id': 'shop-one', 'operator_id': 'operator-one',
            'buyer_id': 'buyer-one', 'conversation_id': 'conv-one', 'document_epoch': '1000'})
        expected = self.read()['before']
        for script in (build_snapshot_script('douyin', profile), build_sdk_send_script('douyin', expected, 'ANSWER', profile)):
            self.assertIn('native_ordered_conversation_tail', script)
            self.assertIn('"sdk_target"', script)


if __name__ == '__main__':
    unittest.main()
