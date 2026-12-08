"""Exercise the real PDD page sender against a synthetic merchant page.

No platform requests or buyer sessions are used. These tests cover the commit
boundary, including changes caused synchronously by the editor's input event.
"""
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from core.reception_dom import build_send_script


HARNESS = r"""
const fs = require('fs');
const p = JSON.parse(fs.readFileSync(0, 'utf8'));
const scenario = p.scenario;
let clicks = 0, inputs = 0;
let listener=null;
global.location = {protocol:'https:', hostname:'mms.pinduoduo.com', port:'', pathname:'/chat-merchant/index.html'};
global.performance = {timeOrigin:1234567};
global.window = {global_mall_id:'shop-actual-1', uid:'operator-actual-1'};
window.addEventListener=(name,fn)=>{listener=fn};
window.removeEventListener=()=>{listener=null};
global.setTimeout=()=>0;
global.Event = class { constructor(type) { this.type=type; } };
global.HTMLTextAreaElement = class {
  get value() { return this._value || ''; }
  set value(value) { this._value=value; }
  addEventListener(name, fn) { if(name==='input') this.onInput=fn; }
  removeEventListener(name, fn) { if(name==='input' && this.onInput===fn) this.onInput=null; }
  focus() { document.activeElement=this; }
  dispatchEvent() {
    inputs++;
    if(inputs!==1) return;
    if(scenario==='disable-after-fill') send.disabled=true;
    if(scenario==='human-input') this.value='human replacement';
    if(scenario==='switch-account') window.uid='different-operator';
    if(scenario==='switch-buyer') selectedId='different-3-unRead';
    if(scenario==='new-message') chatList[0].lastMessage.msg_id='m2';
    if(scenario==='expired-during-input') Date.now=()=>now+6000;
  }
};
const ta = new HTMLTextAreaElement();
let selectedId='conv-3-unRead';
const selected={className:'chat-item-box active',getAttribute:()=>selectedId,getClientRects:()=>[{}]};
const send={textContent:'发送',disabled:false,click:()=>{
  clicks++;
  if(scenario==='click-throws') throw new Error('unknown commit result');
}};
const chatList=[{userInfo:{uid:'conv'},lastMessage:{
  msg_id:'m1',type:0,from:{uid:'conv',role:'user'},content:'hi'
}}];
const app={__vue__:{$store:{state:{chatList}}}};
global.document={
  querySelector:sel=>sel==='#app'?app:sel==='textarea#replyTextarea'?ta:null,
  querySelectorAll:sel=>sel==='.chat-item-box'?[selected]:sel==='DIV.send-btn'?[send]:[]
};
const fn=eval('('+p.source+')');
const config={platform:'pinduoduo',schema_version:1,diagnostics:[],profile:{verified:true,read_only:false,allow_send:true,evidence:'synthetic merchant page'}};
const expected=fn(config,'snapshot');
const now=Date.now();
expected.dispatch_lease={nonce:'a'.repeat(32),issued_ms:now,expires_ms:now+5000};
if(scenario==='manual-draft') ta.value='existing human draft';
if(scenario==='wrong-buyer') chatList[0].lastMessage.from.uid='different';
if(scenario==='unapproved') config.profile.allow_send=false;
if(scenario==='read-only') config.profile.read_only=true;
const reply=scenario==='invalid-text'?'x'.repeat(801):'AI reply';
const before=fn(config,'snapshot');
const prepared=p.generated?eval(p.generated):fn(config,'send',expected,reply);
if(prepared.status==='PREPARED_NATIVE_INPUT'){
  if(scenario==='operator-retyped' || scenario==='operator-adopted') {
    ta.value='human edit'; ta.onInput?.({isTrusted:true});
    ta.value=reply; ta.onInput?.({isTrusted:true});
    if(scenario==='operator-retyped') chatList[0].lastMessage.msg_id='m2';
  }
  if(scenario==='late-buyer') selectedId='different-3-unRead';
  if(scenario==='late-account') window.uid='different-operator';
  if(scenario==='late-message') chatList[0].lastMessage.msg_id='m2';
  if(scenario==='late-human') ta.value='human replacement';
  if(scenario==='late-focus') document.activeElement={};
  if(scenario==='late-expiry') Date.now=()=>now+6000;
  let blocked=false;
  listener({key:'Enter',target:ta,isTrusted:scenario!=='untrusted',preventDefault(){blocked=true},stopImmediatePropagation(){}});
  if(!blocked) clicks++;
}
const attempt=window.__duoduo_pdd_send_attempts_v1__?.get(prepared.dispatch_nonce);
const first=attempt?.status==='submitted'?{status:'SENT_UNVERIFIED',submitted:true,confirmed:false,diagnostics:[]}
 :attempt?.status==='blocked'?{status:'BLOCKED',submitted:false,diagnostics:[attempt.reason]}:prepared;
const second=p.generated?eval(p.generated):fn(config,'send',expected,reply);
process.stdout.write(JSON.stringify({first,second,clicks,inputs,composer:ta.value,before}));
"""


@unittest.skipUnless(shutil.which("node"), "Node required for synthetic page")
class PddSendAttemptTests(unittest.TestCase):
    def run_page(self, scenario="normal", generated=None):
        source = (Path(__file__).resolve().parents[1] / "core/reception_pinduoduo_snapshot.js").read_text(encoding="utf-8")
        proc = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps(dict(scenario=scenario, source=source, generated=generated)),
            capture_output=True, text=True, encoding="utf-8", timeout=10, check=True)
        return json.loads(proc.stdout)

    def test_own_filled_reply_reaches_send_and_nonce_replay_never_clicks_twice(self):
        out = self.run_page()
        self.assertEqual(out["first"]["status"], "SENT_UNVERIFIED")
        self.assertTrue(out["first"]["submitted"])
        self.assertFalse(out["first"]["confirmed"])
        self.assertEqual(out["clicks"], 1)
        self.assertEqual(out["inputs"], 1)
        self.assertEqual(out["composer"], "AI reply")
        self.assertIn("SEND_ALREADY_ATTEMPTED", out["second"]["diagnostics"])

    def test_built_dispatch_accepts_normalized_snapshot(self):
        snapshot = self.run_page()["before"]
        script = build_send_script("pinduoduo", snapshot, "AI reply")
        out = self.run_page(generated=script)
        self.assertEqual(out["first"]["status"], "SENT_UNVERIFIED")
        self.assertEqual(out["clicks"], 1)

    def test_qt_sorted_object_keys_do_not_change_the_send_context(self):
        snapshot=json.loads(json.dumps(self.run_page()["before"],sort_keys=True))
        script=build_send_script("pinduoduo",snapshot,"AI reply")
        out=self.run_page(generated=script)
        self.assertEqual(out["first"]["status"],"SENT_UNVERIFIED")
        self.assertEqual(out["clicks"],1)

    def test_human_replacement_is_preserved_and_never_sent(self):
        out = self.run_page("human-input")
        self.assertEqual(out["first"]["status"], "BLOCKED")
        self.assertEqual(out["clicks"], 0)
        self.assertEqual(out["composer"], "human replacement")
        self.assertEqual(out["inputs"], 1)

    def test_account_or_customer_change_does_not_send_or_clear_other_context(self):
        for scenario in ("switch-account", "switch-buyer"):
            with self.subTest(scenario=scenario):
                out = self.run_page(scenario)
                self.assertEqual(out["first"]["status"], "BLOCKED")
                self.assertEqual(out["clicks"], 0)
                self.assertEqual(out["inputs"], 1)

    def test_new_message_or_expired_lease_cancels_and_removes_only_owned_draft(self):
        for scenario in ("new-message", "expired-during-input"):
            with self.subTest(scenario=scenario):
                out = self.run_page(scenario)
                self.assertEqual(out["first"]["status"], "BLOCKED")
                self.assertEqual(out["clicks"], 0)
                self.assertEqual(out["composer"], "")
                self.assertEqual(out["inputs"], 2)

    def test_cancelled_native_prepare_releases_its_own_draft_after_tail_or_control_change(self):
        for scenario in ("late-message", "disable-after-fill"):
            with self.subTest(scenario=scenario):
                out = self.run_page(scenario)
                self.assertEqual(out["first"]["status"], "BLOCKED")
                self.assertEqual(out["clicks"], 0)
                self.assertEqual(out["composer"], "")

    def test_operator_retyping_identical_text_owns_the_draft_after_cancel(self):
        for scenario in ("operator-retyped", "operator-adopted"):
            with self.subTest(scenario=scenario):
                out = self.run_page(scenario)
                self.assertEqual(out["first"]["status"], "BLOCKED")
                self.assertEqual(out["clicks"], 0)
                self.assertEqual(out["composer"], "AI reply")

    def test_preexisting_human_draft_is_untouched(self):
        out = self.run_page("manual-draft")
        self.assertEqual(out["first"]["status"], "BLOCKED")
        self.assertEqual(out["clicks"], 0)
        self.assertEqual(out["inputs"], 0)
        self.assertEqual(out["composer"], "existing human draft")

    def test_wrong_sender_is_not_accepted_only_because_role_is_user(self):
        out = self.run_page("wrong-buyer")
        self.assertFalse(out["before"]["replyable"])
        self.assertEqual(out["first"]["status"], "BLOCKED")
        self.assertEqual(out["inputs"], 0)

    def test_unapproved_profile_or_invalid_text_never_touches_composer(self):
        for scenario in ("unapproved", "read-only", "invalid-text"):
            with self.subTest(scenario=scenario):
                out = self.run_page(scenario)
                self.assertEqual(out["first"]["status"], "BLOCKED")
                self.assertEqual(out["clicks"], 0)
                self.assertEqual(out["inputs"], 0)

    def test_final_renderer_guard_blocks_races_and_untrusted_input(self):
        for scenario in ('late-buyer','late-account','late-message','late-human',
                         'late-focus','late-expiry','untrusted'):
            with self.subTest(scenario=scenario):
                out=self.run_page(scenario)
                self.assertEqual(out['first']['status'],'BLOCKED')
                self.assertEqual(out['clicks'],0)
                if scenario=='late-human':
                    self.assertEqual(out['composer'],'human replacement')


if __name__ == "__main__":
    unittest.main()
