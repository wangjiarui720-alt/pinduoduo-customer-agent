# -*- coding: utf-8 -*-
"""本机账号头像/昵称持久化（runtime/user_profile.json）。

第 132 轮 main_ui 顶栏头像逻辑抽出的共享模块：设置页「用户信息」卡
（OneDesk 1:1，2026-11-14）与顶栏共用同一份 user_profile.json，避免
双实现漂移。JSON 结构：{"avatar": "icon_01.png"|null, "nickname": str}。
"""
import json
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_PROFILE_PATH = _ROOT / "runtime" / "user_profile.json"


def user_profile_path():
    return _PROFILE_PATH


def load_profile():
    """读 {avatar, nickname}；损坏/缺失返回空 dict。"""
    try:
        data = json.loads(_PROFILE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def load_custom_avatar():
    """已选内置头像文件名；默认/无效返回 None。"""
    from ui.avatar_picker import avatar_path
    name = load_profile().get("avatar")
    if not name:
        return None
    return name if avatar_path(str(name)) else None


def save_custom_avatar(name):
    """写 avatar 键（None=恢复默认），保留其他键（nickname）。失败静默。"""
    _save_profile_key("avatar", name)


def load_nickname():
    return str(load_profile().get("nickname") or "")


def save_nickname(nickname):
    _save_profile_key("nickname", nickname)


def _save_profile_key(key, value):
    try:
        data = load_profile()
        if value:
            data[key] = value
        else:
            data.pop(key, None)
        _PROFILE_PATH.write_text(json.dumps(data, ensure_ascii=False),
                                 encoding="utf-8")
    except Exception:
        pass


def apply_avatar_to(widget, name, glyph="客"):
    """把持久化头像应用到任意 MemberAvatar（None 回退占位）。"""
    from ui.avatar_picker import avatar_path
    path = avatar_path(str(name)) if name else None
    if path:
        widget.set_image(path)
    else:
        widget.set_placeholder(glyph)
