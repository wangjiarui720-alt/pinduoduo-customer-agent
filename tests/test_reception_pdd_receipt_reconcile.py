"""Execute the actual read-only JavaScript against synthetic fetch/account data."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import unittest

SOURCE = (Path(__file__).resolve().parents[1] / "core/reception_pdd_receipt_reconcile.js").read_text("utf-8")
HARNESS = r"""
const input=JSON.parse(require('fs').readFileSync(0,'utf8'));
const fn=eval(input.source),mode=input.mode,slot='__duoduo_pdd_receipt_reads_v1__';
let now=1800000000000,fetches=0,actions=0,gets=0,timerCallback=null,fetchResolve=null,calls=[];
Date.now=()=>now;
global.window={};global.location={protocol:'https:',hostname:'mms.pinduoduo.com',port:'',pathname:'/chat-merchant/index.html'};
global.performance={timeOrigin:1234567.5};
global.document={querySelector(){actions++;throw Error('no UI');}};
global.setTimeout=fn=>{timerCallback=fn;return 1;};global.clearTimeout=()=>{};
const cfg={readToken:'a'.repeat(32),requestId:now,shopId:'shop-a',operatorId:'operator-a',customerId:'buyer-a',
 sourceMessageId:'source',documentEpoch:'1234567.5',timeoutMs:4000,startedAtMs:now,expiresAtMs:now+15000,ttlMs:15000};
if(['agedHistoryRetry','agedHistoryExpired','overlongFetch','longFetchOnShortTicket'].includes(mode)){
 cfg.timeoutMs=mode==='overlongFetch'?24001:24000;
 if(mode!=='longFetchOnShortTicket'){cfg.ttlMs=30000;cfg.expiresAtMs=now+cfg.ttlMs;}
}
let identity={schema_version:1,platform:'pinduoduo',account_identity_verified:true,account_diagnostics:[],
 identity:{shop_id:'shop-a',operator_id:'operator-a'}};
const account=()=>identity;
let raw={success:true,result:{response:'list',result:'ok',request_id:cfg.requestId,messages:[]}};
let response={status:200,text:async()=>JSON.stringify(raw)};
if(mode==='requestMismatch')raw.result.request_id++;
if(mode==='wrongEnvelope')raw.result.response='send';
if(mode==='errorCode')raw.error_code=1;
if(mode==='tooManyRows')raw.result.messages=Array.from({length:12},()=>({}));
if(mode==='badJSON')response.text=async()=>'{invalid';
if(mode==='largeBody')response.text=async()=>'x'.repeat(262145);
if(mode==='HTTP')response.status=500;
if(mode==='duplicateSource'){
 const source={msg_id:'source',ts:1000,content:'buyer question'};
 raw.result.messages=[source,{...source}];
}
let pages=null;
if(['paged','sourceOnFirst','sourceOnSecond','slowPaged','slowPagedExtended','latePagedExtended','pagedErrorCode','pagedBoundary','pagedConflict',
    'paymentNoticeBoundary','paymentNoticeBoundaryMismatch','shippingBoundary','shippingChanged','buyerPhotoOverlap','buyerPhotoBecameHint'].includes(mode)){
 pages=[
  {success:true,result:{response:'list',result:'ok',request_id:cfg.requestId,
   messages:Array.from({length:11},(_,i)=>({msg_id:String(100-i),ts:1000-i}))}},
  {success:true,result:{response:'list',result:'ok',request_id:cfg.requestId+1,
   messages:[{msg_id:'89',ts:89},{msg_id:'88',ts:88}]}},
 ];
 if(mode==='sourceOnFirst')cfg.sourceMessageId='99';
 if(mode==='sourceOnSecond')cfg.sourceMessageId='89';
 if(['slowPaged','slowPagedExtended','latePagedExtended'].includes(mode)){
  cfg.sourceMessageId='89';
  cfg.timeoutMs=mode==='slowPaged'?8000:12000;
 }
 if(mode==='pagedErrorCode')pages[1].result.errorCode=53;
 if(mode==='pagedBoundary'||mode==='pagedConflict'){
  cfg.sourceMessageId='89';
  pages[0].result.messages[10]={msg_id:'90',ts:990,content:'reply',from:{role:'mall_cs',uid:'shop-a'},is_read:0};
  pages[1].result.messages.unshift({from:{uid:'shop-a',role:'mall_cs'},
   content:mode==='pagedConflict'?'another reply':'reply',ts:990,msg_id:'90',is_read:1});
 }
 if(mode==='buyerPhotoOverlap'||mode==='buyerPhotoBecameHint'){
  cfg.sourceMessageId='89';
  const photo={msg_id:'90',type:1,content:'https://chat-img.pddugc.com/x/photo.jpg',is_aut:0,
   from:{role:'user',uid:'buyer-a'},to:{role:'mall_cs',mall_id:'shop-a'},ts:'990',pre_msg_id:'89'};
  pages[0].result.messages[10]=photo;
  pages[1].result.messages.unshift(mode==='buyerPhotoBecameHint'?{...photo,mall_context:{}}:{...photo,is_read:1});
 }
 if(mode==='shippingBoundary'||mode==='shippingChanged'){
  cfg.sourceMessageId='89';
  const row={msg_id:'90',type:31,template_name:'delay_ship_3_d_urge_mall_b_c',is_aut:0,no_unreply_hint:1,
   info:{version:0,mall_content:'merchant reminder',item_content:[{type:'text',text:'buyer notice'}],
    mall_item_content:[{type:'text',text:'merchant reminder'}]}};
  pages[0].result.messages[10]=row;
  pages[1].result.messages.unshift({...row,info:{...row.info,mall_item_content:[
   {type:'text',text:mode==='shippingChanged'?'different instruction':'merchant reminder'}]}});
 }
 if(mode==='paymentNoticeBoundary'||mode==='paymentNoticeBoundaryMismatch'){
  cfg.sourceMessageId='89';
  const notice={msg_id:'90',type:31,ts:990,content:'payment notice fixture',is_aut:0,no_unreply_hint:1,
   info:{version:1,mall_item_content:[{type:'menu_item'}]}};
  pages[0].result.messages[10]=notice;
  pages[1].result.messages.unshift({...notice,info:{...notice.info,
   mall_item_content:[{type:mode==='paymentNoticeBoundaryMismatch'?'not_menu':'menu_item'}]}});
 }
}
if(mode==='pagedOverlap'){
 pages=[
  {success:true,result:{response:'list',result:'ok',request_id:cfg.requestId,
   messages:Array.from({length:11},(_,i)=>({msg_id:String(100-i),ts:1000-i}))}},
  {success:true,result:{response:'list',result:'ok',request_id:cfg.requestId+1,
   messages:Array.from({length:11},(_,i)=>({msg_id:String(89-i),ts:890-i}))}},
  {success:true,result:{response:'list',result:'ok',request_id:cfg.requestId+2,
   messages:Array.from({length:11},(_,i)=>({msg_id:String(89-i),ts:890-i}))}},
 ];
}
global.fetch=(url,options)=>{fetches++;calls.push({url,...options,signal:undefined,body:JSON.parse(options.body)});
 if(mode==='sourceOnFirst'&&fetches>1)return Promise.reject(Error('older page failed'));
 if(['slowPaged','slowPagedExtended','latePagedExtended'].includes(mode))now+=mode==='latePagedExtended'?6250:4500;
 if(mode==='agedHistoryRetry'||mode==='agedHistoryExpired')now+=mode==='agedHistoryExpired'?24000:19000;
 if(pages){const page=pages[fetches-1]||{success:true,result:{response:'list',result:'ok',request_id:cfg.requestId,messages:[]}};
  return Promise.resolve({status:200,text:async()=>JSON.stringify(page)});}
 if(mode==='rejectFetch')return Promise.reject(Error('fixture'));
 if(['deferredAccount','deferredEpoch','deferredSlot','abort','clockDuring'].includes(mode))
  return new Promise(resolve=>{fetchResolve=resolve;});
 return Promise.resolve(response);};
if(mode==='initialAccount')identity.identity.operator_id='other';
if(mode==='initialEpoch')performance.timeOrigin=1;
if(mode==='initialRoute')location.hostname='other.invalid';
if(mode==='diagnostics')identity.account_diagnostics=['ACCOUNT_UNVERIFIED'];
if(mode==='unownedSlot')window[slot]=new Map();
if(mode==='slotGetter')Object.defineProperty(window,slot,{get(){gets++;throw Error('getter');}});
if(mode==='expired')now+=15000;
if(mode==='clockBefore')now-=1;
if(mode==='queuedBeforeStart')now+=5000;
if(mode==='invalidTTL')cfg.ttlMs=999;
if(mode==='capacity'){
 const slots=new Map();Object.defineProperty(slots,'receiptBrand',{value:'duoduo-pdd-receipt-read-v1'});
 for(let i=0;i<64;i++)slots.set(String(i),{expires:now+15000});window[slot]=slots;
}
(async()=>{
 const first=fn(cfg,account),synchronous=!(first&&typeof first.then==='function');
 if(mode==='deferredAccount')identity.identity.operator_id='other';
 if(mode==='deferredEpoch')performance.timeOrigin=2;
 if(mode==='deferredSlot')Object.defineProperty(window,slot,{value:new Map(),configurable:true});
 if(mode==='clockDuring')now-=1;
 if(mode==='abort')timerCallback();
 if(fetchResolve)fetchResolve(response);
 await new Promise(resolve=>setImmediate(resolve));
 if(mode==='afterReadyAccount')identity.identity.operator_id='other';
 if(mode==='afterReadyEpoch')performance.timeOrigin=2;
 const pollCfg={...cfg};
 if(mode==='changedCustomer')pollCfg.customerId='buyer-other';
 if(mode==='changedSource')pollCfg.sourceMessageId='other-source';
 if(mode==='changedRequest')pollCfg.requestId++;
 if(mode==='changedLifetime'){pollCfg.startedAtMs++;pollCfg.expiresAtMs++;}
 if(mode==='expiredAfterReady')now+=15000;
 const second=fn(pollCfg,account);
 if(['afterReadyAccount','deferredAccount'].includes(mode))identity.identity.operator_id='operator-a';
 if(['afterReadyEpoch','deferredEpoch'].includes(mode))performance.timeOrigin=1234567.5;
 if(mode==='clockDuring')now=cfg.startedAtMs;
 const third=fn(cfg,account);
 const d=Object.getOwnPropertyDescriptor(window,slot),slots=d&&Object.hasOwn(d,'value')?d.value:null;
 console.log(JSON.stringify({first,second,third,synchronous,fetches,actions,gets,calls,slotSize:slots instanceof Map?slots.size:null}));
})().catch(e=>{console.error(e.stack);process.exitCode=1;});
"""


@unittest.skipUnless(shutil.which("node"), "Node required for actual JavaScript fixture")
class PddReceiptReconcileTests(unittest.TestCase):
    def run_script(self, mode="ready"):
        result = subprocess.run([shutil.which("node"), "-e", HARNESS], input=json.dumps({"source": SOURCE, "mode": mode}),
            text=True, encoding="utf-8", capture_output=True, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads(result.stdout)
        self.assertEqual(data["actions"], 0)
        self.assertEqual(data["gets"], 0)
        self.assertTrue(data["synchronous"])
        return data

    def test_recovery_window_accepts_a_slow_official_read_only_within_the_new_ticket(self):
        accepted = self.run_script("agedHistoryRetry")
        self.assertEqual(accepted["first"]["status"], "PENDING")
        self.assertEqual(accepted["second"]["status"], "READY")
        self.assertEqual(accepted["fetches"], 1)
        self.assertIs(accepted["second"]["can_send"], False)
        for mode in ("longFetchOnShortTicket", "overlongFetch", "agedHistoryExpired"):
            with self.subTest(mode=mode):
                rejected = self.run_script(mode)
                self.assertEqual(rejected["second"]["status"], "REJECTED")
                self.assertNotIn("send", [c["body"]["data"]["cmd"] for c in rejected["calls"]])

    def test_qt_gets_plain_pending_then_ready_with_one_fixed_read_only_history_request(self):
        data = self.run_script()
        self.assertEqual([data[key]["status"] for key in ("first", "second", "third")], ["PENDING", "READY", "READY"])
        self.assertEqual(data["fetches"], 1)
        self.assertEqual(data["second"]["raw"]["result"]["messages"], [])
        call = data["calls"][0]
        self.assertEqual(call["url"], "/plateau/chat/list")
        self.assertEqual(call["credentials"], "same-origin")
        self.assertEqual(call["redirect"], "error")
        self.assertEqual(call["cache"], "no-store")
        self.assertEqual(call["body"], {"client": "WEB", "data": {"cmd": "list", "request_id": 1800000000000,
            "list": {"with": {"role": "user", "id": "buyer-a"}, "start_msg_id": None, "start_index": 0, "size": 11},
            "notUpdateUnreplyTs": True}})
        self.assertIs(data["second"]["can_send"], False)

    def test_initial_account_page_slot_and_clock_failures_do_not_fetch(self):
        for mode in ("initialAccount", "initialEpoch", "initialRoute", "diagnostics", "unownedSlot", "slotGetter",
                "expired", "clockBefore", "invalidTTL", "capacity"):
            with self.subTest(mode=mode):
                data = self.run_script(mode)
                self.assertEqual(data["first"]["status"], "REJECTED")
                self.assertEqual(data["fetches"], 0)

    def test_bad_or_uncorrelated_server_response_never_returns_ready(self):
        for mode in ("requestMismatch", "wrongEnvelope", "errorCode", "tooManyRows", "badJSON", "largeBody", "HTTP", "rejectFetch"):
            with self.subTest(mode=mode):
                data = self.run_script(mode)
                self.assertEqual(data["first"]["status"], "PENDING")
                self.assertEqual(data["second"]["status"], "REJECTED")
                self.assertIsNone(data["second"]["raw"])
                self.assertEqual(data["fetches"], 1)

    def test_inflight_changes_abort_or_late_response_do_not_leak_history_or_restart_fetch(self):
        for mode in ("deferredAccount", "deferredEpoch", "deferredSlot", "abort", "clockDuring"):
            with self.subTest(mode=mode):
                data = self.run_script(mode)
                self.assertEqual(data["second"]["status"], "REJECTED")
                self.assertIsNone(data["second"]["raw"])
                self.assertNotEqual(data["third"]["status"], "READY")
                self.assertEqual(data["fetches"], 1)
                if mode == "abort":
                    self.assertEqual(data["second"]["reason"], "RECEIPT_HISTORY_TIMEOUT")

    def test_completed_result_cannot_cross_identity_or_ticket_binding(self):
        for mode in ("afterReadyAccount", "afterReadyEpoch", "changedCustomer", "changedSource", "changedRequest",
                     "changedLifetime", "expiredAfterReady"):
            with self.subTest(mode=mode):
                data = self.run_script(mode)
                self.assertEqual(data["second"]["status"], "REJECTED")
                self.assertIsNone(data["second"]["raw"])
                self.assertNotEqual(data["third"]["status"], "READY")
                self.assertEqual(data["fetches"], 1)

    def test_pages_backward_until_the_conversation_is_exhausted_and_merges_rows(self):
        data = self.run_script("paged")
        self.assertEqual([data[key]["status"] for key in ("first", "second", "third")], ["PENDING", "READY", "READY"])
        self.assertEqual(data["fetches"], 2)
        merged = data["second"]["raw"]["result"]["messages"]
        self.assertEqual([row["msg_id"] for row in merged], [str(100 - i) for i in range(11)] + ["89", "88"])
        second = data["calls"][1]
        self.assertEqual(second["body"]["data"]["list"]["start_msg_id"], "90")
        self.assertEqual(second["body"]["data"]["request_id"], 1800000000001)
        self.assertEqual(second["body"]["data"]["list"]["with"], {"role": "user", "id": "buyer-a"})

    def test_overlapping_pages_stop_on_fresh_row_exhaustion(self):
        data = self.run_script("pagedOverlap")
        self.assertEqual(data["second"]["status"], "READY")
        self.assertEqual(data["fetches"], 3)
        merged = data["second"]["raw"]["result"]["messages"]
        self.assertEqual(len(merged), 22)
        self.assertEqual(data["calls"][2]["body"]["data"]["list"]["start_msg_id"], "79")

    def test_boundary_row_with_same_proof_can_overlap_despite_read_status_change(self):
        data = self.run_script("pagedBoundary")
        self.assertEqual(data["second"]["status"], "READY")
        self.assertEqual(data["fetches"], 2)
        merged = data["second"]["raw"]["result"]["messages"]
        self.assertEqual([(row["msg_id"], row.get("content")) for row in merged[-3:]],
            [("90", "reply"), ("89", None), ("88", None)])

    def test_history_rejects_duplicate_source_or_conflicting_overlap(self):
        for mode, fetches in (("duplicateSource", 1), ("pagedConflict", 2)):
            with self.subTest(mode=mode):
                data = self.run_script(mode)
                self.assertEqual(data["first"]["status"], "PENDING")
                self.assertEqual(data["second"]["status"], "REJECTED")
                self.assertEqual(data["second"]["reason"], "RECEIPT_HISTORY_ROWS_INVALID")
                self.assertIsNone(data["second"]["raw"])
                self.assertEqual(data["third"]["status"], "REJECTED")
                self.assertEqual(data["fetches"], fetches)

    def test_page_overlap_preserves_payment_notice_evidence(self):
        agreed = self.run_script("paymentNoticeBoundary")
        self.assertEqual(agreed["second"]["status"], "READY")
        self.assertEqual(agreed["fetches"], 2)
        changed = self.run_script("paymentNoticeBoundaryMismatch")
        self.assertEqual(changed["second"]["status"], "REJECTED")
        self.assertEqual(changed["second"]["reason"], "RECEIPT_HISTORY_ROWS_INVALID")
        self.assertIsNone(changed["second"]["raw"])

    def test_buyer_photo_evidence_must_agree_on_overlapping_pages(self):
        for mode, expected in (("buyerPhotoOverlap", "READY"), ("buyerPhotoBecameHint", "REJECTED")):
            with self.subTest(mode=mode):
                result = self.run_script(mode)
                self.assertEqual(result["second"]["status"], expected)
                if expected == "REJECTED":
                    self.assertEqual(result["second"]["reason"], "RECEIPT_HISTORY_ROWS_INVALID")

    def test_shipping_reminder_must_match_on_overlapping_history_pages(self):
        self.assertEqual(self.run_script("shippingBoundary")["second"]["status"], "READY")
        changed = self.run_script("shippingChanged")["second"]
        self.assertEqual((changed["status"], changed["reason"], changed["raw"]),
                         ("REJECTED", "RECEIPT_HISTORY_ROWS_INVALID", None))

    def test_history_stops_after_the_first_page_containing_the_source(self):
        for mode, expected_fetches in (("sourceOnFirst", 1), ("sourceOnSecond", 2)):
            with self.subTest(mode=mode):
                data = self.run_script(mode)
                self.assertEqual(data["second"]["status"], "READY")
                self.assertEqual(data["fetches"], expected_fetches)

    def test_host_queue_delay_inside_ticket_does_not_consume_fetch_budget(self):
        data = self.run_script("queuedBeforeStart")
        self.assertEqual(data["second"]["status"], "READY")
        self.assertEqual(data["fetches"], 1)

    def test_history_retry_can_read_slow_pages_within_the_original_ticket(self):
        ordinary = self.run_script("slowPaged")
        self.assertEqual(ordinary["second"]["reason"], "RECEIPT_HISTORY_TIMEOUT")
        self.assertIsNone(ordinary["second"]["raw"])

        extended = self.run_script("slowPagedExtended")
        self.assertEqual(extended["fetches"], 2)
        self.assertEqual(extended["second"]["status"], "READY")
        self.assertEqual(extended["second"]["raw"]["result"]["messages"][-2]["msg_id"], "89")
        self.assertIs(extended["second"]["can_send"], False)

        late = self.run_script("latePagedExtended")
        self.assertEqual(late["second"]["reason"], "RECEIPT_HISTORY_TIMEOUT")
        self.assertIsNone(late["second"]["raw"])

    def test_later_page_with_platform_error_is_not_merged(self):
        data = self.run_script("pagedErrorCode")
        self.assertEqual(data["fetches"], 2)
        self.assertEqual(data["second"]["status"], "REJECTED")
        self.assertEqual(data["second"]["reason"], "RECEIPT_HISTORY_ENVELOPE_INVALID")
        self.assertIsNone(data["second"]["raw"])


class ReceiptQtBridgeTests(unittest.TestCase):
    def read_in_qt(self, *flags):
        fixture = Path(__file__).parent / "fixtures/pdd_receipt_browser.py"
        run = subprocess.run([sys.executable, "-X", "utf8", str(fixture), *flags],
            capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        report = json.loads(run.stdout.strip().splitlines()[-1])
        self.assertLess(report["browser_start_seconds"], 90, report)
        self.assertLess(report["receipt_check_seconds"], 30, report)
        self.assertEqual(report["browser_reads"], 2)
        self.assertFalse(report["network_allowed"])
        self.assertEqual(report["send_count"], 0)
        return report

    def test_production_recovery_accepts_large_request_id_through_real_qt(self):
        report = self.read_in_qt()
        self.assertEqual(report["production_recovery_phase"], "CONFIRMED")
        self.assertEqual(report["ledger"], "ANSWER_PRESENT")

    def test_real_qt_reads_the_live_account_after_history_is_ready(self):
        report = self.read_in_qt("--changed-account-after-history")
        self.assertEqual(report["production_recovery_phase"], "WAIT")
        self.assertEqual(report["reason"], "RECEIPT_ACCOUNT_IDENTITY_UNVERIFIED")
        self.assertEqual(report["ledger"], "SENT_UNVERIFIED")


if __name__ == "__main__":
    unittest.main()


def setUpModule():
    # 合成状态机套件与真实凭据/网络/真实 config 解耦：会员配额与营业时间门禁
    # 一律放行（先例：test_native_auto_reply 2026-11-09，网络故障下 fail-closed
    # 门禁把 prepare 全部 CANCELLED 成 quota_exhausted，与被测行为无关）。
    from unittest.mock import patch
    from core.reception_auto_reply import ReceptionAutoReply

    def _allow(*_args, **_kwargs):
        return None

    for _gate in ("_quota_block_reason", "_business_hours_block_reason"):
        _p = patch.object(ReceptionAutoReply, _gate, staticmethod(_allow))
        _p.start()
        unittest.addModuleCleanup(_p.stop)
