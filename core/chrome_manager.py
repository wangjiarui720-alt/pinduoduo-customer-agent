"""Chrome 后台管理器：自动启动 Chrome、扫码登录后隐藏窗口、后台运行。"""
import os
import sys
import time
import json
import subprocess
import urllib.request
from typing import Optional


class ChromeManager:
    """管理 Chrome 后台运行，扫码登录后隐藏窗口。"""

    def __init__(self, shop_id: str = "default", cdp_port: Optional[int] = None, profile_dir=None):
        self.shop_id = shop_id
        from core.shop_sessions import ShopSessionRegistry
        binding = ShopSessionRegistry().find(shop_id) if cdp_port is None else None
        if binding:
            cdp_port = binding["cdp_port"]
            profile_dir = binding["profile_dir"]
        if cdp_port is None:
            import hashlib
            port_num = 9222 + (int(hashlib.sha256(shop_id.encode()).hexdigest()[:8], 16) % 100)
            self.cdp_port = port_num
        else:
            self.cdp_port = cdp_port
        self.chrome_process: Optional[subprocess.Popen] = None
        self._chrome_path = self._find_chrome()
        self._user_data_dir = profile_dir or os.path.join(
            os.environ.get("LOCALAPPDATA", os.path.expanduser("~")),
            f"pdd-cdp-profile-{shop_id}"
        )

    def _find_chrome(self) -> Optional[str]:
        """查找 Chrome 可执行文件路径。"""
        candidates = [
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "Application", "chrome.exe"),
        ]
        for path in candidates:
            if os.path.exists(path):
                return path
        return None

    def is_running(self) -> bool:
        """检查 Chrome CDP 是否在运行。"""
        try:
            url = f"http://localhost:{self.cdp_port}/json/version"
            with urllib.request.urlopen(url, timeout=2) as resp:
                data = json.loads(resp.read())
                return "Browser" in data
        except Exception:
            return False

    def start(self, headless: bool = False) -> bool:
        """启动 Chrome。

        Args:
            headless: 是否无头模式（True=完全不可见，False=显示窗口让用户扫码登录）
        """
        if self.is_running():
            return True

        if not self._chrome_path:
            return False

        args = [
            self._chrome_path,
            f"--remote-debugging-port={self.cdp_port}",
            f"--user-data-dir={self._user_data_dir}",
            "--remote-allow-origins=*",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-extensions",
            "https://mms.pinduoduo.com/chat-merchant/index.html",
        ]

        if headless:
            args.insert(1, "--headless=new")
            args.insert(1, "--window-size=1920,1080")

        try:
            self.chrome_process = subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW if headless else 0,
            )
            # 等待 CDP 端口就绪
            for _ in range(8):  # 最多等 8 秒
                time.sleep(1)
                if self.is_running():
                    return True
            return False
        except Exception:
            return False

    def _set_window_state(self, state):
        """Only adjust the browser window reached through this session's CDP."""
        from core.cdp_dom_reader import CdpDomReader
        reader = CdpDomReader(cdp_port=self.cdp_port)
        try:
            if not reader.connect():
                return False
            def call(method, params=None):
                command = reader._send_command(method, params)
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    reply = json.loads(reader.ws.recv())
                    if reply.get("id") == command:
                        return reply.get("result", {})
                return {}
            window_id = call("Browser.getWindowForTarget").get("windowId")
            if window_id is None:
                return False
            call("Browser.setWindowBounds", {"windowId": window_id, "bounds": {"windowState": state}})
            return True
        except Exception:
            return False
        finally:
            if reader.ws is not None:
                reader.ws.close()

    def hide_window(self):
        """Minimize only this shop window; never enumerate unrelated browsers."""
        return self._set_window_state("minimized")

    def show_window(self):
        return self._set_window_state("normal")

    def check_login_status(self) -> bool:
        from core.shop_sessions import read_browser_identity, ShopSessionRegistry
        binding = ShopSessionRegistry().find(self.shop_id)
        if not binding:
            return False
        try:
            read_browser_identity(self.cdp_port, binding["shop_id"], binding["user_id"])
            return True
        except Exception:
            return False

    def ensure_ready(self, auto_hide_after_login: bool = True) -> bool:
        """确保 Chrome 已启动且已登录。

        流程：
        1. 检查 Chrome 是否在运行，没运行就启动
        2. 检查是否已登录，没登录就显示窗口让用户扫码
        3. 登录成功后自动隐藏窗口
        """
        if not self.is_running():
            # 第一次启动，显示窗口让用户扫码
            self.start(headless=False)

        # 检查登录状态
        if not self.check_login_status():
            # 没登录，显示窗口让用户扫码
            self.show_window()
            return False

        # 已登录，自动隐藏窗口
        if auto_hide_after_login:
            self.hide_window()
        return True

    def start_in_background(self, auto_hide_after_login: bool = True):
        """后台线程启动 Chrome，不阻塞主线程。"""
        import threading

        def _run():
            try:
                self.ensure_ready(auto_hide_after_login=auto_hide_after_login)
            except Exception as e:
                try:
                    from utils.logger_loguru import get_logger
                    get_logger("chrome_manager").warning(f"后台启动 Chrome 失败: {e}")
                except Exception:
                    pass

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        return thread


# 全局单例（按 shop_id 缓存）
_chrome_managers: dict[str, ChromeManager] = {}


def get_chrome_manager(shop_id: str = "default") -> ChromeManager:
    """获取指定店铺的 ChromeManager 单例。"""
    if shop_id not in _chrome_managers:
        _chrome_managers[shop_id] = ChromeManager(shop_id=shop_id)
    return _chrome_managers[shop_id]


def start_all_shops(shop_ids: list[str], auto_hide_after_login: bool = True):
    """为所有店铺后台启动 Chrome。"""
    threads = []
    for shop_id in shop_ids:
        mgr = get_chrome_manager(shop_id)
        t = mgr.start_in_background(auto_hide_after_login=auto_hide_after_login)
        threads.append(t)
    return threads
