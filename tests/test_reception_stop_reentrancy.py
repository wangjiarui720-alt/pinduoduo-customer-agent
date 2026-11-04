"""Reentrant Qt stop subscribers must see an already reserved cleanup request."""
import unittest

from tests import test_reception_store_cdp_source as base
from tests import test_reception_store_dual_source as dual


class StopReentrancyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        base.StoreCdpSourceTests.setUpClass()

    def fixture(self, use_dual=False):
        if use_dual:
            helper=dual.StoreDualSourceTests()
            helper.setUp()
            self.addCleanup(helper.doCleanups)
            f=helper.f
        else:
            f=base.StoreCdpSourceTests()
            f.setUp()
            self.addCleanup(f.tearDown)
        f.start()
        return f

    def check_reentry(self, use_dual=False):
        f=self.fixture(use_dual)
        observed=[]
        def stopped(sid,token,phase):
            if phase!='STOPPED': return
            ctx=f.source._contexts[sid]
            observed.append((ctx.stopping,ctx.request_action,ctx.request is not None))
            # Bounded repro: old code recursively emits STOPPED before it arms cleanup.
            if len(observed)<3: f.source.stop(sid,token)
        f.source.status.connect(stopped)
        f.source.stop(f.sid,f.token)
        self.assertEqual(observed,[(True,'stop',True)])
        self.assertEqual(sum(call[0]=='stop' for call in f.page.calls),1)
        f.respond('stop')
        self.assertIsNone(f.source._contexts[f.sid].run)
        self.assertFalse(f.source._contexts[f.sid].stopping)

    def test_original_cdp_stop_subscriber_cannot_reenter_unreserved_cleanup(self):
        self.check_reentry()

    def test_production_dual_source_stop_subscriber_cannot_reenter_unreserved_cleanup(self):
        self.check_reentry(True)

    def test_repeated_stop_does_not_replace_pending_cleanup_callback(self):
        f=self.fixture()
        f.source.stop(f.sid,f.token)
        ctx=f.source._contexts[f.sid];pending=ctx.request
        f.source.stop(f.sid,f.token)
        self.assertIs(ctx.request,pending)
        self.assertEqual(sum(call[0]=='stop' for call in f.page.calls),1)
        f.respond('stop')
        self.assertIsNone(ctx.run)

    def test_synchronous_cleanup_ack_is_not_overwritten_by_stopping_state(self):
        f=self.fixture()
        original=f.page.runJavaScript
        def synchronous(code,callback):
            original(code,callback)
            if f.page.calls[-1][0]=='stop': f.respond('stop')
        f.page.runJavaScript=synchronous
        f.source.stop(f.sid,f.token)
        self.assertIsNone(f.source._contexts[f.sid].run)
        self.assertEqual(f.source.metadata(f.sid)['phase'],'STOPPED')
        self.assertEqual(sum(s[2]=='STOPPED' for s in f.statuses),1)


if __name__=='__main__':
    unittest.main()
