"""Real WebEngine verification against a local, synthetic workbench only.

Run --phase write, then --phase read. No platform accounts, live login, model
calls, or customer messages are used. Output includes a UI preview and JSON.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
if os.environ["QT_QPA_PLATFORM"] == "offscreen":
    os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")
import argparse
import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PyQt6.QtCore import Qt, QEvent, QCoreApplication
from PyQt6.QtGui import QFont, QFontDatabase
from PyQt6.QtWidgets import QApplication
from PyQt6 import sip
QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
from core.embedded_sessions import EmbeddedSessionRegistry
from ui.native_reception import NativeReceptionUI
from ui.platform_browser import PlatformBrowser


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        body = """<!doctype html><meta charset='utf-8'><title>接待内核本地验证</title>
        <style>body{min-width:720px;margin:0;background:#fff;font:16px 'Microsoft YaHei';color:#20374f}header{padding:25px;background:#edf4ff}main{padding:35px;line-height:2}input{padding:12px;width:60%}</style>
        <header>浏览器内核验证 · 仅测试数据</header><main>
        <h2>这里是本地验证网页，不是真实平台客服界面</h2>
        <p>此测试检查真实网页渲染、两个店铺的登录存储隔离、切换保留页面，以及重启后复用。</p>
        <input id='draft' placeholder='验证店铺切换时保留输入内容'>
        <p>平台正式运行时，此区域直接加载平台原有网页，不重绘订单、历史消息或工单。</p>
        </main>""".encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        try:
            self.wfile.write(body)
        except (ConnectionAbortedError, ConnectionResetError, BrokenPipeError):
            pass  # A Chromium page may cancel a favicon request on shutdown.

    def log_message(self, *_):
        pass


def spin_until(predicate, seconds=20):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        app.processEvents()
        if predicate():
            return
        time.sleep(0.02)
    raise TimeoutError("WebEngine verification timed out")


def evaluate(browser, expression):
    result = []
    browser.view.page().runJavaScript(expression, lambda value: result.append(value))
    spin_until(lambda: bool(result), 10)
    return result[0]


parser = argparse.ArgumentParser()
parser.add_argument("--phase", choices=("write", "read"), required=True)
parser.add_argument("--output", default="temp/onedesk-rea/native-smoke")
args = parser.parse_args()
output = (Path(__file__).resolve().parents[1] / args.output).resolve()
output.mkdir(parents=True, exist_ok=True)
state_file = output / "state.json"
if args.phase == "write":
    if state_file.exists():
        raise RuntimeError("Verification already exists; use a new output directory or the read phase")
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    registry = EmbeddedSessionRegistry(output / "sessions.json")
    a = registry.create("pinduoduo", "测试店 A（本地验证）")
    b = registry.create("douyin", "测试店 B（本地验证）")
    state = {"port": server.server_port, "a": a["session_id"], "b": b["session_id"]}
    state_file.write_text(json.dumps(state), encoding="utf-8")
else:
    state = json.loads(state_file.read_text(encoding="utf-8"))
    server = ThreadingHTTPServer(("127.0.0.1", state["port"]), Handler)
    registry = EmbeddedSessionRegistry(output / "sessions.json")
threading.Thread(target=server.serve_forever, daemon=True).start()
app = QApplication(["native-reception-verification"])
for font in ("msyh.ttc", "msyhbd.ttc"):
    QFontDatabase.addApplicationFont(str(Path("C:/Windows/Fonts") / font))
app.setFont(QFont("Microsoft YaHei", 9))
url = f"http://127.0.0.1:{server.server_port}/"


def factory(session, parent):
    return PlatformBrowser({**session, "entry_url": url, "login_url": url}, parent)


ui = NativeReceptionUI(registry=registry, browser_factory=factory, import_legacy=False,
                       enable_auto_reply=False, enable_identity_probe=False)
ui.resize(1440, 860)
ui.show()
results = {"phase": args.phase, "synthetic_only": True}
for label in ("a", "b"):
    session_id = state[label]
    ui.open_session(session_id)
    spin_until(lambda: ui.page_states.get(session_id, ("", ""))[0] == "ready")
    browser = ui.browsers[session_id]
    results[f"{label}_persistent_profile"] = not browser.profile.isOffTheRecord()
    if args.phase == "write":
        assert evaluate(browser, "localStorage.getItem('shopMarker')") is None
        assert "testMarker=" not in str(evaluate(browser, "document.cookie"))
        evaluate(browser, f"localStorage.setItem('shopMarker','{label}');document.cookie='testMarker={label};path=/';document.getElementById('draft').value='draft-{label}';true")
    else:
        assert evaluate(browser, "localStorage.getItem('shopMarker')") == label
        assert f"testMarker={label}" in evaluate(browser, "document.cookie")
    results[f"{label}_isolated_storage"] = True
    results[f"{label}_isolated_cookies"] = True
if args.phase == "write":
    ui.open_session(state["a"])
    browser = ui.browsers[state["a"]]
    assert evaluate(browser, "document.getElementById('draft').value") == "draft-a"
    results["switch_retains_platform_input"] = True
    loaded = []
    browser.view.loadFinished.connect(loaded.append)
    browser.view.reload()
    spin_until(lambda: bool(loaded))
    browser.view.loadFinished.disconnect(loaded.append)
    assert loaded[-1], "Synthetic reception page failed to reload"
    assert evaluate(browser, "localStorage.getItem('shopMarker')") == "a"
    assert "testMarker=a" in evaluate(browser, "document.cookie")
    results["reload_retains_profile_storage"] = True
    ui.ai_button.setChecked(True)
    ui.source_text.setPlainText("本地测试：选中平台文字后生成辅助草稿，不自动发送。")
    app.processEvents()
    ui.grab().save(str(output / "native-reception-preview.png"))
    ui.resize(1100, 720)
    spin_until(lambda: browser.view.zoomFactor() < 0.99)
    assert evaluate(browser, "document.documentElement.scrollWidth <= window.innerWidth + 2")
    ui.grab().save(str(output / "native-reception-compact.png"))
    evaluate(browser, "document.getElementById('draft').value='draft-compact';true")
    compact_width = browser.view.width()
    ui.jve_collapse_shops_button.click()
    spin_until(lambda: browser.view.width() > compact_width and browser.view.zoomFactor() >= 0.99)
    assert evaluate(browser, "document.getElementById('draft').value") == "draft-compact"
    results["collapse_shop_list_expands_page_and_preserves_draft"] = True
    results["auto_zoom_fits_compact_and_restores_on_expand"] = True
    assert ui.grab().save(str(output / "native-reception-compact-expanded.png"))
else:
    results["restart_retains_profile_storage"] = True
results["profiles_distinct"] = ui.browsers[state["a"]].profile.persistentStoragePath() != ui.browsers[state["b"]].profile.persistentStoragePath()
assert ui.dispose(), "WebEngine resources did not close cleanly"
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
app.processEvents()
ui.close()
assert not ui.isVisible(), "WebEngine window did not close cleanly"
sip.delete(ui)
QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
app.processEvents()
app.quit()
server.shutdown()
(output / f"{args.phase}-result.json").write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(results), flush=True)
