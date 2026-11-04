"""
CDP 页面 DOM 消息读取器
通过 CDP 执行 JavaScript，直接从拼多多客服后台页面读取消息列表。
"""
import json
import time
import urllib.request
from datetime import datetime

try:
    from websocket import create_connection
except ImportError:
    create_connection = None


class CdpDomReader:
    """从页面 DOM 读取消息。"""

    def __init__(self, cdp_port: int = 9222):
        self.cdp_port = cdp_port
        self.tab_ws_url = None
        self.ws = None
        self._request_id = 0

    def _debug(self, msg: str):
        try:
            import os
            log_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "temp", "cdp_listener_debug.log")
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.now()}] [DomReader] {msg}\n")
        except Exception:
            pass

    def find_pdd_tab(self) -> bool:
        try:
            resp = urllib.request.urlopen(f"http://localhost:{self.cdp_port}/json", timeout=5)
            tabs = json.loads(resp.read())
            for t in tabs:
                if "pinduoduo.com/chat-merchant" in t.get("url", ""):
                    self.tab_ws_url = t.get("webSocketDebuggerUrl")
                    self._debug(f"找到标签页: {t.get('title')}")
                    return True
            return False
        except Exception as e:
            self._debug(f"找不到标签页: {e}")
            return False

    def connect(self) -> bool:
        if not self.tab_ws_url:
            if not self.find_pdd_tab():
                return False
        try:
            self.ws = create_connection(self.tab_ws_url, timeout=10)
            self._debug("CDP 连接成功")
            return True
        except Exception as e:
            self._debug(f"CDP 连接失败: {e}")
            return False

    def _send_command(self, method: str, params: dict = None) -> int:
        self._request_id += 1
        cmd_id = self._request_id
        msg = {"id": cmd_id, "method": method}
        if params:
            msg["params"] = params
        self.ws.send(json.dumps(msg))
        return cmd_id

    def evaluate_js(self, expression: str) -> str:
        """执行 JavaScript 并返回结果。"""
        cmd_id = self._send_command("Runtime.evaluate", {
            "expression": expression,
            "returnByValue": True
        })
        timeout = time.time() + 5
        while time.time() < timeout:
            try:
                self.ws.settimeout(1)
                result = json.loads(self.ws.recv())
                if result.get("id") == cmd_id:
                    return result.get("result", {}).get("result", {}).get("value", "")
            except Exception:
                continue
        return ""

    def is_connected(self) -> bool:
        """检测连接是否正常。"""
        if not self.ws:
            return False
        try:
            self.ws.settimeout(0.5)
            # 尝试接收，有数据就丢了，没数据就超时
            try:
                self.ws.recv()
            except Exception:
                pass
            return True
        except Exception:
            return False

    def read_messages(self) -> list:
        """从页面读取消息列表。"""
        self._debug("read_messages 开始")
        # 读取消息会话列表
        js = """
        (function() {
            // 找会话列表项
            const items = document.querySelectorAll('[class*="session-item"], [class*="conversation-item"], [class*="chat-item"]');
            const result = [];
            items.forEach((item, i) => {
                if (i < 10) {
                    result.push({
                        text: item.innerText.substring(0, 200)
                    });
                }
            });
            return JSON.stringify(result);
        })()
        """
        data = self.evaluate_js(js)
        self._debug(f"evaluate_js 返回: {data[:100]}")
        try:
            result = json.loads(data)
            self._debug(f"解析成功，共 {len(result)} 条")
            return result
        except Exception as e:
            self._debug(f"解析失败: {e}")
            return []


if __name__ == "__main__":
    reader = CdpDomReader()
    if reader.connect():
        print("读取消息...")
        messages = reader.read_messages()
        print(f"共 {len(messages)} 条")
        for i, m in enumerate(messages):
            print(f"  [{i}] {m.get('text', '')[:100]}")
