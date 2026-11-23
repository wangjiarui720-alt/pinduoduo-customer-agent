"""AI switch visual distinction and guarded interaction in disposable Qt subprocesses."""
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = "import os, sys, socket, sqlite3, subprocess, asyncio\nfrom pathlib import Path\nroot=Path(__file__).resolve().parent\nsys.path.insert(0,str(root))\nfor n in ('USERPROFILE','APPDATA','LOCALAPPDATA','TEMP','TMP','HOME','XDG_CONFIG_HOME','XDG_CACHE_HOME'):\n os.environ[n]=str(root)\ndef deny(*args,**kwargs): raise RuntimeError('blocked external I/O')\n# asyncio must be imported before subprocess.Popen=deny: windows_utils subclasses Popen and inheriting the deny function raises TypeError\nsocket.socket.connect=deny; socket.socket.connect_ex=deny; socket.create_connection=deny; socket.getaddrinfo=deny\nsqlite3.connect=deny; subprocess.Popen=deny\nfrom PyQt6.QtCore import Qt\nfrom PyQt6.QtGui import QImage, QFont, QFontDatabase\nfrom PyQt6.QtWidgets import QApplication, QWidget, QGridLayout, QLabel\nfrom PyQt6.QtNetwork import QNetworkAccessManager\nfrom PyQt6.QtTest import QTest\nfor n in ('get','post','put','head','deleteResource','sendCustomRequest'): setattr(QNetworkAccessManager,n,deny)\nfrom ui.reception_shop_manager import _ScopedWidePolicySwitch, _ScopedCompactPolicySwitch\nfrom ui.reception_visual import ReceptionSwitch\nassert Path(sys.modules['ui.reception_visual'].__file__).resolve() == root/'ui'/'reception_visual.py'\nassert Path(sys.modules['ui.reception_shop_manager'].__file__).resolve() == root/'ui'/'reception_shop_manager.py'\nclass Owner:\n def __init__(self): self.events=[]; self.current=True\n def _acquire_wide_policy(self,sid): self.events.append(('acquire',sid)); return True\n def _release_wide_policy(self,sid): self.events.append(('release',sid))\n def _capture_wide_policy_scope(self,control,identity): self.events.append(('wide',identity)); return ('fake-sid','epoch')\n def _capture_compact_policy_scope(self,control,identity): self.events.append(('compact',identity)); return ('fake-sid','epoch')\n def _wide_policy_scope_current(self,control,scope,key): return self.current\n def _compact_policy_scope_current(self,control,scope,key): return self.current\n def _ai_preference_matches_switch(self,control,identity): return self.current\n def _reject_wide_policy(self,sid): self.events.append(('reject',sid))\napp=QApplication([])\nfontid=QFontDatabase.addApplicationFont(r'C:\\Windows\\Fonts\\arial.ttf')\nassert fontid >= 0\nfamilies=QFontDatabase.applicationFontFamilies(fontid); assert families\napp.setFont(QFont(families[0],10))\nhost=QWidget(); grid=QGridLayout(host); owner=Owner(); made=[]\nfor row,(kind,cls,size) in enumerate((('wide',_ScopedWidePolicySwitch,(40,22)),('compact',_ScopedCompactPolicySwitch,(36,20)))):\n for col, (checked,enabled,focus) in enumerate(((False,True,False),(True,True,False),(False,False,False),(True,False,False),(False,True,True),(True,True,True))):\n  panel=QWidget(); layout=QGridLayout(panel);layout.addWidget(QLabel(kind+': '+('on' if checked else 'off')+(' disabled' if not enabled else '')+(' focus' if focus else '')),0,0,1,2)\n  for j,policy in enumerate(('auto','ai')):\n   label='AI' if policy=='ai' else 'Auto'; layout.addWidget(QLabel(label),1,j)\n   w=cls('AI自动回复' if policy=='ai' else '自动回复',owner,'fake-sid',{'id':1},panel,5,1,size=size,policy=policy)\n   w.setChecked(checked); w.setEnabled(enabled); layout.addWidget(w,2,j); made.append((kind,checked,enabled,focus,policy,w))\n  grid.addWidget(panel,row,col)\nhost.show(); app.processEvents()\n# Render pairs and verify AI differs on each state, without needing image OCR.\nfor row in range(2):\n for col in range(6):\n  entries=made[(row*6+col)*2:(row*6+col+1)*2]\n  kind,checked,enabled,focus,policy,auto=entries[0]; ai=entries[1][-1]\n  if focus:\n   auto.setFocus(); app.processEvents(); a=auto.grab().toImage(); ai.setFocus(); app.processEvents(); assert ai.hasFocus(); b=ai.grab().toImage(); assert b.save(str(root / ('focus-'+kind+('-on-' if checked else '-off-')+os.environ.get('QT_SCALE_FACTOR','1')+'.png')))\n  else:\n   host.setFocus(); app.processEvents(); a=auto.grab().toImage(); b=ai.grab().toImage()\n  assert a.size()==b.size()\n  diff=sum(a.pixel(x,y)!=b.pixel(x,y) for y in range(a.height()) for x in range(a.width()))\n  assert diff>=4,(kind,checked,enabled,focus,diff)\n  assert ai.isChecked()==checked and ai.isEnabled()==enabled and ai.accessibleName()=='AI自动回复'\n# Plain auto/default remains unmarked; no new constructor arguments.\nplain=ReceptionSwitch('plain',size=(40,22)); assert not plain.property('showAiMark')\n# Interactions only reach fake owner with originating identity.\nfor cls,size in ((_ScopedWidePolicySwitch,(40,22)),(_ScopedCompactPolicySwitch,(36,20))):\n w=cls('AI自动回复',owner,'fake-sid',{'id':1},host,5,1,size=size,policy='ai'); w.show(); app.processEvents(); vals=[]\n w.toggled.connect(vals.append); QTest.mouseClick(w,Qt.MouseButton.LeftButton); assert w.isChecked() and vals==[True]\n w.setFocus(); QTest.keyClick(w,Qt.Key.Key_Space); assert not w.isChecked() and vals==[True,False]\n owner.current=False; QTest.mouseClick(w,Qt.MouseButton.LeftButton); assert not w.isChecked() and vals==[True,False]; owner.current=True\n w.setEnabled(False); QTest.mouseClick(w,Qt.MouseButton.LeftButton); assert vals==[True,False]\nassert any(e[0]=='reject' and e[1]=='fake-sid' for e in owner.events)\n# Grid capture for visual review, no real account or data.\nhost.setFocus(); app.processEvents(); dest=root/('grid-'+os.environ.get('QT_SCALE_FACTOR','1')+'.png'); assert host.grab().save(str(dest))\nprint('AI_MARK_ISOLATED_OK',dest,flush=True)\n"

class AiMarkIsolation(unittest.TestCase):
    def test_ai_marker_and_identity_at_supported_scales(self):
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="shop-ai-mark-") as folder:
            root = Path(folder)
            # 全量拷贝源码包：import 链依赖随功能演进增长，逐文件白名单
            # 每次都要人工补；runner 断网/断库 deny 不变。
            for package in ("ui", "core", "utils", "database"):
                (root / package).mkdir()
                (root / package / "__init__.py").write_text("", encoding="utf8")
            for package in ("ui", "core", "utils", "database"):
                for py in (source / package).glob("*.py"):
                    shutil.copy2(py, root / package / py.name)
            script = root / "runner.py"
            script.write_text(_RUNNER, encoding="utf8")
            env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "COMSPEC") if key in os.environ}
            env.update({"QT_QPA_PLATFORM": "offscreen", "PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
            for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                env[key] = str(root)
            for scale in ("1", "1.5"):
                with self.subTest(scale=scale):
                    env["QT_SCALE_FACTOR"] = scale
                    result = subprocess.run([sys.executable, str(script)], cwd=root, env=env, capture_output=True,
                                            text=True, encoding="utf8", errors="replace", timeout=60)
                    self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
                    self.assertIn("AI_MARK_ISOLATED_OK", result.stdout)

if __name__ == "__main__":
    unittest.main()
