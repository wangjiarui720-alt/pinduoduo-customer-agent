"""Bounded, account-bound cache observations; never a reply task producer.

The UI thread owns every page read. Only current model IDs cross this bridge;
customer content, role, history and automation are deliberately not read.
"""
from __future__ import annotations

import json
from pathlib import Path
import time
import uuid
from urllib.parse import urlsplit

from PyQt6.QtCore import QObject, QTimer, pyqtSignal

from core.reception_cache_observer import BoundedCacheObservationIndex, normalize_cache_frame
from core.reception_ingress import OwnedIngressScope


MAX_PAGES = 16
MAX_REQUESTS_PER_TICK = 4
DIAGNOSTICS = (
    "OFFICIAL_WORKSPACE_REQUIRED", "CACHE_NOT_READY", "CACHE_MAP_UNAVAILABLE",
    "CACHE_FIELD_UNVERIFIED", "CACHE_CONVERSATION_CONFLICT", "CACHE_SAMPLE_TRUNCATED",
    "CACHE_OPERATION_BUDGET_EXCEEDED", "CACHE_SYMBOL_BUDGET_EXCEEDED", "CACHE_READ_FAILED",
    "CACHE_NO_CURRENT_MESSAGES", "CACHE_ACCOUNT_UNVERIFIED",
    "CACHE_CURSOR_UNVERIFIED", "CACHE_SWEEP_IN_PROGRESS",
)


def build_cache_snapshot_script(shop_id, operator_id, *, observer_token=None, reader_source=None, account_script=None):
    """One synchronous pre/read/post transaction; project before crossing IPC."""
    from core.reception_dom import build_account_identity_script
    if observer_token is not None and (type(observer_token) is not str or len(observer_token) != 32
            or any(char not in "0123456789abcdef" for char in observer_token)):
        raise ValueError("cache_observer_token_invalid")
    account = account_script if account_script is not None else build_account_identity_script("douyin")
    reader = reader_source if reader_source is not None else (Path(__file__).resolve().parents[1]
        / "core/reception_douyin_cache_reader.js").read_text(encoding="utf-8")
    template = r"""(() => {
      'use strict';
      const binding=_BINDING_,codes=_CODES_,options=_OPTIONS_,version=options?2:1;
      const own=(o,k)=>{if(!o||(typeof o!=='object'&&typeof o!=='function'))return undefined;
        const d=Object.getOwnPropertyDescriptor(o,k);return d&&'value'in d?d.value:undefined;};
      const bool=v=>typeof v==='boolean'?v:null;
      const count=v=>Number.isSafeInteger(v)&&v>=0&&v<=1000000?v:null;
      const scanCount=(v,max)=>Number.isSafeInteger(v)&&v>=0&&v<=max?v:null;
      const id=v=>typeof v==='string'&&v.length>0&&v.length<=256&&v===v.trim()&&
        !/[\x00-\x1f\x7f]/.test(v)&&!/^(0|-1|none|null|undefined|unknown)$/i.test(v)?v:null;
      const verified=a=>own(a,'schema_version')===1&&own(a,'platform')==='douyin'&&
        own(a,'account_identity_verified')===true&&Array.isArray(own(a,'account_diagnostics'))&&
        own(a,'account_diagnostics').length===0;
      const matches=a=>own(own(a,'identity'),'shop_id')===binding[0]&&
        own(own(a,'identity'),'operator_id')===binding[1];
      const empty=()=>({schema_version:version,platform:'douyin',source:'loaded_cache_current_model',readonly:true,
        status:'UNVERIFIED',cache_initialization_ready:false,total_groups:null,groups:[],truncated:false,
        diagnostics:['CACHE_ACCOUNT_UNVERIFIED'],account_identity_verified:false,binding_matches:false});
      try {
      const before=_BEFORE_;
      if(!verified(before)||!matches(before))return empty();
      const raw=(_READER_)(options);
      const after=_AFTER_;
      if(!verified(after)||!matches(after))return empty();
      if(own(raw,'schema_version')!==version){const failed=empty();failed.diagnostics=['CACHE_CURSOR_UNVERIFIED'];return failed;}
      const result={schema_version:version,
        platform:own(raw,'platform')==='douyin'?'douyin':null,
        source:own(raw,'source')==='loaded_cache_current_model'?'loaded_cache_current_model':null,
        readonly:bool(own(raw,'readonly')),
        status:['CACHE_READ','CACHE_PARTIAL','UNVERIFIED'].includes(own(raw,'status'))?own(raw,'status'):'UNVERIFIED',
        cache_initialization_ready:bool(own(raw,'cache_initialization_ready')),
        total_groups:count(own(raw,'total_groups')),groups:[],truncated:bool(own(raw,'truncated')),
        diagnostics:[],account_identity_verified:true,binding_matches:true};
      const partial=()=>{result.truncated=true;
        if(result.status!=='UNVERIFIED')result.status='CACHE_PARTIAL';
        if(!result.diagnostics.includes('CACHE_SAMPLE_TRUNCATED')){
          if(result.diagnostics.length===16)result.diagnostics[15]='CACHE_SAMPLE_TRUNCATED';
          else result.diagnostics.push('CACHE_SAMPLE_TRUNCATED');
        }};
      const ds=own(raw,'diagnostics');
      if(Array.isArray(ds))for(let i=0;i<Math.min(ds.length,16);i++){
        const c=own(ds,String(i));result.diagnostics.push(codes.includes(c)?c:'CACHE_FIELD_UNVERIFIED');
      }
      if(Array.isArray(ds)&&ds.length>16)partial();
      const gs=own(raw,'groups');
      if(Array.isArray(gs)&&gs.length>32)partial();
      if(Array.isArray(gs))for(let i=0;i<Math.min(gs.length,32);i++){
        const g=own(gs,String(i)),messages=own(g,'messages');
        const row={conversation_id:id(own(g,'conversation_id')),total_messages:count(own(g,'total_messages')),
          messages:[],truncated:bool(own(g,'truncated'))};
        if(Array.isArray(messages))for(let j=0;j<Math.min(messages.length,32);j++){
          const m=own(messages,String(j));row.messages.push({observed_server_id:id(own(m,'observed_server_id')),
            conversation_id:id(own(m,'conversation_id'))});
        }
        if(Array.isArray(messages)&&messages.length>32){row.truncated=true;partial();}
        result.groups.push(row);
      }
      if(version===2){
        const s=own(raw,'scan');
        result.scan={schema_version:own(s,'schema_version')===1?1:null,persistent:bool(own(s,'persistent')),
          pass_index:scanCount(own(s,'pass_index'),2147483647),batch_index:scanCount(own(s,'batch_index'),2147483647),
          groups_target:count(own(s,'groups_target')),groups_started:count(own(s,'groups_started')),
          groups_finished:count(own(s,'groups_finished')),messages_examined:scanCount(own(s,'messages_examined'),1000000000000),
          pending_groups:scanCount(own(s,'pending_groups'),32),finished:bool(own(s,'finished')),reset:bool(own(s,'reset'))};
      }
      return result;
      } catch (_) {
        const failed=empty();failed.diagnostics=['CACHE_READ_FAILED'];return failed;
      }
    })()"""
    return (template.replace("_BINDING_", json.dumps([shop_id, operator_id], ensure_ascii=True), 1)
        .replace("_OPTIONS_", json.dumps({"token": observer_token, "action": "read"}) if observer_token else "undefined", 1)
        .replace("_CODES_", json.dumps(DIAGNOSTICS), 1)
        .replace("_BEFORE_", account, 1).replace("_AFTER_", account, 1)
        .replace("_READER_", reader, 1))


def build_cache_cleanup_script(observer_token, *, reader_source=None):
    """Delete only this observer's own exact-token slot; no platform action."""
    if type(observer_token) is not str or len(observer_token) != 32 or any(
            char not in "0123456789abcdef" for char in observer_token):
        raise ValueError("cache_observer_token_invalid")
    reader = reader_source if reader_source is not None else (Path(__file__).resolve().parents[1]
        / "core/reception_douyin_cache_reader.js").read_text(encoding="utf-8")
    options = json.dumps({"token": observer_token, "action": "cleanup"})
    return "/* owned_cache_cursor_cleanup */(()=>{try{return (" + reader + ")(" + options + ");}" \
        "catch(_){return {schema_version:1,cleanup_owned:false};}})()"


class ReadonlyCacheObserver(QObject):
    status_changed = pyqtSignal(str, object)

    def __init__(self, host, *, autostart=False, poll_ms=10000, clock=time.monotonic, timeout=8.0):
        super().__init__(host)
        self.host, self.clock = host, clock
        self.timeout = max(0.1, min(8.0, float(timeout)))
        self._disposed = False
        self._contexts, self._pending, self.states = {}, {}, {}
        # Freeze code for this component's lifetime. A source edit must not hot
        # swap the reader or its cleanup contract in an existing page cursor.
        self._reader_source = (Path(__file__).resolve().parents[1]
            / "core/reception_douyin_cache_reader.js").read_text(encoding="utf-8")
        from core.reception_dom import build_account_identity_script
        self._account_script = build_account_identity_script("douyin")
        self._index = BoundedCacheObservationIndex(max_records=4096, max_scopes=MAX_PAGES)
        self._generation, self._cursor = 0, 0
        self.timer = QTimer(self)
        self.timer.setInterval(max(1000, min(60000, int(poll_ms))))
        self.timer.timeout.connect(self.tick)
        if autostart:
            self.timer.start()

    def invalidate(self, session_id):
        self._pending.pop(session_id, None)
        context = self._contexts.pop(session_id, None)
        if context is not None:
            try:
                context["owned"][1].runJavaScript(build_cache_cleanup_script(
                    context["epoch"], reader_source=self._reader_source), lambda _: None)
            except Exception:
                pass  # Page deletion/reload can make cleanup impossible.
        self._index.reset(session_id)
        self.states.pop(session_id, None)
        if not self._disposed:
            self.status_changed.emit(session_id, {})

    def _owned(self, sid):
        if self._disposed or getattr(self.host, "_disposed", False) or getattr(self.host, "_host_lock_failed", False):
            return None
        try:
            browser = self.host.browsers.get(sid)
            session = self.host.registry.get(sid)
            if (browser is None or getattr(browser, "_disposed", False)
                    or self.host.page_states.get(sid, ("", ""))[0] != "ready"
                    or getattr(browser, "current_route_kind", "") != "chat_url"
                    or self.host.account_states.get(sid) != "verified"
                    or session.get("platform") != "douyin" or session.get("identity_verified") is not True):
                return None
            page, profile = browser.view.page(), browser.profile
            if page.profile() is not profile:
                return None
            epoch = self.host._identity_epochs.get(sid, 0)
            binding = (session.get("shop_id"), session.get("user_id"))
            if not all(type(v) is str and v.strip() for v in binding):
                return None
            url = page.url().toString()
            parsed = urlsplit(url)
            if (len(url) > 2048 or any(ord(c) < 32 for c in url) or parsed.scheme != "https"
                    or parsed.hostname != "im.jinritemai.com" or parsed.port not in (None, 443)
                    or parsed.username or parsed.password
                    or parsed.path.rstrip("/") != "/pc_seller_v2/main/workspace"):
                return None
            return browser, page, profile, epoch, binding, url
        except Exception:
            return None

    @staticmethod
    def _same(left, right):
        return (left is not None and right is not None and all(left[i] is right[i] for i in (0, 1, 2))
            and left[3:] == right[3:])

    def _publish(self, sid, metadata):
        # Metadata is constructed by the pure index, never by a page result.
        self.states[sid] = dict(metadata)
        self.status_changed.emit(sid, dict(metadata))

    def tick(self):
        if self._disposed:
            return
        active = list(self.host.browsers)[:MAX_PAGES]
        for sid in list(self._contexts):
            if sid not in active or not self._same(self._contexts[sid]["owned"], self._owned(sid)):
                self.invalidate(sid)
        now = self.clock()
        for sid, request in list(self._pending.items()):
            if now - request["requested_at"] >= self.timeout:
                self.invalidate(sid)
        if not active:
            return
        start = self._cursor % len(active)
        ordered = active[start:] + active[:start]
        requested = 0
        for sid in ordered:
            if requested >= MAX_REQUESTS_PER_TICK or len(self._pending) >= MAX_PAGES:
                break
            self._cursor = (active.index(sid) + 1) % len(active)
            if sid in self._pending:
                continue
            owned = self._owned(sid)
            if owned is None:
                continue
            context = self._contexts.get(sid)
            if context is None:
                self._generation += 1
                context = {"owned": owned, "generation": self._generation, "epoch": uuid.uuid4().hex}
                self._contexts[sid] = context
            token = object()
            request = {"token": token, "requested_at": self.clock()}
            self._pending[sid] = request
            try:
                script = build_cache_snapshot_script(*owned[4], observer_token=context["epoch"],
                    reader_source=self._reader_source, account_script=self._account_script)
                owned[1].runJavaScript(script,
                    lambda raw, sid=sid, token=token, context=context: self._received(sid, token, context, raw))
            except Exception:
                if self._pending.get(sid) is request:
                    self.invalidate(sid)
            requested += 1

    def _received(self, sid, token, context, raw):
        request = self._pending.get(sid)
        if self._disposed or request is None or request["token"] is not token:
            return
        self._pending.pop(sid, None)
        if (self.clock() - request["requested_at"] >= self.timeout
                or self._contexts.get(sid) is not context
                or not self._same(context["owned"], self._owned(sid))):
            self.invalidate(sid)
            return
        owned = context["owned"]
        scope = OwnedIngressScope(platform="douyin", session_id=sid, shop_id=owned[4][0], operator_id=owned[4][1],
            document_epoch=context["epoch"], connection_epoch="cache-observer-" + context["epoch"],
            page_url=owned[5], session_exists=True, identity_verified=True, owned_page=True)
        try:
            frame = normalize_cache_frame(raw, scope, generation=context["generation"])
            if not frame.valid:
                self.invalidate(sid)
            metadata = self._index.accept(frame).metadata()
            if frame.valid and metadata.get("status") not in {"CACHE_READ", "CACHE_PARTIAL"}:
                self.invalidate(sid)
                metadata["retained_ids"] = 0
                metadata["first_seen_cache_ids"] = 0
            self._publish(sid, metadata)
        except Exception:
            self.invalidate(sid)

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        self.timer.stop()
        for sid in list(self._contexts):
            self.invalidate(sid)
        self._pending.clear()
        self.states.clear()
