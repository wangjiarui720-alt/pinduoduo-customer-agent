import os, tempfile, unittest
from pathlib import Path
from types import SimpleNamespace
from core.reception_reply_strategies import ReceptionReplyStrategyResolver, validate_rule
from ui.reception_shop_manager import ReceptionShopManagerUI

class FakeStore:
 def __init__(self,path,rules):self.path=path;self.rules=rules
 def list_rules(self):return self.rules

class StrategyScopeDisplayTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  self.path=Path(self.temp.name)/'rules.json';self.path.write_text('fake',encoding='utf8')
  self.host=SimpleNamespace(_strategy_store=None);self.ui=SimpleNamespace(native_reception=self.host,_status_refresh_epoch=1)
  self.session={'platform':'douyin','shop_id':'s1','identity_verified':True}
 def rule(self,**kw):
  item={'name':'synthetic rule','reply':'synthetic response','keywords':['尺码'],'enabled':True,'platform':'douyin','shop_id':'s1'};item.update(kw);return validate_rule(item)
 def call(self,rules,session=None):
  self.host._strategy_store=FakeStore(self.path,rules)
  return ReceptionShopManagerUI._strategy_cell_text(self.ui,session or self.session)
 def test_cross_platform_same_shop_id_is_not_a_candidate(self):
  rule=self.rule(platform='pinduoduo'); text=self.call([rule]);self.assertEqual(text,'无适用策略 · 按本店配置处理')
  snapshot=SimpleNamespace(identity_verified=True,platform='douyin',shop_id='s1',source_text='尺码',history=[],goods_id='')
  self.assertIsNone(ReceptionReplyStrategyResolver(self.host._strategy_store).resolve(SimpleNamespace(snapshot=snapshot)))
 def test_scope_never_claims_keyword_match_or_send(self):
  for rule in (self.rule(direct_reply=True),self.rule(direct_reply=False),self.rule(handoff=True)):
   text=self.call([rule]);self.assertEqual(text,'已配置候选策略 · 实际命中待核验')
   self.assertNotIn('自动回复',text)
   snapshot=SimpleNamespace(identity_verified=True,platform='douyin',shop_id='s1',source_text='不相关的问题',history=[],goods_id='')
   self.assertIsNone(ReceptionReplyStrategyResolver(self.host._strategy_store).resolve(SimpleNamespace(snapshot=snapshot)))
 def test_disabled_and_other_shop_are_not_candidates(self):
  self.assertEqual(self.call([self.rule(enabled=False)]),'无适用策略 · 按本店配置处理')
  self.assertEqual(self.call([self.rule(shop_id='other')]),'无适用策略 · 按本店配置处理')
 def test_unverified_identity_and_global_rule_do_not_claim_match(self):
  u={'platform':'douyin','shop_id':'s1','identity_verified':False}
  self.assertEqual(self.call([self.rule()],u),'店铺身份待核验 · 策略范围未确认')
  self.assertEqual(self.call([self.rule(platform='all',shop_id='')],u),'已配置候选策略 · 店铺身份及命中待核验')
  self.assertEqual(self.call([self.rule()],{'platform':'douyin','shop_id':'','identity_verified':True}),'店铺身份待核验 · 策略范围未确认')
  self.assertEqual(self.call([self.rule()],{'platform':'other','shop_id':'s1','identity_verified':True}),'店铺平台待核验 · 策略范围未确认')
 def test_invalid_rule_scope_is_unknown(self):
  self.assertEqual(self.call([{'enabled':True,'platform':'all','shop_id':'s1'}]),'策略状态暂未核验')
  self.assertEqual(self.call([{'enabled':True,'platform':'unknown','shop_id':''}]),'策略状态暂未核验')



class StrategyStatusUiTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  from tests import test_reception_shop_manager as fixture
  fixture.ReceptionShopManagerTests.setUpClass();cls.app=fixture.ReceptionShopManagerTests.app
  from PyQt6.QtGui import QFont,QFontDatabase
  font=Path('C:/Windows/Fonts/msyh.ttc')
  if font.is_file():
   font_id = QFontDatabase.addApplicationFont(str(font))
   if font_id >= 0:
    cls.addClassCleanup(QFontDatabase.removeApplicationFont, font_id)
    cls.addClassCleanup(cls.app.setFont, cls.app.font())
    cls.app.setFont(QFont('Microsoft YaHei UI', 10))
 def setUp(self):
  from tests import test_reception_shop_manager as fixture
  self.fx=fixture.ReceptionShopManagerTests('runTest');self.fx.setUp();self.addCleanup(self.fx.tearDown)
  self.ui=self.fx.ui; self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
  path=Path(self.temp.name)/'rules';path.write_text('fake',encoding='utf8')
  self.store=FakeStore(path,[validate_rule({'name':'synthetic','reply':'synthetic','keywords':['咨询'],'enabled':True,'platform':'all','shop_id':''})])
  self.fx.host._strategy_store=self.store;self.ui.resize(1400,700);self.ui.show();self.app.processEvents();self.ui.refresh_sessions();self.app.processEvents()
 def test_wide_visible_and_compact_tooltip_keep_scope_and_action(self):
  from PyQt6.QtCore import QPoint
  from PyQt6.QtWidgets import QPushButton
  from unittest.mock import Mock
  fx=self.fx; ui=self.ui; sid=fx.b['session_id'];fx.host.tool_requested=Mock()
  old_active=fx.host.current_session_id; before=fx.registry.path.read_bytes()
  for width in (1400,850,480,300,1400):
   ui.resize(width,700);self.app.processEvents();row=fx.row(sid)
   full=ui.table.item(row,4).text();self.assertEqual(full,'已配置候选策略 · 店铺身份及命中待核验')
   if width>=850:
    box=ui.table.cellWidget(row,4); button=box.findChild(QPushButton)
    ui.table.scrollToItem(ui.table.item(row,4)); self.app.processEvents()
    self.assertTrue(button.isVisible(),width);self.assertEqual(button.text(),'查看策略\n身份/命中待核验')
    self.assertTrue(box.rect().contains(button.rect().translated(button.mapTo(box,QPoint()))),(width,box.size(),button.size()))
    for line in button.text().splitlines(): self.assertLessEqual(button.fontMetrics().horizontalAdvance(line)+8,button.width(),(width,line,button.width()))
    from ui.reception_shop_manager import _compact_strategy_status
    samples=('已配置候选策略 · 实际命中待核验','已配置候选策略 · 店铺身份及命中待核验','店铺身份待核验 · 策略范围未确认','店铺平台待核验 · 策略范围未确认','无适用策略 · 按本店配置处理','未设置','策略状态暂未核验','未知')
    for value in samples: self.assertLessEqual(button.fontMetrics().horizontalAdvance(_compact_strategy_status(value))+8,button.width(),(width,value))
   else:
    box=ui.table.cellWidget(row,1);button=box.findChild(QPushButton,'compact-shop-strategy')
    ui.table.scrollToItem(ui.table.item(row,1));self.app.processEvents()
    self.assertTrue(button.isVisible(),width)
   self.assertIn(full,button.accessibleName());self.assertIn(full,button.toolTip())
   self.assertEqual(fx.host.current_session_id,old_active);self.assertEqual(fx.registry.path.read_bytes(),before)
  button.click();self.app.processEvents()
  self.assertEqual(fx.host.strategy_session_id,sid);fx.host.tool_requested.emit.assert_called_with('shop_strategy')
  self.assertEqual(fx.host.current_session_id,old_active);self.assertEqual(fx.registry.path.read_bytes(),before)
 def test_read_failure_visible_and_recovers(self):
  from PyQt6.QtWidgets import QPushButton
  fx=self.fx;ui=self.ui; sid=fx.b['session_id'];row=fx.row(sid)
  self.assertIn('身份/命中待核验',ui.table.cellWidget(row,4).findChild(QPushButton).text())
  os.utime(self.store.path,(1000000010,1000000010))
  def fail():raise OSError('synthetic-secret')
  self.store.list_rules=fail;ui.refresh_sessions();self.app.processEvents();row=fx.row(sid)
  btn=ui.table.cellWidget(row,4).findChild(QPushButton)
  self.assertEqual(btn.text(),'查看策略\n策略状态待核验');self.assertNotIn('synthetic-secret',btn.toolTip())
  self.store.list_rules=lambda: [];ui.refresh_sessions();self.app.processEvents();row=fx.row(sid)
  btn=ui.table.cellWidget(row,4).findChild(QPushButton);self.assertEqual(btn.text(),'查看策略\n未设置')

if __name__=='__main__':unittest.main()
