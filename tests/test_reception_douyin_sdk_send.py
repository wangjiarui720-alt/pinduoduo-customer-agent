"""Modern SDK contract on synthetic objects only, never a platform service."""
import copy
import json
from pathlib import Path
import shutil
import subprocess
import unittest

from core.reception_dom import (
    DEFAULT_PROFILES, build_sdk_send_probe_script, build_sdk_send_script,
    build_send_script, build_snapshot_script, normalize_snapshot, send_protocol, validate_profile,
)
from tests.test_reception_dom import HARNESS as DOM_HARNESS


SOURCE = Path(__file__).resolve().parents[1] / "core" / "reception_douyin_sdk_send.js"
PROFILE = {"verified": True, "reader": "douyin_native_mst_v1", "read_only": False,
           "allow_send": True, "send_protocol": "native_sdk_v1", "revision": "synthetic-sdk-v1",
           "evidence": "Synthetic modern SDK objects only; not production verification"}


def synthetic_snapshot():
    identity = {key: value for key, value in (("shop_id", "shop-fixture"), ("operator_id", "operator-fixture"),
               ("customer_id", "customer-fixture"), ("conversation_id", "conversation-fixture"))}
    message = {"message_id": "server-fixture-1", "id_kind": "platform", "direction": "inbound",
               "kind": "text", "text": "Synthetic buyer question", "conversation_id": identity["conversation_id"]}
    return {"schema_version": 1, "platform": "douyin", "adapter_verified": True,
            "identity": identity, "identity_sources": {key: {"selector": "#synthetic", "attribute": "data-id",
               "evidence": "synthetic official ID fixture"} for key in identity},
            "diagnostics": [], "account_diagnostics": [], "account_identity_verified": True,
            "account_state": {"login_expired": False, "network_error": False}, "at_latest": True,
            "replyable": True, "composer_empty": True, "attachments_present": False, "send_enabled": True,
            "render_pending": False, "messages": [message], "latest_message": message, "latest_inbound": message,
            "baseline": {"document_epoch": "synthetic-document-1", "model_message_ids": [message["message_id"]],
                "model_count": 1, "tail_server_id": message["message_id"], "message_ids": [message["message_id"]],
                "latest_message_id": message["message_id"], "latest_inbound_id": message["message_id"],
                "latest_inbound_text": message["text"], "latest_inbound_kind": "text"}}


def signoff_snapshot():
    """官方预警收尾形态：买家文本消息之后是商家/平台侧尾消息（机器人代答）。"""
    snap = synthetic_snapshot()
    buyer = snap["messages"][0]
    robot = dict(buyer, message_id="server-fixture-robot", direction="system",
                 kind="unverified", text="")
    snap["official_pending_reply"] = True
    snap["pending_reply_signoff"] = True
    snap["messages"] = [buyer, robot]
    snap["latest_message"] = robot
    baseline = snap["baseline"]
    baseline["message_ids"] = [buyer["message_id"], robot["message_id"]]
    baseline["model_message_ids"] = list(baseline["message_ids"])
    baseline["model_count"] = 2
    baseline["tail_server_id"] = robot["message_id"]
    baseline["business_tail_server_id"] = robot["message_id"]
    baseline["ignored_notification_tail_ids"] = []
    baseline["latest_message_id"] = robot["message_id"]
    return snap


HARNESS = r"""
const fs=require('fs'),p=JSON.parse(fs.readFileSync(0,'utf8'));
const clone=x=>JSON.parse(JSON.stringify(x));let now=100000,checks=0,sends=0,getters=0,reads=0;
const calls=[],nativeCalls=[];Date.now=()=>now;
global.location={protocol:'https:',hostname:'im.jinritemai.com',port:'',pathname:'/pc_seller_v2/main/workspace'};
global.window={};
// Any accidental DOM, module loading or event fallback fails this test.
global.document=new Proxy({},{get(){throw Error('DOM access forbidden');}});
global.webpackChunk={push(){throw Error('webpack injection forbidden');}};
const get=()=>{getters++;throw Error('application getter forbidden');};
function check(){checks++;if(p.reentrant&&!p.didReenter){p.didReenter=true;fn(cfg,'send',payload,'Reentrant must not send',reader);}
 if(p.check==='throw')throw Error('private check error');
 if(p.check==='expire')now+=6000;if(p.check==='change')p.afterCheck=true;
 if(p.check==='undefined')return undefined;if(p.check==='promise')return Promise.reject(Error('private check rejection'));
 if(p.check==='serviceChange')owner.sendText=()=>{sends++;throw Error('changed service must not run');};
 if(p.check==='replaceNative')window.__monaGlobalStore.data.initContextData.im=Object.create(Object.getPrototypeOf(owner));
 if(p.check==='deleteNative')delete window.__monaGlobalStore.data.initContextData.im;
 if(p.check==='replaceNativeCompanion')owner.sendImage=function(a,b,c,d,e,f){throw Error('replaced companion must not execute');};
 if(p.check==='truthy')return 'yes';
 return p.check!=='false';}
function send(conversation,content,options){sends++;calls.push({conversation,content,options,bound:this===owner});
 if(p.outcome==='throw')throw Error('private send error');
 if(p.outcome==='reject')return Promise.reject(Error('private promise error'));
 if(p.outcome==='resolve')return Promise.resolve({ok:true,privateId:'PRIVATE_ID'});
 if(p.outcome==='thenable'){const result={};Object.defineProperty(result,'then',{get});return result;}
 if(p.outcome==='false')return false;
 return undefined;}
let owner={sendText:send,checkCanSendMessage:check};
if(p.case==='noCheck')owner={sendText:send,sendImage(){throw Error('companion must not execute');}};
if(p.case==='prototype')owner=Object.create({sendText:send,checkCanSendMessage:check});
if(p.case==='getterMethod'){owner={checkCanSendMessage:check};Object.defineProperty(owner,'sendText',{get});}
if(p.case==='accessorShadow'){const inherited={sendText:send,sendImage(){}};owner=Object.create(inherited);Object.defineProperty(owner,'sendText',{get});}
if(p.case==='globalGetter')Object.defineProperty(window,'im',{get});
else if(p.case==='map')window.Mera={instanceMap:new Map([['PRIVATE_ID',owner]])};
else if(p.case==='dictionary')window.Mera={instanceMap:{PRIVATE_ID:owner}};
else if(p.case==='alias'){window.im=owner;window.Mera={meraMaster:{im:owner},instanceMap:new Map([['PRIVATE_ID',owner]])};}
else if(p.case==='ambiguous')window.im={firstService:owner,secondService:{sendText:send,checkCanSendMessage:check}};
else if(p.case==='budget'){const map=new Map();for(let i=0;i<301;i++)map.set('PRIVATE_ID_'+i,i?{}:owner);window.Mera={instanceMap:map};}
else if(p.case==='budgetObjects'){window.im={};for(let i=0;i<161;i++)window.im['service'+i]=i?{}:owner;}
else if(p.case==='expireDiscovery')window.im=new Proxy(owner,{getOwnPropertyDescriptor(target,key){now=106000;return Object.getOwnPropertyDescriptor(target,key);}});
else if(p.case==='missing')window.someUnrelatedGlobal=owner;
else if(p.case!=='globalGetter')window.im=owner;
const weakOnly=['noCheck','getterMethod','accessorShadow','globalGetter','missing','ambiguous','budget','budgetObjects'];
if(!weakOnly.includes(p.case)){
 class NativeService {
  sendText(conversation,content,options,reference){nativeCalls.push({count:arguments.length,referenceAbsent:reference===undefined});return send.call(this,conversation,content,options);}
  checkCanSendMessage(conversation){return check.call(this,conversation);}
  sendTextByRobot(a,b,c){throw Error('companion must never execute');}
  pullMessagesByConversationId(a){throw Error('companion must never execute');}
  sendImage(a,b,c,d,e,f){throw Error('companion must never execute');}
 }
 owner=Object.create(NativeService.prototype);
 if(p.case==='expireDiscovery')owner=new Proxy(owner,{getOwnPropertyDescriptor(target,key){now=106000;return Object.getOwnPropertyDescriptor(target,key);}});
 window.__monaGlobalStore={data:{initContextData:{im:owner}}};
 if(p.case==='nativeWeakGlobals'){
  window.im={firstService:{sendText:send,sendImage:check},secondService:{sendText:send,sendImage:check}};
  Object.defineProperty(window,'Mera',{get});
 }
 if(p.case==='nativeRootAccessor')Object.defineProperty(window,'__monaGlobalStore',{get,configurable:true});
 if(p.case==='nativeImAccessor')Object.defineProperty(window.__monaGlobalStore.data.initContextData,'im',{get,configurable:true});
 if(p.case==='nativeShapeChange')owner.sendImage=function(a){throw Error('wrong shape must not execute');};
 if(p.case==='nativeScalar')window.__monaGlobalStore.data.initContextData=42;
 if(p.case==='nativeClass')window.__monaGlobalStore.data.initContextData.im=NativeService;
 if(p.case==='nativePrototype')window.__monaGlobalStore.data.initContextData.im=NativeService.prototype;
 if(p.case==='nativeMissing')delete window.__monaGlobalStore.data.initContextData.im;
 if(p.case==='nativeMissingStrongGlobal'){delete window.__monaGlobalStore.data.initContextData.im;window.im=owner;}
 if(p.case==='nativeMissingRoot'){delete window.__monaGlobalStore;window.im=owner;}
 if(p.case==='nativeMissingData'){delete window.__monaGlobalStore.data;window.im=owner;}
 if(p.case==='nativeMissingContext'){delete window.__monaGlobalStore.data.initContextData;window.im=owner;}
}
if(p.case==='wrongRoute')location.hostname='im.jinritemai.com.evil.example';
if(p.case==='nonceAccessor')Object.defineProperty(window,'__jveNativeSdkSendV1',{get});
if(p.case==='nonceFieldsAccessor'){const state={version:1};Object.defineProperty(state,'records',{get});window.__jveNativeSdkSendV1=state;}
if(p.case==='nonceMapSize'||p.case==='nonceBudget'){
 const records=new Map();if(p.case==='nonceMapSize')Object.defineProperty(records,'size',{get});
 else for(let i=0;i<2048;i++)records.set('old-fixture-'+i,{status:'SENT_UNVERIFIED'});
 window.__jveNativeSdkSendV1={version:1,records};
}
function reader(cfg,mode){
 if(mode!=='snapshot')throw Error('unexpected reader mode');
 if(p.replaceAtRead===reads)window.__monaGlobalStore.data.initContextData.im=Object.create(Object.getPrototypeOf(owner));
 let snapshot=clone(p.expected),mutation=(p.mutations||[])[reads++];
 if(mutation){const keys=mutation.path.split('.');let target=snapshot;for(const key of keys.slice(0,-1))target=target[key];target[keys.at(-1)]=mutation.value;}
 if(p.afterCheck)snapshot.identity.customer_id='another-fixture-customer';
 return snapshot;
}
const cfg={schema_version:1,platform:'douyin',profile:p.profile,issued_ms:100000,expires_ms:105000,...p.config};
const payload={nonce:'0123456789abcdef0123456789abcdef',expected:p.expected,...p.payload};
if(p.now!==undefined)now=p.now;
const fn=eval('('+p.source+')');
const first=fn(cfg,p.mode||'send',payload,p.text===undefined?'Synthetic reply':p.text,reader);
if(p.replayExpire)now=106000;
if(p.replayRoute)location.pathname='/login/common';
if(p.replayRestoreRoute)location.hostname='im.jinritemai.com';
if(p.replayCorruptRecords)window.__jveNativeSdkSendV1.records=null;
if(p.replayRevoke)Object.assign(cfg.profile,p.replayRevoke);
if(p.replayRemoveProfile)cfg.profile=null;
if(p.replayReplaceContext)window.__monaGlobalStore.data.initContextData.im=Object.create(Object.getPrototypeOf(owner));
if(p.replayNewNonce)payload.nonce='aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa';
let second=null;
const computeSecond=()=>p.replay?fn(cfg,p.mode||'send',payload,'Must never resend',reader):null;
if(p.replayAfterMicrotasks)setImmediate(()=>{second=computeSecond();});
else second=computeSecond();
setImmediate(()=>process.stdout.write(JSON.stringify({first,second,checks,sends,getters,reads,calls,nativeCalls,
 globals:Object.keys(window).filter(key=>key.startsWith('__jve'))})));
"""


@unittest.skipUnless(shutil.which("node"), "Node is required for synthetic SDK contract tests")
class DouyinSdkSendTests(unittest.TestCase):
    def run_sender(self, case="global", **options):
        process = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": SOURCE.read_text(encoding="utf-8"), "case": case,
                "profile": PROFILE, "expected": synthetic_snapshot(), **options}),
            text=True, encoding="utf-8", capture_output=True, check=True, timeout=10)
        self.assertNotIn("private check error", process.stdout)
        self.assertNotIn("private send error", process.stdout)
        self.assertNotIn("PRIVATE_ID", process.stdout)
        output = json.loads(process.stdout)
        self.assertEqual(output["getters"], 0)
        self.assertFalse(output["first"].get("confirmed", False))
        return output

    def assert_blocked(self, output, *, checks=0):
        self.assertEqual(output["first"]["status"], "BLOCKED", output)
        self.assertFalse(output["first"]["submitted"])
        self.assertEqual(output["sends"], 0)
        self.assertEqual(output["checks"], checks)

    def test_exact_modern_contract_owner_binding_and_no_check_companion_execution(self):
        for case in ("global", "prototype", "map", "dictionary", "alias"):
            with self.subTest(case=case):
                output = self.run_sender(case)
                self.assertEqual(output["first"]["status"], "SENT_UNVERIFIED")
                self.assertTrue(output["first"]["submitted"])
                self.assertEqual(output["sends"], 1)
                self.assertEqual(output["checks"], 1)
                self.assertEqual(output["calls"], [{"conversation": "conversation-fixture", "content": "Synthetic reply",
                                                    "options": {}, "bound": True}])

    def test_sdk_promise_outcome_is_recorded_and_surfaced_by_the_receipt_lookup(self):
        """A silent application rejection used to be indistinguishable from a
        delivered-but-unconfirmed message; the nonce record now carries the
        outcome and the re-entry receipt lookup surfaces it."""
        for outcome, expected in (("reject", "rejected"), ("resolve", "fulfilled"), ("throw", None)):
            with self.subTest(outcome=outcome):
                output = self.run_sender(replay=True, replayAfterMicrotasks=True, outcome=outcome)
                self.assertEqual(output["first"]["status"], "SENT_UNVERIFIED")
                self.assertEqual(output["first"].get("sdk_outcome"), None)
                if expected is None:
                    # A synchronous throw still consumed its nonce first; the
                    # lookup only knows the attempt, not an outcome.
                    self.assertEqual(output["second"]["diagnostics"], ["SDK_SEND_NONCE_ALREADY_CONSUMED"])
                    self.assertEqual(output["second"].get("sdk_outcome"), None)
                else:
                    self.assertEqual(output["second"]["sdk_outcome"], expected)
                    self.assertEqual(output["second"]["diagnostics"], ["SDK_SEND_NONCE_ALREADY_CONSUMED"])
                self.assertEqual(output["sends"], 1)

    def test_official_warning_signoff_sends_with_merchant_tail(self):
        """官方预警收尾：尾是商家/平台侧消息、买家消息带文本时 SDK 发送放行；
        页面一致性仍由 same() baseline 全量钉死。"""
        process = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": SOURCE.read_text(encoding="utf-8"), "case": "global",
                "profile": PROFILE, "expected": signoff_snapshot()}),
            text=True, encoding="utf-8", capture_output=True, check=True, timeout=10)
        output = json.loads(process.stdout)
        self.assertEqual(output["first"]["status"], "SENT_UNVERIFIED", output)
        self.assertTrue(output["first"]["submitted"])
        self.assertEqual(output["sends"], 1)
        self.assertEqual(output["calls"][0]["conversation"], "conversation-fixture")

    def test_official_warning_signoff_blocks_when_page_grows_after_expected(self):
        """expected 观察后页面又来了新消息（尾不再是收尾形态）→ 必须拒绝。"""
        snapshot = signoff_snapshot()
        snapshot["baseline"]["model_message_ids"] = snapshot["baseline"]["model_message_ids"] + ["server-fixture-new"]
        snapshot["baseline"]["model_count"] = 3
        snapshot["baseline"]["tail_server_id"] = "server-fixture-new"
        process = subprocess.run([shutil.which("node"), "-e", HARNESS],
            input=json.dumps({"source": SOURCE.read_text(encoding="utf-8"), "case": "global",
                "profile": PROFILE, "expected": signoff_snapshot(), "mutations":
                [{"path": "baseline.model_message_ids", "value": snapshot["baseline"]["model_message_ids"]},
                 {"path": "baseline.model_count", "value": 3},
                 {"path": "baseline.tail_server_id", "value": "server-fixture-new"}]}),
            text=True, encoding="utf-8", capture_output=True, check=True, timeout=10)
        output = json.loads(process.stdout)
        self.assertEqual(output["first"]["status"], "BLOCKED", output)
        self.assertEqual(output["sends"], 0)

    def test_native_target_notification_suffix_requires_exact_target_reader_proof(self):
        expected = synthetic_snapshot()
        expected['observation_source'] = 'native_sdk_target'
        expected['baseline'].update(model_message_ids=['server-fixture-1', 'notification-id'], model_count=2,
            tail_server_id='notification-id', business_tail_server_id='server-fixture-1',
            ignored_notification_tail_ids=['notification-id'])
        profile = dict(PROFILE, sdk_target={'conversation_id': 'conversation-fixture'})
        output = self.run_sender('native', expected=expected, profile=profile)
        self.assertEqual(output['sends'], 1)
        self.assertEqual(output['first']['status'], 'SENT_UNVERIFIED')
        self.assert_blocked(self.run_sender('native', expected=expected))
        expected['baseline']['ignored_notification_tail_ids'] = ['wrong-notification']
        self.assert_blocked(self.run_sender('native', expected=expected, profile=profile))

    def test_probe_never_calls_check_or_send_and_readonly_profile_can_discover(self):
        for profile in (PROFILE, DEFAULT_PROFILES["douyin"]):
            output = self.run_sender(mode="probe", profile=profile)
            self.assertTrue(output["first"]["available"])
            self.assertEqual(output["first"]["send_approved"], profile is PROFILE)
            self.assertEqual((output["sends"], output["checks"], output["reads"]), (0, 0, 0))
            self.assertEqual(output["globals"], [])

    def test_native_context_preferred_exact_full_shape_and_three_compatible_arguments(self):
        for case in ("native", "nativeWeakGlobals"):
            with self.subTest(case=case):
                probe = self.run_sender(case, mode="probe", profile=DEFAULT_PROFILES["douyin"])
                self.assertTrue(probe["first"]["available"], probe)
                self.assertFalse(probe["first"]["send_approved"])
                self.assertEqual(probe["first"]["source"], "native_context_im")
                self.assertEqual(probe["first"]["candidate_count"], 1)
                self.assertEqual((probe["checks"], probe["sends"], probe["reads"]), (0, 0, 0))
                self.assertEqual(probe["first"]["method_shapes"], {name: {"argument_count": count, "prototype_depth": 1}
                    for name, count in (("sendText", 4), ("checkCanSendMessage", 1), ("sendTextByRobot", 3),
                                        ("pullMessagesByConversationId", 1), ("sendImage", 6))})
                sent = self.run_sender(case)
                self.assertTrue(sent["first"]["submitted"])
                self.assertEqual((sent["checks"], sent["sends"]), (1, 1))
                self.assertEqual(sent["nativeCalls"], [{"count": 3, "referenceAbsent": True}])
                self.assertTrue(sent["calls"][0]["bound"])

    def test_native_present_accessor_scalar_class_or_shape_change_never_falls_back(self):
        for case in ("nativeRootAccessor", "nativeImAccessor", "nativeShapeChange", "nativeScalar", "nativeClass", "nativePrototype"):
            with self.subTest(case=case):
                self.assert_blocked(self.run_sender(case))
                probe = self.run_sender(case, mode="probe")
                self.assertFalse(probe["first"]["available"])
                self.assertEqual(probe["first"]["native_context_state"], "invalid")
        missing = self.run_sender("nativeMissing", mode="probe")
        self.assertFalse(missing["first"]["available"])
        self.assertFalse(missing["first"]["send_approved"])
        self.assertEqual(missing["first"]["source"], "known_loaded_roots")

    def test_send_requires_native_path_even_when_known_globals_have_full_strong_shape(self):
        for case in ("nativeMissing", "nativeMissingStrongGlobal", "nativeMissingRoot", "nativeMissingData", "nativeMissingContext", "noCheck"):
            with self.subTest(case=case):
                output = self.run_sender(case)
                self.assert_blocked(output)
                self.assertIn("SDK_NATIVE_CONTEXT_REQUIRED", output["first"]["diagnostics"])
                self.assertEqual(output["nativeCalls"], [])
                probe = self.run_sender(case, mode="probe")
                self.assertFalse(probe["first"]["available"])
                self.assertFalse(probe["first"]["send_approved"])
                self.assertIn("SDK_NATIVE_CONTEXT_REQUIRED", probe["first"]["diagnostics"])
        replay = self.run_sender("native", check="deleteNative", replay=True)
        self.assertEqual(replay["second"]["status"], "SENT_UNVERIFIED")
        self.assertEqual((replay["checks"], replay["sends"]), (1, 0))

    def test_native_path_replacement_before_consumption_blocks_without_app_calls(self):
        for read_index in (1, 2):
            with self.subTest(read_index=read_index):
                output = self.run_sender("native", replaceAtRead=read_index)
                self.assert_blocked(output)
                self.assertIn("SDK_SERVICE_CHANGED", output["first"]["diagnostics"])

    def test_native_check_replacement_and_non_boolean_result_are_unknown_without_send(self):
        for check in ("replaceNative", "deleteNative", "replaceNativeCompanion", "truthy"):
            with self.subTest(check=check):
                output = self.run_sender("native", check=check, replay=True)
                self.assertEqual(output["first"]["status"], "SENT_UNVERIFIED")
                self.assertTrue(output["first"]["submitted"])
                self.assertEqual((output["checks"], output["sends"]), (1, 0))
                self.assertEqual(output["second"]["status"], "SENT_UNVERIFIED")

    def test_native_consumed_nonce_precedes_replaced_path_or_revoked_profile(self):
        output = self.run_sender("native", replay=True, replayReplaceContext=True,
                                 replayRevoke={"read_only": True, "allow_send": False})
        self.assertTrue(output["first"]["submitted"])
        self.assertTrue(output["second"]["submitted"])
        self.assertEqual(output["second"]["status"], "SENT_UNVERIFIED")
        self.assertEqual((output["checks"], output["sends"]), (1, 1))

    def test_missing_ambiguous_budget_or_accessor_service_does_not_call_app(self):
        for case in ("missing", "ambiguous", "budget", "budgetObjects", "getterMethod", "accessorShadow", "globalGetter"):
            with self.subTest(case=case):
                self.assert_blocked(self.run_sender(case))

    def test_explicit_profile_permission_exact_bools_and_official_page_are_required(self):
        for changes in ({"read_only": True}, {"read_only": None}, {"read_only": 0}, {"allow_send": False},
                        {"allow_send": 1}, {"send_protocol": "two_phase_react"}, {"verified": False}):
            with self.subTest(changes=changes):
                self.assert_blocked(self.run_sender(profile={**PROFILE, **changes}))
        self.assert_blocked(self.run_sender("wrongRoute"))

    def test_identity_epoch_and_latest_source_changes_never_send(self):
        mutations = [("identity." + key, "another-fixture") for key in
                     ("shop_id", "operator_id", "customer_id", "conversation_id")]
        mutations += [("platform", "pinduoduo"), ("baseline.document_epoch", "another-document"),
                      ("baseline.latest_inbound_text", "edited question"), ("latest_inbound.text", "edited question"),
                      ("baseline.model_message_ids", ["server-fixture-2"]),
                      ("baseline.model_count", 2), ("baseline.tail_server_id", "server-fixture-2")]
        for path, value in mutations:
            with self.subTest(path=path):
                self.assert_blocked(self.run_sender(mutations=[{"path": path, "value": value}]))

    def test_second_snapshot_rechecks_full_context_and_does_not_rely_on_discovery_time(self):
        for path, value in (("identity.customer_id", "changed-customer"), ("at_latest", False),
                            ("composer_empty", False), ("attachments_present", True)):
            with self.subTest(path=path):
                self.assert_blocked(self.run_sender(mutations=[None, {"path": path, "value": value}]))

    def test_ordered_model_ids_not_only_rendered_window_guard_send(self):
        expected = synthetic_snapshot()
        expected["baseline"].update(model_message_ids=["older-model-0", "older-model-1", "server-fixture-1"], model_count=3)
        changed = {"path": "baseline.model_message_ids", "value": ["older-model-1", "older-model-0", "server-fixture-1"]}
        self.assert_blocked(self.run_sender(expected=expected, mutations=[None, changed]))
        self.assertEqual(self.run_sender(expected=expected)["sends"], 1)

    def test_account_replyability_latest_position_manual_input_and_attachments_fail_closed(self):
        for path, value in (("account_identity_verified", False), ("account_state.login_expired", True),
                            ("account_state.network_error", True), ("account_diagnostics", ["ACCOUNT_UNVERIFIED"]),
                            ("diagnostics", ["MANUAL_INPUT_PRESENT"]), ("replyable", False), ("at_latest", False),
                            ("composer_empty", False), ("attachments_present", True), ("send_enabled", False),
                            ("render_pending", True), ("baseline.model_message_ids", [""])):
            with self.subTest(path=path):
                self.assert_blocked(self.run_sender(mutations=[{"path": path, "value": value}]))

    def test_expired_future_malformed_and_expired_during_discovery_leases_fail_closed(self):
        for options in ({"now": 105001}, {"now": 98999}, {"config": {"expires_ms": 106000}},
                        {"payload": {"nonce": "bad"}}, {"case": "expireDiscovery"}):
            with self.subTest(options=options):
                self.assert_blocked(self.run_sender(**options))

    def test_nonce_is_consumed_before_call_and_replays_never_call_again(self):
        for options in ({}, {"outcome": "throw"}, {"outcome": "reject"}, {"check": "throw"}, {"check": "false"}):
            with self.subTest(options=options):
                output = self.run_sender(replay=True, **options)
                self.assertEqual(output["checks"], 1)
                self.assertEqual(output["sends"], 0 if options.get("check") in {"throw", "false"} else 1)
                self.assertEqual(output["second"]["status"], output["first"]["status"])
                self.assertIn("SDK_SEND_NONCE_ALREADY_CONSUMED", output["second"]["diagnostics"])
        for case in ("nonceAccessor", "nonceFieldsAccessor", "nonceBudget"):
            self.assert_blocked(self.run_sender(case))
        self.assertEqual(self.run_sender("nonceMapSize")["sends"], 1)
        expired = self.run_sender(replay=True, replayExpire=True)
        self.assertEqual(expired["second"]["status"], "SENT_UNVERIFIED")
        self.assertEqual(expired["sends"], 1)

    def test_consumed_attempt_precedes_spa_route_and_revoked_permission_but_new_nonce_still_blocks(self):
        changes = ({"replayRoute": True}, {"replayRevoke": {"allow_send": False}},
                   {"replayRevoke": {"read_only": True}}, {"replayRevoke": {"verified": False}},
                   {"replayRemoveProfile": True})
        for change in changes:
            with self.subTest(change=change):
                previous = self.run_sender(replay=True, **change)
                self.assertTrue(previous["first"]["submitted"])
                self.assertTrue(previous["second"]["submitted"])
                self.assertEqual(previous["second"]["status"], "SENT_UNVERIFIED")
                self.assertEqual((previous["sends"], previous["checks"]), (1, 1))
                self.assertIn("SDK_SEND_NONCE_ALREADY_CONSUMED", previous["second"]["diagnostics"])
                new_nonce = self.run_sender(replay=True, replayNewNonce=True, **change)
                self.assertFalse(new_nonce["second"]["submitted"])
                self.assertEqual(new_nonce["second"]["status"], "BLOCKED")
                self.assertEqual((new_nonce["sends"], new_nonce["checks"]), (1, 1))

    def test_false_check_blocks_but_throw_or_postcheck_expiry_or_change_is_unknown(self):
        self.assert_blocked(self.run_sender(check="false"), checks=1)
        for check in ("throw", "expire", "change", "undefined", "promise", "serviceChange"):
            with self.subTest(check=check):
                output = self.run_sender(check=check)
                self.assertEqual(output["first"]["status"], "SENT_UNVERIFIED")
                self.assertTrue(output["first"]["submitted"])
                self.assertEqual(output["checks"], 1)
                self.assertEqual(output["sends"], 0)

    def test_preservice_block_never_claims_unsent_and_same_nonce_may_later_send(self):
        blocked = self.run_sender('wrongRoute')
        self.assertEqual(blocked['first']['status'], 'BLOCKED')
        self.assertNotIn('side_effect_started', blocked['first'])
        self.assertNotIn('dispatch_nonce', blocked['first'])
        self.assertEqual((blocked['checks'], blocked['sends']), (0, 0))
        replayed = self.run_sender('wrongRoute', replay=True, replayRestoreRoute=True)
        self.assertEqual(replayed['first']['status'], 'BLOCKED')
        self.assertEqual(replayed['second']['status'], 'SENT_UNVERIFIED')
        self.assertEqual(replayed['sends'], 1)
        corrupt = self.run_sender(replay=True, replayRoute=True, replayCorruptRecords=True)
        self.assertEqual(corrupt['first']['status'], 'SENT_UNVERIFIED')
        self.assertEqual(corrupt['second']['status'], 'BLOCKED')
        self.assertNotIn('side_effect_started', corrupt['second'])
        self.assertNotIn('dispatch_nonce', corrupt['second'])
        self.assertEqual(corrupt['sends'], 1)
        checked = self.run_sender(check='false', replay=True)
        self.assertEqual(checked['first']['status'], 'BLOCKED')
        self.assertNotIn('side_effect_started', checked['first'])
        self.assertNotIn('side_effect_started', checked['second'])
        self.assertEqual((checked['checks'], checked['sends']), (1, 0))

    def test_reentrant_application_check_cannot_dispatch_the_same_nonce_twice(self):
        output = self.run_sender(reentrant=True)
        self.assertEqual(output["checks"], 1)
        self.assertEqual(output["sends"], 1)
        self.assertEqual(output["calls"][0]["content"], "Synthetic reply")

    def test_return_undefined_false_throw_promise_and_thenable_never_confirm_or_retry(self):
        for outcome in ("undefined", "false", "throw", "resolve", "reject", "thenable"):
            with self.subTest(outcome=outcome):
                output = self.run_sender(outcome=outcome)
                self.assertEqual(output["first"]["status"], "SENT_UNVERIFIED")
                self.assertTrue(output["first"]["submitted"])
                self.assertEqual(output["sends"], 1)

    def test_invalid_text_cannot_reach_discovery_or_service(self):
        for text in ("", "  ", "a" * 801, "nul\x00text", None):
            with self.subTest(text_length=len(text) if isinstance(text, str) else None):
                self.assert_blocked(self.run_sender(text=text))

    def test_python_profile_validation_protocol_and_default_readonly_are_preserved(self):
        before = copy.deepcopy(DEFAULT_PROFILES)
        self.assertIsNotNone(validate_profile(PROFILE)[0])
        self.assertEqual(send_protocol("douyin", PROFILE), "native_sdk_v1")
        self.assertEqual(send_protocol("douyin"), "two_phase_react")
        self.assertEqual(DEFAULT_PROFILES["pinduoduo"]["reader"], "pdd_native_delivery")
        self.assertIsNotNone(validate_profile(DEFAULT_PROFILES["pinduoduo"])[0])
        for key in ("read_only", "allow_send", "send_protocol"):
            invalid = copy.deepcopy(PROFILE)
            invalid.pop(key)
            self.assertNotEqual(send_protocol("douyin", invalid), "native_sdk_v1")
            script = build_sdk_send_script("douyin", synthetic_snapshot(), "Synthetic reply", invalid)
            self.assertNotIn("Reflect.apply", script)
        self.assertNotIn("Reflect.apply", build_sdk_send_script("douyin", synthetic_snapshot(), "Synthetic reply"))
        self.assertNotIn("Reflect.apply", build_sdk_send_script("pinduoduo", synthetic_snapshot(), "Synthetic reply", PROFILE))
        self.assertEqual(DEFAULT_PROFILES, before)

    def run_dom(self, script):
        process = subprocess.run([shutil.which("node"), "-e", DOM_HARNESS],
            input=json.dumps({"script": script, "nativeFixture": True, "nativeSendFixture": True}),
            text=True, encoding="utf-8", capture_output=True, check=True, timeout=10)
        return json.loads(process.stdout)

    def test_public_builder_delegation_uses_real_reader_and_sdk_without_dom_editor_or_click(self):
        expected = normalize_snapshot(self.run_dom(build_snapshot_script("douyin", PROFILE))["result"], "douyin")
        self.assertTrue(expected["replyable"], expected["diagnostics"])
        self.assertIn("__jveNativeSdkSendV1", build_send_script("douyin", expected, "Synthetic SDK reply", PROFILE))
        script = "(()=>{class NativeService{sendText(conv,text,opts,reference){fixtureNative.sent.push({conv,text,opts});}checkCanSendMessage(conv){return true;}sendTextByRobot(a,b,c){throw Error('never robot');}pullMessagesByConversationId(a){throw Error('never pull');}sendImage(a,b,c,d,e,f){throw Error('never image');}}window.__monaGlobalStore.data.initContextData.im=Object.create(NativeService.prototype);return " + build_send_script("douyin", expected, "Synthetic SDK reply", PROFILE) + ";})()"
        result = self.run_dom(script)
        self.assertEqual(result["result"]["status"], "SENT_UNVERIFIED", result)
        self.assertEqual(result["nativeSent"], [{"conv": expected["conversation_id"], "text": "Synthetic SDK reply", "opts": {}}])
        self.assertEqual(result["clicks"], 0)
        self.assertEqual(result["composer"], "")

    def test_public_probe_builder_is_readonly_and_does_not_call_service_methods(self):
        script = "(()=>{class NativeService{sendText(a,b,c,d){throw Error('must not send')}checkCanSendMessage(a){throw Error('must not check')}sendTextByRobot(a,b,c){throw Error('never robot')}pullMessagesByConversationId(a){throw Error('never pull')}sendImage(a,b,c,d,e,f){throw Error('never image')}}window.__monaGlobalStore.data.initContextData.im=Object.create(NativeService.prototype);return " + build_sdk_send_probe_script("douyin") + ";})()"
        result = self.run_dom(script)
        self.assertTrue(result["result"]["available"])
        self.assertFalse(result["result"]["send_approved"])
        self.assertEqual(result["clicks"], 0)
        self.assertEqual(result["composer"], "")


if __name__ == "__main__":
    unittest.main()
