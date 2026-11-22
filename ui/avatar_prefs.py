# -*- coding: utf-8 -*-
"""本机账号头像/昵称持久化（runtime/user_profile.json）。

第 132 轮 main_ui 顶栏头像逻辑抽出的共享模块：设置页「用户信息」卡
（OneDesk 1:1，2026-11-14）与顶栏共用同一份 user_profile.json，避免
双实现漂移。JSON 结构：{"avatar": "icon_01.png"|null, "nickname": str}。
"""
import json
import tempfile
import threading
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_PROFILE_PATH = _ROOT / "runtime" / "user_profile.json"
_PROFILE_LOCK = threading.RLock()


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
    """写 avatar 键（None=恢复默认），保留其他键；返回是否成功。"""
    return _save_profile_key("avatar", name)


def load_nickname():
    return str(load_profile().get("nickname") or "")


def save_nickname(nickname):
    return _save_profile_key("nickname", nickname)


def _save_profile_key(key, value):
    """Atomically update a valid local profile; never replace unreadable data."""
    temporary = None
    with _PROFILE_LOCK:
        try:
            path = _PROFILE_PATH
            if path.is_symlink():
                return False
            try:
                before = path.read_bytes()
            except FileNotFoundError:
                before = None
                data = {}
            else:
                data = json.loads(before.decode("utf-8"))
                if not isinstance(data, dict):
                    return False
            if value:
                data[key] = value
            else:
                data.pop(key, None)
            encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(mode="wb", dir=path.parent,
                                             prefix=".profile-", suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
                handle.write(encoded)
            # Detect observable changes before replacing; external writers are
            # not bound by this process lock, so this is not an atomic CAS.
            if path.is_symlink():
                return False
            try:
                current = path.read_bytes()
            except FileNotFoundError:
                current = None
            if current != before:
                return False
            temporary.replace(path)
            temporary = None
            return path.read_bytes() == encoded
        except Exception:
            return False
        finally:
            if temporary is not None:
                try:
                    temporary.unlink(missing_ok=True)
                except OSError:
                    pass


def apply_avatar_to(widget, name, glyph="客"):
    """把持久化头像应用到任意 MemberAvatar（None 回退占位）。"""
    from ui.avatar_picker import avatar_path
    path = avatar_path(str(name)) if name else None
    if path:
        widget.set_image(path)
    else:
        widget.set_placeholder(glyph)
