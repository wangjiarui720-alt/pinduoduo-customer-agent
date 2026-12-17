"""A platform's real top-level webpage in an isolated persistent browser.

No iframe, copied DOM, platform cards, message sender, or CDP discovery. The
platform owns login, conversations, uploads, orders, and work-order UI.
"""
from pathlib import Path
import math
import time
from PyQt6.QtCore import QEvent, QUrl, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QWidget, QVBoxLayout, QDialog, QFileDialog, QApplication
from core.reception_routes import ReceptionHandoff, reception_page_kind, reception_page_message


# 指纹护盾：在页面文档创建前注入，伪装成真实 Chrome，规避字节 msToken
# 风控 SDK（mssdk.bytedance.com）对 QtWebEngine 内嵌浏览器的「非真实浏览器」
# 判定。真实 Chrome 有 PDF 插件、有 WebGL；QtWebEngine 默认 plugins 为空、
# --disable-gpu 下 WebGL 为 null，二维码登录会被风控拦下。
_FINGERPRINT_SHIELD_JS = r"""
(function () {
    try {
        var makeArray = function (arr) {
            arr.item = function (i) { return this[i] || null; };
            arr.namedItem = function (n) {
                for (var i = 0; i < this.length; i++) {
                    if (this[i] && this[i].name === n) return this[i];
                }
                return null;
            };
            return arr;
        };
        var pdfType = function (suffix, desc) {
            return { type: 'application/pdf', suffixes: suffix, description: desc };
        };
        var plugins = makeArray([
            { name: 'PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '',
              length: 2, 0: pdfType('pdf', 'Portable Document Format'), 1: pdfType('pdf', 'Portable Document Format') },
            { name: 'Chrome PDF Viewer', filename: 'internal-pdf-viewer', description: '',
              length: 1, 0: pdfType('pdf', '') },
            { name: 'Chromium PDF Viewer', filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '',
              length: 1, 0: pdfType('pdf', '') }
        ]);
        var mimeTypes = makeArray([
            { type: 'application/pdf', suffixes: 'pdf', description: 'Portable Document Format' },
            { type: 'text/pdf', suffixes: 'pdf', description: 'Portable Document Format' }
        ]);
        Object.defineProperty(navigator, 'plugins', { get: function () { return plugins; }, configurable: true });
        Object.defineProperty(navigator, 'mimeTypes', { get: function () { return mimeTypes; }, configurable: true });
    } catch (e) {}
})();
"""


def _resolve_login(session):
    """解出扫码登录页：以平台定义为准，其次会话值，最后回落到入口。

    平台定义（core.embedded_sessions.PLATFORMS）是登录页的权威来源——历史
    会话里可能残留旧值（如快手把 login.kwaixiaodian.com 的开店注册页当登录页）。
    """
    try:
        from core.embedded_sessions import PLATFORMS
        platform = (session or {}).get("platform")
        defined = str((PLATFORMS.get(platform) or {}).get("login_url") or "")
    except Exception:
        defined = ""
    return defined or str((session or {}).get("login_url") or "") or _resolve_entry(session)


def _resolve_entry(session):
    """解出会话的入口地址，会话值为空时回落到平台定义。

    实测（2026-11-21）：快手/视频号等历史会话的 `entry_url` 是空的，直接取
    `session["entry_url"]` 会把 None/空串丢给 QUrl，页面就停在原处（快手表现
    为一直停在「开店引导页」，用户必须自己点后台再点客服）。平台定义
    （core.embedded_sessions.PLATFORMS）才是入口的权威来源。
    写成模块级函数是为了兼容既有测试里的鸭子类型 session（SimpleNamespace）。
    """
    try:
        custom = str((session or {}).get("custom_chat_url") or "")
        entry = str((session or {}).get("entry_url") or "")
        platform = (session or {}).get("platform")
    except Exception:
        return ""
    # 优先级：用户记住的客服页 > 平台定义的接待页 > 会话里的历史值。
    # 平台定义是「固定入口」的权威来源（视频号 /shop/kf、快手快语工作台），
    # 会话里残留的旧值（后台首页、开店页）不得覆盖它。
    if custom:
        return custom
    try:
        from core.embedded_sessions import PLATFORMS
        defined = str((PLATFORMS.get(platform) or {}).get("entry_url") or "")
    except Exception:
        defined = ""
    return defined or entry


_PAGE_WIDTH_SCRIPT = """(()=>{try{const root=document.documentElement;
if(!root)return null;const body=document.body;
let width=Math.max(root.scrollWidth,body?body.scrollWidth:0),current=body;
const fullViewport=node=>{const css=getComputedStyle(node),box=node.getBoundingClientRect();
return node.getClientRects().length>0&&css.display!=="none"&&
css.visibility!=="hidden"&&css.visibility!=="collapse"&&
css.position!=="fixed"&&css.position!=="absolute"&&
Math.abs(box.left)<=2&&Math.abs(box.top)<=2&&
Math.abs(box.width-root.clientWidth)<=2&&Math.abs(box.height-window.innerHeight)<=2;};
// Only follow an unambiguous full-viewport shell. Its own overflow can be
// hidden by html/body; columns, message lists and card contents stay unvisited.
for(let depth=0;current&&depth<8;depth++){
const children=current.children;if(children.length>64)break;
let next=null,ambiguous=false;
for(let index=0;index<children.length;index++)if(fullViewport(children[index])){
if(next){ambiguous=true;break;}next=children[index];}
if(ambiguous||!next)break;
if(Number.isFinite(next.scrollWidth))width=Math.max(width,next.scrollWidth);
current=next;}
return {scroll_width:width,
client_width:root.clientWidth,inner_width:window.innerWidth};}catch(_){return null;}})()"""
_ZOOM_EPSILON = 0.001
_DOUYIN_RENDERED_LOGIN = r"""(() => {
    if (location.origin !== "https://fxg.jinritemai.com" ||
        location.pathname.replace(/\/$/, "") !== "/login/common" ||
        document.readyState === "loading") return false;
    const form = document.getElementById("ecomLoginForm");
    return !!form && form.isConnected && form.getClientRects().length > 0 &&
        getComputedStyle(form).visibility === "visible";
})()"""


def initial_reception_url(session):
    # Real PDD verification: an anonymous chat request redirects to login;
    # revisiting its login URL can remain there even with a reusable profile.
    # Start at chat so the platform decides whether authentication is needed.
    # Douyin instead leaves anonymous chat requests on an expired-session
    # shell, so it must start at its official login URL. Neither route nor
    # profile-directory presence certifies authentication.
    # A user-remembered panel (千牛/视频号) beats both: that is the only page
    # we know actually contains the chat workspace for those console-style
    # platforms, and the saved profile decides whether login is still needed.
    if session.get("custom_chat_url"):
        return session["custom_chat_url"]
    # 淘宝/天猫同拼多多：直接开聊天面板，未登录时由页面自己跳登录页，
    # 登录完成后才能回到聊天页；先开 login.taobao.com 会停在淘宝首页。
    if session.get("platform") == "pinduoduo":
        return session["entry_url"]
    # 淘宝/天猫的 H5 智能客服页在没有 Cookie 时只渲染空壳，也不会自己跳登录，
    # 所以必须先去 login.taobao.com 拿登录态；登录完成后由观察器自动拉回聊天页。
    return session.get("login_url") or session["entry_url"]


class PlatformBrowser(QWidget):
    page_state = pyqtSignal(str, str)
    # Synchronous, internal URL observation; never logged or exported.
    location_observed = pyqtSignal(str)
    avatar_ready = pyqtSignal(str, str)  # session_id, avatar_url
    # 2026-11-22 快手/视频号店铺名同步：页面店铺名提取结果由 host 决策
    # （占位名才 rename，用户备注优先）。
    shop_name_ready = pyqtSignal(str, str)  # session_id, shop_name
    page_title = pyqtSignal(str)
    page_zoom_changed = pyqtSignal(float)

    def __init__(self, session, parent=None):
        super().__init__(parent)
        from PyQt6.QtWebEngineCore import QWebEngineProfile, QWebEnginePage, QWebEngineSettings
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        if not QApplication.instance().arguments():
            # Chromium requires an argv[0]; an empty QApplication([]) test
            # harness causes a native fail-fast in Qt 6.9 on Windows.
            raise RuntimeError("接待内核需要有效的应用启动参数")
        self.session = dict(session)
        self._initial_url = initial_reception_url(session)
        self._popups = []
        self._popup_pages = {}
        self._popup_loading = {}
        self._popup_login_pages = set()
        self._disposed = False
        self._page_loading = False
        self._failed_login_load = None
        self._avatar_page_epoch = 0
        self.current_route_kind = "other"
        self._handoff = ReceptionHandoff(self.session)
        self.profile = QWebEngineProfile("reception-" + session["session_id"])
        self.profile.setPersistentStoragePath(session["profile_dir"])
        self.profile.setCachePath(session["cache_dir"])
        self.profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
        self.profile.setHttpAcceptLanguage("zh-CN,zh;q=0.9,en;q=0.8")
        # 默认 QtWebEngine UA 会被部分平台登录页识别为「不支持的浏览器」，
        # 导致扫码二维码的 JS 不执行、二维码一直加载不出来。改用 Chrome UA。
        self.profile.setHttpUserAgent(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36")
        self._install_fingerprint_shield()
        self.profile.downloadRequested.connect(self._download)
        owner = self

        class PlatformPage(QWebEnginePage):
            def createWindow(page, window_type):
                # Popup logins and order-detail windows retain this shop's profile.
                dialog = QDialog(owner.window())
                dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
                dialog.setWindowFlag(Qt.WindowType.Tool, True)  # 不显示在任务栏
                dialog.setWindowTitle("平台窗口 · " + session["display_name"])
                dialog.resize(1000, 740)
                layout = QVBoxLayout(dialog)
                layout.setContentsMargins(0, 0, 0, 0)
                view = QWebEngineView(dialog)
                popup_page = PlatformPage(owner.profile, view)
                view.setPage(popup_page)
                layout.addWidget(view)
                popup_page.windowCloseRequested.connect(dialog.close)
                owner._popups.append(dialog)
                owner._popup_pages[popup_page] = (dialog, view)
                owner._popup_loading[popup_page] = False
                owner._inherit_popup_login_intent(page, popup_page)
                view.loadStarted.connect(lambda: owner._popup_load_started(popup_page))
                view.loadFinished.connect(lambda ok: owner._popup_load_finished(popup_page, ok))
                popup_page.urlChanged.connect(lambda url: owner._popup_url_changed(popup_page, url))
                dialog.destroyed.connect(lambda: owner._forget_popup(dialog))
                dialog.show()
                return popup_page

            def acceptNavigationRequest(page, url, navigation_type, is_main_frame):
                if url.scheme().lower() in {"https", "http", "about", "blob", "data"}:
                    return True
                # External application schemes only follow the user's own link
                # action. Automatic redirects never launch a system application.
                if navigation_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
                    QDesktopServices.openUrl(url)
                return False

        self._PageClass = PlatformPage
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._suspended_url = None
        self._suspended = False
        self._setup_view()

    def _install_fingerprint_shield(self):
        """注入指纹护盾脚本：文档创建前伪装 navigator.plugins/mimeTypes。

        QtWebEngine 的 navigator.plugins 恒为空、软件渲染下 WebGL 为 null，
        字节 msToken 风控据此判「非真实浏览器」，抖店/飞鸽扫码登录二维码不生成。
        此处只补 plugins/mimeTypes（WebGL 由 app.py 的 --enable-unsafe-swiftshader
        提供软件上下文）。
        """
        try:
            from PyQt6.QtWebEngineCore import QWebEngineScript
            script = QWebEngineScript()
            script.setName("fingerprint-shield")
            script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
            script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            script.setRunsOnSubFrames(True)
            script.setSourceCode(_FINGERPRINT_SHIELD_JS)
            self.profile.scripts().insert(script)
        except Exception:
            pass

    def _setup_view(self):
        """创建 view/page（渲染壳），保留 self.profile（登录态）。resume 时复用。"""
        from PyQt6.QtWebEngineWidgets import QWebEngineView
        from PyQt6.QtWebEngineCore import QWebEngineSettings
        self.view = QWebEngineView(self)
        self._page = self._PageClass(self.profile, self.view)
        self.view.setPage(self._page)
        # 商业交付：普通机器（含无独显/低显存）也要跑得动。文本 DOM 完整可读，
        # 插件仍禁用（自动回复不需要）。但 canvas/WebGL 必须保留——抖店/飞鸽
        # 登录二维码由 account-center-sdk + mssdk.bytedance.com（msToken 风控
        # SDK）动态生成，风控靠 canvas/WebGL 采集浏览器指纹，禁用会导致
        # msToken 拿不到、二维码不生成（登录页只显示 App 图标、无二维码图案）。
        settings = self.view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.FullScreenSupportEnabled, True)
        # 图片必须加载：扫码登录的二维码、平台验证码、登录方式图标都是图片，
        # AutoLoadImages=False 会把二维码也禁掉（表现为登录页二维码占位符损坏）。
        settings.setAttribute(QWebEngineSettings.WebAttribute.AutoLoadImages, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.PluginsEnabled, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.Accelerated2dCanvasEnabled, True)
        settings.setAttribute(QWebEngineSettings.WebAttribute.WebGLEnabled, True)
        # 拦截网页通知，不让 Chromium 弹出通知窗口出现在任务栏
        try:
            self._page.setNotificationPresenter(lambda notification: notification.close())
        except Exception:
            pass
        self._page.fullScreenRequested.connect(self._fullscreen)
        self._page.loadingChanged.connect(self._track_login_load)
        self.view.loadStarted.connect(self._load_started)
        self.view.loadFinished.connect(self._load_finished)
        self.view.urlChanged.connect(self._url_changed)
        self.view.renderProcessTerminated.connect(self._render_process_terminated)
        self.view.titleChanged.connect(self.page_title)
        self._layout.addWidget(self.view)
        self._zoom_mode, self._zoom_factor = None, 1.0
        self._zoom_min_css_width, self._zoom_location = None, None
        self._zoom_generation, self._zoom_request = 0, 0
        self._zoom_timer = QTimer(self)
        self._zoom_timer.setSingleShot(True)
        self._zoom_timer.timeout.connect(self._refresh_page_zoom)
        self.view.installEventFilter(self)
        self._watch_page_zoom(self._page)

    def suspend(self):
        """对标 OneDesk Hide：隐藏并丢弃渲染子进程（释放显存），保留 view 对象与 profile。

        用 QtWebEngine Page Lifecycle 的 ``Discarded`` 状态关闭渲染子进程（CPU/内存/
        显存几乎归零），退出时自动重载（history 保留）。比销毁 view 更轻：Python 侧
        view/page 对象不销毁，唤醒无需重建 + 重新接线信号。
        """
        if self._disposed or self.view is None:
            return
        try:
            self._suspended_url = self.view.url().toString() or self._initial_url
        except Exception:
            self._suspended_url = self._initial_url
        from PyQt6.QtWebEngineCore import QWebEnginePage
        # Page Lifecycle 要求不可见才能进入 Frozen/Discarded。
        self.view.setVisible(False)
        page = self.view.page()
        if page is not None:
            try:
                page.setLifecycleState(QWebEnginePage.LifecycleState.Discarded)
            except Exception:
                pass
        self._suspended = True

    def resume(self):
        """对标 OneDesk Show：恢复 Active，页面自动重载（profile 登录态保留）。"""
        if self._disposed or self.view is None:
            return
        from PyQt6.QtWebEngineCore import QWebEnginePage
        page = self.view.page()
        if page is not None:
            try:
                page.setLifecycleState(QWebEnginePage.LifecycleState.Active)
            except Exception:
                pass
        self.view.setVisible(True)
        # Discarded 退出会自动重载；若页面未自动恢复，兜底手动加载。
        target = self._suspended_url or self._initial_url
        if target and page is not None and not (page.url().toString() or ""):
            self.view.load(QUrl(target))
        self._suspended = False

    def page_zoom_mode(self):
        return self._zoom_mode

    def page_zoom_factor(self):
        return self._zoom_factor

    def set_page_zoom(self, mode):
        if mode is not None and (type(mode) not in (int, float)
                or not 0.5 <= mode <= 1.5 or not math.isfinite(mode)):
            raise ValueError("page_zoom_mode_invalid")
        if self._disposed:
            return False
        self._zoom_mode = None if mode is None else float(mode)
        self._zoom_request += 1  # Even auto -> manual -> auto invalidates old reads.
        self._zoom_timer.stop()
        if self._zoom_mode is not None:
            self._apply_page_zoom(self._zoom_mode)
        else:
            self._schedule_page_zoom()
        return True

    def remeasure_page_zoom(self):
        """Recheck fit at 100% when the user requests a fresh measurement."""
        if self._disposed:
            return False
        self._zoom_mode = None
        self._zoom_timer.stop()
        self._schedule_page_zoom(reset=True)
        self._apply_page_zoom(1.0)
        return True

    def eventFilter(self, watched, event):
        if watched is getattr(self, "view", None) and event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
            PlatformBrowser._schedule_page_zoom(self)
        return super().eventFilter(watched, event)

    def _watch_page_zoom(self, page):
        if getattr(self, "_zoom_timer", None) is None:
            return
        page.contentsSizeChanged.connect(lambda *_: self._page_content_size_changed(page))

    def _page_content_size_changed(self, page):
        try:
            if not self._disposed and page is self._page and self.view.page() is page:
                self._schedule_page_zoom()
        except RuntimeError:
            pass

    def _schedule_page_zoom(self, *, reset=False, location=None):
        # View events can occur during construction/destruction.
        timer = getattr(self, "_zoom_timer", None)
        if timer is None or self._disposed:
            return
        if location is not None and location != self._zoom_location:
            self._zoom_location, reset = location, True
        self._zoom_request += 1
        if reset:
            self._zoom_generation += 1
            self._zoom_min_css_width = None
        timer.start(120)

    def _apply_page_zoom(self, factor):
        if self._disposed:
            return
        try:
            page, generation, mode = self._page, self._zoom_generation, self._zoom_mode
            current = self.view.zoomFactor()
            if abs(current - factor) > _ZOOM_EPSILON:
                self.view.setZoomFactor(factor)
            # setZoomFactor may synchronously re-enter through Qt signals.
            # Do not publish an obsolete factor after a mode or page change.
            if self._disposed or self._page is not page or self.view.page() is not page:
                return
            actual = self.view.zoomFactor()
            if (self._zoom_generation != generation or self._zoom_mode != mode
                    or abs(actual - factor) > _ZOOM_EPSILON):
                # Newer work owns the page; reflect only its actual physical
                # factor, never the superseded request's desired value.
                if math.isfinite(actual) and abs(self._zoom_factor - actual) > _ZOOM_EPSILON:
                    self._zoom_factor = actual
                    self.page_zoom_changed.emit(actual)
                return
            if not self._disposed and abs(self._zoom_factor - factor) > _ZOOM_EPSILON:
                self._zoom_factor = factor
                self.page_zoom_changed.emit(factor)
        except RuntimeError:
            pass  # A deleted view cannot change a new page or emit telemetry.

    def _refresh_page_zoom(self):
        if self._disposed:
            return
        if self._zoom_mode is not None:
            self._apply_page_zoom(self._zoom_mode)
            return
        if self._page_loading:
            return
        try:
            page, width, factor = self.view.page(), self.view.width(), self.view.zoomFactor()
            if page is not self._page or width <= 0:
                return
            self._zoom_request += 1
            request, generation, mode = self._zoom_request, self._zoom_generation, self._zoom_mode
            page.runJavaScript(_PAGE_WIDTH_SCRIPT, lambda raw: self._page_width_received(
                page, generation, request, mode, width, factor, raw))
        except RuntimeError:
            return

    def _page_width_received(self, page, generation, request, mode, width, factor, raw):
        try:
            if (self._disposed or self._page_loading or page is not self._page or self.view.page() is not page
                    or generation != self._zoom_generation or request != self._zoom_request
                    or mode != self._zoom_mode or mode is not None or width != self.view.width()
                    or abs(factor - self.view.zoomFactor()) > _ZOOM_EPSILON):
                return
            if (type(raw) is not dict or set(raw) != {"scroll_width", "client_width", "inner_width"}
                    or any(type(raw[k]) not in (int, float) or not 0 < raw[k] <= 10000000
                        or not math.isfinite(raw[k]) for k in raw)
                    or raw["scroll_width"] < raw["client_width"]):
                return
            if (self._disposed or page is not self._page or generation != self._zoom_generation
                    or request != self._zoom_request or self._zoom_mode is not None):
                return
            if raw["scroll_width"] > raw["client_width"] + 2:
                # Only actual overflow establishes a CSS requirement. At a
                # reduced zoom scrollWidth otherwise just grows with viewport.
                self._zoom_min_css_width = raw["scroll_width"]
            minimum = self._zoom_min_css_width
            available = width * min(raw["client_width"], raw["inner_width"]) / raw["inner_width"]
            desired = 1.0 if minimum is None else max(0.5, min(1.0, available / minimum))
            self._apply_page_zoom(desired)
        except RuntimeError:
            return

    def adopt_chat_url(self, url):
        """把当前页记为这个店铺的接待入口；传空串恢复平台默认入口。

        千牛/视频号这类工作台没有固定的客服页 URL，只能记住用户实际走到的位置。
        这只影响"打开去哪一页"，不代表登录成功。
        """
        if type(url) is not str or (url and not url.startswith("https://")):
            return False
        if url:
            entry = url
        else:
            from core.embedded_sessions import PLATFORMS
            entry = (PLATFORMS.get(self.session.get("platform")) or {}).get("entry_url") or self.session["entry_url"]
        for target in (self.session, self._handoff.session):
            target["custom_chat_url"] = url
            target["entry_url"] = entry
        self.current_route_kind = reception_page_kind(self.session, entry)
        return True

    def _entry_url(self):
        """入口地址：会话值为空时回落到平台定义的 entry_url。"""
        return _resolve_entry(self.session)

    def open(self):
        if self.view is None:
            return
        if self.view.url().isEmpty():
            self.view.load(QUrl(self._initial_url or _resolve_entry(self.session)))

    def login(self):
        if self.view is None:
            return
        self._handoff.reset()
        self.view.load(QUrl(_resolve_login(self.session)))

    def open_workbench(self):
        # Opening chat may first redirect to login. Keep one automatic
        # post-login handoff available, bounded to this explicit user action.
        if self.view is None:
            return
        self._handoff.reset()
        entry = _resolve_entry(self.session)
        if entry:
            self.view.load(QUrl(entry))

    def return_to_entry(self):
        """2026-11-14 强制接管：已核验登录但页面不在接待路由时导航回入口页。

        由 fleet 准入在自动回复开启/退避重试时调用——页面漂离接待页属系统
        可自愈环节，不应提示用户手动操作。用户随后的手动导航不受限制（本
        方法只在每次准入尝试时调用一次）。
        """
        if self._disposed:
            return False
        target = str((self.session or {}).get("entry_url") or "")
        if not target:
            return False
        try:
            self.view.load(QUrl(target))
            self._wave_trace("takeover_nav", target[:160])
            return True
        except Exception:
            return False

    def advance_loading_workbench(self):
        """Finish a startup handoff while the merchant home is still loading."""
        if self._disposed or not self._page_loading or self.session.get("platform") != "douyin":
            return False
        page = self.view.page()
        if page is not self._page or page.profile() is not self.profile:
            return False
        current = self.view.url().toString()
        if (reception_page_kind(self.session, current) != "merchant"
                or reception_page_kind(self.session, page.requestedUrl().toString()) != "merchant"):
            return False
        # Share the ordinary post-login budget. A handoff already claimed by
        # loadFinished must not start another navigation.
        operation = self._handoff.observe(current, page)
        if operation is None or operation.target_url != self.session.get("entry_url"):
            return False
        target = self._handoff.claim(operation, self.view.url().toString())
        if not target:
            return False
        self.view.load(QUrl(target))
        return True

    def _wave_trace(self, event, detail=""):
        """波源捕捉：全店同秒的页面事件波（SCOPE_CHANGED/停接）日志无痕，
        这里把页面级原始信号（导航去向、加载、渲染进程退出）落盘，等下一波
        来对照——是谁在导航、导航去了哪、还是渲染进程崩了。"""
        try:
            from pathlib import Path as _Path
            log = _Path(__file__).resolve().parents[1] / "temp" / "_wave_trace.log"
            sid = str((self.session or {}).get("session_id", ""))[:8]
            with open(log, "a", encoding="utf-8") as handle:
                handle.write(f"{time.strftime('%H:%M:%S')} sid={sid} {event} {detail}\n")
        except Exception:
            pass

    def _render_process_terminated(self, status, code):
        self._failed_login_load = None
        self._wave_trace("render_dead", f"status={status} exit={code}")
        self.page_state.emit("error", "平台页面进程已退出，请刷新重试")

    def _load_started(self):
        if self._disposed:
            return
        self._avatar_page_epoch = getattr(self, '_avatar_page_epoch', 0) + 1
        self._page_loading = True
        PlatformBrowser._schedule_page_zoom(self, reset=True)
        self._handoff.cancel(self._page)
        self.current_route_kind = reception_page_kind(self.session, self.view.url().toString())
        self._wave_trace("load_start", self.view.url().toString()[:160])
        self.page_state.emit("loading", "正在加载平台页面…")

    def _url_changed(self, url):
        if not self._disposed:
            self._failed_login_load = None
            self._avatar_page_epoch = getattr(self, '_avatar_page_epoch', 0) + 1
            self._wave_trace("url_changed", url.toString()[:160])
            # pushState/replaceState routes do not emit loadFinished.
            self._observe_main_location(url.toString())

    def _track_login_load(self, info):
        from PyQt6.QtWebEngineCore import QWebEngineLoadingInfo

        page = self.sender()
        if self._disposed or page is not self._page:
            return
        self._failed_login_load = None
        domain = QWebEngineLoadingInfo.ErrorDomain
        if (info.status() != QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus
                or not info.isErrorPage()
                or info.errorDomain() not in {domain.ConnectionErrorDomain,
                                             domain.DnsErrorDomain, domain.HttpErrorDomain}):
            return
        url = info.url()
        if url == page.url() and reception_page_kind(self.session, url.toString()) == "login":
            self._failed_login_load = (page, url)

    def login_page_load_failed(self):
        """A failed login document is distinct from a loaded QR or a stopped navigation."""
        if self._disposed or self._page_loading or self._failed_login_load is None:
            return False
        page, url = self._failed_login_load
        return (page is self._page and self.view.page() is page and page.url() == url
                and self.current_route_kind == "login")

    def _check_retained_login_document(self, url, epoch):
        """Recover the status when a failed navigation leaves a usable login form."""
        if self.session.get("platform") != "douyin" or self.current_route_kind != "login":
            return
        from PyQt6.QtWebEngineCore import QWebEngineScript

        view, page = self.view, self._page

        def current():
            return (not self._disposed and not self._page_loading and not getattr(self, "_suspended", False)
                    and self.view is view
                    and self._page is page and self._avatar_page_epoch == epoch
                    and self.current_route_kind == "login" and view.page() is page
                    and view.url() == url and page.url() == url
                    and not PlatformBrowser.login_page_load_failed(self))

        def checked(rendered):
            try:
                if rendered is True and current():
                    self._wave_trace("retained_login_document")
                    self.page_state.emit("ready", reception_page_message(self.session, url.toString()))
            except RuntimeError:
                # Qt may discard the page before invoking the script callback.
                return

        try:
            if current():
                page.runJavaScript(_DOUYIN_RENDERED_LOGIN, QWebEngineScript.ScriptWorldId.ApplicationWorld.value,
                                   checked)
        except RuntimeError:
            return

    def _load_finished(self, ok):
        if self._disposed:
            return
        self._page_loading = False
        url = self.view.url()
        self.current_route_kind = reception_page_kind(self.session, url.toString())
        if not ok:
            epoch = getattr(self, "_avatar_page_epoch", 0)
            self._handoff.cancel(self._page)
            self.page_state.emit("error", "平台页面加载失败，请检查网络后刷新")
            PlatformBrowser._check_retained_login_document(self, url, epoch)
            return
        self._observe_main_location(url.toString())
        # 提取店铺头像
        QTimer.singleShot(1500, self._extract_shop_avatar)
        # 2026-11-22 快手/视频号店铺名同步（pdd/douyin 各有专属识别链路，
        # H5 平台此前没有——占位名永不自动识别）。
        QTimer.singleShot(1500, self._extract_shop_name)

    def _extract_shop_name(self, attempt=0):
        """只读提取页面店铺名；rename 与否由 host 按占位名判定（备注优先）。"""
        if self._disposed or self._page_loading or not hasattr(self, 'session'):
            return
        platform = str(self.session.get('platform') or '')
        # pinduoduo/douyin 有各自的官方识别控制器，不重复提取。
        if platform not in ('kuaishou', 'weixin_store'):
            return
        script = """(()=>{
            // 快语实测（CDP）：店铺名=左下角 [class*=UserInfoManage] 内
            // [class*=infoTop] 的**第一个非空子元素**文本——infoTop 结构为
            // [店名 DIV, "主"角色标签 DIV, ...]，textContent 会把角色标签
            // 拼进店名（实测抓成"舞悦婷服饰5店主最大接待量"）。
            // 微信小店选择器待登录实测后收敛，先按语义 class 兜底。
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
            name = str(raw or '').strip()
            if not name or len(name) < 2:
                # 店铺信息可能还没渲染：退避重试三次，而不是抓首屏随机文本。
                if attempt < 3 and not self._disposed:
                    QTimer.singleShot(2500 * (attempt + 1),
                                      lambda: self._extract_shop_name(attempt + 1))
                return
            sid = str(self.session.get('session_id') or '')
            if sid:
                self.shop_name_ready.emit(sid, name)

        try:
            self.view.page().runJavaScript(script, done)
        except RuntimeError:
            pass

    def _extract_shop_avatar(self, attempt=0):
        if self._disposed or self._page_loading:
            return
        page = self.view.page()
        if page is None or page is not self._page:
            return
        factory = getattr(self, '_avatar_guard_factory', None)
        try:
            host_guard = factory() if callable(factory) else None
        except Exception:
            return
        if callable(factory) and not callable(host_guard):
            return
        page_epoch = getattr(self, '_avatar_page_epoch', 0)
        self._avatar_request_seq = getattr(self, '_avatar_request_seq', 0) + 1
        request_seq = self._avatar_request_seq

        def page_current():
            try:
                return (not self._disposed and not self._page_loading
                        and page is self._page and self.view.page() is page
                        and page_epoch == getattr(self, '_avatar_page_epoch', 0)
                        and request_seq == getattr(self, '_avatar_request_seq', 0))
            except Exception:
                return False

        def current():
            try:
                return page_current() and (host_guard is None or host_guard() is True)
            except Exception:
                return False

        def extracted(url):
            if current():
                self._on_avatar_extracted(url, attempt, current)
                return
            # Identity may have become verified during this request. Never use
            # the old result, but allow one fresh, bounded request for the same
            # still-owned document under a newly captured host binding.
            if not page_current() or not callable(factory) or attempt >= 3:
                return
            try:
                fresh_guard = factory()
                if not callable(fresh_guard) or fresh_guard() is not True:
                    return
            except Exception:
                return

            def retry_fresh():
                try:
                    if page_current() and fresh_guard() is True:
                        self._extract_shop_avatar(attempt + 1)
                except Exception:
                    pass
            QTimer.singleShot(500, retry_fresh)
        import json as _json
        name = str(self.session.get("display_name") or "")
        platform = str(self.session.get("platform") or "")
        script = """(()=>{
            // 只认同平台 CDN 上的图，避免把别家店铺或买家头像当成本店 logo。
            // 2026-11-22 修复快手/视频号店铺头像不同步：白名单原只覆盖
            // pinduoduo/douyin，快手系 CDN（yximgs/kwimgs/eckwai/ecukwai，
            // CDP 实测页面全部图片域名）不在表内 → hostOk 恒 false → 头像
            // 永远抓不到、恒显示文字头像。微信小店为微信系 CDN（qpic/qlogo/
            // qq），选择器待登录实测后收敛，先按域名放行。
            const PLAT = %s, NAME = %s;
            const HOSTS = PLAT === 'pinduoduo'
                ? ['pddpic.com', 'yangkeduo.com', 'pinduoduo.com']
                : PLAT === 'kuaishou'
                    ? ['yximgs.com', 'kwimgs.com', 'eckwai.com', 'ecukwai.com',
                       'kwaixiaodian.com']
                    : PLAT === 'weixin_store'
                        ? ['qpic.cn', 'qlogo.cn', 'qq.com', 'weixinbridge.com']
                        : ['douyinpic.com', 'byteimg.com', 'jinritemai.com', 'snssdk.com',
                           'douyin.com', 'ecombdimg.com'];
            const src = el => el && (el.currentSrc || el.src) || '';
            const okUrl = u => typeof u === 'string' && /^https?:/i.test(u);
            const hostOk = u => HOSTS.some(h => u.indexOf(h) >= 0);
            // 商品主图和资质图的尺寸直接写在 URL 里，比 naturalWidth 可靠：
            // background-image 拿不到 naturalWidth，懒加载图片的 naturalWidth 是 0。
            // 实测样例 ..._www1095-1095 / ..._www800-800 / ...s:750.image / qualification-sign。
            const urlSize = u => {
                if (u.indexOf('qualification-sign') >= 0) return 9999;
                const m = u.match(/[_-]www(\\d+)-(\\d+)/) || u.match(/s:(\\d+)\\.image/) ||
                          u.match(/[_-](\\d+)x(\\d+)/);
                return m ? parseInt(m[1], 10) : 0;
            };
            // 会话区、商品区、订单区里的图都不是店铺 logo。
            // 抖音的商品主图就挂在 ecombdimg.com 上，只靠域名分不开。
            const inBlock = el => !!(el && el.closest(
                '[class*="conversation"],[class*="session"],[class*="chat-list"],' +
                '[class*="chatList"],[class*="message-list"],[class*="goods"],' +
                '[class*="product"],[class*="commodity"],[class*="sku"],' +
                '[class*="item-card"],[class*="trade"],[class*="order"]'));
            // 店铺 logo 是小尺寸方图；商品主图实测为 800x800 / 1095x1095。
            const sizeOk = el => {
                const w = el.naturalWidth || 0, h = el.naturalHeight || 0;
                if (!w || !h) return true;
                if (w < 24 || h < 24 || w > 512 || h > 512) return false;
                const r = w / h;
                return r >= 0.75 && r <= 1.33;
            };
            const usable = (el, needHost) => {
                const u = src(el);
                if (!okUrl(u)) return false;
                if (needHost && !hostOk(u)) return false;
                if (urlSize(u) > 512) return false;   // 商品主图 / 资质图
                if (inBlock(el) || !sizeOk(el)) return false;
                return true;
            };
            const near = (name, needHost) => {
                if (!name) return null;
                const nodes = Array.from(document.querySelectorAll('body *')).filter(
                    el => el.children.length === 0 && (el.textContent || '').trim() === name);
                for (const node of nodes) {
                    let box = node;
                    for (let i = 0; i < 5 && box; i++) {
                        for (const img of box.querySelectorAll('img')) {
                            if (usable(img, needHost)) return src(img);
                        }
                        box = box.parentElement;
                    }
                }
                return null;
            };
            // 1) 以店铺名为锚点：同区块里的头像就是本店 logo
            let found = near(NAME, true);
            if (found) return found;
            // 2) 平台各自的店铺信息选择器
            // 2026-11-22 快语实测：店铺头像=左下角用户区 [class*=UserInfoManage]
            // 内的 img（46x46 uhead 图，URL base64 段即 shopId）；会话列表的
            // 30x30 ant-avatar 是买家头像，已被 inBlock（SessionBaseCard 含
            // "session"）拦掉。
            const SELECTORS = PLAT === 'pinduoduo'
                ? ['[class*="shopInfo"] img', '[class*="shop-info"] img', '[class*="shopHeader"] img',
                   '[class*="mall"] img[class*="logo"]', 'img[class*="logo"]', 'img[src*="logo"]']
                : PLAT === 'kuaishou'
                    ? ['[class*="UserInfoManage"] img', '[class*="userAvatar"] img']
                    : ['img[class*="avatar"]', '.shop-avatar img', '.header-avatar img', 'img[alt*="店铺"]'];
            for (const sel of SELECTORS) {
                for (const el of document.querySelectorAll(sel)) {
                    if (usable(el, true)) return src(el);
                }
            }
            // 3) 有些头像用 CSS background-image，同样只认平台 CDN
            for (const el of document.querySelectorAll('[style*="background"], [class*="avatar"], [class*="logo"]')) {
                if (inBlock(el)) continue;
                const bg = window.getComputedStyle(el).backgroundImage || '';
                const m = bg.match(/url\\(["']?(https?:\\/\\/[^"')]+)/);
                if (m && hostOk(m[1]) && urlSize(m[1]) <= 512) return m[1];
            }
            // 4) 名称锚点 + 平台 CDN 再兜底一次；仍找不到就交给文字头像，
            //    绝不拿非平台 CDN 的图（那通常是买家、客服头像或商品图）。
            return near(NAME, true);
        })()""" % (_json.dumps(platform), _json.dumps(name, ensure_ascii=False))
        page.runJavaScript(script, extracted)

    def run_page_script(self, script, callback=None):
        """在店铺页面里执行只读脚本（结构探测/诊断用），不改页面也不注入任何内容。"""
        if self._disposed or self._page_loading:
            return False
        try:
            page = self.view.page()
            if page is not self._page:
                return False
            page.runJavaScript(script, callback if callback is not None else (lambda _raw: None))
            return True
        except RuntimeError:
            return False

    def _on_avatar_extracted(self, url, attempt=0, request_guard=None):
        if self._disposed or (request_guard is not None and request_guard() is not True):
            return
        if not url:
            # 店铺信息可能还没渲染出来：退避重试三次，而不是抓页面上第一张方图。
            if attempt < 3:
                QTimer.singleShot(2500 * (attempt + 1),
                                  lambda: self._extract_shop_avatar(attempt + 1)
                                  if request_guard is None or request_guard() is True else None)
            return
        if not hasattr(self, 'session'):
            return
        self.session['_avatar_url'] = url
        self.avatar_ready.emit(self.session.get('session_id', ''), url)

    def _observe_main_location(self, current):
        # Preserve the URL from this navigation event even if view.url() has
        # already advanced or re-entered. Revoke page-bound work before any
        # other page-state handling can observe the new location.
        signal = getattr(self, "location_observed", None)
        emit = getattr(signal, "emit", None)
        if callable(emit):
            emit(current if type(current) is str else "")
        PlatformBrowser._schedule_page_zoom(self, location=current)
        self.current_route_kind = reception_page_kind(self.session, current)
        self.page_state.emit("loading" if self._page_loading else "ready",
                             reception_page_message(self.session, current))
        operation = self._handoff.observe(current, self._page, allow_handoff=not self._page_loading)
        if operation:
            self.page_state.emit("loading", "店铺后台过渡页 · 正在尝试进入客服聊天页…")
            QTimer.singleShot(1200, lambda: self._finish_chat_handoff(operation))
        # 淘宝/天猫登录成功后浏览器落在「我的淘宝」或淘宝首页，这里直接拉回
        # 千牛工作台；只做一次，之后尊重用户自己的导航。不能依赖「先看到登录页」，
        # 因为 Cookie 有效时根本不会经过 login.taobao.com。
        if (self.session.get("platform") in ("taobao", "tmall")
                and not getattr(self, "_login_return_done", False)):
            if current.startswith(("https://i.taobao.com", "https://www.taobao.com",
                                   "https://taobao.com", "https://login.taobao.com")):
                target = str(self.session.get("entry_url") or "")
                if "login.taobao.com" not in current and target:
                    self._login_return_done = True
                    self.page_state.emit("loading", "登录完成 · 正在进入千牛工作台…")
                    QTimer.singleShot(1500, lambda: self.view.load(QUrl(target)))

    def _finish_chat_handoff(self, operation):
        if self._disposed:
            return
        if operation.source is self._page:
            view, loading = self.view, self._page_loading
        else:
            popup = self._popup_pages.get(operation.source)
            if not popup:
                return
            view, loading = popup[1], self._popup_loading.get(operation.source, False)
        if loading:
            self._handoff.cancel(operation.source)
            return  # loadFinished will observe the final route again.
        target = self._handoff.claim(operation, view.url().toString())
        if target:
            view.load(QUrl(target))

    def _popup_load_started(self, page):
        if page in self._popup_pages:
            self._popup_loading[page] = True
            self._handoff.cancel(page)

    def _inherit_popup_login_intent(self, creator, popup):
        # SSO can return directly to the merchant homepage without visiting
        # our known login URL inside the popup. Only a login-page creator
        # transfers this intent; order windows opened from chat stay ordinary.
        if reception_page_kind(self.session, creator.url().toString()) == "login":
            self._popup_login_pages.add(popup)

    def _popup_load_finished(self, page, ok):
        if page not in self._popup_pages or self._disposed:
            return
        self._popup_loading[page] = False
        if ok:
            self._popup_url_changed(page, page.url())
        else:
            self._handoff.cancel(page)

    def _popup_url_changed(self, page, url):
        if page not in self._popup_pages or self._disposed:
            return
        current = url.toString()
        kind = reception_page_kind(self.session, current)
        if kind == "chat_url":
            self._handoff.cancel(page)
            # Transfer the existing page, retaining this shop's profile and
            # in-page state. Re-loading its URL would lose transient state.
            QTimer.singleShot(0, lambda: self._promote_popup_page(page))
            return
        if kind == "login":
            self._popup_login_pages.add(page)
        operation = self._handoff.observe(current, page, allow_handoff=(
            page in self._popup_login_pages and not self._popup_loading.get(page, False)))
        if operation:
            QTimer.singleShot(1200, lambda: self._finish_chat_handoff(operation))

    def _promote_popup_page(self, page):
        if self._disposed or page not in self._popup_pages:
            return
        if reception_page_kind(self.session, page.url().toString()) != "chat_url":
            return
        dialog, popup_view = self._popup_pages.pop(page)
        loading = self._popup_loading.pop(page, False)
        self._popup_login_pages.discard(page)
        self._handoff.cancel()
        old_page = self._page
        # Move ownership before deleting the popup. Both pages were created
        # with the same QWebEngineProfile; no credentials are copied.
        page.setParent(self.view)
        self._page = page
        self._page_loading = loading
        self._failed_login_load = None
        self.view.setPage(page)
        PlatformBrowser._watch_page_zoom(self, page)
        PlatformBrowser._schedule_page_zoom(self, reset=True)
        page.fullScreenRequested.connect(self._fullscreen)
        page.loadingChanged.connect(self._track_login_load)
        old_page.deleteLater()
        dialog.close()
        self.page_title.emit(page.title())
        self._observe_main_location(page.url().toString())

    def reload(self):
        if self.view is not None:
            self.view.reload()

    def selected_text(self):
        return self.view.selectedText() if self.view is not None else ""

    def _forget_popup(self, dialog):
        if dialog in self._popups:
            self._popups.remove(dialog)
        for page, (popup_dialog, _) in list(self._popup_pages.items()):
            if popup_dialog is dialog:
                self._popup_pages.pop(page, None)
                self._popup_loading.pop(page, None)
                self._popup_login_pages.discard(page)
                self._handoff.cancel(page)

    def _download(self, request):
        # The operator chooses where an export from the native platform goes.
        name, _ = QFileDialog.getSaveFileName(self, "保存平台文件", request.suggestedFileName())
        if not name:
            request.cancel()
            return
        path = Path(name)
        request.setDownloadDirectory(str(path.parent))
        request.setDownloadFileName(path.name)
        request.accept()

    def _fullscreen(self, request):
        request.accept()
        if request.toggleOn():
            self.window().showFullScreen()
        else:
            self.window().showNormal()

    def dispose(self):
        if self._disposed:
            return
        self._disposed = True
        self._zoom_request += 1
        self._zoom_timer.stop()
        self._handoff.cancel()
        from PyQt6 import sip
        for dialog in list(self._popups):
            if not sip.isdeleted(dialog):
                sip.delete(dialog)
        if self.view is not None:
            self.view.stop()
            # Deterministic order matters at last-window exit: deferred deletion
            # may otherwise stop before Chromium has flushed the persistent profile.
            sip.delete(self.view)  # owns the main page; popup pages are gone above
        sip.delete(self.profile)
