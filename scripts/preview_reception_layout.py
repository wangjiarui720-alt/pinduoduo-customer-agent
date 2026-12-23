"""Isolated real Qt/WebEngine layout preview; never opens a platform account.

Reuse the integrated PreviewWindow navigation and NativeReceptionUI. Only the
platform fixture changes: an actual PlatformBrowser renders local synthetic
HTML in a temporary profile, using its normal automatic page-fit API.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
import math
import os
from pathlib import Path
import sys
import tempfile
import time
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>布局示意 · 未连接平台</title><style>
*{box-sizing:border-box}html,body{margin:0;width:100%;height:100%;overflow:hidden;color:#142235;
background:#f3f7fc;font:14px 'Microsoft YaHei','Noto Sans CJK SC',sans-serif}
.platform-shell{width:100%;height:100%;overflow:auto}
.notice{min-width:1280px;height:44px;padding:11px 18px;color:#785915;background:#fff2d7;border-bottom:1px solid #e8d9ba}
.workspace{display:grid;grid-template-columns:220px minmax(0,1fr) 300px;min-width:1280px;
width:100%;height:calc(100vh - 44px);overflow:hidden}
.queue,.orders{background:#fdfeff;padding:18px;border-right:1px solid #d7e3f0}
.heading{font-size:16px;font-weight:600;line-height:1.6;margin-bottom:18px;color:#173b61}
.customer{background:#e8f1fb;border:1px solid #d7e3f0;border-radius:8px;padding:14px;line-height:1.8}
.muted{color:#66758a;line-height:1.8}.chat{display:flex;min-width:0;flex-direction:column;padding:20px;gap:16px}
.chat-title{padding-bottom:14px;border-bottom:1px solid #d7e3f0}.bubble{align-self:flex-start;
background:#fff;border:1px solid #d7e3f0;border-radius:9px;padding:14px 18px;max-width:75%;line-height:1.8}
.context{flex:1;display:flex;align-items:center;justify-content:center;text-align:center;color:#66758a;line-height:2}
.composer{height:146px;border:1px solid #d7e3f0;border-radius:8px;background:#fff;padding:16px;color:#66758a}
.composer textarea{display:block;width:100%;height:44px;margin-top:6px;resize:none;border:0;font:inherit;color:inherit}
.disabled{float:right;margin-top:40px;padding:8px 24px;background:#edf1f6;border:1px solid #d7e3f0;border-radius:6px}
.orders{border-left:1px solid #d7e3f0;border-right:4px solid #4265f5;padding:18px 15px}
.right-edge{border:1px solid #4265f5;color:#3152cf;background:#edf2ff;border-radius:5px;padding:7px 9px;margin-bottom:20px}
.order-block{padding:15px 0;border-bottom:1px solid #d7e3f0;line-height:1.9}
</style></head><body><div class="platform-shell"><div class="notice">布局示意 · 未连接平台 · 全部为合成内容 · 自动回复未启用</div>
<main class="workspace"><aside class="queue"><div class="heading">当前会话 / 最近联系</div>
<div class="customer">示例买家<br><span class="muted">这款商品有现货吗？</span></div>
<p class="muted">仅检查布局比例<br>没有真实会话或账号</p></aside>
<section class="chat"><div class="heading chat-title">示例会话 · 平台区域布局示意</div>
<div class="bubble">这款商品有现货吗？</div><div class="context">正式运行时由原平台提供会话和上下文<br>
本地预览不连接网络、不调用模型、不发送消息</div>
<div class="composer">平台回复输入区（布局示意，不可发送）
<textarea id="layout-draft" aria-label="演示回复草稿"></textarea>
<span class="disabled">发送已禁用</span></div></section>
<aside class="orders" id="layout-order-pane"><div class="right-edge">订单栏右边界 ↓ 蓝线应完整可见</div>
<div class="heading">订单 / 商品 / 快捷短语</div><div class="order-block">商品卡片（示意）<br><span class="muted">当前商品上下文区域</span></div>
<div class="order-block">历史订单（示意）<br><span class="muted">无真实订单数据</span></div>
<div class="order-block">售后工单 / 物流<br><span class="muted">仅保留右栏布局结构</span></div></aside></main></div></body></html>"""

GEOMETRY_SCRIPT = """((seedDraft)=>{const order=document.getElementById('layout-order-pane');
const draft=document.getElementById('layout-draft');
if(!order||!draft)return null;
const sample='演示草稿，缩放和切换侧栏后应保留。';
if(seedDraft)draft.value=sample;
const r=order.getBoundingClientRect(),d=draft.getBoundingClientRect();
// innerWidth is integer CSS pixels; allow at most one physical pixel of rounding.
const rounding=1/window.devicePixelRatio;return {
inner_width:window.innerWidth,client_width:document.documentElement.clientWidth,
scroll_width:document.documentElement.scrollWidth,order_right:r.right,
order_within_viewport:r.right<=window.innerWidth+rounding &&
 document.documentElement.scrollWidth<=window.innerWidth,
draft_within_viewport:d.left>=0 && d.top>=0 && d.right<=window.innerWidth+rounding && d.bottom<=window.innerHeight+rounding,
draft_preserved:draft.value===sample,
layout_marker_present:document.title==='布局示意 · 未连接平台'};})"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "temp/onedesk-rea/reception-layout-preview")
    args = parser.parse_args(argv)
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
    from PyQt6.QtCore import Qt, QTimer, QUrl, QEvent
    from PyQt6.QtGui import QFont, QFontDatabase
    from PyQt6.QtWidgets import QApplication
    # WebEngine must receive a real argv[0] and shared contexts before app init.
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication([str(Path(__file__).resolve())])
    app.setQuitOnLastWindowClosed(False)
    family = None
    for filename in (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\msyhbd.ttc"):
        font_id = QFontDatabase.addApplicationFont(filename)
        families = QFontDatabase.applicationFontFamilies(font_id)
        if families and family is None:
            family = families[0]
    if family:
        app.setFont(QFont(family, 9))

    from PyQt6.QtWebEngineCore import QWebEngineUrlRequestInterceptor
    from core.embedded_sessions import EmbeddedSessionRegistry
    from scripts import preview_integrated_workbench as integrated
    from ui.platform_browser import PlatformBrowser

    class LocalOnly(QWebEngineUrlRequestInterceptor):
        def interceptRequest(self, request):
            if request.requestUrl().scheme() not in {"about", "data", "blob"}:
                request.block(True)

    class LocalPlatformBrowser(PlatformBrowser):
        def __init__(self, session, parent=None):
            self.layout_loaded = False
            super().__init__(session, parent)
            self._local_only = LocalOnly(self.profile)
            self.profile.setUrlRequestInterceptor(self._local_only)

        def open(self):
            self.layout_loaded = False
            self.view.setHtml(HTML, QUrl("about:blank"))

        reload = login = open_workbench = open

        def _observe_main_location(self, current):
            # Local about:blank never becomes an authenticated platform route.
            self.current_route_kind = "other"
            self._schedule_page_zoom(location=current)
            self.page_state.emit("loading" if self._page_loading else "ready", "布局示意 · 未连接平台")

        def _load_finished(self, ok):
            self.layout_loaded = ok is True
            super()._load_finished(ok)

    output = args.output_dir.resolve()
    output.mkdir(parents=True, exist_ok=True)
    layout_sources = (
        "scripts/preview_reception_layout.py",
        "scripts/preview_integrated_workbench.py",
        "ui/main_ui.py",
        "ui/native_reception.py",
        "ui/platform_browser.py",
    )
    result = {"schema_version": 2, "scope": "isolated_real_main_native_webengine_layout",
        "source_sha256": {name: sha256((ROOT / name).read_bytes()).hexdigest() for name in layout_sources},
        "preview_only": True, "connected_accounts": 0, "platform_actions": 0,
        "model_calls": 0, "sender_calls": 0, "status": "PENDING", "samples": []}
    temporary = tempfile.TemporaryDirectory(prefix="reception-local-layout-")
    try:
        registry = EmbeddedSessionRegistry(Path(temporary.name) / "sessions.json")
        first = registry.create("douyin", "示例服饰店（布局示意）")
        registry.create("pinduoduo", "示例家居店（布局示意）")
        original_fixture = integrated.PlatformFixture
        knowledge = Mock()
        knowledge.get_all_shops.return_value = []
        knowledge.get_all_tags.return_value = []
        chat = Mock()
        chat.get_shop_keys.return_value = []
        chat.list_records.return_value = []
        quota = Mock()
        quota.logged_in.return_value = False
        quota.snapshot.return_value = {}
        quota.refresh_quota.return_value = {}
        try:
            integrated.PlatformFixture = LocalPlatformBrowser
            with (patch("ui.Knowledge_ui.container.get", return_value=knowledge),
                  patch("ui.Knowledge_ui.ProductSyncService"),
                  patch("ui.chat_learning_ui.KnowledgeService", return_value=knowledge),
                  patch("ui.chat_learning_ui.ChatRecordService", return_value=chat),
                  patch("ui.chat_learning_ui.ChatLearningUI._load_auto_pref", return_value=False),
                  patch("ui.setting_ui.SettingUI.loadConfig"),
                  patch("ui.setting_ui._read_verified_config_file", return_value=(b"", {})),
                  patch("core.quota_client.quota_client", return_value=quota),
                  patch("ui.setting_profile_cards.quota_client", return_value=quota)):
                window = integrated.PreviewWindow(registry)
        finally:
            integrated.PlatformFixture = original_fixture
        native = window.native_reception_view
        if any(getattr(native, name) is not None for name in ("auto_controller", "store_runtime", "store_source")):
            raise RuntimeError("layout_preview_business_controller_present")
        native.open_session(first["session_id"])
        browser = native.browsers[first["session_id"]]
        native.status.setText("布局示意 · 未连接平台 · 原生页面自动适应宽度")
        native.draft_status.setText("布局预览 · 未调用模型 · 未发送消息")
        cases = [(1480, 768, ""), (1280, 720, ""), (960, 600, ""),
                 (920, 600, ""), (901, 600, ""),
                 (880, 600, ""), (880, 600, "-collapsed"), (880, 600, "-restored")]
        state = {"index": 0, "pending": False, "stable": 0, "last": None, "draft_seeded": False,
                 "deadline": time.monotonic() + 50, "finished": False}

        def finish(status):
            if state["finished"]:
                return
            state["finished"] = True
            timer.stop()
            result["status"] = status
            (output / "reception-layout-preview.json").write_text(json.dumps(result, ensure_ascii=True, indent=2), "utf-8")
            window.close()  # PreviewWindow disposes only this temporary host.
            app.quit()

        def measured(raw):
            state["pending"] = False
            if state["finished"]:
                return
            keys = {"inner_width", "client_width", "scroll_width", "order_right", "order_within_viewport",
                    "draft_within_viewport", "draft_preserved", "layout_marker_present"}
            if (type(raw) is not dict or set(raw) != keys
                    or any(type(raw[k]) not in (int, float) or not math.isfinite(raw[k]) or not 0 < raw[k] <= 100000
                           for k in ("inner_width", "client_width", "scroll_width", "order_right"))
                    or any(type(raw[k]) is not bool for k in ("order_within_viewport", "draft_within_viewport", "draft_preserved"))
                    or raw["layout_marker_present"] is not True):
                return
            state["draft_seeded"] = True
            signature = (browser.page_zoom_factor(), browser.view.width(), raw["inner_width"], raw["order_right"])
            state["stable"] = state["stable"] + 1 if signature == state["last"] else 0
            state["last"] = signature
            if state["stable"] < 4:
                return
            width, height, suffix = cases[state["index"]]
            shops_visible = not native.shops_panel.isHidden()
            shop_list = native.shop_list
            viewport_width = shop_list.viewport().width()
            rows_fit = None
            if shops_visible:
                rows_fit = shop_list.count() > 0 and all(
                    0 < shop_list.visualItemRect(shop_list.item(index)).width() <= viewport_width
                    and shop_list.itemWidget(shop_list.item(index)).minimumSizeHint().width() <= viewport_width
                    for index in range(shop_list.count())
                )
            sample = {"requested_width": width, "requested_height": height,
                "app_width": window.width(), "app_height": window.height(),
                "qt_view_width": browser.view.width(), "qt_view_height": browser.view.height(),
                "zoom_factor": browser.page_zoom_factor(), "zoom_auto": browser.page_zoom_mode() is None,
                "shops_visible": shops_visible, "shop_rows_fit": rows_fit,
                "automatic_reply_enabled": False,
                "css_min_width": 1280, **raw}
            path = output / f"reception-layout-{width}x{height}{suffix}.png"
            if not window.grab().save(str(path)):
                finish("SCREENSHOT_FAILED")
                return
            result["samples"].append(sample)
            state["index"] += 1
            if state["index"] == len(cases):
                narrow, collapsed, restored = result["samples"][-3:]
                if not all(s["order_within_viewport"] for s in result["samples"]):
                    finish("LAYOUT_OVERFLOW")
                elif not all(s["draft_within_viewport"] and s["draft_preserved"] for s in result["samples"]):
                    finish("DRAFT_VISIBILITY_OR_STATE_FAILED")
                elif not all(s["shop_rows_fit"] is True for s in result["samples"] if s["shops_visible"]):
                    finish("SIDEBAR_ROW_OVERFLOW")
                elif (collapsed["shops_visible"] or not restored["shops_visible"]
                      or collapsed["qt_view_width"] <= narrow["qt_view_width"]
                      or collapsed["zoom_factor"] <= narrow["zoom_factor"]
                      or restored["qt_view_width"] != narrow["qt_view_width"]
                      or restored["zoom_factor"] != narrow["zoom_factor"]):
                    finish("SIDEBAR_REFLOW_FAILED")
                else:
                    finish("RENDERED")
            else:
                state["stable"], state["last"] = 0, None
                next_width, next_height, next_suffix = cases[state["index"]]
                if next_suffix == "-collapsed":
                    native.shops_button.setChecked(False)
                elif next_suffix == "-restored":
                    native.shops_restore_button.click()
                window.resize(next_width, next_height)

        def poll():
            if time.monotonic() >= state["deadline"]:
                finish("PREVIEW_TIMEOUT")
            elif browser.layout_loaded and not state["pending"]:
                state["pending"] = True
                seed_draft = "false" if state["draft_seeded"] else "true"
                browser.view.page().runJavaScript(f"{GEOMETRY_SCRIPT}({seed_draft})", measured)

        timer = QTimer(app)
        timer.setInterval(250)
        timer.timeout.connect(poll)
        window.resize(*cases[0][:2])
        window.show()
        browser.set_page_zoom(None)  # Exercise the real auto-fit; never compute a substitute factor.
        timer.start()
        try:
            app.exec()
        finally:
            timer.stop()
            native.dispose()  # PlatformBrowser deletes its own page before its temporary profile.
            window.deleteLater()
            app.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            app.processEvents()
    finally:
        # Windows WebEngine can release its temporary storage handles shortly
        # after Qt has processed the page and profile deletion events.
        deadline = time.monotonic() + 3
        while True:
            try:
                temporary.cleanup()
                break
            except OSError as exc:
                if getattr(exc, "winerror", None) not in (32, 145) or time.monotonic() >= deadline:
                    raise
                app.processEvents()
                time.sleep(0.1)
    print(json.dumps({"status": result["status"], "screenshots": len(result["samples"]),
                      "platform_actions": 0, "model_calls": 0, "sender_calls": 0}))
    return 0 if result["status"] == "RENDERED" else 2


if __name__ == "__main__":
    raise SystemExit(main())
