# -*- coding: utf-8 -*-
"""小红书 Eva 客服工作台 CDP 托管模块的合同测试。

覆盖：
  * 安装位/端口探测的纯函数行为（不触网）
  * CDP 页面筛选（工作台 URL 匹配、排除 node inspector）
  * reader 源码契约头（选择器与方向判定字段存在）
  * send_text 的分阶段失败语义（mock evaluate）

真实客户端联调由 temp 脚本完成，这里全部用替身，保证 CI 无环境依赖。
"""
from __future__ import annotations

import json
import socket as stdlib_socket
import unittest
from pathlib import Path
from unittest import mock

from core import reception_xiaohongshu_cdp as module

ROOT = Path(__file__).resolve().parents[1]
READER_PATH = ROOT / "core" / "reception_xiaohongshu_native_ingress.js"
CDP_PATH = ROOT / "core" / "reception_xiaohongshu_cdp.py"
# 提前抓住真实 socket 类：patch 之后 module.socket.socket 已指向替身，
# 替身内部若再引用 module.socket.socket 会无限递归。
REAL_SOCKET = stdlib_socket.socket


class FindInstallTests(unittest.TestCase):
    """安装位定位。"""

    def test_returns_none_when_no_candidate_exists(self):
        fake = ("C:/definitely/not/here/eva.exe",)
        with mock.patch.object(module, "EVA_EXE_CANDIDATES", fake):
            self.assertIsNone(module.find_install())

    def test_extra_candidate_takes_precedence(self):
        existing = Path(__file__).resolve()
        found = module.find_install((str(existing),))
        self.assertEqual(found, existing)


class PortTests(unittest.TestCase):
    """端口探测与分配。"""

    def test_discover_returns_none_when_nothing_listens(self):
        with mock.patch.object(module, "_is_devtools_port", return_value=False):
            self.assertIsNone(module.discover_port())

    def test_discover_prefers_first_listening_port(self):
        def fake(port, timeout=0.8):
            return port == module.DEFAULT_DEBUG_PORT + 2

        with mock.patch.object(module, "_is_devtools_port", side_effect=fake):
            self.assertEqual(module.discover_port(), module.DEFAULT_DEBUG_PORT + 2)

    def test_free_port_skips_busy_range(self):
        taken = {module.DEFAULT_DEBUG_PORT + i for i in range(3)}

        class FakeSocket:
            def __init__(self, *a, **k):
                self._real = REAL_SOCKET(*a, **k)

            def setsockopt(self, *args):
                return self._real.setsockopt(*args)

            def bind(self, addr):
                if addr[1] in taken:
                    raise OSError("in use")
                return self._real.bind(addr)

            def close(self):
                return self._real.close()

            def __enter__(self):
                return self

            def __exit__(self, *_exc):
                self.close()

        with mock.patch.object(module.socket, "socket", FakeSocket):
            self.assertGreaterEqual(module.free_port(), module.DEFAULT_DEBUG_PORT + 3)


class EndpointTests(unittest.TestCase):
    """端点对象。"""

    def test_base_url(self):
        self.assertEqual(module.EvaEndpoint(port=9333).base_url, "http://127.0.0.1:9333")


class WorkspaceDiscoveryTests(unittest.TestCase):
    """工作台页面筛选（不建真实连接）。"""

    def test_find_workspace_prefers_logged_in_page(self):
        """登录页不是工作台：必须优先选已登录的 /seller/ 页面。

        实测客户端里 `/cstools/login` 与 `/cstools/seller/<shop>/dashboard`
        同时存在；按「第一个匹配」取会稳定选中登录页，导致 page_state 永远
        报「平台登录页 · 尚未进入客服聊天界面」、preflight 恒 FAILED。
        """
        pages = [
            {"type": "page", "url": "https://walle.xiaohongshu.com/cstools/login"},
            {"type": "page", "url": "https://walle.xiaohongshu.com/cstools/seller/x/dashboard"},
            {"type": "page", "url": "https://ark.xiaohongshu.com/app-system/home"},
            {"type": "other", "url": "https://walle.xiaohongshu.com/cstools/whatever"},
        ]
        client = module.EvaCdpClient(port=1)
        with mock.patch.object(client, "pages", return_value=pages):
            target = client.find_workspace()
        self.assertIsNotNone(target)
        self.assertIn("/seller/", target["url"])
        self.assertNotIn("/login", target["url"])

    def test_find_workspace_falls_back_to_login_when_not_logged_in(self):
        """只有登录页时如实返回它（上层据此上报「未登录」）。"""
        pages = [{"type": "page",
                  "url": "https://walle.xiaohongshu.com/cstools/login"}]
        client = module.EvaCdpClient(port=1)
        with mock.patch.object(client, "pages", return_value=pages):
            target = client.find_workspace()
        self.assertIsNotNone(target)
        self.assertIn("/cstools/login", target["url"])

    def test_find_workspace_ignores_non_page_targets(self):
        pages = [{"type": "other", "url": "https://walle.xiaohongshu.com/cstools/x"}]
        client = module.EvaCdpClient(port=1)
        with mock.patch.object(client, "pages", return_value=pages):
            self.assertIsNone(client.find_workspace())

    def test_find_workspace_none_when_absent(self):
        client = module.EvaCdpClient(port=1)
        with mock.patch.object(client, "pages",
                               return_value=[{"type": "page", "url": "https://example.com"}]):
            self.assertIsNone(client.find_workspace())

    def test_pages_unreachable_raises_host_error(self):
        client = module.EvaCdpClient(port=1)
        with mock.patch.object(module.urllib.request, "urlopen",
                               side_effect=OSError("boom")):
            with self.assertRaises(module.EvaHostError):
                client.pages()


class SendTextTests(unittest.TestCase):
    """发送流程的分阶段语义。"""

    def test_missing_textarea_reports_fill_stage(self):
        client = module.EvaCdpClient(port=1)
        with mock.patch.object(client, "evaluate",
                               return_value=json.dumps({"ok": False, "err": "no_textarea"})):
            result = client.send_text("hi", settle=0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "fill")

    def test_disabled_button_reports_click_stage(self):
        client = module.EvaCdpClient(port=1)
        payloads = [json.dumps({"ok": True, "value": "hi"}),
                    json.dumps({"ok": False, "err": "send_disabled"})]
        with mock.patch.object(client, "evaluate", side_effect=payloads):
            result = client.send_text("hi", settle=0)
        self.assertFalse(result["ok"])
        self.assertEqual(result["stage"], "click")

    def test_success_returns_text(self):
        client = module.EvaCdpClient(port=1)
        payloads = [json.dumps({"ok": True, "value": "hi"}), json.dumps({"ok": True})]
        with mock.patch.object(client, "evaluate", side_effect=payloads):
            result = client.send_text("hi", settle=0)
        self.assertTrue(result["ok"])
        self.assertEqual(result["text"], "hi")


class SnapshotTests(unittest.TestCase):
    """人可读快照。"""

    def test_snapshot_returns_mapping(self):
        client = module.EvaCdpClient(port=1)
        payload = {"title": "Cat World-工作台", "conversations": [{"buyer": "一口一只喵"}],
                   "messages": [{"text": "在吗", "outbound": False}], "sendReady": False}
        with mock.patch.object(client, "evaluate", return_value=json.dumps(payload)):
            snap = client.snapshot()
        self.assertEqual(snap["title"], "Cat World-工作台")
        self.assertEqual(len(snap["messages"]), 1)
        self.assertFalse(snap["sendReady"])

    def test_snapshot_rejects_non_mapping(self):
        client = module.EvaCdpClient(port=1)
        with mock.patch.object(client, "evaluate", return_value=json.dumps(["not", "a", "dict"])):
            with self.assertRaises(module.EvaHostError):
                client.snapshot()

    def test_snapshot_rejects_non_string(self):
        client = module.EvaCdpClient(port=1)
        with mock.patch.object(client, "evaluate", return_value=None):
            with self.assertRaises(module.EvaHostError):
                client.snapshot()


class CdpPageAdapterTests(unittest.TestCase):
    """鸭子类型 page：让发送链路（13 处 runJavaScript）复用。"""

    def test_run_javascript_passes_value_to_callback(self):
        adapter = module.CdpPageAdapter(port=9223)
        callback = mock.MagicMock()
        client = mock.MagicMock()
        client.evaluate.return_value = {"ok": True}
        with mock.patch.object(adapter, "_ensure", return_value=client):
            value = adapter.runJavaScript("script", callback)
        self.assertEqual(value, {"ok": True})
        callback.assert_called_once_with({"ok": True})

    def test_run_javascript_failure_returns_none_and_closes(self):
        adapter = module.CdpPageAdapter(port=9223)
        callback = mock.MagicMock()
        with mock.patch.object(adapter, "_ensure", side_effect=RuntimeError("boom")):
            value = adapter.runJavaScript("script", callback)
        self.assertIsNone(value)
        callback.assert_called_once_with(None)

    def test_run_javascript_without_callback(self):
        adapter = module.CdpPageAdapter(port=9223)
        client = mock.MagicMock()
        client.evaluate.return_value = 42
        with mock.patch.object(adapter, "_ensure", return_value=client):
            self.assertEqual(adapter.runJavaScript("script"), 42)

    def test_profile_returns_none(self):
        self.assertIsNone(module.CdpPageAdapter.profile())

    def test_connection_reused_between_calls(self):
        adapter = module.CdpPageAdapter(port=9223)
        client = mock.MagicMock()
        client.evaluate.return_value = 1
        with mock.patch.object(module, "EvaCdpClient", return_value=client) as factory:
            adapter.runJavaScript("a")
            adapter.runJavaScript("b")
        factory.assert_called_once()
        self.assertEqual(client.evaluate.call_count, 2)


class ReaderSourceTests(unittest.TestCase):
    """reader 源码的契约头（防止选择器被误改）。"""

    @classmethod
    def setUpClass(cls):
        cls.source = READER_PATH.read_text(encoding="utf-8")

    def test_contract_and_platform(self):
        self.assertIn("owned_store_pdd_native_delivery_v1", self.source)
        self.assertIn("xiaohongshu", self.source)

    def test_required_selectors_present(self):
        # reader 只负责「读」，发送选择器属于 CDP 模块的 send_text
        for selector in (".chat-item", "data-key", ".message-bubble-carrier",
                         "data-self", "data-chat-id", "data-timestamp",
                         "data-sender-type", "walle.xiaohongshu.com", "/cstools/"):
            self.assertIn(selector, self.source, selector)

    def test_send_selectors_live_in_cdp_module(self):
        source = CDP_PATH.read_text(encoding="utf-8")
        for selector in ("#jarvis-reply-textarea", "发送",
                         "HTMLTextAreaElement.prototype"):
            self.assertIn(selector, source, selector)

    def test_handles_all_actions(self):
        for action in ("preflight", "start", "poll", "stop"):
            self.assertIn("'%s'" % action, self.source, action)

    def test_no_int32_truncation_of_timestamps(self):
        # 时间戳 1.79e12 用 | 0 会溢出成负数，必须保持原值
        self.assertNotIn("lastSequence | 0", self.source)
        self.assertNotIn("loadedIdCount | 0", self.source)


class ReaderRunTests(unittest.TestCase):
    """run_reader 的封装语义。"""

    def test_reader_failure_raises(self):
        client = module.EvaCdpClient(port=1)
        with mock.patch.object(client, "evaluate",
                               return_value=json.dumps({"ok": False, "err": "boom"})):
            with self.assertRaises(module.EvaHostError) as ctx:
                client.run_reader("(function(){})", "poll")
        self.assertIn("boom", str(ctx.exception))

    def test_bad_envelope_raises(self):
        client = module.EvaCdpClient(port=1)
        with mock.patch.object(client, "evaluate",
                               return_value=json.dumps({"ok": True, "result": "not-a-dict"})):
            with self.assertRaises(module.EvaHostError):
                client.run_reader("(function(){})", "poll")

    def test_success_passes_envelope(self):
        client = module.EvaCdpClient(port=1)
        envelope = {"ok": True, "result": {"status": "ACTIVE", "events": []}}
        with mock.patch.object(client, "evaluate", return_value=json.dumps(envelope)):
            result = client.run_reader("(function(){})", "poll")
        self.assertEqual(result["status"], "ACTIVE")


if __name__ == "__main__":
    unittest.main()
