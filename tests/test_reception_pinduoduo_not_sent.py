"""Only a correlated pre-click renderer rejection proves no PDD send."""
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from ui.reception_auto_reply import OwnedPageTransport


class PddNotSentReceiptTests(unittest.TestCase):
    def result(self,mode):
        captured={}
        def script(*args,**kwargs):
            captured['nonce']=kwargs['dispatch_nonce']
            return 'synthetic'
        def run(script,callback):
            raw={'status':'BLOCKED','submitted':False,'side_effect_started':False,
                 'dispatch_nonce':captured['nonce'],'diagnostics':['SEND_PREFLIGHT_CHANGED'],
                 'verified_not_sent':True}
            if mode=='wrong_nonce':raw['dispatch_nonce']='wrong'
            if mode=='clicked':raw['submitted']=True
            if mode=='unknown_reason':raw['diagnostics']=['SEND_ALREADY_ATTEMPTED']
            if mode=='unknown_effect':raw.pop('side_effect_started')
            callback(raw)
        results=[]
        with patch('ui.reception_auto_reply.build_send_script',side_effect=script), \
                patch('ui.reception_native_input.owned_input_target',return_value=('view','proxy')), \
                patch('ui.reception_auto_reply.QTimer.singleShot'):
            OwnedPageTransport().send(SimpleNamespace(runJavaScript=run),{'platform':'pinduoduo'},
                None,{},'candidate',results.append,authorized=lambda:True)
        return results[0]

    def test_only_current_nonce_and_known_preclick_branch_are_not_sent(self):
        self.assertTrue(self.result('valid')['verified_not_sent'])
        for mode in ('wrong_nonce','clicked','unknown_reason','unknown_effect'):
            with self.subTest(mode=mode):
                self.assertNotIn('verified_not_sent',self.result(mode))


if __name__=='__main__':
    unittest.main()
