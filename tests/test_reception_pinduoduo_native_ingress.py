"""Contract tests for the embedded-page Pinduoduo ingress reader.

Mirrors tests/test_reception_douyin_native_ingress.py: the reader is executed
in a Node sandbox with a mocked window/document and the returned contract is
asserted exactly (header keys, bool fields, statuses, event identity and
sequence rules, diagnostics whitelist, no private-string leakage).
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from pathlib import Path

from ui.reception_store_source import build_source_script

def shipping_delay_notice(question, notice_id):
    """The platform displays different text to the buyer and the merchant."""
    buyer_text = "已催促商家尽快发货，请您耐心等待"
    seller_text = "订单已发货延误，消费者催促尽快发货，请您尽快发出，若库存不足，建议您申请缺货。"
    shop = question["to"].get("uid") or question["to"]["mall_id"]
    return {"msg_id": notice_id, "pre_msg_id": question["msg_id"], "type": 31,
            "template_name": "delay_ship_3_d_urge_mall_b_c", "is_aut": 0, "no_unreply_hint": 1,
            "from": {"role": "mall_cs", "mall_id": shop, "uid": shop, "csid": "platform-sender"},
            "to": dict(question["from"]), "content": buyer_text,
            "info": {"version": 0, "mall_content": seller_text,
                     "item_content": [{"type": "text", "text": buyer_text}],
                     "mall_item_content": [{"type": "text", "text": seller_text}]}}


def shipping_handoff_rows(question, robot_id, ticket_id, shipping_id):
    robot_text = "机器人转接人工"
    robot = {"msg_id": robot_id, "pre_msg_id": question["msg_id"], "type": 31,
             "template_name": "merchant_robot_system_hint_to_merchant_alone_text",
             "from": dict(question["from"]), "to": dict(question["to"]), "is_aut": 0,
             "no_unreply_hint": 1, "content": robot_text,
             "info": {"version": 0, "mall_content": robot_text, "mall_complaint_ts": 1000}}
    ticket_text = "消费者反馈的订单问题，已为您创建为工单，请您及时跟进处理"
    ticket = dict(robot, msg_id=ticket_id, pre_msg_id=robot_id, template_name="service_todo_system_hint",
                  content=ticket_text, info={"version": 1, "mall_content": ticket_text,
                          "mall_item_content": [{"type": "text"}, {"type": "menu_item"}]})
    return [shipping_delay_notice(ticket, shipping_id), ticket, robot, question]


ROOT = Path(__file__).resolve().parents[1]
READER = ROOT / "core" / "reception_pinduoduo_native_ingress.js"

_HEADER = {
    "schema_version", "platform", "source", "delivery_contract", "action", "status",
    "owner_token", "document_epoch", "private_payload", "readonly", "text_exported",
    "can_send", "account_verified", "source_verified", "document_matches", "active",
    "subscription_installed", "handle_verified", "unsubscribe_called", "cleanup_verified",
    "start_acknowledged", "loaded_id_exclusion_verified", "loaded_id_count",
    "registration_cut", "last_sequence", "pending_count", "events", "diagnostics",
    "cleanup_reason",
}

# 2026-11-20 官方待回复面板同源轮询：poll 输出在基础 header 之上追加
# panel_* 字段由 Python store_source 侧投影与验证。
# preflight 不带 panel 字段。
_PANEL_POLL_EXTRA = {
    "panel_candidates", "panel_known", "panel_verified", "panel_busy", "panel_diag", "panel_coverage",
}
_BOOLS = {"private_payload", "readonly", "text_exported", "can_send", "account_verified",
          "source_verified", "document_matches", "active", "subscription_installed",
          "handle_verified", "unsubscribe_called", "cleanup_verified",
          "start_acknowledged", "loaded_id_exclusion_verified"}
_EVENT_KEYS = {"shop_id", "buyer_id", "conversation_id", "message_id", "seq",
              "official_pending"}
_STATUSES = {"READY", "STARTED", "ACTIVE", "STOPPED", "EXPIRED", "BLOCKED", "ERROR"}
_DIAG_PREFIX = "INGRESS_"
_TOKEN = "a" * 32

_HARNESS = r"""
const fs = require('fs');
const readerSrc = fs.readFileSync(process.argv[2], 'utf8');
const scenario = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));

function makeTextNode(text){ return { textContent: text }; }
function makeItem(random, text){
  return {
    nodeType: 1,
    _attrs: {'data-random': random},
    _text: text || '',
    getAttribute(k){ return Object.prototype.hasOwnProperty.call(this._attrs, k) ? this._attrs[k] : null; },
    querySelector(sel){
      if (sel === '.chat-message-content') return this._text !== null ? { textContent: this._text } : null;
      return null;
    },
  };
}
function makeList(items){ return { nodeType: 1, children: items, _items: items,
  querySelectorAll(sel){ return sel === '.chat-item-box' ? this._items : []; } }; }

const domGroups = (scenario.dom && scenario.dom.length) ? (Array.isArray(scenario.dom[0]) ? scenario.dom : [scenario.dom]) : [];
const lists = domGroups.map(group => makeList(group.map(it => makeItem(it.random, it.text || ''))));
function currentItems(){ return lists.reduce((acc, l) => acc.concat(l._items), []); }
let listsVisible = true;
let failObserveAt = 0;

const observers = [];
function MutationObserverStub(cb){ this.cb = cb; this.disconnected = false; this.targets = 0; observers.push(this); }
MutationObserverStub.prototype.observe = function(el, opts){
  if (++this.targets === failObserveAt) throw Error('simulated attach failure');
  this._opts = opts;
};
MutationObserverStub.prototype.disconnect = function(){ this.disconnected = true; };
MutationObserverStub.prototype.takeRecords = function(){ return this.pendingRecords || []; };

const store = { state: { chatList: scenario.chatList || [] } };
const virtualTimers = new Map();
let nextTimer = 0;
const schedule = (callback, delay) => {
  const id = ++nextTimer;
  virtualTimers.set(id, {callback, due: clock + delay});
  return id;
};
const runTimers = () => {
  for(const [id,timer] of virtualTimers){
    if(timer.due>clock)continue;
    virtualTimers.delete(id);
    timer.callback();
  }
};
const documentMock = {
  querySelectorAll(sel){
    if (sel === '.chat-list') return listsVisible ? lists : [];
    if (sel === '.chat-item-box') return currentItems();
    return [];
  },
  querySelector(sel){
    if (sel === '#app') return { __vue__: { $store: store } };
    return null;
  },
};
const windowMock = {
  performance: { timeOrigin: scenario.epoch || '1' },
  location: { protocol: scenario.route.protocol, hostname: scenario.route.hostname,
    pathname: scenario.route.pathname, href: 'https://' + scenario.route.hostname + scenario.route.pathname + '#/' },
  global_mall_id: scenario.globals.mall_id,
  uid: scenario.globals.uid,
  MutationObserver: MutationObserverStub,
  document: documentMock,
  setTimeout: scenario.virtualTimers ? schedule : setTimeout,
  clearTimeout: scenario.virtualTimers ? id=>virtualTimers.delete(id) : clearTimeout,
  AbortController,
};
global.window = windowMock;
global.document = documentMock;
const location = windowMock.location, performance = windowMock.performance;

const fn = eval('(' + readerSrc + ')');
const account = scenario.account || {
  schema_version: 1, platform: 'pinduoduo', account_identity_verified: true,
  identity: { shop_id: String(scenario.globals.mall_id), operator_id: String(scenario.globals.uid) },
  account_state: { login_expired: false, network_error: false }, account_diagnostics: [],
};
const cfg = scenario.cfg;
const results = [];
let clock=1700000000000;
Date.now=()=>clock;
const historyRequests = [];
const panelPages = [];
const panelSignals = [];
let history = scenario.history || {};
let panel = scenario.panel || {};
const heldReads = [];
const heldPanels = [];
const settle = async () => { for(let i=0;i<12;i++)await Promise.resolve(); };
windowMock.fetch = (url, options) => {
  const body=JSON.parse(options.body);
  if(url==='/plateau/chat/unreply_conversations'){
    panelPages.push(body.page);
    panelSignals.push(options.signal);
    const rows=(panel&&Array.isArray(panel.rows))?panel.rows:[];
    const raw={success:panel.success!==undefined?panel.success:true,
      error_code:panel.errorCode===undefined?1000000:panel.errorCode,
      result:{conversations:rows,has_more:panel.more}};
    const response={status:200,json:async()=>raw};
    if(panel.hold)return new Promise((resolve,reject)=>{
      heldPanels.push(()=>resolve(response));
      if(scenario.virtualTimers)
        options.signal.addEventListener('abort',()=>reject(new Error('aborted')),{once:true});
    });
    return Promise.resolve(response);
  }
  const buyer=body.data.list.with.id;
  if(url!=='/plateau/chat/list')throw new Error('unexpected endpoint');
  historyRequests.push({url,method:options.method,credentials:options.credentials,redirect:options.redirect,
    cache:options.cache,body,aborted:()=>options.signal.aborted});
  const settings=JSON.parse(JSON.stringify(history));
  if((settings.rejectBuyers||[]).includes(buyer))settings.reject=true;
  const current=store.state.chatList.find(r=>String(r.userInfo.uid)===buyer);
  const lm=current&&current.lastMessage;
  const row=lm?{...lm,from:{role:'user',...lm.from},to:{role:'mall_cs',uid:cfg.shopId,mall_id:cfg.shopId}}:null;
  const rows=settings.rows!==undefined?settings.rows:(row?[row]:[]);
  const raw={success:settings.success!==undefined?settings.success:true,
    error_code:settings.errorCode===undefined?1000000:settings.errorCode,
    result:{response:'list',result:'ok',request_id:settings.requestMismatch?'wrong':body.data.request_id,messages:rows}};
  if(settings.risk)raw.risk_info='PRIVATE_RISK';
  const response={status:settings.httpStatus||200,json:async()=>raw};
  if(settings.hold)return new Promise((resolve,reject)=>{
    heldReads.push(()=>resolve(response));
    options.signal.addEventListener('abort',()=>reject(new Error('aborted')),{once:true});
  });
  return settings.reject?Promise.reject(new Error('synthetic read failure')):Promise.resolve(response);
};
(async()=>{for (const step of scenario.steps) {
  if(step.advanceMs)clock+=step.advanceMs;
  if(scenario.virtualTimers && !step.deferTimers)runTimers();
  if(step.history!==undefined)history=step.history;
  if(step.panel!==undefined)panel=step.panel;
  if(step.account!==undefined)Object.assign(account,step.account);
  if(step.listsVisible!==undefined)listsVisible=step.listsVisible;
  if(step.failObserveAt!==undefined)failObserveAt=step.failObserveAt;
  if(step.epoch!==undefined)windowMock.performance.timeOrigin=step.epoch;
  if(step.ownerToken!==undefined)cfg.ownerToken=step.ownerToken;
  cfg.cancelPanelReadOnIdentityStop=step.cancelPanelReadOnIdentityStop===true;
  if(step.legacySlot){
    const slot=windowMock.__duoduo_pdd_native_ingress_v1__;
    for(const key of ['histories','historyReads','historyRequestId','historyControllers','historyCursor'])delete slot[key];
  }
  if(step.legacySequence)delete windowMock.__duoduo_pdd_native_ingress_v1__.exportedSequence;
  if (step.chatList !== undefined) store.state.chatList = step.chatList;
  for (const m of (step.mutate || [])) {
    if (m.add) {
      const item = makeItem(m.add.random, m.add.text || '');
      if (lists.length) lists[0]._items.push(item);
      const last = observers.length ? observers[observers.length - 1] : null;
      if (last && !last.disconnected) last.cb([{ type: 'childList', addedNodes: [item] }]);
    } else if (m.attrs) {
      const target = currentItems().find(it => it._attrs['data-random'] === m.attrs.random) || null;
      if (target) {
        target._attrs['data-random'] = m.attrs.newRandom;
        target._text = m.attrs.text || '';
        const last = observers.length ? observers[observers.length - 1] : null;
        if (last && !last.disconnected) last.cb([{ type: 'attributes', target: target, attributeName: 'data-random' }]);
      }
    }
  }
  if(step.advanceAfterMutationMs)clock+=step.advanceAfterMutationMs;
  if(step.resolveHistory)while(heldReads.length)heldReads.shift()();
  if(step.resolvePanel)while(heldPanels.length)heldPanels.shift()();
  if(step.undeliveredMutation&&observers.length)observers[observers.length-1].pendingRecords=[{}];
  await settle();
  const projected = step.action === 'poll' ? scenario.projectedPoll
    : step.action === 'start' ? scenario.projectedStart : null;
  const out = projected ? eval(projected) : fn(step.action, cfg, () => account);
  results.push({ step: step.action, out: out, activeObservers:observers.filter(o=>!o.disconnected).length,
    goodsContext:scenario.captureGoods ? windowMock.__duoduo_pdd_native_ingress_v1__?.histories?.get('buyer1')?.goodsContext : undefined,
    serviceProof:scenario.captureServiceProof ? windowMock.__duoduo_pdd_native_ingress_v1__?.panelHistories?.get(scenario.captureServiceProof)?.coveredQuestion : undefined,
    panelPages:[...panelPages],
    panelAborted:panelSignals.map(signal=>signal.aborted),
    requests:historyRequests.map(r=>({...r,aborted:r.aborted()})) });
  await settle();
}
process.stdout.write(JSON.stringify(results));
})().catch(e=>{process.stderr.write(String(e.stack||e));process.exitCode=1;});
"""


@unittest.skipUnless(shutil.which("node"), "node is required for the ingress harness")
class PinduoduoIngressContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.mkdtemp(prefix="pdd_ingress_")
        cls._harness = Path(cls._tmp) / "pdd_ingress_harness.js"
        cls._harness.write_text(_HARNESS, encoding="utf-8")

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls._tmp, ignore_errors=True)

    def _run(self, scenario):
        scenario_path = Path(self._tmp) / ("scenario_%d.json" % id(scenario))
        scenario_path.write_text(json.dumps(scenario), encoding="utf-8")
        proc = subprocess.run(
            [shutil.which("node"), str(self._harness), str(READER), str(scenario_path)],
            capture_output=True, text=True, timeout=30)
        if proc.returncode != 0:
            self.fail("node harness failed: %s" % proc.stderr[:2000])
        return json.loads(proc.stdout)

    def _assert_contract(self, raw):
        # panel_* 五字段只在 poll 输出（官方待回复面板同源轮询），preflight
        # /start 保持基础 header；实际解绑可附带队列检查标志。
        expected = _HEADER
        if raw["action"] == "poll" and raw["status"] != "BLOCKED":
            expected = _HEADER | _PANEL_POLL_EXTRA
        if raw["action"] == "stop" and raw["cleanup_reason"] == "explicit_stop":
            expected = _HEADER | {"stop_inspection"}
            self.assertIn(raw["stop_inspection"], ("owned-pdd-idle-stop-v1", "pdd-stop-document-changed-v1",
                "owned-pdd-panel-read-cancelled-stop-v1",
                "pdd-stop-account-unverified-v1", "pdd-stop-observer-unverified-v1", "pdd-stop-events-pending-v1",
                "pdd-stop-history-pending-v1", "pdd-stop-panel-pending-v1", "pdd-stop-mutations-pending-v1",
                "pdd-stop-inspection-failed-v1"))
        self.assertEqual(set(raw.keys()), expected, "header keys")
        for key in _BOOLS:
            self.assertIs(type(raw[key]), bool, "bool field %s" % key)
        self.assertIn(raw["status"], _STATUSES)
        self.assertIs(type(raw["owner_token"]), str)
        self.assertIs(type(raw["document_epoch"]), str)
        self.assertIs(type(raw["loaded_id_count"]), int)
        # registration_cut is null on preflight (mirrors the douyin reader and
        # the Python preflight gate) and an int once a run is acknowledged.
        if raw["action"] == "preflight":
            self.assertIsNone(raw["registration_cut"])
        else:
            self.assertIs(type(raw["registration_cut"]), int)
        self.assertIs(type(raw["last_sequence"]), int)
        self.assertIs(type(raw["pending_count"]), int)
        self.assertIsInstance(raw["events"], list)
        if raw["action"] == "poll" and raw["status"] != "BLOCKED":
            for key in ("panel_candidates", "panel_known", "panel_verified"):
                self.assertIs(type(raw[key]), int, "panel int field %s" % key)
            # panel_busy 是面板轮询进行中的布尔标志（PANEL_TIMEOUT_MS 超时
            # 置 true），Python store_source 侧按 truthy 消费。
            self.assertIs(type(raw["panel_busy"]), bool, "panel_busy flag")
            self.assertIs(type(raw["panel_diag"]), str)
        self.assertIsInstance(raw["diagnostics"], list)
        for diag in raw["diagnostics"]:
            self.assertTrue(diag.startswith(_DIAG_PREFIX), "diagnostic whitelist: %s" % diag)
        for event in raw["events"]:
            self.assertEqual(set(event.keys()), _EVENT_KEYS, "event keys")
            for key in ("shop_id", "buyer_id", "conversation_id", "message_id"):
                value = event[key]
                self.assertIs(type(value), str)
                self.assertTrue(value and value == value.strip() and len(value) <= 256
                                and not any(ord(c) < 32 for c in value), "identifier %s=%r" % (key, value))
            self.assertIs(type(event["seq"]), int)
            self.assertGreater(event["seq"], raw["registration_cut"])
            self.assertLessEqual(event["seq"], raw["last_sequence"])
        blob = json.dumps(raw, ensure_ascii=True)
        self.assertNotIn("PRIVATE_", blob)
        self.assertNotIn("global_uid", blob)

    def _base_scenario(self):
        return {
            "route": {"protocol": "https:", "hostname": "mms.pinduoduo.com",
                      "pathname": "/chat-merchant/index.html"},
            "globals": {"mall_id": 348438542, "uid": 185083077},
            "epoch": "1",
            "cfg": {"shopId": "348438542", "operatorId": "185083077",
                    "ownerToken": _TOKEN, "documentEpoch": "1", "durationMs": 30000},
            "dom": [{"random": "9268985832-0-reply", "text": "你好"},
                    {"random": "5113171232-2-unRead", "text": "在吗"},
                    {"random": "9965225826-0-reply", "text": "嗯嗯"}],
            "chatList": [
                {"userInfo": {"uid": "5113171232"},
                 "lastMessage": {"type": 0, "from": {"uid": "5113171232"}, "msg_id": "1792891325316",
                                 "content": "在吗"}},
                {"userInfo": {"uid": "9268985832"},
                 "lastMessage": {"type": 0, "from": {"uid": "348438542"}, "msg_id": "1792903664377",
                                 "content": "你好"}},
            ],
            "steps": [{"action": "preflight"}],
        }

    def test_preflight_ready(self):
        results = self._run(self._base_scenario())
        raw = results[0]["out"]
        self._assert_contract(raw)
        self.assertEqual(raw["status"], "READY")
        self.assertTrue(raw["account_verified"])
        self.assertTrue(raw["source_verified"])
        self.assertTrue(raw["document_matches"])
        self.assertEqual(raw["events"], [])
        self.assertEqual(raw["diagnostics"], [])
        self.assertEqual(raw["cleanup_reason"], "none")
        self.assertFalse(raw["subscription_installed"])
        # The preflight result must not carry a registration cut: the Python
        # side rejects any non-None registration_cut on preflight
        # (reception_store_source._received preflight gate), and the douyin
        # reader's preflight also returns null here.
        self.assertIsNone(raw["registration_cut"])

    def test_preflight_route_rejected(self):
        scenario = self._base_scenario()
        scenario["route"]["hostname"] = "other.pinduoduo.com"
        raw = self._run(scenario)[0]["out"]
        self._assert_contract(raw)
        self.assertEqual(raw["status"], "BLOCKED")
        self.assertIn("INGRESS_ROUTE_UNVERIFIED", raw["diagnostics"])

    def test_preflight_account_rejected(self):
        scenario = self._base_scenario()
        scenario["account"] = {
            "schema_version": 1, "platform": "pinduoduo", "account_identity_verified": True,
            "identity": {"shop_id": "999", "operator_id": "999"}, "account_diagnostics": []}
        raw = self._run(scenario)[0]["out"]
        self._assert_contract(raw)
        self.assertEqual(raw["status"], "BLOCKED")
        self.assertIn("INGRESS_ACCOUNT_UNVERIFIED", raw["diagnostics"])

    def test_preflight_source_missing(self):
        scenario = self._base_scenario()
        scenario["dom"] = []
        raw = self._run(scenario)[0]["out"]
        self._assert_contract(raw)
        self.assertEqual(raw["status"], "BLOCKED")
        self.assertIn("INGRESS_SOURCE_UNVERIFIED", raw["diagnostics"])

    def test_start_baseline_excludes_existing(self):
        scenario = self._base_scenario()
        scenario["steps"] = [{"action": "start"}, {"action": "poll"}]
        raw, polled = (result["out"] for result in self._run(scenario))
        self._assert_contract(raw)
        self._assert_contract(polled)
        self.assertEqual(raw["status"], "STARTED")
        self.assertTrue(raw["account_verified"])
        self.assertTrue(raw["source_verified"])
        self.assertTrue(raw["start_acknowledged"])
        self.assertTrue(raw["loaded_id_exclusion_verified"])
        self.assertTrue(raw["handle_verified"])
        # Existing DOM rows form the exclusion baseline, not emitted sequences.
        self.assertEqual(raw["registration_cut"], raw["last_sequence"])
        self.assertEqual(raw["events"], [])
        self.assertEqual(polled["status"], "ACTIVE")
        self.assertEqual(polled["events"], [])
        self.assertEqual(polled["registration_cut"], raw["registration_cut"])

    def test_poll_reports_new_buyer_message(self):
        scenario = self._base_scenario()
        scenario["steps"] = [
            {"action": "start"},
            {"action": "poll"},
            {"action": "poll",
             "chatList": [
                 {"userInfo": {"uid": "5113171232"},
                  "lastMessage": {"type": 0, "from": {"uid": "5113171232"}, "msg_id": "1792891329000",
                                  "content": "在吗？能便宜吗"}},
                 {"userInfo": {"uid": "9268985832"},
                  "lastMessage": {"type": 0, "from": {"uid": "348438542"}, "msg_id": "1792903664377",
                                  "content": "你好"}},
             ],
             "mutate": [{"add": {"random": "5113171232-3-unRead", "text": "在吗？能便宜吗"}}]},
            {"action": "poll"},
        ]
        results = self._run(scenario)
        for result in results:
            self._assert_contract(result["out"])
        start, empty, delivered, empty2 = (r["out"] for r in results)
        self.assertEqual(start["status"], "STARTED")
        self.assertEqual(empty["status"], "ACTIVE")
        self.assertEqual(empty["events"], [])
        self.assertEqual(delivered["status"], "ACTIVE")
        self.assertEqual(len(delivered["events"]), 1)
        event = delivered["events"][0]
        self.assertEqual(event["conversation_id"], "5113171232")
        self.assertEqual(event["buyer_id"], "5113171232")
        self.assertEqual(event["message_id"], "1792891329000")
        self.assertEqual(event["shop_id"], "348438542")
        self.assertGreater(event["seq"], delivered["registration_cut"])
        self.assertEqual(empty2["events"], [])

    def test_duplicate_start_reuses_exact_baseline_and_preserves_pending_event(self):
        scenario = self._base_scenario()
        next_msg_id = "1792891329000"
        scenario["steps"] = [
            {"action": "start"},
            {"action": "start", "chatList": [
                {"userInfo": {"uid": "5113171232"}, "lastMessage": {
                    "type": 0, "from": {"uid": "5113171232"}, "msg_id": next_msg_id,
                    "content": "这条是新消息"}},
            ], "mutate": [{"add": {"random": "5113171232-3-unRead", "text": "这条是新消息"}}]},
            {"action": "poll"},
            {"action": "poll"},
            {"action": "stop"},
        ]
        first, repeated, polled, repeated_poll, stopped = self._run(scenario)
        self.assertEqual(repeated["activeObservers"], 1)
        self.assertEqual(repeated["out"], first["out"])
        self.assertEqual([row["message_id"] for row in polled["out"]["events"]], [next_msg_id])
        self.assertEqual(repeated_poll["out"]["events"], [])
        self.assertEqual(stopped["activeObservers"], 0)

    def test_start_waits_when_verified_page_temporarily_loses_list(self):
        scenario = self._base_scenario()
        cfg = scenario["cfg"]
        scenario["projectedStart"] = build_source_script("start", cfg["shopId"], cfg["operatorId"],
            cfg["ownerToken"], cfg["documentEpoch"], platform="pinduoduo", account_script="account")
        scenario["steps"] = [
            {"action": "preflight"},
            {"action": "start", "listsVisible": False},
            {"action": "start", "listsVisible": True},
        ]
        preflight, waiting, started = self._run(scenario)
        self.assertEqual(preflight["out"]["status"], "READY")
        self.assertEqual(waiting["out"]["start_inspection"], "owned-pdd-list-not-installed-v1")
        self.assertEqual(waiting["out"]["diagnostics"], ["INGRESS_SOURCE_UNVERIFIED"])
        self.assertEqual(waiting["activeObservers"], 0)
        self.assertEqual(started["activeObservers"], 1)
        self.assertEqual(started["out"]["status"], "STARTED")

    def test_start_failure_while_attaching_second_list_disconnects_partial_observer(self):
        scenario = self._base_scenario()
        items = scenario["dom"]
        scenario["dom"] = [items[:1], items[1:]]
        scenario["steps"] = [
            {"action": "start", "failObserveAt": 2},
            {"action": "start", "failObserveAt": 0},
        ]
        failed, started = self._run(scenario)
        self.assertEqual(failed["out"]["diagnostics"], ["INGRESS_SUBSCRIBE_FAILED"])
        self.assertEqual(failed["activeObservers"], 0)
        self.assertEqual(started["activeObservers"], 1)

    def test_unverified_start_cannot_disconnect_the_existing_listener(self):
        scenario = self._base_scenario()
        scenario["steps"] = [
            {"action": "start"},
            {"action": "start", "ownerToken": "b" * 32, "epoch": "unexpected-document"},
            {"action": "stop", "ownerToken": _TOKEN, "epoch": "1"},
        ]
        _, rejected, stopped = self._run(scenario)
        self.assertEqual(rejected["out"]["diagnostics"], ["INGRESS_DOCUMENT_UNVERIFIED"])
        self.assertEqual(rejected["activeObservers"], 1)
        self.assertEqual(stopped["out"]["status"], "STOPPED")
        self.assertEqual(stopped["activeObservers"], 0)

    def test_poll_reports_kind_reply_buyer_message(self):
        # PDD data-random third segment: "reply" marks buyer messages (both
        # new and historical); "unRead"/"all" mark robot/system rows. kind must
        # never exclude a real buyer text: identity comes from lastMessage
        # (type===0 && from.uid===conversation) plus the monotonic per-conversation
        # seq, so a kind="reply" row whose last message is a plain buyer text
        # is a genuine inbound event.
        scenario = self._base_scenario()
        scenario["steps"] = [
            {"action": "start"},
            {"action": "poll"},
            {"action": "poll",
             "chatList": [
                 {"userInfo": {"uid": "4430810117"},
                  "lastMessage": {"type": 0, "from": {"uid": "4430810117"}, "msg_id": "1793000000001",
                                  "content": "可以"}},
             ],
             "mutate": [{"add": {"random": "4430810117-0-reply", "text": "可以"}}]},
            {"action": "poll"},
        ]
        results = self._run(scenario)
        for result in results:
            self._assert_contract(result["out"])
        start, empty, delivered, empty2 = (r["out"] for r in results)
        self.assertEqual(start["status"], "STARTED")
        self.assertEqual(empty["events"], [])
        self.assertEqual(delivered["status"], "ACTIVE")
        self.assertEqual(len(delivered["events"]), 1)
        event = delivered["events"][0]
        self.assertEqual(event["conversation_id"], "4430810117")
        self.assertEqual(event["buyer_id"], "4430810117")
        self.assertEqual(event["message_id"], "1793000000001")
        self.assertEqual(event["shop_id"], "348438542")
        self.assertGreater(event["seq"], delivered["registration_cut"])
        self.assertEqual(empty2["events"], [])

    def test_merchant_reply_and_system_never_emit(self):
        # The kind="reply" row below is a merchant reply whose lastMessage is
        # from the operator (uid 348438542), not the buyer -- the reader must
        # still drop it via the from.uid===conversation guard even though kind
        # is no longer excluded. The unRead row is a type-31 system notice and
        # is dropped by the type guard.
        scenario = self._base_scenario()
        scenario["steps"] = [
            {"action": "start"},
            {"action": "poll",
             "chatList": [
                 {"userInfo": {"uid": "5113171232"},
                  "lastMessage": {"type": 0, "from": {"uid": "348438542"}, "msg_id": "1792891329000",
                                  "content": "有的"}},
                 {"userInfo": {"uid": "6091122696166"},
                  "lastMessage": {"type": 31, "from": {"uid": "6091122696166"}, "msg_id": "1792909228661",
                                  "content": "消费者反馈的订单问题"}},
             ],
             "mutate": [
                 {"add": {"random": "5113171232-3-reply", "text": "有的"}},
                 {"add": {"random": "6091122696166-0-unRead", "text": "消费者反馈的订单问题"}},
             ]},
            {"action": "poll"},
        ]
        results = self._run(scenario)
        for result in results:
            self._assert_contract(result["out"])
        delivered = results[1]["out"]
        self.assertEqual(delivered["events"], [])

    def test_stop_cleans_up(self):
        scenario = self._base_scenario()
        scenario["steps"] = [{"action": "start"}, {"action": "stop"}]
        results = self._run(scenario)
        stop = results[1]["out"]
        self._assert_contract(stop)
        self.assertEqual(stop["status"], "STOPPED")
        self.assertTrue(stop["unsubscribe_called"])
        self.assertTrue(stop["cleanup_verified"])
        self.assertEqual(stop["cleanup_reason"], "explicit_stop")
        self.assertEqual(stop["stop_inspection"], "owned-pdd-idle-stop-v1")

    def test_stop_does_not_prove_idle_with_pending_observer_records_or_wrong_account(self):
        failures = (
            ({"undeliveredMutation": True}, "pdd-stop-mutations-pending-v1"),
            ({"account": {"account_identity_verified": False}}, "pdd-stop-account-unverified-v1"),
            ({"epoch": 1234568}, "pdd-stop-document-changed-v1"),
        )
        for change, inspection in failures:
            with self.subTest(change=change):
                scenario = self._base_scenario()
                scenario["steps"] = [{"action": "start"}, {"action": "stop", **change}]
                stop = self._run(scenario)[1]["out"]
                self._assert_contract(stop)
                self.assertTrue(stop["cleanup_verified"])
                self.assertEqual(stop["stop_inspection"], inspection)

    def test_stop_reports_pending_panel_without_proving_idle(self):
        scenario = self._base_scenario()
        scenario["steps"] = [{"action": "start"}, {"action": "poll", "panel": {"hold": True}},
                             {"action": "stop"}]
        results = self._run(scenario)
        self.assertTrue(results[1]["out"]["panel_busy"])
        stop = results[2]["out"]
        self._assert_contract(stop)
        self.assertTrue(stop["cleanup_verified"])
        self.assertEqual(stop["stop_inspection"], "pdd-stop-panel-pending-v1")

    def test_identity_stop_cancels_only_its_panel_read_and_rescans_on_reconnect(self):
        scenario = self._panel_scenario([])
        pending = scenario["panel"]
        scenario["steps"] = [
            {"action": "start"}, {"action": "poll", "panel": {**pending, "hold": True}},
            {"action": "stop", "cancelPanelReadOnIdentityStop": True},
            {"action": "start", "ownerToken": "b" * 32},
            {"action": "poll", "resolvePanel": True, "panel": pending},
            {"action": "poll"}, {"action": "poll"}, {"action": "poll"},
        ]
        results = self._run(scenario)
        stop = results[2]
        self._assert_contract(stop["out"])
        self.assertEqual(stop["out"]["stop_inspection"], "owned-pdd-panel-read-cancelled-stop-v1")
        self.assertTrue(stop["out"]["cleanup_verified"])
        self.assertEqual(stop["panelAborted"], [True])
        self.assertEqual(results[4]["out"]["panel_candidates"], 0)
        self.assertEqual(results[-1]["panelPages"], [1, 1])
        events = [e for step in results for e in step["out"]["events"]]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["message_id"], pending["rows"][0]["msg_id"])

    def test_identity_stop_with_unprocessed_mutation_cannot_prove_idle(self):
        scenario = self._base_scenario()
        scenario["steps"] = [
            {"action": "start"}, {"action": "poll", "panel": {"hold": True}},
            {"action": "stop", "cancelPanelReadOnIdentityStop": True, "undeliveredMutation": True},
        ]
        stop = self._run(scenario)[-1]
        self.assertEqual(stop["out"]["stop_inspection"], "pdd-stop-mutations-pending-v1")
        self.assertEqual(stop["panelAborted"], [False])

    def test_poll_without_start_blocked(self):
        scenario = self._base_scenario()
        scenario["steps"] = [{"action": "poll"}]
        raw = self._run(scenario)[0]["out"]
        self._assert_contract(raw)
        self.assertEqual(raw["status"], "BLOCKED")
        self.assertIn("INGRESS_SLOT_NOT_OWNED", raw["diagnostics"])

    def test_invalid_action_blocked(self):
        scenario = self._base_scenario()
        scenario["steps"] = [{"action": "bogus"}]
        raw = self._run(scenario)[0]["out"]
        self._assert_contract(raw)
        self.assertEqual(raw["status"], "BLOCKED")
        self.assertIn("INGRESS_ACTION_INVALID", raw["diagnostics"])

    def test_duplicate_same_fingerprint_not_redelivered(self):
        scenario = self._base_scenario()
        scenario["steps"] = [
            {"action": "start"},
            {"action": "poll",
             "chatList": [
                 {"userInfo": {"uid": "5113171232"},
                  "lastMessage": {"type": 0, "from": {"uid": "5113171232"}, "msg_id": "1792891329000",
                                  "content": "在吗？能便宜吗"}},
             ],
             "mutate": [{"add": {"random": "5113171232-3-unRead", "text": "在吗？能便宜吗"}}]},
            {"action": "poll",
             "mutate": [{"add": {"random": "5113171232-3-unRead", "text": "在吗？能便宜吗"}}]},
            {"action": "poll"},
        ]
        results = self._run(scenario)
        self.assertEqual(len(results[1]["out"]["events"]), 1)
        self.assertEqual(results[2]["out"]["events"], [])
        self.assertEqual(results[3]["out"]["events"], [])

    def test_pending_text_arriving_after_first_scan_is_delivered_once(self):
        scenario = self._base_scenario()
        scenario["dom"] = [{"random": "buyer1-0-unTimeout", "text": ""}]
        scenario["chatList"] = [{"userInfo": {"uid": "buyer1"}, "lastMessage": {
            "type": 0, "from": {"uid": "buyer1"}, "msg_id": "10001", "content": "hello"}}]
        change = {"attrs": {"random": "buyer1-0-unTimeout", "newRandom": "buyer1-0-unTimeout", "text": "hello"}}
        scenario["steps"] = [{"action": "start"}, {"action": "poll"},
            {"action": "poll", "mutate": [change]}, {"action": "poll", "mutate": [change]}]
        results = self._run(scenario)
        for result in results:
            self._assert_contract(result["out"])
        self.assertEqual([len(r["out"]["events"]) for r in results], [0, 0, 1, 0])

    def test_pending_store_fields_arriving_later_are_rechecked(self):
        scenario = self._base_scenario()
        scenario["dom"] = [{"random": "buyer1-0-timeout", "text": "hello"}]
        incomplete = {"userInfo": {"uid": "buyer1"}, "lastMessage": {
            "type": 0, "msg_id": "10001", "content": "hello"}}
        complete = {"userInfo": {"uid": "buyer1"}, "lastMessage": {
            "type": 0, "from": {"uid": "buyer1"}, "msg_id": "10001", "content": "hello"}}
        scenario["chatList"] = [incomplete]
        scenario["steps"] = [{"action": "start"}, {"action": "poll"},
            {"action": "poll", "chatList": [complete]}, {"action": "poll"}]
        results = self._run(scenario)
        self.assertEqual([len(r["out"]["events"]) for r in results], [0, 0, 0, 1])

    def test_pending_non_text_tail_is_delivered_via_page_pending(self):
        """用户权威标准（2026-11-26，监测层与抖音对齐）：页面「待回复」提示
        为标准，有就必须回复。真机漏回实锤（截图 11:54「已等待6分钟」）：
        买家尾消息为图片（type=1）时 buyerEvent 恒 null → emit 永不投递，
        且平台机器人确认中的会话不在官方 unreply 接口（CDP 实测 count=0）
        ——两路全漏。修复：待回复提示行走 pageEmit 必投通道（official_
        pending='1'，页面级官方信号，与抖音 sessionSignal 同构），由 Python
        侧理解回复或兜底回复。"""
        scenario = self._base_scenario()
        scenario["dom"] = [{"random": "buyer1-0-unTimeout", "text": ""}]
        scenario["chatList"] = [{"userInfo": {"uid": "buyer1"}, "lastMessage": {
            "type": 1, "from": {"uid": "buyer1"}, "msg_id": "10001"}}]
        scenario["steps"] = [{"action": "start"}, {"action": "poll"}, {"action": "poll"}]
        results = self._run(scenario)
        self.assertEqual([len(r["out"]["events"]) for r in results], [0, 1, 0])
        events = [e for r in results for e in r["out"]["events"]]
        self.assertEqual(events[0]["official_pending"], "1")
        self.assertEqual(events[0]["message_id"], "10001")
        for result in results:
            self._assert_contract(result["out"])

    def test_linked_silent_product_recommendation_is_reported_as_review(self):
        for variant in ("exact", "wrong_shop", "broken_link", "no_silence", "foreign_template",
                        "duplicate_message", "duplicate_conversation", "pending_cleared", "legacy"):
            with self.subTest(variant=variant):
                scenario = self._base_scenario()
                cfg = scenario["cfg"]
                cfg["silentRecommendationReview"] = variant != "legacy"
                buyer = "123"
                question = {"type": 0, "msg_id": "101", "content": "请问哪个颜色适合",
                            "from": {"uid": buyer, "role": "user"},
                            "to": {"uid": cfg["shopId"], "role": "mall_cs"}}
                hint = dict(question, type=31, msg_id="102", pre_msg_id="101",
                            template_name="merchant_robot_system_hint_action_button_behind",
                            no_unreply_hint=1, conv_silent=True, context={}, content="平台提示")
                card = dict(hint, type=51, msg_id="103", pre_msg_id="102",
                            template_name="mall_goods_recommend", content="[商品推荐]")
                card.pop("conv_silent")
                history = [question, hint, card]
                if variant == "wrong_shop":
                    hint["to"] = {"uid": "700", "role": "mall_cs"}
                elif variant == "broken_link":
                    hint["pre_msg_id"] = "100"
                elif variant == "no_silence":
                    hint["conv_silent"] = False
                elif variant == "foreign_template":
                    hint["template_name"] = "other_robot_hint"
                elif variant == "duplicate_message":
                    history.insert(0, dict(question))
                record = {"userInfo": {"uid": buyer}, "lastMessage": card, "messageList": history,
                          "unReplyTs": "1700000000" if variant != "pending_cleared" else ""}
                scenario.update(chatList=[record, dict(record)] if variant == "duplicate_conversation" else [record],
                                steps=[{"action": "start"}, {"action": "poll"}, {"action": "poll"}])
                results = self._run(scenario)
                events = [event for result in results for event in result["out"]["events"]]
                expected = [] if variant == "pending_cleared" else [
                    ("103", "silent_recommendation_review" if variant == "exact" else "1")]
                self.assertEqual([(event["message_id"], event["official_pending"]) for event in events], expected)

    def test_standalone_consultation_task_uses_existing_review_route(self):
        for variant in ("exact", "wrong_shop", "older_card", "missing_order", "missing_apply",
                        "auto_card", "ambiguous", "legacy"):
            with self.subTest(variant=variant):
                scenario = self._base_scenario()
                cfg = scenario["cfg"]
                cfg["consultationReview"] = variant != "legacy"
                buyer = "123"
                previous = {"type": 0, "msg_id": "109", "content": "请问能处理吗",
                            "from": {"uid": buyer, "role": "user"},
                            "to": {"uid": cfg["shopId"], "role": "mall_cs"}}
                card = dict(previous, type=64, msg_id="110", pre_msg_id="109",
                            template_name="apply_for_consultation_card_new", content="[售后咨询]",
                            biz_context={"order_sn": "synthetic-order", "after_sales_id": "synthetic-after-sales"},
                            info={"data": {"apply_info": {}}})
                last = card
                rows = [previous, card]
                if variant == "wrong_shop":
                    card["to"] = {"uid": "876", "role": "mall_cs"}
                elif variant == "older_card":
                    last = dict(previous, msg_id="111", type=1)
                    rows.append(last)
                elif variant == "missing_order":
                    card["biz_context"].pop("order_sn")
                elif variant == "missing_apply":
                    card.pop("info")
                elif variant == "auto_card":
                    card["is_aut"] = 1
                elif variant == "ambiguous":
                    rows.insert(1, dict(card))
                scenario.update(chatList=[{"userInfo": {"uid": buyer}, "lastMessage": last,
                                          "messageList": rows, "unReplyTs": "1700000000"}],
                                steps=[{"action": "start"}, {"action": "poll"}, {"action": "poll"}])
                results = self._run(scenario)
                events = [event for result in results for event in result["out"]["events"]]
                expected = ("111" if variant == "older_card" else "110",
                            "consultation_review" if variant == "exact" else "1")
                self.assertEqual([(event["message_id"], event["official_pending"]) for event in events], [expected])

    def test_pending_mall_cs_text_tail_is_not_re_emitted(self):
        """待回复提示行的尾消息已是商家人工文本回复（回复残留/渲染滞后）
        时不得投递——已回复不是待回复。"""
        scenario = self._base_scenario()
        scenario["dom"] = [{"random": "buyer1-0-unTimeout", "text": ""}]
        scenario["chatList"] = [{"userInfo": {"uid": "buyer1"}, "lastMessage": {
            "type": 0, "from": {"uid": "348438542", "role": "mall_cs"},
            "msg_id": "10001", "content": "done"}}]
        scenario["steps"] = [{"action": "start"}, {"action": "poll"}, {"action": "poll"}]
        results = self._run(scenario)
        self.assertEqual(sum(len(r["out"]["events"]) for r in results), 0)
        for result in results:
            self._assert_contract(result["out"])

    def test_page_only_pending_image_retries_only_while_current(self):
        for vuex_only in (False, True):
            for update in ("still_pending", "reminder_cleared", "seller_replied"):
                with self.subTest(vuex_only=vuex_only, update=update):
                    scenario = self._base_scenario()
                    pending = {"random": "buyer1-0-unTimeout", "text": ""}
                    quiet = {"random": "buyer1-0-reply", "text": ""}
                    row = {"userInfo": {"uid": "buyer1"}, "lastMessage": {
                        "type": 1, "from": {"uid": "buyer1"}, "msg_id": "10001"}}
                    if vuex_only:
                        row["unReplyTs"] = "1795660000"
                    scenario.update(dom=[quiet if vuex_only else pending], chatList=[row])
                    final = {"action": "poll", "advanceMs": 130000}
                    if update == "reminder_cleared":
                        final["chatList"] = [dict(row, unReplyTs="0")]
                        if not vuex_only:
                            final["mutate"] = [{"attrs": {"random": pending["random"],
                                                         "newRandom": quiet["random"]}}]
                    elif update == "seller_replied":
                        final["chatList"] = [dict(row, lastMessage={
                            "type": 1, "from": {"uid": "348438542"}, "msg_id": "10002"})]
                    scenario["steps"] = [
                        {"action": "start"}, {"action": "poll"},
                        {"action": "poll", "advanceMs": 50000}, final, {"action": "poll"},
                    ]
                    results = self._run(scenario)
                    expected_retry = int(update == "still_pending")
                    self.assertEqual([len(result["out"]["events"]) for result in results],
                                     [0, 1, 0, expected_retry, 0])
                    if expected_retry:
                        first, retry = (results[i]["out"]["events"][0] for i in (1, 3))
                        self.assertEqual(retry["message_id"], first["message_id"])
                        self.assertGreater(retry["seq"], first["seq"])

    def test_queued_page_pending_image_is_dropped_after_reminder_clears(self):
        scenario = self._base_scenario()
        scenario["dom"] = [{"random": f"buyer{i}-0-unTimeout", "text": ""} for i in range(17)]
        scenario["chatList"] = [
            {"userInfo": {"uid": f"buyer{i}"}, "lastMessage": {
                "type": 1, "from": {"uid": f"buyer{i}"}, "msg_id": str(10001 + i)}}
            for i in range(17)
        ]
        scenario["steps"] = [
            {"action": "start"}, {"action": "poll"},
            {"action": "poll", "mutate": [{"attrs": {"random": "buyer16-0-unTimeout",
                                                    "newRandom": "buyer16-0-reply"}}]},
        ]
        _, first, second = self._run(scenario)
        self.assertEqual((len(first["out"]["events"]), first["out"]["pending_count"]), (16, 1))
        self.assertEqual((second["out"]["events"], second["out"]["pending_count"]), ([], 0))
        self.assertEqual(second["out"]["last_sequence"], first["out"]["last_sequence"])

    def test_vuex_unreply_ts_non_text_tail_is_delivered(self):
        """Vuex unReplyTs 非空 = 页面「待回复」倒计时状态（2026-11-26 真机
        探查 chatList 会话项字段），补 DOM 缺行/虚拟滚动盲区：非文本尾必投
        official_pending='1'；真实买家文本尾交回原通道（officialTailReady
        校验）不抢投。"""
        scenario = self._base_scenario()
        scenario["chatList"] = [{"userInfo": {"uid": "buyer1"}, "unReplyTs": "1795660000",
            "lastMessage": {"type": 1, "from": {"uid": "buyer1"}, "msg_id": "10001"}}]
        scenario["steps"] = [{"action": "start"}, {"action": "poll"}, {"action": "poll"}]
        results = self._run(scenario)
        self.assertEqual(sum(len(r["out"]["events"]) for r in results), 1)
        events = [e for r in results for e in r["out"]["events"]]
        self.assertEqual(events[0]["official_pending"], "1")
        for result in results:
            self._assert_contract(result["out"])

    def _vuex_pending_text_scenario(self):
        scenario = self._pending_history_scenario()
        scenario["dom"] = [{"random": "other-0-reply", "text": ""}]
        scenario["chatList"][0]["unReplyTs"] = "1795660000"
        scenario["panel"] = {"more": False}
        return scenario

    def test_vuex_pending_buyer_text_is_recovered_on_a_new_listener(self):
        scenario = self._vuex_pending_text_scenario()
        scenario["steps"] = [
            {"action": "start"}, {"action": "stop"},
            {"action": "start", "ownerToken": "b" * 32},
            {"action": "poll"}, {"action": "poll"}, {"action": "poll"},
        ]
        results = self._run(scenario)
        self.assertEqual([len(r["out"]["events"]) for r in results], [0, 0, 0, 0, 1, 0])
        event = results[4]["out"]["events"][0]
        self.assertEqual((event["conversation_id"], event["message_id"], event["official_pending"]),
                         ("buyer1", "90071992547409931", "0"))
        self.assertEqual(len(results[-1]["requests"]), 1)
        for result in results:
            self._assert_contract(result["out"])

    def test_vuex_pending_text_requires_fresh_official_history_and_countdown(self):
        for history in ({"requestMismatch": True},
                        {"rows": [self._history_outgoing(), self._history_incoming()]}):
            with self.subTest(history=history):
                scenario = self._vuex_pending_text_scenario()
                scenario["history"] = history
                results = self._run(scenario)
                self.assertEqual(len(results[-1]["requests"]), 1)
                self.assertTrue(all(not item["out"]["events"] for item in results))
        for countdown in (0, "0", ""):
            with self.subTest(countdown=countdown):
                scenario = self._vuex_pending_text_scenario()
                cleared = dict(scenario["chatList"][0], unReplyTs=countdown)
                scenario["steps"][2]["chatList"] = [cleared]
                results = self._run(scenario)
                self.assertEqual(len(results[-1]["requests"]), 1)
                self.assertTrue(all(not item["out"]["events"] for item in results))

    def test_visible_pending_row_without_preview_uses_verified_countdown_text(self):
        for kind in ("unTimeout", "timeout"):
            with self.subTest(kind=kind):
                scenario = self._vuex_pending_text_scenario()
                scenario["dom"] = [{"random": f"buyer1-0-{kind}", "text": ""}]
                results = self._run(scenario)
                events = [event for result in results for event in result["out"]["events"]]
                self.assertEqual([event["message_id"] for event in events], ["90071992547409931"])
                self.assertEqual(len(results[-1]["requests"]), 1)

    def test_new_row_without_text_is_retried_after_observer_then_poll(self):
        for kind in ("reply", "unTimeout"):
            with self.subTest(kind=kind):
                scenario = self._base_scenario()
                row = "buyer1-0-" + kind
                scenario["steps"] = [{"action": "start"}, {"action": "poll",
                    "chatList": [{"userInfo": {"uid": "buyer1"}, "lastMessage": {
                        "type": 0, "from": {"uid": "buyer1"}, "msg_id": "10001", "content": "hello"}}],
                    "mutate": [{"add": {"random": row, "text": ""}}]},
                    {"action": "poll", "mutate": [{"attrs": {"random": row, "newRandom": row, "text": "hello"}}]},
                    {"action": "poll"}]
                results = self._run(scenario)
                self.assertEqual([len(r["out"]["events"]) for r in results], [0, 0, 1, 0])

    def test_full_queue_does_not_consume_unqueued_pending_messages(self):
        scenario = self._base_scenario()
        scenario["dom"] = [{"random": f"buyer{i}-0-unTimeout", "text": "hello"} for i in range(257)]
        scenario["chatList"] = [{"userInfo": {"uid": f"buyer{i}"}, "lastMessage": {
            "type": 0, "from": {"uid": f"buyer{i}"}, "msg_id": str(10000 + i), "content": "hello"}}
            for i in range(257)]
        scenario["steps"] = [{"action": "start"}] + [{"action": "poll"} for _ in range(70)]
        results = self._run(scenario)
        events = [event for r in results for event in r["out"]["events"]]
        for result in results:
            self._assert_contract(result["out"])
            self.assertLessEqual(len(result["out"]["events"]), 16)
        self.assertEqual(len(events), 257)
        self.assertEqual(len({event["message_id"] for event in events}), 257)
        self.assertEqual([event["seq"] for event in events], list(range(1, 258)))
        self.assertEqual(results[-1]["out"]["events"], [])

    def _pending_history_scenario(self):
        scenario = self._base_scenario()
        scenario["dom"] = [{"random": "buyer1-0-timeout", "text": "PRIVATE_BODY"}]
        scenario["chatList"] = [{"userInfo": {"uid": "buyer1"}, "lastMessage": {
            "type": 0, "from": {"role": "user", "uid": "buyer1"},
            "msg_id": "90071992547409931", "content": "PRIVATE_BODY"}}]
        scenario["steps"] = [{"action": "start"}, {"action": "poll"}, {"action": "poll"}, {"action": "poll"}]
        return scenario

    def _history_incoming(self, **changes):
        row = {"msg_id": "90071992547409931", "type": 0, "content": "PRIVATE_BODY",
               "from": {"role": "user", "uid": "buyer1"},
               "to": {"role": "mall_cs", "uid": "348438542", "mall_id": "348438542"}}
        row.update(changes)
        return row

    def _history_outgoing(self):
        return {"msg_id": "90071992547409932", "type": 0, "content": "PRIVATE_REPLY",
                "from": {"role": "mall_cs", "uid": "348438542", "mall_id": "348438542", "csid": "other-operator"},
                "to": {"role": "user", "uid": "buyer1"}}

    def _robot_system_hint(self, **changes):
        """真机同构：买家文本之后压着的商家机器人系统提示卡（type=31，
        merchant_robot_system_hint_action_button_behind，conv_silent=true
        ——2026-11-26 真机 /plateau/chat/list 实测该卡自带会话静默标志）。"""
        row = {"msg_id": "90071992547409933", "type": 31,
               "template_name": "merchant_robot_system_hint_action_button_behind",
               "no_unreply_hint": 1, "is_aut": 0, "content": "[系统提示]",
               "context": {"action": "behind"}, "conv_silent": True,
               "from": {"role": "user", "uid": "9268985832"},
               "to": {"role": "mall_cs", "uid": "348438542", "mall_id": "348438542"}}
        row.update(changes)
        return row

    def _panel_scenario(self, steps):
        """官方待回复面板（unreply_conversations）驱动场景：面板行 =
        平台官方「未回复」会话级信号（last_unreply_time>0），与抖音
        sessionSignal 同构。面板路径 buyer id 走 decimalId 校验，须为
        十进制数字。"""
        scenario = self._base_scenario()
        scenario["panel"] = {"rows": [{
            "msg_id": "90071992547409931", "type": 0, "content": "PRIVATE_BODY",
            "last_unreply_time": 60,
            "from": {"role": "user", "uid": "9268985832"},
            "to": {"role": "mall_cs", "uid": "348438542", "mall_id": "348438542"},
            "user_info": {"uid": "9268985832"}}]}
        scenario["chatList"] = [{"userInfo": {"uid": "9268985832"}, "lastMessage": {
            "type": 0, "from": {"role": "user", "uid": "9268985832"},
            "msg_id": "90071992547409931", "content": "PRIVATE_BODY"}}]
        scenario["steps"] = steps
        return scenario

    def test_offscreen_panel_buyers_progress_past_other_history_failures(self):
        scenario = self._panel_scenario([])
        template = scenario["panel"]["rows"][0]
        buyers = [str(31001 + i) for i in range(8)]
        rows = [{**template, "msg_id": str(41001 + i), "user_info": {"uid": buyer},
                 "from": {"role": "user", "uid": buyer}} for i, buyer in enumerate(buyers)]
        scenario["panel"] = {"rows": rows, "more": False}
        scenario["dom"] = [{"random": "99999-0-reply", "text": "other chat"}]
        scenario["chatList"] = [{"userInfo": row["user_info"], "lastMessage": row} for row in rows]
        scenario["history"] = {"rejectBuyers": buyers[:4]}
        scenario["steps"] = [{"action": "start"}] + [
            {"action": "poll", "advanceMs": 2100} for _ in range(13)]
        outage_steps = len(scenario["steps"])
        scenario["steps"].append({"action": "poll", "advanceMs": 2100, "history": {}})
        scenario["steps"].extend({"action": "poll", "advanceMs": 2100} for _ in range(3))
        results = self._run(scenario)
        events = [entry for report in results[:outage_steps] for entry in report["out"]["events"]]
        self.assertCountEqual([(entry["buyer_id"], entry["message_id"]) for entry in events],
                              [(row["user_info"]["uid"], row["msg_id"]) for row in rows[4:]])
        recovered = [entry for report in results[outage_steps:] for entry in report["out"]["events"]]
        self.assertCountEqual([(entry["buyer_id"], entry["message_id"]) for entry in recovered],
                              [(row["user_info"]["uid"], row["msg_id"]) for row in rows[:4]])
        self.assertGreater(len(results[outage_steps - 1]["panelPages"]), 1)
        self.assertTrue(all(entry["official_pending"] == "1" for entry in events))

    def test_busy_visible_history_reads_do_not_block_official_waiting_buyers(self):
        scenario = self._panel_scenario([])
        panel_row = scenario["panel"]["rows"][0]
        waiting = panel_row["user_info"]["uid"]
        visible = [str(51001 + i) for i in range(4)]
        scenario["dom"] = [{"random": f"{buyer}-0-timeout", "text": "visible question"}
                           for buyer in visible]
        scenario["chatList"] += [
            {"userInfo": {"uid": buyer}, "lastMessage": {
                "type": 0, "from": {"role": "user", "uid": buyer},
                "msg_id": str(61001 + i), "content": "visible question"}}
            for i, buyer in enumerate(visible)]
        scenario["history"] = {"rejectBuyers": visible}
        scenario["steps"] = [{"action": "start"}] + [
            {"action": "poll", "advanceMs": 2100} for _ in range(14)]
        outage_steps = len(scenario["steps"])
        scenario["steps"].append({"action": "poll", "advanceMs": 2100, "history": {}})
        scenario["steps"].extend({"action": "poll", "advanceMs": 2100} for _ in range(4))
        results = self._run(scenario)
        before = [e["buyer_id"] for r in results[:outage_steps] for e in r["out"]["events"]]
        after = [e["buyer_id"] for r in results[outage_steps:] for e in r["out"]["events"]]
        self.assertEqual(before, [waiting])
        self.assertCountEqual(after, visible)
        self.assertGreater(len(results[outage_steps - 1]["panelPages"]), 1)

    def test_panel_event_reemits_after_official_arbitration_window(self):
        """官方预警收尾统一（用户权威标准：平台提示=完成标准；抖音
        sessionSignal/SKIPPED 重接纳同构）：panel 事件投出后 Python 侧可能
        失败且无结果反馈，此前同一 buyer+mid 被 panelKnown/emitted 永久去
        重——面板行仍在（平台仍认定未回复）也永不重投，预警会话卡死。
        超过 PANEL_REEMIT_MS 后允许重新投递；窗口期内保持去重（Python 层
        durable 账本对已 SENT 消息永久去重兜底，不会重复发送）。"""
        results = self._run(self._panel_scenario(
            [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
             {"action": "poll"}, {"action": "poll"},
             {"action": "poll", "advanceMs": 130000},
             {"action": "poll"}, {"action": "poll"}]))
        counts = [len(r["out"]["events"]) for r in results]
        self.assertEqual(counts, [0, 0, 0, 1, 0, 0, 0, 1])
        emitted = [e for r in results for e in r["out"]["events"]]
        self.assertEqual(len(emitted), 2)
        self.assertEqual(emitted[0]["message_id"], "90071992547409931")
        self.assertEqual(emitted[1]["message_id"], "90071992547409931")
        self.assertGreater(emitted[1]["seq"], emitted[0]["seq"])
        for result in results:
            self._assert_contract(result["out"])

    def test_panel_read_can_recover_after_its_own_deadline(self):
        scenario = self._panel_scenario([])
        scenario["virtualTimers"] = True
        scenario["panel"]["hold"] = True
        scenario["steps"] = [
            {"action": "start"}, {"action": "poll"},
            {"action": "poll", "advanceMs": 6000},
            {"action": "poll", "advanceMs": 14000},
            {"action": "poll", "advanceMs": 8000, "resolvePanel": True},
            {"action": "poll"}, {"action": "poll"},
        ]
        results = self._run(scenario)
        self.assertEqual(results[-1]["panelPages"], [1, 1])
        self.assertEqual(results[-1]["panelAborted"], [True, False])
        events = [event for result in results for event in result["out"]["events"]]
        self.assertEqual([event["message_id"] for event in events], ["90071992547409931"])

    def test_slow_official_wait_list_recovers_one_verified_buyer_after_the_short_deadline(self):
        for case in ("slow", "renderer_busy", "shop_changed", "malformed", "stopped", "retry_expired"):
            with self.subTest(case=case):
                scenario = self._panel_scenario([])
                scenario["virtualTimers"] = True
                panel = {**scenario["panel"], "hold": True}
                scenario["panel"] = panel
                second = {"action": "poll", "advanceMs": 13999}
                if case == "malformed":
                    second["panel"] = {**panel, "errorCode": 700001}
                first_late = case == "renderer_busy"
                received = {"action": "poll", "advanceMs": 22365, "resolvePanel": True}
                if case == "shop_changed":
                    received["account"] = {"identity": {"shop_id": "123456", "operator_id": "987"}}
                elif case == "retry_expired":
                    received.update(advanceMs=30001, deferTimers=True)
                steps = [{"action": "start"}, {"action": "poll"},
                         {"action": "poll", "advanceMs": 6001, "deferTimers": first_late,
                          "resolvePanel": first_late}, second]
                if case == "stopped":
                    steps.append({"action": "stop", "cancelPanelReadOnIdentityStop": True})
                steps.extend([received, {"action": "poll"}, {"action": "poll"}])
                if case == "retry_expired":
                    steps.append({"action": "poll", "advanceMs": 6001})
                scenario["steps"] = steps
                results = self._run(scenario)
                events = [e for sample in results for e in sample["out"]["events"]]
                expected = ["90071992547409931"] if case in {"slow", "renderer_busy"} else []
                self.assertEqual([e["message_id"] for e in events], expected)
                if expected:
                    self.assertEqual(results[-1]["panelPages"][:2], [1, 1])
                    self.assertFalse(results[-1]["panelAborted"][1])
                if case == "stopped":
                    self.assertTrue(results[4]["panelAborted"][1])
                elif case == "retry_expired":
                    self.assertTrue(results[-1]["panelAborted"][2])

    def test_panel_history_can_recover_after_its_own_deadline(self):
        scenario = self._panel_scenario([])
        scenario["virtualTimers"] = True
        scenario["history"] = {"hold": True}
        scenario["steps"] = [
            {"action": "start"}, {"action": "poll"}, {"action": "poll"},
            {"action": "poll", "advanceMs": 4000},
            {"action": "poll", "advanceMs": 2000},
            {"action": "poll", "advanceMs": 5500, "resolveHistory": True},
            {"action": "poll"},
        ]
        results = self._run(scenario)
        self.assertEqual([request["aborted"] for request in results[-1]["requests"]], [True, False])
        events = [event for result in results for event in result["out"]["events"]]
        self.assertEqual([event["message_id"] for event in events], ["90071992547409931"])

    def test_product_recommendation_can_point_straight_to_the_pending_question(self):
        for case in ("exact", "only_card", "not_loaded", "new_reply", "newer_buyer", "broken", "foreign",
                     "muted", "automatic", "rich_text", "missing_pending", "wrong_native"):
            with self.subTest(case=case):
                scenario = self._panel_scenario([{"action": "start"}] + [{"action": "poll"}] * 6)
                cfg = scenario["cfg"]
                scenario["projectedPoll"] = build_source_script("poll", cfg["shopId"], cfg["operatorId"],
                    cfg["ownerToken"], cfg["documentEpoch"], platform="pinduoduo", account_script="account")
                panel = scenario["panel"]["rows"][0]
                question = {k: panel[k] for k in ("msg_id", "type", "content", "from", "to")}
                question["is_aut"] = 0
                older = dict(question, msg_id="90071992547409929", template_name="user_goods_card", manual_reply=1)
                card = dict(question, type=51, msg_id="90071992547409933", pre_msg_id=question["msg_id"],
                            template_name="mall_goods_recommend", content="[商品推荐]", no_unreply_hint=1,
                            info={"title": "推荐", "params": {}, "valid_time": 60, "goods_list": []})
                panel.update(card)
                history = [dict(card), dict(question), older]
                if case == "new_reply":
                    history.insert(0, dict(question, msg_id="90071992547409935", **{"from": card["to"], "to": card["from"]}))
                elif case == "newer_buyer":
                    history.insert(0, dict(question, msg_id="90071992547409935"))
                elif case == "broken":
                    history[0]["pre_msg_id"] = older["msg_id"]
                elif case == "foreign":
                    history[1]["from"] = {"role": "user", "uid": "111"}
                elif case == "muted":
                    history[1]["conv_silent"] = True
                elif case == "automatic":
                    history[1]["is_aut"] = 1
                elif case == "rich_text":
                    history[1]["context"] = {}
                elif case == "missing_pending":
                    panel["last_unreply_time"] = 0
                local = [older, dict(question), card]
                if case == "wrong_native":
                    local[1]["content"] = "另外一个文本"
                scenario["chatList"] = [] if case == "not_loaded" else [{"userInfo": {"uid": question["from"]["uid"]},
                    "lastMessage": card, "messageList": [card] if case == "only_card" else local}]
                if case == "exact":
                    scenario["chatList"][0]["unReplyTs"] = "1700000000"
                scenario["history"] = {"rows": history}
                events = [(e["message_id"], e["official_pending"]) for step in self._run(scenario) for e in step["out"]["events"]]
                expected = ([(question["msg_id"], "source_card_recovery")] if case in ("exact", "only_card")
                            else [(question["msg_id"], "1")] if case in ("not_loaded", "wrong_native") else [])
                self.assertEqual(events, expected)

    def test_product_recommendation_over_goods_entry_queues_the_original_question(self):
        for variant in ("exact", "not_loaded", "new_reply", "broken_link", "silent", "other_buyer", "local_changed"):
            with self.subTest(variant=variant):
                scenario = self._panel_scenario([{"action": "start"}] + [{"action": "poll"}] * 5)
                cfg = scenario["cfg"]
                scenario["projectedPoll"] = build_source_script("poll", cfg["shopId"], cfg["operatorId"],
                    cfg["ownerToken"], cfg["documentEpoch"], platform="pinduoduo", account_script="account")
                panel = scenario["panel"]["rows"][0]
                question = {k: panel[k] for k in ("msg_id", "type", "content", "from", "to")}
                question["is_aut"] = 0
                entry = dict(question, type=41, msg_id="90071992547409932", pre_msg_id=question["msg_id"],
                             template_name="user_source", no_unreply_hint=1, content="商品详情页",
                             info={"title": "来源", "goods_info": {}})
                card = dict(entry, type=51, msg_id="90071992547409933", pre_msg_id=entry["msg_id"],
                            template_name="mall_goods_recommend", content="[商品推荐]",
                            info={"title": "推荐", "params": {}, "valid_time": 60, "goods_list": []})
                panel.update(card)
                history = [card, entry, question]
                if variant == "broken_link":
                    entry["pre_msg_id"] = "123"
                elif variant == "silent":
                    entry["conv_silent"] = True
                elif variant == "other_buyer":
                    entry["from"] = {"role": "user", "uid": "123"}
                elif variant == "new_reply":
                    history.insert(0, dict(question, msg_id="90071992547409934", **{"from": card["to"], "to": card["from"]}))
                scenario["history"] = {"rows": history}
                # Vue omits is_aut on all three rows, while official history has zero.
                local = [{k: v for k, v in row.items() if k != "is_aut"} for row in [question, entry, card]]
                if variant == "local_changed":
                    local[1] = dict(local[1], pre_msg_id="123")
                scenario["chatList"] = [] if variant == "not_loaded" else [{
                    "userInfo": {"uid": question["from"]["uid"]}, "lastMessage": local[-1],
                    "messageList": local, "unReplyTs": "1700000000"}]
                events = [e for step in self._run(scenario) for e in step["out"]["events"]]
                found = [(e["message_id"], e["official_pending"]) for e in events if e["message_id"] == question["msg_id"]]
                if variant == "exact":
                    self.assertEqual([(e["message_id"], e["official_pending"]) for e in events],
                                     [(question["msg_id"], "source_card_recovery")])
                elif variant in ("not_loaded", "local_changed"):
                    self.assertEqual(found, [(question["msg_id"], "1")])
                else:
                    self.assertEqual(found, [])

    def test_production_poll_marks_only_official_pending_with_exact_local_source_card_history(self):
        for variant in ("exact", "newer_reply", "changed_predecessor", "no_incomplete_history"):
            with self.subTest(variant=variant):
                scenario = self._panel_scenario([{"action": "start"}] + [{"action": "poll"}] * 4)
                cfg = scenario["cfg"]
                scenario["projectedPoll"] = build_source_script("poll", cfg["shopId"], cfg["operatorId"],
                    cfg["ownerToken"], cfg["documentEpoch"], platform="pinduoduo", account_script="account")
                panel_row = scenario["panel"]["rows"][0]
                question = {key: panel_row[key] for key in ("msg_id", "type", "content", "from", "to")}
                tip = dict(question, msg_id="90071992547409933", pre_msg_id=question["msg_id"],
                           type=41, template_name="user_source", no_unreply_hint=1)
                echo = {"msg_id": "90071992547409930", "type": 0, "is_aut": 0, "content": "PRIVATE_OLD_SELLER",
                        "from": {"role": "mall_cs", "csid": "anonymous-label"},
                        "to": {"role": "user", "uid": panel_row["user_info"]["uid"]}}
                if variant == "newer_reply":
                    echo["msg_id"] = "90071992547409932"
                elif variant == "changed_predecessor":
                    tip["pre_msg_id"] = "90071992547409929"
                elif variant == "no_incomplete_history":
                    echo["from"]["mall_id"] = cfg["shopId"]
                scenario["chatList"][0].update(lastMessage=tip, messageList=[tip, question, echo])
                # The official response is independently verified, even when
                # the locally loaded conversation cannot support recovery.
                scenario["history"] = {"rows": [tip, question]}
                results = self._run(scenario)
                events = [e for result in results for e in result["out"]["events"]]
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0]["message_id"], question["msg_id"])
                self.assertEqual(events[0]["official_pending"], "source_card_recovery" if variant == "exact" else "1")
                self.assertNotIn("PRIVATE_", json.dumps(events))
                self.assertEqual(len(results[-1]["requests"]), 1)

    def test_production_poll_marks_image_recovery_only_for_current_scoped_pending_tail(self):
        for variant in ("exact", "wrong_shop", "newer_row", "no_countdown"):
            with self.subTest(variant=variant):
                scenario = self._panel_scenario([{"action": "start"}, {"action": "poll"}])
                cfg = scenario["cfg"]
                scenario["projectedPoll"] = build_source_script("poll", cfg["shopId"], cfg["operatorId"],
                    cfg["ownerToken"], cfg["documentEpoch"], platform="pinduoduo", account_script="account")
                row = scenario["panel"]["rows"][0]
                image = dict(row, type=1, content="https://chat-img.pddugc.com/PRIVATE_SAMPLE.png")
                if variant == "wrong_shop":
                    image["to"] = {"role": "mall_cs", "uid": "other-shop"}
                record = scenario["chatList"][0]
                record.update(lastMessage=image, messageList=[image],
                              unReplyTs="" if variant == "no_countdown" else "1000")
                if variant == "newer_row":
                    record["messageList"].append(dict(row, msg_id="90071992547409932"))
                scenario["panel"]["rows"] = []
                results = self._run(scenario)
                events = results[-1]["out"]["events"]
                if variant == "no_countdown":
                    self.assertEqual(events, [])
                else:
                    self.assertEqual(len(events), 1)
                    self.assertEqual(events[0]["message_id"], image["msg_id"])
                    self.assertEqual(events[0]["official_pending"],
                                     "image_tail_recovery" if variant == "exact" else "1")
                self.assertNotIn("PRIVATE_", json.dumps(events))

    def test_cold_waiting_video_requires_matching_official_history(self):
        for variant in ("original", "changed_media", "newer_buyer", "wrong_shop", "duplicate"):
            with self.subTest(variant=variant):
                scenario = self._panel_scenario([{"action":"start"}] + [{"action":"poll"}] * 7)
                cfg = scenario["cfg"]
                scenario["projectedPoll"] = build_source_script("poll", cfg["shopId"], cfg["operatorId"],
                    cfg["ownerToken"], cfg["documentEpoch"], platform="pinduoduo", account_script="account")
                panel = scenario["panel"]["rows"][0]
                panel.update(type=14, content="https://video3.yangkeduo.com/PRIVATE_CLIP.mp4",
                             info={"duration":4,"preview":{"url":"preview"}})
                head = dict(panel)
                rows = [head]
                if variant == "changed_media":
                    head["content"] = "https://video3.yangkeduo.com/OTHER.mp4"
                elif variant == "newer_buyer":
                    rows.insert(0, dict(head, msg_id="90071992547409945"))
                elif variant == "wrong_shop":
                    head["to"] = {"role":"mall_cs","uid":"777"}
                elif variant == "duplicate":
                    rows.append(dict(head))
                scenario.update(chatList=[], history={"rows": rows})
                events = [e for r in self._run(scenario) for e in r["out"]["events"]]
                self.assertEqual([(e["message_id"],e["official_pending"]) for e in events],
                    [(panel["msg_id"], "video_tail_recovery")] if variant == "original" else [])
                self.assertNotIn("PRIVATE_CLIP", json.dumps(events))

    def test_verified_video_waiting_on_page_reaches_existing_recovery_without_exposing_url(self):
        for variant in ("verified", "wrong_shop", "other_host", "no_duration", "newer_message", "no_countdown"):
            with self.subTest(variant=variant):
                scenario = self._panel_scenario([{"action": "start"}, {"action": "poll"}])
                cfg = scenario["cfg"]
                scenario["projectedPoll"] = build_source_script("poll", cfg["shopId"], cfg["operatorId"],
                    cfg["ownerToken"], cfg["documentEpoch"], platform="pinduoduo", account_script="account")
                row = scenario["panel"]["rows"][0]
                video = dict(row, type=14, content="https://video3.yangkeduo.com/PRIVATE_CLIP.mp4",
                             info={"duration": 3, "preview": {"url": "preview"}})
                if variant == "wrong_shop":
                    video["to"] = {"role": "mall_cs", "uid": "other"}
                if variant == "no_duration":
                    video["info"]["duration"] = 0
                if variant == "other_host":
                    video["content"] = "https://other.invalid/PRIVATE_CLIP.mp4"
                record = scenario["chatList"][0]
                record.update(lastMessage=video, messageList=[video],
                              unReplyTs="" if variant == "no_countdown" else "1000")
                if variant == "newer_message":
                    record["messageList"].append(dict(row, msg_id="90071992547409932"))
                scenario["panel"]["rows"] = []
                events = self._run(scenario)[-1]["out"]["events"]
                if variant == "no_countdown":
                    self.assertEqual(events, [])
                else:
                    self.assertEqual(len(events), 1)
                    self.assertEqual(events[0]["official_pending"],
                                     "video_tail_recovery" if variant == "verified" else "1")
                self.assertNotIn("PRIVATE_CLIP", json.dumps(events))

    def test_panel_rows_in_deduplication_window_do_not_exhaust_tail_reads(self):
        scenario = self._panel_scenario([])
        sample = scenario["panel"]["rows"][0]
        rows = []
        for index in range(5):
            buyer = str(9268985832 + index)
            rows.append({**sample, "msg_id": str(90071992547409931 + index),
                         "from": {"role": "user", "uid": buyer}, "user_info": {"uid": buyer}})
        scenario["chatList"] = [
            {"userInfo": row["user_info"], "lastMessage": {
                key: row[key] for key in ("type", "from", "msg_id", "content")}}
            for row in rows
        ]
        scenario["panel"] = {"rows": rows[:4]}
        scenario["steps"] = [
            {"action": "start"},
            {"action": "poll"},
            {"action": "poll"},
            {"action": "poll"},
            {"action": "poll", "advanceMs": 21000, "panel": {"rows": rows}},
            {"action": "poll", "advanceMs": 4001},
            {"action": "poll"},
        ]
        results = self._run(scenario)
        self.assertEqual([len(result["out"]["events"]) for result in results], [0, 0, 0, 4, 0, 0, 1])
        self.assertEqual([req["body"]["data"]["list"]["with"]["id"] for req in results[-1]["requests"]],
                         [row["user_info"]["uid"] for row in rows])
        self.assertEqual(results[-1]["out"]["events"][0]["message_id"], rows[-1]["msg_id"])

    def test_panel_retries_failed_deep_page_after_head_and_reaches_later_candidate(self):
        scenario = self._panel_scenario([])
        later = {**scenario["panel"], "more": False}
        continued = {"rows": [], "more": True}
        failure = {"success": False}
        page_results = [continued, continued, continued, failure, failure,
                        continued, continued, continued, later]
        scenario["steps"] = ([{"action": "start"}]
            + [{"action": "poll", "advanceMs": 21000, "panel": panel} for panel in page_results]
            + [{"action": "poll"}, {"action": "poll"}])
        results = self._run(scenario)
        self.assertEqual(results[-1]["panelPages"], [1, 2, 1, 3, 1, 1, 3, 1, 4])
        events = [event for row in results for event in row["out"]["events"]]
        self.assertEqual([(event["official_pending"], event["message_id"]) for event in events],
                         [("1", "90071992547409931")])
        self.assertIsNone(results[-1]["out"]["panel_coverage"])
        self.assertEqual(len(results[-1]["requests"]), 1)

    def test_panel_returns_to_early_pages_after_a_second_deep_failure(self):
        scenario = self._panel_scenario([
            {"action": "start"},
            {"action": "poll", "panel": {"rows": [], "more": True}},
            {"action": "poll", "advanceMs": 21000},
            {"action": "poll", "advanceMs": 21000},
            {"action": "poll", "advanceMs": 21000, "panel": {"success": False}},
            {"action": "poll", "advanceMs": 21000, "panel": {"rows": [], "more": True}},
            {"action": "poll", "advanceMs": 21000, "panel": {"success": False}},
            {"action": "poll", "advanceMs": 21000, "panel": {"rows": [], "more": True}},
            {"action": "poll", "advanceMs": 21000},
        ])
        result = self._run(scenario)
        self.assertEqual(result[-1]["panelPages"], [1, 2, 1, 3, 1, 3, 1, 2])
        self.assertFalse(any(row["out"]["events"] for row in result))

    def test_panel_candidate_on_later_page_uses_the_same_tail_verification(self):
        scenario = self._panel_scenario([])
        later = {**scenario["panel"], "more": False}
        scenario["steps"] = [
            {"action": "start"},
            {"action": "poll", "panel": {"rows": [], "more": True}},
            {"action": "poll", "advanceMs": 21000, "panel": later},
            {"action": "poll"},
            {"action": "poll"},
            {"action": "poll", "advanceMs": 21000, "panel": {"rows": [], "more": False}},
            {"action": "poll", "advanceMs": 21000},
        ]
        results = self._run(scenario)
        self.assertEqual(results[-1]["panelPages"], [1, 2, 1, 1])
        events = [event for row in results for event in row["out"]["events"]]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["official_pending"], "1")
        self.assertEqual(events[0]["message_id"], "90071992547409931")

    def test_verified_empty_panel_retires_retained_candidates(self):
        results = self._run(self._panel_scenario([
            {"action": "start"}, {"action": "poll"}, {"action": "poll"}, {"action": "poll"},
            {"action": "poll", "advanceMs": 130000, "panel": {"rows": []}},
            {"action": "poll"}, {"action": "poll"},
        ]))
        self.assertEqual(sum(len(row["out"]["events"]) for row in results), 1)
        last = results[-1]["out"]
        self.assertEqual(last["panel_candidates"], 0)
        self.assertIn("PANEL_SAMPLE_CURRENT", last["panel_diag"])
        self.assertEqual(last["events"], [])

    def test_complete_panel_coverage_preserves_filtered_hints_and_rejects_partial_reads(self):
        scenario = self._panel_scenario([])
        first = dict(scenario["panel"]["rows"][0], type=31, no_unreply_hint=1)
        second = {**first, "user_info": {"uid": "123"}, "from": {"role": "user", "uid": "123"}}
        scenario["chatList"] = []
        scenario["steps"] = [
            {"action": "start"},
            {"action": "poll", "panel": {"rows": [first], "more": False}}, {"action": "poll"},
            {"action": "poll", "advanceMs": 21000, "panel": {"rows": [second], "more": False}}, {"action": "poll"},
            {"action": "poll", "advanceMs": 21000, "panel": {"rows": [], "more": True}}, {"action": "poll"},
        ]
        results = [item["out"] for item in self._run(scenario)]
        self.assertIsNone(results[2]["panel_coverage"])
        self.assertEqual(results[4]["panel_candidates"], 0)
        self.assertEqual(json.loads(results[4]["panel_coverage"]), [1700000000000, ["9268985832", "123"]])
        self.assertIsNone(results[6]["panel_coverage"])

    def test_panel_coverage_keeps_pending_buyers_from_the_live_page(self):
        scenario = self._panel_scenario([])
        scenario["dom"] = [[{"random": "567-0-timeout"}]]
        scenario["chatList"] = []
        empty_panel = {"rows": [], "more": False}
        scenario["steps"] = [
            {"action": "start"},
            {"action": "poll", "panel": empty_panel}, {"action": "poll"},
            {"action": "poll", "advanceMs": 21000, "panel": empty_panel},
            {"action": "poll", "chatList": [{"userInfo": {"uid": "456"}, "unReplyTs": "1700000000123"}]},
        ]
        result = self._run(scenario)[-1]["out"]
        self.assertEqual(result["panel_candidates"], 0)
        cutoff, present_buyers = json.loads(result["panel_coverage"])
        self.assertEqual(cutoff, 1700000000000)
        self.assertCountEqual(present_buyers, ["456", "567"])

    def test_panel_coverage_excludes_only_verified_merchant_session_markers(self):
        scenario = self._panel_scenario([])
        session = "session_merchant_a"
        scenario["dom"] = [[{"random": f"{session}-0-unTimeout"}]]
        marker = {"userInfo": {"uid": session}, "unReplyTs": "", "lastMessage": {
            "type": 0, "from": {"role": "mall_cs", "uid": "348438542"},
            "to": {"role": "session", "uid": session},
        }}
        buyer = {"userInfo": {"uid": "456"}, "unReplyTs": "1700000000123"}
        scenario["chatList"] = [marker, buyer]
        empty_panel = {"rows": [], "more": False}
        not_a_session = {**marker, "lastMessage": {
            **marker["lastMessage"], "to": {"role": "user", "uid": session},
        }}
        scenario["steps"] = [
            {"action": "start"},
            {"action": "poll", "panel": empty_panel}, {"action": "poll"},
            {"action": "poll", "advanceMs": 21000, "panel": empty_panel}, {"action": "poll"},
            {"action": "poll", "chatList": [not_a_session, buyer]},
        ]
        results = [item["out"] for item in self._run(scenario)]
        self.assertIsNotNone(results[4]["panel_coverage"])
        self.assertEqual(json.loads(results[4]["panel_coverage"]), [1700000000000, ["456"]])
        self.assertIsNone(results[5]["panel_coverage"])

    def test_panel_reemits_when_dom_channel_emitted_same_buyer_first(self):
        """跨通道去重锁死回归（2026-11-26 生产实锤）：emit/pageEmit 写
        st.emitted 但从不写 panelEmittedAt——panelEmit 的 seen 把跨通道
        记录计入后，重投窗口条件因 lastAt 缺失恒不满足，官方面板行仍在
        （diag 反复 panel-verified-true）也恒 ev=0，截图两条待回复 20-38
        分钟无人应答。修复后：面板通道去重只认 panelEmittedAt，跨通道
        先投（DOM 实时 '0'）不再锁死官方面板 '1' 重投。"""
        scenario = self._panel_scenario(
            [{"action": "start"},
             {"action": "poll",
              "mutate": [{"add": {"random": "9268985832-0-reply",
                                  "text": "PRIVATE_BODY"}}]},
             {"action": "poll"}, {"action": "poll"}, {"action": "poll"}])
        # 提供 DOM 列表使 mutate 能真正加入会话项并触发 DOM emit 路径；
        # 占位会话无 chatList 行，baseline 不吸收 buyer 的 mid。
        scenario["dom"] = [[{"random": "other-0-all", "text": ""}]]
        results = self._run(scenario)
        emitted = [e for r in results for e in r["out"]["events"]]
        self.assertEqual(len(emitted), 2)
        self.assertEqual(emitted[0]["official_pending"], "0")
        self.assertEqual(emitted[0]["message_id"], "90071992547409931")
        self.assertEqual(emitted[1]["official_pending"], "1")
        self.assertEqual(emitted[1]["message_id"], "90071992547409931")
        self.assertGreater(emitted[1]["seq"], emitted[0]["seq"])
        for result in results:
            self._assert_contract(result["out"])

    def _panel_warn_scenario(self, steps, *, anchor="90071992547409930"):
        """真机终局三（3926389128，2026-11-26）同构：官方面板行本身是
        t=8 售后托管/纠纷预警卡（content=平台文案），买家真实诉求压在
        卡下方。生产层权威语义（锚点=最后买家消息）下预警卡 msg_id 不在
        聊天区买家消息模型里，锚点死等 ANCHOR_LAZY_LOAD_EXHAUSTED——
        事件锚点必须改取 history 中卡下方最后买家消息，预警卡只作尾核验
        与去重键。"""
        scenario = self._panel_scenario(steps)
        buyer = "9268985832"
        shop = "348438542"
        scenario["panel"]["rows"][0] = {
            "msg_id": "90071992547409931", "type": 8,
            "template_name": "aftersales_hosting_warning_card",
            "content": "请尽快解决售后问题，避免平台介入退款",
            "last_unreply_time": 60,
            "from": {"role": "user", "uid": buyer},
            "to": {"role": "mall_cs", "uid": shop, "mall_id": shop},
            "user_info": {"uid": buyer}}
        scenario["history"] = {"rows": [
            {"msg_id": "90071992547409931", "type": 8,
             "template_name": "aftersales_hosting_warning_card",
             "content": "请尽快解决售后问题，避免平台介入退款",
             "from": {"role": "user", "uid": buyer},
             "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}},
            {"msg_id": anchor, "type": 8, "content": "我要退货退款",
             "from": {"role": "user", "uid": buyer},
             "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}}]}
        return scenario

    def test_hosting_warning_card_tail_anchors_to_buyer_complaint(self):
        """预警卡尾会话必须可回复（用户标准：此类提示要理解回复/安慰，
        避免记入回复率）：事件锚点=卡下方买家诉求 msg_id，而非预警卡
        msg_id。"""
        steps = [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
                 {"action": "poll"}, {"action": "poll"}]
        results = self._run(self._panel_warn_scenario(steps))
        emitted = [e for r in results for e in r["out"]["events"]]
        self.assertEqual(len(emitted), 1)
        self.assertEqual(emitted[0]["message_id"], "90071992547409930")
        diag = " ".join(r["out"].get("panel_diag", "") for r in results)
        self.assertIn("panel-anchor", diag)
        for result in results:
            self._assert_contract(result["out"])

    def test_service_warning_directly_linked_to_plain_buyer_text_uses_that_text(self):
        steps = [{"action": "start"}] + [{"action": "poll"}] * 5
        for case in ("linked", "older_buyer", "merchant_between", "broken_link", "silent",
                     "different_buyer", "manual_source", "unknown_card_shape", "newer_text"):
            with self.subTest(case=case):
                scenario = self._panel_warn_scenario(steps)
                rows = scenario["history"]["rows"]
                warning, question = rows
                warning.update(template_name="service_todo_warning", content="[店铺服务待办]",
                               pre_msg_id=question["msg_id"], is_aut=0,
                               info={"title": "服务待办", "text_list": [], "goods_info": {}, "mbtn_list": []})
                question.update(type=0, is_aut=0, content="买家咨询商品")
                scenario["panel"]["rows"][0].update(warning)
                if case == "older_buyer":
                    rows.append(dict(question, msg_id="90071992547409929", content="前一条咨询"))
                elif case == "merchant_between":
                    merchant = dict(question, msg_id="90071992547409929", content="已经回复")
                    merchant["from"], merchant["to"] = question["to"], question["from"]
                    question["msg_id"] = "90071992547409928"
                    warning["pre_msg_id"] = merchant["msg_id"]
                    rows.insert(1, merchant)
                elif case == "broken_link":
                    warning["pre_msg_id"] = "90071992547409927"
                elif case == "silent":
                    warning["conv_silent"] = True
                elif case == "different_buyer":
                    question["from"] = {"role": "user", "uid": "987654321"}
                elif case == "manual_source":
                    question["manual_reply"] = 1
                elif case == "unknown_card_shape":
                    del warning["info"]["mbtn_list"]
                elif case == "newer_text":
                    rows.insert(0, dict(question, msg_id="90071992547409932", content="新问题"))
                results = self._run(scenario)
                events = [event for result in results for event in result["out"]["events"]]
                anchors = [event["message_id"] for event in events]
                if case in ("linked", "older_buyer"):
                    self.assertEqual(anchors, [question["msg_id"]])
                    self.assertEqual(events[0]["official_pending"], "1")
                else:
                    self.assertNotIn(question["msg_id"], anchors)

    def test_hosted_warning_routes_the_exact_after_sales_application_to_review(self):
        steps = [{"action": "start"}] + [{"action": "poll"}] * 5
        for variant in ("linked", "wrong_shop", "other_buyer", "broken_head", "broken_warning",
                        "duplicate", "new_buyer_question", "silent_warning", "automatic_head",
                        "prior_manual_action", "no_reply_hint", "missing_apply", "legacy"):
            with self.subTest(variant=variant):
                scenario = self._panel_warn_scenario(steps)
                scenario["cfg"]["consultationReview"] = variant != "legacy"
                rows = scenario["history"]["rows"]
                head, warning = rows
                warning_id = warning["msg_id"]
                card_id = "90071992547409929"
                head.update(pre_msg_id=warning_id, is_aut=0)
                warning.update(template_name="service_todo_warning", pre_msg_id=card_id, is_aut=0,
                               content="[售后处理提醒]")
                card = dict(warning, msg_id=card_id, type=64, template_name="apply_for_consultation_card_new",
                            content="[售后咨询]", biz_context={"order_sn": "test-order", "after_sales_id": "test-case"},
                            info={"data": {"apply_info": {}}})
                card.pop("pre_msg_id")
                rows.append(card)
                if variant == "wrong_shop":
                    warning["to"] = {"uid": "798", "role": "mall_cs"}
                elif variant == "other_buyer":
                    card["from"] = {"uid": "798", "role": "user"}
                elif variant == "broken_head":
                    head["pre_msg_id"] = card_id
                elif variant == "broken_warning":
                    warning["pre_msg_id"] = "123"
                elif variant == "duplicate":
                    rows.append(dict(card))
                elif variant == "new_buyer_question":
                    rows.insert(0, dict(head, type=0, msg_id="90071992547409932",
                                        template_name=None, content="咨询商品"))
                elif variant == "silent_warning":
                    warning["conv_silent"] = True
                elif variant == "automatic_head":
                    head["is_aut"] = 1
                elif variant == "prior_manual_action":
                    warning["manual_reply"] = 1
                elif variant == "no_reply_hint":
                    card["no_unreply_hint"] = 1
                elif variant == "missing_apply":
                    card["info"] = {}
                scenario["panel"]["rows"][0].update(head)
                results = self._run(scenario)
                events = [item for result in results for item in result["out"]["events"]]
                review = [item["message_id"] for item in events if item["official_pending"] == "consultation_review"]
                self.assertEqual(review, [head["msg_id"]] if variant == "linked" else [])
                if variant == "linked":
                    self.assertEqual(len(events), 1)

    def test_linked_after_sales_card_is_exposed_as_review_only_for_the_new_bridge(self):
        steps = [{"action": "start"}] + [{"action": "poll"}] * 5
        for case in ("linked", "legacy_bridge", "unlinked", "newer_buyer_text"):
            with self.subTest(case=case):
                scenario = self._panel_warn_scenario(steps)
                warning, card = scenario["history"]["rows"]
                warning.update(template_name="service_todo_warning", is_aut=0, pre_msg_id=card["msg_id"])
                scenario["panel"]["rows"][0]["template_name"] = warning["template_name"]
                card.update(type=64, template_name="apply_for_consultation_card_new", is_aut=0,
                            content="[synthetic after-sales consultation]",
                            biz_context={"order_sn": "test-order", "after_sales_id": "test-case"},
                            info={"data": {"apply_info": {"label": "synthetic"}}})
                if case != "legacy_bridge":
                    scenario["cfg"]["consultationReview"] = True
                if case == "unlinked":
                    warning["pre_msg_id"] = "90071992547409929"
                elif case == "newer_buyer_text":
                    source = dict(card, type=0, msg_id="90071992547409933", content="synthetic buyer question")
                    scenario["history"]["rows"].insert(0, source)
                results = self._run(scenario)
                events = [item for result in results for item in result["out"]["events"]]
                if case == "newer_buyer_text":
                    self.assertEqual(events, [])
                else:
                    self.assertEqual([item["official_pending"] for item in events],
                                     ["consultation_review" if case == "linked" else "1"])
                    self.assertEqual(events[0]["message_id"], warning["msg_id"])

    def test_verified_silent_panel_reports_the_linked_notice_without_queueing_a_reply(self):
        for variant in ('exact', 'broken_notice_link', 'different_buyer', 'unsupported_flag', 'legacy'):
            with self.subTest(variant=variant):
                scenario, question, entry, notice = self._linked_silent_panel()
                if variant == 'broken_notice_link':
                    notice['pre_msg_id'] = question['msg_id']
                elif variant == 'different_buyer':
                    entry['from'] = dict(entry['from'], uid='12345')
                elif variant == 'unsupported_flag':
                    notice['conv_silent'] = 1
                elif variant == 'legacy':
                    scenario['cfg']['silentRecommendationReview'] = False
                scenario['history'] = {'rows': [notice, entry, question]}
                results = self._run(scenario)
                events = [(e['message_id'], e['official_pending']) for r in results for e in r['out']['events']]
                self.assertEqual(events, [(notice['msg_id'], 'silent_recommendation_review')] if variant == 'exact' else [])
                for r in results:
                    self._assert_contract(r['out'])

    def test_explicit_platform_silence_can_reference_the_buyer_without_a_product_card(self):
        for case in ("linked", "foreign_buyer", "wrong_link", "not_explicit", "later_merchant", "legacy"):
            with self.subTest(case=case):
                scenario, question, _, notice = self._linked_silent_panel()
                notice["pre_msg_id"] = question["msg_id"]
                history = [notice, question]
                if case == "wrong_link":
                    notice["pre_msg_id"] = "20"
                elif case == "foreign_buyer":
                    notice["from"] = dict(notice["from"], uid="12345")
                elif case == "not_explicit":
                    notice["conv_silent"] = 1
                elif case == "later_merchant":
                    history.insert(0, dict(self._history_outgoing(), msg_id="90071992547409935"))
                elif case == "legacy":
                    scenario["cfg"]["silentRecommendationReview"] = False
                scenario["history"] = {"rows": history}
                result = self._run(scenario)
                events = [(e["message_id"], e["official_pending"]) for step in result for e in step["out"]["events"]]
                self.assertEqual(events, [(notice["msg_id"], "silent_recommendation_review")] if case == "linked" else [])

    def test_same_panel_question_can_resume_after_platform_silence_changes(self):
        for variant in ('released', 'still_silent', 'later_merchant', 'legacy_release'):
            with self.subTest(variant=variant):
                scenario, question, entry, notice = self._linked_silent_panel()
                review = variant != 'legacy_release'
                scenario['cfg']['silentRecommendationReview'] = review
                scenario['history'] = {'rows': [notice, entry, question]}
                current = [notice, entry, question] if variant == 'still_silent' else [entry, question]
                if variant == 'later_merchant':
                    current = [dict(self._history_outgoing(), msg_id='90071992547409934',
                                    to={'role': 'user', 'uid': question['from']['uid']}), *current]
                scenario['steps'] += [{'action': 'poll', 'advanceMs': 130000, 'history': {'rows': current}},
                                      {'action': 'poll'}, {'action': 'poll'}, {'action': 'poll'}]
                results = self._run(scenario)
                events = [(e['message_id'], e['official_pending']) for r in results for e in r['out']['events']]
                notice_event = (notice['msg_id'], 'silent_recommendation_review')
                expected = [notice_event] if review else []
                if variant in ('released', 'legacy_release'):
                    expected.append((question['msg_id'], '1'))
                elif variant == 'still_silent':
                    expected.append(notice_event)
                self.assertEqual(events, expected)
                self.assertGreaterEqual(len(results[-1]['requests']), 2)

    def _linked_silent_panel(self):
        scenario = self._panel_scenario([{'action': 'start'}, *[{'action': 'poll'} for _ in range(5)]])
        scenario['cfg']['silentRecommendationReview'] = True
        panel = scenario['panel']['rows'][0]
        question = {k: panel[k] for k in ('msg_id', 'type', 'content', 'from', 'to')}
        question['is_aut'] = 0
        entry = dict(question, msg_id='90071992547409932', pre_msg_id=question['msg_id'],
                     type=41, template_name='user_source', no_unreply_hint=1, content='[来源]')
        notice = self._robot_system_hint(pre_msg_id=entry['msg_id'])
        return scenario, question, entry, notice

    def test_robot_hint_superseding_buyer_text_marks_session_silent(self):
        """真机终局（2026-11-26 CDP 铁证：dispatch IMSDKSendMsgWithConv 返回
        httperror + toast「机器人 [请为机器人配置问题答案]」）：买家文本
        （msg_id 较小）之后压着平台机器人系统提示卡与 user_source 来源卡
        （msg_id 更大，数组降序/升序均然）的会话=平台静默（conv_silent，
        发送通道关闭，聊天区不渲染、聚焦切换无效皆为表象）。此类会话是
        「正确的不回复」：不投递（否则面板行仍在→120s 重投→FOCUS 死循
        环），diag 留痕供人工处理。cm6 时代「放行投递」的预期被真机证据
        推翻。"""
        steps = [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
                 {"action": "poll"}, {"action": "poll"},
                 {"action": "poll", "advanceMs": 130000}, {"action": "poll"}]
        scenario = self._panel_scenario(steps)
        buyer = "9268985832"
        shop = "348438542"
        scenario["history"] = {"rows": [
            self._robot_system_hint(),
            {"msg_id": "90071992547409932", "type": 41, "template_name": "user_source",
             "no_unreply_hint": 1, "is_aut": 0, "content": "[来源]",
             "from": {"role": "user", "uid": buyer},
             "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}},
            {"msg_id": "90071992547409931", "type": 0, "content": "PRIVATE_BODY",
             "from": {"role": "user", "uid": buyer},
             "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}}]}
        results = self._run(scenario)
        # 含跨重投窗口：该会话永不投递（silent 标记持久）。
        self.assertEqual(sum(len(r["out"]["events"]) for r in results), 0)
        diag = " ".join(r["out"].get("panel_diag", "") for r in results)
        self.assertIn("panel-silent", diag)
        for result in results:
            self._assert_contract(result["out"])

    def test_hint_card_older_than_buyer_text_still_admits(self):
        """正常可回复形态：机器人提示卡/来源卡的 msg_id 数值小于买家文本
        （提示卡在买家消息之前产生），买家文本是最新消息——平台未静默，
        照常投递。"""
        steps = [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
                 {"action": "poll"}, {"action": "poll"}]
        scenario = self._panel_scenario(steps)
        buyer = "9268985832"
        shop = "348438542"
        scenario["history"] = {"rows": [
            {"msg_id": "90071992547409931", "type": 0, "content": "PRIVATE_BODY",
             "from": {"role": "user", "uid": buyer},
             "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}},
            {"msg_id": "90071992547409930", "type": 41, "template_name": "user_source",
             "no_unreply_hint": 1, "is_aut": 0, "content": "[来源]",
             "from": {"role": "user", "uid": buyer},
             "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}},
            self._robot_system_hint(msg_id="90071992547409929")]}
        results = self._run(scenario)
        self.assertEqual(sum(len(r["out"]["events"]) for r in results), 1)
        diag = " ".join(r["out"].get("panel_diag", "") for r in results)
        self.assertNotIn("panel-silent", diag)
        for result in results:
            self._assert_contract(result["out"])

    def test_confirming_option_card_above_buyer_text_still_admits(self):
        """真机（2026-11-26，4705316197「有弹力吗」）：type=64 机器人选项
        确认卡 merchant_robot_confirming_option_card（content="[请为机器人
        配置问题答案]"，confirming_status=confirming）压在买家文本之后。
        与 t=31 静默卡同族但无 conv_silent（发送通道未关，该会话此前
        mall_cs 回复成功过）——必须放行核验进入自动回复，否则真实买家
        被卡死。"""
        steps = [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
                 {"action": "poll"}, {"action": "poll"}]
        scenario = self._panel_scenario(steps)
        buyer = "9268985832"
        shop = "348438542"
        scenario["history"] = {"rows": [
            {"msg_id": "90071992547409934", "type": 64,
             "template_name": "merchant_robot_confirming_option_card",
             "no_unreply_hint": 1, "is_aut": 0,
             "content": "[请为机器人配置问题答案]",
             "info": {"key": "merchant-robot-confirming-option-card",
                      "data": {"confirming_status": "confirming"}},
             "from": {"role": "user", "uid": buyer},
             "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}},
            {"msg_id": "90071992547409931", "type": 0, "content": "PRIVATE_BODY",
             "from": {"role": "user", "uid": buyer},
             "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}}]}
        results = self._run(scenario)
        self.assertEqual(sum(len(r["out"]["events"]) for r in results), 1)
        diag = " ".join(r["out"].get("panel_diag", "") for r in results)
        self.assertNotIn("panel-silent", diag)
        for result in results:
            self._assert_contract(result["out"])

    def test_robot_hint_without_conv_silent_is_not_marked_silent(self):
        """静默判定以平台 conv_silent 标志为准：t=31 机器人提示卡缺省
        conv_silent（或 false）时发送通道未关，照常投递（失败由官方候选
        退避语义兜底），不得凭卡类型推断静默。"""
        steps = [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
                 {"action": "poll"}, {"action": "poll"}]
        scenario = self._panel_scenario(steps)
        buyer = "9268985832"
        shop = "348438542"
        scenario["history"] = {"rows": [
            self._robot_system_hint(conv_silent=False),  # 发送通道未关
            {"msg_id": "90071992547409931", "type": 0, "content": "PRIVATE_BODY",
             "from": {"role": "user", "uid": buyer},
             "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}}]}
        results = self._run(scenario)
        self.assertEqual(sum(len(r["out"]["events"]) for r in results), 1)
        diag = " ".join(r["out"].get("panel_diag", "") for r in results)
        self.assertNotIn("panel-silent", diag)
        for result in results:
            self._assert_contract(result["out"])

    def test_panel_reaches_buyer_beneath_three_verified_platform_notes(self):
        steps = [{"action": "start"}] + [{"action": "poll"}] * 5
        for variant in ("valid", "text_notice", "manual", "unknown_payment", "locked_robot", "foreign", "new_answer"):
            with self.subTest(variant=variant):
                scenario = self._panel_scenario(steps)
                question = self._history_incoming()
                question["from"]["uid"] = "9268985832"
                robot = self._robot_system_hint(msg_id="90071992547409935", conv_silent=False,
                    template_name="merchant_robot_system_hint_to_merchant_button_middle")
                origin = dict(question, msg_id="90071992547409934", type=41,
                              template_name="user_source", no_unreply_hint=1, is_aut=0)
                payment = dict(self._history_outgoing(), msg_id="90071992547409933", type=31,
                    content="为保障您的购物权益和资金安全，请联系商家客服使用小额打款或小额收款。请勿在其他平台与商家进行资金往来！",
                    no_unreply_hint=1, is_aut=0, info={"version": 1, "mall_item_content": [{"type": "menu_item"}]})
                payment["to"]["uid"] = "9268985832"
                rows = [robot, origin, payment, question]
                if variant == "text_notice":
                    robot["template_name"] = "merchant_robot_system_hint_to_merchant_alone_text"
                    robot.pop("is_aut")
                elif variant == "manual":
                    payment["manual_reply"] = 1
                elif variant == "unknown_payment":
                    payment["info"]["version"] = 2
                elif variant == "locked_robot":
                    robot["conv_silent"] = True
                elif variant == "foreign":
                    payment["to"]["uid"] = "foreign"
                elif variant == "new_answer":
                    answer = self._history_outgoing()
                    answer["to"]["uid"] = "9268985832"
                    rows.insert(-1, answer)
                scenario["history"] = {"rows": rows}
                results = self._run(scenario)
                emitted = [event["message_id"] for result in results for event in result["out"]["events"]]
                self.assertEqual(emitted, [question["msg_id"]] if variant in ("valid", "text_notice") else [])

    def test_work_order_retry_recovers_a_buyer_question_under_two_slow_platform_notices(self):
        scenario = self._panel_scenario([])
        question = dict(scenario["panel"]["rows"][0], is_aut=0)
        question.pop("last_unreply_time")
        robot = self._robot_system_hint(msg_id="90071992547409932", conv_silent=False,
            pre_msg_id=question["msg_id"], template_name="merchant_robot_system_hint_to_merchant_alone_text")
        task = dict(robot, msg_id="90071992547409933", pre_msg_id=robot["msg_id"],
                    template_name="service_todo_system_hint")
        scenario["panel"]["rows"] = [dict(task, last_unreply_time=60, user_info=question["user_info"])]
        scenario["chatList"][0].update(lastMessage=task, unReplyTs="2026-12-04T06:26:06")
        scenario["virtualTimers"] = True
        scenario["history"] = {"hold": True, "rows": [task, robot, question]}
        scenario["steps"] = [
            {"action": "start"}, {"action": "poll"}, {"action": "poll"},
            {"action": "poll", "advanceMs": 4000}, {"action": "poll", "advanceMs": 2000},
            {"action": "poll", "advanceMs": 8000, "resolveHistory": True}, {"action": "poll"},
        ]
        results = self._run(scenario)
        self.assertEqual([r["aborted"] for r in results[-1]["requests"]], [True, False])
        events = [e for result in results for e in result["out"]["events"]]
        self.assertEqual([(e["message_id"], e["official_pending"]) for e in events], [(question["msg_id"], "1")])

        scenario["steps"][-2]["advanceMs"] = 20001
        expired = self._run(scenario)
        self.assertTrue(all(r["aborted"] for r in expired[-1]["requests"]))
        self.assertFalse(any(result["out"]["events"] for result in expired))

    def test_slow_guide_history_recovers_the_linked_question_when_the_renderer_is_busy(self):
        scenario = self._panel_scenario([])
        question = dict(scenario["panel"]["rows"][0], is_aut=0)
        question.pop("last_unreply_time")
        entry = dict(question, type=41, msg_id="90071992547409932", pre_msg_id=question["msg_id"],
                     template_name="user_source", no_unreply_hint=1, content="商品详情来源")
        guide = dict(question, type=31, msg_id="90071992547409933", pre_msg_id=entry["msg_id"],
                     template_name="guide_merchant_tips", no_unreply_hint=1,
                     info={"version": 1, "mall_item_content": [{"type": "text"}, {"type": "menu_item"}]},
                     content="您好像还没有配置消费者问到的常见问题回答，为了提升您的接待效率、减少顾客流失，建议您尽快完善此配置 立即配置")
        scenario["panel"]["rows"] = [dict(guide, last_unreply_time=60)]
        scenario["chatList"] = []
        scenario["virtualTimers"] = True
        scenario["history"] = {"hold": True, "rows": [guide, entry, question]}
        for defer_timer in (False, True):
            with self.subTest(defer_timer=defer_timer):
                scenario["steps"] = [
                    {"action": "start"}, {"action": "poll"}, {"action": "poll"},
                    {"action": "poll", "advanceMs": 4001, "deferTimers": defer_timer, "resolveHistory": defer_timer},
                    {"action": "poll", "advanceMs": 2000},
                    {"action": "poll", "advanceMs": 12537, "resolveHistory": True}, {"action": "poll"},
                ]
                results = self._run(scenario)
                events = [e["message_id"] for sample in results for e in sample["out"]["events"]]
                self.assertEqual(events, [question["msg_id"]])
                self.assertFalse(results[-1]["requests"][-1]["aborted"])

    def test_service_todo_panel_requires_the_exact_current_question_chain(self):
        steps = [{"action": "start"}] + [{"action": "poll"}] * 5
        for variant in ("valid", "single_notice", "single_answered", "single_form", "older_silent", "unlinked", "answered", "foreign",
                        "silent", "unknown_card", "stale_panel"):
            with self.subTest(variant=variant):
                scenario = self._panel_scenario(steps)
                question = dict(scenario["panel"]["rows"][0], is_aut=0)
                question.pop("last_unreply_time")
                robot = self._robot_system_hint(
                    msg_id="90071992547409932", conv_silent=False,
                    pre_msg_id=question["msg_id"], template_name="merchant_robot_system_hint_to_merchant_alone_text")
                second = dict(robot, msg_id="90071992547409933", pre_msg_id=robot["msg_id"],
                              template_name="service_todo_system_hint")
                tip = dict(second, msg_id="90071992547409934", pre_msg_id=second["msg_id"])
                panel = dict(tip, last_unreply_time=60, user_info=question["user_info"])
                rows = [tip, second, robot, question]
                if variant.startswith("single_"):
                    rows = [second, robot, question]
                    tip = second
                    panel = dict(tip, last_unreply_time=60, user_info=question["user_info"])
                    if variant == "single_answered":
                        rows.insert(0, dict(self._history_outgoing(), msg_id="90071992547409935",
                                            to={"role": "user", "uid": question["from"]["uid"]}))
                    elif variant == "single_form":
                        rows[-1] = dict(question, type=64, template_name="apply_for_consultation_card_new")
                elif variant == "older_silent":
                    rows.append(dict(robot, msg_id="90071992547409930", conv_silent=True,
                                     template_name="mall_robot_man_intervention_and_restart"))
                elif variant == "unlinked":
                    second["pre_msg_id"] = question["msg_id"]
                elif variant == "answered":
                    answer = dict(self._history_outgoing(), msg_id="90071992547409935",
                                  to={"role": "user", "uid": question["from"]["uid"]})
                    rows.insert(0, answer)
                elif variant == "foreign":
                    second["to"] = {"uid": "123", "role": "mall_cs"}
                elif variant == "silent":
                    robot["conv_silent"] = True
                elif variant == "unknown_card":
                    robot["template_name"] = "unverified_notice"
                elif variant == "stale_panel":
                    panel["content"] = "synthetic outdated panel text"
                scenario["panel"]["rows"] = [panel]
                scenario["chatList"][0].update(lastMessage=tip, unReplyTs="2026-11-28T00:00:00")
                scenario["history"] = {"rows": rows}
                scenario["captureServiceProof"] = question["from"]["uid"]
                results = self._run(scenario)
                emitted = [event for result in results for event in result["out"]["events"]]
                self.assertEqual([event["message_id"] for event in emitted],
                                 [question["msg_id"]] if variant in ("valid", "single_notice", "older_silent") else [])
                if variant == "single_notice":
                    official = results[-1].get("serviceProof")
                    self.assertIsNotNone(official)
                    self.assertEqual(official["noticeIds"], [second["msg_id"], robot["msg_id"]])
                    self.assertEqual(official["question"]["content"], question["content"])
                if emitted:
                    self.assertEqual(emitted[0]["official_pending"], "1")

    def test_standalone_address_request_uses_verified_review_and_yields_to_later_text(self):
        for case in ("verified", "thin_panel", "history_without_manual", "different_buyer",
                     "different_title", "different_template_key", "newer_merchant", "muted",
                     "panel_without_timer", "conflicting_panel", "newer_local", "duplicate_id",
                     "legacy", "later_question", "later_panel_question"):
            with self.subTest(case=case):
                setup = self._panel_scenario([{"action": "start"}, *[{"action": "poll"} for _ in range(5)]])
                setup["cfg"]["orderConfirmationReview"] = case != "legacy"
                base = setup["panel"]["rows"][0]
                card = dict(base, type=64, msg_id="90071992547409934", pre_msg_id="90071992547409933",
                            template_name="mall_order_confirm_new", content="[买家申请修改为新地址]",
                            manual_reply=1, is_aut=0, info={"key": "mall_order_confirm_new", "data": {"m_btn_list": []}})
                panel = dict(card)
                if case == "thin_panel":
                    for key in ("info", "is_aut", "manual_reply"):
                        panel.pop(key)
                if case == "panel_without_timer":
                    panel["last_unreply_time"] = 0
                if case == "conflicting_panel":
                    panel["manual_reply"] = 0
                projected = dict(card)
                projected.pop("is_aut")
                setup["chatList"][0].update(lastMessage=projected, unReplyTs="1796279912")
                if case == "newer_local":
                    setup["chatList"][0]["lastMessage"] = dict(base, msg_id="90071992547409937")
                setup["dom"] = [{"random": base["from"]["uid"] + "-1-unTimeout", "text": card["content"]}]
                top = dict(card)
                if case == "history_without_manual":
                    top.pop("manual_reply")
                elif case == "different_buyer":
                    top["from"] = dict(card["from"], uid="9999")
                elif case == "different_title":
                    top["content"] = "[其他订单卡]"
                elif case == "different_template_key":
                    top["info"] = dict(card["info"], key="unknown")
                elif case == "muted":
                    top["conv_silent"] = True
                # The predecessor of a manual task is not always exposed to the merchant.
                rows = [top, dict(base, is_aut=0)]
                if case == "newer_merchant":
                    rows.insert(0, dict(self._history_outgoing(), msg_id="90071992547409935",
                                        to=dict(base["from"])))
                if case == "duplicate_id":
                    rows.append(dict(base, msg_id=card["msg_id"]))
                setup["panel"]["rows"] = [panel]
                setup["history"] = {"rows": rows}
                if case in {"later_question", "later_panel_question"}:
                    question = dict(base, msg_id="90071992547409936", is_aut=0, content="请问这件还有大码吗")
                    setup["steps"].extend([
                        {"action": "poll", "advanceMs": 25000, "panel": {"rows": [question]},
                         "history": {"rows": [question, top]}, "chatList": (
                             [{"userInfo": base["user_info"], "lastMessage": question}]
                             if case == "later_question" else [])},
                        *[{"action": "poll"} for _ in range(5)]])
                events = [event for result in self._run(setup) for event in result["out"]["events"]]
                expected = [(card["msg_id"], "order_confirmation_review")] if case in {
                    "verified", "thin_panel", "later_question", "later_panel_question"} else []
                if case in {"later_question", "later_panel_question"}:
                    expected.append((question["msg_id"], "0" if case == "later_question" else "1"))
                self.assertEqual([(e["message_id"], e["official_pending"]) for e in events], expected)

    def test_service_task_routes_only_the_linked_manual_order_confirmation_to_review(self):
        for variant in ("valid", "page_countdown", "page_countdown_stale", "production_projection",
                        "legacy_projection", "unlinked", "ordinary_card", "newer_question", "foreign",
                        "stale_panel", "unknown_template"):
            with self.subTest(variant=variant):
                scenario = self._panel_scenario([{"action": "start"}] + [{"action": "poll"}] * 5)
                source = scenario["panel"]["rows"][0]
                question = dict(source, is_aut=0)
                card = dict(source, msg_id="90071992547409932", pre_msg_id=question["msg_id"],
                            type=64, template_name="mall_order_confirm_new", is_aut=0, manual_reply=1)
                tip = dict(source, msg_id="90071992547409933", pre_msg_id=card["msg_id"],
                           type=31, template_name="service_todo_system_hint", is_aut=0, no_unreply_hint=1)
                panel = dict(tip)
                rows = [tip, card, question]
                if variant == "unlinked":
                    tip["pre_msg_id"] = question["msg_id"]
                elif variant == "ordinary_card":
                    card["manual_reply"] = 0
                elif variant == "newer_question":
                    rows.insert(0, dict(question, msg_id="90071992547409934"))
                elif variant == "foreign":
                    card["to"] = {"role": "mall_cs", "uid": "123"}
                elif variant in ("stale_panel", "page_countdown_stale"):
                    panel["content"] = "stale panel copy"
                elif variant == "unknown_template":
                    card["template_name"] = "other_order_card"
                scenario["cfg"]["orderConfirmationReview"] = variant != "legacy_projection"
                if variant == "production_projection":
                    cfg = scenario["cfg"]
                    scenario["projectedPoll"] = build_source_script(
                        "poll", cfg["shopId"], cfg["operatorId"], cfg["ownerToken"], cfg["documentEpoch"],
                        platform="pinduoduo", account_script="account")
                scenario["panel"]["rows"] = [panel]
                scenario["chatList"][0]["lastMessage"] = tip
                if variant in ("page_countdown", "page_countdown_stale"):
                    scenario["chatList"][0].update(lastMessage=card, unReplyTs="1795660000")
                scenario["history"] = {"rows": rows}
                events = [event for result in self._run(scenario) for event in result["out"]["events"]]
                expected = ([(card["msg_id"], "order_confirmation_review")]
                            if variant in ("valid", "page_countdown", "production_projection") else [])
                self.assertEqual([(event["message_id"], event["official_pending"]) for event in events], expected)
        """真机实锤（2026-11-26 CDP 直发 IMSDK 返回 httperror + 页面 toast
        「机器人 [请为机器人配置问题答案]」）：买家文本之后压着 no_unreply_
        hint 机器人提示卡（conv_silent）的会话，平台侧发送通道已关闭——
        聊天区不渲染、聚焦切换无效都是表象，自动回复永远无法送达。此类
        会话必须停止重投（否则官方面板行仍在→120s 重投→FOCUS 死循环），
        面板行仍然可见（人工可在平台页看到并配置机器人答案）。"""
        steps = [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
                 {"action": "poll"}, {"action": "poll"},
                 {"action": "poll", "advanceMs": 130000}, {"action": "poll"}]
        scenario = self._panel_scenario(steps)
        buyer = "9268985832"
        shop = "348438542"
        scenario["history"] = {"rows": [
            {"msg_id": "90071992547409931", "type": 0, "content": "PRIVATE_BODY",
             "from": {"role": "user", "uid": buyer},
             "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}},
            self._robot_system_hint()]}
        results = self._run(scenario)
        # 含跨重投窗口：该会话永不投递（silent 标记持久）。
        self.assertEqual(sum(len(r["out"]["events"]) for r in results), 0)
        diag = " ".join(r["out"].get("panel_diag", "") for r in results)
        self.assertIn("panel-silent", diag)
        for result in results:
            self._assert_contract(result["out"])

    def test_merchant_robot_hint_variants_still_block(self):
        """白名单必须严格：未知卡/可回复卡/伪造字段仍阻塞，避免把真实
        买家新消息或人工回复误当平台提示放行。"""
        variants = (
            {"template_name": "unknown_system_hint"},
            {"no_unreply_hint": 0},
            {"is_aut": 1},
            {"type": 32},
            {"from": {"role": "mall_cs", "uid": "348438542", "mall_id": "348438542"}},
        )
        for changes in variants:
            with self.subTest(changes=changes):
                steps = [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
                         {"action": "poll"}, {"action": "poll"}]
                scenario = self._panel_scenario(steps)
                buyer = "9268985832"
                shop = "348438542"
                scenario["history"] = {"rows": [
                    self._robot_system_hint(**changes),
                    {"msg_id": "90071992547409931", "type": 0, "content": "PRIVATE_BODY",
                     "from": {"role": "user", "uid": buyer},
                     "to": {"role": "mall_cs", "uid": shop, "mall_id": shop}}]}
                results = self._run(scenario)
                self.assertEqual(sum(len(r["out"]["events"]) for r in results), 0)
                for result in results:
                    self._assert_contract(result["out"])

    def test_panel_event_stays_deduplicated_inside_window(self):
        """窗口期内（PANEL_REEMIT_MS=120s）面板行仍在也不重投：Python 层
        正常处理中的候选不得被重复投递。"""
        results = self._run(self._panel_scenario(
            [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
             {"action": "poll"}, {"action": "poll"},
             {"action": "poll", "advanceMs": 60000}, {"action": "poll"}]))
        self.assertEqual([len(r["out"]["events"]) for r in results],
                         [0, 0, 0, 1, 0, 0, 0])
        for result in results:
            self._assert_contract(result["out"])

    def _slow_realtime_scenario(self, *, dom_event=False):
        scenario = self._vuex_pending_text_scenario()
        target = scenario["chatList"][0]
        discovery = {"action": "poll"}
        if dom_event:
            target.pop("unReplyTs")
            discovery["mutate"] = [{"add": {"random": "buyer1-0-reply", "text": "PRIVATE_BODY"}}]
        scenario.update(virtualTimers=True, history={"hold": True})
        scenario["steps"] = [
            {"action": "start"}, discovery,
            {"action": "poll", "advanceMs": 1500}, {"action": "poll", "advanceMs": 2001},
        ]
        return scenario

    def test_slow_realtime_history_recovers_same_source_once_from_either_signal(self):
        for dom_event in (False, True):
            for latency in (2612, 2772, 6806):
                with self.subTest(dom_event=dom_event, latency=latency):
                    scenario = self._slow_realtime_scenario(dom_event=dom_event)
                    scenario["steps"] += [{"action": "poll", "advanceMs": latency, "resolveHistory": True},
                                          {"action": "poll"}, {"action": "poll"}]
                    results = self._run(scenario)
                    events = [e for r in results for e in r["out"]["events"]]
                    self.assertEqual([(e["conversation_id"], e["message_id"], e["official_pending"])
                                      for e in events], [("buyer1", "90071992547409931", "0")])
                    self.assertEqual([r["aborted"] for r in results[-1]["requests"]], [True, False])
                    for result in results:
                        self._assert_contract(result["out"])

    def test_extended_realtime_read_keeps_scope_and_respects_intervening_replies(self):
        for history, changes in (
            ({"rows": [self._history_outgoing(), self._history_incoming()]}, {}),
            ({"rows": [self._history_incoming(msg_id="90071992547409932"), self._history_incoming()]}, {}),
            ({"rows": [self._history_incoming(to={"role": "mall_cs", "uid": "other-shop"})]}, {}),
            ({"requestMismatch": True}, {}),
            ({}, {"chatList": []}),
            ({}, {"epoch": "different-document"}),
            ({}, {"account": {"identity": {"shop_id": "other", "operator_id": "other"}}}),
            ({}, {"action": "stop"}),
        ):
            with self.subTest(history=history, changes=changes):
                scenario = self._slow_realtime_scenario()
                scenario["steps"][-1]["history"] = {**history, "hold": True}
                scenario["steps"] += [{"action": "poll", "advanceMs": 2600, "resolveHistory": True,
                                       **changes}, {"action": "poll"}]
                results = self._run(scenario)
                self.assertTrue(results[-1]["requests"][0]["aborted"])
                self.assertEqual([e for r in results for e in r["out"]["events"]], [])

    def test_extended_realtime_deadline_returns_to_the_short_budget(self):
        scenario = self._slow_realtime_scenario()
        scenario["steps"] += [{"action": "poll", "advanceMs": 6806},
                              {"action": "poll", "advanceMs": 195},
                              {"action": "poll", "advanceMs": 2001},
                              {"action": "poll", "advanceMs": 1500}]
        results = self._run(scenario)
        self.assertEqual([len(r["requests"]) for r in results[-4:]], [2, 2, 3, 3])
        self.assertEqual([r["aborted"] for r in results[-4]["requests"]], [True, False])
        self.assertEqual([r["aborted"] for r in results[-1]["requests"]], [True, True, True])
        self.assertEqual([e for r in results for e in r["out"]["events"]], [])

    def test_realtime_read_errors_do_not_acquire_a_longer_deadline(self):
        for failure in ({"reject": True}, {"httpStatus": 403}, {"rows": []}, {"requestMismatch": True}):
            with self.subTest(failure=failure):
                scenario = self._vuex_pending_text_scenario()
                scenario.update(virtualTimers=True, history=failure)
                scenario["steps"] = [{"action": "start"}, {"action": "poll"},
                                     {"action": "poll", "advanceMs": 2001, "history": {"hold": True}},
                                     {"action": "poll", "advanceMs": 1500, "resolveHistory": True}]
                results = self._run(scenario)
                self.assertEqual([r["aborted"] for r in results[-1]["requests"]], [False, True])
                self.assertEqual([e for r in results for e in r["out"]["events"]], [])

    def test_only_one_extended_realtime_read_and_fast_buyers_still_advance(self):
        scenario = self._slow_realtime_scenario()
        def record(buyer, mid, *, pending):
            row = {"userInfo": {"uid": buyer}, "lastMessage": self._history_incoming(
                msg_id=mid, **{"from": {"role": "user", "uid": buyer}})}
            if pending:
                row["unReplyTs"] = "1795660000"
            return row
        scenario["chatList"] += [record("slow2", "90071992547409932", pending=True),
                                 record("fast", "90071992547409933", pending=False)]
        scenario["steps"] += [{"action": "poll", "advanceMs": 10, "history": {},
                               "mutate": [{"add": {"random": "fast-0-reply", "text": "PRIVATE_BODY"}}]},
                              {"action": "poll"}, {"action": "stop"}]
        results = self._run(scenario)
        self.assertEqual(sum(not req["aborted"] for req in results[3]["requests"]), 1)
        events = [e for r in results for e in r["out"]["events"]]
        self.assertEqual([(e["conversation_id"], e["message_id"]) for e in events],
                         [("fast", "90071992547409933")])
        self.assertEqual(len(results[-1]["requests"]), 4)

    def test_pending_requires_fresh_history_before_first_admission(self):
        results = self._run(self._pending_history_scenario())
        self.assertEqual([len(r["out"]["events"]) for r in results], [0, 0, 1, 0])
        self.assertEqual(len(results[-1]["requests"]), 1)
        request = results[-1]["requests"][0]
        self.assertEqual(request["url"], "/plateau/chat/list")
        self.assertEqual(request["method"], "POST")
        self.assertEqual(request["credentials"], "same-origin")
        self.assertEqual(request["redirect"], "error")
        self.assertEqual(request["cache"], "no-store")
        data = request["body"]["data"]
        self.assertEqual(data["cmd"], "list")
        self.assertIs(data["notUpdateUnreplyTs"], True)
        self.assertEqual(data["list"], {"with": {"role": "user", "id": "buyer1"},
                                      "start_msg_id": None, "start_index": 0, "size": 11})
        for result in results:
            self._assert_contract(result["out"])

    def test_official_nonreply_user_source_hint_does_not_hide_pending_buyer_text(self):
        scenario = self._pending_history_scenario()
        hint = self._history_incoming(msg_id='90071992547409932', type=41,
            content='[当前用户来自 商品详情页]', template_name='user_source',
            no_unreply_hint=1, is_aut=0)
        scenario['history'] = {'rows': [hint, self._history_incoming()]}
        results = self._run(scenario)
        self.assertEqual([len(r['out']['events']) for r in results], [0, 0, 1, 0])
        self.assertEqual(results[2]['out']['events'][0]['message_id'], '90071992547409931')

    def test_unknown_or_replyable_source_card_and_foreign_scope_still_block(self):
        for changes in ({'no_unreply_hint': 0}, {'no_unreply_hint': '1'},
                        {'template_name': 'unknown'}, {'type': 0}, {'type': 42},
                        {'is_aut': 1}, {'from': {'role': 'user', 'uid': 'other-buyer'}},
                        {'to': {'role': 'mall_cs', 'uid': 'other-shop'}}):
            with self.subTest(changes=changes):
                hint = self._history_incoming(msg_id='90071992547409932', type=41,
                    template_name='user_source', no_unreply_hint=1, is_aut=0)
                hint.update(changes)
                scenario = self._pending_history_scenario()
                scenario['history'] = {'rows': [hint, self._history_incoming()]}
                self.assertEqual(sum(len(r['out']['events']) for r in self._run(scenario)), 0)

    def test_source_hint_does_not_hide_a_newer_actual_customer_or_agent_message(self):
        for newer in (self._history_incoming(msg_id='90071992547409932'), self._history_outgoing()):
            hint = self._history_incoming(msg_id='90071992547409933', type=41,
                template_name='user_source', no_unreply_hint=1, is_aut=0)
            scenario = self._pending_history_scenario()
            scenario['history'] = {'rows': [hint, newer, self._history_incoming()]}
            self.assertEqual(sum(len(r['out']['events']) for r in self._run(scenario)), 0)

    def test_stale_vuex_buyer_tail_cannot_admit_when_server_has_newer_record(self):
        # Even another operator's reply or a newer buyer message, including
        # an incorrectly ordered response, invalidates the discovered old ID.
        for rows in (
            [self._history_outgoing(), self._history_incoming()],
            [self._history_incoming(), self._history_outgoing()],
            [self._history_incoming(msg_id="90071992547409932"), self._history_incoming()],
        ):
            with self.subTest(rows=rows):
                scenario = self._pending_history_scenario()
                scenario["history"] = {"rows": rows}
                results = self._run(scenario)
                self.assertEqual(sum(len(r["out"]["events"]) for r in results), 0)
                self.assertEqual(len(results[-1]["requests"]), 1)

    def test_history_must_match_request_scope_body_and_unambiguous_success(self):
        for history in (
            {"requestMismatch": True}, {"httpStatus": 403}, {"reject": True},
            {"success": False}, {"errorCode": 43001}, {"risk": True},
            {"rows": []}, {"rows": [self._history_incoming()] * 2},
            {"rows": [self._history_incoming(content="PRIVATE_OTHER_BODY")]},
            {"rows": [{key: value for key, value in self._history_incoming().items() if key != "from"}]},
            {"rows": [self._history_incoming(**{"from": {"role": "user", "uid": "other-buyer"}})]},
            {"rows": [self._history_incoming(to={"role": "mall_cs", "uid": "other-shop"})]},
            {"rows": [self._history_incoming(is_system_hint=1)]},
        ):
            with self.subTest(history=history):
                scenario = self._pending_history_scenario()
                scenario["history"] = history
                results = self._run(scenario)
                self.assertEqual(sum(len(r["out"]["events"]) for r in results), 0)
                for result in results:
                    self._assert_contract(result["out"])

    def test_late_history_cannot_validate_changed_native_candidate(self):
        scenario = self._pending_history_scenario()
        scenario["history"] = {"hold": True}
        next_record = {"userInfo": {"uid": "buyer1"}, "lastMessage": {
            "type": 0, "from": {"uid": "buyer1"}, "msg_id": "90071992547409933", "content": "PRIVATE_NEW"}}
        scenario["steps"] = [{"action": "start"}, {"action": "poll"},
            {"action": "poll", "chatList": [next_record], "resolveHistory": True, "history": {}},
            {"action": "poll"}, {"action": "poll"}]
        results = self._run(scenario)
        events = [event for result in results for event in result["out"]["events"]]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["message_id"], "90071992547409933")
        self.assertEqual(len(results[-1]["requests"]), 2)

    def test_account_document_or_owner_change_discards_inflight_history(self):
        for changes in (
            {"account": {"identity": {"shop_id": "other-shop", "operator_id": "other-operator"}}},
            {"epoch": "another-document"},
            {"ownerToken": "b" * 32},
        ):
            with self.subTest(changes=changes):
                scenario = self._pending_history_scenario()
                scenario["history"] = {"hold": True}
                scenario["steps"] = [{"action": "start"}, {"action": "poll"},
                    {"action": "poll", "resolveHistory": True, **changes}]
                results = self._run(scenario)
                self.assertEqual(results[-1]["out"]["status"], "BLOCKED")
                self.assertEqual(sum(len(r["out"]["events"]) for r in results), 0)

    def test_history_reads_are_bounded_and_stop_aborts_them_without_emission(self):
        scenario = self._pending_history_scenario()
        scenario["history"] = {"hold": True}
        scenario["dom"] = [{"random": f"buyer{i}-0-timeout", "text": "hello"} for i in range(10)]
        scenario["chatList"] = [{"userInfo": {"uid": f"buyer{i}"}, "lastMessage": {
            "type": 0, "from": {"uid": f"buyer{i}"}, "msg_id": str(10000 + i), "content": "hello"}}
            for i in range(10)]
        scenario["steps"] = [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
                             {"action": "stop"}, {"action": "poll", "resolveHistory": True}]
        results = self._run(scenario)
        self.assertEqual(len(results[-1]["requests"]), 4)
        self.assertTrue(all(request["aborted"] for request in results[-1]["requests"]))
        self.assertEqual(sum(len(r["out"]["events"]) for r in results), 0)

    def test_duplicate_pending_and_all_rows_emit_only_one_verified_id(self):
        scenario = self._pending_history_scenario()
        scenario["dom"].append({"random": "buyer1-0-all", "text": "PRIVATE_BODY"})
        results = self._run(scenario)
        self.assertEqual(sum(len(r["out"]["events"]) for r in results), 1)

    def test_expired_queued_proof_is_rechecked_before_handoff(self):
        scenario = self._pending_history_scenario()
        scenario["steps"] = [{"action": "start"}, {"action": "poll"},
            {"action": "poll", "advanceAfterMutationMs": 4000, "mutate": [{"attrs": {
                "random": "buyer1-0-timeout", "newRandom": "buyer1-0-timeout", "text": "PRIVATE_BODY"}}]},
            {"action": "poll"}, {"action": "poll"}, {"action": "stop"}]
        results = self._run(scenario)
        self.assertEqual([len(r["out"]["events"]) for r in results], [0, 0, 0, 1, 0, 0])
        cut = results[0]["out"]["registration_cut"]
        self.assertEqual(results[2]["out"]["last_sequence"], cut)
        self.assertEqual(results[3]["out"]["events"][0]["seq"], cut + 1)
        self.assertEqual(results[-1]["out"]["last_sequence"], cut + 1)
        self.assertEqual(results[-1]["out"]["stop_inspection"], "owned-pdd-idle-stop-v1")
        self.assertEqual(len(results[-1]["requests"]), 2)

    def test_unexported_tail_does_not_advance_handoff_sequence(self):
        scenario = self._base_scenario()
        scenario["dom"] = [{"random": f"buyer{i}-0-timeout", "text": "image"} for i in range(18)]
        scenario["chatList"] = [{"userInfo": {"uid": f"buyer{i}"}, "lastMessage": {
            "type": 1, "from": {"uid": f"buyer{i}"}, "msg_id": str(10000 + i)}} for i in range(18)]
        scenario["steps"] = [{"action": "start"}, {"action": "poll"}, {"action": "poll"}]
        first, head, tail = [item["out"] for item in self._run(scenario)]
        cut = first["registration_cut"]
        self.assertEqual((head["last_sequence"], head["pending_count"]), (cut + 16, 2))
        self.assertEqual((tail["last_sequence"], tail["pending_count"]), (cut + 18, 0))
        self.assertEqual([event["seq"] for event in head["events"] + tail["events"]],
                         list(range(cut + 1, cut + 19)))

        scenario["steps"][1]["legacySequence"] = True
        head = self._run(scenario)[1]["out"]
        self.assertEqual((head["last_sequence"], head["pending_count"]), (cut + 18, 2))

    def test_failed_history_read_retries_after_backoff_without_consuming_candidate(self):
        scenario = self._pending_history_scenario()
        scenario["history"] = {"reject": True}
        scenario["steps"] = [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
            {"action": "poll", "advanceMs": 2001, "history": {}}, {"action": "poll"}]
        results = self._run(scenario)
        self.assertEqual([len(r["out"]["events"]) for r in results], [0, 0, 0, 0, 1])
        self.assertEqual(len(results[-1]["requests"]), 2)

    def test_repeated_first_rows_failure_cannot_starve_later_pending_buyers(self):
        scenario = self._pending_history_scenario()
        scenario["history"] = {"rejectBuyers": [f"buyer{i}" for i in range(4)]}
        scenario["dom"] = [{"random": f"buyer{i}-0-timeout", "text": "hello"} for i in range(8)]
        scenario["chatList"] = [{"userInfo": {"uid": f"buyer{i}"}, "lastMessage": {
            "type": 0, "from": {"uid": f"buyer{i}"}, "msg_id": str(10000 + i), "content": "hello"}}
            for i in range(8)]
        scenario["steps"] = [{"action": "start"}] + [{"action": "poll", "advanceMs": 2001} for _ in range(5)]
        results = self._run(scenario)
        events = [event for result in results for event in result["out"]["events"]]
        self.assertEqual({event["message_id"] for event in events}, {str(10000 + i) for i in range(4, 8)})
        self.assertEqual(len(events), 4)

    def test_retained_older_reader_slot_still_requires_history_before_admission(self):
        scenario = self._pending_history_scenario()
        scenario["steps"][1]["legacySlot"] = True
        results = self._run(scenario)
        self.assertEqual([len(r["out"]["events"]) for r in results], [0, 0, 1, 0])
        self.assertEqual(len(results[-1]["requests"]), 1)

    def _intervention_pair(self):
        question = self._history_incoming(is_aut=0)
        notice = dict(question, msg_id="90071992547409933", type=64,
                      template_name="mall_no_reply_no_silence_v2", no_unreply_hint=1,
                      pre_msg_id=question["msg_id"], content="识别到您未解决消费者的问题，平台已介入为消费者提供售后方案")
        return question, notice

    def test_official_faq_guide_without_local_countdown_recovers_only_the_current_question(self):
        for case in ("exact", "only_guide_loaded", "cold", "local_change", "local_manual", "no_panel_signal", "changed_predecessor", "different_history_text",
                     "manual_intervened", "new_buyer", "foreign_buyer", "muted", "other_guide", "panel_manual",
                     "entry", "entry_wrong_link", "entry_wrong_buyer", "entry_mute", "entry_manual", "entry_agent_replied"):
            with self.subTest(case=case):
                scenario = self._panel_scenario([{"action": "start"}] + [{"action": "poll"}] * 6)
                cfg = scenario["cfg"]
                scenario["projectedPoll"] = build_source_script("poll", cfg["shopId"], cfg["operatorId"],
                    cfg["ownerToken"], cfg["documentEpoch"], platform="pinduoduo", account_script="account")
                question, tip = self._intervention_pair()
                buyer = scenario["panel"]["rows"][0]["from"]
                question["from"] = tip["from"] = buyer
                tip.update(type=31, template_name="guide_merchant_tips", content="您好像还没有配置消费者问到的常见问题回答，为了提升您的接待效率、减少顾客流失，建议您尽快完善此配置 立即配置",
                           info={"version": 1, "mall_item_content": [{"type": "text"}, {"type": "menu_item"}]})
                older = dict(question, msg_id="90071992547409929", content="另一句较早的咨询")
                panel = scenario["panel"]["rows"][0]
                panel.update(tip)
                history = [dict(tip), dict(question), older]
                if case == "no_panel_signal":
                    panel["last_unreply_time"] = 0
                elif case == "changed_predecessor":
                    panel["pre_msg_id"] = older["msg_id"]
                elif case == "different_history_text":
                    history[0]["content"] = "其他商家提示"
                elif case == "manual_intervened":
                    history.insert(0, dict(self._history_outgoing(), msg_id="90071992547409935", to=buyer))
                elif case == "new_buyer":
                    history.insert(0, dict(question, msg_id="90071992547409935"))
                elif case == "foreign_buyer":
                    history[1]["from"] = {"role": "user", "uid": "777"}
                elif case == "muted":
                    history[0]["conv_silent"] = True
                elif case == "other_guide":
                    panel["info"] = {"version": 2, "mall_item_content": []}
                elif case == "panel_manual":
                    panel["manual_reply"] = 1
                if case.startswith("entry"):
                    entry = dict(question, msg_id="90071992547409932", type=41, template_name="user_source",
                                 pre_msg_id=question["msg_id"], no_unreply_hint=1, content="商品详情来源")
                    tip["pre_msg_id"] = panel["pre_msg_id"] = entry["msg_id"]
                    if case == "entry_wrong_link":
                        entry["pre_msg_id"] = older["msg_id"]
                    elif case == "entry_wrong_buyer":
                        entry["from"] = {"role": "user", "uid": "777"}
                    elif case == "entry_mute":
                        entry["conv_silent"] = True
                    elif case == "entry_manual":
                        entry["manual_reply"] = 1
                    history = [tip, entry, question, older]
                    if case == "entry_agent_replied":
                        history.insert(0, dict(self._history_outgoing(), msg_id="90071992547409935", to=buyer))
                scenario["history"] = {"rows": history}
                scenario["chatList"] = [] if case == "cold" else [{
                    "userInfo": {"uid": question["from"]["uid"]}, "lastMessage": tip,
                    "messageList": [tip] if case == "only_guide_loaded" else [older, question, tip]}]
                if case.startswith("entry"):
                    scenario["chatList"][0]["messageList"] = [older, question, entry, tip]
                if case in ("local_change", "local_manual"):
                    local = dict(question)
                    local.update({"content": "另一个文本"} if case == "local_change" else {"manual_reply": 1})
                    scenario["chatList"][0]["messageList"] = [older, local, tip]
                events = [(e["message_id"], e["official_pending"]) for poll in self._run(scenario)
                          for e in poll["out"]["events"]]
                expected = ([(question["msg_id"], "source_card_recovery")] if case in ("exact", "only_guide_loaded")
                            else [(question["msg_id"], "1")] if case in ("cold", "local_change", "local_manual") else [])
                if case == "entry":
                    self.assertEqual([mid for mid, _ in events], [question["msg_id"]])
                else:
                    self.assertEqual(events, expected)

    def test_merchant_shipping_reminder_recovers_only_its_unanswered_buyer(self):
        for case in ("thin", "both", "cold", "no_wait", "other_customer", "other_shop", "wrong_link",
                     "history_changed", "no_merchant_instruction", "manual", "muted", "auto_question",
                     "new_customer_message", "agent_replied", "local_agent_replied", "duplicate_history",
                     "flagged_history_notice", "buyer_notice", "other_template"):
            with self.subTest(case=case):
                scenario = self._panel_scenario([{"action": "start"}] + [{"action": "poll"}] * 6)
                cfg = scenario["cfg"]
                scenario["projectedPoll"] = build_source_script("poll", cfg["shopId"], cfg["operatorId"],
                    cfg["ownerToken"], cfg["documentEpoch"], platform="pinduoduo", account_script="account")
                panel = scenario["panel"]["rows"][0]
                question = self._history_incoming(is_aut=0, content="什么时候发货", **{"from": panel["from"]})
                notice = shipping_delay_notice(question, "90071992547409933")
                panel.update(notice)
                history = [dict(notice), dict(question)]
                agent = {**self._history_outgoing(), "msg_id": "90071992547409935", "to": notice["to"], "manual_reply": 1}
                local = {"userInfo": dict(panel["user_info"]), "lastMessage": notice,
                         "messageList": [question, notice] if case == "both" else [notice]}
                scenario["chatList"] = [] if case == "cold" else [local]
                if case == "no_wait":
                    panel["last_unreply_time"] = 0
                elif case == "other_customer":
                    panel["user_info"] = {"uid": "333"}
                elif case == "other_shop":
                    panel["from"] = {**notice["from"], "mall_id": "111"}
                elif case == "wrong_link":
                    panel["pre_msg_id"] = "121"
                elif case == "history_changed":
                    history[0]["content"] = "商家已经回复"
                elif case == "no_merchant_instruction":
                    panel["info"] = {**notice["info"], "mall_item_content": []}
                elif case == "manual":
                    history[0]["manual_reply"] = 1
                elif case == "muted":
                    history[0]["conv_silent"] = True
                elif case == "auto_question":
                    history[1]["is_aut"] = 1
                elif case == "new_customer_message":
                    history.insert(0, dict(question, msg_id="90071992547409935"))
                elif case == "agent_replied":
                    history.insert(0, agent)
                elif case == "local_agent_replied":
                    local.update(lastMessage=agent, messageList=[question, notice, agent])
                elif case == "duplicate_history":
                    history.append(dict(question))
                elif case == "flagged_history_notice":
                    history[0]["no_reply_hint"] = 1
                elif case == "buyer_notice":
                    panel.update({"from": question["from"], "to": question["to"]})
                elif case == "other_template":
                    panel["template_name"] = "personal_shipping_answer"
                scenario["history"] = {"rows": history}
                events = [(e["message_id"], e["official_pending"]) for poll in self._run(scenario)
                          for e in poll["out"]["events"]]
                expected = {"thin": "source_card_recovery", "both": "source_card_recovery", "cold": "1"}.get(case)
                self.assertEqual(events, [(question["msg_id"], expected)] if expected else [])

    def test_shipping_notice_above_a_ticket_handoff_recovers_one_original_buyer(self):
        for case in ("valid", "slow", "later_answer", "wrong_role", "broken_link", "extra_notice", "silent"):
            with self.subTest(case=case):
                scenario = self._panel_scenario([{"action": "start"}] + [{"action": "poll"}] * 6)
                original = scenario["panel"]["rows"][0]
                question = self._history_incoming(is_aut=0, content="什么时候发货", **{"from": original["from"]})
                rows = shipping_handoff_rows(question, "90071992547409932", "90071992547409933", "90071992547409934")
                ship, ticket, robot, _ = rows
                scenario["panel"]["rows"] = [dict(ship, last_unreply_time=60, user_info=original["user_info"])]
                scenario["chatList"] = [{"userInfo": original["user_info"], "lastMessage": ship,
                                         "messageList": list(reversed(rows)), "unReplyTs": "1000"}]
                scenario["captureServiceProof"] = question["from"]["uid"]
                scenario["history"] = {"rows": rows}
                if case == "later_answer":
                    rows.insert(0, dict(self._history_outgoing(), msg_id="90071992547409935", to=ship["to"]))
                elif case == "wrong_role":
                    ticket["from"] = {"role": "user", "uid": "another-buyer"}
                elif case == "broken_link":
                    ticket["pre_msg_id"] = question["msg_id"]
                elif case == "extra_notice":
                    rows.insert(2, dict(ticket, template_name="other_platform_notice"))
                elif case == "silent":
                    robot["conv_silent"] = True
                elif case == "slow":
                    scenario["history"]["hold"] = True
                    scenario["virtualTimers"] = True
                    scenario["steps"] = [{"action": "start"}, {"action": "poll"}, {"action": "poll"},
                        {"action": "poll", "advanceMs": 4000}, {"action": "poll", "advanceMs": 2000},
                        {"action": "poll", "advanceMs": 16407, "resolveHistory": True}, {"action": "poll"}]
                observed = self._run(scenario)
                events = [e["message_id"] for batch in observed for e in batch["out"]["events"]]
                expected = case in {"valid", "slow"}
                self.assertEqual(events, [question["msg_id"]] if expected else [])
                if expected:
                    self.assertEqual(observed[-1]["serviceProof"]["noticeIds"],
                                     [ship["msg_id"], ticket["msg_id"], robot["msg_id"]])

    def test_merchant_faq_tip_targets_the_linked_buyer_question_only(self):
        question, notice = self._intervention_pair()
        notice.update(type=31, template_name="guide_merchant_tips",
                      content="您好像还没有配置消费者问到的常见问题回答，为了提升您的接待效率、减少顾客流失，建议您尽快完善此配置 立即配置",
                      info={"version": 1, "mall_item_content": [{"type": "text"}, {"type": "menu_item"}]})
        for case in ("valid", "wrong_link", "history_changed", "unknown_structure",
                     "foreign_buyer", "no_countdown", "later_seller"):
            with self.subTest(case=case):
                scenario = self._pending_history_scenario()
                original = dict(question)
                tip = dict(notice)
                if case == "wrong_link":
                    tip["pre_msg_id"] = "71"
                if case == "foreign_buyer":
                    original["from"] = {"role": "user", "uid": "other"}
                if case == "unknown_structure":
                    tip["info"] = {"version": 2, "mall_item_content": []}
                scenario["chatList"][0].update(lastMessage=tip, messageList=[original, tip],
                                               unReplyTs="0" if case == "no_countdown" else "1000")
                history = [dict(tip), original]
                if case == "history_changed":
                    history[0]["content"] = "different merchant instruction"
                if case == "later_seller":
                    history.insert(0, dict(self._history_outgoing(), msg_id="90071992547409935"))
                scenario["history"] = {"rows": history}
                events = [event for poll in self._run(scenario) for event in poll["out"]["events"]]
                self.assertEqual([(e["message_id"], e["official_pending"]) for e in events],
                                 [(question["msg_id"], "1")] if case == "valid" else [])

    def test_customer_reminder_confirms_non_automatic_source_in_official_history(self):
        question, tip = self._intervention_pair()
        tip.update(type=31, template_name="remind_customer_service_mall", content="消费者催促您，请尽快回复！\n",
                   info={"version": 1, "mall_item_content": [{"type": "text"}]})
        for case in ("valid", "invalid_link", "local_auto", "official_source_auto", "official_tip_unknown",
                     "wrong_content", "later_merchant", "countdown_cleared"):
            with self.subTest(case=case):
                scenario = self._pending_history_scenario()
                local_question, local_tip = dict(question), dict(tip)
                local_question.pop("is_aut")
                local_tip.pop("is_aut")
                official_question, official_tip = dict(question), dict(tip)
                if case == "invalid_link":
                    local_tip["pre_msg_id"] = "11"
                if case == "local_auto":
                    local_question["is_aut"] = 1
                if case == "official_source_auto":
                    official_question["is_aut"] = 1
                if case == "official_tip_unknown":
                    official_tip.pop("is_aut")
                if case == "wrong_content":
                    official_tip["content"] = "请商家处理其他事项"
                history = [official_tip, official_question]
                if case == "later_merchant":
                    history.insert(0, dict(self._history_outgoing(), msg_id="90071992547409935"))
                scenario["chatList"][0].update(lastMessage=local_tip, messageList=[local_question, local_tip],
                                               unReplyTs="0" if case == "countdown_cleared" else "1000")
                scenario["history"] = {"rows": history}
                events = [e for step in self._run(scenario) for e in step["out"]["events"]]
                self.assertEqual([(e["message_id"], e["official_pending"]) for e in events],
                                 [(question["msg_id"], "1")] if case == "valid" else [])

    def test_intervention_notice_targets_only_the_counted_unanswered_question(self):
        question, notice = self._intervention_pair()
        for case in ("valid", "unmounted", "no_list", "no_countdown", "wrong_link", "history_changed", "history_newer",
                     "silent", "different_shop", "history_missing_card", "history_answer", "foreign_question"):
            with self.subTest(case=case):
                scenario = self._pending_history_scenario()
                tip = dict(notice)
                original = dict(question)
                if case == "wrong_link":
                    tip["pre_msg_id"] = "12"
                if case == "different_shop":
                    tip["to"] = {"role": "mall_cs", "uid": "other"}
                if case == "silent":
                    tip["conv_silent"] = True
                if case == "foreign_question":
                    original["from"] = {"role": "user", "uid": "other"}
                if case == "unmounted":
                    scenario["dom"] = [[]]
                elif case == "no_list":
                    scenario["dom"] = []
                rows = [original, tip]
                scenario["chatList"][0].update(lastMessage=tip, messageList=rows,
                                               unReplyTs="0" if case == "no_countdown" else "1000")
                history = [dict(tip), dict(original)]
                if case == "history_changed":
                    history[0]["content"] = "different notice"
                if case == "history_newer":
                    history.insert(0, dict(notice, msg_id="90071992547409934", type=41, template_name="user_source"))
                if case == "history_missing_card":
                    history.pop(0)
                if case == "history_answer":
                    history.insert(1, self._history_outgoing())
                scenario["history"] = {"rows": history}
                results = self._run(scenario)
                events = [e for result in results for e in result["out"]["events"]]
                self.assertEqual([(e["message_id"], e["official_pending"]) for e in events],
                                 [(question["msg_id"], "1")] if case in ("valid", "unmounted") else [])

    def test_repeat_answer_requires_the_same_shop_question_prior_reply_and_fresh_notice(self):
        question, notice = self._intervention_pair()
        notice.update(type=31, template_name="mall_robot_same_answer",
                      content="机器人反复出现相同的答案内容，请人工检查并跟进")
        prior = dict(self._history_outgoing(), msg_id="101", type=0,
                     template_name="mall_robot_text_msg", content="先前机器人答复", is_aut=0, manual_reply=1)
        for case in ('ok', 'no_countdown', 'silent', 'local_prior_changed', 'prior_is_human', 'newer_answer'):
            with self.subTest(case=case):
                scenario = self._pending_history_scenario()
                local_tip, local_question, local_prior = dict(notice), dict(question), dict(prior)
                for row in (local_tip, local_question):
                    row.pop('is_aut', None)
                if case == 'silent':
                    local_tip['conv_silent'] = True
                if case == 'prior_is_human':
                    local_prior.pop('template_name')
                if case == 'local_prior_changed':
                    local_prior['content'] = '不同历史'
                history = [notice, question, prior]
                if case == 'newer_answer':
                    history = [dict(prior, msg_id="90071992547409935"), *history]
                scenario['chatList'][0].update(lastMessage=local_tip, messageList=[local_prior, local_question, local_tip],
                    unReplyTs='0' if case == 'no_countdown' else '1000')
                scenario['history'] = {'rows': history}
                events = [e for result in self._run(scenario) for e in result['out']['events']]
                self.assertEqual([(e['message_id'], e['official_pending']) for e in events],
                                 [(question['msg_id'], '1')] if case == 'ok' else [])

    def test_official_buyer_row_rechecks_the_immediately_linked_customer_reminder(self):
        for case in ("valid", "thin", "wrong_link", "wrong_notice", "silent", "newer_seller",
                     "changed_question", "wrong_buyer", "no_timer", "unknown_author"):
            with self.subTest(case=case):
                scenario = self._panel_scenario([{"action": "start"}] + [{"action": "poll"}] * 6)
                panel = scenario["panel"]["rows"][0]
                question, notice = self._intervention_pair()
                question["from"] = notice["from"] = panel["from"]
                notice.update(type=31, template_name="remind_customer_service_mall",
                              content="消费者催促您，请尽快回复！",
                              info={"version": 1, "mall_item_content": [{"type": "text"}]})
                rows = [notice, question]
                if case == "wrong_link":
                    notice["pre_msg_id"] = "12"
                elif case == "wrong_notice":
                    notice["info"]["mall_item_content"] = []
                elif case == "silent":
                    notice["conv_silent"] = True
                elif case == "newer_seller":
                    rows.insert(0, dict(self._history_outgoing(), msg_id="90071992547409936"))
                elif case == "changed_question":
                    question["content"] += " changed"
                elif case == "wrong_buyer":
                    notice["from"] = dict(panel["from"], uid="10011")
                elif case == "no_timer":
                    panel["last_unreply_time"] = 0
                elif case == "unknown_author":
                    notice.pop("is_aut")
                local = [{"userInfo": {"uid": panel["from"]["uid"]}, "unReplyTs": "1000",
                          "lastMessage": question, "messageList": [question]}] if case == "thin" else []
                scenario.update(chatList=local, history={"rows": rows}, captureServiceProof=panel["from"]["uid"])
                result = self._run(scenario)
                events = [e for step in result for e in step["out"]["events"]]
                self.assertEqual([(e["message_id"], e["official_pending"]) for e in events],
                                 [(question["msg_id"], "1")] if case in ("valid", "thin") else [])
                if events:
                    self.assertEqual(result[-1]["serviceProof"]["reminderNoticeId"], notice["msg_id"])

    def test_reminder_reaches_its_buyer_through_one_linked_goods_entry(self):
        for case in ("offscreen", "buyer_only", "loaded", "projected_flags", "official_entry_unknown", "bad_entry_parent", "bad_notice_parent",
                     "unscoped_entry", "muted_entry", "automatic_entry", "manual_entry", "newer_answer"):
            with self.subTest(case=case):
                scenario = self._panel_scenario([{"action": "start"}] + [{"action": "poll"}] * 6)
                panel = scenario["panel"]["rows"][0]
                question, tip = self._intervention_pair()
                question["from"] = tip["from"] = panel["from"]
                entry = dict(question, msg_id="90071992547409932", pre_msg_id=question["msg_id"],
                             type=41, template_name="user_source", no_unreply_hint=1, content="来自商品详情页")
                tip.update(type=31, template_name="remind_customer_service_mall", pre_msg_id=entry["msg_id"],
                           content="消费者催促您，请尽快回复！", info={"version": 1, "mall_item_content": [{"type": "text"}]})
                if case == "bad_entry_parent":
                    entry["pre_msg_id"] = "97"
                elif case == "bad_notice_parent":
                    tip["pre_msg_id"] = question["msg_id"]
                elif case == "unscoped_entry":
                    entry["from"] = dict(panel["from"], uid="10011")
                elif case == "muted_entry":
                    entry["conv_silent"] = True
                elif case == "automatic_entry":
                    entry["is_aut"] = 1
                elif case == "manual_entry":
                    entry["manual_reply"] = 1
                history = [tip, entry, question]
                if case == "newer_answer":
                    history.insert(0, dict(self._history_outgoing(), msg_id="90071992547409935", to=panel["from"]))
                if case == "official_entry_unknown":
                    entry.pop("is_aut")
                if case in {"loaded", "projected_flags", "official_entry_unknown"}:
                    scenario["panel"]["rows"] = []  # Exercise the open conversation without the parallel panel signal.
                    local_rows = [dict(row) for row in (question, entry, tip)]
                    if case in {"projected_flags", "official_entry_unknown"}:
                        for row in local_rows:
                            row.pop("is_aut", None)
                else:
                    local_rows = [question]
                scenario["chatList"] = [] if case == "offscreen" else [
                    {"userInfo": {"uid": panel["from"]["uid"]}, "unReplyTs": "1000",
                     "lastMessage": local_rows[-1], "messageList": local_rows}]
                scenario.update(history={"rows": history}, captureServiceProof=panel["from"]["uid"])
                result = self._run(scenario)
                events = [e for step in result for e in step["out"]["events"]]
                self.assertEqual([(e["message_id"], e["official_pending"]) for e in events],
                                 [(question["msg_id"], "1")] if case in {"offscreen", "buyer_only", "loaded", "projected_flags"} else [])
                if events and case in {"offscreen", "buyer_only"}:
                    self.assertEqual(result[-1]["serviceProof"]["reminderSourceId"], entry["msg_id"])

    def test_cold_panel_recovers_the_question_behind_a_repeated_robot_answer(self):
        for case in ("direct", "setup", "wrong_parent", "guide_is_actionable", "robot_is_human", "new_merchant", "missing_timer"):
            with self.subTest(case=case):
                scenario = self._panel_scenario([{"action": "start"}] + [{"action": "poll"}] * 6)
                panel = scenario["panel"]["rows"][0]
                buyer = panel["from"]["uid"]
                question, notice = self._intervention_pair()
                question["from"] = panel["from"]
                notice.update(type=31, template_name="mall_robot_same_answer", **{"from": panel["from"]},
                              content="机器人反复出现相同的答案内容，请人工检查并跟进")
                prior = dict(self._history_outgoing(), msg_id="101", template_name="mall_robot_text_msg",
                             content="上一条答复", is_aut=0, manual_reply=1, to=panel["from"])
                guide = dict(prior, msg_id="102", pre_msg_id="101", type=74, no_unreply_hint=1,
                             content="机器人接待设置", info={"content": [{"type": "text"}]},
                             template_name="merchant_robot_open_guide_hint")
                guide.pop("manual_reply")
                question["pre_msg_id"] = "101" if case == "direct" else "102"
                rows = [notice, question, prior] if case == "direct" else [notice, question, guide, prior]
                if case == "wrong_parent":
                    guide["pre_msg_id"] = "999"
                elif case == "guide_is_actionable":
                    guide["no_unreply_hint"] = 0
                elif case == "robot_is_human":
                    prior.pop("template_name")
                elif case == "new_merchant":
                    rows.insert(0, dict(prior, msg_id="90071992547409936", template_name=None))
                elif case == "missing_timer":
                    panel["last_unreply_time"] = 0
                scenario["chatList"] = []  # The official list must work before the customer is selected.
                scenario["history"] = {"rows": rows}
                scenario["captureServiceProof"] = buyer
                results = self._run(scenario)
                events = [e for result in results for e in result["out"]["events"]]
                self.assertEqual([e["message_id"] for e in events],
                                 [question["msg_id"]] if case in ("direct", "setup") else [])
                if events:
                    proof = results[-1]["serviceProof"]
                    self.assertEqual(proof["repeatNoticeId"], notice["msg_id"])
                    self.assertEqual(proof["priorRobotId"], prior["msg_id"])

    def test_slow_intervention_history_is_bounded_and_rechecks_the_live_signal(self):
        for case in ("observed_delay", "expired", "signal_cleared", "other_operator"):
            with self.subTest(case=case):
                scenario = self._pending_history_scenario()
                question, notice = self._intervention_pair()
                record = scenario["chatList"][0]
                record.update(lastMessage=notice, messageList=[question, notice], unReplyTs="500")
                scenario["virtualTimers"] = True
                scenario["history"] = {"rows": [notice, question], "hold": True}
                final = {"action": "poll", "advanceMs": 21000 if case == "expired" else 13568,
                         "resolveHistory": True}
                if case == "signal_cleared":
                    final["chatList"] = [dict(record, unReplyTs="")]
                if case == "other_operator":
                    final["account"] = {"identity": {"shop_id": "348438542", "operator_id": "other"}}
                scenario["steps"] = [{"action": "start"}, {"action": "poll"}, final]
                results = self._run(scenario)
                self.assertEqual([(e["message_id"], e["official_pending"]) for r in results for e in r["out"]["events"]],
                                 [(question["msg_id"], "1")] if case == "observed_delay" else [])
                if case == "expired":
                    self.assertTrue(results[-1]["requests"][0]["aborted"])

    def test_intervention_reads_leave_slots_for_normal_questions(self):
        scenario = self._pending_history_scenario()
        scenario.update(dom=[[]], chatList=[], virtualTimers=True, history={"hold": True})
        question, notice = self._intervention_pair()
        for buyer in ("buyer1", "buyer2", "buyer3"):
            sender = {"role": "user", "uid": buyer}
            original = dict(question, **{"from": sender})
            tip = dict(notice, **{"from": sender})
            rows = [original, tip] if buyer != "buyer3" else [original]
            scenario["chatList"].append({"userInfo": {"uid": buyer}, "unReplyTs": "500",
                                         "messageList": rows, "lastMessage": rows[-1]})
        scenario["steps"] = [{"action": "start"}, {"action": "poll"}, {"action": "poll"}]
        results = self._run(scenario)
        readers = [req["body"]["data"]["list"]["with"]["id"] for req in results[-1]["requests"]]
        self.assertIn("buyer3", readers)
        self.assertEqual(len(set(readers) & {"buyer1", "buyer2"}), 1)

    def test_intervention_history_returns_the_existing_product_without_a_second_read(self):
        for case in ("known_product", "foreign_product", "unordered_history"):
            with self.subTest(case=case):
                scenario = self._pending_history_scenario()
                question, notice = self._intervention_pair()
                record = scenario["chatList"][0]
                record.update(lastMessage=notice, messageList=[question, notice], unReplyTs="500")
                older = [dict(question, msg_id=str(n)) for n in range(35, 23, -1)]
                product = dict(question, msg_id="23", type=41, template_name="user_source",
                               info={"goods_info": {"goods_id": "1234567"}})
                if case == "foreign_product":
                    product["from"] = {"role": "user", "uid": "another-buyer"}
                if case == "unordered_history":
                    product["msg_id"] = notice["msg_id"]
                scenario.update(history={"rows": [notice, question, *older, product]}, captureGoods=True)
                results = self._run(scenario)
                reads = results[-1]["requests"]
                self.assertEqual([r["body"]["data"]["list"]["size"] for r in reads], [100])
                events = [e for r in results for e in r["out"]["events"]]
                self.assertEqual(len(events), 0 if case == "unordered_history" else 1)
                if events:
                    goods = results[-1]["goodsContext"]
                    self.assertEqual(goods["gid"], "1234567" if case == "known_product" else "")
                    self.assertEqual((goods["shop"], goods["operator"]), (scenario["cfg"]["shopId"], scenario["cfg"]["operatorId"]))

    def test_source_hint_as_native_last_message_uses_scoped_loaded_business_tail(self):
        question = self._history_incoming()
        hint = self._history_incoming(msg_id="90071992547409933", type=41,
            template_name="user_source", no_unreply_hint=1, is_aut=0, content="source hint")
        for variant in ("valid", "merchant_newer", "unknown_card", "foreign", "missing_hint", "duplicate"):
            with self.subTest(variant=variant):
                scenario = self._pending_history_scenario()
                rows = [question, hint]
                if variant == "merchant_newer": rows.insert(1, self._history_outgoing())
                if variant == "unknown_card": rows.insert(1, self._history_incoming(msg_id="90071992547409932", type=99))
                if variant == "foreign": rows.insert(0, self._history_incoming(msg_id="90071992547409930", to={"role":"mall_cs","uid":"other"}))
                if variant == "missing_hint": rows = [question]
                if variant == "duplicate": rows.insert(0, question)
                scenario["chatList"][0].update(lastMessage=hint, messageList=rows)
                scenario["history"] = {"rows": list(reversed(rows))}
                results = self._run(scenario)
                self.assertEqual(sum(len(r["out"]["events"]) for r in results), 1 if variant == "valid" else 0)
if __name__ == "__main__":
    unittest.main()
