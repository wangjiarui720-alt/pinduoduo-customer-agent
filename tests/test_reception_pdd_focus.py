"""Synthetic pinduoduo focus harness; no platform action or real account.

The pinduoduo embedded merchant page has no native setCurrentTalkingBuyer
analogue: the reader reports the ACTIVE conversation. Focus either confirms
the target is already selected, or clicks the matching .chat-item-box row
(data-random prefix === conversation_id) and lets the follow-up read loop
verify the selection settled. Fail-closed: no click on unsafe page state
(draft/attachments/render-pending/account issue) or when no row matches.

2026-11-26 打开列表外会话：官方面板候选可能未被页面渲染进 .chat-list。
选择脚本此时通过官方 store 发起只读打开动作（fetch /plateau/chat/list
历史 → 官方 mutation UPDATE_CHAT_LIST_ONE → 官方 action
changeCurrentUserInfo）并返回 FOCUS_OPEN_DISPATCHED，让读取循环等待
落定；不声称选择、不发送任何消息。
"""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

SOURCE = (Path(__file__).resolve().parents[1] / "core" / "reception_douyin_focus.js").read_text(encoding="utf-8")
HARNESS = r"""
const fs=require('fs'),p=JSON.parse(fs.readFileSync(0,'utf8'));
let reads=0,clicks=0,scrolls=0,clickedConv=null;const dispatched=[];const dispatched2=[];
const commits=[],storeActions=[],fetches=[];
let now=100000, releaseLateOpen;
Date.now=()=>now;
const cfg={enabled:p.enabled!==false,platform:'pinduoduo',shop_id:'shop-fixture',operator_id:'operator-fixture',
 buyer_id:'convB',conversation_id:'convB',document_epoch:'document-fixture',
 nonce:'a'.repeat(32),issued_ms:100000,expires_ms:105000};
if(p.case==='openDespiteRow')cfg.pdd_reopen_from=p.reopenFrom||['convC','convC'];
if(p.case==='openSelectedEmpty'){
 cfg.pdd_reopen_from=['convB','convB'];
 cfg.pdd_reopen_anchor='123';
}
globalThis.location={protocol:'https:',hostname:'mms.pinduoduo.com',port:'',pathname:'/chat-merchant/index.html'};
globalThis.window={};

function chatItem(conv,seq,kind,visible=true){
 return {isConnected:true,getAttribute(name){return name==='data-random'?(conv+'-'+seq+'-'+kind):null;},
  getClientRects(){return visible?[{}]:[];},
  scrollIntoView(){scrolls++;},
  dispatchEvent(ev){dispatched.push(ev.type);return true;},
  click(){clicks++;clickedConv=conv;if(p.case==='clickThrow')throw Error('CLICK_THROW');}};
}
const items=[];
function setItems(list){items.length=0;for(const x of list)items.push(x);}
setItems([chatItem('convB','0','reply')]);
if(p.case==='noTarget'||p.case==='openDispatch'||p.case==='openCooldown'||
   p.case==='openLimit'||p.case==='openCapacity'||p.case==='openNoStore')
 setItems([chatItem('convC','0','reply')]);
if(p.case==='noItems'||p.case==='openEmptyList')setItems([]);
if(p.case==='multiTarget')setItems([chatItem('convC','0','reply'),chatItem('convB','1','unTimeout')]);
if(p.case==='hiddenFirst')setItems([chatItem('convB','0','reply',false),chatItem('convB','1','unTimeout',true)]);
if(p.case==='allHidden'||p.case==='openHidden')setItems([chatItem('convB','0','reply',false)]);
if(p.case==='openAmbiguous')setItems([]);
globalThis.MouseEvent=function(type,opts){this.type=type;this.bubbles=!!(opts&&opts.bubbles);};
globalThis.document={querySelectorAll(sel){
 if(sel!=='.chat-item-box')return {length:0,item(){return null;}};
 return {length:items.length,item(i){return items[i];}};
},querySelector(sel){
 if(p.openStore===false)return null;
 if(sel!=='#app')return null;
 return {__vue__:{$store:{
   commit(c,payload){commits.push([c,payload]);},
   dispatch(c,payload){storeActions.push([c,payload]);return Promise.resolve();}}}};
}};

const ROW={msg_id:'123',type:0,content:'hi',from:{role:'user',uid:'convB'},to:{role:'mall_cs',uid:'shop-fixture'}};
// 仅 open* 用例提供 fetch/AbortController：既有 fail-closed 用例保持
// 无 fetch 的旧环境（打开动作不可用 → 原因不变）。
if(String(p.case).indexOf('open')===0){
 globalThis.AbortController=class{constructor(){this.signal={aborted:false};}abort(){this.signal.aborted=true;}};
 globalThis.fetch=function(url,init){
  fetches.push({url,body:init?init.body:null});
  if(p.case==='openCapacity'&&fetches.length===1){
   const requestId=JSON.parse(init.body).data.request_id;
   return new Promise(resolve=>{releaseLateOpen=()=>resolve({status:200,json(){
     return Promise.resolve({success:true,result:{response:'list',result:'ok',
       request_id:requestId,messages:[ROW]}});
   }});});
  }
  let payload=null;
  if(p.fetchPayload==='ok')payload={success:true,result:{response:'list',result:'ok',request_id:100000,
    messages:p.rows?JSON.parse(p.rows):[ROW]}};
  if(p.fetchPayload==='bad')payload={success:false};
  return Promise.resolve({status:200,json(){return Promise.resolve(payload);}});
 };
}

function base(){
 return {schema_version:1,platform:'pinduoduo',adapter_verified:true,account_identity_verified:true,
  account_diagnostics:[],account_state:{login_expired:false,network_error:false},diagnostics:[],
  identity:{shop_id:cfg.shop_id,operator_id:cfg.operator_id,customer_id:'convB',conversation_id:'convB'},
  baseline:{document_epoch:cfg.document_epoch},render_pending:false,composer_empty:true,attachments_present:false};
}
function reader(){reads++;const v=base();
 const offTarget=new Set(['wrongCustomer','wrongConversation','visibleFull','noSelection','draft','attachment',
  'pending','badEpoch','noTarget','noItems','multiTarget','clickThrow','hiddenFirst','allHidden',
  'openDispatch','openCooldown','openLimit','openCapacity','openNoStore','openEmptyList','openHidden']);
 if(offTarget.has(p.case)||p.case==='openDespiteRow'){
  v.identity.customer_id='convC';v.identity.conversation_id='convC';
 }
 if(reads>1&&p.duringFetch==='draft')v.composer_empty=false;
 if(reads>1&&p.duringFetch==='switch'){
  v.identity.customer_id='convD';v.identity.conversation_id='convD';
 }
 if(reads>1&&p.duringFetch==='document')v.baseline.document_epoch='new-epoch';
 if(p.case==='wrongShop')v.identity.shop_id='shop-C';
 if(p.case==='account')v.account_identity_verified=false;
 if(p.case==='noSelection'){v.identity.customer_id='';v.identity.conversation_id='';v.diagnostics=['SELECTED_CONVERSATION_UNVERIFIED'];}
 if(p.case==='openAmbiguous'){v.identity.customer_id='';v.identity.conversation_id='';}
 if(p.case==='draft')v.composer_empty=false;
 if(p.case==='openSelectedEmpty'){
  v.latest_message=null;v.latest_inbound=null;v.replyable=false;
  if(reads===1||p.duringFetch!=='loaded')
   v.diagnostics=['CONVERSATION_LAST_MESSAGE_UNAVAILABLE','CONVERSATION_NATIVE_HISTORY_EMPTY'];
 }
 if(p.case==='attachment')v.attachments_present=true;
 if(p.case==='pending')v.render_pending=true;
 if(p.case==='badEpoch')v.baseline.document_epoch='other-epoch';
 return v;
}
if(p.case==='badRoute')location.hostname='example.invalid';
if(p.case==='badNonce')cfg.nonce='not-a-valid-nonce';
// Node ≥18 自带全局 fetch：非 open 用例显式移除，保持「打开动作不可用
// → fail-closed」的旧契约环境。
if(String(p.case).indexOf('open')!==0){globalThis.fetch=undefined;globalThis.AbortController=undefined;}
const fn=eval(p.source),first=fn(cfg,reader);
function openAtCurrentTime(buyer, sequence){
 return fn({...cfg,buyer_id:buyer,conversation_id:buyer,
  nonce:sequence.toString(16).padStart(32,'0'),issued_ms:now,expires_ms:now+5000},reader);
}
let replay=null;
if(p.replay){location.pathname='/login/common';cfg.enabled=false;replay=fn(cfg,reader);}
(async()=>{
 for(let i=0;i<5;i++)await new Promise(r=>setImmediate(r));
 let second=null, capacity=null, windowResults=null;
 // 冷却/窗口上限用例：第二次调用在微任务排空（首次 fetch 已落定、
 // dispatched 标志已写入）之后执行，模拟 Python 侧延迟重试。
 if(p.case==='openCooldown')second=fn(cfg,reader);
 if(p.case==='openLimit'){
  windowResults=[];
  for(let i=1;i<=3;i++){
   now+=3100;
   windowResults.push(openAtCurrentTime('convB',i).reason);
  }
 }
 if(p.case==='openCapacity'){
  for(let i=1;i<64;i++)openAtCurrentTime('queued'+i,i);
  const full=openAtCurrentTime('new-buyer',64);
  now+=30001;
  const recovered=openAtCurrentTime('new-buyer',65);
  capacity={full:full.reason,recovered:recovered.reason};
  // Clock rollback makes the original wall-clock lease appear live again.
  // Its late async history response must still never switch the conversation.
  now=100000;
  releaseLateOpen();
 }
 if(p.case==='visibleFull'){
  for(let i=1;i<2048;i++)openAtCurrentTime('convB',i);
  const full=openAtCurrentTime('convB',2048);
  capacity={full:full.reason};
 }
 for(let i=0;i<5;i++)await new Promise(r=>setImmediate(r));
 process.stdout.write(JSON.stringify({first,replay,second,capacity,windowResults,reads,clicks,scrolls,clickedConv,dispatched,
  commits,storeActions,fetches}));
})();
"""


@unittest.skipUnless(shutil.which("node"), "Node needed for synthetic focus contract")
class PinduoduoFocusTests(unittest.TestCase):
    def run_case(self, case="ready", **options):
        completed = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": SOURCE, "case": case, **options}),
            capture_output=True, encoding="utf-8", timeout=10, check=True)
        data = json.loads(completed.stdout)
        self.assertNotIn("SECRET_", completed.stdout)
        self.assertEqual(set(data["first"]), {"schema_version", "status", "invoked", "can_send", "reason"})
        self.assertIs(data["first"]["can_send"], False)
        return data

    def test_target_conversation_selected_invokes_owner_once_without_click(self):
        result = self.run_case()
        self.assertEqual(result["first"]["status"], "FOCUS_INVOKED")
        self.assertIs(result["first"]["invoked"], True)
        self.assertEqual(result["first"]["reason"], "FOCUS_SNAPSHOT_REQUIRED")
        self.assertEqual(result["clicks"], 0)
        self.assertEqual(result["reads"], 1)
        self.assertIsNone(result["replay"])

    def test_replay_returns_original_uncertain_outcome_and_never_invokes_again(self):
        result = self.run_case(replay=True)
        self.assertEqual(result["first"]["status"], "FOCUS_INVOKED")
        self.assertEqual(result["replay"]["status"], "FOCUS_UNVERIFIED")
        self.assertIs(result["replay"]["invoked"], True)
        self.assertEqual(result["replay"]["reason"], "FOCUS_ALREADY_INVOKED")

    def test_full_selection_table_does_not_click_a_new_visible_conversation(self):
        result = self.run_case(case="visibleFull")
        self.assertEqual(result["capacity"]["full"], "FOCUS_NONCE_UNVERIFIED")
        self.assertEqual(result["clicks"], 2048)
        self.assertEqual(result["scrolls"], 2048)

    def test_wrong_customer_selected_clicks_target_row_and_invokes(self):
        result = self.run_case(case="wrongCustomer")
        self.assertEqual(result["first"]["status"], "FOCUS_INVOKED")
        self.assertIs(result["first"]["invoked"], True)
        self.assertEqual(result["clicks"], 1)

    def test_wrong_conversation_selected_clicks_target_row_and_invokes(self):
        result = self.run_case(case="wrongConversation")
        self.assertEqual(result["first"]["status"], "FOCUS_INVOKED")
        self.assertIs(result["first"]["invoked"], True)
        self.assertEqual(result["clicks"], 1)

    def test_no_conversation_selected_clicks_target_row_and_invokes(self):
        result = self.run_case(case="noSelection")
        self.assertEqual(result["first"]["status"], "FOCUS_INVOKED")
        self.assertIs(result["first"]["invoked"], True)
        self.assertEqual(result["clicks"], 1)

    def test_shop_mismatch_is_fail_closed_no_click(self):
        result = self.run_case(case="wrongShop")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["clicks"], 0)

    def test_account_not_verified_is_fail_closed_no_click(self):
        result = self.run_case(case="account")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["clicks"], 0)

    def test_no_target_row_in_list_is_fail_closed_no_click(self):
        result = self.run_case(case="noTarget")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["clicks"], 0)

    def test_empty_conversation_list_is_fail_closed_no_click(self):
        result = self.run_case(case="noItems")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["clicks"], 0)

    def test_human_draft_present_is_fail_closed_no_click(self):
        result = self.run_case(case="draft")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["clicks"], 0)

    def test_attachments_present_is_fail_closed_no_click(self):
        result = self.run_case(case="attachment")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["clicks"], 0)

    def test_render_pending_is_fail_closed_no_click(self):
        result = self.run_case(case="pending")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["clicks"], 0)

    def test_doc_epoch_drift_is_fail_closed_no_click(self):
        result = self.run_case(case="badEpoch")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["clicks"], 0)

    def test_multiple_rows_picks_target_and_clicks_once(self):
        result = self.run_case(case="multiTarget")
        self.assertEqual(result["first"]["status"], "FOCUS_INVOKED")
        self.assertEqual(result["clicks"], 1)
        self.assertEqual(result["clickedConv"], "convB")

    def test_hidden_row_skipped_in_favor_of_visible_match(self):
        result = self.run_case(case="hiddenFirst")
        self.assertEqual(result["first"]["status"], "FOCUS_INVOKED")
        self.assertEqual(result["clicks"], 1)
        self.assertEqual(result["clickedConv"], "convB")
        self.assertEqual(result["scrolls"], 1)
        self.assertIn("mousedown", result["dispatched"])
        self.assertIn("mouseup", result["dispatched"])

    def test_all_hidden_rows_do_not_click_when_native_open_is_unavailable(self):
        result = self.run_case(case="allHidden")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertEqual(result["clicks"], 0)

    def test_hidden_target_uses_native_open_with_exact_existing_selection(self):
        result = self.run_case(case="openHidden", fetchPayload="ok")
        self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
        self.assertEqual(result["clicks"], 0)
        self.assertEqual(len(result["storeActions"]), 1)

    def test_unverified_selection_never_starts_native_open_on_an_active_composer(self):
        result = self.run_case(case="openAmbiguous", fetchPayload="ok")
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["fetches"], [])

    def test_click_throw_is_fail_closed(self):
        result = self.run_case(case="clickThrow")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")

    def test_bad_route_is_fail_closed(self):
        result = self.run_case(case="badRoute")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_ROUTE_UNVERIFIED")
        self.assertEqual(result["clicks"], 0)

    def test_invalid_nonce_never_touches_page(self):
        result = self.run_case(case="badNonce")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["reads"], 0)
        self.assertEqual(result["clicks"], 0)

    def test_disabled_is_fail_closed(self):
        result = self.run_case(case="ready", enabled=False)
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertEqual(result["first"]["reason"], "FOCUS_DISABLED")
        self.assertEqual(result["clicks"], 0)

    # ---- 2026-11-26 打开列表外会话 ----

    def test_unrendered_target_dispatches_official_open_action(self):
        """官方面板候选不在页面 .chat-list：发起官方打开动作而非判死。"""
        result = self.run_case(case="openDispatch", fetchPayload="ok")
        self.assertEqual(result["first"]["status"], "BLOCKED")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
        self.assertEqual(result["clicks"], 0)
        # 拉取历史请求体：官方镜像端点 + client/data 包裹 + 按买家 id。
        self.assertEqual(len(result["fetches"]), 1)
        fetch = result["fetches"][0]
        self.assertEqual(fetch["url"], "/plateau/chat/list")
        body = json.loads(fetch["body"])
        self.assertEqual(body["client"], "WEB")
        self.assertEqual(body["data"]["cmd"], "list")
        self.assertEqual(body["data"]["list"]["with"], {"role": "user", "id": "convB"})
        self.assertEqual(body["data"]["notUpdateUnreplyTs"], True)
        # 打开动作经官方 store：写 chatList + 切换当前会话。
        self.assertEqual([c[0] for c in result["commits"]], ["UPDATE_CHAT_LIST_ONE"])
        self.assertEqual([a[0] for a in result["storeActions"]], ["changeCurrentUserInfo"])
        payload = result["storeActions"][0][1]
        self.assertEqual(payload["userInfo"], {"uid": "convB"})
        self.assertEqual(payload["lastMessage"]["msg_id"], "123")
        self.assertEqual(len(payload["messageList"]), 1)

    def test_open_action_never_claims_selection_or_sends(self):
        """打开路径只读：不声称选择（invoked=False）、无 click、无发送端点。"""
        result = self.run_case(case="openDispatch", fetchPayload="ok")
        self.assertIs(result["first"]["invoked"], False)
        self.assertEqual(result["clicks"], 0)
        for fetch in result["fetches"]:
            self.assertNotIn("send", fetch["url"])

    def test_retry_bypasses_row_and_still_needs_selection_proof(self):
        result = self.run_case(case="openDespiteRow", fetchPayload="ok")
        self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
        self.assertEqual(result["clicks"], 0)
        self.assertEqual(len(result["storeActions"]), 1)

    def test_selected_empty_history_recovers_the_exact_buyer_tail(self):
        anchor = {"msg_id": "123", "type": 0, "content": "synthetic",
                  "from": {"role": "user", "uid": "convB"},
                  "to": {"role": "mall_cs", "uid": "shop-fixture"}}
        old = {**anchor, "msg_id": "122"}
        result = self.run_case(case="openSelectedEmpty", fetchPayload="ok", rows=json.dumps([anchor, old]))
        self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
        self.assertFalse(result["first"]["invoked"])
        self.assertEqual(result["clicks"], 0)
        self.assertEqual(len(result["fetches"]), 1)
        self.assertEqual(len(result["commits"]), 1)
        self.assertEqual(len(result["storeActions"]), 1)
        self.assertEqual(result["commits"][0][1]["messageList"], [old, anchor])
        self.assertEqual(result["commits"][0][1]["lastMessage"], anchor)

    def test_selected_empty_history_accepts_only_the_source_card_linked_to_the_buyer(self):
        anchor = {"msg_id": "123", "type": 0, "content": "synthetic",
                  "from": {"role": "user", "uid": "convB"},
                  "to": {"role": "mall_cs", "uid": "shop-fixture"}}
        card = {**anchor, "msg_id": "124", "pre_msg_id": "123", "type": 41, "template_name": "user_source",
                "no_unreply_hint": 1, "is_aut": 0}
        restored = self.run_case(case="openSelectedEmpty", fetchPayload="ok", rows=json.dumps([card, anchor]))
        self.assertFalse(restored["first"]["invoked"])
        self.assertEqual(restored["commits"][0][1]["messageList"], [anchor, card])
        self.assertEqual(restored["commits"][0][1]["lastMessage"], card)
        self.assertEqual(len(restored["storeActions"]), 1)
        for change in ({"pre_msg_id": "122"}, {"template_name": "other"}, {"conv_silent": True},
                       {"manual_reply": 1}, {"is_aut": 1}, {"to": {"role": "mall_cs", "uid": "other"}}):
            with self.subTest(change=change):
                denied = self.run_case(case="openSelectedEmpty", fetchPayload="ok",
                                       rows=json.dumps([{**card, **change}, anchor]))
                self.assertEqual(denied["commits"], [])
                self.assertEqual(denied["storeActions"], [])

    def test_selected_empty_history_with_faq_guide_opens_only_the_exact_buyer_question(self):
        question = {"msg_id": "123", "type": 0, "content": "想问尺码", "is_aut": 0,
                    "from": {"role": "user", "uid": "convB"}, "to": {"role": "mall_cs", "uid": "shop-fixture"}}
        guide = dict(question, msg_id="124", type=31, template_name="guide_merchant_tips", pre_msg_id="123",
                     no_unreply_hint=1, content="您好像还没有配置消费者问到的常见问题回答，为了提升您的接待效率、减少顾客流失，建议您尽快完善此配置 立即配置",
                     info={"version": 1, "mall_item_content": [{"type": "text"}, {"type": "menu_item"}]})
        for variant, rows in (
            ("exact", [guide, question, dict(question, msg_id="120")]),
            ("extra_buyer", [dict(question, msg_id="125"), guide, question]),
            ("altered", [dict(guide, content="其他提示"), question]),
            ("broken", [dict(guide, pre_msg_id="120"), question]),
            ("muted", [dict(guide, conv_silent=True), question]),
            ("manual", [dict(guide, manual_reply=1), question]),
            ("other_buyer", [dict(guide, **{"from": {"role": "user", "uid": "other"}}), question]),
            ("rich_source", [guide, dict(question, context={})]),
        ):
            with self.subTest(variant=variant):
                result = self.run_case(case="openSelectedEmpty", fetchPayload="ok", rows=json.dumps(rows))
                self.assertEqual(len(result["storeActions"]), int(variant == "exact"))
                self.assertEqual(len(result["commits"]), int(variant == "exact"))
                if variant == "exact":
                    self.assertEqual(result["commits"][0][1]["messageList"], list(reversed(rows)))

    def test_cold_shipping_reminder_opens_only_its_direct_unanswered_buyer(self):
        from tests.test_reception_pinduoduo_native_ingress import shipping_delay_notice
        question = {"msg_id": "123", "type": 0, "content": "什么时候发货", "is_aut": 0,
                    "from": {"role": "user", "uid": "convB"}, "to": {"role": "mall_cs", "uid": "shop-fixture"}}
        notice = shipping_delay_notice(question, "124")
        for case, rows in (("exact", [notice, question]), ("wrong_link", [dict(notice, pre_msg_id="122"), question]),
                           ("other_buyer", [{**notice, "to": {"role": "user", "uid": "other"}}, question]),
                           ("different_text", [dict(notice, content="普通人工回复"), question]),
                           ("order_action", [dict(notice, manual_reply=1), question]),
                           ("muted", [dict(notice, conv_silent=True), question]),
                           ("wrong_body", [dict(notice, info={}), question]),
                           ("newer_buyer", [dict(question, msg_id="125"), notice, question])):
            with self.subTest(case=case):
                result = self.run_case(case="openSelectedEmpty", fetchPayload="ok", rows=json.dumps(rows))
                self.assertEqual(len(result["commits"]), int(case == "exact"))
                self.assertEqual(len(result["storeActions"]), int(case == "exact"))

    def test_cold_target_recommendation_directly_linked_to_the_question(self):
        question = {"msg_id": "123", "type": 0, "content": "选哪个尺码", "is_aut": 0,
                    "from": {"role": "user", "uid": "convB"}, "to": {"role": "mall_cs", "uid": "shop-fixture"}}
        card = dict(question, msg_id="124", type=51, template_name="mall_goods_recommend", pre_msg_id="123",
                    no_unreply_hint=1, info={"title": "推荐", "goods_list": [], "params": {}, "valid_time": 60})
        for case, rows in (("exact", [card, question]), ("changed", [dict(card, pre_msg_id="120"), question]),
                           ("newer", [dict(question, msg_id="125"), card, question]),
                           ("muted", [card, dict(question, conv_silent=True)])):
            with self.subTest(case=case):
                result = self.run_case(case="openSelectedEmpty", fetchPayload="ok", rows=json.dumps(rows))
                self.assertEqual(len(result["commits"]), int(case == "exact"))
                self.assertEqual(len(result["storeActions"]), int(case == "exact"))

    def test_selected_empty_history_can_restore_original_question_under_recommendation(self):
        question = {"msg_id": "123", "type": 0, "content": "尺码怎么选", "is_aut": 0,
                    "from": {"role": "user", "uid": "convB"}, "to": {"role": "mall_cs", "uid": "shop-fixture"}}
        entry = dict(question, msg_id="124", type=41, template_name="user_source", pre_msg_id="123", no_unreply_hint=1)
        card = dict(entry, msg_id="125", type=51, template_name="mall_goods_recommend", pre_msg_id="124",
                    info={"title": "推荐", "goods_list": [], "params": {}, "valid_time": 60})
        for variant, rows in (
            ("exact", [card, entry, question]),
            ("newer_buyer", [dict(question, msg_id="126"), card, entry, question]),
            ("broken", [dict(card, pre_msg_id="120"), entry, question]),
            ("muted", [card, dict(entry, conv_silent=True), question]),
            ("shape", [dict(card, info={}), entry, question]),
        ):
            with self.subTest(variant=variant):
                result = self.run_case(case="openSelectedEmpty", fetchPayload="ok", rows=json.dumps(rows))
                self.assertEqual(len(result["commits"]), int(variant == "exact"))
                self.assertEqual(len(result["storeActions"]), int(variant == "exact"))
                if variant == "exact":
                    self.assertEqual(result["commits"][0][1]["messageList"], [question, entry, card])

    def test_selected_empty_history_ignores_late_or_unrelated_results(self):
        for change in ("loaded", "draft", "document", "switch"):
            with self.subTest(change=change):
                result = self.run_case("openSelectedEmpty", fetchPayload="ok", duringFetch=change)
                self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
                self.assertEqual(result["commits"], [])
                self.assertEqual(result["storeActions"], [])
        anchor = {"msg_id": "123", "type": 0, "content": "synthetic",
                  "from": {"role": "user", "uid": "convB"},
                  "to": {"role": "mall_cs", "uid": "shop-fixture"}}
        for rows in ([{**anchor, "msg_id": "124"}],
                     [{**anchor, "from": {"role": "user", "uid": "other-conv"}}],
                     [anchor, {**anchor, "msg_id": "125"}]):
            result = self.run_case("openSelectedEmpty", fetchPayload="ok", rows=json.dumps(rows))
            self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
            self.assertEqual(result["commits"], [])

    def test_retry_expires_if_selection_changed_before_dispatch(self):
        result = self.run_case(case="openDespiteRow", fetchPayload="ok", reopenFrom=["convD", "convD"])
        self.assertEqual(result["first"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["clicks"], 0)
        self.assertEqual(result["fetches"], [])

    def test_async_open_does_not_apply_on_a_new_draft_selection_or_document(self):
        for changed in ("draft", "switch", "document"):
            with self.subTest(changed=changed):
                result = self.run_case(case="openDispatch", fetchPayload="ok", duringFetch=changed)
                self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
                self.assertEqual(result["commits"], [])
                self.assertEqual(result["storeActions"], [])

    def test_open_action_cooldown_reuses_first_dispatch_within_window(self):
        """3s 冷却内第二次调用不重复拉取，沿用首次已派发结果。"""
        result = self.run_case(case="openCooldown", fetchPayload="ok")
        self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
        self.assertEqual(result["second"]["reason"], "FOCUS_OPEN_DISPATCHED")
        self.assertEqual(len(result["fetches"]), 1)
        self.assertEqual(len(result["commits"]), 1)

    def test_open_action_fails_closed_without_dispatched_first_attempt(self):
        """首次未成功派发（响应无效）时冷却内不重试：fail-closed 原因返回。"""
        result = self.run_case(case="openCooldown", fetchPayload="bad")
        self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
        self.assertEqual(result["second"]["reason"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(result["commits"], [])

    def test_open_action_window_limit_fails_closed_after_three_attempts(self):
        """30s 窗口内第 4 次尝试直接 fail-closed（前 3 次冷却后均失败）。"""
        result = self.run_case(case="openLimit", fetchPayload="bad")
        self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
        self.assertEqual(result["windowResults"], ["FOCUS_OPEN_DISPATCHED", "FOCUS_OPEN_DISPATCHED",
                                                   "FOCUS_CURRENT_PAGE_UNVERIFIED"])
        self.assertEqual(len(result["fetches"]), 3)

    def test_open_capacity_recovers_in_same_document_after_retry_window(self):
        result = self.run_case(case="openCapacity", fetchPayload="bad")
        self.assertEqual(result["capacity"]["recovered"], "FOCUS_OPEN_DISPATCHED")
        self.assertEqual(result["capacity"]["full"], "FOCUS_CURRENT_PAGE_UNVERIFIED")
        self.assertEqual(len(result["fetches"]), 65)
        self.assertEqual(result["commits"], [])
        self.assertEqual(result["storeActions"], [])
        self.assertEqual(result["clicks"], 0)

    def test_open_action_without_store_is_fail_closed(self):
        """页面无 Vue store（root.__vue__ 缺失）：fetch 已发出但未提交。"""
        result = self.run_case(case="openDispatch", fetchPayload="ok", openStore=False)
        self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
        self.assertEqual(result["commits"], [])
        self.assertEqual(result["storeActions"], [])

    def test_open_action_with_empty_history_is_fail_closed_payload_guard(self):
        """历史为空（面板行消失窗口期）：不写 chatList、不切换会话。"""
        result = self.run_case(case="openEmptyList", fetchPayload="ok", rows="[]")
        self.assertEqual(result["first"]["reason"], "FOCUS_OPEN_DISPATCHED")
        self.assertEqual(result["commits"], [])
        self.assertEqual(result["storeActions"], [])
