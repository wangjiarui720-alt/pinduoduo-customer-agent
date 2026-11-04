import importlib.util, os, sys, unittest
from pathlib import Path
from types import SimpleNamespace, MethodType
from unittest.mock import Mock, patch
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests import test_reception_shop_flow as flow
from ui import native_reception as candidate
from ui.reception_fleet import ReceptionFleetCoordinator
from ui.reception_pilot_once import OneShotPilot, PilotLaunchIntent, binding_digest

class TestPause(unittest.TestCase):
 @classmethod
 def setUpClass(cls):flow.NativeShopFlowTests.setUpClass()
 def setUp(self):
  self.f=flow.NativeShopFlowTests('test_delete_selected_shop_goes_to_empty_without_auto_selecting_another_shop');self.f.setUp()
  self.ui=self.f.ui;self.sid=self.ui.create_shop('douyin','synthetic-delete')['session_id']
  self.pdd=SimpleNamespace(backend_session_binding=Mock(return_value=None),metadata=Mock(return_value={}),release_session=Mock(return_value=True),dispose=Mock(return_value=True))
  self.fleet=ReceptionFleetCoordinator(self.ui,pdd_adapter=self.pdd,autostart=False)
  self.ui.fleet=self.fleet
  self.source=SimpleNamespace(release_session=Mock(return_value=False),metadata=Mock(return_value={}))
  self.ui.store_source=self.source
  self.ui._cancel_pilot_once=Mock(wraps=self.ui._cancel_pilot_once)
  self.callbacks=[]
  self.p=patch('ui.reception_shop_actions.QTimer.singleShot',side_effect=lambda delay,cb:self.callbacks.append(cb));self.p.start()
 def tearDown(self):
  self.p.stop();self.ui.fleet=None;self.ui.store_source=None;self.ui._pilot_once=None;self.f.tearDown()
 def fixed(self):
  self.ui.delete_session=MethodType(candidate.NativeReceptionUI.delete_session,self.ui)
 def start_delete(self):
  self.assertEqual(self.ui.delete_session(self.sid)['reason'],'SOURCE_CLEANUP_PENDING')
  self.assertEqual(self.ui._cancel_pilot_once.call_count,2)
  self.assertEqual(len(self.callbacks),1)
 def test_duplicate_does_not_repeat_real_fleet_pause(self):
  self.fixed();self.start_delete();before=self.ui._cancel_pilot_once.call_count
  self.assertEqual(self.ui.delete_session(self.sid)['reason'],'DELETE_IN_PROGRESS')
  self.assertEqual(self.ui._cancel_pilot_once.call_count,before)
  self.assertEqual(self.source.release_session.call_count,1);self.assertEqual(len(self.callbacks),1);self.assertIsNotNone(self.ui.registry.get(self.sid))
 def test_other_shop_newly_staged_one_shot_is_not_cancelled_by_duplicate(self):
  self.fixed();other=self.ui.create_shop('douyin','synthetic-other')['session_id']
  self.ui.registry.bind_verified_identity(other,{'success':True,'platform':'douyin','shop_id':'other-shop','user_id':'other-operator'})
  self.start_delete();record=self.ui.registry.get(other)
  intent=PilotLaunchIntent(record['display_name'],binding_digest(record),frozenset())
  once=OneShotPilot(self.ui,intent,SimpleNamespace(_pilot_only=True),clock=lambda:10)
  once.sid=other;once.state='WAIT_READY';self.ui._pilot_once=once
  self.ui.delete_session(self.sid);self.assertEqual(once.state,'WAIT_READY')
 def test_first_attempt_still_pauses_before_profile_error(self):
  self.fixed()
  with patch.object(self.f.actions.lifecycle,'_profile_path',side_effect=ValueError('synthetic')):
   self.assertEqual(self.ui.delete_session(self.sid)['reason'],'PROFILE_OR_REGISTRY_UNVERIFIED')
  self.assertEqual(self.ui._cancel_pilot_once.call_count,1);self.assertIsNotNone(self.ui.registry.get(self.sid))
 def test_manual_new_attempt_after_prior_token_cleared_still_pauses(self):
  self.fixed();self.start_delete();self.f.actions._delete_tokens.pop(self.sid);self.f.actions._deadlines.pop(self.sid)
  self.ui.delete_session(self.sid)
  self.assertEqual(self.ui._cancel_pilot_once.call_count,3)
  self.assertEqual(self.source.release_session.call_count,2)
 def test_different_shops_each_pause_and_have_independent_token(self):
  self.fixed();other=self.ui.create_shop('douyin','synthetic-other')['session_id'];self.start_delete()
  self.assertEqual(self.ui.delete_session(other)['reason'],'SOURCE_CLEANUP_PENDING')
  self.assertEqual(self.ui._cancel_pilot_once.call_count,4)
  self.assertIn(self.sid,self.f.actions._delete_tokens);self.assertIn(other,self.f.actions._delete_tokens)
  self.assertEqual(len(self.callbacks),2);self.assertEqual(self.source.release_session.call_count,2)

if __name__=='__main__':unittest.main(verbosity=2)
