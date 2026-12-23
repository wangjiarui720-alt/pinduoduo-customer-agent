"""Responsive settings pages with temporary config and inert services."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = "import asyncio, copy, importlib.util, json, os, pathlib, platform, socket, sqlite3, subprocess, sys, tempfile, threading, types, unittest\nfrom unittest.mock import patch\nROOT=pathlib.Path(os.environ.get('CODEX_PROJECT_ROOT', r'F:\\文档\\ChatGPT\\多多智能客服\\pinduoduo-customer-agent'))\nCANDIDATE=pathlib.Path(os.environ.get('CODEX_SETTINGS_CANDIDATE', r'C:\\Users\\Administrator\\AppData\\Local\\Temp\\codex-settings-review-candidate.py'))\ntmp=tempfile.TemporaryDirectory(prefix='codex-settings-independent-')\nos.environ['QT_QPA_PLATFORM']='offscreen'\nfor name in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):os.environ[name]=tmp.name\nplatform.release=lambda:'10'\ndef block(*a,**k):raise AssertionError('network/database/process blocked by test')\nsocket.socket.connect=block;socket.socket.connect_ex=block;socket.create_connection=block;socket.getaddrinfo=block;sqlite3.connect=block\nsubprocess.Popen=block\nfrom PyQt6.QtWidgets import QApplication,QWidget\nfrom PyQt6.QtGui import QFont\nfrom PyQt6.QtCore import QCoreApplication,QEvent,QPoint,QSettings\nQSettings.setDefaultFormat(QSettings.Format.IniFormat)\nQSettings.setPath(QSettings.Format.IniFormat,QSettings.Scope.UserScope,tmp.name)\nQSettings.setPath(QSettings.Format.IniFormat,QSettings.Scope.SystemScope,tmp.name)\nfrom PyQt6.QtNetwork import QNetworkAccessManager\nQNetworkAccessManager.get=block;QNetworkAccessManager.post=block;QNetworkAccessManager.put=block;QNetworkAccessManager.deleteResource=block;QNetworkAccessManager.head=block;QNetworkAccessManager.sendCustomRequest=block\napp=QApplication.instance() or QApplication([])\nsys.path.insert(0,str(ROOT))\ndark=types.ModuleType('darkdetect');dark.theme=lambda:'Light';sys.modules['darkdetect']=dark\ncore=types.ModuleType('core');core.__path__=[str(ROOT/'core')];sys.modules['core']=core\nquota=types.ModuleType('core.quota_client');quota.quota_client=lambda:None;sys.modules['core.quota_client']=quota\nutils=types.ModuleType('utils');utils.__path__=[];sys.modules['utils']=utils\nlogmod=types.ModuleType('utils.logger_loguru');logmod.get_logger=lambda *_:types.SimpleNamespace(info=lambda *a:None,error=lambda *a:None);sys.modules['utils.logger_loguru']=logmod\nruntime=types.ModuleType('utils.runtime_path');runtime.get_resource_path=lambda *a:pathlib.Path(tmp.name).joinpath(*a);sys.modules['utils.runtime_path']=runtime\ncfg=types.ModuleType('config');cfg.config_base={};sys.modules['config']=cfg\nclass FakeConfig:\n def __init__(self,data):\n  self._lock=threading.RLock();self.data=copy.deepcopy(data);self.saved=None;self.fail_get=None;self.fail_save=False\n  self.config_path=pathlib.Path(tmp.name)/('fake-config-'+str(id(self))+'.json');self.sync()\n @property\n def _config(self):return self.data\n def sync(self):self.config_path.write_text(json.dumps(self.data,ensure_ascii=False),encoding='utf8')\n def get(self,key,default=None):\n  if key==self.fail_get:raise IOError('fake read failure')\n  val=self.data\n  for part in key.split('.'):\n   if not isinstance(val,dict) or part not in val:return default\n   val=val[part]\n  return val\n def update(self,data,save=False):\n  if self.fail_save:raise IOError('fake write failure')\n  def merge(old,new):\n   result=old.copy()\n   for k,v in new.items():result[k]=merge(result[k],v) if k in result and isinstance(result[k],dict) and isinstance(v,dict) else v\n   return result\n  self.saved=merge(self.data,data)\n  self.data=copy.deepcopy(self.saved);self.sync()\n  return self.saved\ncfg.config=FakeConfig({})\nconfig_raw=(ROOT/'config.py').read_text(encoding='utf8').partition('\\nconfig = Config()\\n')[0]\nconfig_ns={'__name__':'fake_config_class_only'};exec(compile(config_raw,'fake_config.py','exec'),config_ns)\ncfg.ConfigModel=config_ns['ConfigModel']\nimport ui.onedesk_settings_cards as cards\nassert pathlib.Path(cards.__file__).resolve()==(ROOT/'ui'/'onedesk_settings_cards.py').resolve(),cards.__file__\ncards._fleet_store_states=lambda:[{'alias':'示例很长很长的店铺名称模拟多账号识别'},{'alias':'示例很长很长的店铺名称模拟多账号识别'},{'alias':'复杂店铺👩\u200d👩\u200d👧\u200d👦名字e\\u0301和👩\\u200d💻组合字符测试'}]\nfrom PyQt6.QtCore import pyqtSignal\nclass QuotaPurchaseFixture(QWidget):\n contact_requested=pyqtSignal()\nclass OrdersFixture(QWidget):\n pay_requested=pyqtSignal(str)\ncards.QuotaPurchaseCard=QuotaPurchaseFixture\ncards.MyOrdersCard=OrdersFixture\nmem=types.ModuleType('ui.membership_panel');mem.MembershipAccountCard=QWidget;sys.modules['ui.membership_panel']=mem\nprofile=types.ModuleType('ui.setting_profile_cards');profile.PasswordChangeCard=QWidget;profile.UserProfileCard=QWidget;sys.modules['ui.setting_profile_cards']=profile\ns=importlib.util.spec_from_file_location('setting_under_test',CANDIDATE);u=importlib.util.module_from_spec(s);s.loader.exec_module(u)\nassert pathlib.Path(u.__file__).resolve()==(ROOT/'ui'/'setting_ui.py').resolve(),u.__file__\nu.ScenePromptConfigCard.loadPrompts=lambda self:None\nu.ScenePromptConfigCard.validatePrompts=lambda self:True\nu.ScenePromptConfigCard.savePrompts=lambda self:None\nu.InfoBar.success=lambda **k:None\nu.QMessageBox.warning=lambda *a,**k:None;u.QMessageBox.critical=lambda *a,**k:None\nBASE={'llm':{'api_key':'fake','model_name':'fake'},'shipping_policy':{'origin':'fake','dispatch_hours':48,'presale_rule':'fake','carrier':'fake'},\n'cross_shop_notice':{'mode':'realtime'},'auto_reply_marker':{'enabled':True,'text':'AI'},'reply_time':{'normal':1,'first':1},'human_coop':{'enabled':False,'wait':66},'keyword_handoff':{'keywords':['alpha','beta']},'handoff_notify':{'voice_enabled':True,'order_note_enabled':True},'global_fallback':{'enabled':True,'start':'01:00:00','end':'22:00:00','delay':60,'ai_fallback':False,'content':'FAKE'}}\nKEYS=('cross_shop_notice','auto_reply_marker','reply_time','human_coop','keyword_handoff','handoff_notify','global_fallback')\n\nfrom PyQt6.QtGui import QFontDatabase\nfrom PyQt6.QtWidgets import QLabel,QVBoxLayout,QPushButton\nfrom ui.theme import apply_theme\nfont_id=QFontDatabase.addApplicationFont('C:/Windows/Fonts/msyh.ttc')\nif font_id >= 0: app.setFont(QFont('Microsoft YaHei UI',10))\nBASE['keyword_handoff']={'keywords':['人工','转人工','客服','投诉','差评','举报','平台介入']}\nBASE['business_hours']={'start':'09:00','enforce':True}\nBASE['prompt']={'instructions':['假数据：请以实际商品信息为准']}\nBASE['shipping_policy']={'origin':'示例地','dispatch_hours':48,'presale_rule':'示例规则','carrier':'示例快递'}\nu.config=FakeConfig(BASE)\nshell=QWidget();shell.setObjectName('fakeShell');apply_theme(shell);shell.setAttribute(u.Qt.WidgetAttribute.WA_StyledBackground,True);shell.setStyleSheet(shell.styleSheet()+'\\nQWidget#fakeShell { background: #F3F7FC; }');shell_layout=QVBoxLayout(shell);shell_layout.setContentsMargins(0,0,0,0)\nui=u.SettingUI(shell);shell_layout.addWidget(ui);shell.resize(int(os.environ['PREVIEW_W']),int(os.environ['PREVIEW_H']));ui.cache_manage_card._dir_value.setText('C:/示例/运行数据');shell.show();app.processEvents()\nassert ui._settings_load_ok\ndef settle():\n for _ in range(5):app.processEvents()\ndef capture(page,where,filename):\n ui.show_settings_section(page);settle();scroll=ui._settings_scroll\n if where=='keyword':scroll.ensureWidgetVisible(ui.keyword_handoff_card,0,0)\n elif where=='hours':scroll.ensureWidgetVisible(ui.business_hours_card,0,0)\n else:scroll.verticalScrollBar().setValue(0)\n settle();assert shell.grab().save(str(ROOT/filename))\n vp=scroll.viewport();k=ui.keyword_handoff_card; bh=ui.business_hours_card\n print(filename,'scroll',scroll.horizontalScrollBar().maximum(),scroll.verticalScrollBar().value(),'size',ui.width(),ui.height(),'footer',ui.save_btn.isVisible(),flush=True)\n if where=='top':\n  rc=ui.reply_time_card; a=rc.normal_edit; b=rc.first_edit; ap=a.mapTo(rc,QPoint(0,0)); bp=b.mapTo(rc,QPoint(0,0))\n  print('reply_fields','normal',ap.x(),ap.y(),a.width(),a.height(),'first',bp.x(),bp.y(),b.width(),b.height(),'same_line',ap.y()==bp.y(),'not_overlapping',ap.x()+a.width()<=bp.x(),flush=True)\n  mc=ui.auto_reply_mark_card; controls=(mc.enable_switch,mc.marker_edit,mc.save_btn); positions=[c.mapTo(mc,QPoint(0,0)) for c in controls]\n  assert mc.enable_switch.isChecked() and mc.marker_edit.text()=='AI'\n  assert mc.enable_switch.label.text()=='' and not mc.enable_switch.label.isVisible()\n  assert all(p.x()>=0 and p.x()+c.width()<=mc.width() for c,p in zip(controls,positions))\n  for index in (0,1):\n   if positions[index].y()==positions[index+1].y():\n    assert positions[index].x()+controls[index].width()<=positions[index+1].x()\n   else:\n    assert positions[index].y()<positions[index+1].y()\n  print('marker_card',mc.width(),mc.height(),'positions',[(p.x(),p.y(),c.width(),c.height()) for c,p in zip(controls,positions)],'switch_checked',mc.enable_switch.isChecked(),'english_label_hidden',not mc.enable_switch.label.isVisible(),flush=True)\n  print('content_sizes','viewport',scroll.viewport().width(),'container',scroll.widget().width(),'min_hint',scroll.widget().minimumSizeHint().width(),'layout_min',scroll.widget().layout().minimumSize().width(),flush=True)\n  for card in ui._section_pages[4][3]:\n   print('card_min',type(card).__name__,card.minimumWidth(),card.minimumSizeHint().width(),card.sizeHint().width(),flush=True)\n   for child in card.findChildren(QWidget):\n    if child.parentWidget() is card and child.minimumSizeHint().width()>=75:\n     print('direct_child',type(child).__name__,child.minimumSizeHint().width(),child.sizeHint().width(),getattr(child,'wordWrap',lambda:None)(),flush=True)\n   if type(card).__name__=='HandoffNotifyCard':\n    ly=card.layout()\n    for i in range(ly.count()):\n     item=ly.itemAt(i); sub=item.layout(); widget=item.widget()\n     print('handoff_item',i,'layout' if sub else type(widget).__name__ if widget else 'other','min',item.minimumSize().width(),flush=True)\n     if sub:\n      for j in range(sub.count()):\n       it=sub.itemAt(j);w=it.widget();print('handoff_sub',j,type(w).__name__ if w else 'spacer','min',it.minimumSize().width(),'hint',it.sizeHint().width(),flush=True)\n if where=='keyword':\n  chips=[k._keywords_box.itemAt(i).widget() for i in range(len(k._keywords))]\n  rect=k._keywords_box.geometry(); rm=chips[0].findChild(QPushButton); print('keyword',len(chips),'flow',rect.width(),rect.height(),'inside',all(c.geometry().left()>=rect.left() and c.geometry().right()<=rect.right() for c in chips),'input_reachable',vp.rect().contains(k.add_edit.mapTo(vp,k.add_edit.rect().center())),'delete',repr(rm.text()),'size',rm.width(),rm.height(),'hint',rm.sizeHint().width(),rm.sizeHint().height(),'font_px',rm.font().pixelSize(),flush=True)\n if where=='hours':\n  print('hours status',bh.saved_status_note.text(),'choice',bh.adopt_missing_times.isVisible(),'note_h',bh.saved_status_note.height(),'note_hfw',bh.saved_status_note.heightForWidth(bh.saved_status_note.width()),flush=True)\n\nfrom PyQt6.QtCore import Qt,QTime\nfrom PyQt6.QtWidgets import QLabel,QAbstractButton,QLineEdit\nfrom PyQt6.QtTest import QTest\nerrors=[]\nfor section in (1,3):\n ui.show_settings_section(section);settle();shell.resize(300,700);settle()\n area=ui._settings_scroll;area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff);settle()\n print('SECTION',section,'shell',shell.width(),'viewport',area.viewport().width(),'content',area.widget().width(),'max',area.horizontalScrollBar().maximum(),flush=True)\n if shell.width()!=300 or area.horizontalScrollBar().maximum()!=0:errors.append(('horizontal',section,shell.width(),area.horizontalScrollBar().maximum()))\n for card in ui._section_pages[section][3]:\n  area.ensureWidgetVisible(card,0,0);settle()\n  for child in card.findChildren(QWidget):\n   if not child.isVisible() or not isinstance(child,(QLabel,QLineEdit,QAbstractButton)):continue\n   xy=child.mapTo(area.viewport(),QPoint(0,0))\n   if xy.x() < -1 or xy.x()+child.width()>area.viewport().width()+1:errors.append(('clip',section,type(card).__name__,type(child).__name__,xy.x(),child.width(),area.viewport().width()))\n   if isinstance(child,QLabel) and child.wordWrap() and child.heightForWidth(child.width())>child.height()+1:errors.append(('wrap',type(card).__name__,child.text()))\n print('SECTION_ERRORS',section,errors,flush=True)\n# Preserve the full fake shop identity across responsive text wrapping.\ncheck=ui.cache_manage_card._store_checks['示例很长很长的店铺名称模拟多账号识别']\nassert check.accessibleName()=='示例很长很长的店铺名称模拟多账号识别'\nassert check.toolTip()==check.accessibleName();check.click();assert check.isChecked()\nfrom PyQt6.QtCore import QTextBoundaryFinder\nrows=[ui.cache_manage_card._store_box.itemAt(i).widget() for i in range(ui.cache_manage_card._store_box.count())]\nassert len(rows)==3 and rows[0] is not rows[1]\nrows[0].setChecked(True);rows[1].setChecked(False);rows[2].setChecked(True)\nrows[1].setFocus(Qt.FocusReason.TabFocusReason);settle();assert rows[1].hasFocus()\nfor width in (300,900,300):\n shell.resize(width,700);settle();assert rows[1].hasFocus()\n assert [w.isChecked() for w in rows]==[True,False,True]\n for w in rows:\n  name=w.property('fullStoreName');text=w.text()\n  assert w.toolTip()==name and w.accessibleName()==name\n  assert text.replace('\\n','')==name\n  finder=QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme,name)\n  valid=set()\n  while (pos:=finder.toNextBoundary())>=0:valid.add(pos)\n  offset=0\n  for line in text.split('\\n')[:-1]:\n   offset+=len(line.encode('utf-16-le'))//2\n   assert offset in valid,(name,text,offset,valid)\n# A font change can occur without a resize; rewrap every affected row\n# against the same available width and retain focus and selection.\nfont_before=rows[1].font();larger=QFont(font_before);larger.setPointSize(22)\nold_card_width=ui.cache_manage_card.width();rows[1].setFont(larger);settle()\nassert ui.cache_manage_card.width()==old_card_width\nassert rows[1].hasFocus() and [w.isChecked() for w in rows]==[True,False,True]\nlimit=max(80,ui.cache_manage_card.width()-72)\nfor line in rows[1].text().split('\\n'):\n assert rows[1].fontMetrics().horizontalAdvance(line)<=limit,(line,limit)\nassert rows[1].text().replace('\\n','')==rows[1].accessibleName()\nrows[1].setFont(font_before);settle();assert rows[1].hasFocus()\nprint('DUPLICATE_GRAPHEME_FOCUS_PASS',flush=True)\nprint('FONT_CHANGE_REWRAP_PASS',flush=True)\nb=ui.business_hours_card;ui.show_settings_section(3);settle()\nassert b.adopt_missing_times.isVisible() and b.adopt_missing_times.isEnabled()\nassert '不限制自动回复' in b.saved_status_note.text()\npre_status=b.saved_status_note.text();before=u.config.config_path.read_bytes()\nb.start_time_picker.setTime(QTime(9,30));b.end_time_picker.setTime(QTime(20,15))\nb.adopt_missing_times.setChecked(True);assert u.config.config_path.read_bytes()==before\nfocus=b.adopt_missing_times;area.ensureWidgetVisible(focus,0,0);settle();focus.setFocus(Qt.FocusReason.TabFocusReason);settle();assert focus.hasFocus()\nfor width in (300,900,300,900,300):\n shell.resize(width,700);settle()\n assert focus.hasFocus() and focus.isChecked(),(width,focus.hasFocus())\n assert b.start_time_picker.getTime().toString('HH:mm')=='09:30'\n assert b.end_time_picker.getTime().toString('HH:mm')=='20:15'\n assert b.saved_status_note.text()==pre_status\nprint('ADOPTION_STAGED_AND_RESIZE_PASS',flush=True)\nui.onSaveConfig();settle()\nprint('SAVED',u.config.data.get('business_hours'),b.saved_status_note.text(),flush=True)\nassert u.config.data['business_hours']=={'start':'09:30','end':'20:15','enforce':True}\nassert b.adopt_missing_times.isHidden() and not b.adopt_missing_times.isChecked()\nassert not b.saved_status_note.isVisible() or '不限制自动回复' not in b.saved_status_note.text()\nprint('ADOPTION_COMMIT_PASS',flush=True)\nif errors:raise AssertionError(errors)\nshell.close();shell.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()\n"

_CACHE_FIXTURE = r"""
from unittest.mock import Mock
assert check.toolTip() == check.accessibleName()
check.click()
assert not check.isEnabled() and not check.isChecked()
card = ui.cache_manage_card
names = [card._store_box.itemAt(i).widget().accessibleName()
         for i in range(card._store_box.count())]
targets = [dict(id=index, binding='fixture', name=name, platform='抖音',
                status='可清理', enabled=True, usage_bytes=0, storage_bytes=0,
                usage_pending=False, usage_unavailable=False, storage_unavailable=False)
           for index, name in enumerate(names)]
maintenance = Mock()
maintenance.targets.return_value = targets
maintenance.database_usage.return_value = (0, False)
card.bind_maintenance(maintenance)
card.refresh()
settle()
"""

_SHIPPING_LAYOUT = r"""
shipping = ui.shipping_policy_card
saved_shipping = shipping.saved_status.text()
shipping.set_save_feedback('已保存发货规则。')
shipping.presale_rule_edit.setText('按商品页标注的预售时间发货')
assert shipping.save_feedback.isHidden() and shipping.saved_status.text() == saved_shipping
hours = ui.business_hours_card
saved_hours = hours.saved_summary.text()
hours.set_save_feedback('开始时间和结束时间不能相同。')
hours.start_time_picker.timeChanged.emit(hours.start_time_picker.time)
assert hours.save_feedback.isHidden() and hours.saved_summary.text() == saved_hours
shipping.presale_rule_edit.setFocus()
for width in (300, 900, 300):
 shell.resize(width, 700)
 settle()
 field = shipping.presale_rule_edit
 assert field.hasFocus()
 assert field.text() == '按商品页标注的预售时间发货'
 assert field.width() >= 130, (width, field.width())
 assert ui._page_scrolls[3].horizontalScrollBar().maximum() == 0
assert ui.open_settings_section('通用设置') is True
page = ui._settings_stack.currentIndex()
assert ui.open_settings_section('已移除的设置分区') is False
assert ui._settings_stack.currentIndex() == page
assert shipping.presale_rule_edit.text() == '按商品页标注的预售时间发货'
diagnostics = ui.network_diagnostics_card
diagnostics.shop_attention_button.hide()
ui.show_reception_diagnostics()
settle()
assert ui._settings_stack.currentIndex() == ui._section_index('网络诊断')
assert diagnostics.reception_status_button.hasFocus()
print('SHIPPING_FIELDS_READABLE', flush=True)
"""


class SettingsGeneralNarrowIsolated(unittest.TestCase):
    def test_sections_and_business_adoption_at_supported_scales(self):
        repo = Path(__file__).resolve().parents[1]
        for scale in ('1', '1.5'):
            with self.subTest(scale=scale), tempfile.TemporaryDirectory(prefix='general-settings-') as folder:
                root = Path(folder)
                (root / 'ui').mkdir(); (root / 'core').mkdir()
                (root / 'ui' / '__init__.py').write_text('', encoding='utf8')
                for relative in ('config.py', 'ui/setting_ui.py', 'ui/onedesk_settings_cards.py',
                                 'ui/theme.py', 'core/reception_business_hours.py'):
                    shutil.copy2(repo / relative, root / relative)
                marker = 'shell.close();shell.deleteLater();'
                self.assertEqual(_RUNNER.count(marker), 1)
                script = root / 'runner.py'
                runner = _RUNNER.replace(
                    'assert check.toolTip()==check.accessibleName();check.click();assert check.isChecked()',
                    _CACHE_FIXTURE,
                ).replace(
                    'assert w.toolTip()==name and w.accessibleName()==name',
                    "assert w.toolTip().startswith('<qt>') and w.accessibleName()==name\n"
                    "  name=name.replace('\\n','')",
                ).replace(
                    "==rows[1].accessibleName()", "==rows[1].accessibleName().replace('\\n','')",
                )
                script.write_text(runner.replace(marker, _SHIPPING_LAYOUT + "\n" + marker), encoding='utf8')
                inherited = ('PATH', 'SYSTEMROOT', 'WINDIR', 'COMSPEC', 'PATHEXT')
                env = {key: os.environ[key] for key in inherited if key in os.environ}
                for key in ('USERPROFILE', 'APPDATA', 'LOCALAPPDATA', 'PROGRAMDATA', 'TEMP', 'TMP',
                            'HOME', 'XDG_CONFIG_HOME', 'XDG_CACHE_HOME'):
                    env[key] = str(root)
                env.update(QT_QPA_PLATFORM='offscreen', QT_SCALE_FACTOR=scale,
                           CODEX_PROJECT_ROOT=str(root),
                           CODEX_SETTINGS_CANDIDATE=str(root / 'ui' / 'setting_ui.py'),
                           PREVIEW_W='300', PREVIEW_H='700', PFX='isolated')
                result = subprocess.run([sys.executable, '-I', '-X', 'utf8', str(script)],
                    cwd=root, env=env, capture_output=True, text=True, encoding='utf8',
                    errors='replace', timeout=60, check=False)
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode, 0, output)
                self.assertIn('SECTION_ERRORS 1 []', output)
                self.assertIn('SECTION_ERRORS 3 []', output)
                self.assertIn('DUPLICATE_GRAPHEME_FOCUS_PASS', output)
                self.assertIn('FONT_CHANGE_REWRAP_PASS', output)
                self.assertIn('ADOPTION_STAGED_AND_RESIZE_PASS', output)
                self.assertIn('ADOPTION_COMMIT_PASS', output)
                self.assertIn('SHIPPING_FIELDS_READABLE', output)


if __name__ == '__main__':
    unittest.main()
