"""Case management tag filtering with isolated fake shops and Qt."""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import unittest

_RUNNER = 'import os, sys, pathlib, socket, sqlite3, subprocess, unittest, types, asyncio\nimport platform;platform.release=lambda: "10";platform.machine=lambda: "AMD64";platform.version=lambda: "10.0.19045"\nroot=pathlib.Path(__file__).resolve().parent\nos.chdir(root);sys.path.insert(0,str(root))\nos.environ[\'QT_QPA_PLATFORM\']=\'offscreen\'\nfor key in (\'USERPROFILE\',\'APPDATA\',\'LOCALAPPDATA\',\'TEMP\',\'TMP\',\'HOME\',\'XDG_CONFIG_HOME\',\'XDG_CACHE_HOME\'):os.environ[key]=str(root/\'runtime_fake\')\n(root/\'runtime_fake\').mkdir(exist_ok=True)\ndef blocked(*a,**k): raise AssertionError(\'blocked external I/O\')\nsocket.socket.connect=blocked;socket.socket.connect_ex=blocked;socket.create_connection=blocked;socket.getaddrinfo=blocked;sqlite3.connect=blocked;subprocess.Popen=blocked\nfrom PyQt6.QtNetwork import QNetworkAccessManager\nfor key in (\'get\',\'post\',\'put\',\'head\',\'deleteResource\',\'sendCustomRequest\'):setattr(QNetworkAccessManager,key,blocked)\nfrom unittest.mock import Mock, patch\nfrom types import SimpleNamespace as Row\nfrom PyQt6.QtCore import Qt\nfrom PyQt6.QtWidgets import QApplication\nfrom PyQt6.QtTest import QTest\ndark=types.ModuleType(\'darkdetect\');dark.theme=lambda:\'Light\';sys.modules[\'darkdetect\']=dark\nfrom qfluentwidgets import PushButton\nfrom ui.Knowledge_ui import KnowledgeUI\nimport ui.Knowledge_ui as actual;assert pathlib.Path(actual.__file__).resolve()==(root/"ui"/"Knowledge_ui.py").resolve()\napp=QApplication([])\nservice=Mock()\nservice.get_all_shops.return_value=[Row(id=1,shop_name=\'One\',channel_id=1,shop_id=\'s1\'),Row(id=2,shop_name=\'Two\',channel_id=1,shop_id=\'s2\')]\nrows=[Row(id=i,shop_id=1,title=\'同名\',content=(\'paired fabric\' if i in (1,3) else (\'special fabric\' if i>=504 else \'衣服咨询\')),tags=(\' A , X \' if i==1 else (\'BA\' if i==2 else \'A\')),enabled=i!=1,updated_at=None,created_at=None) for i in range(1,507)]\nrows.append(Row(id=999,shop_id=2,title=\'同名\',content=\'another\',tags=\'B\',enabled=True,updated_at=None,created_at=None))\nservice.get_all_tags.side_effect=lambda sid:[\'A\',\'BA\',\'X\'] if sid==1 else [\'B\']\nservice.list_base_rules.return_value=[];service.list_products_by_shop.return_value=[]\nservice.list_customer_service_with_disabled.side_effect=lambda sid:[r for r in rows if r.shop_id==sid]\nservice.filter_customer_service_by_tag.side_effect=lambda sid,tag:[r for r in rows if r.shop_id==sid and r.enabled and tag in r.tags]\nservice.get_customer_service_by_id.side_effect=lambda cid:next((r for r in rows if r.id==cid),None)\ndef update(cid,**kw):\n r=next(r for r in rows if r.id==cid)\n for k,v in kw.items():setattr(r,k,v)\n return True\nservice.update_customer_service.side_effect=update\nwith patch(\'ui.Knowledge_ui.container.get\',return_value=service),patch(\'ui.Knowledge_ui.ProductSyncService\'):\n ui=KnowledgeUI()\nui._show_message=Mock();ui._switch_to_cs_tab()\nassert ui._cs_search_timer.interval()==300 and ui._cs_search_timer.isSingleShot()\nidx=next(i for i in range(ui.tag_combo.count()) if ui.tag_combo.itemData(i)==\'A\');ui.tag_combo.setCurrentIndex(idx);app.processEvents()\nassert ui.cs_table.rowCount()==500,(\'rows\',ui.cs_table.rowCount())\nassert ui.cs_hint_label.text()==\'匹配 505 条，仅显示前 500 条。可用关键词或标签缩小范围。\',ui.cs_hint_label.text()\ndef ids():return [ui.cs_table.item(i,0).data(Qt.ItemDataRole.UserRole) for i in range(ui.cs_table.rowCount())]\ndef wait_ids(expected, timeout_ms=10000):\n from time import monotonic\n deadline=monotonic()+timeout_ms/1000\n while monotonic()<deadline:\n  try:\n   if ids()==expected:return\n  except AttributeError:\n   pass\n  QTest.qWait(25)\n raise AssertionError((\'timed out waiting for cases\',expected,ids()[:10],ui.cs_hint_label.text()))\nassert ids()[:4]==[1,3,4,5],ids()[:4]\nassert ui.cs_table.item(0,3).text()==\'禁用\'\ndef button(row,label):return next(b for b in ui.cs_table.cellWidget(row,5).findChildren(PushButton) if b.text()==label)\nui.cs_search_edit.setText(\'PAIRED\');assert ui._cs_search_timer.isActive();wait_ids([1,3])\nbutton(0,\'启用\').click();app.processEvents();assert rows[0].enabled and ids()[0]==1 and button(0,\'停用\')\nbutton(0,\'停用\').click();app.processEvents();assert not rows[0].enabled and ids()[0]==1 and button(0,\'启用\')\nassert rows[2].enabled and service.update_customer_service.call_args_list[0].args==(1,)\nui.cs_search_edit.setText(\'SPECIAL\');assert ui._cs_search_timer.isActive();wait_ids([504,505,506])\nui.shop_combo.setCurrentIndex(1);app.processEvents();assert ui.current_shop_id==2 and ui.tag_combo.currentData() is None and ui.cs_search_edit.text()==\'\'\nwait_ids([999])\n# Replacing the platform identity under the same local ID must not display old cases.\nservice.list_customer_service_with_disabled.reset_mock()\nservice.get_all_shops.return_value[1].shop_id=\'s2-replaced\'\nui._refresh_cs_table();assert ui.cs_table.rowCount()==0 and \'读取失败\' in ui.cs_table.empty_hint.text()\nservice.list_customer_service_with_disabled.assert_not_called()\nservice.get_all_shops.return_value[1].shop_id=\'s2\'\nui._refresh_cs_table();assert ids()==[999]\nui.shop_combo.setCurrentIndex(0);app.processEvents();assert ui.current_shop_id==1 and ui.tag_combo.currentData() is None and ui.cs_table.rowCount()==500\nservice.list_customer_service_with_disabled.side_effect=RuntimeError(\'fake read failure\')\nui._refresh_cs_table();assert ui.cs_table.rowCount()==0 and \'读取失败\' in ui.cs_table.empty_hint.text() and not ui.cs_retry_btn.isHidden()\nui.close();app.processEvents();print(\'CASE_TAGS_UI_PASS\')\n'

class KnowledgeCaseTagsIsolation(unittest.TestCase):
    def test_disabled_cases_remain_reversible_in_exact_tag_filter(self):
        repo = pathlib.Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory(prefix="knowledge-case-tags-") as folder:
            root = pathlib.Path(folder)
            for name in ("ui", "core", "database", "utils", "Channel", "Agent", "Message", "Decision", "bridge"):
                source = repo / name
                if not source.exists():
                    continue
                for path in source.rglob("*.py"):
                    if path.is_symlink() or "__pycache__" in path.parts:
                        continue
                    dest = root / path.relative_to(repo)
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, dest)
            shutil.copy2(repo / "config.py", root / "config.py")
            script = root / "runner.py"
            script.write_text(_RUNNER, encoding="utf8")
            env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "PATH", "COMSPEC", "PATHEXT") if key in os.environ}
            for key in ("USERPROFILE", "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                env[key] = str(root)
            env.update(QT_QPA_PLATFORM="offscreen", PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
            for scale in ("1", "1.5"):
                with self.subTest(scale=scale):
                    env["QT_SCALE_FACTOR"] = scale
                    result = subprocess.run([sys.executable, "-I", "-X", "utf8", "-B", str(script)], cwd=root,
                                            env=env, capture_output=True, text=True, encoding="utf8",
                                            errors="replace", timeout=180)
                    self.assertEqual(result.returncode, 0, result.stdout + "\n" + result.stderr)
                    self.assertIn("CASE_TAGS_UI_PASS", result.stdout)

if __name__ == "__main__":
    unittest.main()
