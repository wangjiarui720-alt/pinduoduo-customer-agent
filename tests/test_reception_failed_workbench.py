"""Selected cold-start errors need fresh proof, never a forced reload or send."""
import copy
import json
import shutil
import subprocess
import unittest
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from tests import test_reception_fleet_startup_retry as startup


class FailedWorkbenchTests(unittest.TestCase):
    def fixture(self):
        h, browser = startup.FailedStartupPageTests().fixture()
        h.host.current_session_id = 'a'
        page = browser.view.page()
        page.runJavaScript = Mock()
        browser.page_state = NS(emit=Mock())
        browser.view.url = lambda: NS(toString=lambda:
            'https://im.jinritemai.com/pc_seller_v2/main/workspace')
        return h, browser, page

    @staticmethod
    def result():
        return {'document_epoch': '1000', 'account': {
            'schema_version': 1, 'platform': 'douyin', 'account_identity_verified': True,
            'identity': {'shop_id': 'shop-a', 'operator_id': 'user-a'},
            'identity_sources': {key: {'kind': 'window_descriptor', 'global_key': 'fixture',
                'path': [key], 'evidence': 'fixture'}
                for key in ('shop_id', 'operator_id')},
            'account_state': {'login_expired': False, 'network_error': False},
            'account_diagnostics': []}}

    def callback(self, h, page):
        h.start()
        page.runJavaScript.assert_called_once()
        return page.runJavaScript.call_args.args[1]

    def test_ready_proof_emits_normal_ready_once_but_does_not_grant_identity_or_admission(self):
        h, browser, page = self.fixture()
        callback = self.callback(h, page)
        # Use the normalizer's actual identity-source contract, independent of
        # the selected-page coordinator guard.
        from core.reception_dom import normalize_account_identity
        raw = self.result()
        self.assertTrue(normalize_account_identity(raw['account'], 'douyin')['verified'])
        callback(raw)
        callback(raw)
        browser.page_state.emit.assert_called_once_with('ready', '平台接待页面已恢复，正在核验账号…')
        browser.reload.assert_not_called()
        self.assertEqual(h.host.account_states['a'], 'unverified')
        self.assertEqual(h.adapter.runs, {})
        # Only normal host identity/source completion admits the store.
        h.host.page_states['a'] = ('ready', '')
        h.host.account_states['a'] = 'verified'
        h.adapter.ready['a'] = True
        self.assertTrue(h.c.tick()['stores']['a']['ready'])

    def test_stale_or_revoked_callbacks_never_emit_ready(self):
        for case in ('pause', 'selected', 'epoch', 'page', 'profile', 'binding', 'preference',
                     'pending', 'in_flight', 'unknown', 'cleanup', 'page_state', 'route',
                     'url', 'disposed', 'deleting', 'expired'):
            with self.subTest(case=case):
                h, browser, page = self.fixture()
                callback = self.callback(h, page)
                if case == 'pause': h.c.pause(['a'])
                elif case == 'selected': h.host.current_session_id = 'b'
                elif case == 'epoch': h.host._identity_epochs['a'] += 1
                elif case == 'page': browser.view.page = lambda: object()
                elif case == 'profile': browser.profile = object()
                elif case == 'binding': h.registry.records['a']['shop_id'] = 'other'
                elif case == 'preference': h.registry.records['a']['ai_enabled'] = False
                elif case in ('pending', 'in_flight'): h.shutdown['a'] = {case: True}
                elif case == 'unknown': h.unknown['a'] = True
                elif case == 'cleanup': h.source['a']['cleanup_confirmed'] = False
                elif case == 'page_state': h.host.page_states['a'] = ('loading', '')
                elif case == 'route': browser.current_route_kind = 'login'
                elif case == 'url': browser.view.url = lambda: NS(toString=lambda: 'https://example.invalid')
                elif case == 'disposed': h.host._disposed = True
                elif case == 'deleting': h.host._deleting_sessions.add('a')
                else: h.now = 10
                callback(self.result())
                browser.page_state.emit.assert_not_called()
                browser.reload.assert_not_called()

    def test_missing_bad_or_foreign_identity_does_not_change_page_state(self):
        cases = [None, {}, {'document_epoch': '1000'}, self.result(), self.result(), self.result()]
        cases[3]['account']['identity']['shop_id'] = 'other'
        cases[4]['account']['account_diagnostics'] = ['ACCOUNT_UNAVAILABLE']
        cases[5]['document_epoch'] = ''
        for raw in cases:
            with self.subTest(raw=raw):
                h, browser, page = self.fixture()
                self.callback(h, page)(copy.deepcopy(raw))
                browser.page_state.emit.assert_not_called()

    def test_probe_is_bounded_and_old_callback_cannot_consume_the_next_read(self):
        h, browser, page = self.fixture()
        old = self.callback(h, page)
        h.now = 9
        h.c.tick()
        self.assertEqual(page.runJavaScript.call_count, 1)
        h.now = 10
        h.c.tick()
        self.assertEqual(page.runJavaScript.call_count, 2)
        new = page.runJavaScript.call_args.args[1]
        old(self.result())
        browser.page_state.emit.assert_not_called()
        new(self.result())
        browser.page_state.emit.assert_called_once()

    def test_read_only_recheck_is_not_blocked_by_an_earlier_background_reload(self):
        h, browser, page = self.fixture()
        h.c._startup_reloads['a'] = {'at': h.now, 'count': 0}
        self.callback(h, page)(self.result())
        browser.page_state.emit.assert_called_once()
        browser.reload.assert_not_called()

    def test_ready_loading_login_and_foreign_pages_are_not_probed(self):
        for case in ('ready', 'loading', 'login', 'foreign', 'pending', 'cleanup'):
            with self.subTest(case=case):
                h, browser, page = self.fixture()
                if case in ('ready', 'loading'): h.host.page_states['a'] = (case, '')
                elif case == 'login': browser.current_route_kind = 'login'
                elif case == 'foreign': browser.view.url = lambda: NS(toString=lambda: 'https://example.invalid')
                elif case == 'pending': h.shutdown['a'] = {'pending': True}
                else: h.source['a']['cleanup_confirmed'] = False
                h.start()
                page.runJavaScript.assert_not_called()
                browser.reload.assert_not_called()


@unittest.skipUnless(shutil.which('node'), 'Node required to execute the production proof script')
class FailedWorkbenchScriptTests(unittest.TestCase):
    def test_only_current_complete_official_sdk_success_can_return_account_proof(self):
        from ui.reception_sdk_health import _ready_workbench_script
        # Account extraction is an existing independently tested dependency.
        # Exercise the new production lifecycle/SDK checks in real JavaScript.
        with patch('ui.reception_sdk_health.build_account_identity_script', return_value='({fixture:true})'):
            script = _ready_workbench_script()
        setup = """
global.location={origin:'https://im.jinritemai.com',pathname:'/pc_seller_v2/main/workspace'};
global.document={readyState:'complete'};global.performance={timeOrigin:1000};
const ctx={initResult:3},p={initResult:3,_coreIM:{ctx},_initPromise:null,_initOrFallbackLock:false};
const im={initialStatus:'succeed',pigeonIM:p};global.window={__monaGlobalStore:{data:{initContextData:{im}}}};
"""
        cases = [('', True), ("location.origin='https://example.invalid'", False),
            ("location.pathname='/login'", False), ("document.readyState='loading'", False),
            ("im.initialStatus='init'", False), ('p.initResult=5', False),
            ('ctx.initResult=5', False), ('p._initPromise={}', False),
            ('p._initOrFallbackLock=true', False),
            ("Object.defineProperty(ctx,'initResult',{get(){throw Error('must not read getter')}})", False)]
        for mutation, allowed in cases:
            with self.subTest(mutation=mutation):
                result = subprocess.run([shutil.which('node'), '-e', setup + mutation +
                    ';process.stdout.write(JSON.stringify(' + script + '));'],
                    text=True, capture_output=True, timeout=10, check=True)
                self.assertEqual(json.loads(result.stdout),
                    {'document_epoch': '1000', 'account': {'fixture': True}} if allowed else None)

    def test_document_or_sdk_changes_during_account_read_cannot_return_proof(self):
        from ui.reception_sdk_health import _ready_workbench_script
        for changed in ('performance.timeOrigin=2000', 'ctx.initResult=5'):
            with self.subTest(changed=changed):
                with patch('ui.reception_sdk_health.build_account_identity_script',
                           return_value='(()=>{' + changed + ';return {fixture:true}})()'):
                    script = _ready_workbench_script()
                setup = """
global.location={origin:'https://im.jinritemai.com',pathname:'/pc_seller_v2/main/workspace'};
global.document={readyState:'complete'};global.performance={timeOrigin:1000};
const ctx={initResult:3},p={initResult:3,_coreIM:{ctx},_initPromise:null,_initOrFallbackLock:false};
const im={initialStatus:'succeed',pigeonIM:p};global.window={__monaGlobalStore:{data:{initContextData:{im}}}};
"""
                result = subprocess.run([shutil.which('node'), '-e', setup +
                    'process.stdout.write(JSON.stringify(' + script + '));'],
                    text=True, capture_output=True, timeout=10, check=True)
                self.assertIsNone(json.loads(result.stdout))


class FailedWorkbenchHostTests(unittest.TestCase):
    def test_normal_browser_ready_event_schedules_fresh_account_probe(self):
        from tests import test_native_reception as native
        native.NativeReceptionTests.setUpClass()
        fixture = native.NativeReceptionTests('runTest')
        fixture.setUp()
        self.addCleanup(fixture.tearDown)
        host, sid = fixture.ui, fixture.b['session_id']
        browser = host.ensure_session_browser(sid)
        host.page_states[sid] = ('error', 'load failed')
        host.account_states[sid] = 'unverified'
        host._probe_account_identity = Mock()
        calls = []
        with patch('ui.native_reception.QTimer.singleShot', side_effect=lambda delay, callback: calls.append((delay, callback))):
            browser.page_state.emit('ready', '平台接待页面已恢复，正在核验账号…')
        self.assertEqual(host.page_states[sid][0], 'ready')
        self.assertEqual(host.account_states[sid], 'unverified')
        probes = [callback for delay, callback in calls if delay == 700]
        self.assertEqual(len(probes), 1)
        probes[0]()
        host._probe_account_identity.assert_called_once_with(sid, browser)
