"""Transport boundary: revocation, late callbacks and unknown native results."""
from types import SimpleNamespace
from unittest.mock import patch
import unittest

from ui.reception_auto_reply import OwnedPageTransport


class NativeTransportTests(unittest.TestCase):
    def run_transport(self, scenario):
        timers, results, keys, captured = [], [], [], {}
        allowed = [True]
        def build(*args, **kwargs):
            captured['nonce'] = kwargs['dispatch_nonce']
            return 'prepare'
        def run(script, callback):
            if script == 'prepare':
                receipt = {'status':'PREPARED_NATIVE_INPUT','submitted':False,'confirmed':False,
                    'side_effect_started':False,'dispatch_nonce':captured['nonce'],'diagnostics':[]}
                captured['prepared'] = lambda: callback(receipt)
                if scenario != 'late_prepare':
                    callback(receipt)
                    if scenario == 'duplicate_prepare': callback(receipt)
                if scenario == 'revoke': allowed[0] = False
            elif 'if(true&&' not in script:
                if scenario == 'lost_receipt': callback(None)
                else: callback({'status':'SENT_UNVERIFIED','submitted':True,'confirmed':False,
                    'dispatch_nonce':captured['nonce'],'diagnostics':[]})
        def enter(page, target):
            keys.append(True)
            if scenario == 'native_exception': raise RuntimeError('after input queued')
        clock = [0.]
        with patch('ui.reception_auto_reply.build_send_script',side_effect=build), \
                patch('ui.reception_auto_reply.QTimer.singleShot',side_effect=lambda ms,fn:timers.append((ms,fn))), \
                patch('ui.reception_native_input.owned_input_target',return_value=('view','proxy')), \
                patch('ui.reception_native_input.send_owned_enter',side_effect=enter):
            OwnedPageTransport(clock=lambda:clock[0]).send(SimpleNamespace(runJavaScript=run),
                {'platform':'pinduoduo','session_id':'test'},None,{},'reply',results.append,
                authorized=lambda:allowed[0])
            for _ in range(20):
                if not timers: break
                timers.sort(key=lambda t:t[0])
                ms, fn = timers.pop(0)
                if ms >= 5000 or scenario == 'late_commit' or (scenario == 'lost_receipt' and keys):
                    clock[0] = 6
                fn()
                if results:
                    if scenario == 'late_prepare': captured['prepared']()
                    break
        self.assertEqual(len(results),1)
        return results[0],len(keys)

    def test_native_callback_duplicate_cannot_send_twice(self):
        for mode in ('normal','duplicate_prepare'):
            result, keys = self.run_transport(mode)
            self.assertEqual(keys,1)
            self.assertEqual(result['status'],'SENT_UNVERIFIED')

    def test_revoke_or_late_prepare_is_proven_no_native_input(self):
        for mode in ('revoke','late_prepare'):
            result, keys = self.run_transport(mode)
            self.assertEqual(keys,0)
            self.assertTrue(result['verified_not_sent'])

    def test_commit_callback_after_operation_deadline_never_invokes_native_input(self):
        result, keys = self.run_transport('late_commit')
        self.assertEqual(keys, 0)
        self.assertTrue(result['verified_not_sent'])
        self.assertEqual(result['reason'], 'SEND_NATIVE_TIMEOUT')
        self.assertEqual(result['cancel_stage'], 'BEFORE_NATIVE_INPUT')

    def test_exception_or_missing_receipt_after_input_stays_unknown(self):
        for mode in ('native_exception','lost_receipt'):
            result, keys = self.run_transport(mode)
            self.assertEqual(keys,1)
            self.assertEqual(result['status'],'SENT_UNVERIFIED')
            self.assertNotIn('verified_not_sent',result)
