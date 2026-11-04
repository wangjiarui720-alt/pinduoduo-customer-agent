import importlib.util
import os
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from pathlib import Path
import sys
import unittest
from unittest.mock import patch
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from tests import test_reception_store_source as base
from ui import reception_store_source as production
module=production

class StopVerification(unittest.TestCase):
 @classmethod
 def setUpClass(cls): base.OwnedNativeStorePinduoduoSourceTests.setUpClass()
 def setUp(self):
  for name in ('_PROCESS_RECEIVE_UNVERIFIED_SESSIONS','_PROCESS_RECEIVE_UNVERIFIED_SHOPS'):
   p=patch.object(module,name,set());p.start();self.addCleanup(p.stop)
  p=patch.object(base,'OwnedNativeStoreSource',module.OwnedNativeStoreSource);p.start();self.addCleanup(p.stop)
  self.f=base.OwnedNativeStorePinduoduoSourceTests('test_pdd_release_requires_stop_ack_and_never_restarts')
  self.f.setUp();self.addCleanup(self.f.doCleanups);self.addCleanup(self.f.tearDown)
 def start(self):
  f=self.f;f.source.start_preflight();f.source.tick();f.respond('preflight');f.controller._epochs[f.sid]=1
  self.assertTrue(f.source.start(f.sid,f.token));f.respond('start')
 def test_explicit_verified_stop_still_has_no_new_warning(self):
  f=self.f;self.start();self.assertTrue(f.source.stop(f.sid,f.token));f.respond('stop')
  self.assertFalse(f.source.metadata(f.sid).get('receive_result_unverified',False))
  # No warranty of complete page queue or downstream delivery is inferred.
 def test_missing_slot_after_started_run_is_unverified(self):
  f=self.f;self.start();self.assertTrue(f.source.stop(f.sid,f.token))
  f.respond('stop',account_verified=False,source_verified=False,document_matches=False,
    subscription_installed=False,handle_verified=True,unsubscribe_called=False,
    start_acknowledged=False,loaded_id_exclusion_verified=False,loaded_id_count=0,
    registration_cut=None,last_sequence=0,cleanup_reason='not_started')
  self.assertTrue(f.source.metadata(f.sid).get('receive_result_unverified',False))
  self.assertFalse(f.source.start(f.sid,object()))
 def test_individual_identity_or_cleanup_evidence_missing_marks_unverified(self):
  f=self.f;self.start();self.assertTrue(f.source.stop(f.sid,f.token))
  f.respond('stop',account_verified=False)
  self.assertTrue(f.source.metadata(f.sid).get('receive_result_unverified',False))
 def test_no_attempt_preflight_cleanup_is_not_misclassified(self):
  f=self.f;f.source.start_preflight();f.source.tick();f.respond('preflight')
  ctx=f.source._contexts[f.sid];self.assertFalse(ctx.attempted)
  f.source._request(f.sid,ctx,'stop')
  f.respond('stop',account_verified=False,source_verified=False,document_matches=False,
    subscription_installed=False,handle_verified=True,unsubscribe_called=False,
    start_acknowledged=False,loaded_id_exclusion_verified=False,loaded_id_count=0,
    registration_cut=None,last_sequence=0,cleanup_reason='not_started')
  self.assertFalse(f.source.metadata(f.sid).get('receive_result_unverified',False))

def _missing_field_test(field):
 def check(self):
  f=self.f;self.start();self.assertTrue(f.source.stop(f.sid,f.token))
  f.respond('stop',**{field:False})
  self.assertTrue(f.source.metadata(f.sid).get('receive_result_unverified',False),field)
 return check

for _field in ('source_verified','document_matches','subscription_installed','handle_verified','unsubscribe_called'):
 setattr(StopVerification, 'test_missing_'+_field, _missing_field_test(_field))

if __name__=='__main__':
 unittest.main(verbosity=2)
