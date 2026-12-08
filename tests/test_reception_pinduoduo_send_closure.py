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

from core.reception_dom import (DEFAULT_PROFILES, build_focus_snapshot_script,
    build_send_script, build_snapshot_script, normalize_snapshot, send_protocol, validate_profile)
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
if (Number.isSafeInteger(p.nowMs)) Date.now = () => p.nowMs;
class El {
  constructor(tag){ this.tagName=tag; this.attrs={}; this.children={}; this.disabled=false;
    this.textContent=''; this.__vue__=null; }
  getAttribute(k){ return this.attrs[k] ?? null; }
  getClientRects(){ return this.hidden ? [] : [{}]; }
  setAttribute(k,v){ this.attrs[k]=v; }
  querySelector(sel){ return (this.children[sel]||[])[0] || null; }
  querySelectorAll(sel){ return this.children[sel]||[]; }
  dispatchEvent(){ return true; }
  click(){ global.__clicks++; }
}
global.location={protocol:'https:',hostname:'mms.pinduoduo.com',port:'',pathname:'/chat-merchant/index.html'};
global.performance={timeOrigin:1234567};
global.window={global_mall_id:'shop-actual-1', uid:'operator-actual-1', addEventListener(){}, removeEventListener(){}};
global.__clicks=0;
let historyReads=0;
global.XMLHttpRequest=class{open(){historyReads++;}setRequestHeader(){}send(){this.status=503;}};
const app=new El('DIV'); app.id='app';
const conv=new El('DIV'); conv.setAttribute('data-random','conv-3-unRead');
conv.className='chat-item-box active';
const ta=new El('TEXTAREA'); ta.value='';
const send=new El('DIV'); send.textContent='发送'; send.className='send-btn';
app.children['.chat-item-box']=[conv];
if(p.otherActive){
 const other=new El('DIV'); other.className='chat-item-box active';
 other.setAttribute('data-random','other-3-reply');other.hidden=p.otherActive==='hidden';
 app.children['.chat-item-box'].unshift(other);
}
if(p.composer!==null){ta.value=p.composer;app.children['textarea#replyTextarea']=[ta];}
app.children['DIV.send-btn']=[send];
global.document={querySelector:sel=>sel==='#app'?app:app.querySelector(sel), querySelectorAll:sel=>app.querySelectorAll(sel)};
ta.focus=function(){ document.activeElement=this; };
global.Event=class{constructor(t,o){this.type=t;}};
global.HTMLTextAreaElement=class{set value(v){this.value=v;}};
const originalSetTimeout=global.setTimeout;
global.setTimeout=(callback,delay)=>originalSetTimeout(callback,delay).unref();
const chatList=[{userInfo:{uid:'conv'}, lastMessage:{msg_id:'m1', type:0, from:{uid:'conv'}, content:'hi'}}];
if(p.countdown!==null)chatList[0].unReplyTs=p.countdown;
if(p.loaded!==undefined)chatList[0].messageList=p.loaded;
if(p.last!==undefined&&p.last!==null)chatList[0].lastMessage=p.last;
if(p.dropNativeTail)delete chatList[0].lastMessage;
app.__vue__={$store:{state:{chatList}}};
if(p.historyProof)window.__duoduo_pdd_native_ingress_v1__={epoch:'1234567',histories:new Map([['conv',p.historyProof]])};
if(p.panel)window.__duoduo_pdd_native_ingress_v1__={...p.panel.state,
  panelCandidates:new Map([['conv',p.panel.ref]]),panelHistories:new Map([['conv',p.panel.held]])};
const result=eval(p.script);
process.stdout.write(JSON.stringify({result, clicks:global.__clicks, composer:ta.value, historyReads}));
"""

    def run_harness(self, script, loaded=None, last=None, *, composer="", other_active=None, drop_native_tail=False,
                    now_ms=None, countdown=None, history_proof=None, panel=None):
        proc = subprocess.run([shutil.which("node"), "-e", self.HARNESS],
            input=json.dumps({"script": script, "loaded": loaded, "last": last,
                              "composer": composer, "otherActive": other_active,
                              "dropNativeTail": drop_native_tail, "nowMs": now_ms, "countdown": countdown, "historyProof": history_proof, "panel": panel}), text=True, encoding="utf-8",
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

    def test_focus_snapshot_verifies_same_target_without_remote_product_history(self):
        focus = self.run_harness(build_focus_snapshot_script("pinduoduo"))
        generation = self.run_harness(build_snapshot_script("pinduoduo"))
        self.assertEqual(focus["historyReads"], 0)
        self.assertEqual(generation["historyReads"], 1)
        self.assertEqual(focus["result"], generation["result"])
        self.assertEqual((focus["clicks"], generation["clicks"]), (0, 0))

    def test_panel_answer_requires_the_exact_official_seller_exchange(self):
        customer = {"role": "user", "uid": "conv"}
        shop = {"role": "mall_cs", "mall_id": "shop-actual-1", "csid": "official-agent"}
        question = {"msg_id": "100", "type": 0, "content": "Synthetic question", "is_aut": 0,
                    "from": customer, "to": shop}
        answer = {"msg_id": "101", "pre_msg_id": "100", "type": 0, "content": "Synthetic answer",
                  "is_aut": 0, "manual_reply": 1, "from": shop, "to": customer}
        script = build_focus_snapshot_script("pinduoduo", pdd_panel_source="100")
        out = self.run_harness(script, loaded=[question, answer], last=answer)
        self.assertEqual(out["result"]["pdd_panel_answer"],
                         {"source_message_id": "100", "outgoing_message_id": "101"})
        self.assertFalse(out["result"]["replyable"])
        self.assertEqual((out["clicks"], out["historyReads"]), (0, 0))
        for name, rows, last in (
            ("unlinked", [question, answer], dict(answer, pre_msg_id="98")),
            ("automated", [question, dict(answer, is_aut=1)], dict(answer, is_aut=1)),
            ("duplicate", [question, question, answer], answer),
            ("different shop", [question, dict(answer, **{"from": dict(shop, mall_id="other")})], answer),
            ("notice", [question, dict(answer, is_system_hint=1)], dict(answer, is_system_hint=1)),
            ("newer buyer", [question, answer, dict(question, msg_id="102")], dict(question, msg_id="102")),
        ):
            with self.subTest(name=name):
                result = self.run_harness(script, loaded=rows, last=last)
                self.assertNotIn("pdd_panel_answer", result["result"])
                self.assertEqual((result["clicks"], result["historyReads"]), (0, 0))

    def test_exact_buyer_image_tail_is_focusable_and_send_guard_rejects_changed_media(self):
        image = {"msg_id": "123", "type": 1, "content": "https://chat-img.pddugc.com/synthetic.png",
                 "from": {"role": "user", "uid": "conv"},
                 "to": {"role": "mall_cs", "mall_id": "shop-actual-1"}}
        focus = build_focus_snapshot_script("pinduoduo")
        captured = self.run_harness(focus, loaded=[image], last=image)
        snapshot = normalize_snapshot(captured["result"], "pinduoduo")
        self.assertTrue(snapshot["replyable"])
        self.assertEqual(captured["historyReads"], 0)
        self.assertEqual(snapshot["latest_inbound"]["kind"], "image")
        self.assertEqual(snapshot["latest_inbound"]["text"], "[图片]")
        self.assertEqual(snapshot["baseline"]["latest_inbound_image_url"], image["content"])
        # This case isolates image drift, not elapsed process startup time.
        # Each Node process previously consumed part of the same 5s lease.
        with patch("core.reception_dom.time.time", return_value=100000.0):
            send = build_send_script("pinduoduo", snapshot, "请问想咨询什么？")
        prepared = self.run_harness(send, loaded=[image], last=image, now_ms=100000000)
        self.assertEqual(prepared["result"]["status"], "PREPARED_NATIVE_INPUT")
        changed = dict(image, content="https://chat-img.pddugc.com/different.png")
        rejected = self.run_harness(send, loaded=[changed], last=changed, now_ms=100000000)
        self.assertEqual(rejected["result"]["preflight_detail"], "PDD_SEND_TAIL_CHANGED")
        self.assertEqual(rejected["clicks"], 0)
        expired = self.run_harness(send, loaded=[changed], last=changed, now_ms=100005000)
        self.assertEqual(expired["result"]["diagnostics"], ["SEND_DISPATCH_LEASE_EXPIRED"])
        self.assertEqual((expired["clicks"], expired["composer"]), (0, ""))

        for loaded, last in (([image, image], image),
                             ([changed], image),
                             ([image], dict(image, to={"role": "mall_cs", "mall_id": "another-shop"})),
                             ([image], dict(image, content="https://example.com/photo.png")),
                             ([image], dict(image, manual_reply=1))):
            with self.subTest(last=last, loaded=loaded):
                self.assertFalse(self.run_harness(focus, loaded=loaded, last=last)["result"]["replyable"])

    def test_focus_reports_empty_native_history_without_claiming_an_existing_tail(self):
        script = build_focus_snapshot_script("pinduoduo")
        missing = self.run_harness(script, loaded=[], drop_native_tail=True)
        self.assertIn("CONVERSATION_NATIVE_HISTORY_EMPTY", missing["result"]["diagnostics"])
        self.assertEqual(missing["result"]["identity"]["customer_id"], "conv")
        self.assertFalse(missing["result"]["replyable"])
        self.assertIsNone(missing["result"]["latest_message"])
        existing = self.run_harness(script, loaded=[{"msg_id": "13"}], drop_native_tail=True)
        self.assertNotIn("CONVERSATION_NATIVE_HISTORY_EMPTY", existing["result"]["diagnostics"])

    def test_system_tail_preserves_visible_selection_without_admitting_a_reply(self):
        hint = {"msg_id": "123", "type": 31, "no_unreply_hint": 1, "content": "synthetic hint",
                "from": {"uid": "conv", "role": "user"}, "to": {"uid": "shop-actual-1", "role": "mall_cs"}}
        script = build_snapshot_script("pinduoduo")
        result = self.run_harness(script, [hint], hint, other_active="hidden")
        visible = normalize_snapshot(result["result"], "pinduoduo")
        self.assertEqual(visible["identity"]["customer_id"], "conv")
        self.assertIsNone(visible["latest_inbound"])
        self.assertFalse(visible["replyable"])
        self.assertEqual(result["historyReads"], 0)
        self.assertIn("LATEST_MESSAGE_NOT_UNREPLIED_BUYER_TEXT", visible["diagnostics"])
        ambiguous = normalize_snapshot(self.run_harness(script, other_active="visible")["result"], "pinduoduo")
        self.assertFalse(ambiguous["identity"]["customer_id"])
        self.assertFalse(ambiguous["replyable"])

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

    def test_linked_source_hint_keeps_older_local_seller_echo_only_as_an_id(self):
        question = {"msg_id": "100", "type": 0, "content": "synthetic question",
                    "from": {"uid": "conv", "role": "user"},
                    "to": {"uid": "shop-actual-1", "role": "mall_cs"}}
        hint = dict(question, msg_id="102", pre_msg_id="100", type=41,
                    template_name="user_source", no_unreply_hint=1)
        for variant in ("valid", "newer", "unlinked", "wrong_link", "inconsistent_copy", "absent_csid",
                        "foreign_shop", "foreign_buyer", "duplicate", "other_hint", "silent"):
            with self.subTest(variant=variant):
                seller = {"role": "mall_cs", "csid": "synthetic-operator-label"}
                recipient = {"role": "user", "uid": "conv"}
                echo = {"msg_id": "99", "type": 0, "content": "opaque local seller body",
                        "from": seller, "to": recipient, "is_aut": 0}
                tip = dict(hint)
                if variant == "newer":
                    echo["msg_id"] = "101"
                elif variant == "unlinked":
                    tip.pop("pre_msg_id")
                elif variant == "wrong_link":
                    tip["pre_msg_id"] = "101"
                elif variant == "absent_csid":
                    seller.pop("csid")
                elif variant == "foreign_shop":
                    seller["mall_id"] = "other"
                elif variant == "foreign_buyer":
                    recipient["uid"] = "other"
                elif variant == "duplicate":
                    echo["msg_id"] = question["msg_id"]
                elif variant == "other_hint":
                    tip.update(type=31, template_name="merchant_robot_system_hint_to_merchant_alone_text",
                               is_aut=0)
                elif variant == "silent":
                    echo["conv_silent"] = True
                loaded_tip = dict(tip, pre_msg_id="98") if variant == "inconsistent_copy" else tip
                out = self.run_harness(build_focus_snapshot_script("pinduoduo"), [loaded_tip, echo, question], tip)
                data = normalize_snapshot(out["result"], "pinduoduo")
                self.assertEqual(data["replyable"], variant == "valid")
                self.assertEqual((out["clicks"], out["historyReads"]), (0, 0))
                if variant == "valid":
                    self.assertEqual(data["latest_inbound"]["message_id"], "100")
                    self.assertIn("99", data["baseline"]["model_message_ids"])
                    self.assertNotIn("opaque local seller body", json.dumps(out["result"]))

    def test_merchant_robot_and_payment_notices_preserve_only_an_unanswered_question(self):
        question = {"msg_id": "100", "type": 0, "content": "synthetic question",
                    "from": {"uid": "conv", "role": "user"},
                    "to": {"uid": "shop-actual-1", "role": "mall_cs"}}
        for variant in ("valid", "text_notice", "manual", "unknown_payment", "locked_middle", "locked_native", "new_answer"):
            with self.subTest(variant=variant):
                payment = {
                    "msg_id": "103", "type": 31, "no_unreply_hint": 1, "is_aut": 0,
                    "content": "为保障您的购物权益和资金安全，请联系商家客服使用小额打款或小额收款。请勿在其他平台与商家进行资金往来！",
                    "info": {"version": 1, "mall_item_content": [{"type": "menu_item"}]},
                    "from": {"uid": "shop-actual-1", "mall_id": "shop-actual-1", "role": "mall_cs"},
                    "to": {"uid": "conv", "role": "user"},
                }
                origin = dict(question, msg_id="104", type=41, template_name="user_source", no_unreply_hint=1)
                robot = dict(question, msg_id="105", type=31, no_unreply_hint=1, is_aut=0,
                             template_name="merchant_robot_system_hint_to_merchant_button_middle")
                native = robot
                rows = [question, payment, origin, robot]
                if variant == "text_notice":
                    robot["template_name"] = "merchant_robot_system_hint_to_merchant_alone_text"
                    robot.pop("is_aut")
                elif variant == "manual":
                    payment["manual_reply"] = 1
                elif variant == "unknown_payment":
                    payment["info"]["version"] = 2
                elif variant == "locked_middle":
                    payment["conv_silent"] = True
                elif variant == "locked_native":
                    native = dict(robot, conv_silent=True)
                elif variant == "new_answer":
                    rows.insert(1, dict(payment, msg_id="101", type=0, content="synthetic merchant reply"))
                result = self.run_harness(build_focus_snapshot_script("pinduoduo"), rows, native)
                data = normalize_snapshot(result["result"], "pinduoduo")
                self.assertEqual(result["clicks"], 0)
                self.assertEqual(data["replyable"], variant in ("valid", "text_notice"))
                if variant in ("valid", "text_notice"):
                    self.assertEqual(data["latest_inbound"]["message_id"], "100")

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

    def test_merchant_faq_tip_snapshot_and_send_keep_the_original_buyer_message(self):
        question = {"msg_id": "100", "type": 0, "is_aut": 0, "content": "synthetic buyer question",
                    "from": {"role": "user", "uid": "conv"}, "to": {"role": "mall_cs", "uid": "shop-actual-1"}}
        tip = dict(question, msg_id="103", type=31, template_name="guide_merchant_tips",
                   pre_msg_id="100", no_unreply_hint=1, content="您好像还没有配置消费者问到的常见问题回答，为了提升您的接待效率、减少顾客流失，建议您尽快完善此配置 立即配置",
                   info={"version": 1, "mall_item_content": [{"type": "text"}, {"type": "menu_item"}]})
        rows = [question, tip]
        focus = build_focus_snapshot_script("pinduoduo")
        snap = normalize_snapshot(self.run_harness(focus, rows, tip, countdown="500")["result"], "pinduoduo")
        self.assertTrue(snap["replyable"])
        self.assertEqual((snap["latest_inbound"]["message_id"], snap["latest_inbound"]["text"]),
                         ("100", question["content"]))
        with patch("core.reception_dom.time.time", return_value=100000.0):
            send = build_send_script("pinduoduo", snap, "synthetic answer")
        seller = {"msg_id": "104", "type": 0, "content": "already replied",
                  "from": question["to"], "to": question["from"]}
        for current, latest, countdown, draft, eligible in (
                (rows, tip, "500", "", True),
                (rows, tip, "0", "", False),
                (rows, tip, "500", "saved draft", False),
                (rows, dict(tip, pre_msg_id="99"), "500", "", False),
                (rows, dict(tip, info={"version": 1, "mall_item_content": []}), "500", "", False),
                ([*rows, seller], seller, "0", "", False)):
            with self.subTest(latest=latest["msg_id"], countdown=countdown, draft=draft, eligible=eligible):
                got = self.run_harness(send, current, latest, countdown=countdown, composer=draft, now_ms=100000000)
                self.assertEqual(got["result"]["status"] == "PREPARED_NATIVE_INPUT", eligible)
                self.assertEqual(got["clicks"], 0)
                if not eligible:
                    self.assertEqual(got["composer"], draft)

    def test_faq_guide_over_goods_entry_requires_matching_official_and_local_rows(self):
        now = 1700000000000
        customer, shop = {"role": "user", "uid": "conv"}, {"role": "mall_cs", "uid": "shop-actual-1"}
        question = {"msg_id": "100", "type": 0, "from": customer, "to": shop, "content": "synthetic question"}
        entry = dict(question, msg_id="101", pre_msg_id="100", type=41, no_unreply_hint=1,
                     template_name="user_source", content="商品详情来源")
        tip = dict(question, msg_id="103", pre_msg_id="101", type=31, no_unreply_hint=1,
                   template_name="guide_merchant_tips", info={"version": 1, "mall_item_content": [
                       {"type": "text"}, {"type": "menu_item"}]},
                   content="您好像还没有配置消费者问到的常见问题回答，为了提升您的接待效率、减少顾客流失，建议您尽快完善此配置 立即配置")
        ref = {"buyer": "conv", "mid": "103", "content": tip["content"], "noticeSource": "101"}
        proof = {"shop": "shop-actual-1", "operator": "operator-actual-1", "question": dict(question, is_aut=0),
                 "guideSourceId": "101"}
        state = {"epoch": "1234567", "disconnected": False, "panelCheckedAt": now}
        full = [question, entry, tip]
        cases = [
            ("full", full, proof, state, True), ("thin", [tip], proof, state, True),
            ("entry only", [entry, tip], proof, state, True),
            ("wrong card link", [question, dict(entry, pre_msg_id="99"), tip], proof, state, False),
            ("wrong shop", [question, dict(entry, to={**shop, "uid": "other"}), tip], proof, state, False),
            ("muted card", [question, dict(entry, conv_silent=True), tip], proof, state, False),
            ("human", [question, dict(entry, manual_reply=1), tip], proof, state, False),
            ("question changed", [dict(question, content="another question"), entry, tip], proof, state, False),
            ("wrong proof", full, {**proof, "guideSourceId": "102"}, state, False),
            ("stale panel", full, proof, {**state, "panelCheckedAt": now - 26001}, False),
        ]
        for name, rows, covered, panel_state, eligible in cases:
            with self.subTest(name=name):
                held = dict(ref, verified=True, checkedAt=now, anchor="100", coveredQuestion=covered)
                panel = {"state": panel_state, "ref": ref, "held": held}
                focus = self.run_harness(build_focus_snapshot_script("pinduoduo"), rows, tip, countdown="0",
                                         panel=panel, now_ms=now)["result"]
                self.assertEqual(focus["replyable"], eligible)
                if eligible:
                    self.assertEqual(focus["latest_inbound"]["message_id"], "100")
                    with patch("core.reception_dom.time.time", return_value=now / 1000):
                        send = build_send_script("pinduoduo", focus, "synthetic answer")
                    self.assertEqual(self.run_harness(send, rows, tip, countdown="0", panel=panel,
                                                      now_ms=now)["result"]["status"], "PREPARED_NATIVE_INPUT")

    def test_shipping_ticket_handoff_requires_fresh_matching_history_up_to_send(self):
        from tests.test_reception_pinduoduo_native_ingress import shipping_handoff_rows
        now = 1700000000000
        buyer, shop = {"role": "user", "uid": "conv"}, {"role": "mall_cs", "uid": "shop-actual-1"}
        original = {"msg_id": "100", "type": 0, "is_aut": 0, "from": buyer, "to": shop, "content": "什么时候发货"}
        ship, ticket, robot, _ = shipping_handoff_rows(original, "101", "102", "103")
        ref = {"buyer": "conv", "mid": "103", "content": ship["content"], "noticeSource": "102"}
        proof = {"shop": shop["uid"], "operator": "operator-actual-1", "question": original,
                 "shippingMerchantText": ship["info"]["mall_content"], "noticeIds": ["103", "102", "101"]}
        visible = [{k: v for k, v in row.items() if k != "is_aut"} for row in (original, robot, ticket)] + [ship]
        for case in ("full", "tip_only", "partial", "wrong_link", "wrong_shop", "different_text",
                     "wrong_order", "late_reply", "stale", "manual", "draft", "foreign_proof",
                     "slow_full", "slow_missing_wait", "slow_partial", "slow_broken_link",
                     "slow_duplicate", "slow_human", "history_expired", "panel_expired"):
            with self.subTest(case=case):
                rows = list(visible)
                current, draft = ship, ""
                checked, history_checked, wait, covered = now, now, "1000", dict(proof)
                if case.startswith("slow_") or case in {"history_expired", "panel_expired"}:
                    rows = [original, robot, ticket, ship]
                    checked, history_checked = now - 33000, now - 77000
                    if case == "slow_missing_wait": wait = "0"
                    elif case == "slow_partial": rows = [ticket, ship]
                    elif case == "slow_broken_link": rows[2] = dict(ticket, pre_msg_id="99")
                    elif case == "slow_duplicate": rows.insert(1, robot)
                    elif case == "slow_human": rows[1] = dict(robot, manual_reply=1)
                    elif case == "history_expired": history_checked = now - 120001
                    elif case == "panel_expired": checked = now - 120001
                if case == "tip_only": rows = [ship]
                elif case == "partial": rows = [visible[2], ship]
                elif case == "wrong_link": rows[2] = dict(ticket, pre_msg_id="99")
                elif case == "wrong_shop": rows[1] = dict(robot, to={**shop, "uid": "other"})
                elif case == "different_text": rows[0] = dict(original, content="不同的问题")
                elif case == "wrong_order": covered["noticeIds"] = ["103", "101", "102"]
                elif case == "late_reply":
                    current = dict(original, msg_id="104", **{"from": shop, "to": buyer})
                    rows.append(current)
                elif case == "stale": checked = now - 26001
                elif case == "manual": rows[2] = dict(ticket, manual_reply=1)
                elif case == "draft": draft = "客服正在输入"
                elif case == "foreign_proof": covered["shop"] = "other"
                panel = {"state": {"epoch": "1234567", "disconnected": False, "panelCheckedAt": checked},
                         "ref": ref, "held": dict(ref, verified=True, checkedAt=history_checked, anchor="100", coveredQuestion=covered)}
                focus = self.run_harness(build_focus_snapshot_script("pinduoduo"), rows, current,
                                         countdown=wait, composer=draft, panel=panel, now_ms=now)["result"]
                eligible = case in {"full", "tip_only", "partial", "slow_full"}
                self.assertEqual(focus["replyable"], eligible, focus["diagnostics"])
                if eligible:
                    self.assertEqual(focus["latest_inbound"]["message_id"], "100")
                    self.assertEqual(set(focus["baseline"]["model_message_ids"]), {"100", "101", "102", "103"})
                    with patch("core.reception_dom.time.time", return_value=now / 1000):
                        send = build_send_script("pinduoduo", focus, "我帮您查看物流进度")
                    prepared = self.run_harness(send, rows, current, countdown=wait, panel=panel, now_ms=now)
                    self.assertEqual(prepared["result"]["status"], "PREPARED_NATIVE_INPUT")
                    self.assertEqual(prepared["clicks"], 0)

    def test_pending_reminder_rechecks_both_the_thin_and_hydrated_buyer_list(self):
        now = 100000000
        question = {"msg_id": "100", "type": 0, "is_aut": 0, "content": "关于衣服的咨询",
                    "from": {"role": "user", "uid": "conv"},
                    "to": {"role": "mall_cs", "uid": "shop-actual-1"}}
        tip = dict(question, msg_id="103", pre_msg_id="100", type=31, no_unreply_hint=1,
                   template_name="remind_customer_service_mall", content="消费者催促您，请尽快回复！",
                   info={"version": 1, "mall_item_content": [{"type": "text"}]})
        ref = {"buyer": "conv", "mid": "100", "content": question["content"]}
        proof = {"shop": "shop-actual-1", "operator": "operator-actual-1", "question": question,
                 "reminderNoticeId": "103"}
        state = {"epoch": "1234567", "disconnected": False, "panelCheckedAt": now}
        seller = dict(question, msg_id="104", **{"from": question["to"], "to": question["from"]})
        for name, rows, countdown, history, stamp, expected in (
                ("thin", [question], "500", proof, now, True),
                ("hydrated", [question, tip], "500", proof, now, True),
                ("timer cleared", [question], "0", proof, now, False),
                ("merchant after buyer", [question, seller], "500", proof, now, False),
                ("tip changed", [question, dict(tip, pre_msg_id="99")], "500", proof, now, False),
                ("foreign operator", [question], "500", {**proof, "operator": "other"}, now, False),
                ("changed buyer text", [dict(question, content="其他问题")], "500", proof, now, False),
                ("stale panel", [question], "500", proof, now - 26001, False)):
            with self.subTest(name=name):
                held = dict(ref, checkedAt=now, verified=True, anchor="100", coveredQuestion=history)
                panel = {"state": {**state, "panelCheckedAt": stamp}, "ref": ref, "held": held}
                focus = self.run_harness(build_focus_snapshot_script("pinduoduo"), rows, question,
                                         now_ms=now, countdown=countdown, panel=panel)
                data = normalize_snapshot(focus["result"], "pinduoduo")
                self.assertEqual(data["replyable"], expected)
                if expected:
                    self.assertEqual(data["latest_inbound"]["message_id"], "100")
                    with patch("core.reception_dom.time.time", return_value=100000.0):
                        send = build_send_script("pinduoduo", data, "synthetic answer")
                    got = self.run_harness(send, rows, question, now_ms=now, countdown=countdown, panel=panel)
                    self.assertEqual(got["result"]["status"], "PREPARED_NATIVE_INPUT")
                    self.assertEqual(got["clicks"], 0)

    def test_reminder_goods_entry_is_scoped_during_focus_and_native_preparation(self):
        now = 100000000
        question = {"msg_id": "100", "type": 0, "is_aut": 0, "content": "商品问题",
                    "from": {"role": "user", "uid": "conv"}, "to": {"role": "mall_cs", "uid": "shop-actual-1"}}
        entry = dict(question, msg_id="101", type=41, pre_msg_id="100",
                     template_name="user_source", no_unreply_hint=1, content="来自商品详情页")
        tip = dict(question, msg_id="103", type=31, pre_msg_id="101", no_unreply_hint=1,
                   template_name="remind_customer_service_mall", content="消费者催促您，请尽快回复！",
                   info={"version": 1, "mall_item_content": [{"type": "text"}]})
        proof = {"shop": "shop-actual-1", "operator": "operator-actual-1", "question": question,
                 "reminderNoticeId": "103", "reminderSourceId": "101"}
        ref = {"buyer": "conv", "mid": "100", "content": question["content"]}
        def panel(history):
            return {"state": {"epoch": "1234567", "disconnected": False, "panelCheckedAt": now},
                    "ref": ref, "held": dict(ref, checkedAt=now, verified=True, anchor="100", coveredQuestion=history)}

        complete = [question, entry, tip]
        projected = [{key: value for key, value in row.items() if key != "is_aut"} for row in complete]
        native = {"mid": "100", "noticeId": "103", "reminderSourceId": "101", "content": question["content"],
                  "checkedAt": now, "verified": True, "goodsContext": {"shop": "shop-actual-1", "operator": "operator-actual-1", "gid": ""}}
        seller = dict(question, msg_id="104", **{"from": question["to"], "to": question["from"]})
        for name, rows, projection, history, wait, allowed in (
                ("thin", [question], question, proof, "500", True),
                ("missing local flags with official panel proof", projected, projected[-1], proof, "500", True),
                ("partly loaded missing flags", projected[:2], projected[0], proof, "500", True),
                ("missing local flags with official live history", projected, projected[-1], "native", "500", True),
                ("missing local flags without official proof", projected, projected[-1], None, "500", False),
                ("missing local flags with different notice", projected, projected[-1], {**proof, "reminderNoticeId": "104"}, "500", False),
                ("missing local flags with stale history", projected, projected[-1], "stale", "500", False),
                ("entry loaded", [question, entry], question, proof, "500", True),
                ("full", complete, question, proof, "500", True),
                ("projected notice", complete, tip, None, "500", True),
                ("newer seller", complete + [seller], question, proof, "500", False),
                ("changed entry", complete, question, {**proof, "reminderSourceId": "102"}, "500", False),
                ("no pending timer", complete, tip, None, "0", False),
                ("broken chain", [question, dict(entry, pre_msg_id="99"), tip], tip, None, "500", False),
                ("other store", [question, dict(entry, to={**entry["to"], "uid": "other"}), tip], tip, None, "500", False),
                ("silent", [question, dict(entry, conv_silent=True), tip], tip, None, "500", False)):
            with self.subTest(name=name):
                kwargs = {"countdown": wait, "now_ms": now, "panel": panel(history) if isinstance(history, dict) else None}
                if history in ("native", "stale"):
                    kwargs["history_proof"] = native if history == "native" else {**native, "checkedAt": now - 30001}
                focus = normalize_snapshot(self.run_harness(build_focus_snapshot_script("pinduoduo"),
                                                            rows, projection, **kwargs)["result"], "pinduoduo")
                self.assertEqual(focus["replyable"], allowed)
                if allowed:
                    self.assertEqual(focus["latest_inbound"]["message_id"], question["msg_id"])
                    with patch("core.reception_dom.time.time", return_value=now / 1000):
                        send = build_send_script("pinduoduo", focus, "收到，我帮您查看")
                    prepared = self.run_harness(send, rows, projection, **kwargs)
                    self.assertEqual(prepared["result"]["status"], "PREPARED_NATIVE_INPUT")
                    self.assertEqual(prepared["clicks"], 0)

    def test_customer_reminder_focus_and_send_use_buyer_text_until_the_wait_ends(self):
        question = {"msg_id": "100", "type": 0, "content": "synthetic consultation",
                    "from": {"role": "user", "uid": "conv"}, "to": {"role": "mall_cs", "uid": "shop-actual-1"}}
        tip = dict(question, msg_id="103", pre_msg_id="100", type=31, template_name="remind_customer_service_mall",
                   no_unreply_hint=1, content="消费者催促您，请尽快回复！\n",
                   info={"version": 1, "mall_item_content": [{"type": "text"}]})
        rows = [question, tip]
        focus = build_focus_snapshot_script("pinduoduo")
        snap = normalize_snapshot(self.run_harness(focus, rows, tip, countdown="500")["result"], "pinduoduo")
        self.assertTrue(snap["replyable"])
        self.assertEqual((snap["latest_inbound"]["message_id"], snap["latest_inbound"]["text"]),
                         ("100", question["content"]))
        with patch("core.reception_dom.time.time", return_value=100000.0):
            send = build_send_script("pinduoduo", snap, "synthetic answer")
        for current, last, wait, allowed in (
                (rows, tip, "500", True), (rows, tip, "0", False),
                ([dict(question, is_aut=1), tip], tip, "500", False),
                (rows, dict(tip, template_name="unknown_notice"), "500", False)):
            with self.subTest(wait=wait, allowed=allowed, tip=last["template_name"]):
                result = self.run_harness(send, current, last, countdown=wait, now_ms=100000000)
                self.assertEqual(result["result"]["status"] == "PREPARED_NATIVE_INPUT", allowed)
                self.assertEqual(result["clicks"], 0)

    def test_intervention_notice_focus_and_dispatch_use_the_linked_buyer_text(self):
        question = dict(msg_id="100", type=0, is_aut=0, content="synthetic question",
                        **{"from": {"uid": "conv", "role": "user"},
                           "to": {"uid": "shop-actual-1", "role": "mall_cs"}})
        notice = dict(question, msg_id="103", type=64, template_name="mall_no_reply_no_silence_v2",
                      no_unreply_hint=1, pre_msg_id="100",
                      content="识别到您未解决消费者的问题，平台已介入为消费者提供售后方案")
        focus = build_focus_snapshot_script("pinduoduo")
        rows = [question, notice]
        snapshot = normalize_snapshot(self.run_harness(focus, rows, notice, countdown="500")["result"], "pinduoduo")
        self.assertTrue(snapshot["replyable"])
        self.assertEqual((snapshot["latest_inbound"]["message_id"], snapshot["latest_inbound"]["text"]),
                         ("100", "synthetic question"))
        self.assertEqual(set(snapshot["baseline"]["model_message_ids"]), {"100", "103"})
        with patch("core.reception_dom.time.time", return_value=100000.0):
            send = build_send_script("pinduoduo", snapshot, "synthetic answer")
        result = self.run_harness(send, rows, notice, countdown="500", now_ms=100000000)
        self.assertEqual(result["result"]["status"], "PREPARED_NATIVE_INPUT")
        # The acquired product may be outside the selected page's loaded rows.
        proof = {"verified": True, "mid": "100", "noticeId": "103", "content": question["content"],
                 "checkedAt": 100000000,
                 "goodsContext": {"gid": "98765", "shop": "shop-actual-1", "operator": "operator-actual-1"}}
        plain = build_snapshot_script("pinduoduo")
        for change, goods_id, reads in (({}, "98765", 0),
                ({"goodsContext": dict(proof["goodsContext"], gid="")}, "", 0),
                ({"mid": "98"}, "", 1), ({"checkedAt": 99800000}, "", 1),
                ({"goodsContext": dict(proof["goodsContext"], shop="other")}, "", 1)):
            got = self.run_harness(plain, rows, notice, countdown="500", now_ms=100000000,
                                   history_proof=dict(proof, **change))
            self.assertEqual((got["result"]["goods_id"], got["historyReads"]), (goods_id, reads))
        for loaded, tip, countdown, composer in (
            (rows, notice, "0", ""), (rows, notice, "500", "manual draft"),
            (rows, dict(notice, pre_msg_id="11"), "500", ""),
            (rows, dict(notice, content="changed"), "500", ""),
            ([question, dict(question, msg_id="102"), notice], notice, "500", ""),
            ([dict(question, conv_silent=True), notice], notice, "500", ""),
            ([dict(question, to={"role": "mall_cs", "uid": "other"}), notice], notice, "500", ""),
        ):
            with self.subTest(tip=tip, countdown=countdown, composer=composer, loaded=loaded):
                rejected = self.run_harness(send, loaded, tip, countdown=countdown, composer=composer, now_ms=100000000)
                self.assertNotEqual(rejected["result"]["status"], "PREPARED_NATIVE_INPUT")
                self.assertEqual((rejected["clicks"], rejected["composer"]), (0, composer))

    def test_repeat_answer_preserves_previous_robot_text_and_binds_dispatch_to_notice(self):
        buyer = {"uid": "conv", "role": "user"}
        merchant = {"mall_id": "shop-actual-1", "role": "mall_cs"}
        question = {"msg_id": "100", "type": 0, "from": buyer, "to": merchant, "content": "有什么尺码？"}
        notice = dict(question, msg_id="103", type=31, template_name="mall_robot_same_answer",
                      no_unreply_hint=1, pre_msg_id="100", content="机器人反复出现相同的答案内容，请人工检查并跟进")
        prior = {"msg_id": "99", "type": 0, "from": merchant, "to": buyer,
                 "content": "旧答复", "template_name": "mall_robot_text_msg", "manual_reply": 1, "is_aut": 0}
        rows = [prior, question, notice]
        focus = build_focus_snapshot_script("pinduoduo")
        snapshot = normalize_snapshot(self.run_harness(focus, rows, notice, countdown="1000")["result"], "pinduoduo")
        self.assertTrue(snapshot["replyable"])
        self.assertEqual(snapshot["baseline"]["repeat_answer_notice_id"], "103")
        self.assertEqual(snapshot["latest_inbound"]["message_id"], "100")
        self.assertEqual([row['text'] for row in snapshot['history']], ['旧答复'])
        with patch("core.reception_dom.time.time", return_value=100000.0):
            send = build_send_script("pinduoduo", snapshot, "有几个尺码可选")
        got = self.run_harness(send, rows, notice, countdown="1000", now_ms=100000000)
        self.assertEqual(got["result"]["status"], "PREPARED_NATIVE_INPUT")
        changed = [dict(prior, content="被更新的旧答复"), question, notice]
        got = self.run_harness(send, changed, notice, countdown="1000", now_ms=100000000)
        self.assertEqual(got["result"]["status"], "BLOCKED")
        self.assertEqual(got["composer"], "")
        for tail in [question, dict(notice, msg_id="104"), dict(notice, conv_silent=True)]:
            loaded = [prior, question] if tail is question else [prior, question, tail]
            got = self.run_harness(send, loaded, tail, countdown="1000", now_ms=100000000)
            self.assertEqual(got["result"]["status"], "BLOCKED")
            self.assertEqual(got["composer"], "")

    def test_robot_setup_notice_preserves_the_real_prior_reply_at_send_time(self):
        buyer = {"role": "user", "uid": "conv"}
        shop = {"role": "mall_cs", "uid": "shop-actual-1", "mall_id": "shop-actual-1"}
        prior = {"msg_id": "97", "type": 0, "from": shop, "to": buyer, "content": "旧机器人答复",
                 "template_name": "mall_robot_text_msg", "is_aut": 0, "manual_reply": 1}
        guide = dict(prior, msg_id="98", pre_msg_id="97", type=74, template_name="merchant_robot_open_guide_hint",
                     content="机器人接待设置", no_unreply_hint=1, info={"content": [{"type": "text"}]})
        guide.pop("manual_reply")
        question = {"msg_id": "100", "pre_msg_id": "98", "type": 0, "content": "尺码怎么选", "from": buyer, "to": shop, "is_aut": 0}
        tip = dict(question, msg_id="103", pre_msg_id="100", type=31, template_name="mall_robot_same_answer",
                   no_unreply_hint=1, content="机器人反复出现相同的答案内容，请人工检查并跟进")
        rows = [prior, guide, question, tip]
        focus = build_focus_snapshot_script("pinduoduo")
        data = normalize_snapshot(self.run_harness(focus, rows, tip, countdown="1000")["result"], "pinduoduo")
        self.assertTrue(data["replyable"])
        self.assertEqual(data["baseline"]["repeat_answer_notice_id"], "103")
        self.assertEqual([(v["message_id"], v["text"]) for v in data["history"]], [("97", prior["content"])])
        panel = {
            "state": {"epoch": "1234567", "disconnected": False, "panelCheckedAt": 100000000},
            "ref": {"buyer": "conv", "mid": "100", "content": question["content"]},
            "held": {"mid": "100", "verified": True, "checkedAt": 100000000, "anchor": "100",
                     "coveredQuestion": {"shop": "shop-actual-1", "operator": "operator-actual-1",
                                         "question": question, "repeatNoticeId": "103", "priorRobotId": "97",
                                         "priorRobotText": prior["content"]}}}
        for loaded, ready in (([question], False), (rows, True), ([dict(prior, content="different"), guide, question, tip], False)):
            with self.subTest(loaded=len(loaded)):
                out = self.run_harness(focus, loaded, question, countdown="1000", now_ms=100000000, panel=panel)
                actual = normalize_snapshot(out["result"], "pinduoduo")
                self.assertEqual(actual["replyable"], ready)
                if ready:
                    self.assertEqual(actual["baseline"]["repeat_answer_notice_id"], "103")
                    self.assertEqual(actual["history"][-1]["text"], prior["content"])
        with patch("core.reception_dom.time.time", return_value=100000):
            send = build_send_script("pinduoduo", data, "新的尺码答复")
        self.assertEqual(self.run_harness(send, rows, tip, countdown="1000", now_ms=100000000)["result"]["status"],
                         "PREPARED_NATIVE_INPUT")
        for edit in ({"pre_msg_id": "different"}, {"no_unreply_hint": 0}, {"conv_silent": True},
                     {"from": {**shop, "uid": "other"}}, {"info": {}}, {"template_name": "other"}):
            with self.subTest(edit=edit):
                result = self.run_harness(send, [prior, {**guide, **edit}, question, tip], tip,
                                          countdown="1000", now_ms=100000000)
                self.assertEqual(result["result"]["status"], "BLOCKED")

    def test_work_order_then_hosting_warning_stays_bound_to_the_pending_buyer_text(self):
        buyer = {"role": "user", "uid": "conv"}
        seller = {"role": "mall_cs", "uid": "shop-actual-1", "mall_id": "shop-actual-1"}
        question = {"msg_id": "100", "type": 0, "is_aut": 0, "content": "包裹里的尺码和订单不同",
                    "from": buyer, "to": seller}
        notice_text = "消费者反馈的订单问题，已为您创建为工单，请您及时跟进处理"
        todo = dict(question, msg_id="101", pre_msg_id="100", type=31, no_unreply_hint=1,
                    template_name="service_todo_system_hint", content=notice_text,
                    info={"version": 1, "mall_content": notice_text,
                          "mall_item_content": [{"type": "text", "text": "消费者反馈的订单问题，"},
                                                {"type": "menu_item"}]})
        alert = dict(question, msg_id="102", pre_msg_id="101", type=8,
                     template_name="aftersales_hosting_warning_card",
                     content="请尽快解决售后问题，避免平台介入退款",
                     info={"title": "售后提醒", "goods_info": {}, "text_list": [], "mbtn_list": []})
        rows = [question, todo, alert]
        focus = build_focus_snapshot_script("pinduoduo", pdd_panel_source="100")
        observed = self.run_harness(focus, rows, alert, countdown="500")
        snap = normalize_snapshot(observed["result"], "pinduoduo")
        self.assertTrue(snap["replyable"], snap["diagnostics"])
        self.assertEqual((snap["latest_inbound"]["message_id"], snap["latest_inbound"]["text"]),
                         ("100", question["content"]))
        self.assertEqual((observed["clicks"], observed["historyReads"]), (0, 0))
        with patch("core.reception_dom.time.time", return_value=100000.0):
            send = build_send_script("pinduoduo", snap, "我帮您核对尺码")
        answered = dict(question, msg_id="103", pre_msg_id="102",
                        content="已跟进", **{"from": seller, "to": buyer})
        for label, messages, tail, timer, draft, allowed in (
                ("exact", rows, alert, "500", "", True),
                ("answered", [*rows, answered], answered, "0", "", False),
                ("buyer-spoke-again", [*rows, dict(question, msg_id="103")], dict(question, msg_id="103"), "500", "", False),
                ("stale-tail", rows, dict(alert, pre_msg_id="100"), "500", "", False),
                ("wrong-shop", [question, dict(todo, to={**seller, "uid": "other"}), alert], alert, "500", "", False),
                ("missing-link", [question, dict(todo, pre_msg_id="99"), alert], alert, "500", "", False),
                ("duplicate-id", [question, question, todo, alert], alert, "500", "", False),
                ("unknown-notice", [question, dict(todo, template_name="unknown_ticket"), alert], alert, "500", "", False),
                ("manual-only", [question, dict(todo, manual_reply=1), alert], alert, "500", "", False),
                ("silent", [dict(question, conv_silent=True), todo, alert], alert, "500", "", False),
                ("no-timer", rows, alert, "0", "", False),
                ("operator-typing", rows, alert, "500", "人工草稿", False)):
            with self.subTest(case=label):
                out = self.run_harness(send, messages, tail, countdown=timer, composer=draft, now_ms=100000000)
                self.assertEqual(out["result"]["status"] == "PREPARED_NATIVE_INPUT", allowed)
                self.assertEqual((out["clicks"], out["composer"], out["historyReads"]),
                                 (0, "我帮您核对尺码" if allowed else draft, 0))

    def test_linked_mediation_notices_recover_only_the_original_buyer_question(self):
        def linked_rows():
            question = dict(msg_id="100", type=0, content="商品与描述不符怎么办",
                            **{"from": {"uid": "conv", "role": "user"},
                               "to": {"uid": "shop-actual-1", "role": "mall_cs"}})
            warning = dict(question, msg_id="101", type=8, template_name="dispute_warning",
                           pre_msg_id="100", content="纠纷预警", context={})
            mediation = dict(warning, msg_id="102", type=64, template_name="aftersale_mediate_process_chat_v2",
                             pre_msg_id="101", no_unreply_hint=1, content="[售后进度]")
            hosting = dict(warning, msg_id="103", template_name="no_aftersales_hosting_warning_card",
                           pre_msg_id="102", content="请尽快解决售后问题")
            return [question, warning, mediation, hosting]

        for variant in ("exact", "unknown_card", "broken_link", "wrong_shop", "silent",
                        "merchant_answer", "duplicate_id", "stale_native"):
            with self.subTest(variant=variant):
                rows = linked_rows()
                tip = rows[-1]
                if variant == "unknown_card":
                    rows[2]["template_name"] = "other_mediation_card"
                elif variant == "broken_link":
                    rows[2]["pre_msg_id"] = "100"
                elif variant == "wrong_shop":
                    rows[2]["to"] = {"uid": "another-shop", "role": "mall_cs"}
                elif variant == "silent":
                    rows[1]["conv_silent"] = True
                elif variant == "merchant_answer":
                    rows.insert(3, dict(msg_id="104", type=0, content="已经处理",
                                        **{"from": {"mall_id": "shop-actual-1", "role": "mall_cs"},
                                           "to": {"uid": "conv", "role": "user"}}))
                elif variant == "duplicate_id":
                    rows.insert(0, dict(rows[0]))
                elif variant == "stale_native":
                    tip = dict(tip, content="旧卡片")
                result = self.run_harness(build_focus_snapshot_script("pinduoduo"), rows, tip)
                data = normalize_snapshot(result["result"], "pinduoduo")
                self.assertEqual(result["clicks"], 0)
                self.assertEqual(data["replyable"], variant == "exact")
                if variant == "exact":
                    self.assertEqual(data["latest_inbound"]["message_id"], "100")
                    self.assertEqual(data["latest_inbound"]["text"], rows[0]["content"])
                    self.assertEqual(set(data["baseline"]["model_message_ids"]), {"100", "101", "102", "103"})

    def test_service_todo_tail_only_exposes_the_linked_buyer_question(self):
        question = {"msg_id": "100", "type": 0, "content": "synthetic question", "is_aut": 0,
                    "from": {"uid": "conv", "role": "user"},
                    "to": {"uid": "shop-actual-1", "role": "mall_cs"}}
        for variant in ("valid", "single_notice", "single_form", "single_answered", "older_silent", "unlinked", "unseen_tip", "new_answer", "silent", "wrong_account"):
            with self.subTest(variant=variant):
                robot = dict(question, msg_id="101", type=31, no_unreply_hint=1, pre_msg_id="100",
                             template_name="merchant_robot_system_hint_to_merchant_alone_text")
                second = dict(robot, msg_id="102", pre_msg_id="101", template_name="service_todo_system_hint")
                tip = dict(second, msg_id="105", pre_msg_id="102")
                rows = [question, robot, second, tip]
                if variant.startswith("single_"):
                    tip = second
                    rows = [question, robot, tip]
                    if variant == "single_form":
                        rows[0] = dict(question, type=64, template_name="apply_for_consultation_card_new")
                    elif variant == "single_answered":
                        tip = dict(question, msg_id="106", pre_msg_id=second["msg_id"],
                                   **{"from": second["to"], "to": second["from"]})
                        rows.append(tip)
                elif variant == "older_silent":
                    rows.insert(0, dict(robot, msg_id="99", conv_silent=True,
                                        template_name="mall_robot_man_intervention_and_restart"))
                elif variant == "unlinked":
                    second["pre_msg_id"] = "100"
                elif variant == "unseen_tip":
                    rows.pop()
                elif variant == "new_answer":
                    rows.insert(-1, {**question, "msg_id": "104", "content": "synthetic new reply",
                        "from": {"uid": "shop-actual-1", "mall_id": "shop-actual-1", "role": "mall_cs"},
                        "to": {"uid": "conv", "role": "user"}})
                elif variant == "silent":
                    robot["conv_silent"] = True
                elif variant == "wrong_account":
                    second["to"] = {"uid": "another-shop", "role": "mall_cs"}
                result = self.run_harness(build_focus_snapshot_script("pinduoduo"), rows, tip)
                data = normalize_snapshot(result["result"], "pinduoduo")
                self.assertEqual(data["replyable"], variant in ("valid", "single_notice", "older_silent"))
                self.assertEqual(result["clicks"], 0)
                if data["replyable"]:
                    self.assertEqual(data["latest_inbound"]["message_id"], "100")
                    self.assertIn(tip["msg_id"], data["baseline"]["model_message_ids"])

    def test_service_todo_projection_requires_fresh_official_proof_for_missing_flags(self):
        customer, shop = {"role": "user", "uid": "conv"}, {"role": "mall_cs", "uid": "shop-actual-1"}
        question = {"msg_id": "100", "type": 0, "content": "synthetic follow-up", "from": customer, "to": shop}
        robot = dict(question, msg_id="101", pre_msg_id="100", type=31, content="transfer", no_unreply_hint=1,
                     template_name="merchant_robot_system_hint_to_merchant_alone_text")
        tip = dict(robot, msg_id="102", pre_msg_id="101", content="service ticket", template_name="service_todo_system_hint")
        now = 1700000000000
        ref = {"buyer": "conv", "mid": "102", "content": tip["content"], "serviceTodo": True}
        proof = {"shop": "shop-actual-1", "operator": "operator-actual-1", "question": dict(question, is_aut=0),
                 "noticeIds": ["102", "101"]}
        held = dict(ref, verified=True, checkedAt=now, anchor="100", coveredQuestion=proof)
        script = build_focus_snapshot_script("pinduoduo")
        cases = [
            ("exact", {}, {}, {}, {}, {}),
            ("stale panel", {"panelCheckedAt": now - 26001}, {}, {}, {}, {}),
            ("stale history", {}, {}, {"checkedAt": now - 120001}, {}, {}),
            ("unverified", {}, {}, {"verified": False}, {}, {}),
            ("another page", {"epoch": "different"}, {}, {}, {}, {}),
            ("another buyer", {}, {"buyer": "other"}, {}, {}, {}),
            ("another agent", {}, {}, {}, {"operator": "different"}, {}),
            ("another shop", {}, {}, {}, {"shop": "different"}, {}),
            ("replaced handoff", {}, {}, {}, {"noticeIds": ["102", "99"]}, {}),
            ("different question", {}, {}, {}, {"question": dict(question, is_aut=0, content="new question")}, {}),
            ("positive automation", {}, {}, {}, {}, {"is_aut": 1}),
            ("null automation", {}, {}, {}, {}, {"is_aut": None}),
            ("actionable card", {}, {}, {}, {}, {"template_name": "user_goods_card"}),
        ]
        for name, state_edits, ref_edits, held_edits, proof_edits, local_edits in cases:
            with self.subTest(name=name):
                snapshot = {"epoch": "1234567", "disconnected": False, "panelCheckedAt": now, **state_edits}
                local_held = {**held, "coveredQuestion": {**proof, **proof_edits}, **held_edits}
                panel = {"state": snapshot, "ref": {**ref, **ref_edits}, "held": local_held}
                rows = [{**question, **local_edits}, robot, tip]
                out = self.run_harness(script, rows, tip, now_ms=now, countdown=now - 2000, panel=panel)
                actual = normalize_snapshot(out["result"], "pinduoduo")
                self.assertEqual(actual["replyable"], name == "exact")
                self.assertEqual(out["clicks"], 0)
                if actual["replyable"]:
                    self.assertEqual(actual["latest_inbound"]["message_id"], "100")
                    self.assertEqual(set(actual["baseline"]["model_message_ids"]), {"100", "101", "102"})
                    with patch("core.reception_dom.time.time", return_value=now / 1000):
                        send = build_send_script("pinduoduo", actual, "synthetic draft")
                    ready = self.run_harness(send, rows, tip, now_ms=now, countdown=now - 2000, panel=panel)
                    self.assertEqual(ready["result"]["status"], "PREPARED_NATIVE_INPUT")
                    merchant = dict(question, msg_id="103", pre_msg_id="102", content="already answered",
                                    **{"from": shop, "to": customer})
                    newer_buyer = dict(question, msg_id="104", pre_msg_id="102", content="new question")
                    for latest in (merchant, newer_buyer):
                        stale = self.run_harness(send, rows + [latest], latest, now_ms=now,
                                                 countdown=now - 2000, panel=panel)
                        self.assertEqual(stale["result"]["status"], "BLOCKED")
                        self.assertEqual((stale["clicks"], stale["composer"]), (0, ""))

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

    def test_text_history_excludes_foreign_shop_and_product_cards(self):
        buyer = {"uid": "conv", "role": "user"}
        seller = {"uid": "shop-actual-1", "role": "mall_cs"}
        earlier_question = {"msg_id": "96", "type": 0, "content": "synthetic prior question",
                            "from": buyer, "to": seller}
        valid_reply = {"msg_id": "97", "type": 0, "content": "synthetic prior reply",
                       "from": seller, "to": buyer}
        foreign_reply = {**valid_reply, "msg_id": "98", "content": "foreign shop reply",
                         "from": {**seller, "uid": "other-shop"}}
        wrong_destination = {**earlier_question, "msg_id": "99",
                             "to": {**seller, "mall_id": "other-shop"}}
        goods_card = {**earlier_question, "msg_id": "100", "template_name": "user_goods_card"}
        current = {**earlier_question, "msg_id": "101", "content": "synthetic latest question"}
        rows = [earlier_question, valid_reply, foreign_reply, wrong_destination, goods_card, current]
        result = self.run_harness(build_focus_snapshot_script("pinduoduo"), rows, current)
        frame = normalize_snapshot(result["result"], "pinduoduo")
        self.assertTrue(frame["replyable"])
        self.assertEqual([item["message_id"] for item in frame["history"]], ["96", "97"])
        self.assertEqual(frame["latest_inbound"]["message_id"], "101")
        self.assertEqual((result["clicks"], result["historyReads"]), (0, 0))


if __name__ == "__main__":
    unittest.main()
