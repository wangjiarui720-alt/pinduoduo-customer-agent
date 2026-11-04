"""Persist browser ownership separately from platform authentication and AI policy.

The registry contains paths/identities, never cookies or credentials. A stored
binding is not evidence that the browser is currently authenticated.
"""
from __future__ import annotations

import hashlib
import json
import os
import socket
import threading
import uuid
from pathlib import Path

_LOCK = threading.RLock()
DEFAULT_PATH = Path(__file__).resolve().parents[1] / "runtime" / "shop_sessions.json"


def verified_identity(info: dict, expected_shop_id="", expected_user_id="") -> dict:
    shop_id = str(info.get("shop_id") or "").strip()
    user_id = str(info.get("user_id") or "").strip()
    if not info.get("success") or not shop_id or not user_id:
        raise ValueError("店铺身份未确认，请完成平台登录后重试")
    if shop_id.startswith("shop_") or user_id in {"-1", "0"}:
        raise ValueError("平台返回的店铺或客服身份无效")
    if expected_shop_id and shop_id != str(expected_shop_id):
        raise ValueError("登录店铺与当前店铺不一致，已停止绑定")
    if expected_user_id and user_id != str(expected_user_id):
        raise ValueError("登录客服与当前账号不一致，已停止绑定")
    return {"channel_name": "pinduoduo", "shop_id": shop_id, "user_id": user_id,
            "shop_name": str(info.get("shop_name") or shop_id),
            "username": str(info.get("username") or user_id),
            "account_type": info.get("account_type") or "unknown",
            "password": "", "cookies": None}


class ShopSessionRegistry:
    def __init__(self, path=DEFAULT_PATH):
        self.path = Path(path)

    def _read(self):
        if not self.path.exists():
            return {}
        data = json.loads(self.path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("店铺浏览器绑定文件格式错误")
        return data

    def _write(self, data):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(self.path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)

    def create(self):
        """Allocate a stable provisional profile; no fake platform shop is created."""
        with _LOCK:
            data = self._read()
            session_id = uuid.uuid4().hex
            used = {int(item["cdp_port"]) for item in data.values()}
            start = int(hashlib.sha256(session_id.encode()).hexdigest()[:8], 16) % 1000
            for offset in range(1000):
                port = 19222 + (start + offset) % 1000
                if port in used:
                    continue
                try:
                    with socket.socket() as probe:
                        probe.bind(("127.0.0.1", port))
                except OSError:
                    continue
                break
            else:
                raise RuntimeError("没有可用的店铺浏览器端口")
            binding = {"session_id": session_id, "cdp_port": port,
                       "profile_dir": str(self.path.parent / "browser_profiles" / session_id),
                       "channel_name": "pinduoduo", "shop_id": "", "user_id": ""}
            data[session_id] = binding
            self._write(data)
            return dict(binding)

    def bind(self, session_id, identity):
        verified_identity({**identity, "success": True})
        with _LOCK:
            data = self._read()
            binding = data[session_id]
            if binding.get("shop_id") and (binding["shop_id"], binding["user_id"]) != (identity["shop_id"], identity["user_id"]):
                raise ValueError("浏览器目录已绑定其他店铺账号")
            # Re-login replaces the active binding but preserves old profile files.
            for key, item in data.items():
                if key != session_id and (item.get("shop_id"), item.get("user_id")) == (identity["shop_id"], identity["user_id"]):
                    item["superseded"] = True
            import time
            binding.update(shop_id=identity["shop_id"], user_id=identity["user_id"], superseded=False,
                           username=identity.get("username", ""), verified_at=time.time())
            self._write(data)
            return dict(binding)

    def find(self, shop_id, user_id=None):
        with _LOCK:
            items = [item for item in self._read().values()
                     if item.get("shop_id") == str(shop_id) and not item.get("superseded")
                     and (user_id is None or item.get("user_id") == str(user_id))]
            if len(items) > 1:
                raise ValueError("该店铺存在多个客服账号，请指定客服身份")
            return dict(items[0]) if items else None

    def find_username(self, username):
        with _LOCK:
            items = [item for item in self._read().values() if item.get("username") == username
                     and item.get("shop_id") and not item.get("superseded")]
            if len(items) > 1:
                raise ValueError("客服名称对应多个店铺账号，请指定店铺身份")
            return dict(items[0]) if items else None


IDENTITY_SCRIPT = r"""(() => {
    if (location.hostname !== 'mms.pinduoduo.com') return JSON.stringify({success:false});
    if (/login|passport/i.test(location.pathname)) return JSON.stringify({success:false});
    try {
        const u = JSON.parse(localStorage.getItem('userinfo') || '{}');
        const mall = u.mall || {};
        const shopId = mall.mall_id || u.mall_id;
        const uid = u.id;
        const workspace = document.querySelector('[class*="session-list"], [class*="chat-list"], [class*="conversation"]');
        return JSON.stringify({success: !!(shopId && uid && workspace), shop_id:shopId,
            user_id:uid, shop_name:mall.mall_name, username:u.username,
            account_type: u.is_sub === true || String(u.username || '').includes(':') ? 'sub' : 'unknown'});
    } catch (_) { return JSON.stringify({success:false}); }
})()"""


def read_browser_identity(port, expected_shop_id="", expected_user_id=""):
    from core.cdp_dom_reader import CdpDomReader
    reader = CdpDomReader(cdp_port=port)
    try:
        if not reader.connect():
            raise ValueError("店铺浏览器未连接，请打开平台登录页")
        identity = verified_identity(json.loads(reader.evaluate_js(IDENTITY_SCRIPT) or "{}"),
                                     expected_shop_id, expected_user_id)
        # Reuse the application's existing login validation. LocalStorage alone
        # can survive expiry, and cannot authenticate the existing message engine.
        command = reader._send_command("Network.getCookies", {"urls": ["https://mms.pinduoduo.com/"]})
        import time
        deadline = time.monotonic() + 6
        cookie_rows = []
        while time.monotonic() < deadline:
            response = json.loads(reader.ws.recv())
            if response.get("id") == command:
                cookie_rows = response.get("result", {}).get("cookies", [])
                break
        cookies = {row["name"]: row["value"] for row in cookie_rows if row.get("name")}
        if not any(cookies.get(name) for name in ("PASS_ID", "JSESSIONID")):
            raise ValueError("登录凭据已失效，请重新登录")
        from Channel.pinduoduo.utils.API.get_user_info import GetUserInfo
        cookies_json = json.dumps(cookies)
        current = GetUserInfo(cookies_json).get_user_info()
        if not current or str(current[0]) != identity["user_id"] or str(current[2]) != identity["shop_id"]:
            raise ValueError("平台身份校验失败，请重新登录对应店铺")
        identity["cookies"] = cookies_json
        return identity
    finally:
        if reader.ws is not None:
            reader.ws.close()
