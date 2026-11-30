"""An unselected workbench is not a failed attempt to read a chat composer."""
import json
import shutil
import subprocess
import unittest
from unittest.mock import patch

from ui.reception_sdk_health import _read_script


@unittest.skipUnless(shutil.which('node'), 'Node required for the production idle reader')
class EmptyWorkbenchRecoveryTests(unittest.TestCase):
    def run_reader(self, mutation='', account_mutation='', account_change=None,
                   pending=False, allow_retry=False, require_empty=False):
        account = dict(account_identity_verified=True, adapter_verified=True, account_diagnostics=[],
            account_state=dict(login_expired=False, network_error=False),
            identity=dict(shop_id='shop', operator_id='operator'))
        account.update(account_change or {})
        expr = '(()=>{' + account_mutation + ';return ' + json.dumps(account) + '})()'
        capability = "({native_context_state:'ready',available:false,diagnostics:['SDK_HISTORY_INITIALIZATION_FAILED']})"
        if pending:
            capability = "({native_context_state:'ready',available:false,diagnostics:['SDK_INITIALIZATION_PENDING']})"
        missing_chat = '(' + json.dumps(dict(account, composer_empty=False,
            diagnostics=['NATIVE_MESSAGE_LIST_UNAVAILABLE'])) + ')'
        with patch('ui.reception_sdk_health.build_sdk_send_probe_script', return_value=capability), \
             patch('ui.reception_sdk_health.build_snapshot_script', return_value=missing_chat), \
             patch('ui.reception_sdk_health.build_account_identity_script', return_value=expr):
            script = _read_script(('s', 'douyin', 'shop', 'operator', 'profile'), '1000',
                                  allow_retry=allow_retry, require_empty=require_empty)
        setup = """
global.performance={timeOrigin:1000};global.location={origin:'https://im.jinritemai.com',pathname:'/pc_seller_v2/main/workspace'};
const sym=Symbol('mobx administration');
const computed={value_:undefined,dependenciesState_:0,isComputing_:false};
const values=new Map([['currentConversation',computed]]),info={[sym]:{values_:values}};
const rootValues=new Map([['conversationsInfo',{value_:{storedValue:info}}]]);
const root={[sym]:{values_:rootValues}},ctx={Store:{instance:root}};
global.window={__monaGlobalStore:{data:{initContextData:ctx}}};
const input={tagName:'INPUT',type:'text',value:'',files:null};
const body={},nodes={'input,textarea,[contenteditable],[role=textbox]':[input]};
global.document={readyState:'complete',body,documentElement:{},activeElement:body,
 querySelectorAll:k=>nodes[k]||[]};
"""
        output = subprocess.run([shutil.which('node'), '-e', setup + mutation +
            ';process.stdout.write(JSON.stringify(' + script + '));'],
            text=True, capture_output=True, check=True, timeout=10)
        return json.loads(output.stdout)

    def test_empty_workbench_can_prove_idle_without_a_chat_composer(self):
        self.assertEqual(self.run_reader(), {'reason': 'SDK_HISTORY_INITIALIZATION_FAILED',
            'document_epoch': '1000', 'idle': True})

    def test_missing_dirty_busy_selected_or_foreign_workbench_never_grants_idle(self):
        for mutation in ("delete computed.value_", 'computed.value_={}', 'computed.dependenciesState_=1',
                'computed.isComputing_=true', "values.delete('currentConversation')",
                "Object.defineProperty(computed,'value_',{get(){throw Error('getter must not run')}})",
                "input.value='draft'", 'input.files=[{}]', "input.type='password'",
                "input.tagName='TEXTAREA'", 'document.activeElement=input',
                "document.readyState='loading'", "location.origin='https://example.invalid'",
                "nodes['.messageList,#im-input-box,textarea,[contenteditable],[role=dialog],[aria-modal=true],dialog[open]']=[{}]",
                "rootValues.delete('conversationsInfo')", 'performance.timeOrigin=2000'):
            with self.subTest(mutation=mutation):
                self.assertIsNone(self.run_reader(mutation))

    def test_scope_or_cached_selection_changing_during_account_read_is_rejected(self):
        for change in ('computed.value_={}', 'computed.dependenciesState_=1',
                       'performance.timeOrigin=2000', "input.value='draft'", 'ctx.Store.instance={}'):
            with self.subTest(change=change):
                self.assertIsNone(self.run_reader(account_mutation=change))

    def test_foreign_or_unverified_account_is_rejected(self):
        for change in ({'identity': {'shop_id': 'other', 'operator_id': 'operator'}},
                       {'identity': {'shop_id': 'shop', 'operator_id': 'other'}},
                       {'account_identity_verified': False}, {'account_diagnostics': ['UNKNOWN']},
                       {'account_state': {'login_expired': True, 'network_error': False}}):
            with self.subTest(change=change):
                self.assertIsNone(self.run_reader(account_change=change))
