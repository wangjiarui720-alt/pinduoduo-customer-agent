"""千牛（淘宝/天猫）只读接入探测。

千牛客服页没有稳定的 CSS 结构可依赖，页面通过宿主对象对外提供能力：
``window.imsdk.invoke`` / ``window.intelligentservice.invoke`` /
``window.abilitycenter``。这里只做"在不在、有哪些方法名"的只读枚举，
不调用任何 invoke，也不读取会话内容或账号信息。

结论只有三种，对应三种下一步动作：
* 找到分发器 → 可以继续做只读会话读取；
* 只在子 frame 里 → 需要注入到 frame（不能靠顶层页面）；
* 都没有 → 页面还没进到工作台，或登录态未建立。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

QN_SCHEMA = "qianniu_probe_v1"
_QN_SOURCE = Path(__file__).resolve().parent / "reception_qianniu_probe.js"
_PLATFORM = re.compile(r"[a-z][a-z0-9_-]{0,63}\Z")
_NAME = re.compile(r"[A-Za-z_$][\w$]{0,60}\Z")
_GLOBAL_KINDS = {"absent", "object", "function", "string", "number", "boolean"}
_PLATFORMS = ("taobao", "tmall")


def supports(platform):
    """目前只有淘宝/天猫走千牛工作台。"""
    return platform in _PLATFORMS


def build_qn_probe_script(platform, *, session_verified=False):
    if not isinstance(platform, str) or not _PLATFORM.match(platform):
        raise ValueError("qianniu_probe_platform_invalid")
    cfg = json.dumps({"platform": platform, "session_verified": session_verified is True},
                     ensure_ascii=True)
    return "(" + _QN_SOURCE.read_text(encoding="utf-8") + ")(" + cfg + ")"


def parse_qn_probe(raw, platform):
    """严格校验回包；任何越界都判无效，宁可报告失败也不返回半可信数据。"""
    if not isinstance(raw, dict) or raw.get("schema_version") != QN_SCHEMA:
        return None
    if raw.get("platform") != platform:
        return None
    globals_, methods, counts = {}, {}, {}
    source_globals = raw.get("globals")
    if not isinstance(source_globals, dict) or len(source_globals) > 16:
        return None
    for key, value in source_globals.items():
        if not isinstance(key, str) or not _NAME.match(key) or value not in _GLOBAL_KINDS:
            return None
        globals_[key] = value
    source_methods = raw.get("methods")
    if not isinstance(source_methods, dict) or len(source_methods) > 24:
        return None
    for key, value in source_methods.items():
        if not isinstance(key, str) or len(key) > 64:
            return None
        if not isinstance(value, list) or len(value) > 40:
            return None
        clean = []
        for item in value:
            if not isinstance(item, str) or not _NAME.match(item):
                return None
            clean.append(item)
        methods[key] = clean
    source_counts = raw.get("counts")
    if not isinstance(source_counts, dict) or len(source_counts) > 16:
        return None
    for key, value in source_counts.items():
        if not isinstance(key, str) or not _NAME.match(key):
            return None
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100000:
            return None
        counts[key] = value
    diagnostics = raw.get("diagnostics")
    if not isinstance(diagnostics, list) or len(diagnostics) > 16:
        return None
    codes = []
    for item in diagnostics:
        if not isinstance(item, str) or len(item) > 64:
            return None
        if item.strip():
            codes.append(item.strip())
    source_entries = raw.get("entries", [])
    if not isinstance(source_entries, list) or len(source_entries) > 12:
        return None
    entries = []
    for item in source_entries:
        if not isinstance(item, dict) or set(item) != {"text", "tag", "cls"}:
            return None
        text = item["text"]
        if not isinstance(text, str) or not text.strip() or len(text) > 24:
            return None
        parts = []
        for name, limit in (("tag", 12), ("cls", 40)):
            value = item[name]
            if not isinstance(value, str) or len(value) > limit:
                return None
            parts.append(value)
        entries.append({"text": text.strip(), "tag": parts[0], "cls": parts[1]})
    route = raw.get("route") if isinstance(raw.get("route"), dict) else {}
    return {"schema_version": QN_SCHEMA, "platform": platform,
            "route": {"host": str(route.get("host", ""))[:120],
                      "path": str(route.get("path", ""))[:120]},
            "globals": globals_, "methods": methods, "counts": counts,
            "entries": entries, "diagnostics": codes}


def _has(probe, name, method):
    return method in (probe.get("methods") or {}).get(name, [])


def diagnose_qn(probe):
    """给出「能不能继续做只读接入」以及具体卡点。"""
    data = probe if isinstance(probe, dict) else {}
    globals_ = data.get("globals") or {}
    lines, blockers, path = [], [], ""
    sdk = _has(data, "imsdk", "invoke") or _has(data, "IMSDK", "invoke")
    plugin = _has(data, "intelligentservice", "invoke")
    ability = _has(data, "abilitycenter", "ability")
    for name in ("imsdk", "IMSDK", "intelligentservice", "abilitycenter", "onInvokeNotify"):
        kind = globals_.get(name, "absent")
        if kind != "absent":
            lines.append(f"{name}：{kind}")
    if sdk:
        lines.append("imsdk.invoke：可用（会话读写走 SDK 分发器）")
        path = "sdk"
    if plugin:
        lines.append("intelligentservice.invoke：可用（千牛插件通道）")
        path = path or "plugin"
    if ability:
        lines.append("abilitycenter.ability：可用（能力中心）")
    candidates = (data.get("methods") or {}).get("window_candidates") or []
    if candidates:
        lines.append("页面全局候选：" + "、".join(candidates[:8]))
    counts = data.get("counts") or {}
    lines.append(f"输入框 {counts.get('textarea', 0)} 个 / 可编辑区 {counts.get('contenteditable', 0)} 个 / "
                 f"frame {counts.get('iframes', 0)} 个")
    entries = data.get("entries") or []
    texts = " ".join(item["text"] for item in entries)
    if entries:
        names = []
        for item in entries:
            if item["text"] not in names:
                names.append(item["text"])
        lines.append("页面可见入口：" + "、".join(names[:8]))
    has_chat = any(word in texts for word in ("聊天", "接待", "会话", "在线客服"))
    hidden_chat = counts.get("hidden_chat", 0)
    chat_iframes = counts.get("chat_iframes", 0)
    if hidden_chat:
        lines.append(f"隐藏的聊天容器 {hidden_chat} 个（存在但当前不显示）")
    if chat_iframes:
        lines.append(f"疑似聊天 frame {chat_iframes} 个")
    if not path:
        if counts.get("iframes", 0):
            blockers.append("顶层页面没有千牛分发器，入口在 iframe 里（框架式工作台），"
                            "需要在子 frame 注入才能读会话")
        elif "SESSION_IDENTITY_UNVERIFIED" in (data.get("diagnostics") or []):
            blockers.append("还没登录千牛工作台：扫码登录后停在「接待」页再检测")
        elif hidden_chat:
            blockers.append("聊天面板存在但被隐藏：先点开页面右上角的消息/客服图标把它展开，"
                            "再点「记住此页」后重新检测")
        elif has_chat:
            blockers.append("页面有聊天入口但没拿到接口：先点开聊天面板，再点「记住此页」后重新检测")
        elif not entries:
            blockers.append("页面上没有可见的聊天/接待入口：千牛网页版可能只提供管理与数据面板，"
                            "买家对话在千牛桌面客户端里；这条链路走不通就只能人工接待")
        else:
            blockers.append("只有消息类入口、没有聊天面板：网页版可能能看不能回，"
                            "回复要在千牛桌面客户端里做")
    elif not has_chat:
        lines.append("注意：拿到了接口但没有可见聊天入口，可能还没打开对话面板")
    return {"ok": bool(path), "path": path, "lines": lines, "blockers": blockers}


def next_step_text(probe):
    """一句话告诉用户下一步该做什么。"""
    result = diagnose_qn(probe)
    if result["ok"]:
        return "可以继续：已找到千牛接口入口，下一步做只读会话读取"
    return result["blockers"][0] if result["blockers"] else "暂无法判断"
