"""WebView2-backed browser duck-typed to :class:`ui.platform_browser.PlatformBrowser`.

阶段 3/4：把抖店(douyin)店铺的内嵌页面从 QtWebEngine 换成原生 WebView2 host
进程（Edge Chromium），解决 QtWebEngine 在 --disable-gpu + WebGL 禁用下无法渲染
扫码登录二维码的问题（OneDesk 用同内核能正常出码）。

设计（与 OneDesk 对齐，见记忆 e549f92c）：
  * 每个店铺一个独立 .NET WebView2 host 进程（``temp/webview2_host``），由
    :class:`ui.webview2_host_client.WebView2HostClient` 经 JSON-lines stdio 驱动；
  * host 用 ``--remote-debugging-port=<独立端口> --remote-allow-origins=*``
    暴露 CDP，**不加 --disable-gpu**（保 WebGL，否则二维码不渲染）、
    ``--no-proxy-server``（本机 127.0.0.1:7897 是死代理 Clash Verge）；
  * 本类是一个 QWidget（放进 ``QStackedWidget``），跨进程 host 窗口先独立顶层
    显示（OneDesk 同款独立窗口），后续可做 SetParent 嵌入。

鸭子类型契约（上层经 ``ensure_session_browser`` 消费）：
  * 信号：page_state / location_observed / avatar_ready / shop_name_ready /
          page_title / page_zoom_changed（至少 page_state/avatar_ready/page_title
          必须真实可 emit）；
  * 属性：session(dict, 可变) / view / profile / _disposed / _page_loading /
          _suspended / _popup_pages / current_route_kind / _zoom_generation；
  * 方法：open / login / open_workbench / return_to_entry /
          advance_loading_workbench / reload / selected_text / adopt_chat_url /
          run_page_script / suspend / resume / dispose / set_page_zoom /
          remeasure_page_zoom / page_zoom_mode / page_zoom_factor。

关键语义对齐：
  * ``page.runJavaScript(script, callback)`` 是**异步**的（QtWebEngine 语义）：
    后台线程执行阻塞的 host eval，结果经 QTimer 投递回 GUI 线程调用 callback。
  * ``view.page()`` / ``browser.profile`` 必须是稳定对象引用（CDP transport 的
    ``_physical_owned`` 每次校验 ``view.page() is item.page``、``profile is
    item.profile``）；因此 page/profile 在构造时创建一次、全程复用。
  * ``profile.persistentStoragePath()`` 必须返回 ``session["profile_dir"]``（用于
    目录一致性校验），而 WebView2 真实数据目录用 ``profile_dir + "_wv2"`` 隔离
    （QtWebEngine 与 WebView2 的 profile 格式不同，绝不共用）。
  * ``page.devToolsId()`` 返回 WebView2 的 CDP target id（UUID，符合
    ``validate_owned_endpoint`` 的 ``[A-Za-z0-9_-]{1,256}``）；``page.devtools_port()``
    返回独立 CDP 端口，供 observer 生成 ``ws://127.0.0.1:{port}/devtools/page/{id}``。
"""
from __future__ import annotations

import json
import os
import queue
import socket
import threading
import time

from PyQt6.QtCore import QObject, Qt, QTimer, QUrl, pyqtSignal
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QLabel

from core.reception_routes import (
    ReceptionHandoff,
    reception_page_kind,
    reception_page_message,
)
from ui.platform_browser import initial_reception_url
from ui.webview2_host_client import WebView2HostClient
from ui.webview2_login_host import DOUYIN_LOGIN_URL, webview2_profile_dir

# 开关：VUTIDE_WEBVIEW2_ENABLED=1 时抖店店用 WebView2（否则回退 QtWebEngine）。
# 分发逻辑在 ui.reception_store_cdp_transport._create_browser，这里只读取判定。
_WEBVIEW2_ENABLED = os.environ.get("VUTIDE_WEBVIEW2_ENABLED", "0").strip().lower() in {
    "1", "true", "yes", "on",
}


def webview2_enabled() -> bool:
    return _WEBVIEW2_ENABLED


# 已切 WebView2 内核的内嵌页平台白名单。douyin 已端到端验证（登录二维码 + CDP
# 数据面）；pinduoduo/kuaishou/weixin_store 的消息扫描走 OwnedNativeStoreSource
# 的 runJavaScript 读者 JS，WebView2Page.runJavaScript 已 duck-type 成异步回调
# 语义，但整条链路尚未逐平台端到端实测。默认只切 douyin（安全），逐平台验证后
# 再扩：VUTIDE_WEBVIEW2_PLATFORMS=douyin,pinduoduo,kuaishou,weixin_store。
# 小红书是外部客户端 CDP 托管（EvaEndpoint，无 .view），永不在白名单。
_WEBVIEW2_PLATFORMS = tuple(
    p.strip() for p in os.environ.get("VUTIDE_WEBVIEW2_PLATFORMS", "douyin").split(",")
    if p.strip())


def webview2_platform_active(platform):
    return str(platform or "") in _WEBVIEW2_PLATFORMS


def webview2_browser_class_for(session):
    """白名单平台且开关开启 → WebView2Browser，否则 None（回退 QtWebEngine）。

    供两个 browser factory 注入点复用：ui.native_reception.open_session（生产
    内嵌页浏览器创建处，OwnedNativeStoreSource 经它跑读者 JS）与
    ui.reception_store_cdp_transport._create_browser（可选 CDP transport 路径）。
    """
    if not webview2_enabled():
        return None
    if not webview2_platform_active((session or {}).get("platform")):
        return None
    return WebView2Browser


def _free_port() -> int:
    sock = socket.socket()
    try:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]
    finally:
        sock.close()


# host 启动重试上限：多店并发启动时 WebView2 环境初始化可能因资源竞争抛
# 0x8007139F（ERROR_GROUP_NOT_AVAILABLE，组或资源状态不正确），属瞬态失败。
_HOST_START_ATTEMPTS = 3


def _retryable_host_error(exc):
    """判定 host 启动失败是否值得重试（瞬态资源竞争/超时/致命启动错误）。"""
    text = str(exc)
    return ("0x8007139F" in text
            or "webview2_host_fatal" in text
            or "webview2_host_timeout" in text
            or "webview2_host_closed" in text)


class WebView2Profile:
    """profile 适配对象：目录一致性校验返回 session["profile_dir"]。"""

    def __init__(self, session):
        self._session = dict(session)

    def persistentStoragePath(self):
        return str(self._session.get("profile_dir") or "")

    def __repr__(self):
        return "WebView2Profile(session=%r)" % self._session.get("session_id")


class WebView2Page:
    """page 适配对象：稳定引用，提供 runJavaScript/devToolsId/profile/url。"""

    def __init__(self, browser):
        self._browser = browser

    def profile(self):
        return self._browser.profile

    def url(self):
        return QUrl(self._browser._current_url)

    def requestedUrl(self):
        return QUrl(self._browser._current_url)

    def title(self):
        return self._browser._current_title

    def devToolsId(self):
        return self._browser._target_id or ""

    def devtools_port(self):
        """WebView2 独立 CDP 端口（observer 用它覆盖 config.port）。"""
        return self._browser._cdp_port

    def runJavaScript(self, script, callback=None):
        return self._browser._run_java_script(script, callback)

    def setLifecycleState(self, state):
        # WebView2 无 Qt 的 Frozen/Discarded 生命周期语义；suspend/resume 由
        # browser 层维护 _suspended 标志，这里 no-op 保持鸭子类型兼容。
        return None

    def setVisible(self, visible):
        return self._browser._set_page_visible(visible)

    def send_enter(self):
        """pdd 原生回车键委托：经 CDP Input.dispatchKeyEvent 注入。"""
        return self._browser.send_enter()


class WebView2View(QObject):
    """view 适配对象：page()/url()/load()/loadStarted 信号/hasFocus()。"""

    loadStarted = pyqtSignal()

    def __init__(self, browser):
        super().__init__(browser)
        self._browser = browser

    def page(self):
        return self._browser._page

    def url(self):
        return QUrl(self._browser._current_url)

    def load(self, url):
        target = url.toString() if hasattr(url, "toString") else str(url)
        self._browser._navigate(target)

    def reload(self):
        self._browser._navigate(self._browser._current_url or self._browser._initial_url)

    def setVisible(self, visible):
        self._browser._set_view_visible(visible)

    def hasFocus(self):
        return self._browser.hasFocus()

    def setZoomFactor(self, factor):
        return None

    def zoomFactor(self):
        return 1.0

    def selectedText(self):
        return ""

    def stop(self):
        return None


class WebView2Browser(QWidget):
    page_state = pyqtSignal(str, str)
    location_observed = pyqtSignal(str)
    avatar_ready = pyqtSignal(str, str)
    shop_name_ready = pyqtSignal(str, str)
    page_title = pyqtSignal(str)
    page_zoom_changed = pyqtSignal(float)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = dict(session)
        self._disposed = False
        self._page_loading = False
        self._suspended = False
        self._suspended_url = None
        self._popup_pages = {}
        self.current_route_kind = "other"
        self._zoom_generation = 0
        self._zoom_mode = None
        self._zoom_factor = 1.0
        self._avatar_guard_factory = None
        self._avatar_page_epoch = 0

        self._initial_url = initial_reception_url(self.session)
        self._current_url = ""
        self._current_title = ""
        self._target_id = ""
        self._cdp_port = _free_port()
        self._handoff = ReceptionHandoff(self.session)

        self.profile = WebView2Profile(self.session)
        self._page = WebView2Page(self)
        self.view = WebView2View(self)

        # 占位 UI：host 窗口嵌入成功前先显示占位提示，嵌入后替换为真正窗口。
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._placeholder = QLabel(
            "WebView2 窗口加载中…\n"
            "（登录/接待页即将嵌入本面板）", self)
        self._placeholder.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._container = None  # createWindowContainer 结果，嵌入成功后非 None
        self._layout.addWidget(self._placeholder)

        # host 通信：单一后台工作线程 + 结果队列 + GUI 轮询投递。
        self._pending = queue.Queue()   # (kind, payload)
        self._done = queue.Queue()      # (kind, payload, error)
        self._callbacks = {}            # req_id -> callback
        self._next_req = 0
        self._client = None
        self._host_attempts = 0
        self._cdp_ws = None            # 懒建立的 CDP ws（键盘注入用）
        self._worker = threading.Thread(target=self._worker_loop, daemon=True)
        self._closed = False

        self._result_timer = QTimer(self)
        self._result_timer.setInterval(10)
        self._result_timer.timeout.connect(self._drain_results)

        try:
            self._start_host()
        except Exception as exc:
            # host 进程未拉起：标记关闭态，确保后续 open/login/dispose 全部 no-op，
            # 且 worker 若已启动也能及时退出；再上抛 error 状态给上层判停。
            self._closed = True
            self._disposed = True
            self.page_state.emit("error", "WebView2 启动失败：%s" % exc)
            return
        self._result_timer.start()

    # ------------------------------------------------------------------
    # host 生命周期
    # ------------------------------------------------------------------
    def _start_host(self):
        profile_dir = webview2_profile_dir(self.session)
        if not profile_dir:
            profile_dir = os.path.join(
                self.session.get("profile_dir") or os.environ.get("TEMP", "."), "_wv2")
        os.makedirs(profile_dir, exist_ok=True)
        self._profile_dir = profile_dir
        self._spawn_client()
        self._worker.start()
        self._pending.put(("wait_ready", None))
        self._pending.put(("refresh_target", None))

    def _spawn_client(self):
        # 窗口标题带上店铺显示名 + shop_id，让 10 个独立窗口能区分开，
        # 避免登录时错号（此前标题全同导致用户登录到错误账号）。
        name = str(self.session.get("display_name") or "")
        sid = str(self.session.get("shop_id") or self.session.get("session_id") or "")
        title = f"{name}（{sid}）" if name and sid else (name or sid or "")
        self._client = WebView2HostClient(
            self._initial_url or DOUYIN_LOGIN_URL,
            self._profile_dir,
            self._cdp_port,
            title=title,
            timeout=60.0,
        )

    def _respawn_client(self):
        """关闭失败的 host 进程，退避后重新拉起（0x8007139F 瞬态资源竞争重试）。"""
        if self._client is not None:
            try:
                self._client.shutdown(timeout=3)
            except Exception:
                pass
        # 退避：让其它并发 host 先完成 WebView2 环境初始化，降低再次竞争。
        time.sleep(3.0 * self._host_attempts)
        self._spawn_client()

    def _worker_loop(self):
        """唯一后台线程：串行处理命令 + 消费 host 事件，投递到 _done。"""
        while not self._closed:
            try:
                kind, payload = self._pending.get(timeout=0.1)
            except queue.Empty:
                self._drain_host_events()
                continue
            if self._closed:
                break
            try:
                if kind == "wait_ready":
                    self._client.wait_ready()
                    self._done.put(("ready", None, None))
                elif kind == "refresh_target":
                    self._done.put(("target", self._fetch_target(), None))
                elif kind == "eval":
                    result = self._client.eval_js(payload["js"])
                    self._done.put(("eval_result", payload["req_id"], result))
                elif kind == "navigate":
                    self._client.call("navigate", url=payload)
                elif kind == "send_enter":
                    ok = self._send_enter_cdp()
                    payload["result"]["ok"] = ok
                    payload["event"].set()
                elif kind == "get_hwnd":
                    self._done.put(("hwnd", self._client.get_hwnd(), None))
                elif kind == "shutdown":
                    self._client.shutdown(timeout=5)
                    break
            except Exception as exc:
                # 多店并发启动时 host 可能因资源竞争抛 0x8007139F（瞬态），
                # 重试通常能成功——退避后重新拉起，而不是直接判停。
                retried = False
                if (kind == "wait_ready" and self._host_attempts < _HOST_START_ATTEMPTS
                        and _retryable_host_error(exc)):
                    self._host_attempts += 1
                    self._respawn_client()
                    self._pending.put(("wait_ready", None))
                    retried = True
                if not retried:
                    if kind == "eval":
                        self._done.put(("eval_result", payload["req_id"], None))
                    elif kind == "refresh_target":
                        self._done.put(("target", None, None))
                    elif kind == "wait_ready":
                        self._done.put(("ready", None, str(exc)))
            self._drain_host_events()

    def _fetch_target(self):
        try:
            reply = self._client.call("target")
            target = reply.get("target")
            if isinstance(target, dict) and target.get("id"):
                return target["id"]
        except Exception:
            pass
        return None

    def _ensure_cdp_ws(self):
        """懒建立一个到本 host CDP 的 ws（仅用于 Input 键盘注入）。"""
        if self._cdp_ws is not None:
            return self._cdp_ws
        try:
            from websocket import create_connection
            reply = self._client.call("target", timeout=5)
            target = reply.get("target")
            if not isinstance(target, dict) or not target.get("webSocketDebuggerUrl"):
                return None
            self._cdp_ws = create_connection(
                target["webSocketDebuggerUrl"], timeout=10, suppress_origin=True)
            return self._cdp_ws
        except Exception:
            return None

    def _send_enter_cdp(self):
        """CDP Input.dispatchKeyEvent 注入原生回车（替代 Qt focusProxy 回车）。"""
        try:
            ws = self._ensure_cdp_ws()
            if ws is None:
                return False
            for typ, text in (("keyDown", "\r"), ("keyUp", "")):
                ws.send(json.dumps({
                    "id": 1, "method": "Input.dispatchKeyEvent",
                    "params": {"type": typ, "key": "Enter", "code": "Enter",
                               "windowsVirtualKeyCode": 13, "nativeVirtualKeyCode": 13,
                               "text": text}}))
                ws.recv()
            return True
        except Exception:
            self._cdp_ws = None
            return False

    def send_enter(self):
        """pdd 发送的原生回车键入口（GUI 线程，同步等待后台注入）。"""
        if self._disposed or self._client is None:
            return False
        event = threading.Event()
        result = {"ok": False}
        self._pending.put(("send_enter", {"event": event, "result": result}))
        event.wait(timeout=5.0)
        return result["ok"]

    def _drain_host_events(self):
        """后台线程内消费 host 事件，投递到 GUI。"""
        try:
            events = self._client.drain_events()
        except Exception:
            return
        for event in events:
            if isinstance(event, dict) and event.get("type") == "event":
                self._done.put(("host_event", event, None))

    # ------------------------------------------------------------------
    # GUI 侧结果投递
    # ------------------------------------------------------------------
    def _drain_results(self):
        if self._disposed:
            return
        while True:
            try:
                kind, payload, value = self._done.get_nowait()
            except queue.Empty:
                break
            try:
                if kind == "host_event":
                    self._on_host_event(payload)
                elif kind == "ready":
                    # wait_ready 失败时 value 为错误串（host 未就绪/运行时缺失），
                    # 必须显式上抛为 error 状态，而不是静默吞掉后继续刷 target——
                    # 否则浏览器看似"活着"、host 实际已死，店铺卡在无响应。
                    if value:
                        self.page_state.emit("error", "WebView2 启动失败：%s" % value)
                    else:
                        self._refresh_target()
                        # host 就绪后取 HWND 做窗口嵌入（去掉独立弹窗）。
                        self._pending.put(("get_hwnd", None))
                elif kind == "target":
                    if isinstance(payload, str) and payload:
                        self._target_id = payload
                elif kind == "hwnd":
                    if payload:
                        self._embed_window(payload)
                elif kind == "eval_result":
                    req_id = payload
                    cb = self._callbacks.pop(req_id, None)
                    if cb is not None:
                        cb(value)
            except Exception:
                # 单个消息处理失败不得中断整个 drain（否则 target/eval 结果
                # 会因一个事件异常而全部丢失）。
                pass

    def _refresh_target(self):
        self._pending.put(("refresh_target", None))

    def _embed_window(self, hwnd):
        """把 host 顶层窗口嵌入本 QWidget（去掉独立弹窗，SetParent 跨进程嵌入）。

        嵌入失败不阻断：保持独立窗口 + 占位提示，CDP 自动回复链路照常工作。
        """
        if self._disposed or self._container is not None or not hwnd:
            return
        try:
            # WinForms form 默认带标题栏/边框，嵌入前用 Win32 去掉。
            import ctypes
            user32 = ctypes.windll.user32
            _hwnd = int(hwnd)
            style = user32.GetWindowLongW(_hwnd, -16)  # GWL_STYLE
            user32.SetWindowLongW(_hwnd, -16, style & ~(0x00C00000 | 0x00040000))
            user32.SetWindowPos(_hwnd, 0, 0, 0, 0, 0,
                                0x0020 | 0x0002 | 0x0001 | 0x0004)
            from PyQt6.QtGui import QWindow
            window = QWindow.fromWinId(_hwnd)
            container = QWidget.createWindowContainer(window, self)
            container.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
            self._layout.removeWidget(self._placeholder)
            self._placeholder.hide()
            self._layout.addWidget(container)
            self._container = container
        except Exception:
            pass

    def _run_java_script(self, script, callback=None):
        if self._disposed or self._client is None:
            if callback is not None:
                callback(None)
            return None
        self._next_req += 1
        req_id = self._next_req
        if callback is not None:
            self._callbacks[req_id] = callback
        self._pending.put(("eval", {"req_id": req_id, "js": script}))
        return None

    # ------------------------------------------------------------------
    # host 事件 → Qt 信号映射
    # ------------------------------------------------------------------
    def _on_host_event(self, event):
        if self._disposed:
            return
        evt = event.get("evt")
        url = event.get("url")
        if evt == "navigation_starting":
            self._page_loading = True
            self._avatar_page_epoch += 1
            self.view.loadStarted.emit()
            self.page_state.emit("loading", "正在加载平台页面…")
        elif evt == "navigation":
            self._page_loading = False
            self._on_url_changed(url or self._current_url)
            if not event.get("success", True):
                self.page_state.emit("error", "平台页面加载失败，请检查网络后刷新")
            else:
                self._schedule_shop_extraction()
        elif evt == "source_changed":
            self._on_url_changed(url or self._current_url)
        elif evt == "title_changed":
            self._current_title = event.get("title") or ""
            self.page_title.emit(self._current_title)

    def _on_url_changed(self, url):
        if not url:
            return
        self._current_url = url
        self.current_route_kind = reception_page_kind(self.session, url)
        self.location_observed.emit(url)
        self.page_state.emit(
            "loading" if self._page_loading else "ready",
            reception_page_message(self.session, url))
        self._refresh_target()
        self._maybe_handoff(url)

    def _maybe_handoff(self, url):
        operation = self._handoff.observe(url, allow_handoff=not self._page_loading)
        if operation:
            self.page_state.emit("loading", "店铺后台过渡页 · 正在尝试进入客服聊天页…")
            QTimer.singleShot(1200, lambda: self._finish_handoff(operation))

    def _finish_handoff(self, operation):
        if self._disposed:
            return
        target = self._handoff.claim(operation, self._current_url)
        if target:
            self._navigate(target)

    # ------------------------------------------------------------------
    # 店铺名/头像提取（对齐 PlatformBrowser 契约信号）
    # ------------------------------------------------------------------
    def _schedule_shop_extraction(self):
        """页面 ready 后延迟提取店铺名/头像；仅 H5 契约平台需要。"""
        platform = str(self.session.get("platform") or "")
        if platform in ("kuaishou", "weixin_store"):
            QTimer.singleShot(1500, self._extract_shop_name)

    def _extract_shop_name(self, attempt=0):
        """只读提取页面店铺名；rename 与否由 host 按占位名判定（备注优先）。

        与 PlatformBrowser._extract_shop_name 同源：快语店铺名=左下角
        [class*=UserInfoManage] 内 [class*=infoTop] 的**第一个非空子元素**文本，
        textContent 会把角色标签拼进店名，必须取子元素。微信小店选择器先按语义
        class 兜底，待登录实测后收敛。
        """
        if self._disposed or self._page_loading or not hasattr(self, "session"):
            return
        script = """(()=>{
            const el = document.querySelector(
                '[class*="UserInfoManage"] [class*="infoTop"],' +
                '[class*="shopName"],[class*="shop-name"]');
            if (!el) return '';
            for (const child of el.children) {
                const t = (child.textContent || '').trim();
                if (t) return t.slice(0, 80);
            }
            return (el.textContent || '').trim().slice(0, 80);
        })()"""

        def done(raw):
            name = str(raw or "").strip()
            if not name or len(name) < 2:
                if attempt < 3 and not self._disposed:
                    QTimer.singleShot(2500 * (attempt + 1),
                                      lambda: self._extract_shop_name(attempt + 1))
                return
            sid = str(self.session.get("session_id") or "")
            if sid:
                self.shop_name_ready.emit(sid, name)

        self._run_java_script(script, done)

    # ------------------------------------------------------------------
    # 导航
    # ------------------------------------------------------------------
    def _navigate(self, url):
        if self._disposed or self._client is None:
            return
        self._pending.put(("navigate", url))

    # ------------------------------------------------------------------
    # PlatformBrowser 接口
    # ------------------------------------------------------------------
    def open(self):
        if self._disposed or self._client is None:
            return
        if not self._current_url:
            self._navigate(self._initial_url or self.session.get("entry_url") or "")

    def login(self):
        if self._disposed or self._client is None:
            return
        self._handoff.reset()
        self._navigate(self.session.get("login_url") or DOUYIN_LOGIN_URL)

    def open_workbench(self):
        if self._disposed or self._client is None:
            return
        self._handoff.reset()
        entry = self.session.get("entry_url") or ""
        if entry:
            self._navigate(entry)

    def return_to_entry(self):
        if self._disposed:
            return False
        target = str((self.session or {}).get("entry_url") or "")
        if not target:
            return False
        self._navigate(target)
        return True

    def advance_loading_workbench(self):
        return False

    def release_initial_open(self):
        # 独立窗口模式下无 preload 延迟导航语义；返回 False 保持鸭子类型兼容。
        return False

    def reload(self):
        if self._disposed or self._client is None:
            return
        self._navigate(self._current_url or self._initial_url)

    def selected_text(self):
        return ""

    def adopt_chat_url(self, url):
        if type(url) is not str or (url and not url.startswith("https://")):
            return False
        self.session["custom_chat_url"] = url
        self.session["entry_url"] = url or self.session.get("entry_url") or ""
        self.current_route_kind = reception_page_kind(self.session, self.session["entry_url"])
        return True

    def run_page_script(self, script, callback=None):
        if self._disposed or self._page_loading:
            return False
        self._run_java_script(script, callback if callback is not None else (lambda _raw: None))
        return True

    def suspend(self):
        if self._disposed:
            return
        self._suspended_url = self._current_url or self._initial_url
        self._set_view_visible(False)
        self._suspended = True

    def resume(self):
        if self._disposed:
            return
        self._set_view_visible(True)
        if not self._current_url:
            self._navigate(self._suspended_url or self._initial_url)
        self._suspended = False

    def set_page_zoom(self, mode):
        return True

    def remeasure_page_zoom(self):
        return True

    def page_zoom_mode(self):
        return self._zoom_mode

    def page_zoom_factor(self):
        return self._zoom_factor

    def _set_page_visible(self, visible):
        return None

    def _set_view_visible(self, visible):
        # 嵌入模式下切换容器显隐；未嵌入（独立窗口模式）时 host 窗口常驻。
        if self._container is not None:
            self._container.setVisible(bool(visible))
        return None

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        self._closed = True
        self._result_timer.stop()
        if self._cdp_ws is not None:
            try:
                self._cdp_ws.close()
            except Exception:
                pass
            self._cdp_ws = None
        if self._client is not None:
            try:
                self._client.shutdown(timeout=5)
            except Exception:
                pass
        self._callbacks.clear()
