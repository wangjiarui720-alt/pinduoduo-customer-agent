"""Native SDK timeout ownership and rollback, without accounts or network I/O."""
import json
from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

import ui.reception_sdk_http_budget as budget
from ui.reception_auto_reply import OwnedPageTransport


SESSION = dict(session_id='session-test', platform='douyin', shop_id='shop-test',
               user_id='operator-test', identity_verified=True, ai_enabled=True, auto_reply_enabled=True)


HARNESS = r"""
const vm=require('node:vm');
const fs=require('node:fs');
const source=JSON.parse(fs.readFileSync(0,'utf8'));
const cases=['active','failed','ready','wrong_shop','wrong_operator','unverified','network_error',
'diagnostics','wrong_route','wrong_context','wrong_http_context','different_options','alias_defaults',
'accessor','readonly','custom','mixed','unsupported_resolver','changed_account','changed_context',
'changed_sdk','write_error','commit_then_error','replacement_context','expired','repeat','wrong_binding','late_sdk',
'expired_rearm','ready_rearm'];
const setup=`
globalThis.window=globalThis;
globalThis.location={origin:'https://im.jinritemai.com',pathname:'/pc_seller_v2/main/workspace'};
let now=0;globalThis.performance={timeOrigin:1234,now:()=>now};
const timers=[],calls={request:0,init:0,send:0,getter:0};globalThis.setTimeout=f=>timers.push(f);
const account={adapter_verified:true,account_identity_verified:true,account_diagnostics:[],
account_state:{login_expired:false,network_error:false},identity:{shop_id:'shop-test',operator_id:'operator-test'}};
const ServiceContainer={Instance:{resolve:(id,key)=>key==='netManager'?net:undefined}};
class Context{resolve(e){return ServiceContainer.Instance.resolve(this.id,e)}}
const ctx=new Context();ctx.id='context-test';ctx.options={timeout:2500};ctx.initResult=1;
const defaults={timeout:2500};const axios=()=>{calls.request++;throw Error('forbidden');};axios.defaults=defaults;
const http={__internal_ctx:ctx,option:ctx.options,instance:axios};
const net={__internal_ctx:ctx,http};
const core={ctx};const pigeon={_coreIM:core,initResult:0,_initPromise:{},_initOrFallbackLock:true};
const facade={pigeonIM:pigeon};const im={im:facade};window.__monaGlobalStore={data:{initContextData:im}};
for(const o of [pigeon,core,facade]){o.init=()=>calls.init++;o.sendText=()=>calls.send++;}
net.send=()=>calls.request++;net.sendByHttp=()=>calls.request++;axios.request=()=>calls.request++;
const cfg={version:1,shop:'shop-test',operator:'operator-test',binding:'a'.repeat(64)};
let reads=0;
const readAccount=()=>{reads++;if(testCase==='changed_account'&&reads===2)account.identity.shop_id='other';
 if(testCase==='changed_context'&&reads===2)pigeon._coreIM={ctx};
 if(testCase==='changed_sdk'&&reads===2){pigeon.initResult=3;ctx.initResult=3;}return account;};
switch(testCase){
case 'failed':pigeon.initResult=5;ctx.initResult=5;pigeon._initPromise=null;pigeon._initOrFallbackLock=false;break;
case 'ready':case 'ready_rearm':pigeon.initResult=3;ctx.initResult=3;break;
case 'wrong_shop':account.identity.shop_id='other';break;
case 'wrong_operator':account.identity.operator_id='other';break;
case 'unverified':account.account_identity_verified=false;break;
case 'network_error':account.account_state.network_error=true;break;
case 'diagnostics':account.account_diagnostics=['unverified'];break;
case 'wrong_route':location.origin='https://unrelated.example';break;
case 'wrong_context':net.__internal_ctx={};break;
case 'wrong_http_context':http.__internal_ctx={};break;
case 'different_options':http.option={timeout:2500};break;
case 'alias_defaults':axios.defaults=ctx.options;break;
case 'accessor':Object.defineProperty(ctx.options,'timeout',{get(){calls.getter++;return 2500;}});break;
case 'readonly':Object.defineProperty(defaults,'timeout',{writable:false});break;
case 'custom':ctx.options.timeout=5000;defaults.timeout=5000;break;
case 'mixed':defaults.timeout=8000;break;
case 'unsupported_resolver':ctx.resolve=function(){calls.request++;};break;
case 'write_error':case 'commit_then_error':axios.defaults=new Proxy(defaults,{defineProperty(t,k,d){
 if(d.value===10000){if(testCase==='commit_then_error')Reflect.defineProperty(t,k,d);throw Error('test');}
 return Reflect.defineProperty(t,k,d);}});break;
case 'wrong_binding':cfg.binding='invalid';break;
case 'late_sdk':delete core.ctx;break;
}
`;
const tail=`
const first=configure(cfg,readAccount);
if(testCase==='late_sdk'){core.ctx=ctx;timers.shift()();}
if(testCase==='replacement_context'){
 const next=new Context();next.id='context-test';next.options={timeout:2500};next.initResult=1;
 // Registered services are rebound to the new live context, not old objects.
 core.ctx=next;net.__internal_ctx=next;http.__internal_ctx=next;http.option=next.options;
 axios.defaults={timeout:2500};timers.shift()();
}
if(testCase==='expired'){now=120001;timers.shift()();}
if(testCase==='expired_rearm'){
 now=120001;timers.shift()();ctx.options.timeout=2500;defaults.timeout=2500;configure(cfg,readAccount);
}
if(testCase==='ready_rearm'){
 pigeon.initResult=0;ctx.initResult=1;configure(cfg,readAccount);
}
const timerCount=timers.length;
if(testCase==='repeat')configure(cfg,readAccount);
JSON.stringify({first,state:window.__vutideOwnedSdkHttpBudgetV1,
 outer:core.ctx.options===ctx.options&&testCase==='accessor'?'accessor':core.ctx.options.timeout,
 inner:axios.defaults.timeout,oldOuter:testCase==='accessor'?'accessor':ctx.options.timeout,
 calls,timerCount,timersAfter:timers.length,ready:pigeon.initResult});
`;
const output={};
for(const testCase of cases){const context={testCase};vm.createContext(context);
 try{vm.runInContext(setup,context);vm.runInContext('const configure=('+source+');',context);
 output[testCase]=JSON.parse(vm.runInContext(tail,context));}
 catch(error){output[testCase]={error:String(error)};}}
console.log(JSON.stringify(output));
"""


class SdkHttpBudgetScriptTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        node = shutil.which('node')
        if not node:
            raise RuntimeError('Node is required for SDK contract verification')
        result = subprocess.run([node, '-e', HARNESS], input=json.dumps(budget._BOOTSTRAP),
                                text=True, encoding='utf-8', capture_output=True, timeout=30)
        if result.returncode:
            raise AssertionError(result.stderr)
        cls.results = json.loads(result.stdout)

    def row(self, name):
        row = self.results[name]
        self.assertNotIn('error', row)
        self.assertEqual(row['calls'], dict(request=0, init=0, send=0, getter=0))
        return row

    def test_configures_outer_timer_and_copied_http_default_without_starting_requests(self):
        for name in ('active', 'failed'):
            with self.subTest(name=name):
                row = self.row(name)
                self.assertEqual((row['outer'], row['inner']), (10000, 10000))
                self.assertEqual(row['state']['configured'], 1)
                self.assertEqual(row['first']['code'], 'CONFIGURED')
                self.assertNotEqual(row['ready'], 3)

    def test_healthy_sdk_and_wrong_route_or_binding_are_untouched(self):
        for name in ('ready', 'wrong_route', 'wrong_binding'):
            with self.subTest(name=name):
                row = self.row(name)
                self.assertEqual((row['outer'], row['inner']), (2500, 2500))

    def test_account_scope_and_live_identity_are_required(self):
        for name in ('wrong_shop', 'wrong_operator', 'unverified', 'network_error', 'diagnostics', 'changed_account'):
            with self.subTest(name=name):
                row = self.row(name)
                self.assertEqual((row['outer'], row['inner']), (2500, 2500))

    def test_exact_registered_context_and_http_option_ownership_are_required(self):
        for name in ('wrong_context', 'wrong_http_context', 'different_options', 'alias_defaults',
                     'unsupported_resolver', 'changed_context', 'changed_sdk'):
            with self.subTest(name=name):
                row = self.row(name)
                self.assertEqual((row['outer'], row['inner']), (2500, 2500))

    def test_custom_or_unwritable_timeouts_never_create_a_partial_update(self):
        for name, expected in (('accessor', ('accessor', 2500)), ('readonly', (2500, 2500)),
                               ('custom', (5000, 5000)), ('mixed', (2500, 8000))):
            with self.subTest(name=name):
                row = self.row(name)
                self.assertEqual((row['outer'], row['inner']), expected)

    def test_throwing_update_including_commit_then_error_restores_both_defaults(self):
        for name in ('write_error', 'commit_then_error'):
            with self.subTest(name=name):
                row = self.row(name)
                self.assertEqual((row['outer'], row['inner']), (2500, 2500))
                self.assertEqual(row['first']['code'], 'UPDATE_CANCELLED')
                self.assertEqual(row['state']['configured'], 0)

    def test_same_document_reinitialization_uses_new_registered_objects(self):
        row = self.row('replacement_context')
        self.assertEqual((row['outer'], row['inner'], row['oldOuter']), (10000, 10000, 10000))
        self.assertEqual(row['state']['configured'], 2)

    def test_polling_is_bounded_and_duplicate_bootstrap_does_not_add_timers(self):
        self.assertEqual(self.row('expired')['state']['code'], 'OBSERVATION_EXPIRED')
        row = self.row('repeat')
        self.assertEqual(row['timerCount'], row['timersAfter'])
        self.assertEqual(row['state']['configured'], 1)

    def test_initializing_sdk_may_appear_after_document_ready(self):
        row = self.row('late_sdk')
        self.assertEqual(row['first']['code'], 'WAITING')
        self.assertEqual((row['outer'], row['inner']), (10000, 10000))
        self.assertEqual(row['state']['configured'], 1)

    def test_fresh_owned_binding_can_resume_after_old_observer_or_ready_sdk_finishes(self):
        for name in ('expired_rearm', 'ready_rearm'):
            with self.subTest(name=name):
                row = self.row(name)
                self.assertEqual((row['outer'], row['inner']), (10000, 10000))
                self.assertEqual(row['state']['code'], 'CONFIGURED')


class FakeScripts:
    def __init__(self):
        self.items = []

    def find(self, name):
        return [script for script in self.items if script.name() == name]

    def insert(self, script):
        self.items.append(script)

    def remove(self, script):
        self.items.remove(script)


class FakePage:
    def __init__(self):
        self.collection = FakeScripts()
        self.runJavaScript = Mock()

    def scripts(self):
        return self.collection


class SdkHttpBudgetWiringTests(unittest.TestCase):
    def setUp(self):
        self.reset()
        self.patches = [patch.object(budget, 'QWebEnginePage', FakePage),
                        patch('ui.reception_auto_reply.effective_session', side_effect=lambda *_: self.record)]
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def reset(self):
        self.page = FakePage()
        self.browser = SimpleNamespace()
        self.record = dict(SESSION)
        self.stamp = (self.browser, self.page, object(), 1, 1)
        self.transport = OwnedPageTransport()
        self.transport._sdk_preflight_read_timeout = 30.0
        self.host = SimpleNamespace(_disposed=False, browsers={'session-test': self.browser},
            account_states={'session-test': 'verified'}, page_states={'session-test': ('ready', '')},
            _host_lock_failed=False, _host_lock=SimpleNamespace(isLocked=lambda: True))
        from core.reception_profiles import production_profile
        self.controller = SimpleNamespace(host=self.host, _disposed=False,
            _bindings={'session-test': self.browser}, transport=self.transport,
            core=SimpleNamespace(_douyin_pilot_only=False), is_enabled=lambda sid: True,
            shutdown_state=lambda sid: dict(pending=False, in_flight=False, unverified_dispatch=False),
            _owned_stamp=lambda sid: self.stamp, _profile=production_profile, _trace=Mock())

    def install(self):
        return budget.install(self.controller, 'session-test', self.browser)

    def test_installs_main_world_top_level_and_also_checks_current_document(self):
        self.assertTrue(self.install())
        script, = self.page.collection.items
        self.assertFalse(script.runsOnSubFrames())
        self.assertEqual(script.worldId(), budget.QWebEngineScript.ScriptWorldId.MainWorld.value)
        self.assertEqual(script.injectionPoint(), budget.QWebEngineScript.InjectionPoint.DocumentReady)
        self.assertEqual(script.sourceCode(), budget.build_script(self.record))
        self.assertTrue(self.install())
        self.assertEqual(len(self.page.collection.items), 1)
        self.assertEqual(self.page.runJavaScript.call_count, 2)

    def test_new_verified_account_replaces_future_script_and_old_callback_is_ignored(self):
        self.assertTrue(self.install())
        callback = self.page.runJavaScript.call_args.args[1]
        self.record = dict(self.record, shop_id='another-shop')
        self.stamp = (*self.stamp[:3], 2, 2)
        self.assertTrue(self.install())
        self.assertEqual(len(self.page.collection.items), 1)
        callback(dict(code='CONFIGURED', configured=1))
        self.controller._trace.assert_not_called()

    def test_pilot_injected_transport_unverified_account_and_busy_page_are_not_installed(self):
        checks = [lambda: setattr(self.controller.core, '_douyin_pilot_only', True),
                  lambda: setattr(self.controller, 'transport', SimpleNamespace()),
                  lambda: self.host.account_states.update({'session-test': 'unverified'}),
                  lambda: setattr(self.controller, 'shutdown_state', lambda sid: dict(pending=True)),
                  lambda: setattr(self.host, '_host_lock_failed', True),
                  lambda: setattr(self.controller, 'is_enabled', lambda sid: False),
                  lambda: setattr(self.controller, '_profile', lambda s: {'verified': True, 'read_only': True}),
                  lambda: setattr(self.controller, 'is_enabled', lambda sid: None),
                  lambda: setattr(self.host, '_host_lock_failed', None)]
        for change in checks:
            with self.subTest(change=checks.index(change)):
                self.reset()
                change()
                self.assertFalse(self.install())
                self.assertEqual(self.page.collection.items, [])
                self.page.runJavaScript.assert_not_called()

    def test_other_platform_disabled_policy_or_missing_binding_does_not_build_script(self):
        for changes in ({'platform': 'pinduoduo'}, {'identity_verified': False}, {'ai_enabled': False},
                        {'auto_reply_enabled': False}, {'shop_id': ''}, {'user_id': '0'}):
            with self.subTest(changes=changes):
                self.assertIsNone(budget.build_script(dict(SESSION, **changes)))

    def test_installed_qt_script_collection_supports_the_used_api(self):
        from PyQt6.QtWebEngineCore import QWebEngineScriptCollection
        for name in ('find', 'insert', 'remove'):
            self.assertTrue(callable(getattr(QWebEngineScriptCollection, name, None)), name)

