"""Pinduoduo embedded-page delivery closure: profile approval, send script guards,
focus platform gating, and the live reader contract in a synthetic DOM harness.

The real production page is exercised separately by temp/cdp_*; these tests
pin the pure-Python contract and run the generated reader JS on a small
synthetic harness (never a real buyer session).
"""
import json
import shutil
import subprocess
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from core.reception_dom import (DEFAULT_PROFILES, build_send_script, build_snapshot_script,
    normalize_snapshot, send_protocol, validate_profile)
from core.reception_ingress import OwnedIngressScope
from core.reception_store_dispatch import (PDD_NATIVE_DELIVERY_CONTRACT, StoreFocusRequest,
    StoreInboundEvent, StoreMessageRef)
from ui.reception_auto_reply import NativeAutoReplyController
from ui.reception_store_focus import _request_valid


PDD = DEFAULT_PROFILES["pinduoduo"]


def pdd_scope(**over):
    route = {"pinduoduo": "https://mms.pinduoduo.com/chat-merchant/index.html",
             "douyin": "https://im.jinritemai.com/pc_seller_v2/main/workspace"}.get(over.get("platform", "pinduoduo"), "")
    base = dict(platform="pinduoduo", session_id="11111111-2222-3333-4444-555555555555",
                shop_id="shop-actual-1", operator_id="operator-actual-1",
                document_epoch="1:1234567", connection_epoch="conn-1", page_url=route,
                session_exists=True, identity_verified=True, owned_page=True)
    base.update(over)
    return OwnedIngressScope(**base)


def pdd_event(scope=None, observed_at=1000.0):
    return StoreInboundEvent(scope=scope or pdd_scope(), generation=1,
        message=StoreMessageRef(buyer_id="conv", conversation_id="conv", message_id="m1"),
        observed_at=observed_at, source="verified_pdd_native_delivery",
        realtime_verified=False, message_identity_verified=True, association_verified=True,
        direction_verified=True, generation_verified=True, direction="buyer",
        protocol_buyer_verified=True, loaded_id_exclusion_verified=True,
        registration_sequence=10,
        delivery_contract=PDD_NATIVE_DELIVERY_CONTRACT)


class PddProfileTests(unittest.TestCase):
    def test_default_pinduoduo_profile_validates_as_send(self):
        verified, errors = validate_profile(PDD)
        self.assertEqual(errors, [])
        self.assertIsNotNone(verified)
        self.assertFalse(verified["read_only"])
        self.assertTrue(verified["allow_send"])
        self.assertEqual(verified["send_protocol"], "single")
        self.assertEqual(verified["reader"], "pdd_native_delivery")
        self.assertIn("pdd-native-20261025", verified["revision"])

    def test_read_only_or_not_approved_pdd_profile_is_rejected(self):
        bad = dict(PDD, read_only=True)
        self.assertIsNone(validate_profile(bad)[0])
        bad = dict(PDD, allow_send=False)
        self.assertIsNone(validate_profile(bad)[0])
        bad = dict(PDD, send_protocol="two_phase_react")
        self.assertIsNone(validate_profile(bad)[0])

    def test_send_protocol_is_single(self):
        self.assertEqual(send_protocol("pinduoduo"), "single")


class PddSendScriptTests(unittest.TestCase):
    def _expected(self):
        return {
            "schema_version": 1, "platform": "pinduoduo", "adapter_verified": True,
            "identity": {"shop_id": "shop-actual-1", "operator_id": "operator-actual-1",
                         "customer_id": "conv", "conversation_id": "conv"},
            "identity_sources": {
                "shop_id": {"kind": "window_descriptor", "global_key": "global_mall_id", "path": ["window", "global_mall_id"], "evidence": "e"},
                "operator_id": {"kind": "window_descriptor", "global_key": "uid", "path": ["window", "uid"], "evidence": "e"},
                "customer_id": {"kind": "dom_attribute", "selector": ".chat-item-box", "attribute": "data-random", "path": ["document", ".chat-item-box", "data-random"], "evidence": "e"},
                "conversation_id": {"kind": "dom_attribute", "selector": ".chat-item-box", "attribute": "data-random", "path": ["document", ".chat-item-box", "data-random"], "evidence": "e"}},
            "messages": [{"message_id": "m1", "id_kind": "platform", "direction": "inbound",
                          "conversation_id": "conv", "text": "hi", "kind": "text"}],
            "latest_inbound": {"message_id": "m1", "id_kind": "platform", "direction": "inbound",
                               "conversation_id": "conv", "text": "hi", "kind": "text"},
            "latest_message": {"message_id": "m1", "id_kind": "platform", "direction": "inbound",
                               "conversation_id": "conv", "text": "hi", "kind": "text"},
            "baseline": {"document_epoch": "1234567", "message_ids": ["m1"],
                "model_message_ids": ["m1"], "model_count": 1, "tail_server_id": "m1",
                         "latest_message_id": "m1", "latest_inbound_id": "m1",
                         "latest_inbound_text": "hi", "latest_inbound_kind": "text"},
            "at_latest": True, "composer_empty": True, "send_enabled": True,
            "replyable": True, "account_identity_verified": True,
            "account_state": {"login_expired": False, "network_error": False}, "diagnostics": []}

    def test_send_script_contains_guards_and_no_real_buyer_id(self):
        script = build_send_script("pinduoduo", self._expected(), "thank you for buying")
        self.assertIn("replyTextarea", script)
        self.assertIn("send-btn", script)
        self.assertIn("el-button", script)
        # No hardcoded production buyer ids may be baked into the built script.
        for leaked in ("buyer-real-", "348438542", "185083077"):
            self.assertNotIn(leaked, script)

    def test_send_script_rejects_invalid_expected(self):
        script = build_send_script("pinduoduo", {}, "x")
        self.assertIn("BLOCKED", script)


class PddFocusGateTests(unittest.TestCase):
    def test_request_valid_allows_pinduoduo_scope(self):
        request = StoreFocusRequest(event=pdd_event(), token="ab" * 16,
            scheduler_epoch=3, expires_at=10_000_000.0)
        self.assertTrue(_request_valid(request, now=5000.0))

    def test_request_valid_still_allows_douyin(self):
        scope = pdd_scope(platform="douyin")
        request = StoreFocusRequest(event=pdd_event(scope=scope), token="ab" * 16,
            scheduler_epoch=3, expires_at=10_000_000.0)
        self.assertTrue(_request_valid(request, now=5000.0))

    def test_request_valid_rejects_unknown_platform(self):
        scope = pdd_scope(platform="wechat")
        request = StoreFocusRequest(event=pdd_event(scope=scope), token="ab" * 16,
            scheduler_epoch=3, expires_at=10_000_000.0)
        self.assertFalse(_request_valid(request, now=5000.0))


class PddControllerCapabilityTests(unittest.TestCase):
    def test_capability_reports_observe_and_send_for_pinduoduo_session(self):
        record = {"session_id": "conv", "platform": "pinduoduo",
                  "shop_id": "shop-actual-1", "user_id": "operator-actual-1"}
        # capability() is pure profile logic; bypass QObject init to avoid Qt.
        controller = NativeAutoReplyController.__new__(NativeAutoReplyController)
        controller.host = SimpleNamespace(registry={"conv": record})
        controller.core = SimpleNamespace()  # No bounded-pilot overlay in this fixture.
        controller.profiles = {}
        controller.profile_provider = None
        controller._disposed = False
        cap = controller.capability("conv")
        self.assertEqual(cap["mode"], "send")
        self.assertTrue(cap["can_observe"])
        self.assertTrue(cap["can_send"])

    def test_capability_still_read_only_for_douyin(self):
        record = {"session_id": "d", "platform": "douyin"}
        controller = NativeAutoReplyController.__new__(NativeAutoReplyController)
        controller.host = SimpleNamespace(registry={"d": record})
        controller.core = SimpleNamespace()  # No bounded-pilot overlay in this fixture.
        controller.profiles = {}
        controller.profile_provider = None
        controller._disposed = False
        cap = controller.capability("d")
        self.assertEqual(cap["mode"], "read_only")
        self.assertFalse(cap["can_send"])


@unittest.skipUnless(shutil.which("node"), "Node required for synthetic DOM")
class PddReaderHarnessTests(unittest.TestCase):
    HARNESS = r"""
const fs = require('fs');
const p = JSON.parse(fs.readFileSync(0, 'utf8'));
class El {
  constructor(tag){ this.tagName=tag; this.attrs={}; this.children={}; this.disabled=false;
    this.textContent=''; this.__vue__=null; }
  getAttribute(k){ return this.attrs[k] ?? null; }
  setAttribute(k,v){ this.attrs[k]=v; }
  querySelector(sel){ return (this.children[sel]||[])[0] || null; }
  querySelectorAll(sel){ return this.children[sel]||[]; }
  dispatchEvent(){ return true; }
  click(){ global.__clicks++; }
}
global.location={protocol:'https:',hostname:'mms.pinduoduo.com',port:'',pathname:'/chat-merchant/index.html'};
global.performance={timeOrigin:1234567};
global.window={global_mall_id:'shop-actual-1', uid:'operator-actual-1'};
global.__clicks=0;
const app=new El('DIV'); app.id='app';
const conv=new El('DIV'); conv.setAttribute('data-random','conv-3-unRead');
conv.className='chat-item-box active';
const ta=new El('TEXTAREA'); ta.value='';
const send=new El('DIV'); send.textContent='发送'; send.className='send-btn';
app.children['.chat-item-box']=[conv];
if(p.composer!==null){ta.value=p.composer;app.children['textarea#replyTextarea']=[ta];}
app.children['DIV.send-btn']=[send];
global.document={querySelector:sel=>sel==='#app'?app:app.querySelector(sel), querySelectorAll:sel=>app.querySelectorAll(sel)};
global.Event=class{constructor(t,o){this.type=t;}};
global.HTMLTextAreaElement=class{static get value(){return 'x';} set value(v){}};
const chatList=[{userInfo:{uid:'conv'}, lastMessage:{msg_id:'m1', type:0, from:{uid:'conv'}, content:'hi'}}];
if(p.loaded!==undefined)chatList[0].messageList=p.loaded;
if(p.last!==undefined&&p.last!==null)chatList[0].lastMessage=p.last;
app.__vue__={$store:{state:{chatList}}};
const result=eval(p.script);
process.stdout.write(JSON.stringify({result, clicks:global.__clicks, composer:ta.value}));
"""

    def run_harness(self, script, loaded=None, last=None, *, composer=""):
        proc = subprocess.run([shutil.which("node"), "-e", self.HARNESS],
            input=json.dumps({"script": script, "loaded": loaded, "last": last, "composer": composer}), text=True, encoding="utf-8",
            capture_output=True, timeout=10, check=True)
        return json.loads(proc.stdout)

    def test_snapshot_normalizes_without_replyable_when_composer_dirty(self):
        out = self.run_harness(build_snapshot_script("pinduoduo"))
        data = normalize_snapshot(out["result"], "pinduoduo")
        self.assertEqual(data["shop_id"], "shop-actual-1")
        self.assertEqual(data["identity"]["customer_id"], "conv")
        self.assertEqual(data["messages"][0]["message_id"], "m1")
        self.assertEqual(data["messages"][0]["direction"], "inbound")
        self.assertFalse(data["diagnostics"])
        self.assertEqual(data["baseline"]["model_message_ids"], ["m1"])

    def test_reader_distinguishes_missing_composer_from_existing_draft(self):
        for composer, code in ((None, "COMPOSER_UNAVAILABLE"), ("synthetic draft", "MANUAL_INPUT_PRESENT")):
            with self.subTest(code=code):
                out = self.run_harness(build_snapshot_script("pinduoduo"), composer=composer)
                data = normalize_snapshot(out["result"], "pinduoduo")
                self.assertEqual(out["clicks"], 0)
                self.assertFalse(data["replyable"])
                self.assertEqual(set(data["diagnostics"]) & {
                    "COMPOSER_UNAVAILABLE", "MANUAL_INPUT_PRESENT"}, {code})
                self.assertEqual(out["composer"], composer or "")

    def test_source_hint_preserves_question_but_not_newer_reply_or_unknown_card(self):
        question = dict(msg_id="100", type=0, content="fabric?",
            **{"from": {"uid": "conv", "role": "user"}, "to": {"uid": "shop-actual-1", "role": "mall_cs"}})
        hint = dict(question, msg_id="102", type=41, template_name="user_source", no_unreply_hint=1, is_aut=0)
        for variant in ("valid", "merchant", "unknown", "foreign", "missing", "duplicate"):
            with self.subTest(variant=variant):
                rows = [question, hint]
                if variant == "merchant": rows.insert(1, dict(msg_id="101", type=0, content="answered", **{
                    "from":{"uid":"shop-actual-1","mall_id":"shop-actual-1","role":"mall_cs"},"to":{"uid":"conv","role":"user"}}))
                if variant == "unknown": rows.insert(1, dict(question, msg_id="101", type=99))
                if variant == "foreign": rows.insert(0, dict(question, msg_id="99", to={"uid":"other","role":"mall_cs"}))
                if variant == "missing": rows = [question]
                if variant == "duplicate": rows.insert(0, question)
                out = self.run_harness(build_snapshot_script("pinduoduo"), rows, hint)
                data = normalize_snapshot(out["result"], "pinduoduo")
                self.assertEqual(data["replyable"], variant == "valid")
                self.assertEqual(out["clicks"], 0)
                if variant == "valid": self.assertEqual(data["latest_inbound"]["message_id"], "100")

    def test_hosting_warning_card_tail_recovers_buyer_complaint_below(self):
        """真机终局三（3926389128，2026-11-26 CDP 铁证）：t=8 售后托管/
        纠纷预警卡（content=「请尽快解决售后问题，避免平台介入退款」，
        from.role 伪装 user）压在买家真实诉求之上——与 hintRow 同构，
        回复锚点=卡下方最后买家消息（type 0|8 诉求文本），该会话必须
        可回复（用户标准：此类提示会话要理解回复/安慰，避免记入回复率）。"""
        question = dict(msg_id="100", type=0, content="fabric?",
            **{"from": {"uid": "conv", "role": "user"},
               "to": {"uid": "shop-actual-1", "role": "mall_cs"}})
        complaint = dict(question, msg_id="101", type=8, content="我要退货退款")
        warn = dict(question, msg_id="102", type=8,
                    template_name="aftersales_hosting_warning_card",
                    content="请尽快解决售后问题，避免平台介入退款")
        out = self.run_harness(build_snapshot_script("pinduoduo"),
                               [question, complaint, warn], warn)
        data = normalize_snapshot(out["result"], "pinduoduo")
        self.assertTrue(data["replyable"])
        self.assertFalse(data["diagnostics"])
        self.assertEqual(len(data["messages"]), 1)
        self.assertEqual(data["messages"][0]["message_id"], "101")
        self.assertEqual(data["messages"][0]["direction"], "inbound")
        self.assertEqual(data["latest_inbound"]["message_id"], "101")
        self.assertIn("101", data["baseline"]["model_message_ids"])
        # 卡下方无买家诉求（仅预警卡）：无业务尾可回复，维持不可回复语义
        out = self.run_harness(build_snapshot_script("pinduoduo"), [warn], warn)
        data = normalize_snapshot(out["result"], "pinduoduo")
        self.assertFalse(data["replyable"])

    def test_loaded_native_ids_are_scoped_and_trigger_remains_last(self):
        history=[{"msg_id":"old", "from":{"uid":"conv"}}, {"msg_id":"m1", "from":{"uid":"conv"}}]
        out=self.run_harness(build_snapshot_script("pinduoduo"),history)
        data=normalize_snapshot(out["result"],"pinduoduo")
        self.assertTrue(data["replyable"])
        self.assertEqual(data["baseline"]["model_message_ids"],["old","m1"])
        self.assertEqual(data["baseline"]["model_count"],2)
        self.assertEqual(data["baseline"]["tail_server_id"],"m1")
        history[0]["from"]["uid"]="different-buyer"
        out=self.run_harness(build_snapshot_script("pinduoduo"),history)
        self.assertFalse(normalize_snapshot(out["result"],"pinduoduo")["replyable"])


if __name__ == "__main__":
    unittest.main()
