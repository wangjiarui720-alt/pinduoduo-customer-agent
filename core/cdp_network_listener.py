"""
CDP 网络监听器
监听浏览器页面发出的 /plateau/sync/message 请求，拦截响应，把消息写入 Inbox。
不需要自己调用接口，浏览器页面会自动轮询，我们只需要"偷听"。
"""
import json
import time
import threading
import urllib.request
from datetime import datetime
from typing import Optional, Callable

try:
    from websocket import create_connection
except ImportError:
    create_connection = None


class CdpNetworkListener:
    """监听 CDP 网络请求，拦截 /plateau/sync/message 响应。"""

    def __init__(self, cdp_port: int = 9222):
        self.cdp_port = cdp_port
        self.tab_ws_url = None
        self.ws = None
        self.running = False
        self.on_message_callback: Optional[Callable] = None
        self._request_id = 0
        self._pending_requests = {}  # requestId -> url

    def _next_id(self) -> int:
        self._request_id += 1
        return self._request_id

    def find_pdd_tab(self) -> bool:
        """找到拼多多客服后台标签页。"""
        try:
            resp = urllib.request.urlopen(f"http://localhost:{self.cdp_port}/json", timeout=5)
            tabs = json.loads(resp.read())
            for t in tabs:
                if "pinduoduo.com/chat-merchant" in t.get("url", ""):
                    self.tab_ws_url = t.get("webSocketDebuggerUrl")
                    self._debug(f"找到标签页: {t.get('title')}")
                    return True
            self._debug("找不到拼多多标签页")
            return False
        except Exception as e:
            self._debug(f"找不到标签页: {e}")
            return False

    def _debug(self, msg: str):
        """写调试日志。"""
        try:
            import os
            from datetime import datetime
            log_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "temp", "cdp_listener_debug.log")
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            with open(log_path, "a", encoding="utf-8") as f:
                f.write(f"[{datetime.now()}] [NetworkListener] {msg}\n")
        except Exception:
            pass

    def connect(self) -> bool:
        """连接到标签页的 CDP WebSocket。"""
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
        """发送 CDP 命令，返回请求 ID。"""
        cmd_id = self._next_id()
        msg = {"id": cmd_id, "method": method}
        if params:
            msg["params"] = params
        self.ws.send(json.dumps(msg))
        return cmd_id

    def _get_response_body(self, request_id: str) -> str:
        """获取响应体。"""
        cmd_id = self._send_command("Network.getResponseBody", {"requestId": request_id})
        # 等待响应
        timeout = time.time() + 5
        while time.time() < timeout:
            try:
                self.ws.settimeout(1)
                result = json.loads(self.ws.recv())
                if result.get("id") == cmd_id:
                    return result.get("result", {}).get("body", "")
            except Exception:
                continue
        return ""

    def start(self):
        """启动监听，自动重连。"""
        self.running = True
        while self.running:
            try:
                if not self.connect():
                    self._debug("连接失败，3秒后重试...")
                    time.sleep(3)
                    continue

                # 启用 Network 域
                self._send_command("Network.enable")
                self._debug("Network.enable 已发送")
                self._debug("开始监听 /plateau/sync/message...")

                while self.running:
                    try:
                        self.ws.settimeout(1)
                        result = json.loads(self.ws.recv())
                        method = result.get("method", "")
                        params = result.get("params", {})

                        if method == "Network.webSocketCreated":
                            url = params.get("url", "")
                            self._debug(f"[WS建立] {url}")

                        elif method == "Network.webSocketFrameReceived":
                            response = params.get("response", {})
                            data = response.get("data", "")
                            opcode = response.get("opcode", "")
                            self._debug(f"[WS接收] opcode={opcode} data={data[:200]}")
                            # 解析 WebSocket 消息
                            if self.on_message_callback:
                                try:
                                    # WebSocket 消息可能是二进制的，先尝试解析
                                    self.on_message_callback({"ws_data": data})
                                except Exception as e:
                                    self._debug(f"[WS解析失败] {e}")

                        elif method == "Network.webSocketFrameSent":
                            response = params.get("response", {})
                            data = response.get("data", "")
                            opcode = response.get("opcode", "")
                            self._debug(f"[WS发送] opcode={opcode} data={data[:200]}")

                        elif method == "Network.requestWillBeSent":
                            req_id = params.get("requestId", "")
                            request = params.get("request", {})
                            url = request.get("url", "")
                            if "/plateau/sync/message" in url:
                                self._pending_requests[req_id] = url
                                self._debug(f"[HTTP捕获] {url}")

                        elif method == "Network.responseReceived":
                            req_id = params.get("requestId", "")
                            if req_id in self._pending_requests:
                                # 获取响应体
                                body = self._get_response_body(req_id)
                                if body:
                                    self._debug(f"[HTTP响应] {body[:300]}")
                                    # 解析消息
                                    try:
                                        data = json.loads(body)
                                        if self.on_message_callback:
                                            self.on_message_callback(data)
                                    except Exception as e:
                                        self._debug(f"[HTTP解析失败] {e}")
                                del self._pending_requests[req_id]

                    except Exception as e:
                        if "timed out" not in str(e):
                            self._debug(f"监听错误，准备重连: {e}")
                        continue

            except Exception as e:
                self._debug(f"连接异常，3秒后重试: {e}")
                time.sleep(3)

    def stop(self):
        """停止监听。"""
        self.running = False
        if self.ws:
            self.ws.close()


if __name__ == "__main__":
    listener = CdpNetworkListener()
    try:
        listener.start()
    except KeyboardInterrupt:
        listener.stop()
        print("[网络监听] 已停止")
