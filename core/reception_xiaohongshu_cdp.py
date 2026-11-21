"""小红书 Eva 客服工作台 CDP 托管接入。

背景（2026-11-20 实测）
---------------------------------------------------------------------------
小红书的买家私信**只在「千帆客服工作台」桌面客户端里**，网页端（ark 后台 /
customer 域）没有会话界面。客户端是 Electron 32（Chrome 128），内部加载
``https://walle.xiaohongshu.com/cstools/seller/<shop>/dashboard``。

该页面在普通浏览器 / QtWebEngine 中渲染为空白（SPA 依赖 Electron preload），
因此**不能内嵌**，必须"托管外部客户端 + CDP 注入"：

    启动 ``千帆客服工作台.exe --remote-debugging-port=<port>``
      -> GET http://127.0.0.1:<port>/json  找 walle/cstools 页面
      -> WebSocket Runtime.evaluate 注入 reader
      -> reply / 读消息

本模块只负责"进程与通道"，业务语义全部在
``core/reception_xiaohongshu_native_ingress.js``（与 pinduoduo/kuaishou/
weixin_store 同一份 reader 契约）。
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

WORKSPACE_URL_TOKEN = "walle.xiaohongshu.com/cstools"
DEFAULT_DEBUG_PORT = 9223
PORT_SCAN_LIMIT = 40

# 客户端可执行文件候选（安装位因人而异，按存在性挑选）
EVA_EXE_CANDIDATES = (
    r"F:\小红书\eva\千帆客服工作台.exe",
    r"C:\Program Files\小红书千帆\千帆客服工作台.exe",
    r"C:\Program Files (x86)\小红书千帆\千帆客服工作台.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\eva\千帆客服工作台.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\千帆客服工作台\千帆客服工作台.exe"),
)


class EvaHostError(RuntimeError):
    """客户端托管过程中的可诊断错误。"""


@dataclass(frozen=True)
class EvaEndpoint:
    """一个可用的 Eva CDP 端点。"""

    port: int
    exe: str | None = None

    @property
    def base_url(self) -> str:
        return "http://127.0.0.1:%d" % self.port


# --------------------------------------------------------------------------
# 安装位与端口探测
# --------------------------------------------------------------------------
def find_install(extra_candidates: tuple[str, ...] = ()) -> Path | None:
    """返回千帆客服工作台可执行文件路径，找不到返回 None。"""
    for candidate in tuple(extra_candidates) + EVA_EXE_CANDIDATES:
        if not candidate:
            continue
        path = Path(candidate)
        try:
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def _is_devtools_port(port: int, timeout: float = 0.8) -> bool:
    """端口是否响应 DevTools 的 /json/version（排除 Node Inspector）。"""
    try:
        with urllib.request.urlopen(
            "http://127.0.0.1:%d/json/version" % port, timeout=timeout
        ) as resp:
            body = resp.read()
    except (urllib.error.URLError, OSError, ValueError):
        return False
    return b"Browser" in body and b"node.js" not in body


def discover_port(preferred: int = DEFAULT_DEBUG_PORT) -> int | None:
    """在常见端口附近找一个已开启 DevTools 的 Eva 端口。"""
    order = [preferred] + [preferred + i for i in range(1, 6)]
    order += [9222, 9224, 9225]
    for port in order:
        if _is_devtools_port(port):
            return port
    return None


def free_port(start: int = DEFAULT_DEBUG_PORT, limit: int = PORT_SCAN_LIMIT) -> int:
    """从 start 起找一个空闲 TCP 端口（用于拉起客户端时分配）。"""
    for offset in range(limit):
        port = start + offset
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
            except OSError:
                continue
        return port
    raise EvaHostError("no_free_debug_port")


# --------------------------------------------------------------------------
# 进程托管
# --------------------------------------------------------------------------
def launch(exe: Path, port: int) -> subprocess.Popen:
    """以调试端口启动客户端（已运行同一实例时由 Electron 单实例锁接管）。"""
    args = [str(exe), "--remote-debugging-port=%d" % port,
            "--remote-allow-origins=*"]
    try:
        return subprocess.Popen(  # noqa: S603 - 路径来自安装位白名单
            args,
            cwd=str(exe.parent),
            close_fds=True,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )
    except OSError as exc:  # pragma: no cover - 环境相关
        raise EvaHostError("launch_failed: %s" % exc) from exc


def wait_for_devtools(port: int, timeout: float = 25.0) -> bool:
    """等待端口就绪。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if _is_devtools_port(port):
            return True
        time.sleep(0.5)
    return False


def ensure_endpoint(
    exe: Path | None = None,
    preferred_port: int = DEFAULT_DEBUG_PORT,
    launch_if_missing: bool = True,
    timeout: float = 25.0,
) -> EvaEndpoint:
    """确保存在一个可用的 Eva CDP 端点。

    优先复用已开调试端口的实例；否则按需拉起客户端。
    """
    existing = discover_port(preferred_port)
    if existing is not None:
        return EvaEndpoint(port=existing, exe=str(exe) if exe else None)

    if not launch_if_missing:
        raise EvaHostError("eva_not_running")

    target = exe or find_install()
    if target is None:
        raise EvaHostError("eva_not_installed")

    port = free_port(preferred_port)
    launch(target, port)
    if not wait_for_devtools(port, timeout=timeout):
        raise EvaHostError("eva_debug_port_timeout")
    return EvaEndpoint(port=port, exe=str(target))


# --------------------------------------------------------------------------
# CDP 客户端
# --------------------------------------------------------------------------
class EvaCdpClient:
    """最小 CDP 客户端：定位工作台页面并在其上下文执行 JS。"""

    def __init__(self, port: int, timeout: float = 20.0) -> None:
        self.port = port
        self.timeout = timeout
        self._ws: Any = None
        self._msg_id = 0

    # -- 连接 ---------------------------------------------------------------
    def pages(self) -> list[dict]:
        try:
            with urllib.request.urlopen(
                "http://127.0.0.1:%d/json" % self.port, timeout=5
            ) as resp:
                raw = resp.read()
            data = json.loads(raw.decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise EvaHostError("cdp_unreachable: %s" % exc) from exc
        return [p for p in data if isinstance(p, dict)]

    def find_workspace(self) -> dict | None:
        """找客服工作台页面（walle/cstools）。

        注意：`walle.xiaohongshu.com/cstools/login`（未登录页）同样命中
        WORKSPACE_URL_TOKEN，而客户端里登录页与已登录工作台**同时存在**两个
        target。实测按「第一个匹配」取会稳定选中登录页，于是 page_state 永远
        报「平台登录页 · 尚未进入客服聊天界面」，preflight 恒 FAILED。
        因此这里按「已登录优先」排序：先取 /seller/ 的页面，再退化为任意非
        login 页面，最后才回落到 login（用于如实上报未登录）。
        """
        candidates = []
        for page in self.pages():
            if page.get("type") != "page":
                continue
            url = page.get("url") or ""
            if WORKSPACE_URL_TOKEN in url:
                candidates.append(page)
        if not candidates:
            return None
        logged_in = [page for page in candidates
                     if "/login" not in (page.get("url") or "")
                     and "/seller/" in (page.get("url") or "")]
        if logged_in:
            return logged_in[0]
        not_login = [page for page in candidates
                     if "/login" not in (page.get("url") or "")]
        if not_login:
            return not_login[0]
        return candidates[0]

    def connect(self) -> dict:
        target = self.find_workspace()
        if target is None:
            raise EvaHostError("workspace_not_open")
        try:
            from websocket import create_connection  # type: ignore
        except ImportError as exc:  # pragma: no cover - 依赖缺失
            raise EvaHostError("websocket_client_missing") from exc
        # Chrome 111+ 需要 origin 白名单；suppress_origin 可免去服务端配置
        self._ws = create_connection(
            target["webSocketDebuggerUrl"],
            timeout=self.timeout,
            suppress_origin=True,
        )
        self._call("Runtime.enable")
        return target

    def close(self) -> None:
        if self._ws is not None:
            try:
                self._ws.close()
            except Exception:  # noqa: BLE001 - 关闭失败不影响主流程
                pass
            self._ws = None

    def __enter__(self) -> "EvaCdpClient":
        self.connect()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    # -- 底层调用 -----------------------------------------------------------
    def _call(self, method: str, params: dict | None = None) -> dict:
        if self._ws is None:
            raise EvaHostError("cdp_not_connected")
        self._msg_id += 1
        mid = self._msg_id
        self._ws.send(json.dumps({
            "id": mid, "method": method, "params": params or {},
        }))
        while True:
            raw = self._ws.recv()
            if not raw:
                raise EvaHostError("cdp_closed")
            msg = json.loads(raw)
            if msg.get("id") == mid:
                return msg

    def evaluate(self, expression: str, await_promise: bool = False) -> Any:
        """执行 JS 并返回 by-value 结果。"""
        params = {"expression": expression, "returnByValue": True}
        if await_promise:
            params["awaitPromise"] = True
        reply = self._call("Runtime.evaluate", params)
        result = reply.get("result") or {}
        if result.get("exceptionDetails"):
            detail = result["exceptionDetails"]
            text = (detail.get("exception") or {}).get("description") or detail.get("text")
            raise EvaHostError("js_exception: %s" % (text or "unknown"))
        inner = result.get("result") or {}
        return inner.get("value")

    # -- 业务封装 -----------------------------------------------------------
    def run_reader(self, reader_js: str, action: str, cfg: dict | None = None,
                   account_js: str = "function(){return null;}") -> dict:
        """把 reader IIFE 注入页面执行，返回契约字典。"""
        payload = json.dumps(cfg or {})
        expr = (
            "(function(){try{var r=(%s)(%s,%s,%s);"
            "return JSON.stringify({ok:true,result:r});}"
            "catch(e){return JSON.stringify({ok:false,err:String((e&&e.message)||e)});}})()"
            % (reader_js, json.dumps(action), payload, account_js)
        )
        raw = self.evaluate(expr)
        if not isinstance(raw, str):
            raise EvaHostError("reader_no_result")
        data = json.loads(raw)
        if not data.get("ok"):
            raise EvaHostError("reader_failed: %s" % data.get("err"))
        result = data.get("result")
        if not isinstance(result, dict):
            raise EvaHostError("reader_bad_envelope")
        return result

    def snapshot(self) -> dict:
        """读取工作台当前状态的**人可读**快照（会话列表 + 消息正文）。

        与 reader 的 events（只含 id，给 fleet 用）不同，这里返回正文，
        供诊断脚本 / 人工核对 / 未来的独立接待服务使用。
        """
        js = r"""(function(){
          function txt(el){ return el ? (el.innerText||el.textContent||'').replace(/\s+/g,' ').trim() : ''; }
          var out = {title: document.title, url: location.href,
                     conversations: [], current: null, messages: [], input: null, sendReady: false};
          var items = document.querySelectorAll('.chat-item[data-key]');
          for (var i = 0; i < items.length && out.conversations.length < 50; i++) {
            var el = items[i];
            var nameEl = el.querySelector('.right-top p');
            var lastEl = el.querySelector('.right p:not(.right-top p)');
            out.conversations.push({
              conversation_id: el.getAttribute('data-key') || '',
              buyer: nameEl ? (nameEl.getAttribute('title') || txt(nameEl)).trim() : '',
              preview: txt(el.querySelector('.right')).slice(0, 60),
              active: (el.className||'').toString().indexOf('active') >= 0,
              unread: (el.querySelector('[class*=unread], [class*=badge]') ? 1 : 0)
            });
          }
          var active = document.querySelector('.chat-item.active') ||
                       document.querySelector('.chat-item[data-key]');
          if (active) out.current = active.getAttribute('data-key') || '';
          var carriers = document.querySelectorAll('.message-bubble-carrier');
          for (var j = 0; j < carriers.length && out.messages.length < 200; j++) {
            var c = carriers[j];
            var col = c.closest ? c.closest('.message-bubble-column') : null;
            var colCls = col ? (col.className||'').toString() : '';
            var self = (c.getAttribute('data-self') || '') === 'self';
            var sender = c.getAttribute('data-sender-type') || '';
            out.messages.push({
              message_id: c.id || '',
              text: txt(c).slice(0, 300),
              outbound: self || colCls.indexOf('--right') >= 0,
              sender_type: sender,
              msg_type: c.getAttribute('data-msg-type') || '',
              timestamp: parseInt(c.getAttribute('data-timestamp') || '0', 10) || 0,
              system: sender === 'system' || sender === 'bot' || colCls.indexOf('--center') >= 0
            });
          }
          var ta = document.querySelector('#jarvis-reply-textarea');
          out.input = ta ? ta.value : null;
          var btn = null;
          document.querySelectorAll('button').forEach(function(b){
            if ((b.textContent||'').trim() === '发送') btn = b;
          });
          out.sendReady = !!(btn && !btn.disabled &&
                             (btn.className||'').toString().indexOf('disabled') < 0);
          return JSON.stringify(out);
        })()"""
        raw = self.evaluate(js)
        if not isinstance(raw, str):
            raise EvaHostError("snapshot_no_result")
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise EvaHostError("snapshot_bad_payload")
        return data

    def send_text(self, text: str, settle: float = 1.2) -> dict:
        """填入输入框并点击「发送」，确认新消息落地。"""
        fill = """(function(){
          var ta=document.querySelector('#jarvis-reply-textarea');
          if(!ta) return JSON.stringify({ok:false,err:'no_textarea'});
          ta.focus();
          var setter=Object.getOwnPropertyDescriptor(window.HTMLTextAreaElement.prototype,'value').set;
          setter.call(ta,%s);
          ta.dispatchEvent(new Event('input',{bubbles:true}));
          ta.dispatchEvent(new Event('change',{bubbles:true}));
          return JSON.stringify({ok:true,value:ta.value});
        })()""" % json.dumps(text)
        filled = self.evaluate(fill)
        filled_data = json.loads(filled) if isinstance(filled, str) else {"ok": False}
        if not filled_data.get("ok"):
            return {"ok": False, "stage": "fill", "detail": filled_data}

        time.sleep(settle)

        click = """(function(){
          var btns=Array.prototype.slice.call(document.querySelectorAll('button'));
          var send=btns.filter(function(b){return (b.textContent||'').trim()==='发送';})[0];
          if(!send) return JSON.stringify({ok:false,err:'no_send_button'});
          if(send.disabled||(send.className||'').toString().indexOf('disabled')>=0)
            return JSON.stringify({ok:false,err:'send_disabled'});
          send.click();
          return JSON.stringify({ok:true});
        })()"""
        clicked = self.evaluate(click)
        clicked_data = json.loads(clicked) if isinstance(clicked, str) else {"ok": False}
        if not clicked_data.get("ok"):
            return {"ok": False, "stage": "click", "detail": clicked_data}
        return {"ok": True, "text": text}


class CdpPageAdapter:
    """把 CDP 端点伪装成 QtWebEngine page，供自动回复发送链路复用。

    背景：``ui/reception_auto_reply.py`` 的输入/提交/发送全部经由
    ``page.runJavaScript(script, callback)``（13 处），并且 page 只从
    ``OwnedNativeReplyTransport._page(browser)`` 一个地方取得。因此只要在那一处
    返回本适配器，小红书就能复用整条已验证的发送链路，无需任何分支复制。

    只实现链路实际用到的接口：
      * ``runJavaScript(script, callback)`` —— 同步执行、回调一次
      * ``profile()`` —— 返回 None（托管通道没有 Qt profile）

    连接按需建立并复用；任一异常都以 ``callback(None)`` 收尾，
    让上层既有的「未确认发送」保护逻辑照常生效。
    """

    def __init__(self, port: int, timeout: float = 20.0) -> None:
        self.port = port
        self.timeout = timeout
        self._client: EvaCdpClient | None = None

    def _ensure(self) -> EvaCdpClient:
        if self._client is None:
            client = EvaCdpClient(self.port, timeout=self.timeout)
            client.connect()
            self._client = client
        return self._client

    def runJavaScript(self, script: str, callback: Callable[[Any], None] | None = None) -> Any:
        value: Any = None
        try:
            value = self._ensure().evaluate(script)
        except Exception:  # noqa: BLE001 - 统一转成 None 交由上层判定未确认
            value = None
            self.close()
        if callback is not None:
            callback(value)
        return value

    @staticmethod
    def profile() -> None:
        return None

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    @property
    def is_connected(self) -> bool:
        return self._client is not None


# --------------------------------------------------------------------------
# 便捷入口
# --------------------------------------------------------------------------
def probe(timeout: float = 20.0) -> dict:
    """诊断用：返回客户端/通道/工作台页面的当前状态。"""
    report: dict[str, Any] = {"exe": str(find_install() or ""), "port": None,
                              "workspace": None, "error": None}
    try:
        endpoint = ensure_endpoint(launch_if_missing=False)
    except EvaHostError as exc:
        report["error"] = str(exc)
        return report
    report["port"] = endpoint.port
    try:
        with EvaCdpClient(endpoint.port, timeout=timeout) as client:
            target = client.find_workspace()
            report["workspace"] = (target or {}).get("url")
    except EvaHostError as exc:
        report["error"] = str(exc)
    return report


def read_reader_source(path: Path | None = None) -> str:
    """读取 reader JS 源码。"""
    source = path or (Path(__file__).resolve().parent
                      / "reception_xiaohongshu_native_ingress.js")
    return source.read_text(encoding="utf-8")


def run_action(action: str, cfg: dict | None = None,
               reader_path: Path | None = None,
               account_js: str = "function(){return null;}") -> dict:
    """一次性执行某个 reader 动作（便于脚本与测试）。"""
    endpoint = ensure_endpoint()
    with EvaCdpClient(endpoint.port) as client:
        return client.run_reader(read_reader_source(reader_path), action, cfg, account_js)


__all__ = [
    "EvaCdpClient", "EvaEndpoint", "EvaHostError",
    "discover_port", "ensure_endpoint", "find_install", "free_port",
    "launch", "probe", "read_reader_source", "run_action", "wait_for_devtools",
    "DEFAULT_DEBUG_PORT", "WORKSPACE_URL_TOKEN",
]
