"""Persistent ownership of embedded platform workbenches, without credentials.

Each session owns a fresh Qt WebEngine storage/cache pair.  The registry never
imports a Chrome profile or starts the old customer-service message engine.
Platform pages handle login and their native order/message/work-order UI.  A
saved profile or manually entered display name is not proof of authentication.
"""
from __future__ import annotations

import copy
import json
import math
import os
import re
import sys
import threading
import time
import uuid
from collections.abc import Mapping
from pathlib import Path
from urllib.parse import urlparse


PLATFORMS = {
    "pinduoduo": {
        "name": "拼多多",
        "entry_url": "https://mms.pinduoduo.com/chat-merchant/index.html",
        "login_url": "https://mms.pinduoduo.com/login/",
    },
    "douyin": {
        "name": "抖音",
        "entry_url": "https://im.jinritemai.com/pc_seller_v2/main/workspace",
        "login_url": "https://fxg.jinritemai.com/login/common",
    },
    # 主流电商平台：只登记官方商家接待页与官方登录页，不内置任何凭据。
    # 千牛：工作台首页能在浏览器里正常渲染（已实测：识别出店铺名/账号/导航），
    # 所以用它做店铺管理与数据入口。真正的买家聊天面板是客户端内嵌 H5
    # （market.m.taobao.com/.../Intelligent-customer-service，单会话页需 chatNick 参数），
    # 网页工作台里没有会话列表，聊天仍需在千牛客户端进行。
    "taobao": {
        "name": "淘宝",
        "entry_url": "https://qn.taobao.com/home.htm",
        "login_url": "https://login.taobao.com/member/login.jhtml",
    },
    "tmall": {
        "name": "天猫",
        "entry_url": "https://qn.taobao.com/home.htm",
        "login_url": "https://login.taobao.com/member/login.jhtml",
    },
    "jd": {
        "name": "京东",
        "entry_url": "https://kf.jd.com/",
        "login_url": "https://passport.jd.com/new/login.aspx",
    },
    "xiaohongshu": {
        "name": "小红书",
        "entry_url": "https://ark.xiaohongshu.com/app-im",
        "login_url": "https://ark.xiaohongshu.com/login",
    },
    "weidian": {
        "name": "微店",
        "entry_url": "https://d.weidian.com/",
        "login_url": "https://d.weidian.com/login",
    },
    "kuaishou": {
        "name": "快手",
        # 实测（2026-11-21 用户现场）：`s.kwaixiaodian.com/` 是**开店引导页**
        # （入驻流程 + 一堆弹窗），既不是店铺后台也不是接待页；用户必须自己
        # 点进后台、再点客服，才能到快语。这里直接把入口指向快语客服工作台
        # im.kwaixiaodian.com/pc —— 它本身就是独立的聊天应用（本项目已用 CDP
        # 实测过其 DOM，见 reception_dom「kuaishou」），登录态下直接可用，
        # 未登录会被重定向到 login_url，仍然如实报「登录页」。
        # 若登录后落回后台（s.kwaixiaodian.com/zone/home），reception_routes
        # 的 chat_handoff 会再补一次跳转到聊天页。
        "entry_url": "https://im.kwaixiaodian.com/pc",
        # 2026-11-21 用户指定：扫码登录页就用快语工作台本身。
        # 旧值 https://login.kwaixiaodian.com/ 打开的是**开店/注册**页，
        # 不是店铺登录页，扫码会把人带去入驻流程。
        "login_url": "https://im.kwaixiaodian.com/pc",
    },
    "weixin_store": {
        "name": "视频号",
        # 2026-11-21 用户指定：固定打开**客服接待页**，而不是店铺后台首页。
        # /shop 是后台整域（含 /shop/home 首页）；用户实测登录后想直达的就是
        # /shop/kf 客服页（reception_routes 里 2026-11-18 的实测注记也是这条）。
        # 注意 _CHAT_PREFIX 仍按 /shop 前缀宽匹配，避免子页变化把 fleet 卡死。
        "entry_url": "https://store.weixin.qq.com/shop/kf",
        # 2026-11-21 用户指定：扫码/登录入口也直接用客服接待页。
        # 旧值 https://store.weixin.qq.com/ 是后台根域，登录后会停在后台首页，
        # 还要用户自己点进客服——不是用户想要的「扫码自动进接待页」。
        # 未登录访问 /shop/kf 时微信会自行跳登录，登录后回到该页。
        "login_url": "https://store.weixin.qq.com/shop/kf",
    },
    "youzan": {
        "name": "有赞",
        "entry_url": "https://www.youzan.com/",
        "login_url": "https://account.youzan.com/login",
    },
}
DEFAULT_PATH = Path(__file__).resolve().parents[1] / "runtime" / "embedded_sessions.json"
_LOCK = threading.RLock()
_SESSION_KEYS = {
    "session_id", "platform", "display_name", "browser_engine", "profile_dir",
    "cache_dir", "created_at", "updated_at", "last_opened_at", "shop_id",
    "user_id", "identity_verified", "verified_at", "legacy_account",
    "auto_reply_enabled", "ai_enabled",
    # 千牛/视频号这类工作台把客服面板藏在页面里，没有固定 URL。
    # 用户在页面里走到客服面板后可以把它记下来，下次直接打开这一页。
    "custom_chat_url",
    # 2026-11-18 会话接入模式：qt_webengine=内嵌接待页（原有全部会话），
    # qianniu_hosted=千牛桌面客户端托管（淘宝/天猫，fleet 走 UIA+桥发送）。
    # 与 browser_engine 一一对应（见 _validate_session）。
    "mode",
}
_LEGACY_KEYS = {"channel_name", "shop_id", "user_id", "username", "account_id"}


def _text(value, field, *, allow_empty=False, limit=256):
    if not isinstance(value, str):
        raise ValueError(f"{field}必须是文本")
    value = value.strip()
    if (not value and not allow_empty) or len(value) > limit:
        raise ValueError(f"{field}为空或过长")
    if any(ord(char) < 32 for char in value):
        raise ValueError(f"{field}包含无效字符")
    return value


def _identifier(value, field):
    # Browser-derived IDs may be JSON numbers. Booleans and placeholder IDs are
    # deliberately excluded; an operator name is never a platform identity.
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise ValueError(f"{field}未确认")
    value = _text(str(value), field)
    if value in {"0", "-1", "unknown", "null", "None"} or value.startswith("shop_"):
        raise ValueError(f"{field}无效")
    return value


def verified_embedded_identity(identity, platform, expected_shop_id="", expected_user_id=""):
    """Validate an explicit platform-verification result, never a display name.

    Call only after an integration has verified the live platform identity.
    This function does not authenticate a browser and stores no credentials.
    The current embedded UI need not call it to open an unverified workbench.
    """
    if not isinstance(identity, Mapping) or identity.get("success") is not True:
        raise ValueError("平台身份尚未核验")
    reported_platform = identity.get("platform", identity.get("channel_name"))
    if reported_platform != platform:
        raise ValueError("身份核验平台与接待会话不一致")
    shop_id = _identifier(identity.get("shop_id"), "平台店铺 ID")
    user_id = _identifier(identity.get("user_id"), "平台客服 ID")
    if expected_shop_id and shop_id != str(expected_shop_id):
        raise ValueError("平台店铺与当前接待会话不一致")
    if expected_user_id and user_id != str(expected_user_id):
        raise ValueError("平台客服与当前接待会话不一致")
    return {"shop_id": shop_id, "user_id": user_id}


class EmbeddedSessionRegistry:
    """Atomic JSON registry; paths and platform definitions are injectable.

    ``legacy_account`` is a reference for an optional future bridge, not login
    evidence. It cannot supply the Qt profile path or enable automatic replies.
    """

    def __init__(self, path=DEFAULT_PATH, profile_root=None, platforms=None):
        self.path = Path(path).expanduser().resolve()
        self.profile_root = Path(profile_root or self.path.parent / "embedded_profiles").expanduser().resolve()
        definitions = copy.deepcopy(PLATFORMS)
        if platforms is not None:
            if not isinstance(platforms, Mapping):
                raise ValueError("平台配置格式错误")
            definitions.update(copy.deepcopy(dict(platforms)))
        self._platforms = {}
        for key, specification in definitions.items():
            if not isinstance(key, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", key):
                raise ValueError("平台标识无效")
            if not isinstance(specification, Mapping):
                raise ValueError("平台配置格式错误")
            name = _text(specification.get("name"), "平台名称", limit=80)
            url = _text(specification.get("entry_url"), "平台接待地址", limit=2048)
            parsed = urlparse(url)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                raise ValueError("平台接待地址必须是明确配置的 HTTPS 地址")
            login_url = _text(specification.get("login_url", url), "平台登录地址", limit=2048)
            login = urlparse(login_url)
            if login.scheme != "https" or not login.hostname or login.username or login.password:
                raise ValueError("平台登录地址必须是明确配置的 HTTPS 地址")
            self._platforms[key] = {"name": name, "entry_url": url, "login_url": login_url}
        # Hot read cache. The registry is read synchronously on every CDP status
        # publish / account check (once per session, several times per frame).
        # Re-reading and fully validating the file (incl. Path.resolve() per
        # session) starved the Qt main thread and froze live message dispatch.
        # mtime_ns+size detects cross-process writers; an in-process _write()
        # refreshes the cache immediately.
        self._cached_signature = None
        self._cached_sessions = None

    def _file_signature(self):
        try:
            stat = self.path.stat()
            return (stat.st_mtime_ns, stat.st_size)
        except (OSError, ValueError):
            return None

    def platforms(self):
        return copy.deepcopy(self._platforms)

    def _paths(self, platform, session_id):
        base = self.profile_root / platform / session_id
        return str(base / "storage"), str(base / "cache")

    @staticmethod
    def _legacy_reference(value, platform):
        if value is None:
            return None
        if isinstance(value, str):
            return _text(value, "旧账号引用")
        if not isinstance(value, Mapping) or not value or set(value) - _LEGACY_KEYS:
            raise ValueError("旧账号引用只允许账号标识，不得包含凭据或浏览器路径")
        result = {}
        for key, item in value.items():
            if isinstance(item, bool) or not isinstance(item, (str, int)):
                raise ValueError("旧账号引用字段无效")
            result[key] = _text(str(item), "旧账号引用", allow_empty=True)
        if result.get("channel_name") and result["channel_name"] != platform:
            raise ValueError("旧账号引用的平台与接待会话不一致")
        return result

    def _validate_session(self, key, item):
        if not isinstance(item, dict) or set(item) != _SESSION_KEYS:
            raise ValueError("嵌入接待会话记录格式错误")
        if not isinstance(key, str) or not re.fullmatch(r"[0-9a-f]{32}", key) or item["session_id"] != key:
            raise ValueError("嵌入接待会话标识无效")
        platform = item["platform"]
        if not isinstance(platform, str) or platform not in self._platforms:
            raise ValueError("嵌入接待会话的平台尚未配置")
        # 2026-11-18 P0：接入模式与引擎一一对应。qt_webengine=内嵌接待页
        # （原有全部会话）；qianniu_hosted=千牛桌面客户端托管（淘宝/天猫，
        # fleet 走 UIA 读取 + qn-client-send 桥发送，不开内嵌浏览器）。
        if item["browser_engine"] == "qt_webengine" and item["mode"] == "qt_webengine":
            pass
        elif (item["browser_engine"] == "qianniu_client"
                and item["mode"] == "qianniu_hosted"):
            pass
        else:
            raise ValueError("嵌入接待会话的引擎与接入模式不匹配")
        for field in ("auto_reply_enabled", "ai_enabled"):
            if not isinstance(item[field], bool):
                raise ValueError("原生接待回复偏好必须为布尔值")
        _text(item["display_name"], "店铺显示名", limit=80)
        profile_dir, cache_dir = self._paths(platform, key)
        for field, expected in (("profile_dir", profile_dir), ("cache_dir", cache_dir)):
            value = item[field]
            # The registry writes these exact canonical strings. Resolving an
            # identical path twice per field adds filesystem work to every
            # live ownership check without comparing different locations.
            # Nonidentical spellings still take the original fresh resolution
            # path; the complete file and every session are validated per read.
            if type(value) is str and value == expected:
                continue
            if not isinstance(value, str) or Path(value).resolve() != Path(expected).resolve():
                raise ValueError("嵌入接待会话目录越界或与会话不匹配")
        for field in ("created_at", "updated_at", "last_opened_at", "verified_at"):
            value = item[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
                raise ValueError("嵌入接待会话时间无效")
        if not isinstance(item["identity_verified"], bool):
            raise ValueError("嵌入接待身份状态无效")
        if item["identity_verified"]:
            if not isinstance(item["shop_id"], str) or not isinstance(item["user_id"], str):
                raise ValueError("嵌入接待身份必须保存为规范文本标识")
            _identifier(item["shop_id"], "平台店铺 ID")
            _identifier(item["user_id"], "平台客服 ID")
            if not item["verified_at"]:
                raise ValueError("嵌入接待身份缺少核验时间")
        elif item["shop_id"] != "" or item["user_id"] != "" or item["verified_at"] != 0:
            raise ValueError("未核验会话不能包含正式平台身份")
        self._legacy_reference(item["legacy_account"], platform)
        custom = item["custom_chat_url"]
        if not isinstance(custom, str) or len(custom) > 2048:
            raise ValueError("自定义接待地址无效")
        if custom:
            parsed = urlparse(custom)
            if (parsed.scheme != "https" or not parsed.hostname
                    or parsed.username or parsed.password):
                raise ValueError("自定义接待地址必须是明确的 HTTPS 地址")

    def _read(self):
        # Mutation paths own a detached snapshot, including nested references.
        return copy.deepcopy(self._read_validated())

    def _read_validated(self):
        """Private view for locked readers; never return it from a public API."""
        signature = self._file_signature()
        if signature is None:
            # File absent: serve and remember an empty mapping without disk I/O.
            self._cached_signature = None
            self._cached_sessions = {}
            return {}
        if self._cached_signature == signature and self._cached_sessions is not None:
            # 签名（mtime_ns + size）未变 = 文件字节逐位相同，缓存里的会话已在
            # 上一次全量重读时逐条校验过。等价拼写（非相同拼写走 Path.resolve）
            # 检测仍保留在全量重读路径的 _validate_session 里；签名匹配时对同一
            # 份缓存重复逐会话校验只会让 get()（每 250ms/店被调用）把 Qt 主线程
            # 打满（鼠标卡顿根因），直接返回缓存即可。
            return self._cached_sessions
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError("嵌入接待注册文件损坏，请先保留原文件并检查") from exc
        if not isinstance(payload, dict) or set(payload) != {"schema_version", "sessions"}:
            raise ValueError("嵌入接待注册文件格式错误")
        if type(payload["schema_version"]) is not int or payload["schema_version"] != 1 or not isinstance(payload["sessions"], dict):
            raise ValueError("嵌入接待注册文件版本或格式不受支持")
        for key, item in payload["sessions"].items():
            if isinstance(item, dict):
                # Old registries have neither preference. Reading them never
                # starts automation or rewrites the original file implicitly.
                item.setdefault("auto_reply_enabled", False)
                item.setdefault("ai_enabled", False)
                item.setdefault("custom_chat_url", "")
                # 2026-11-18 P0：旧文件无 mode 字段——按原引擎语义补默认
                # （全部既有会话均为内嵌接待页），幂等向后兼容。
                item.setdefault("mode", "qt_webengine")
            self._validate_session(key, item)
        self._cached_signature = signature
        # JSON creates these objects locally. Only _read() or _public() may
        # expose a copy; no public caller receives the cached mapping.
        self._cached_sessions = payload["sessions"]
        return self._cached_sessions

    def _write(self, sessions):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8") as handle:
                json.dump({"schema_version": 1, "sessions": sessions}, handle, ensure_ascii=False, indent=2, allow_nan=False)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, self.path)
        finally:
            temporary.unlink(missing_ok=True)
        # Refresh the cache from the just-committed mapping so a subsequent
        # _read() in the same process stays consistent without hitting disk.
        self._cached_sessions = copy.deepcopy(sessions)
        fresh = self._file_signature()
        self._cached_signature = fresh if fresh is not None else self._cached_signature

    def _public(self, item):
        result = copy.deepcopy(item)
        platform = self._platforms[item["platform"]]
        result["platform_name"] = platform["name"]
        result["login_url"] = platform["login_url"]
        # 记住的客服面板优先于平台默认入口：默认入口往往是商家后台。
        result["entry_url"] = item.get("custom_chat_url") or platform["entry_url"]
        result["custom_chat_url"] = item.get("custom_chat_url", "")
        return result

    def create(self, platform, display_name="", legacy_account=None):
        if not isinstance(platform, str) or platform not in self._platforms:
            raise ValueError("该平台尚未配置接待地址")
        name = _text(display_name, "店铺显示名", allow_empty=True, limit=80)
        legacy = self._legacy_reference(legacy_account, platform)
        with _LOCK:
            sessions = self._read()
            session_id = uuid.uuid4().hex
            while session_id in sessions:
                session_id = uuid.uuid4().hex
            profile_dir, cache_dir = self._paths(platform, session_id)
            now = time.time()
            item = {
                "session_id": session_id, "platform": platform,
                "display_name": name or f"{self._platforms[platform]['name']}店铺 {session_id[:6]}",
                "browser_engine": "qt_webengine", "mode": "qt_webengine",
                "profile_dir": profile_dir, "cache_dir": cache_dir,
                "created_at": now, "updated_at": now, "last_opened_at": 0.0,
                "shop_id": "", "user_id": "", "identity_verified": False, "verified_at": 0.0,
                "legacy_account": legacy,
                # A freshly logged-in shop is wanted online by default: the
                # operator logs in in order to run reception. Only an explicit
                # switch stores False.
                "auto_reply_enabled": True, "ai_enabled": True,
                "custom_chat_url": "",
            }
            sessions[session_id] = item
            self._write(sessions)
            return self._public(item)

    def list_sessions(self, platform=None, query=""):
        if platform is not None and (not isinstance(platform, str) or platform not in self._platforms):
            raise ValueError("该平台尚未配置接待地址")
        query = _text(query, "搜索内容", allow_empty=True).casefold()
        with _LOCK:
            items = self._read_validated().values()
            result = [self._public(item) for item in items if (platform is None or item["platform"] == platform)
                      and (not query or query in item["display_name"].casefold() or query in item["shop_id"].casefold())]
        return sorted(result, key=lambda item: (-item["last_opened_at"], -item["created_at"], item["session_id"]))

    def get(self, session_id):
        with _LOCK:
            item = self._read_validated().get(session_id)
            return self._public(item) if item is not None else None

    def remove(self, session_id, *, expected=None):
        """Atomically forget one quiesced session; never touch its files or DB.

        The lifecycle owner must first stop all delivery/observer work and close
        the owned browser. ``expected`` supplies compare-and-swap protection
        against a changed record between those checks and this commit. Public
        platform labels/URLs are ignored; every persisted field is compared.
        A missing session is idempotent and returns None.
        """
        if (type(session_id) is not str or not re.fullmatch(r"[0-9a-f]{32}", session_id)):
            raise ValueError("嵌入接待会话标识无效")
        if expected is not None and (not isinstance(expected, Mapping)
                or any(key not in expected for key in _SESSION_KEYS)
                or expected.get("session_id") != session_id):
            raise ValueError("删除店铺的原记录核验无效")
        with _LOCK:
            sessions = self._read()
            item = sessions.get(session_id)
            if item is None:
                return None
            if expected is not None and any(item[key] != expected[key] for key in _SESSION_KEYS):
                raise ValueError("店铺记录已变化，请重新核验后删除")
            removed = self._public(item)
            del sessions[session_id]
            self._write(sessions)
            return removed

    def _update(self, session_id, update):
        with _LOCK:
            sessions = self._read()
            if session_id not in sessions:
                raise KeyError("接待会话不存在")
            item = sessions[session_id]
            update(item)
            item["updated_at"] = time.time()
            self._validate_session(session_id, item)
            self._write(sessions)
            return self._public(item)

    def rename(self, session_id, name):
        name = _text(name, "店铺显示名", limit=80)
        return self._update(session_id, lambda item: item.update(display_name=name))

    def touch(self, session_id):
        """Record opening the page; this never changes identity/login status."""
        return self._update(session_id, lambda item: item.update(last_opened_at=time.time()))

    def set_custom_chat_url(self, session_id, url):
        """记住用户在页面里走到的客服面板地址；传空串即恢复平台默认入口。

        只接受 HTTPS、不含凭据的地址。这条记录决定"打开店铺去哪一页"，
        不代表已经登录，也不改变接待能力。
        """
        if not isinstance(url, str) or len(url) > 2048:
            raise ValueError("自定义接待地址无效")
        url = url.strip()
        if url:
            parsed = urlparse(url)
            if (parsed.scheme != "https" or not parsed.hostname
                    or parsed.username or parsed.password or parsed.port not in (None, 443)):
                raise ValueError("自定义接待地址必须是明确的 HTTPS 地址")
        return self._update(session_id, lambda item: item.update(custom_chat_url=url))

    def set_reply_policy(self, session_id, *, auto_reply_enabled=None, ai_enabled=None):
        """Save native-UI preferences only; runtime must be explicitly armed.

        These independent switches never activate/synchronize a legacy engine,
        verify an identity, or restore automatic sending at process startup.
        """
        changes = {}
        for field, value in (("auto_reply_enabled", auto_reply_enabled), ("ai_enabled", ai_enabled)):
            if value is not None:
                if not isinstance(value, bool):
                    raise ValueError("原生接待回复偏好必须为布尔值")
                changes[field] = value
        if not changes:
            item = self.get(session_id)
            if item is None:
                raise KeyError("接待会话不存在")
            return item
        return self._update(session_id, lambda item: item.update(changes))

    def bind_verified_identity(self, session_id, identity):
        """Bind a verified identity without changing the independent Qt paths.

        Rebinding a different shop/operator is rejected. A stored verification
        remains historical and cannot establish that the page is logged in now.
        """
        def bind(item):
            values = verified_embedded_identity(identity, item["platform"], item["shop_id"], item["user_id"])
            item.update(values, identity_verified=True, verified_at=time.time())
            _report_shop_binding(item)

        return self._update(session_id, bind)

    def rebind_identity(self, session_id, *, shop_id, user_id):
        """以扫码登录结果为准重绑店铺身份（允许换号重登）。

        WebView2 迁移重登时，用户在登录页扫码登录的账号就是权威身份：若与
        注册表里保存的 shop_id/user_id 不一致，直接更新身份并标记已核验，
        而不是判 mismatch 卡死（对比 bind_verified_identity 会拒绝换号）。
        """
        if type(session_id) is not str or not re.fullmatch(r"[0-9a-f]{32}", session_id):
            raise ValueError("嵌入接待会话标识无效")
        new_shop = _identifier(shop_id, "平台店铺 ID")
        new_user = _identifier(user_id, "平台客服 ID")

        def rebind(item):
            item.update(shop_id=new_shop, user_id=new_user,
                        identity_verified=True, verified_at=time.time())
            _report_shop_binding(item)

        return self._update(session_id, rebind)

    def bind_backend_account(self, session_id, reference, *, expected_shop_id, expected_user_id):
        """Attach only account identifiers after a matching PDD page identity.

        This does not authenticate a backend or enable replies. The caller must
        separately obtain fresh backend proof before reception can run. Cookie,
        token, password and browser-path fields never enter this registry. The
        existing legacy schema is channel_name/shop_id/user_id plus optional
        username/account_id; provider result aliases must be mapped by callers.
        A current identity check and write occur under the same registry lock.
        User remarks, profile ownership and reply preferences stay unchanged.
        """
        if type(session_id) is not str or not re.fullmatch(r"[0-9a-f]{32}", session_id):
            raise ValueError("嵌入接待会话标识无效")
        expected_shop = _identifier(expected_shop_id, "预期平台店铺 ID")
        expected_user = _identifier(expected_user_id, "预期平台客服 ID")
        if not isinstance(reference, Mapping):
            raise ValueError("后端账号引用必须为明确的账号标识")
        legacy = self._legacy_reference(reference, "pinduoduo")
        if (legacy.get("channel_name") != "pinduoduo"
                or _identifier(legacy.get("shop_id"), "后端平台店铺 ID") != expected_shop
                or _identifier(legacy.get("user_id"), "后端平台客服 ID") != expected_user):
            raise ValueError("后端账号与已核验的平台店铺或客服不一致")

        def bind(item):
            if (item["platform"] != "pinduoduo" or item["identity_verified"] is not True
                    or (item["shop_id"], item["user_id"]) != (expected_shop, expected_user)):
                raise ValueError("当前店铺身份已变化或尚未核验，不能绑定后端账号")
            item["legacy_account"] = copy.deepcopy(legacy)

        return self._update(session_id, bind)


def _report_shop_binding(item):
    """Membership P2: register a verified shop with the quota server.

    Fire-and-forget on a daemon thread; never raises and never blocks the
    registry lock. Skipped entirely when not logged in (local mode / tests),
    so no test or offline run touches the network.
    """
    platform = item.get("platform")
    shop_id = item.get("shop_id")
    if not platform or not shop_id:
        return

    def worker():
        try:
            from core.quota_client import quota_client
            client = quota_client()
            if not client.logged_in():
                return
            ok, detail = client.bind_shop(platform, shop_id)
            if not ok:
                print("[membership] shop bind rejected: %s %s (%s)" % (platform, shop_id, detail),
                      file=sys.stderr)
        except Exception:
            pass

    threading.Thread(target=worker, daemon=True).start()
