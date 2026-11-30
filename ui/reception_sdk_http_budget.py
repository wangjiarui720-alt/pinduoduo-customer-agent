"""Bounded, account-owned SDK network configuration, never a sender.

The observed native request timer and its dedicated Axios instance both use
2500ms. Axios copies that value at construction. Configure both only while
this verified account's native SDK is initializing or has failed history
initialization. No SDK initializer, HTTP request, token or retry is invoked.
"""
from __future__ import annotations

import hashlib
import json

from PyQt6.QtWebEngineCore import QWebEnginePage, QWebEngineScript

from core.reception_dom import build_account_identity_script


SCRIPT_NAME = "vutide-owned-douyin-http-budget-v1"
STATE_KEY = "__vutideOwnedSdkHttpBudgetV1"
HTTP_BUDGET_MS = 10000


_BOOTSTRAP = r"""function(cfg, readAccount) {
    'use strict';
    const key='__vutideOwnedSdkHttpBudgetV1', original=2500, budget=10000;
    const object=x=>x!==null&&(typeof x==='object'||typeof x==='function');
    const desc=(o,k)=>{try{return object(o)?Object.getOwnPropertyDescriptor(o,k):undefined}catch(_){}};
    const data=(o,k)=>{const x=desc(o,k);return x&&Object.prototype.hasOwnProperty.call(x,'value')?x.value:undefined};
    const id=x=>typeof x==='string'&&x.length>0&&x.length<=256&&x===x.trim()&&
        !/[\x00-\x1f]/.test(x)&&!/^(0|null|undefined|unknown|none)$/i.test(x);
    const route=()=>location.origin==='https://im.jinritemai.com'&&
        location.pathname==='/pc_seller_v2/main/workspace';
    if(!cfg||cfg.version!==1||!id(cfg.shop)||!id(cfg.operator)||
        typeof cfg.binding!=='string'||!/^[a-f0-9]{64}$/.test(cfg.binding)||!route())
        return {code:'NOT_APPLICABLE',configured:0};
    const epoch=String(performance.timeOrigin), started=performance.now();
    const prior=data(window,key);
    if(prior&&data(prior,'version')===1&&data(prior,'binding')===cfg.binding&&
        data(prior,'document')===epoch&&
        !['OBSERVATION_EXPIRED','SDK_READY'].includes(data(prior,'code')))
        return {code:'ALREADY_OBSERVING',configured:data(prior,'configured')||0};
    const state={version:1,binding:cfg.binding,document:epoch,code:'WAITING',configured:0};
    try{
        const old=desc(window,key);
        if(old&&(!Object.prototype.hasOwnProperty.call(old,'value')||old.configurable!==true))
            return {code:'STATE_UNAVAILABLE',configured:0};
        Object.defineProperty(window,key,{value:state,configurable:true});
    }catch(_){return {code:'STATE_UNAVAILABLE',configured:0}}
    const current=()=>data(window,key)===state&&route()&&String(performance.timeOrigin)===epoch;
    const accountOK=()=>{
        const a=readAccount();
        return a?.adapter_verified===true&&a.account_identity_verified===true&&
            Array.isArray(a.account_diagnostics)&&a.account_diagnostics.length===0&&
            a.account_state?.login_expired===false&&a.account_state?.network_error===false&&
            a.identity?.shop_id===cfg.shop&&a.identity?.operator_id===cfg.operator;
    };
    const method=(o,k)=>{for(let i=0;object(o)&&i<3;i++,o=Object.getPrototypeOf(o)){
        const x=desc(o,k);if(x&&typeof x.value==='function')return x.value;}};
    let finished=false;
    function attempt(){
        if(!current())return 'STOPPED';
        const im=data(data(data(window,'__monaGlobalStore'),'data'),'initContextData');
        const facade=data(im,'im'),pigeon=data(facade,'pigeonIM'),core=data(pigeon,'_coreIM'),ctx=data(core,'ctx');
        if(!object(ctx))return 'WAITING';
        const sdk=data(pigeon,'initResult'),result=data(ctx,'initResult');
        if(sdk===3&&result===3){finished=true;return 'SDK_READY';}
        const task=data(pigeon,'_initPromise'),locked=data(pigeon,'_initOrFallbackLock');
        const initializing=(sdk===0||sdk===5)&&result===1&&object(task)&&locked===true;
        const failed=sdk===5&&result===5&&task===null&&locked===false;
        if(!initializing&&!failed)return 'WAITING';
        if(!accountOK())return 'ACCOUNT_UNVERIFIED';
        const resolve=method(ctx,'resolve');
        // The loaded ServiceContainer implementation is a registered Map lookup.
        if(!resolve||Function.prototype.toString.call(resolve)!==
            'resolve(e){return ServiceContainer.Instance.resolve(this.id,e)}')return 'UNSUPPORTED_RESOLVER';
        const net=Reflect.apply(resolve,ctx,['netManager']),http=data(net,'http');
        if(data(net,'__internal_ctx')!==ctx||data(http,'__internal_ctx')!==ctx)return 'CONTEXT_UNVERIFIED';
        const option=data(ctx,'options'),axios=data(http,'instance'),defaults=data(axios,'defaults');
        if(!object(option)||data(http,'option')!==option||!object(defaults)||defaults===option)
            return 'ADAPTER_UNVERIFIED';
        const targets=[option,defaults], previous=targets.map(o=>desc(o,'timeout'));
        if(previous.some(x=>!x||!Object.prototype.hasOwnProperty.call(x,'value')||x.writable!==true))
            return 'TIMEOUT_UNWRITABLE';
        if(previous.every(x=>x.value===budget)&&state.configured>0)return 'CONFIGURED';
        if(previous.some(x=>x.value!==original))return 'CUSTOM_TIMEOUT_UNCHANGED';
        const stable=()=>current()&&data(facade,'pigeonIM')===pigeon&&data(pigeon,'_coreIM')===core&&
            data(core,'ctx')===ctx&&data(ctx,'options')===option&&data(net,'__internal_ctx')===ctx&&
            data(net,'http')===http&&data(http,'__internal_ctx')===ctx&&data(http,'option')===option&&
            data(http,'instance')===axios&&data(axios,'defaults')===defaults&&
            data(pigeon,'initResult')===sdk&&data(ctx,'initResult')===result&&
            data(pigeon,'_initPromise')===task&&data(pigeon,'_initOrFallbackLock')===locked&&
            data(data(data(window,'__monaGlobalStore'),'data'),'initContextData')===im;
        if(!stable()||!accountOK()||!stable())return 'CONTEXT_CHANGED';
        const changed=[];
        try{
            for(let i=0;i<targets.length;i++){
                if(!stable())throw new Error('context_changed');
                changed.push(i);
                Object.defineProperty(targets[i],'timeout',{...previous[i],value:budget});
                if(data(targets[i],'timeout')!==budget)throw new Error('write_failed');
            }
            if(!accountOK()||!stable())throw new Error('context_changed');
        }catch(_){
            let restored=true;
            for(const i of changed.reverse())try{Object.defineProperty(targets[i],'timeout',previous[i]);}
                catch(_){restored=false;}
            if(targets.some((o,i)=>data(o,'timeout')!==previous[i].value))restored=false;
            return restored?'UPDATE_CANCELLED':'ROLLBACK_UNVERIFIED';
        }
        state.configured++;
        return 'CONFIGURED';
    }
    function tick(){
        if(!current())return;
        if(performance.now()-started>=120000){state.code='OBSERVATION_EXPIRED';return;}
        try{state.code=attempt();}catch(_){state.code='SCHEMA_UNAVAILABLE';}
        if(!finished&&current())setTimeout(tick,1000);
    }
    tick();
    return {code:state.code,configured:state.configured};
}"""


def build_script(session):
    if (type(session) is not dict or session.get("platform") != "douyin"
            or session.get("identity_verified") is not True
            or any(session.get(k) is not True for k in ("ai_enabled", "auto_reply_enabled"))):
        return None
    identifiers = [session.get(k) for k in ("session_id", "shop_id", "user_id")]
    if any(type(x) is not str or not x or x != x.strip() or len(x) > 256
           or any(ord(c) < 32 for c in x) or x.lower() in {"0", "null", "none", "unknown", "undefined"}
           for x in identifiers):
        return None
    binding = hashlib.sha256(json.dumps(identifiers, ensure_ascii=True).encode()).hexdigest()
    cfg = dict(version=1, shop=identifiers[1], operator=identifiers[2], binding=binding)
    return ("(" + _BOOTSTRAP + ")(" + json.dumps(cfg, ensure_ascii=True) +
            ",()=> (" + build_account_identity_script("douyin") + "))")


def install(controller, sid, browser):
    """Install only on an idle, real, independently owned production page."""
    from ui.reception_auto_reply import OwnedPageTransport, effective_session
    try:
        c, h = controller, controller.host
        if (c._disposed is not False or h._disposed is not False or c._bindings.get(sid) is not browser
                or h.browsers.get(sid) is not browser or c.is_enabled(sid) is not True
                or type(c.transport) is not OwnedPageTransport
                or c.transport._sdk_preflight_read_budget() != 30.0
                or getattr(c.core, "_douyin_pilot_only", True) is not False
                or h.account_states.get(sid) != "verified" or h.page_states.get(sid, ("",))[0] != "ready"
                or h._host_lock_failed is not False or h._host_lock.isLocked() is not True):
            return False
        shutdown = c.shutdown_state(sid)
        if any(shutdown.get(k) is not False for k in ("pending", "in_flight", "unverified_dispatch")):
            return False
        stamp = c._owned_stamp(sid)
        if stamp[0] is not browser or not isinstance(stamp[1], QWebEnginePage):
            return False
        session = effective_session(h, c.core, sid)
        source = build_script(session)
        if source is None:
            return False
        profile = c._profile(session)
        if (type(profile) is not dict or profile.get("verified") is not True
                or profile.get("reader") != "douyin_native_mst_v1"
                or profile.get("read_only") is not False or profile.get("allow_send") is not True
                or profile.get("send_protocol") != "native_sdk_v1"):
            return False
        page = stamp[1]
        collection = page.scripts()
        old = collection.find(SCRIPT_NAME)
        if not any(script.sourceCode() == source for script in old):
            for script in old:
                collection.remove(script)
            script = QWebEngineScript()
            script.setName(SCRIPT_NAME)
            script.setSourceCode(source)
            script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
            script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld.value)
            script.setRunsOnSubFrames(False)
            collection.insert(script)

        def observed(raw):
            try:
                if c._disposed or c._owned_stamp(sid) != stamp or type(raw) is not dict:
                    return
                code = raw.get("code")
                codes = {"WAITING", "CONFIGURED", "SDK_READY", "ACCOUNT_UNVERIFIED", "CONTEXT_CHANGED",
                         "UNSUPPORTED_RESOLVER", "CONTEXT_UNVERIFIED", "ADAPTER_UNVERIFIED",
                         "TIMEOUT_UNWRITABLE", "CUSTOM_TIMEOUT_UNCHANGED", "UPDATE_CANCELLED",
                         "ROLLBACK_UNVERIFIED", "SCHEMA_UNAVAILABLE", "STATE_UNAVAILABLE", "ALREADY_OBSERVING"}
                c._trace("sdk_http_budget", sid=sid[:8], code=code if code in codes else "UNREPORTED")
            except Exception:
                return

        page.runJavaScript(source, observed)
        return True  # Installed, never evidence that the SDK or delivery works.
    except Exception as error:
        try:
            controller._trace("sdk_http_budget_install_failed", sid=sid[:8], error=type(error).__name__)
        except Exception:
            pass
        return False  # Keep the original sender and all original guards.
