"""
CDP 浏览器页面发送消息模块
通过 CDP 执行 JS，在拼多多客服页面里模拟发送消息。
"""
import json
import time
import urllib.request
from typing import Optional


class CdpMessageSender:
    """通过 CDP 在浏览器页面里发送客服消息。"""

    def __init__(self, cdp_port: int = 9222):
        self.cdp_port = cdp_port
        self.ws = None
        self.tab_ws_url = None
        self._request_id = 0

    def _debug(self, msg: str):
        try:
            from core.cdp_dom_reader import _debug_log
            _debug_log(f"[CdpSender] {msg}")
        except Exception:
            pass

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
            return False
        except Exception as e:
            self._debug(f"找不到标签页: {e}")
            return False

    def connect(self) -> bool:
        """连接 CDP。"""
        if not self.tab_ws_url:
            if not self.find_pdd_tab():
                return False
        try:
            from websocket import create_connection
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
        timeout = time.time() + 8
        while time.time() < timeout:
            try:
                self.ws.settimeout(1)
                result = json.loads(self.ws.recv())
                if result.get("id") == cmd_id:
                    return result.get("result", {}).get("result", {}).get("value", "")
            except Exception:
                continue
        return ""

    def send_message(self, buyer_name: str, content: str) -> bool:
        """
        在客服页面里给指定买家发送消息。
        步骤：
        1. 找到买家会话并点击
        2. 找到输入框，输入文字
        3. 点击发送按钮
        """
        try:
            # 先点击对应买家的会话
            click_js = f"""
(() => {{
    // 找到所有会话项
    const items = document.querySelectorAll('[class*="session"], [class*="conversation"], [class*="chat-item"]');
    for (const item of items) {{
        if (item.textContent.includes('{buyer_name}')) {{
            item.click();
            return true;
        }}
    }}
    return false;
}})()
            """
            click_result = self.evaluate_js(click_js)
            self._debug(f"点击会话结果: {click_result}")

            time.sleep(1)

            # 找到输入框，输入文字
            input_js = f"""
(() => {{
    // 找到输入框
    const input = document.querySelector('textarea, [contenteditable="true"], [class*="input"]');
    if (!input) return '未找到输入框';
    
    // 设置值
    if (input.tagName === 'TEXTAREA' || input.tagName === 'INPUT') {{
        input.value = {json.dumps(content)};
        input.dispatchEvent(new Event('input', {{ bubbles: true }}));
    }} else {{
        input.innerText = {json.dumps(content)};
        input.dispatchEvent(new Event('input', {{ bubbles: true }}));
    }}
    return '输入成功';
}})()
            """
            input_result = self.evaluate_js(input_js)
            self._debug(f"输入结果: {input_result}")

            time.sleep(0.5)

            # 点击发送按钮
            send_js = """
(() => {
    // 找到发送按钮
    const buttons = document.querySelectorAll('button, [class*="send"], [class*="btn"]');
    for (const btn of buttons) {
        if (btn.textContent.includes('发送') || btn.className.includes('send')) {
            btn.click();
            return '发送成功';
        }
    }
    return '未找到发送按钮';
})()
            """
            send_result = self.evaluate_js(send_js)
            self._debug(f"发送结果: {send_result}")

            return "成功" in send_result or "发送成功" in send_result

        except Exception as e:
            self._debug(f"发送消息失败: {e}")
            return False


def send_reply_via_browser(buyer_name: str, content: str) -> bool:
    """
    便捷函数：通过浏览器页面发送回复。
    """
    sender = CdpMessageSender()
    if not sender.connect():
        return False
    try:
        return sender.send_message(buyer_name, content)
    finally:
        try:
            sender.ws.close()
        except Exception:
            pass
