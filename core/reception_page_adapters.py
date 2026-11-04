"""多平台接待页结构探测：把「这个平台的页面能不能被自动读取」变成可验证的结论。

不猜选择器。真实店铺页面登录后跑一次结构探测，只统计元素命中情况与类名特征
（不读消息正文、不读账号信息），据此给出：

* 诊断：消息容器/消息项/输入框/发送按钮是否唯一命中，卡在哪一项；
* profile 骨架：命中唯一时给出可直接填进 ``reception_dom`` 选择器 profile 的值。

profile 一律标 ``verified: False``，必须再由真实页面校验后才会被 ingress 采用，
所以探测本身不会让任何店铺进入自动发送状态。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

PROBE_SCHEMA = "page_probe_v1"
_PROBE_SOURCE = Path(__file__).resolve().parent / "reception_page_probe.js"
_MAX_KEYS = 64
_MAX_TEXT = 160


def build_probe_script(platform, *, session_verified=False):
    """构造页面结构探测脚本；脚本只读 DOM 结构与类名。"""
    if not isinstance(platform, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,63}", platform or ""):
        raise ValueError("page_probe_platform_invalid")
    cfg = json.dumps({"platform": platform, "session_verified": session_verified is True},
                     ensure_ascii=True)
    return "(" + _PROBE_SOURCE.read_text(encoding="utf-8") + ")(" + cfg + ")"


def _text(value, limit=_MAX_TEXT):
    return value.strip()[:limit] if isinstance(value, str) else ""


def parse_probe(raw, platform):
    """校验探测回包；任何越界或类型不符都判为无效，不返回半可信数据。"""
    if not isinstance(raw, dict) or raw.get("schema_version") != PROBE_SCHEMA:
        return None
    if raw.get("platform") != platform:
        return None
    counts, signatures, attributes = {}, {}, {}
    for source, target, limit in ((raw.get("counts"), counts, _MAX_KEYS),
                                  (raw.get("signatures"), signatures, 32),
                                  (raw.get("attributes"), attributes, 32)):
        if not isinstance(source, dict) or len(source) > limit:
            return None
        for key, value in source.items():
            if not isinstance(key, str) or len(key) > _MAX_TEXT:
                return None
            if isinstance(value, bool) or not isinstance(value, (int, str)):
                return None
            target[key] = value if isinstance(value, int) else _text(value)
    diagnostics = raw.get("diagnostics")
    if not isinstance(diagnostics, list) or len(diagnostics) > 16:
        return None
    codes = []
    for item in diagnostics:
        if not isinstance(item, str) or len(item) > 64:
            return None
        code = item.strip()
        if code:
            codes.append(code)
    route = raw.get("route") if isinstance(raw.get("route"), dict) else {}
    return {"schema_version": PROBE_SCHEMA, "platform": platform,
            "route": {"host": _text(route.get("host"), 120), "path": _text(route.get("path"), 120)},
            "title": _text(raw.get("title"), 80), "counts": counts,
            "signatures": signatures, "attributes": attributes, "diagnostics": codes}


_LABELS = {
    "message_item": "消息项",
    "message_scope": "消息容器",
    "composer": "输入框",
    "send_button": "发送按钮",
    "unread_badge": "未读标记",
}


def diagnose(probe):
    """把探测结果翻译成可执行的结论：能适配 / 缺什么。"""
    data = probe if isinstance(probe, dict) else {}
    signatures = data.get("signatures") or {}
    lines, blockers = [], []
    for key, label in _LABELS.items():
        if key == "unread_badge":
            continue
        hit = signatures.get(key)
        if hit:
            lines.append(f"{label}：已识别（{hit}）")
        elif key == "composer":
            lines.append(f"{label}：未命中")
            blockers.append("找不到输入框，无法确认会话可回复")
        elif key == "send_button":
            lines.append(f"{label}：未命中")
            blockers.append("找不到发送按钮，自动回复无法落地")
        else:
            lines.append(f"{label}：未命中")
            blockers.append(f"找不到{label}，页面结构与已知 IM 结构差异较大")
    if data.get("signatures", {}).get("message_item") and not (data.get("signatures") or {}).get("message_id_attributes"):
        blockers.append("消息没有稳定 id 属性，无法去重，不能可靠判断「新消息」")
    if "SESSION_IDENTITY_UNVERIFIED" in (data.get("diagnostics") or []):
        blockers.append("当前页面账号未核验，先扫码登录再检测")
    return {"ok": not blockers, "lines": lines, "blockers": blockers}


def suggest_profile(probe):
    """给出 reception_dom 选择器 profile 的骨架，永远标未验证。"""
    data = probe if isinstance(probe, dict) else {}
    attrs, signatures = data.get("attributes") or {}, data.get("signatures") or {}
    profile = {"platform": data.get("platform", ""), "verified": False, "read_only": True,
               "reader": "generic_dom", "generated_from": PROBE_SCHEMA,
               "messages": {}, "composer": {}, "send": {}, "notes": []}
    if signatures.get("message_scope"):
        profile["messages"]["scope_selector"] = attrs.get("message_scope", "")
    if signatures.get("message_item"):
        profile["messages"]["selector"] = attrs.get("message_item", "")
    id_attrs = signatures.get("message_id_attributes") or ""
    if id_attrs:
        profile["messages"]["id_attribute"] = id_attrs.split(",")[0]
    if signatures.get("composer"):
        profile["composer"]["selector"] = attrs.get("composer", "")
    if signatures.get("send_button"):
        profile["send"]["selector"] = attrs.get("send_button", "")
    if not profile["messages"].get("scope_selector"):
        profile["notes"].append("缺少消息容器选择器")
    if not profile["messages"].get("id_attribute"):
        profile["notes"].append("缺少消息 id 属性")
    if not profile["send"].get("selector"):
        profile["notes"].append("缺少发送按钮选择器")
    profile["notes"].append("需在真实页面用 reception_dom 校验通过后才会被 ingress 采用")
    return profile


def probe_root(workspace_root):
    return Path(workspace_root) / "runtime" / "page_probe"


def save_probe(workspace_root, platform, probe):
    """落盘诊断结果，便于用户与后续 profile 生成对齐。"""
    folder = probe_root(workspace_root)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{platform}.json"
    target.write_text(json.dumps({"probe": probe, "diagnosis": diagnose(probe),
                                  "profile": suggest_profile(probe)},
                                 ensure_ascii=False, indent=2), encoding="utf-8")
    return target


def load_probe(workspace_root, platform):
    target = probe_root(workspace_root) / f"{platform}.json"
    if not target.exists():
        return None
    try:
        return json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
