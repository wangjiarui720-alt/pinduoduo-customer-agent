"""Risk-review queue for send-first high-risk replies.

命中高风险词（投诉/差评/维权等）的消息按"先回复再复核"处理：候选文案已经
通过身份、知识、动作声明等硬门禁，照常自动发送，同时在这里落一条待人工复核
记录。人工有空时在接待界面处理：确认无误可标记已处理，措辞不对可把修正后
的话术存进回复规则库（学习），让同类问题下一轮由规则直接命中，逐步把这类
场景纳入全自动回复。
"""
from __future__ import annotations

import json
import threading
import time
import uuid
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[1] / "runtime" / "reception_risk_reviews.json"
MAX_ITEMS = 500
_FIELDS = ("key", "platform", "shop_id", "session_id", "customer_uid",
           "source_text", "reply_text", "sent_at", "send_status", "status", "note",
           "edited_reply")
# "status" is the review lifecycle (pending/done); "send_status" records how the
# platform acknowledged the reply (SENT/SENT_UNVERIFIED/ANSWER_PRESENT).


class RiskReviewStore:
    """Small JSON-backed queue. Recording must never break the send path."""

    def __init__(self, path=None):
        self._path = Path(path) if path is not None else DEFAULT_PATH
        self._lock = threading.RLock()

    def _load(self):
        try:
            with self._path.open("r", encoding="utf-8") as stream:
                payload = json.load(stream)
        except (OSError, ValueError):
            return []
        if not isinstance(payload, dict) or not isinstance(payload.get("items"), list):
            return []
        items = []
        for item in payload["items"]:
            if isinstance(item, dict):
                items.append({field: item.get(field) for field in _FIELDS})
        return items

    def _save(self, items):
        temporary = self._path.with_name(self._path.name + "." + uuid.uuid4().hex + ".tmp")
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with temporary.open("x", encoding="utf-8") as handle:
                json.dump({"schema_version": 1, "items": items[-MAX_ITEMS:]},
                          handle, ensure_ascii=False, indent=2, allow_nan=False)
                handle.flush()
            temporary.replace(self._path)
        except (OSError, UnicodeError):
            try:
                temporary.unlink()
            except OSError:
                pass
            return False
        return True

    def append(self, item):
        """Record one sent high-risk reply; duplicate keys update in place."""
        if not isinstance(item, dict):
            return False
        key = item.get("key")
        if not isinstance(key, str) or not key.strip():
            return False
        sent_at = item.get("sent_at")
        record = {
            "key": key.strip(),
            "platform": str(item.get("platform") or "")[:40],
            "shop_id": str(item.get("shop_id") or "")[:256],
            "session_id": str(item.get("session_id") or "")[:256],
            "customer_uid": str(item.get("customer_uid") or "")[:256],
            "source_text": str(item.get("source_text") or "")[:4000],
            "reply_text": str(item.get("reply_text") or "")[:4000],
            "sent_at": sent_at if isinstance(sent_at, (int, float)) and sent_at > 0 else time.time(),
            "send_status": str(item.get("send_status") or "")[:40],
            "note": str(item.get("note") or "")[:400],
            "status": "pending",
        }
        with self._lock:
            items = self._load()
            items = [existing for existing in items if existing.get("key") != record["key"]]
            items.append(record)
            return self._save(items)

    def list_items(self, status=None):
        with self._lock:
            items = self._load()
        if status is None:
            return list(items)
        return [item for item in items if item.get("status") == status]

    def pending_count(self):
        return len(self.list_items("pending"))

    def mark_done(self, key):
        if not isinstance(key, str) or not key.strip():
            return False
        with self._lock:
            items = self._load()
            changed = False
            for item in items:
                if item.get("key") == key.strip() and item.get("status") != "done":
                    item["status"] = "done"
                    changed = True
            return self._save(items) and changed

    def update_reply(self, key, reply_text, *, mark_done=False):
        """编辑复核（OneDesk 1:1 ReplyQuality）：人工修正 AI 回复后回写。

        mark_done=True 时编辑与结案一步完成（转存策略：人工确认后的修正
        文本即为最终口径）。key 未命中返回 False；reply_text 为空字符串
        时拒绝（空回复不可转存）。
        """
        if not isinstance(key, str) or not key.strip():
            return False
        if not isinstance(reply_text, str) or not reply_text.strip():
            return False
        with self._lock:
            items = self._load()
            changed = False
            for item in items:
                if item.get("key") != key.strip():
                    continue
                item["reply_text"] = reply_text.strip()[:4000]
                if item.get("edited_reply") is not True:
                    item["edited_reply"] = True
                if mark_done:
                    item["status"] = "done"
                changed = True
            return self._save(items) and changed
