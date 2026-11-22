import unittest
from types import SimpleNamespace
from unittest.mock import Mock,patch
from tests.test_douyin_avatar_probe_integration import DouyinAvatarIntegrationTests

class ManagerAvatarMismatch(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        DouyinAvatarIntegrationTests.setUpClass();cls.app=DouyinAvatarIntegrationTests.app
    def test_mismatch_clears_credential_before_reentrant_pause(self):
        with patch('core.embedded_sessions._report_shop_binding'):
            f=DouyinAvatarIntegrationTests(methodName='runTest');f.setUp()
            try:
                f.registry.bind_verified_identity(f.sid,{'success':True,'platform':'douyin','shop_id':'old-shop','user_id':'operator-A'})
                f.ui.account_states[f.sid]='verified';f.ui._manager_avatar_cache[f.sid]=('old',object(),object())
                from PyQt6.QtCore import Qt
                checks=[];received=[]
                f.ui.manager_avatar_invalidated.connect(lambda sid:received.append(sid),Qt.ConnectionType.QueuedConnection)
                def pause(*args,**kwargs):
                    # The signal receiver was not synchronously invoked before
                    # fleet.pause. A nested event loop can still clear promptly.
                    before=list(received);f.app.processEvents()
                    checks.append((f.ui.account_states[f.sid],f.sid not in f.ui._manager_avatar_cache,before,list(received)))
                f.ui.fleet=SimpleNamespace(pause=pause,dispose=lambda:True)
                f._identity();self.assertEqual(checks,[('mismatch',True,[],[f.sid])])
            finally:
                f.tearDown()
