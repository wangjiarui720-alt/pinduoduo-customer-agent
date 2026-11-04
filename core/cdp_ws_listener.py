"""
拼多多客服 WebSocket CDP 监听器
用 Chrome DevTools Protocol 监听浏览器里的 WebSocket，
不需要自己实现 Titan 认证，直接复用已登录的会话。
"""
import json
import time
import threading
from datetime import datetime
from typing import Optional, Dict, List
from dataclasses import dataclass, field

try:
    from websocket import create_connection
except ImportError:
    create_connection = None


@dataclass
class WebSocketConnection:
    """单个 WebSocket 连接的诊断信息。"""
    shop_id: str = ""
    tab_id: str = ""
    tab_url: str = ""
    websocket_url: str = ""
    connection_state: str = "DISCONNECTED"  # CREATED/OPEN/CLOSED/ERROR
    last_message_time: Optional[datetime] = None
    message_count: int = 0
    created_at: Optional[datetime] = None


class CdpWebSocketListener:
    """通过 Chrome CDP 监听 WebSocket 消息。"""

    def __init__(self, cdp_host: str = "localhost", cdp_port: int = 9222):
        self.cdp_host = cdp_host
        self.cdp_port = cdp_port
        self.ws_conn = None
        self.request_id = 0
        self.connections: Dict[str, WebSocketConnection] = {}  # ws_url -> connection
        self.running = False
        self._lock = threading.Lock()
        self.on_message_callback = None  # callback(shop_id, message_data)

    def _next_id(self) -> int:
        self.request_id += 1
        return self.request_id

    def _send(self, method: str, params: dict = None) -> dict:
        """发送 CDP 命令。"""
        if not self.ws_conn:
            return {}
        msg = {"id": self._next_id(), "method": method}
        if params:
            msg["params"] = params
        self.ws_conn.send(json.dumps(msg))
        # 等待响应（简化版，实际应该异步）
        result = json.loads(self.ws_conn.recv())
        return result

    def connect(self) -> bool:
        """连接到 Chrome CDP。"""
        if not create_connection:
            print("[CDP] websocket-client 未安装")
            return False
        try:
            # 获取所有 tabs
            import urllib.request
            resp = urllib.request.urlopen(f"http://{self.cdp_host}:{self.cdp_port}/json")
            tabs = json.loads(resp.read())
            print(f"[CDP] 发现 {len(tabs)} 个标签页")
            for t in tabs:
                print(f"  - {t.get('title', '')}: {t.get('url', '')}")
            return True
        except Exception as e:
            print(f"[CDP] 连接失败: {e}")
            return False

    def start_listening(self, tab_url_pattern: str = "pinduoduo"):
        """开始监听指定 URL 的标签页。"""
        # 这个方法需要在实际 Chrome 实例上运行
        # 这里只做框架，实际需要用 pycdp 或类似库
        print(f"[CDP] 开始监听 {tab_url_pattern}")
        self.running = True


def main():
    listener = CdpWebSocketListener()
    listener.connect()


if __name__ == "__main__":
    main()
