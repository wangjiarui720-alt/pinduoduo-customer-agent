"""Synthetic pinduoduo focus harness; no platform action or real account.

The pinduoduo embedded merchant page has no native setCurrentTalkingBuyer
analogue: the reader reports the ACTIVE conversation. Focus either confirms
the target is already selected, or clicks the matching .chat-item-box row
(data-random prefix === conversation_id) and lets the follow-up read loop
verify the selection settled. Fail-closed: no click on unsafe page state
(draft/attachments/render-pending/account issue) or when no row matches.
"""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

SOURCE = (Path(__file__).resolve().parents[1] / "core" / "reception_douyin_focus.js").read_text(encoding="utf-8")
HARNESS = r"""
const fs=require('fs'),p=JSON.parse(fs.readFileSync(0,'utf8'));
let reads=0,clicks=0,scrolls=0,clickedConv=null;const dispatched=[];
Date.now=()=>100000;
const cfg={enabled:p.enabled!==false,platform:'pinduoduo',shop_id:'shop-fixture',operator_id:'operator-fixture',
 buyer_id:'convB',conversation_id:'convB',document_epoch:'document-fixture',
 nonce:'a'.repeat(32),issued_ms:100000,expires_ms:105000};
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
if(p.case==='noTarget')setItems([chatItem('convC','0','reply')]);
if(p.case==='noItems')setItems([]);
if(p.case==='multiTarget')setItems([chatItem('convC','0','reply'),chatItem('convB','1','unTimeout')]);
if(p.case==='hiddenFirst')setItems([chatItem('convB','0','reply',false),chatItem('convB','1','unTimeout',true)]);
if(p.case==='allHidden')setItems([chatItem('convB','0','reply',false)]);
globalThis.MouseEvent=function(type,opts){this.type=type;this.bubbles=!!(opts&&opts.bubbles);};
globalThis.document={querySelectorAll(sel){
 if(sel!=='.chat-item-box')return {length:0,item(){return null;}};
 return {length:items.length,item(i){return items[i];}};
}};

function base(){
 return {schema_version:1,platform:'pinduoduo',adapter_verified:true,account_identity_verified:true,
  account_diagnostics:[],account_state:{login_expired:false,network_error:false},diagnostics:[],
  identity:{shop_id:cfg.shop_id,operator_id:cfg.operator_id,customer_id:'convB',conversation_id:'convB'},
  baseline:{document_epoch:cfg.document_epoch},render_pending:false,composer_empty:true,attachments_present:false};
}
function reader(){reads++;const v=base();
 const offTarget=new Set(['wrongCustomer','wrongConversation','noSelection','draft','attachment',
  'pending','badEpoch','noTarget','noItems','multiTarget','clickThrow','hiddenFirst','allHidden']);
 if(offTarget.has(p.case)){v.identity.customer_id='convC';v.identity.conversation_id='convC';}
 if(p.case==='wrongShop')v.identity.shop_id='shop-C';
 if(p.case==='account')v.account_identity_verified=false;
 if(p.case==='noSelection'){v.identity.customer_id='';v.identity.conversation_id='';v.diagnostics=['SELECTED_CONVERSATION_UNVERIFIED'];}
 if(p.case==='draft')v.composer_empty=false;
 if(p.case==='attachment')v.attachments_present=true;
 if(p.case==='pending')v.render_pending=true;
 if(p.case==='badEpoch')v.baseline.document_epoch='other-epoch';
 return v;
}
if(p.case==='badRoute')location.hostname='example.invalid';
if(p.case==='badNonce')cfg.nonce='not-a-valid-nonce';
const fn=eval(p.source),first=fn(cfg,reader);
let replay=null;
if(p.replay){location.pathname='/login/common';cfg.enabled=false;replay=fn(cfg,reader);}
process.stdout.write(JSON.stringify({first,replay,reads,clicks,scrolls,clickedConv,dispatched}));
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

    def test_all_hidden_rows_fall_back_to_first_match(self):
        result = self.run_case(case="allHidden")
        self.assertEqual(result["first"]["status"], "FOCUS_INVOKED")
        self.assertEqual(result["clicks"], 1)
        self.assertEqual(result["clickedConv"], "convB")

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


if __name__ == "__main__":
    unittest.main()
