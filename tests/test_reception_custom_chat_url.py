import tempfile
import unittest
from pathlib import Path

from core.embedded_sessions import EmbeddedSessionRegistry
from core.reception_routes import reception_page_kind

PANEL = "https://qn.taobao.com/home.htm#/im/chat"


class CustomChatUrlTests(unittest.TestCase):
    def setUp(self):
        self._folder = tempfile.TemporaryDirectory()
        self.registry = EmbeddedSessionRegistry(Path(self._folder.name) / "sessions.json")
        self.session = self.registry.create("taobao", "淘宝测试店")
        self.sid = self.session["session_id"]

    def tearDown(self):
        self._folder.cleanup()

    def test_default_entry_is_platform_page_and_empty_override(self):
        self.assertEqual(self.session["custom_chat_url"], "")
        # 默认入口是千牛工作台（管理页）；聊天页是内嵌 H5，需要买家 chatNick
        self.assertTrue(self.session["entry_url"].startswith("https://qn.taobao.com/"))

    def test_remembered_page_becomes_entry_url(self):
        saved = self.registry.set_custom_chat_url(self.sid, PANEL)
        self.assertEqual(saved["custom_chat_url"], PANEL)
        self.assertEqual(self.registry.get(self.sid)["entry_url"], PANEL)

    def test_remembered_page_counts_as_chat_route(self):
        session = self.registry.set_custom_chat_url(self.sid, PANEL)
        self.assertEqual(reception_page_kind(session, PANEL), "chat_url")
        # 其它页面不会被误判成客服页
        self.assertNotEqual(reception_page_kind(session, "https://qn.taobao.com/other"), "chat_url")

    def test_clearing_restores_platform_entry(self):
        self.registry.set_custom_chat_url(self.sid, PANEL)
        restored = self.registry.set_custom_chat_url(self.sid, "")
        self.assertEqual(restored["custom_chat_url"], "")
        self.assertTrue(restored["entry_url"].startswith("https://qn.taobao.com/"))

    def test_rejects_non_https_credentials_and_ports(self):
        for bad in ("http://qn.taobao.com/home.htm", "https://user:pw@qn.taobao.com/home.htm",
                    "https://qn.taobao.com:8080/home.htm", "not a url", "x" * 3000):
            with self.assertRaises(ValueError, msg=bad):
                self.registry.set_custom_chat_url(self.sid, bad)
        # 失败不应落盘
        self.assertEqual(self.registry.get(self.sid)["custom_chat_url"], "")

    def test_old_registry_files_still_load(self):
        """旧注册表没有这个字段，读的时候要自动补齐而不是报错。"""
        import json
        path = Path(self._folder.name) / "sessions.json"
        payload = json.loads(path.read_text(encoding="utf-8"))
        for item in payload["sessions"].values():
            item.pop("custom_chat_url", None)
        path.write_text(json.dumps(payload), encoding="utf-8")
        fresh = EmbeddedSessionRegistry(path)
        self.assertEqual(fresh.get(self.sid)["custom_chat_url"], "")


if __name__ == "__main__":
    unittest.main()
