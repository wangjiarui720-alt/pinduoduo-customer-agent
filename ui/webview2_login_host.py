"""阶段 1：抖店 WebView2 登录宿主。

独立于 QtWebEngine 的登录页宿主。WebView2（Edge Chromium）能渲染扫码登录
二维码（QtWebEngine 在 --disable-gpu + WebGL 禁用下无法渲染），扫码登录成功后
导出抖店 Cookie，供阶段 2 回灌 QtWebEngine profile 复用登录态。本模块只做
「登录 + 导出」，不动聊天自动化。
"""
from __future__ import annotations

import os
import socket

from core.reception_routes import reception_page_kind
from ui.webview2_host_client import WebView2HostClient

DOUYIN_LOGIN_URL = "https://fxg.jinritemai.com/login/common"
DOUYIN_ENTRY_URL = "https://im.jinritemai.com/pc_seller_v2/main/workspace"
# Cookie 导出覆盖登录域、根域、工作台域（含 .jinritemai.com 父域 Cookie）。
DOUYIN_COOKIE_URIS = (
    "https://fxg.jinritemai.com/",
    "https://jinritemai.com/",
    "https://im.jinritemai.com/",
)


def _free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def webview2_profile_dir(session):
    """WebView2 与 QtWebEngine 的 profile 存储格式不同，需独立目录。

    QtWebEngine profile 目录（session["profile_dir"]）是 Qt 私有格式；
    WebView2 用 Chromium 标准 user-data-dir。二者绝不能共用同一目录，
    否则会互相污染/损坏。用 `_wv2` 后缀隔离。
    """
    base = str(session.get("profile_dir") or "")
    return base + "_wv2" if base else ""


class WebView2LoginHost:
    """驱动一个 WebView2 host 完成抖店登录 + Cookie 导出。"""

    def __init__(self, session, *, cdp_port=None, exe=None, timeout=60.0):
        self.session = dict(session)
        if str(self.session.get("platform") or "") != "douyin":
            raise ValueError("webview2_login_host_douyin_only")
        self.login_url = str(self.session.get("login_url") or DOUYIN_LOGIN_URL)
        self.entry_url = str(self.session.get("entry_url") or DOUYIN_ENTRY_URL)
        # reception_page_kind 依据 session["login_url"] 判登录页；确保一致。
        self.session["login_url"] = self.login_url
        self.session["entry_url"] = self.entry_url
        self.profile_dir = webview2_profile_dir(self.session)
        os.makedirs(self.profile_dir, exist_ok=True)
        if cdp_port is None:
            cdp_port = _free_port()
        self.client = WebView2HostClient(
            self.login_url, self.profile_dir, cdp_port, exe=exe, timeout=timeout)
        self._current_url = ""
        self._route = "other"

    # -- lifecycle ----------------------------------------------------------
    def wait_ready(self, timeout=None):
        return self.client.wait_ready(timeout=timeout)

    def close(self):
        return self.client.shutdown()

    # -- route / login detection -------------------------------------------
    def current_route(self, url=None):
        return reception_page_kind(self.session, url or self._current_url)

    def poll_navigation(self):
        """消费导航事件，更新当前 URL 与路由；返回最新路由。"""
        for event in self.client.navigation_events():
            url = event.get("url")
            if url:
                self._current_url = url
                self._route = reception_page_kind(self.session, url)
        return self._route

    @property
    def route(self):
        return self._route

    def is_logged_in(self):
        """登录成功判据：路由离开 login，进入 merchant 或 chat_url。"""
        return self._route in ("merchant", "chat_url")

    # -- cookie export ------------------------------------------------------
    def export_cookies(self):
        return self.client.get_cookies_multi(DOUYIN_COOKIE_URIS)
