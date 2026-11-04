"""
连接状态管理 - 独立模块

职责：维护所有 PDDChannel 实例的连接状态。
从 Channel/pinduoduo/pdd_channel.py 中提取出来，
明确其跨实例共享状态的职责边界。
"""

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from threading import RLock
from typing import Dict, List, Optional


class ConnectionState(Enum):
    """连接状态枚举"""
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    RECONNECTING = "reconnecting"
    ERROR = "error"


@dataclass
class ConnectionStatus:
    """连接状态信息"""
    shop_id: str
    user_id: str
    username: str
    state: ConnectionState
    connect_time: Optional[datetime] = None
    error_count: int = 0
    reconnect_count: int = 0
    last_error: Optional[str] = None
    last_connect_time: Optional[datetime] = None
    last_heartbeat_time: Optional[datetime] = None
    last_heartbeat_latency: Optional[float] = None
    # P0 message-reliability observability.  These fields describe the local
    # WebSocket stream only; they never imply that the platform has no
    # undiscovered messages.
    last_ws_message_at: Optional[datetime] = None
    ws_frame_count: int = 0
    # Titan is the browser's business-notification stream.  These fields are
    # deliberately separate from the primary m-ws connection state: a 101
    # transport handshake is not proof that business authentication succeeded.
    titan_state: str = "UNKNOWN"
    titan_enabled: bool = False
    titan_last_error: Optional[str] = None
    titan_connected_at: Optional[datetime] = None
    titan_authenticated_at: Optional[datetime] = None
    last_titan_frame_at: Optional[datetime] = None
    titan_frame_count: int = 0
    titan_reconnect_count: int = 0
    titan_last_retry_at: Optional[datetime] = None
    titan_next_retry_delay: Optional[float] = None


class ConnectionStatusManager:
    """
    连接状态管理器 - 线程安全

    职责边界：
    - 仅负责存储和查询连接状态
    - 不负责创建/销毁连接
    - 不持有任何 PDDChannel 实例引用
    - 线程安全（使用 RLock）

    单例管理：通过 DI 容器注册为单例（推荐方式）。
    """

    def __init__(self):
        # 仅在首次初始化时设置，避免单例模式下重复初始化
        if not hasattr(self, '_initialized') or not self._initialized:
            self._connections: Dict[str, ConnectionStatus] = {}
            self._lock = RLock()
            self._initialized = True

    def update_status(
        self,
        shop_id: str,
        user_id: str,
        username: str,
        state: ConnectionState,
        error: str = None
    ) -> None:
        """更新连接状态"""
        connection_key = f"{shop_id}_{user_id}"
        with self._lock:
            if connection_key not in self._connections:
                self._connections[connection_key] = ConnectionStatus(
                    shop_id=shop_id,
                    user_id=user_id,
                    username=username,
                    state=state
                )

            status = self._connections[connection_key]
            status.state = state

            if state == ConnectionState.CONNECTED:
                status.connect_time = datetime.now()
                status.last_connect_time = datetime.now()
                status.last_error = None
            elif state == ConnectionState.CONNECTING:
                status.connect_time = None
            elif state == ConnectionState.ERROR and error:
                status.error_count += 1
                status.last_error = error
            elif state == ConnectionState.RECONNECTING:
                status.reconnect_count += 1

    def get_all_status(self) -> List[ConnectionStatus]:
        """获取所有连接状态"""
        with self._lock:
            return list(self._connections.values())

    def get_connected_count(self) -> int:
        """获取当前连接数"""
        with self._lock:
            return sum(
                1 for status in self._connections.values()
                if status.state == ConnectionState.CONNECTED
            )

    def get_status(self, shop_id: str, user_id: str) -> Optional[ConnectionStatus]:
        """获取指定连接状态"""
        connection_key = f"{shop_id}_{user_id}"
        with self._lock:
            return self._connections.get(connection_key)

    def record_heartbeat(self, shop_id: str, user_id: str, latency: float = None) -> None:
        """记录最近一次成功心跳，不改变连接状态。"""
        connection_key = f"{shop_id}_{user_id}"
        with self._lock:
            status = self._connections.get(connection_key)
            if status:
                status.last_heartbeat_time = datetime.now()
                status.last_heartbeat_latency = latency

    def record_ws_message(self, shop_id: str, user_id: str) -> None:
        """Record a received WebSocket frame without changing connection state."""
        connection_key = f"{shop_id}_{user_id}"
        with self._lock:
            status = self._connections.get(connection_key)
            if status:
                status.last_ws_message_at = datetime.now()
                status.ws_frame_count += 1

    def record_titan_status(
        self,
        shop_id: str,
        user_id: str,
        state: str,
        error: str = None,
    ) -> None:
        """Record Titan transport/auth state without changing m-ws state."""
        connection_key = f"{shop_id}_{user_id}"
        with self._lock:
            status = self._connections.get(connection_key)
            if not status:
                return
            status.titan_state = str(state or "UNKNOWN")
            status.titan_enabled = True
            status.titan_last_error = str(error or "") or None
            if status.titan_state == "TRANSPORT_CONNECTED":
                status.titan_connected_at = datetime.now()
            elif status.titan_state == "AUTH_OK":
                status.titan_authenticated_at = datetime.now()

    def record_titan_frame(self, shop_id: str, user_id: str) -> None:
        """Record a Titan binary frame after business auth has succeeded."""
        connection_key = f"{shop_id}_{user_id}"
        with self._lock:
            status = self._connections.get(connection_key)
            if status:
                status.last_titan_frame_at = datetime.now()
                status.titan_frame_count += 1

    def record_titan_retry(
        self,
        shop_id: str,
        user_id: str,
        next_delay: float = None,
    ) -> None:
        """Record a Titan reconnect schedule without changing m-ws state."""
        connection_key = f"{shop_id}_{user_id}"
        with self._lock:
            status = self._connections.get(connection_key)
            if status:
                status.titan_reconnect_count += 1
                status.titan_last_retry_at = datetime.now()
                status.titan_next_retry_delay = (
                    float(next_delay) if next_delay is not None else None
                )

    def clear_connection(self, shop_id: str, user_id: str) -> None:
        """清除连接记录"""
        connection_key = f"{shop_id}_{user_id}"
        with self._lock:
            self._connections.pop(connection_key, None)

    def clear_all(self) -> None:
        """清空所有连接状态（应用关闭时调用）"""
        with self._lock:
            self._connections.clear()
