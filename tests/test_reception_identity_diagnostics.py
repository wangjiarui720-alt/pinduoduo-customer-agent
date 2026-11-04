"""Actual native reader on synthetic Node DOM/MST; no platform/profile IO."""
import copy
import json
import shutil
import subprocess
import unittest

from core.reception_dom import (DEFAULT_PROFILES, build_account_identity_script,
    build_snapshot_script, normalize_account_identity)
from tests.test_reception_dom import HARNESS


_UNSET=object()
SETUP=r"""
let unrelatedOwnKeys=0,windowOwnNames=0,applicationGetters=0;
const diagnosticTarget={state:{text:'PRIVATE_UNRELATED_PAYLOAD'}};
const diagnosticProxy=new Proxy(diagnosticTarget,{
 ownKeys(target){unrelatedOwnKeys++;if(p.throwDiagnosticRoot)throw Error('PRIVATE_DIAGNOSTIC_EXCEPTION');return Reflect.ownKeys(target);}
});
Object.defineProperty(window,'__unrelated_store__',{value:diagnosticProxy,configurable:true});
Object.defineProperty(window,'__accessor_store__',{configurable:true,get(){applicationGetters++;throw Error('application getter must not execute');}});
const originalOwnNames=Object.getOwnPropertyNames;
Object.getOwnPropertyNames=function(target){if(target===window)windowOwnNames++;return originalOwnNames(target);};
"""


@unittest.skipUnless(shutil.which('node'),'Node required for real reader diagnostics contract')
class ReceptionIdentityDiagnosticsTests(unittest.TestCase):
    def read(self, *, schema=_UNSET, throwing=False, account_only=True, mutation=None):
        builder=build_account_identity_script if account_only else build_snapshot_script
        if schema is _UNSET:
            script=builder('douyin')
        else:
            profile=copy.deepcopy(DEFAULT_PROFILES['douyin'])
            profile['schema_diagnostics']=schema
            script=builder('douyin',profile)
        wrapped='(()=>{'+SETUP+'const raw='+script+';return {raw,unrelatedOwnKeys,windowOwnNames,applicationGetters};})()'
        completed=subprocess.run([shutil.which('node'),'-e',HARNESS],input=json.dumps({
            'script':wrapped,'nativeFixture':True,'nativeSendFixture':True,
            'throwDiagnosticRoot':throwing,'nativeMutation':mutation}),
            text=True,encoding='utf-8',capture_output=True,check=True,timeout=12)
        self.assertNotIn('PRIVATE_UNRELATED_PAYLOAD',completed.stdout)
        self.assertNotIn('PRIVATE_DIAGNOSTIC_EXCEPTION',completed.stdout)
        value=json.loads(completed.stdout)
        self.assertEqual(value['clicks'],0)
        self.assertEqual(value['nativeSent'],[])
        self.assertEqual(value['composer'],'')
        result=value['result']
        self.assertEqual(result['applicationGetters'],0)
        return result

    def test_account_defaults_do_not_enumerate_window_or_unrelated_store(self):
        value=self.read()
        self.assertEqual(value['windowOwnNames'],0)
        self.assertEqual(value['unrelatedOwnKeys'],0)
        account=normalize_account_identity(value['raw'],'douyin')
        self.assertTrue(account['verified'],account['diagnostics'])
        self.assertEqual((account['shop_id'],account['user_id']),('shop-actual-1','operator-actual-1'))
        self.assertEqual(value['raw']['messages'],[])

    def test_throwing_unrelated_proxy_cannot_break_account_identity(self):
        value=self.read(throwing=True)
        account=normalize_account_identity(value['raw'],'douyin')
        self.assertTrue(account['verified'],account['diagnostics'])
        self.assertEqual(value['unrelatedOwnKeys'],0)
        self.assertEqual(value['windowOwnNames'],0)

    def test_only_exact_true_enables_the_diagnostic_root_scan(self):
        for flag in (False,None,0,1,'true'):
            with self.subTest(flag=flag):
                value=self.read(schema=flag,throwing=True)
                self.assertTrue(value['raw']['account_identity_verified'])
                self.assertEqual((value['windowOwnNames'],value['unrelatedOwnKeys']),(0,0))

    def test_explicit_schema_diagnostics_still_emits_redacted_root_shapes(self):
        value=self.read(schema=True)
        self.assertEqual(value['windowOwnNames'],1)
        self.assertEqual(value['unrelatedOwnKeys'],1)
        self.assertTrue(value['raw']['account_identity_verified'])
        self.assertTrue(any(code.startswith('LOGIN_ROOT:__unrelated_store__:') for code in value['raw']['diagnostics']))

    def test_explicit_diagnostics_keeps_existing_fail_closed_on_proxy_failure(self):
        value=self.read(schema=True,throwing=True)
        self.assertEqual(value['unrelatedOwnKeys'],1)
        self.assertFalse(value['raw']['account_identity_verified'])
        self.assertIn('NATIVE_MST_READ_FAILED',value['raw']['diagnostics'])
        self.assertFalse(normalize_account_identity(value['raw'],'douyin')['verified'])

    def test_snapshot_path_also_avoids_unrelated_diagnostic_roots(self):
        value=self.read(throwing=True,account_only=False)
        self.assertTrue(value['raw']['account_identity_verified'])
        self.assertEqual(len(value['raw']['messages']),3)
        self.assertEqual((value['windowOwnNames'],value['unrelatedOwnKeys']),(0,0))

    def test_canonical_mst_failure_is_not_hidden_by_skipping_diagnostics(self):
        value=self.read(throwing=True,mutation='missingShopId')
        self.assertEqual(value['unrelatedOwnKeys'],0)
        self.assertFalse(value['raw']['account_identity_verified'])
        self.assertIn('CURRENT_SHOP_ID_UNVERIFIED',value['raw']['account_diagnostics'])
        self.assertFalse(normalize_account_identity(value['raw'],'douyin')['verified'])


if __name__=='__main__':
    unittest.main()
