"""Stable local shop numbers; never credentials or platform authentication.

The sidecar leaves the existing session schema readable by running clients.
Rows are retained after deletion so a copied number cannot target a new shop.
SQLite serializes allocation across clients sharing the same registry.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path

from core.reception_reply_strategies import official_id_present


class ReceptionShopDirectory:
    def __init__(self, registry):
        self.registry = registry
        self.path = Path(registry.path).with_suffix(".directory.sqlite3")

    @staticmethod
    def _number(value):
        if type(value) is int:
            number = value
        elif isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,18}", value):
            number = int(value)
        else:
            raise ValueError("请输入有效的本地店铺 ID")
        if not 0 < number <= 2**63 - 1:
            raise ValueError("本地店铺 ID 超出范围")
        return number

    def synchronize(self, sessions):
        """Allocate only metadata IDs; do not touch registry, login, or rules."""
        if not sessions:
            return {}
        for session in sessions:
            if not re.fullmatch(r"[0-9a-f]{32}", session["session_id"]):
                raise ValueError("店铺记录标识无效")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=1)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                version = db.execute("PRAGMA user_version").fetchone()[0]
                if version not in (0, 1):
                    raise ValueError("本地店铺编号版本不受支持")
                if version == 0:
                    if db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchone():
                        raise ValueError("本地店铺编号文件格式不受支持")
                    db.execute("CREATE TABLE shops (local_id INTEGER PRIMARY KEY AUTOINCREMENT, "
                               "session_id TEXT NOT NULL UNIQUE, platform TEXT NOT NULL, created_at REAL NOT NULL)")
                    db.execute("PRAGMA user_version=1")
                result = {}
                for session in sorted(sessions, key=lambda s: (s["created_at"], s["session_id"])):
                    sid = session["session_id"]
                    row = db.execute("SELECT local_id, platform, created_at FROM shops WHERE session_id=?", (sid,)).fetchone()
                    if row is None:
                        cursor = db.execute("INSERT INTO shops(session_id, platform, created_at) VALUES (?, ?, ?)",
                                            (sid, session["platform"], session["created_at"]))
                        result[sid] = cursor.lastrowid
                    else:
                        if row[1:] != (session["platform"], session["created_at"]):
                            raise ValueError("本地店铺编号与原记录不一致，请保留文件并检查")
                        result[sid] = row[0]
                return result
        finally:
            db.close()

    def resolve(self, local_id, *, require_verified=False):
        number = self._number(local_id)
        if not self.path.is_file():
            raise ValueError("本地店铺编号尚未建立，请先打开店铺管理")
        db = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True, timeout=1)
        try:
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError("本地店铺编号版本不受支持")
            row = db.execute("SELECT session_id, platform, created_at FROM shops WHERE local_id=?", (number,)).fetchone()
        finally:
            db.close()
        if row is None:
            raise ValueError("找不到这个本地店铺 ID")
        session = self.registry.get(row[0])
        if session is None:
            raise ValueError("该编号对应的店铺已删除，不会关联到其他店铺")
        if (session["platform"], session["created_at"]) != row[1:]:
            raise ValueError("本地店铺编号与当前记录不一致")
        if require_verified and (session.get("identity_verified") is not True
                                 or not official_id_present(session.get("shop_id"))
                                 or not official_id_present(session.get("user_id"))):
            raise ValueError("该店铺尚未核验，请先登录并完成账号核验")
        return session
