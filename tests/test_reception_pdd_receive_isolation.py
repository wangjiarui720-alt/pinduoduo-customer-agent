import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import sys
import unittest
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests import test_reception_store_source as base

class Isolation(unittest.TestCase):
 @classmethod
 def setUpClass(cls):base.OwnedNativeStorePinduoduoSourceTests.setUpClass()
 def setUp(self):
  self.f=base.OwnedNativeStorePinduoduoSourceTests('test_pdd_release_requires_stop_ack_and_never_restarts')
  self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
 def warning(self):
  f=self.f;f.source.start_preflight();f.source.tick();f.respond('preflight');f.controller._epochs[f.sid]=1
  self.assertTrue(f.source.start(f.sid,f.token));f.respond('start');f.now+=1;f.source.tick()
  request=f.source._pending[f.sid];self.assertEqual(request.action,'poll');f.now=request.deadline+1;f.source._expire_request(f.sid,request)
 def bind(self,platform,shop,user):
  r=self.f.registry.create(platform,'synthetic')
  self.f.registry.bind_verified_identity(r['session_id'],{'success':True,'platform':platform,'shop_id':shop,'user_id':user})
  return r['session_id']
 def test_pdd_warning_isolated_by_platform_and_exact_shop_identity(self):
  f=self.f;self.warning();pdd_same=self.bind('pinduoduo',f.record['shop_id'],'another-operator')
  pdd_other=self.bind('pinduoduo','other-shop','operator')
  dy_same=self.bind('douyin',f.record['shop_id'],'operator')
  self.assertTrue(f.source._receive_result_unverified(pdd_same))
  self.assertFalse(f.source._receive_result_unverified(pdd_other))
  self.assertFalse(f.source._receive_result_unverified(dy_same))
  f.respond('stop')
 def test_unknown_or_unreadable_binding_fails_closed_when_any_warning_exists(self):
  f=self.f;self.warning();unknown=f.registry.create('pinduoduo','synthetic-unbound')['session_id']
  self.assertTrue(f.source._receive_result_unverified(unknown))
  self.assertTrue(f.source._receive_result_unverified('synthetic-nonexistent'))
  f.respond('stop')
 def test_invalid_batch_does_not_deliver_or_clear_warning(self):
  f=self.f;f.source.start_preflight();f.source.tick();f.respond('preflight');f.controller._epochs[f.sid]=1
  self.assertTrue(f.source.start(f.sid,f.token));f.respond('start');f.now+=1;f.source.tick()
  f.respond('poll',last_sequence=12,events=[f.event_row(sequence=11),{'synthetic':'bad'}])
  self.assertEqual(f.events,[]);self.assertTrue(f.source.metadata(f.sid).get('receive_result_unverified'))
  f.respond('stop');self.assertTrue(f.source.metadata(f.sid).get('receive_result_unverified'))

if __name__=='__main__':unittest.main(verbosity=2)
