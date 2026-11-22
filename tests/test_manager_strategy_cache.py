import os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from tests import test_reception_shop_manager as fixture
from ui.reception_shop_manager import ReceptionShopManagerUI

class FakeStore:
 def __init__(self,path,rules): self.path=path;self.rules=rules;self.calls=0;self.fail=False;self.hook=None
 def list_rules(self):
  self.calls+=1
  if self.fail:raise OSError('synthetic-private')
  if self.hook: self.hook()
  return self.rules

class StrategyCacheTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory(prefix='fake-strategies-');self.addCleanup(self.temp.cleanup);self.path=Path(self.temp.name)/'rules.json';self.path.write_text('fake',encoding='utf8');os.utime(self.path,(1000000000,1000000000));self.session={'shop_id':'s1','platform':'douyin','identity_verified':True};self.store=FakeStore(self.path,[{'enabled':True,'shop_id':'s1','platform':'douyin'}]);self.m=SimpleNamespace(native_reception=SimpleNamespace(_strategy_store=self.store),_status_refresh_epoch=1)
 def call(self,session=None): return ReceptionShopManagerUI._strategy_cell_text(self.m,session or self.session)
 def advance(self): os.utime(self.path,(1000000010,1000000010))
 def test_read_failure_does_not_cache_key_and_retry_recovers(self):
  self.assertEqual(self.call(),'已配置候选策略 · 实际命中待核验');self.advance();self.store.fail=True
  self.assertEqual(self.call(),'策略状态暂未核验'); self.assertNotIn('private',self.call())
  self.store.fail=False;self.store.rules=[];self.assertEqual(self.call(),'未设置');self.assertEqual(self.store.calls,4)
 def test_missing_file_requires_successful_store_read(self):
  self.path.unlink();self.store.rules=[];self.assertEqual(self.call(),'未设置');self.assertEqual(self.store.calls,1)
  other=FakeStore(self.path,[]);other.fail=True;self.m.native_reception._strategy_store=other;self.assertEqual(self.call(),'策略状态暂未核验')
 def test_replaced_store_same_file_does_not_reuse_cache(self):
  self.assertEqual(self.call(),'已配置候选策略 · 实际命中待核验');other=FakeStore(self.path,[]);self.m.native_reception._strategy_store=other
  self.assertEqual(self.call(),'未设置');self.assertEqual(other.calls,1)
 def test_reentrant_file_change_or_refresh_does_not_commit(self):
  self.assertEqual(self.call(),'已配置候选策略 · 实际命中待核验');self.advance();self.store.rules=[]
  self.store.hook=lambda: setattr(self.m,'_status_refresh_epoch',2)
  self.assertEqual(self.call(),'策略状态暂未核验');self.store.hook=None
  self.assertEqual(self.call(),'未设置')
  os.utime(self.path,(1000000020,1000000020));self.store.hook=lambda:os.utime(self.path,(1000000030,1000000030))
  self.assertEqual(self.call(),'策略状态暂未核验');self.store.hook=None;self.assertEqual(self.call(),'未设置')
 def test_store_path_changed_during_read_does_not_commit_old_key(self):
  other=self.path.with_name('other.json');other.write_text('fake',encoding='utf8')
  self.store.hook=lambda:setattr(self.store,'path',other)
  self.assertEqual(self.call(),'策略状态暂未核验');self.store.hook=None;self.store.rules=[]
  self.assertEqual(self.call(),'未设置');self.assertEqual(self.store.calls,2)
 def test_matching_scope_and_malformed_rules(self):
  self.store.rules=[{'enabled':True,'shop_id':'other','platform':'douyin'},{'enabled':True,'platform':'pinduoduo'}]
  self.assertEqual(self.call(),'无适用策略 · 按本店配置处理')
  os.utime(self.path,(1000000020,1000000020));self.store.rules=[{'enabled':True,'platform':'douyin'}];self.assertEqual(self.call(),'已配置候选策略 · 实际命中待核验')
  os.utime(self.path,(1000000030,1000000030));self.store.rules=['bad'];self.assertEqual(self.call(),'策略状态暂未核验')

class StrategyUIIntegration(unittest.TestCase):
 @classmethod
 def setUpClass(cls): fixture.ReceptionShopManagerTests.setUpClass();cls.app=fixture.ReceptionShopManagerTests.app
 def setUp(self):self.fx=fixture.ReceptionShopManagerTests('runTest');self.fx.setUp();self.addCleanup(self.fx.tearDown)
 def test_ui_keeps_shop_selection_and_recovers_from_read_failure(self):
  with tempfile.TemporaryDirectory(prefix='fake-strategy-ui-') as d:
   path=Path(d)/'rules';path.write_text('fake',encoding='utf8');os.utime(path,(1000000000,1000000000));store=FakeStore(path,[{'enabled':True,'platform':'all'}]);self.fx.host._strategy_store=store
   self.fx.ui.refresh_sessions();self.fx.choose(self.fx.b['session_id']);row=self.fx.row(self.fx.b['session_id']);self.assertEqual(self.fx.ui.table.item(row,4).text(),'已配置候选策略 · 店铺身份及命中待核验')
   selected=self.fx.ui._selected_sid();before=self.fx.registry.path.read_bytes();os.utime(path,(1000000010,1000000010));store.fail=True;self.fx.ui.refresh_sessions();row=self.fx.row(self.fx.b['session_id']);self.assertEqual(self.fx.ui.table.item(row,4).text(),'策略状态暂未核验');self.assertEqual(self.fx.ui._selected_sid(),selected)
   store.fail=False;store.rules=[];self.fx.ui.refresh_sessions();row=self.fx.row(self.fx.b['session_id']);self.assertEqual(self.fx.ui.table.item(row,4).text(),'未设置');self.assertEqual(self.fx.ui._selected_sid(),selected);self.assertEqual(self.fx.registry.path.read_bytes(),before)
