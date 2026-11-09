import unittest
from tests import test_pdd_shop_avatar_controller as pdd
from tests import test_douyin_shop_avatar as dy

class InvalidPeriodicLogoTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls): pdd.PddAvatarControllerTests.setUpClass()
 def pdd_fixture(self):
  f=pdd.PddAvatarControllerTests('test_verified_result_only_once'); f.setUp(); self.addCleanup(f.doCleanups); return f
 def dy_fixture(self):
  f=dy.DouyinShopAvatarTests('test_bound_verified_url'); f.setUp(); self.addCleanup(f.doCleanups); return f
 def dy_ready(self,f,url,**fields): f.f.page.reply('READY','DY_AVATAR_OFFICIAL_VERIFIED',logo_url=url,**fields)
 def dy_begin(self,f): f.begin()
 def test_pdd_periodic_invalid_retains_old_and_retry_is_throttled(self):
  f=self.pdd_fixture(); f.begin_read(); f.send_ready(); f.now[0]+=600; f.begin_read(); f.send_ready(logo_url='https://evil.invalid/a')
  self.assertEqual(len(f.received),1); f.now[0]+=599; self.assertFalse(f.controller.probe(f.sid,f.browser)); f.now[0]+=1
  f.begin_read(); f.send_ready(logo_url='https://cdn.pddpic.com/new.png'); self.assertEqual(len(f.received),2)
 def test_pdd_initial_bad_never_enables_refresh(self):
  f=self.pdd_fixture(); f.begin_read(); f.send_ready(logo_url='https://evil.invalid/a'); f.now[0]+=3600
  self.assertFalse(f.controller.probe(f.sid,f.browser)); self.assertEqual(f.received,[])
 def test_pdd_mismatch_stays_rejected_and_new_epoch_can_start(self):
  f=self.pdd_fixture(); f.begin_read(); f.send_ready(); f.now[0]+=600; f.begin_read(); f.send_ready(shop_id='other',logo_url='https://evil.invalid/a'); f.now[0]+=3600
  self.assertFalse(f.controller.probe(f.sid,f.browser)); self.assertEqual(len(f.received),1)
  f.host._identity_epochs[f.sid]+=1; self.assertTrue(f.controller.probe(f.sid,f.browser))
 def test_pdd_protocol_error_does_not_reenable(self):
  for extra in ({'nonce':'wrong'},{'unexpected':'x'}):
   with self.subTest(extra=extra):
    f=self.pdd_fixture(); f.begin_read(); f.send_ready(); f.now[0]+=600; f.begin_read(); f.send_ready(logo_url='https://evil.invalid/a',**extra); f.now[0]+=3600
    self.assertFalse(f.controller.probe(f.sid,f.browser)); self.assertEqual(len(f.received),1)
 def test_pdd_repeated_invalid_never_emits_and_never_runs_early(self):
  f=self.pdd_fixture(); f.begin_read(); f.send_ready()
  for _ in range(3):
   f.now[0]+=600; f.begin_read(); f.send_ready(logo_url='https://cdn.pddpic.com.evil.invalid/a'); self.assertEqual(len(f.received),1)
   f.now[0]+=599; self.assertFalse(f.controller.probe(f.sid,f.browser)); f.now[0]-=599
 def test_douyin_periodic_invalid_retains_old_and_retry_is_throttled(self):
  f=self.dy_fixture(); f.begin(); self.dy_ready(f,'https://img.ecombdimg.com/old.png'); f.f.f.now[0]+=600; f.begin(); self.dy_ready(f,'https://evil.invalid/a')
  self.assertEqual(len(f.results),1); f.f.f.now[0]+=599; self.assertFalse(f.controller.probe(f.f.sid,f.f.browser)); f.f.f.now[0]+=1
  f.begin(); self.dy_ready(f,'https://img.ecombdimg.com/new.png'); self.assertEqual(len(f.results),2)
 def test_douyin_initial_bad_never_enables_refresh(self):
  f=self.dy_fixture(); f.begin(); self.dy_ready(f,'https://evil.invalid/a'); f.f.f.now[0]+=3600
  self.assertFalse(f.controller.probe(f.f.sid,f.f.browser)); self.assertEqual(f.results,[])
 def test_douyin_invalid_envelope_never_reenables(self):
  for extra in ({'nonce':'wrong'},{'unexpected':'x'}):
   with self.subTest(extra=extra):
    f=self.dy_fixture(); f.begin(); self.dy_ready(f,'https://img.ecombdimg.com/old.png'); f.f.f.now[0]+=600; f.begin(); self.dy_ready(f,'https://evil.invalid/a',**extra); f.f.f.now[0]+=3600
    self.assertFalse(f.controller.probe(f.f.sid,f.f.browser)); self.assertEqual(len(f.results),1)
 def test_douyin_rebind_discards_old_response(self):
  f=self.dy_fixture(); f.begin(); self.dy_ready(f,'https://img.ecombdimg.com/old.png'); f.f.f.now[0]+=600; f.begin(); f.f.f.host._identity_epochs[f.f.sid]+=1; self.dy_ready(f,'https://evil.invalid/a')
  self.assertEqual(len(f.results),1); self.assertTrue(f.controller.probe(f.f.sid,f.f.browser))
 def test_douyin_repeated_invalid_never_emits_and_never_runs_early(self):
  f=self.dy_fixture(); f.begin(); self.dy_ready(f,'https://img.ecombdimg.com/old.png')
  for _ in range(3):
   f.f.f.now[0]+=600; f.begin(); self.dy_ready(f,'https://ecombdimg.com.evil.invalid/a'); self.assertEqual(len(f.results),1)
   f.f.f.now[0]+=599; self.assertFalse(f.controller.probe(f.f.sid,f.f.browser)); f.f.f.now[0]-=599
