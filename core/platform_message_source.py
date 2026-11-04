"""平台事实层抽象。

实现未知时返回 UNKNOWN/UNAVAILABLE，禁止把未知平台状态伪造成没有消息。
"""
from enum import Enum
from typing import Any, Callable, Optional


class FactState(str, Enum):
    YES = "YES"
    NO = "NO"
    UNKNOWN = "UNKNOWN"


class PlatformSyncState(str, Enum):
    SYNCED = "SYNCED"
    UNKNOWN = "UNKNOWN"
    FAILED = "FAILED"


class PlatformMessageSource:
    """未来官方接口/XHR/浏览器实现的只读协议。"""

    source_name = "unavailable"

    def capabilities(self) -> dict[str, bool]:
        """声明当前实现能力，便于 UI 显示而不把 UNKNOWN 当成 NO。"""
        return {
            "unanswered_count": False,
            "unanswered_conversations": False,
            "conversation_messages": False,
            "last_merchant_reply": False,
            "reply_verification": False,
        }

    @staticmethod
    def unknown(reason: str = "UNAVAILABLE", **extra) -> dict[str, Any]:
        """统一构造未知结果；UNKNOWN 永远不折算为 NO/0。"""
        result = {"state": FactState.UNKNOWN.value, "reason": reason}
        result.update(extra)
        return result

    def get_unanswered_count(self, shop_id: str) -> dict[str, Any]:
        return self.unknown(count=None)

    def list_unanswered_conversations(self, shop_id: str) -> dict[str, Any]:
        return self.unknown(items=None)

    def get_conversation_messages(self, shop_id: str, conversation_id: str) -> dict[str, Any]:
        return self.unknown(messages=None)

    def get_last_merchant_reply(self, shop_id: str, conversation_id: str) -> dict[str, Any]:
        return self.unknown(message=None)

    def verify_reply(self, shop_id: str, conversation_id: str, reply_message_id: str) -> dict[str, Any]:
        return self.unknown(reply_state="UNVERIFIED")


class ReadOnlyObservationSource(PlatformMessageSource):
    """把已授权的浏览器只读观察结果接入事实层。

    ``observer`` 由 Playwright/XHR/DOM 探针注入，返回脱敏快照；本类不猜接口、
    不读取 Cookie、不执行点击或发送。没有明确字段时仍返回 UNKNOWN。
    """

    source_name = "browser_read_only"

    def capabilities(self) -> dict[str, bool]:
        return {
            "unanswered_count": True,
            "unanswered_conversations": True,
            "conversation_messages": False,
            "last_merchant_reply": False,
            "reply_verification": False,
        }

    def __init__(self, observer: Callable[[str], dict[str, Any]]):
        self._observer = observer

    def _snapshot(self, shop_id: str) -> dict[str, Any]:
        try:
            snapshot = self._observer(str(shop_id))
        except Exception as exc:
            return self.unknown(reason=f"OBSERVER_ERROR:{type(exc).__name__}")
        return snapshot if isinstance(snapshot, dict) else self.unknown(reason="INVALID_OBSERVATION")

    def get_unanswered_count(self, shop_id: str) -> dict[str, Any]:
        snapshot = self._snapshot(shop_id)
        count = snapshot.get("unanswered_count")
        if isinstance(count, int) and count >= 0:
            return {"state": FactState.YES.value if count else FactState.NO.value,
                    "count": count, "reason": "BROWSER_OBSERVATION"}
        return self.unknown(reason=str(snapshot.get("reason") or "UNAVAILABLE"), count=None)

    def list_unanswered_conversations(self, shop_id: str) -> dict[str, Any]:
        snapshot = self._snapshot(shop_id)
        items = snapshot.get("unanswered_conversations")
        if isinstance(items, list):
            return {"state": FactState.YES.value if items else FactState.NO.value,
                    "items": items, "reason": "BROWSER_OBSERVATION"}
        return self.unknown(reason=str(snapshot.get("reason") or "UNAVAILABLE"), items=None)


class PddWorkbenchStatusSource(PlatformMessageSource):
    """接入已捕获的客服工作台状态快照，只提供待回复数量事实。

    ``observer`` 是调用方注入的只读页面/XHR观察器。本类不创建浏览器、不读取
    Cookie、不刷新页面，也不把 ``latestMsgDate`` 或 ``replyStatus`` 当成消息
    列表和平台发送确认。
    """

    source_name = "pdd_workbench_status"

    def __init__(self, observer: Callable[[str], dict[str, Any]]):
        self._observer = observer

    def capabilities(self) -> dict[str, bool]:
        return {
            "unanswered_count": True,
            "unanswered_conversations": False,
            "conversation_messages": False,
            "last_merchant_reply": False,
            "reply_verification": False,
        }

    def get_unanswered_count(self, shop_id: str) -> dict[str, Any]:
        if not callable(self._observer):
            return self.unknown(reason="OBSERVER_NOT_CONFIGURED", count=None)
        try:
            from Channel.pinduoduo.utils.API.message_sync import parse_workbench_status_response
            snapshot = self._observer(str(shop_id))
            return parse_workbench_status_response(snapshot)
        except Exception as exc:
            return self.unknown(reason=f"OBSERVER_ERROR:{type(exc).__name__}", count=None)


class PddSyncMessageSource(PlatformMessageSource):
    """把已配置的 PDD ``sync/message`` 客户端接入只读事实层。

    该类只做依赖注入适配：``client_factory`` 和可选的
    ``last_msg_id_provider`` 都必须由调用方明确提供。不会读取 Cookie、创建
    客户端、自动轮询或发送消息；未配置时仍返回 UNKNOWN。
    """

    source_name = "pdd_sync_message"

    def __init__(self, client_factory: Callable[[str], Any],
                 last_msg_id_provider: Optional[Callable[[str], Any]] = None):
        self._client_factory = client_factory
        self._last_msg_id_provider = last_msg_id_provider

    def capabilities(self) -> dict[str, bool]:
        return {
            "unanswered_count": False,
            "unanswered_conversations": True,
            "conversation_messages": False,
            "last_merchant_reply": False,
            "reply_verification": False,
        }

    def sync_messages(self, shop_id: str) -> dict[str, Any]:
        """Return the manually injected incremental sync result as-is."""
        if not callable(self._client_factory):
            return self.unknown(reason="CLIENT_FACTORY_NOT_CONFIGURED", items=None)
        try:
            client = self._client_factory(str(shop_id))
            if client is None or not callable(getattr(client, "sync_message", None)):
                return self.unknown(reason="SYNC_CLIENT_NOT_CONFIGURED", items=None)
            last_msg_id = (
                self._last_msg_id_provider(str(shop_id))
                if callable(self._last_msg_id_provider) else 0
            )
            result = client.sync_message(last_msg_id=last_msg_id)
            if not isinstance(result, dict):
                return self.unknown(reason="INVALID_SYNC_RESULT", items=None)
            return result
        except Exception as exc:
            return self.unknown(reason=f"SYNC_ERROR:{type(exc).__name__}", items=None)

    def list_unanswered_conversations(self, shop_id: str) -> dict[str, Any]:
        """Do not equate an incremental message stream with unanswered chats."""
        return self.unknown(reason="SYNC_INCREMENTAL_NOT_UNANSWERED", items=None)
