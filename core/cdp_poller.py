"""
CDP 消息轮询服务
通过 Chrome CDP 在浏览器页面里执行 fetch 请求，调用 /plateau/sync/message。
不需要自己处理 anti_content，浏览器自动带上。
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


class CdpMessagePoller:
    """通过 CDP 轮询拼多多客服消息。"""

    def __init__(self, cdp_port: int = 9222):
        self.cdp_port = cdp_port
        self.tab_ws_url = None
        self.ws = None
        self.running = False
        self.poll_interval = 5  # 5 秒轮询一次
        self.seq_cursors = {}  # seq_type -> seq_id
        self.on_message_callback: Optional[Callable] = None
        self._request_id = 0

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
                    print(f"[轮询] 找到标签页: {t.get('title')}")
                    return True
            return False
        except Exception as e:
            print(f"[轮询] 找不到标签页: {e}")
            return False

    def connect(self) -> bool:
        """连接到标签页的 CDP WebSocket。"""
        if not self.tab_ws_url:
            if not self.find_pdd_tab():
                return False
        try:
            self.ws = create_connection(self.tab_ws_url, timeout=10)
            print("[轮询] CDP 连接成功")
            return True
        except Exception as e:
            print(f"[轮询] CDP 连接失败: {e}")
            return False

    def _send_command(self, method: str, params: dict = None) -> dict:
        """发送 CDP 命令并等待响应。"""
        cmd_id = self._next_id()
        msg = {"id": cmd_id, "method": method}
        if params:
            msg["params"] = params
        self.ws.send(json.dumps(msg))

        # 等待响应
        while True:
            result = json.loads(self.ws.recv())
            if result.get("id") == cmd_id:
                return result
            # 跳过事件
            continue

    def execute_fetch(self, url: str, method: str = "POST", body: dict = None) -> dict:
        """在浏览器页面里执行 fetch 请求。"""
        body_json = json.dumps(body) if body else "{}"
        js_code = f"""
        (async () => {{
            const resp = await fetch("{url}", {{
                method: "{method}",
                headers: {{"Content-Type": "application/json"}},
                body: JSON.stringify({body_json})
            }});
            const data = await resp.json();
            return JSON.stringify(data);
        }})()
        """
        result = self._send_command("Runtime.evaluate", {
            "expression": js_code,
            "awaitPromise": True,
            "returnByValue": True
        })
        value = result.get("result", {}).get("result", {}).get("value", "")
        if value:
            return json.loads(value)
        return {}

    def get_init_state(self) -> dict:
        """获取初始同步游标。"""
        url = "https://mms.pinduoduo.com/plateau/sync/get_init_state"
        return self.execute_fetch(url, "POST", {})

    def poll_messages(self) -> list:
        """轮询新消息。"""
        # 先用 seq_type=1 的游标
        sync_key = []
        for seq_type, seq_id in self.seq_cursors.items():
            sync_key.append({"seq_type": seq_type, "seq_id": seq_id})

        if not sync_key:
            # 第一次，先获取初始状态
            init = self.get_init_state()
            print(f"[轮询] 初始状态: {json.dumps(init)[:200]}")
            result = init.get("result", {})
            init_values = result.get("init_sync_value", [])
            for v in init_values:
                self.seq_cursors[v["seq_type"]] = v["seq_id"]
            sync_key = [{"seq_type": v["seq_type"], "seq_id": v["seq_id"]} for v in init_values]

        if not sync_key:
            return []

        # 调用同步接口
        url = "https://mms.pinduoduo.com/plateau/sync/message"
        body = {"sync_key": sync_key}
        resp = self.execute_fetch(url, "POST", body)
        # print(f"[轮询] 响应: {json.dumps(resp)[:300]}")

        messages = []
        result = resp.get("result", {})
        sync_data = result.get("sync_data", [])
        for item in sync_data:
            seq_type = item.get("seq_type")
            seq_id = item.get("seq_id")
            data = item.get("data", [])
            has_more = item.get("has_more", False)

            # 更新游标
            if seq_type is not None:
                self.seq_cursors[seq_type] = seq_id

            # 解析消息
            for msg in data:
                messages.append(msg)

        return messages

    def start(self):
        """启动轮询。"""
        if not self.connect():
            return

        self.running = True
        print(f"[轮询] 启动，每 {self.poll_interval} 秒轮询一次")

        while self.running:
            try:
                messages = self.poll_messages()
                if messages:
                    print(f"[轮询] 收到 {len(messages)} 条新消息")
                    for msg in messages:
                        print(f"  - {str(msg)[:200]}")
                    if self.on_message_callback:
                        self.on_message_callback(messages)
            except Exception as e:
                print(f"[轮询] 错误: {e}")
                # 断线重连
                time.sleep(2)
                self.connect()

            time.sleep(self.poll_interval)

    def stop(self):
        """停止轮询。"""
        self.running = False
        if self.ws:
            self.ws.close()


if __name__ == "__main__":
    poller = CdpMessagePoller()
    try:
        poller.start()
    except KeyboardInterrupt:
        poller.stop()
        print("[轮询] 已停止")
