"""Responsive reply delay controls exercised in a disposable Qt subprocess."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = "import os, sys, types, pathlib, importlib.util, unittest, socket, sqlite3, subprocess, platform\nroot=pathlib.Path(__file__).resolve().parent\nos.environ['QT_QPA_PLATFORM']='offscreen'\nfor k in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'): os.environ[k]=str(root)\nplatform.release=lambda:'10'\ndef denied(*a,**kw): raise AssertionError('external operation blocked')\nsocket.socket.connect=denied;socket.socket.connect_ex=denied;socket.create_connection=denied;socket.getaddrinfo=denied\nsqlite3.connect=denied;subprocess.Popen=denied\nfrom PyQt6.QtNetwork import QNetworkAccessManager\nfor n in ('get','post','put','head','deleteResource','sendCustomRequest'):setattr(QNetworkAccessManager,n,denied)\ndark=types.ModuleType('darkdetect');dark.theme=lambda:'Light';sys.modules['darkdetect']=dark\ncore=types.ModuleType('core');core.__path__=[];sys.modules['core']=core\nquota=types.ModuleType('core.quota_client');quota.quota_client=lambda:None;sys.modules['core.quota_client']=quota\nspec=importlib.util.spec_from_file_location('ai_compact_candidate',root/'ui'/os.environ.get('CODEX_COMPACT_MODULE','onedesk_settings_cards.py'));mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)\nfrom PyQt6.QtWidgets import QApplication, QScrollArea, QWidget, QVBoxLayout\nfrom PyQt6.QtCore import Qt,QPoint,QEvent,QCoreApplication\nfrom PyQt6.QtGui import QFont,QFontDatabase\nfrom PyQt6.QtTest import QTest\napp=QApplication.instance() or QApplication([])\nfont_path=pathlib.Path(os.environ.get('SYSTEMROOT','C:/Windows'))/'Fonts'/'msyh.ttc'\nif font_path.is_file(): QFontDatabase.addApplicationFont(str(font_path))\napp.setFont(QFont('Microsoft YaHei UI',9))\ndef loc(widget,card):\n p=widget.mapTo(card,QPoint(0,0));return p.x(),p.y(),widget.width(),widget.height()\nclass ReplyLayout(unittest.TestCase):\n def setUp(self):\n  self.card=mod.ReplyTimeCard();self.card.resize(760,240);self.card.show();app.processEvents()\n def tearDown(self):\n  self.card.close();self.card.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.Type.DeferredDelete);app.processEvents()\n def size(self,w):\n  self.card.resize(w,240);app.processEvents();self.card.layout().invalidate();self.card.layout().activate();app.processEvents()\n def test_wide_uses_one_line_and_accessible_labels(self):\n  self.size(760);a=loc(self.card.normal_edit,self.card);b=loc(self.card.first_edit,self.card)\n  self.assertEqual(a[1],b[1],(a,b));self.assertLess(a[0]+a[2],b[0]);self.assertLessEqual(b[0]+b[2],self.card.width())\n  self.assertEqual(self.card.normal_edit.accessibleName(),'普通回复延迟');self.assertEqual(self.card.first_edit.accessibleName(),'首次问候延迟')\n def test_narrow_wrap_and_reexpand_preserves_edits_and_focus(self):\n  self.card.normal_edit.setText('4');self.card.first_edit.setText('1');self.card.normal_edit.setFocus();app.processEvents()\n  self.size(270);a=loc(self.card.normal_edit,self.card);b=loc(self.card.first_edit,self.card)\n  self.assertGreater(b[1],a[1],(a,b));self.assertLessEqual(a[0]+a[2],self.card.width());self.assertLessEqual(b[0]+b[2],self.card.width())\n  self.assertTrue(self.card.normal_edit.hasFocus());self.assertEqual(self.card.getConfig(),{'reply_time':{'normal':4,'first':1}})\n  self.size(760);self.assertEqual(loc(self.card.normal_edit,self.card)[1],loc(self.card.first_edit,self.card)[1]);self.assertEqual(self.card.first_edit.text(),'1')\n def test_tab_navigation_and_configuration_semantics(self):\n  self.card.setConfig({'reply_time':{'normal':4,'first':2}});self.card.normal_edit.setFocus();app.processEvents();QTest.keyClick(self.card.normal_edit,Qt.Key.Key_Tab);app.processEvents()\n  self.assertTrue(self.card.first_edit.hasFocus());self.card.normal_edit.setText('9');self.card.first_edit.setText('-2')\n  self.assertEqual(self.card.getConfig(),{'reply_time':{'normal':5,'first':0}})\n  self.card.normal_edit.setText('invalid');self.card.first_edit.setText('invalid');self.assertEqual(self.card.getConfig(),{'reply_time':{'normal':3,'first':2}})\n def test_scroll_host_reflows_without_clipping(self):\n  area=QScrollArea();area.setWidgetResizable(True);host=QWidget();v=QVBoxLayout(host);v.addWidget(self.card);v.addStretch(1);area.setWidget(host);area.resize(700,280);area.show();app.processEvents()\n  try:\n   for width,one_line in [(700,True),(300,False),(700,True)]:\n    area.resize(width,280);app.processEvents();a=loc(self.card.normal_edit,self.card);b=loc(self.card.first_edit,self.card)\n    self.assertEqual(a[1]==b[1],one_line,(width,a,b));self.assertLessEqual(b[0]+b[2],self.card.width())\n  finally:\n   self.card.setParent(None);area.takeWidget();area.close();area.deleteLater()\nif __name__=='__main__':unittest.main(verbosity=2)\n"

class ReplyTimeLayoutIsolated(unittest.TestCase):
    def test_layout_and_behavior_at_supported_scales(self):
        source = Path(__file__).resolve().parents[1] / "ui" / "onedesk_settings_cards.py"
        with tempfile.TemporaryDirectory(prefix="reply-time-layout-") as folder:
            root = Path(folder)
            (root / "ui").mkdir()
            shutil.copy2(source, root / "ui" / "onedesk_settings_cards.py")
            script = root / "runner.py"
            script.write_text(_RUNNER, encoding="utf8")
            env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "COMSPEC") if key in os.environ}
            env.update({"QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
            for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                env[key] = str(root)
            for scale in ("1", "1.5"):
                with self.subTest(scale=scale):
                    env["QT_SCALE_FACTOR"] = scale
                    result = subprocess.run([sys.executable, str(script)], cwd=root, env=env,
                                            capture_output=True, text=True, encoding="utf8", errors="replace", timeout=45)
                    self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
                    self.assertIn("Ran 4 tests", result.stderr)

if __name__ == "__main__":
    unittest.main()
