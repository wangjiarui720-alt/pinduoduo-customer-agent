import os, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
from PyQt6.QtCore import QPoint, QSize, Qt
from PyQt6.QtGui import QFont, QFontDatabase, QIcon
from PyQt6.QtTest import QSignalSpy, QTest
from PyQt6.QtWidgets import QApplication, QLabel, QListWidget, QListWidgetItem, QPushButton
from ui import native_reception as mod

class SidebarCardLayoutTest(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.app=QApplication.instance() or QApplication([])
  cls.old_font=cls.app.font()
  if Path(r'C:\Windows\Fonts\msyh.ttc').exists():
   # addApplicationFont 是进程级注册：同族字体多出 Qt 内嵌路径条目后，
   # 'Microsoft YaHei UI' 的度量与系统路径相差数像素——不移除会污染
   # 同分片后续布局断言（content_stack 高度恒差 3px）。tearDownClass
   # 必须配对 removeApplicationFont。
   cls._font_id=QFontDatabase.addApplicationFont(r'C:\Windows\Fonts\msyh.ttc');cls.app.setFont(QFont('Microsoft YaHei UI',9))
 @classmethod
 def tearDownClass(cls):
  cls.app.setFont(cls.old_font)
  fid=getattr(cls,'_font_id',-1)
  if fid>=0:QFontDatabase.removeApplicationFont(fid)
 def test_state_clue_layout_and_click(self):
  states=('值班中','只读观察中','自动回复未开','结果待核验','等待平台回执','处理中','重连中','接待受阻','接待已暂停','试运行未启动','状态待核验','实时试运行','试运行准备中','接收待核验','接收状态未知')
  for width in (200,240,280,320):
   for state in states:
    for backlog in (0,2,40,99,100,999999999999):
     with self.subTest(width=width,state=state,backlog=backlog):
      view=QListWidget();view.resize(width,120)
      item=QListWidgetItem();item.setSizeHint(QSize(0,80));view.addItem(item);view.setCurrentItem(item)
      name='测试特别长的店铺名称用于检查状态与按钮不会重叠'
      card=mod._ShopCard(QIcon(),name,True,'客服在线',True,reception_state=state,backlog=backlog,identity_status='账号不匹配',ai_enabled=True)
      view.setItemWidget(item,card);view.show();self.app.processEvents()
      button=card.findChild(QPushButton,'receptionCardState');strategy=card.findChild(QLabel,'receptionCardStrategyState')
      self.assertEqual(button.text(),"自动未开" if state=="自动回复未开" else state)
      self.assertEqual(button.accessibleName(),state)
      self.assertGreaterEqual(button.width(), button.fontMetrics().horizontalAdvance(button.text())+12)
      self.assertEqual(strategy.accessibleName(),'策略待核验');self.assertIn('未读取',strategy.toolTip())
      self.assertEqual(button.toolTip(),f'{state} · 前往店铺管理；不会直接启停接待')
      identity=next(x for x in card.findChildren(mod._ShopElidedLabel) if x.full_text.startswith('账号不匹配'))
      self.assertTrue(identity.text().startswith('账号不匹配'), (identity.text(),identity.width()))
      self.assertIn(name,[x.full_text for x in card.findChildren(mod._ShopElidedLabel)])
      self.assertFalse(card.toggle.isEnabled());self.assertEqual(card.toggle.accessibleName(),'本店自动接待已关闭')
      self.assertTrue(card.toggle.accessibleDescription().startswith(name + '\n'))
      self.assertIn(f'当前接待状态：{state}', card.toggle.accessibleDescription())
      self.assertLessEqual(card.height(),80)
      for child in (button,strategy,identity):
       pos=child.mapTo(card,QPoint());self.assertGreaterEqual(pos.y(),0);self.assertLessEqual(pos.y()+child.height(),80)
       self.assertGreaterEqual(pos.x(),0);self.assertLessEqual(pos.x()+child.width(),card.width())
      if backlog:
       clue=card.findChild(QLabel,'receptionCardScanClues');self.assertIsNotNone(clue);self.assertIn('平台核对',clue.toolTip());self.assertIn(str(backlog),clue.toolTip());self.assertEqual(clue.accessibleName(),f'最近扫描线索 {backlog} 条')
       count_text = str(backlog) if backlog <= 99 else "99+"
       self.assertEqual(clue.full_text, f"线索 {count_text}")
       self.assertIn(clue.text(), (f"线索 {count_text}", f"线索{count_text}"))
       pos=clue.mapTo(card,QPoint());self.assertGreaterEqual(pos.x(),0);self.assertLessEqual(pos.x()+clue.width(),card.width());self.assertLessEqual(pos.y()+clue.height(),80)
      else:self.assertIsNone(card.findChild(QLabel,'receptionCardScanClues'))
      spy=QSignalSpy(card.manage_requested);QTest.mouseClick(button,Qt.MouseButton.LeftButton);self.assertEqual(len(spy),1);self.assertIs(view.currentItem(),item)
      view.close();view.deleteLater();self.app.processEvents()
 def test_fallback_badge_shares_available_space_with_strategy_and_keeps_status_visible(self):
  for width in (200, 240, 320):
   with self.subTest(width=width):
    card=mod._ShopCard(QIcon(), '测试店', True, '客服在线', True,
                       reception_state='等待平台回执', fallback_mode='shop')
    card.resize(width,80);card.show();self.app.processEvents()
    badge=card.findChild(QLabel,'receptionCardFallbackState')
    status=card.findChild(QPushButton,'receptionCardState')
    badge_end=badge.mapTo(card,QPoint()).x()+badge.width()
    status_start=status.mapTo(card,QPoint()).x()
    strategy=card.findChild(QLabel,'receptionCardStrategyState')
    self.assertIn(strategy.text(),('策略待核验','策略'))
    self.assertIn(badge.text(),('店铺专属兜底','本店'))
    self.assertLessEqual(strategy.mapTo(card,QPoint()).x()+strategy.width(),
                         badge.mapTo(card,QPoint()).x())
    self.assertLessEqual(badge_end,status_start)
    self.assertLessEqual(status_start+status.width(),card.width())
    self.assertEqual(badge.accessibleName(),'店铺专属兜底')
    if width==320:
     self.assertEqual(badge.text(),'店铺专属兜底')
    card.close();card.deleteLater();self.app.processEvents()
 def test_global_fallback_badge_describes_the_active_timeout_rules(self):
  card=mod._ShopCard(QIcon(),'测试店',True,'客服在线',True,fallback_mode='global')
  card.resize(200,80);card.show();self.app.processEvents()
  badge=card.findChild(QLabel,'receptionCardFallbackState')
  self.assertIn(badge.text(),('全局兜底','全局'))
  self.assertIn('全局等待时长和固定话术',badge.toolTip())
  self.assertEqual(badge.accessibleDescription(),badge.toolTip())
  card.deleteLater();self.app.processEvents()
 def test_missing_fallback_button_is_visible_and_opens_settings(self):
  card=mod._ShopCard(QIcon(),'测试店',True,'客服在线',True,
                     reception_state='等待平台回执',fallback_mode='missing')
  card.resize(200,80);card.show();self.app.processEvents()
  button=card.findChild(QPushButton,'receptionCardFallbackState')
  state=card.findChild(QPushButton,'receptionCardState')
  self.assertLessEqual(button.mapTo(card,QPoint()).x()+button.width(),
                       state.mapTo(card,QPoint()).x())
  self.assertLessEqual(state.mapTo(card,QPoint()).x()+state.width(),200)
  spy=QSignalSpy(card.global_fallback_requested)
  QTest.mouseClick(button,Qt.MouseButton.LeftButton)
  self.assertEqual(len(spy),1)
  button.setFocus()
  QTest.keyClick(button,Qt.Key.Key_Space)
  self.assertEqual(len(spy),2)
  card.close();card.deleteLater();self.app.processEvents()
 def test_stale_press_scope_rejected(self):
  card=mod._ShopCard(QIcon(),'测试店',True,'客服在线',True,reception_state='自动回复未开',backlog=40)
  card.resize(280,80);card.show();self.app.processEvents()
  scope=[1]; rejected=[]
  card.set_management_scope(lambda:scope[0],lambda old:old==scope[0],lambda:rejected.append(True))
  button=card.findChild(QPushButton,'receptionCardState');spy=QSignalSpy(card.manage_requested)
  QTest.mousePress(button,Qt.MouseButton.LeftButton);scope[0]=2;QTest.mouseRelease(button,Qt.MouseButton.LeftButton)
  self.assertEqual(len(spy),0);self.assertEqual(rejected,[True])
  QTest.mouseClick(button,Qt.MouseButton.LeftButton);self.assertEqual(len(spy),1)
  card.close();card.deleteLater();self.app.processEvents()
 def test_scan_clues_require_a_valid_snapshot(self):
  good={'pending_replies':{'phase':'READY','candidate_count':2,'watchdog':[{},{}]}}
  self.assertEqual(mod._sidebar_scan_clue_count(good),4)
  fake=SimpleNamespace(page_states={'a':('ready','')},browsers={'a':SimpleNamespace(current_route_kind='chat_url')},
                       account_states={'a':'verified'},fleet=None,auto_controller=None,
                       store_runtime=SimpleNamespace(metadata=lambda sid:good))
  session={'session_id':'a','platform':'douyin','identity_verified':True}
  self.assertEqual(mod.NativeReceptionUI._session_flags(fake,session)['backlog'],4)
  for pending in (None, {}, {'phase':'READING','candidate_count':2,'watchdog':[]},
                  {'phase':'READY','candidate_count':True,'watchdog':[]},
                  {'phase':'READY','candidate_count':-1,'watchdog':[]},
                  {'phase':'READY','candidate_count':2,'watchdog':'bad'},
                  {'phase':'READY','candidate_count':2,'watchdog':[None]}):
   with self.subTest(pending=pending):
    self.assertIsNone(mod._sidebar_scan_clue_count({'pending_replies':pending}))
  fake.store_runtime.metadata=lambda sid: {'pending_replies':{'phase':'READY','candidate_count':2,'watchdog':'bad'}}
  self.assertIsNone(mod.NativeReceptionUI._session_flags(fake,session)['backlog'])
  pdd_metadata=Mock(side_effect=AssertionError('sidebar must not poll stateful metadata'))
  fake.fleet=SimpleNamespace(store_metadata=lambda sid:{'enabled':True,'ready':True},
                             pdd=SimpleNamespace(backend_session_binding=lambda sid:None,metadata=pdd_metadata))
  session['platform']='pinduoduo'
  self.assertTrue(mod.NativeReceptionUI._session_flags(fake,session)['verified'])
  self.assertIsNone(mod.NativeReceptionUI._session_flags(fake,session)['backlog'])
  pdd_metadata.assert_not_called()
  for width in (200,240,280):
   card=mod._ShopCard(QIcon(),'测试店',True,'客服在线',False,backlog=None)
   card.resize(width,80);card.show();self.app.processEvents()
   clue=card.findChild(QLabel,'receptionCardScanClues')
   self.assertEqual(clue.accessibleName(),'最近扫描线索待核验')
   self.assertIn('不代表没有待回复',clue.toolTip())
   self.assertIn('选择店铺查看接待状态',clue.toolTip())
   self.assertLessEqual(clue.mapTo(card,QPoint()).x()+clue.width(),card.width())
   card.close();card.deleteLater();self.app.processEvents()
 def test_pinduoduo_pending_hint_points_to_platform(self):
  card = mod._ShopCard(QIcon(), '测试店', True, '客服在线', False,
                       backlog=None, pending_in_platform=True)
  self.addCleanup(card.deleteLater)
  clue = card.findChild(QLabel, 'receptionCardScanClues')
  self.assertEqual(clue.accessibleName(), '待回复请查看拼多多接待页')
  self.assertIn('等待时长', clue.toolTip())
  self.assertIn('未显示待回复数量', clue.toolTip())

if __name__=='__main__':unittest.main(verbosity=1)
