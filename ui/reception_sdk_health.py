"""Bounded recovery of an observed, settled Feige initialization failure.

No SDK initializer, sender, persistent record or reply policy is modified.
The existing page-resume admission owns all work after a normal reload.
"""
import json
import os

from core.reception_dom import (build_sdk_send_probe_script, build_snapshot_script,
                                build_account_identity_script)


_FAILURE = 'SDK_HISTORY_INITIALIZATION_FAILED'
_CHECK_SECONDS = 120.0
_RELOAD_SECONDS = 600.0
_READ_SECONDS = 10.0
_RETRY_PENDING = 'SDK_HISTORY_RETRY_PENDING'
_RETRY_STALLED = 'SDK_HISTORY_RETRY_STALLED'
_RETRY_OBSERVATION_SECONDS = 240.0


def _focus_epoch():
    """One app-owned counter, without retaining a disposed coordinator."""
    from PyQt6.QtWidgets import QApplication
    app = QApplication.instance()
    if not isinstance(app, QApplication):
        return None
    if not hasattr(app, '_vutide_sdk_focus_epoch'):
        app._vutide_sdk_focus_epoch = 0

        def changed(*_args):
            app._vutide_sdk_focus_epoch += 1

        app.focusChanged.connect(changed)
        app.focusWindowChanged.connect(changed)
    return app._vutide_sdk_focus_epoch


def _ready_workbench_script():
    """Read the current SDK/document; never initialize, reload or send."""
    return ("(()=>{try{const d=(o,k)=>o&&Object.getOwnPropertyDescriptor(o,k)?.value;"
            "const documentEpoch=String(performance.timeOrigin);"
            "const ready=()=>{const im=window.__monaGlobalStore?.data?.initContextData?.im,"
            "p=d(im,'pigeonIM'),ctx=d(d(p,'_coreIM'),'ctx');"
            "return location.origin==='https://im.jinritemai.com'&&"
            "location.pathname==='/pc_seller_v2/main/workspace'&&document.readyState==='complete'&&"
            "String(performance.timeOrigin)===documentEpoch&&d(im,'initialStatus')==='succeed'&&"
            "d(p,'initResult')===3&&d(ctx,'initResult')===3&&"
            "d(p,'_initPromise')===null&&d(p,'_initOrFallbackLock')===false};"
            "if(!ready())return null;const account=(" + build_account_identity_script('douyin') + ");"
            "return ready()?{document_epoch:documentEpoch,account}:null;"
            "}catch(_){return null}})()")


def _read_script(binding, document, *, allow_retry=False, require_empty=False):
    expected = json.dumps({'shop': binding[2], 'operator': binding[3], 'document': document})
    return ("(()=>{const expected=" + expected + ";const allowRetry=" + json.dumps(allow_retry is True)
            + ",requireEmpty=" + json.dumps(require_empty is True) + ";const capability=()=> ("
            + build_sdk_send_probe_script('douyin') + ");"
            "const failed=()=>{const c=capability();return c?.native_context_state==='ready'&&"
            "c.available===false&&c.diagnostics?.length===1&&"
            "c.diagnostics[0]==='SDK_HISTORY_INITIALIZATION_FAILED'};"
            "const retrying=()=>{try{if(capability()?.native_context_state!=='ready')return false;"
            "const d=(o,k)=>o&&Object.getOwnPropertyDescriptor(o,k)?.value,"
            "im=window.__monaGlobalStore?.data?.initContextData?.im,p=d(im,'pigeonIM'),"
            "ctx=d(d(p,'_coreIM'),'ctx'),task=d(p,'_initPromise');"
            "return d(p,'initResult')===5&&d(ctx,'initResult')===1&&task!==null&&"
            "typeof task==='object'&&d(p,'_initOrFallbackLock')===true}catch(_){return false}};"
            "if(String(performance.timeOrigin)!==expected.document||(!failed()&&!retrying()))return null;"
            "const s=(" + build_snapshot_script('douyin') + ");"
            "const accountOK=s?.account_identity_verified===true&&s.adapter_verified===true&&"
            "s.account_diagnostics?.length===0&&s.account_state?.login_expired===false&&"
            "s.account_state?.network_error===false&&s.identity?.shop_id===expected.shop&&"
            "s.identity?.operator_id===expected.operator;"
            "if(!accountOK||String(performance.timeOrigin)!==expected.document)return null;"
            "if(!failed()&&retrying()&&!allowRetry)return {reason:'SDK_HISTORY_RETRY_PENDING',"
            "document_epoch:expected.document,idle:false};"
            "const chatIdle=!requireEmpty&&!(s?.account_identity_verified!==true||s.adapter_verified!==true||"
            "s.account_diagnostics?.length!==0||s.account_state?.login_expired!==false||"
            "s.account_state?.network_error!==false||s.identity?.shop_id!==expected.shop||"
            "s.identity?.operator_id!==expected.operator||s.baseline?.document_epoch!==expected.document||"
            "s.composer_empty!==true||s.attachments_present!==false||s.render_pending!==false||"
            "String(performance.timeOrigin)!==expected.document);"
            "if(!chatIdle&&!(" + _empty_workbench_script() + "))return null;"
            "if(String(performance.timeOrigin)!==expected.document)return null;"
            "const reason=failed()?'SDK_HISTORY_INITIALIZATION_FAILED':"
            "allowRetry&&retrying()?'SDK_HISTORY_RETRY_STALLED':'';if(!reason)return null;"
            "return {reason,document_epoch:expected.document,idle:true,"
            "...(requireEmpty?{empty_workbench:true}:{})};})()")


def _empty_workbench_script():
    """Alternative idle proof using an already computed empty selection.

    No application getters or SDK requests are invoked. An absent/dirty cache
    is not an empty selection; all editing controls must independently agree.
    ``expected`` belongs to the enclosing, same-document failure reader.
    """
    return ("(()=>{try{"
        "const desc=(o,k)=>{if(!o||typeof o!=='object')return;const d=Object.getOwnPropertyDescriptor(o,k);"
        "return d&&Object.prototype.hasOwnProperty.call(d,'value')?d:undefined},"
        "own=(o,k)=>desc(o,k)?.value,path=(o,ks)=>{for(const k of ks)o=own(o,k);return o},"
        "admin=o=>{if(!o||typeof o!=='object')return;const syms=Object.getOwnPropertySymbols(o);"
        "if(syms.length>8)return;const keys=syms.filter(k=>/mobx/i.test(Symbol.prototype.toString.call(k)));"
        "if(keys.length!==1)return;const m=path(o,[keys[0],'values_']);"
        "try{Map.prototype.has.call(m,null);return m}catch(_){return}},"
        "get=(m,k)=>m&&Map.prototype.get.call(m,k),"
        "field=(o,k)=>path(get(admin(o),k),['value_','storedValue']),"
        "rootNow=()=>path(window,['__monaGlobalStore','data','initContextData','Store','instance']);"
        "const root=rootNow(),info=field(root,'conversationsInfo'),values=admin(info),"
        "cached=get(values,'currentConversation');"
        "const idle=()=>{if(location.origin!=='https://im.jinritemai.com'||"
        "location.pathname!=='/pc_seller_v2/main/workspace'||document.readyState!=='complete'||"
        "String(performance.timeOrigin)!==expected.document||!root||rootNow()!==root||"
        "field(root,'conversationsInfo')!==info||!values||admin(info)!==values||"
        "get(values,'currentConversation')!==cached||!desc(cached,'value_')||"
        "own(cached,'value_')!==undefined||own(cached,'dependenciesState_')!==0||"
        "own(cached,'isComputing_')!==false||"
        "![document.body,document.documentElement].includes(document.activeElement)||"
        "document.querySelectorAll('.messageList,#im-input-box,textarea,[contenteditable],[role=dialog],[aria-modal=true],dialog[open]').length)return false;"
        "const inputs=Array.from(document.querySelectorAll('input,textarea,[contenteditable],[role=textbox]'));"
        "return inputs.length>0&&inputs.length<=16&&inputs.every(e=>e.tagName==='INPUT'&&"
        "['text','search'].includes(e.type)&&typeof e.value==='string'&&!e.value.trim()&&"
        "(!e.files||e.files.length===0))};"
        "if(!idle())return false;const a=(" + build_account_identity_script('douyin') + ");"
        "return a?.account_identity_verified===true&&a.adapter_verified===true&&"
        "Array.isArray(a.account_diagnostics)&&a.account_diagnostics.length===0&&"
        "a.account_state?.login_expired===false&&a.account_state?.network_error===false&&"
        "a.identity?.shop_id===expected.shop&&a.identity?.operator_id===expected.operator&&idle();"
        "}catch(_){return false}})()")


class SdkInitializationRecovery:
    def __init__(self, coordinator):
        self.coordinator = coordinator
        self.checks = {}
        self.reloaded = {}
        self.retrying = {}

    def _target(self, sid):
        c, h = self.coordinator, self.coordinator.host
        if (c._disposed or h._disposed or sid not in c._targets or sid in c._explicit_pause
                or sid in c._page_resumes or sid in getattr(h, '_deleting_sessions', ())
                or sid in getattr(c, '_pilot_only', ()) or os.environ.get('VUTIDE_DOUYIN_PILOT_ONLY') == '1'):
            return None
        record = h.registry.get(sid) or {}
        if (record.get('platform') != 'douyin' or record.get('identity_verified') is not True
                or record.get('auto_reply_enabled') is not True or record.get('ai_enabled') is not True
                or h.account_states.get(sid) != 'verified' or h.page_states.get(sid, ('',))[0] != 'ready'):
            return None
        # The real owned transport, not an injected integration or a pilot.
        from ui.reception_auto_reply import OwnedPageTransport
        if not isinstance(getattr(h.auto_controller, 'transport', None), OwnedPageTransport):
            return None
        state = c.fleet.metadata([sid])['stores'][sid]
        shutdown = h.auto_controller.shutdown_state(sid)
        if (any(state.get(k) is not True for k in ('enabled', 'requested', 'ready'))
                or state.get('stop_unverified') is True or state.get('dispatch_pending') is not False
                or any(shutdown.get(k) is not False for k in ('pending', 'in_flight', 'unverified_dispatch'))):
            return None
        binding, owner = c._binding(sid), c._owner_signature(sid)
        scope, _ = h.store_source.current_scope(sid)
        if (binding is None or owner is None or scope.platform != 'douyin'
                or (scope.shop_id, scope.operator_id) != binding[2:4]):
            return None
        document = scope.document_epoch.partition(':')[2]
        selected = sid == getattr(h, 'current_session_id', None)
        focus_epoch = None
        if selected:
            focused = getattr(owner[0].view, 'hasFocus', None)
            if not callable(focused) or focused() is not False:
                return None
            focus_epoch = _focus_epoch()
            if type(focus_epoch) is not int:
                return None
        return (binding, owner, document, selected, focus_epoch) if document else None

    def tick(self):
        c, now = self.coordinator, self.coordinator.clock()
        for sid in tuple(self.checks):
            if sid not in c._targets:
                self.checks.pop(sid, None)
                self.reloaded.pop(sid, None)
                self.retrying.pop(sid, None)
        for sid in tuple(c._targets):
            previous = self.checks.get(sid)
            if (previous is not None and now - previous[0] < _CHECK_SECONDS
                    or now - self.reloaded.get(sid, -1e30) < _RELOAD_SECONDS):
                continue
            token = (now, object())
            self.checks[sid] = token
            try:
                target = self._target(sid)
                if target is None:
                    self.retrying.pop(sid, None)
                    return
                previous_retry = self.retrying.get(sid)
                if previous_retry is not None and (previous_retry[1] != target
                        or now - previous_retry[2] > _CHECK_SECONDS + _READ_SECONDS):
                    self.retrying.pop(sid, None)
                    previous_retry = None
                allow_retry = (previous_retry is not None
                               and previous_retry[3] >= 2
                               and now - previous_retry[0] >= _RETRY_OBSERVATION_SECONDS)
                target[1][1].runJavaScript(_read_script(target[0], target[2],
                    allow_retry=allow_retry, require_empty=target[3]),
                    lambda raw, sid=sid, token=token, target=target: self._received(sid, token, target, raw))
                return  # At most one new renderer read per fleet tick.
            except Exception:
                self.retrying.pop(sid, None)
                return

    def _received(self, sid, token, target, raw):
        c = self.coordinator
        if self.checks.get(sid) is not token:
            return
        # Consume the callback before any synchronous stop/load callback.
        self.checks[sid] = (token[0], object())
        try:
            if (not 0 <= c.clock() - token[0] < _READ_SECONDS or self._target(sid) != target
                    or type(raw) is not dict or type(raw.get('idle')) is not bool):
                self.retrying.pop(sid, None)
                return
            if raw == {'reason': _RETRY_PENDING, 'document_epoch': target[2], 'idle': False}:
                previous = self.retrying.get(sid)
                if (previous is None or previous[1] != target
                        or c.clock() - previous[2] > _CHECK_SECONDS + _READ_SECONDS):
                    self.retrying[sid] = (c.clock(), target, c.clock(), 1)
                else:
                    self.retrying[sid] = (previous[0], target, c.clock(), min(3, previous[3] + 1))
                return  # A retry observation never grants reload permission.
            reason = raw.get('reason')
            expected = {'reason': reason, 'document_epoch': target[2], 'idle': True}
            if target[3]:
                if raw.get('empty_workbench') is not True:
                    self.retrying.pop(sid, None)
                    return
                expected['empty_workbench'] = True
            if reason not in {_FAILURE, _RETRY_STALLED} or raw != expected:
                self.retrying.pop(sid, None)
                return
            if reason == _RETRY_STALLED:
                previous = self.retrying.get(sid)
                if (previous is None or previous[1] != target
                        or previous[3] < 2 or token[0] - previous[0] < _RETRY_OBSERVATION_SECONDS
                        or token[0] - previous[2] > _CHECK_SECONDS + _READ_SECONDS):
                    return
            if not c.capture_page_resume(sid):
                return
            if sid not in c._page_resumes or sid in c._explicit_pause or c._disposed or c.host._disposed:
                return
            if target[3] and (sid != getattr(c.host, 'current_session_id', None)
                    or target[1][0].view.hasFocus() is not False or _focus_epoch() != target[4]):
                # Synchronous stop/UI callbacks may change focus. No navigation
                # has been requested; restore normal admission on this document.
                c._page_resumes.pop(sid, None)
                c._restore_at[sid] = c.clock()
                return
            self.reloaded[sid] = c.clock()
            self.retrying.pop(sid, None)
            target[1][0].reload()
            from utils.logger_loguru import get_logger
            get_logger(__name__).info('sdk_initialization_recovery pid={} cause={} empty_workbench={} action=page_reloaded',
                os.getpid(), 'HISTORY_RETRY_STALLED' if reason == _RETRY_STALLED else 'HISTORY_INIT_FAILED', target[3])
        except Exception:
            # A failed reload grants no readiness; the normal permit expires.
            return
