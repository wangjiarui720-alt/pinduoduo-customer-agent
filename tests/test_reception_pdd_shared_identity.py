import importlib.util, os, sys, unittest
from pathlib import Path
from types import MethodType
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
root=Path(__file__).resolve().parents[1];sys.path.insert(0,str(root))
from tests.test_reception_shop_forget_checkpoint import ForgetCheckpointTests
import ui.reception_shop_actions as mod

class SameIdentity(unittest.TestCase):
    def setUp(self):
        self.c=ForgetCheckpointTests('test_confirmed_forget_is_not_repeated_after_later_failure');self.c.setUp()
        self.addCleanup(self.c.doCleanups)
        self.c.action._clear=MethodType(mod.NativeShopActions._clear,self.c.action)
    def bound(self, *, platform='pinduoduo', shop='synthetic-shop', user='synthetic-user', verified=True):
        row=self.c.registry.create(platform,'other')
        if verified:
            self.c.registry.bind_verified_identity(row['session_id'],{'success':True,'platform':platform,'shop_id':shop,'user_id':user})
        return row['session_id']
    def test_verified_same_pdd_without_legacy_is_preserved(self):
        self.bound();self.assertFalse(self.c.action._clear(self.c.sid));self.c.action._forget_login.assert_not_called()
        self.assertEqual(self.c.action._forget_states[self.c.sid],'RETAINED')
    def test_different_shop_or_user_do_not_block_cleanup(self):
        self.bound(shop='other-shop');self.bound(user='other-user');self.assertFalse(self.c.action._clear(self.c.sid))
        self.c.action._forget_login.assert_called_once_with(self.c.ref)
    def test_same_identity_other_platform_not_shared(self):
        self.bound(platform='douyin');self.assertFalse(self.c.action._clear(self.c.sid));self.c.action._forget_login.assert_called_once()
    def test_unverified_row_does_not_claim_same_identity(self):
        self.bound(verified=False);self.assertFalse(self.c.action._clear(self.c.sid));self.c.action._forget_login.assert_called_once()
    def test_existing_legacy_reference_still_protects(self):
        self.c.registry.create('pinduoduo','shared',legacy_account=self.c.ref)
        self.assertFalse(self.c.action._clear(self.c.sid));self.c.action._forget_login.assert_not_called()
    def test_invalid_channel_is_not_treated_as_verified_shared(self):
        self.bound()
        self.c.action._held[self.c.sid]['legacy_account']={**self.c.ref,'channel_name':'other'}
        self.c.action._forget_login.return_value=False
        self.assertFalse(self.c.action._clear(self.c.sid))
        self.c.action._forget_login.assert_called_once()
        self.assertEqual(self.c.action._forget_states[self.c.sid],'UNKNOWN')
    def test_later_new_binding_cannot_trigger_repeated_forget(self):
        self.assertFalse(self.c.action._clear(self.c.sid));self.bound();self.assertTrue(self.c.action._clear(self.c.sid))
        self.c.action._forget_login.assert_called_once()

if __name__=='__main__': unittest.main(verbosity=2)
