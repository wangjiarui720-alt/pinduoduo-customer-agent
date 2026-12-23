"""WebView2 迁移：生产 browser factory 注入 + _create_browser 平台路由 + 鸭子类型契约。

覆盖阶段 3/4 的注入面。核心是 ui.webview2_browser.webview2_browser_class_for
（开关 + 平台白名单判定），被两个 browser factory 注入点复用：
- ui.native_reception.open_session（生产内嵌页浏览器创建处，OwnedNativeStoreSource
  经它跑读者 JS）
- ui.reception_store_cdp_transport._create_browser（可选 CDP transport 路径）

测试用桩替身隔离 .NET host 进程，不启动真实 WebView2：
- webview2_browser_class_for 的开关 + 平台白名单语义（默认只 douyin）
- _create_browser 按 helper 结果切内核 + _register 仅 douyin（CDP observer）
- WebView2Browser 必须提供上层 consume 的契约信号/方法/属性
"""
from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PyQt6.QtWidgets import QApplication

from ui.reception_store_cdp_transport import OwnedStoreCdpTransportManager


class _FakeWebView2Browser:
    """替身：代表 WebView2Browser（不 spawn .NET host）。"""

    instances = []

    def __init__(self, session, parent=None):
        self.session = dict(session)
        self._disposed = False
        _FakeWebView2Browser.instances.append(self)

    def dispose(self):
        self._disposed = True


class _FakeNativeBrowser:
    """替身：代表回退的 QtWebEngine PlatformBrowser。"""

    instances = []

    def __init__(self, session, parent=None):
        self.session = dict(session)
        self._disposed = False
        _FakeNativeBrowser.instances.append(self)

    def dispose(self):
        self._disposed = True


class _RoutingStub:
    """只承载 _create_browser 依赖的最小 self（不构造完整 manager）。"""

    def __init__(self, browser_class):
        self._browser_class = browser_class
        self._closing = False
        self._disposed = False
        self._released_sessions = set()
        self.registered_sids = []

    def _thread(self):
        pass

    def _register(self, sid, browser):
        self.registered_sids.append(sid)


def _session(platform):
    return {
        "platform": platform,
        "session_id": "s_" + platform,
        "profile_dir": os.path.join(os.environ.get("TEMP", "/tmp"), "wv2_test_" + platform),
        "entry_url": "https://example.invalid/entry",
        "login_url": "https://example.invalid/login",
    }


class WebView2BrowserClassTests(unittest.TestCase):
    """webview2_browser_class_for 的开关 + 平台白名单语义（生产 browser factory 复用）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["webview2-migration-tests"])

    @staticmethod
    def _session(platform):
        return {"platform": platform, "session_id": "s_" + platform}

    def test_browser_class_for_disabled_returns_none(self):
        import ui.webview2_browser as wv2
        with patch.object(wv2, "_WEBVIEW2_ENABLED", False):
            self.assertIsNone(wv2.webview2_browser_class_for(self._session("douyin")))

    def test_browser_class_for_enabled_douyin_returns_class(self):
        import ui.webview2_browser as wv2
        with patch.object(wv2, "_WEBVIEW2_ENABLED", True), \
                patch.object(wv2, "_WEBVIEW2_PLATFORMS", ("douyin",)):
            cls = wv2.webview2_browser_class_for(self._session("douyin"))
            self.assertEqual(cls.__name__, "WebView2Browser")

    def test_browser_class_for_enabled_non_whitelisted_returns_none(self):
        # 默认白名单只含 douyin（安全）：pinduoduo 等未逐平台验证前不切内核。
        import ui.webview2_browser as wv2
        with patch.object(wv2, "_WEBVIEW2_ENABLED", True), \
                patch.object(wv2, "_WEBVIEW2_PLATFORMS", ("douyin",)):
            self.assertIsNone(wv2.webview2_browser_class_for(self._session("pinduoduo")))

    def test_browser_class_for_extended_whitelist_returns_class(self):
        # 逐平台验证后扩白名单（VUTIDE_WEBVIEW2_PLATFORMS）即可覆盖更多平台。
        import ui.webview2_browser as wv2
        with patch.object(wv2, "_WEBVIEW2_ENABLED", True), \
                patch.object(wv2, "_WEBVIEW2_PLATFORMS", ("douyin", "pinduoduo")):
            cls = wv2.webview2_browser_class_for(self._session("pinduoduo"))
            self.assertEqual(cls.__name__, "WebView2Browser")

    def test_browser_class_for_xiaohongshu_never_returns_class(self):
        # 小红书是外部客户端 CDP 托管（无 .view），即便白名单也绝不切 WebView2。
        import ui.webview2_browser as wv2
        with patch.object(wv2, "_WEBVIEW2_ENABLED", True), \
                patch.object(wv2, "_WEBVIEW2_PLATFORMS", ("douyin", "pinduoduo",
                                                          "kuaishou", "weixin_store")):
            self.assertIsNone(wv2.webview2_browser_class_for(self._session("xiaohongshu")))


class WebView2RoutingTests(unittest.TestCase):
    """_create_browser 的平台路由（全平台迁移 + xiaohongshu 除外 + 仅 douyin 注册）。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["webview2-migration-tests"])

    def setUp(self):
        _FakeWebView2Browser.instances = []
        _FakeNativeBrowser.instances = []

    def _build(self, platform):
        stub = _RoutingStub(_FakeNativeBrowser)
        create = OwnedStoreCdpTransportManager._create_browser.__get__(stub)
        browser = create(_session(platform))
        return stub, browser

    @patch("ui.webview2_browser.webview2_browser_class_for", return_value=None)
    def test_disabled_uses_native_browser_for_every_platform(self, _wv2):
        for platform in ("douyin", "pinduoduo", "kuaishou", "xiaohongshu"):
            stub, browser = self._build(platform)
            self.assertIsInstance(browser, _FakeNativeBrowser, platform)
            self.assertEqual(_FakeWebView2Browser.instances, [], platform)
            if platform == "douyin":
                self.assertEqual(stub.registered_sids, ["s_douyin"], platform)
            else:
                self.assertEqual(stub.registered_sids, [], platform)

    @patch("ui.webview2_browser.webview2_browser_class_for",
           side_effect=lambda s: _FakeWebView2Browser if s.get("platform") == "douyin" else None)
    def test_enabled_routes_douyin_to_webview2_and_registers(self, _wv2):
        stub, browser = self._build("douyin")
        self.assertIsInstance(browser, _FakeWebView2Browser)
        self.assertEqual(stub.registered_sids, ["s_douyin"])

    @patch("ui.webview2_browser.webview2_browser_class_for",
           side_effect=lambda s: _FakeWebView2Browser if s.get("platform") == "douyin" else None)
    def test_enabled_keeps_other_embedded_platforms_on_native_path(self, _wv2):
        # 白名单默认只含 douyin（判定内聚在 helper）：其余内嵌页平台保持 QtWebEngine，
        # 等各自端到端验证后再扩（VUTIDE_WEBVIEW2_PLATFORMS）。
        for platform in ("pinduoduo", "kuaishou", "weixin_store"):
            stub, browser = self._build(platform)
            self.assertIsInstance(browser, _FakeNativeBrowser, platform)
            self.assertEqual(_FakeWebView2Browser.instances, [], platform)
            self.assertEqual(stub.registered_sids, [], platform)

    @patch("ui.webview2_browser.webview2_browser_class_for",
           side_effect=lambda s: _FakeWebView2Browser if s.get("platform") == "douyin" else None)
    def test_enabled_keeps_xiaohongshu_on_native_path(self, _wv2):
        # 小红书是外部客户端 CDP 托管（EvaEndpoint，无 .view），绝不走 WebView2。
        stub, browser = self._build("xiaohongshu")
        self.assertIsInstance(browser, _FakeNativeBrowser)
        self.assertEqual(_FakeWebView2Browser.instances, [])
        self.assertEqual(stub.registered_sids, [])


class WebView2BrowserContractTests(unittest.TestCase):
    """WebView2Browser 必须实现上层经 ensure_session_browser 消费的契约面。"""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["webview2-migration-tests"])

    def test_contract_signals_and_methods_present(self):
        from ui.webview2_browser import WebView2Browser

        for signal in ("page_state", "location_observed", "avatar_ready",
                       "shop_name_ready", "page_title", "page_zoom_changed"):
            self.assertTrue(hasattr(WebView2Browser, signal), signal)

        for method in ("open", "login", "open_workbench", "return_to_entry",
                       "reload", "selected_text", "run_page_script", "suspend",
                       "resume", "dispose", "set_page_zoom", "remeasure_page_zoom",
                       "page_zoom_mode", "page_zoom_factor"):
            self.assertTrue(callable(getattr(WebView2Browser, method, None)), method)

    def test_duck_typed_page_and_profile_adapters(self):
        from ui.webview2_browser import WebView2Profile

        profile = WebView2Profile({"profile_dir": "/tmp/p"})
        # profile.persistentStoragePath() 必须返回 session["profile_dir"]，供
        # _physical_owned 的目录一致性校验使用（WebView2 真实目录用 _wv2 隔离）。
        self.assertEqual(profile.persistentStoragePath(), "/tmp/p")


class _FakeHostClient:
    """替身 WebView2HostClient：不 spawn .NET host，只回放协议事件。"""

    def __init__(self, url, profile_dir, cdp_port, title=None, timeout=60.0):
        self.url = url
        self.profile_dir = profile_dir
        self.cdp_port = cdp_port
        self.events = []
        self.nav_calls = []
        self.eval_calls = []
        self.shutdown_called = False
        self._lock = threading.Lock()

    def wait_ready(self, timeout=None):
        return {"type": "ready"}

    def drain_events(self):
        with self._lock:
            events, self.events = self.events, []
        return events

    def call(self, cmd, timeout=None, **kwargs):
        if cmd == "target":
            return {"target": {"id": "TEST_TARGET"}}
        if cmd == "navigate":
            self.nav_calls.append(kwargs.get("url"))
        if cmd == "shutdown":
            self.shutdown_called = True
        return {"ok": True, "result": None}

    def eval_js(self, js, timeout=None):
        self.eval_calls.append(js)
        return {"ok": True}

    def shutdown(self, timeout=20.0):
        self.shutdown_called = True
        return 0


class WebView2BrowserWrapperSmokeTests(unittest.TestCase):
    """WebView2Browser 包装层冒烟（fake host，不启动真实 .NET / WebView2）。

    验证核心未验证部分：后台 worker 线程 + 结果队列 + GUI 定时器投递 + host 事件
    → Qt 信号映射（navigation → location_observed / page_state）。这是 stage 3
    适配层在真实 host 之前必须成立的链路。
    """

    DOUYIN_SESSION = {
        "session_id": "s_douyin_smoke",
        "platform": "douyin",
        "display_name": "冒烟店",
        "shop_id": "shop-smoke",
        "entry_url": "https://im.jinritemai.com/pc_seller_v2/main/workspace",
        "login_url": "https://fxg.jinritemai.com/login/common",
    }

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["webview2-migration-tests"])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.session = dict(self.DOUYIN_SESSION)
        self.session["profile_dir"] = os.path.join(self.tmp.name, "profile")

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def _pump(seconds=0.4):
        deadline = time.time() + seconds
        while time.time() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)

    @patch("ui.webview2_browser.WebView2HostClient", _FakeHostClient)
    def test_navigation_event_maps_to_signals_and_run_page_script_evaluates(self):
        from ui.webview2_browser import WebView2Browser

        captured = {"locations": [], "states": [], "titles": [], "eval": []}
        browser = WebView2Browser(self.session)
        try:
            browser.location_observed.connect(lambda u: captured["locations"].append(u))
            browser.page_state.connect(lambda k, t: captured["states"].append((k, t)))
            browser.page_title.connect(lambda t: captured["titles"].append(t))
            self._pump(0.3)  # worker 处理 wait_ready / refresh_target

            client = browser._client
            self.assertIsInstance(client, _FakeHostClient)
            self.assertFalse(client.shutdown_called)

            # 回放一次真实登录页导航事件，验证 worker → GUI 信号链路。
            client.events.append({"type": "event", "evt": "navigation",
                                  "url": self.session["login_url"], "success": True})
            client.events.append({"type": "event", "evt": "title_changed",
                                  "title": "抖店登录"})
            self._pump(0.4)

            self.assertIn(self.session["login_url"], captured["locations"])
            self.assertTrue(any(c[0] == "ready" for c in captured["states"]), captured["states"])
            self.assertIn("抖店登录", captured["titles"])

            # run_page_script → _run_java_script → host eval 异步回调。
            browser._page_loading = False
            browser.run_page_script("1 + 1", lambda v: captured["eval"].append(v))
            self._pump(0.4)
            self.assertTrue(client.eval_calls, "eval 未到达 host")
        finally:
            browser.dispose()
            self._pump(0.2)

    @patch("ui.webview2_browser.WebView2HostClient", _FakeHostClient)
    def test_dispose_shuts_down_host_gracefully(self):
        from ui.webview2_browser import WebView2Browser

        browser = WebView2Browser(self.session)
        self._pump(0.2)
        client = browser._client
        browser.dispose()
        self.assertTrue(client.shutdown_called)


if __name__ == "__main__":
    unittest.main()
