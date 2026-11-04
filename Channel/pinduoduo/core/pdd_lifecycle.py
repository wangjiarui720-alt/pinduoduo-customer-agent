# 生命周期管理模块
import asyncio
import json
import os
import time
from urllib.parse import urlencode
import websockets
from websockets import exceptions as ws_exceptions
from typing import Optional, Any
from utils.logger_loguru import get_logger
from Channel.pinduoduo.utils.API.get_token import GetToken
from Channel.pinduoduo.utils.API.get_titan_token import GetTitanToken
from Channel.pinduoduo.core.titan_protocol import (
    CLIENT_SEQ_START,
    KEEPALIVE_INTERVAL_SECONDS,
    build_titan_ack_frame,
    build_titan_keepalive_frame,
    build_titan_session_frame,
    build_titan_sync_frame,
    describe_titan_frame,
    is_titan_control_frame,
    is_titan_session_ok,
    parse_titan_push_meta,
)
from config import config


class PlatformAuthError(RuntimeError):
    """WebSocket transport opened but the platform rejected business auth."""


TITAN_RETRY_INITIAL_DELAY = 30.0
TITAN_RETRY_MAX_DELAY = 300.0
TITAN_RETRY_BACKOFF_FACTOR = 2.0
# 服务器对闲置 titan 会话约 55 秒回收（实测：无客户端帧的连接 ~54.6s 被关
# 闭）。浏览器通过每 ~45s 发一个 16B 保活帧维持单连接持续存活；app 已实现
# 同款保活（KEEPALIVE_INTERVAL_SECONDS）。保活失效等意外关闭时，用短间隔
# 快速重连压缩盲区；认证失败仍走指数退避，避免重连风暴。
TITAN_RECONNECT_FAST_DELAY = 3.0

# Titan 注册门控：环境变量 PDD_TITAN_REGISTER_SHOPS（逗号分隔店铺 ID，或
# ``*`` 表示所有当前账号）。直接启动 app 时由入口设置为 ``*``，确保新增
# 店铺也能进入同一业务认证链路；显式列表仍可用于受控回滚/诊断。
_TITAN_REGISTER_SHOPS = frozenset(
    s.strip() for s in os.getenv("PDD_TITAN_REGISTER_SHOPS", "").split(",") if s.strip()
)


def next_titan_retry_delay(delay: float) -> float:
    """Return the next conservative Titan retry delay.

    Titan business authentication is currently not fully observable.  Keep
    retries bounded and slow so an unavailable/unauthenticated socket cannot
    create a reconnect storm.  The caller resets to the initial delay after a
    successful business-auth handshake.
    """
    try:
        current = float(delay)
    except (TypeError, ValueError):
        current = TITAN_RETRY_INITIAL_DELAY
    if current < TITAN_RETRY_INITIAL_DELAY:
        current = TITAN_RETRY_INITIAL_DELAY
    return min(current * TITAN_RETRY_BACKOFF_FACTOR, TITAN_RETRY_MAX_DELAY)


def build_platform_ws_url(base_url: str, access_token: str, version: str) -> str:
    """Build a platform socket URL without ever logging the credential."""
    params = {
        "access_token": access_token,
        "role": "mall_cs",
        "client": "web",
        "version": version,
    }
    return f"{base_url}?{urlencode(params)}"


def parse_ws_auth_result(frame):
    """Return True/False for an explicit auth frame, otherwise None."""
    if not isinstance(frame, str):
        return None
    try:
        payload = json.loads(frame)
    except (TypeError, ValueError, RecursionError):
        return None
    if not isinstance(payload, dict) or payload.get("response") != "auth":
        return None
    auth = payload.get("auth")
    if not isinstance(auth, dict):
        return False
    return str(auth.get("result") or "").strip().lower() == "ok"


class LifecycleMixin:
    """生命周期管理 Mixin"""

    @staticmethod
    def _build_queue_name(shop_id: str, user_id: str) -> str:
        """按账号隔离消息队列/消费者，避免同店多账号共享同一 asyncio 资源。"""
        return f"pdd_{shop_id}_{user_id}"

    async def start_account(self, shop_id: str, user_id: str, on_success: callable, on_failure: callable):
        """启动指定店铺下账号"""
        account_info = db_manager.get_account(self.channel_name, shop_id, user_id)
        if not account_info:
            error_msg = f"账号 {user_id} 在数据库中不存在"
            self.logger.error(error_msg)
            on_failure(error_msg)
            return

        username = account_info.get("username", user_id)
        connection_key = f"{shop_id}_{user_id}"

        self.status_manager.update_status(shop_id, user_id, username, ConnectionState.CONNECTING)

        if connection_key in self._reconnect_tasks:
            self._reconnect_tasks[connection_key].cancel()
            del self._reconnect_tasks[connection_key]

        if self.reconnect_config.enable_auto_reconnect:
            connect_task = asyncio.create_task(
                self._connect_with_retry(shop_id, user_id, username, on_success, on_failure)
            )
        else:
            connect_task = asyncio.create_task(
                self._connect_single_attempt(shop_id, user_id, username, on_success, on_failure)
            )

        self._reconnect_tasks[connection_key] = connect_task

    async def stop_account(self, shop_id: str, user_id: str):
        """停止指定店铺下账号"""
        try:
            account_info = db_manager.get_account(self.channel_name, shop_id, user_id)
            if not account_info:
                self.logger.warning(f"账号 {user_id} 不存在，无法停止")
                return

            username = account_info.get("username", user_id)
            connection_key = f"{shop_id}_{user_id}"

            self.logger.info(f"正在停止店铺 {shop_id} 账号 {username}")

            if self._stop_event:
                self._stop_event.set()

            if connection_key in self._reconnect_tasks:
                task = self._reconnect_tasks[connection_key]
                if not task.done():
                    task.cancel()
                    try:
                        await asyncio.wait_for(task, timeout=5.0)
                    except asyncio.CancelledError:
                        self.logger.debug(f"重连任务已被取消: {connection_key}")
                    except asyncio.TimeoutError:
                        self.logger.warning(f"重连任务取消超时: {connection_key}")
                    except Exception as task_error:
                        self.logger.error(f"等待重连任务完成时出错: {task_error}")
                del self._reconnect_tasks[connection_key]
                self.logger.debug(f"已清理重连任务: {connection_key}")

            if connection_key in self._heartbeat_tasks:
                task = self._heartbeat_tasks[connection_key]
                if not task.done():
                    task.cancel()
                    try:
                        await asyncio.wait_for(task, timeout=3.0)
                    except asyncio.CancelledError:
                        self.logger.debug(f"心跳任务已被取消: {connection_key}")
                    except asyncio.TimeoutError:
                        self.logger.warning(f"心跳任务取消超时: {connection_key}")
                    except Exception as task_error:
                        self.logger.error(f"等待心跳任务完成时出错: {task_error}")
                del self._heartbeat_tasks[connection_key]
                self.logger.debug(f"已清理心跳任务: {connection_key}")

            await self._cancel_titan_task(connection_key)

            self.status_manager.update_status(shop_id, user_id, username, ConnectionState.DISCONNECTED)

            if self.ws:
                await self._safe_close_websocket(self.ws)
                self.logger.info(f"已关闭店铺 {shop_id} 账号 {username} 的WebSocket连接")
            else:
                self.logger.warning(f"店铺 {shop_id} 账号 {username} 的WebSocket连接已经关闭或不存在")

            await self.cleanup_processing_tasks()

            queue_name = self._build_queue_name(shop_id, user_id)
            await self._cleanup_resources(queue_name)

            self.logger.info(f"成功停止店铺 {shop_id} 账号 {username}")

        except Exception as e:
            self.logger.error(f"停止店铺 {shop_id} 账号 {user_id} 时发生错误: {str(e)}")

    async def init(self, shop_id: str, user_id: str, username: str, on_success: callable, on_failure: callable):
        """初始化WebSocket连接和消息处理系统"""
        try:
            self._stop_event = asyncio.Event()

            token = GetToken(shop_id, user_id)
            access_token = token.get_token()

            # A transport handshake with access_token=None can succeed while
            # mall-CS business authentication is rejected.  Do not expose
            # that account as online or start its consumer.
            if not access_token:
                error = f"账号 {username} AUTH_EXPIRED: 平台 token 不可用，需要重新登录"
                self.status_manager.update_status(
                    shop_id, user_id, username, ConnectionState.ERROR, error
                )
                self._mark_account_auth_expired(shop_id, user_id, username)
                self.logger.error(
                    f"P0_WS_AUTH_REQUIRED shop_id={shop_id} user_id={user_id} "
                    "reason=TOKEN_UNAVAILABLE"
                )
                on_failure(error)
                return

            queue_name = self._build_queue_name(shop_id, user_id)

            # Titan 业务会话需要 janus getAuthToken 的网页 JWT（s=17）；
            # getToken 的短 token 只对 m-ws 有效。仅对启用注册的店铺拉取，
            # 失败时该店铺退回“只连不注册”的冻结观察行为。
            titan_token = None
            if self._titan_register_enabled(shop_id):
                titan_token = GetTitanToken(shop_id, user_id).get_auth_token()
                if not titan_token:
                    self.logger.warning(
                        f"P0_TITAN_TOKEN_UNAVAILABLE shop_id={shop_id} user_id={user_id} "
                        "register_will_fallback=legacy_frozen"
                    )
            await self._setup_message_consumer(queue_name)

            full_url = build_platform_ws_url(self.base_url, access_token, self.API_VERSION)

            self.logger.debug(f"正在连接到拼多多WebSocket: {shop_id}-{username}")

            async with websockets.connect(
                full_url,
                ping_interval=60,
                ping_timeout=30,
                max_size=10**7,
                compression=None,
                close_timeout=10
            ) as websocket:
                self.ws = websocket
                self.resource_manager.register_websocket(
                    websocket,
                    f"PDD WebSocket ({shop_id}-{username})"
                )
                self.logger.debug(f"WebSocket连接已建立: {shop_id}-{username}")

                if self.ws and not self._is_ws_closed(self.ws):
                    self.logger.debug(f"WebSocket连接正常: {shop_id}-{username}")
                else:
                    self.logger.error(f"WebSocket连接异常: {shop_id}-{username}")

                pending_messages = await self._await_ws_auth(
                    websocket, shop_id, user_id, username, source="m_ws"
                )
                self.status_manager.update_status(shop_id, user_id, username, ConnectionState.CONNECTED)
                self._sync_account_online(shop_id, user_id, username)
                self.logger.debug(f"暂时跳过在线状态设置: {shop_id}-{username}")

                on_success()
                self.logger.info(
                    f"P0_WS_CONNECTED shop_id={shop_id} user_id={user_id} username={username} "
                    f"reconcile_required=true connected_at={time.time():.3f}"
                )

                # The browser's message stream is a separate Titan socket.
                # Start it only after m-ws business auth succeeds; failures
                # remain UNKNOWN/UNAVAILABLE and never mark the account offline.
                connection_key = f"{shop_id}_{user_id}"
                titan_task = asyncio.create_task(
                    self._titan_notification_loop(
                        shop_id, user_id, username, queue_name, access_token,
                        titan_token=titan_token,
                    )
                )
                self._titan_tasks[connection_key] = titan_task
                record_titan_status = getattr(self.status_manager, "record_titan_status", None)
                if record_titan_status:
                    record_titan_status(shop_id, user_id, "UNKNOWN")
                self.logger.info(
                    f"P0_TITAN_START shop_id={shop_id} user_id={user_id} "
                    "source=titan_ws "
                    f"register={'enabled' if self._titan_register_enabled(shop_id) else 'disabled'} "
                    "reconcile_status=UNKNOWN"
                )

                heartbeat_task = None
                if self.heartbeat_config.enable_heartbeat:
                    connection_key = f"{shop_id}_{user_id}"
                    heartbeat_task = asyncio.create_task(
                        self._heartbeat_loop(websocket, shop_id, user_id, username)
                    )
                    self._heartbeat_tasks[connection_key] = heartbeat_task
                    self.logger.debug(f"心跳检查已启动: {shop_id}-{username}")

                message_task = asyncio.create_task(
                    self._message_loop(
                        websocket, shop_id, user_id, username, queue_name,
                        initial_messages=pending_messages,
                    )
                )

                stop_task = asyncio.create_task(self._stop_event.wait())

                try:
                    tasks = [message_task, stop_task]
                    if heartbeat_task:
                        tasks.append(heartbeat_task)

                    done, pending = await asyncio.wait(
                        tasks,
                        return_when=asyncio.FIRST_COMPLETED
                    )

                    should_cleanup = False
                    if stop_task in done:
                        self.logger.debug(f"收到停止信号: {shop_id}-{username}")
                        should_cleanup = True
                    else:
                        self.logger.warning(
                            f"P0_WS_DISCONNECTED shop_id={shop_id} user_id={user_id} username={username} "
                            f"disconnected_at={time.time():.3f} reason=message_loop_ended"
                        )
                        self.logger.warning(f"消息循环异常结束: {shop_id}-{username}")
                        should_cleanup = True

                    for task in pending:
                        task.cancel()
                        try:
                            await asyncio.wait_for(task, timeout=3.0)
                        except (asyncio.CancelledError, asyncio.TimeoutError, asyncio.InvalidStateError):
                            pass
                        except Exception as e:
                            self.logger.debug(f"等待任务取消时出错: {e}")

                    if should_cleanup:
                        if stop_task in done:
                            await self._cleanup_resources(
                                self._build_queue_name(shop_id, user_id),
                                cleanup_reconnect_tasks=True,
                                cleanup_heartbeat_tasks=True,
                                cleanup_all_websockets=True,
                                stop_consumer=True,
                            )
                        else:
                            await self._cleanup_resources(
                                self._build_queue_name(shop_id, user_id),
                                cleanup_reconnect_tasks=False,
                                cleanup_heartbeat_tasks=False,
                                cleanup_all_websockets=False,
                                stop_consumer=False,
                            )
                            raise RuntimeError(f"message loop ended unexpectedly: {shop_id}-{username}")

                except asyncio.CancelledError:
                    self.logger.debug(f"WebSocket任务被取消: {shop_id}-{username}")
                    message_task.cancel()
                    if heartbeat_task:
                        heartbeat_task.cancel()
                    try:
                        await asyncio.wait_for(message_task, timeout=3.0)
                    except (asyncio.CancelledError, asyncio.TimeoutError, asyncio.InvalidStateError):
                        pass
                    if heartbeat_task:
                        try:
                            await asyncio.wait_for(heartbeat_task, timeout=3.0)
                        except (asyncio.CancelledError, asyncio.TimeoutError, asyncio.InvalidStateError):
                            pass
                    await self._cleanup_resources(self._build_queue_name(shop_id, user_id))

        except ws_exceptions.ConnectionClosed as e:
            self.logger.warning(
                f"P0_WS_DISCONNECTED shop_id={shop_id} user_id={user_id} username={username} "
                f"disconnected_at={time.time():.3f} reason=connection_closed"
            )
            self.status_manager.update_status(shop_id, user_id, username, ConnectionState.ERROR, str(e))
            self.logger.warning(f"WebSocket连接已关闭: {shop_id}-{username}, 错误: {str(e)}")
            await self._cleanup_resources(self._build_queue_name(shop_id, user_id))
            if self.reconnect_config.enable_auto_reconnect and not (self._stop_event and self._stop_event.is_set()):
                raise RuntimeError(f"WebSocket连接已关闭: {e}")
            on_failure(f"WebSocket连接已关闭: {e}")
        except PlatformAuthError as e:
            error = f"账号 {username} AUTH_EXPIRED: {e}"
            self.status_manager.update_status(shop_id, user_id, username, ConnectionState.ERROR, error)
            self._mark_account_auth_expired(shop_id, user_id, username)
            self.logger.error(
                f"P0_WS_AUTH_FAILED shop_id={shop_id} user_id={user_id} reason={e}"
            )
            await self._cleanup_resources(self._build_queue_name(shop_id, user_id))
            on_failure(error)
        except Exception as e:
            self.logger.warning(
                f"P0_WS_DISCONNECTED shop_id={shop_id} user_id={user_id} username={username} "
                f"disconnected_at={time.time():.3f} reason=exception"
            )
            self.status_manager.update_status(shop_id, user_id, username, ConnectionState.ERROR, str(e))
            self.logger.error(f"WebSocket连接错误: {shop_id}-{username}, 错误: {str(e)}")
            await self._cleanup_resources(self._build_queue_name(shop_id, user_id))
            if self.reconnect_config.enable_auto_reconnect and not (self._stop_event and self._stop_event.is_set()):
                raise RuntimeError(f"WebSocket连接错误: {e}")
            on_failure(f"WebSocket连接错误: {e}")

    def request_stop(self):
        """请求停止WebSocket连接"""
        if self._stop_event:
            self._stop_event.set()

    async def stop_all_connections(self):
        """停止所有连接并清理所有任务"""
        try:
            self.logger.info("正在停止所有连接...")

            if self._stop_event:
                self._stop_event.set()

            for connection_key, task in list(self._reconnect_tasks.items()):
                if not task.done():
                    task.cancel()
                    try:
                        await asyncio.wait_for(task, timeout=5.0)
                    except (asyncio.CancelledError, asyncio.TimeoutError):
                        self.logger.debug(f"任务已取消或超时: {connection_key}")
                    except Exception as e:
                        self.logger.error(f"停止任务时出错: {connection_key}, {e}")
                del self._reconnect_tasks[connection_key]

            for connection_key, task in list(self._heartbeat_tasks.items()):
                if not task.done():
                    task.cancel()
                    try:
                        await asyncio.wait_for(task, timeout=3.0)
                    except (asyncio.CancelledError, asyncio.TimeoutError):
                        self.logger.debug(f"心跳任务已取消或超时: {connection_key}")
                    except Exception as e:
                        self.logger.error(f"停止心跳任务时出错: {connection_key}, {e}")
                del self._heartbeat_tasks[connection_key]

            if self.ws:
                await self._safe_close_websocket(self.ws)
                self.ws = None

            for connection_key in list(self._titan_tasks):
                await self._cancel_titan_task(connection_key)
            if self.titan_ws:
                await self._safe_close_websocket(self.titan_ws)
                self.titan_ws = None

            self.logger.info("所有连接已停止")

        except Exception as e:
            self.logger.error(f"停止所有连接时发生错误: {e}")

    async def _heartbeat_loop(self, websocket, shop_id: str, user_id: str, username: str):
        """心跳检查循环"""
        connection_key = f"{shop_id}_{user_id}"
        consecutive_failures = 0

        try:
            while not (self._stop_event and self._stop_event.is_set()):
                try:
                    start_time = time.time()
                    await websocket.ping()
                    response_time = time.time() - start_time

                    consecutive_failures = 0
                    self.logger.debug(f"心跳成功: {shop_id}-{username}, 响应时间: {response_time:.3f}s")
                    self.status_manager.record_heartbeat(shop_id, user_id, response_time)

                    status = self.status_manager.get_status(shop_id, user_id)
                    if status and status.state == ConnectionState.CONNECTED:
                        pass

                    await asyncio.sleep(self.heartbeat_config.heartbeat_interval)

                except asyncio.TimeoutError:
                    consecutive_failures += 1
                    self.logger.warning(f"心跳超时: {shop_id}-{username}, 连续失败: {consecutive_failures}")
                    await asyncio.sleep(self.heartbeat_config.heartbeat_timeout)

                except Exception as e:
                    consecutive_failures += 1
                    self.logger.warning(f"心跳失败: {shop_id}-{username}, 错误: {str(e)}, 连续失败: {consecutive_failures}")

                    if consecutive_failures >= self.heartbeat_config.max_heartbeat_failures:
                        self.logger.error(f"心跳检查失败次数过多，标记连接为错误状态: {shop_id}-{username}")
                        self.status_manager.update_status(
                            shop_id, user_id, username,
                            ConnectionState.ERROR,
                            f"心跳检查失败: 连续{consecutive_failures}次失败"
                        )
                        break

                    await asyncio.sleep(self.heartbeat_config.heartbeat_timeout)

        except asyncio.CancelledError:
            self.logger.debug(f"心跳循环被取消: {shop_id}-{username}")
        except Exception as e:
            self.logger.error(f"心跳循环异常: {shop_id}-{username}, 错误: {str(e)}")
        finally:
            if connection_key in self._heartbeat_tasks:
                del self._heartbeat_tasks[connection_key]
            self.logger.debug(f"心跳循环已结束: {shop_id}-{username}")

    def _titan_register_enabled(self, shop_id: str) -> bool:
        """该店铺是否启用真实 Titan 注册。"""
        return "*" in _TITAN_REGISTER_SHOPS or str(shop_id) in _TITAN_REGISTER_SHOPS

    async def _titan_register_handshake(
        self,
        websocket,
        shop_id: str,
        user_id: str,
        access_token: str,
        seq_holder: list,
        timeout: float = 10.0,
    ):
        """发送 titan.session 注册帧，等待会话应答，随后发送 titan.sync。

        注册帧与应答帧的字段布局来自真实抓包（titan_protocol 模块）。
        会话应答以 topic 回显 + field2=1 判定为业务认证成功；超时抛
        PlatformAuthError("AUTH_TIMEOUT")，与既有认证失败路径一致。
        返回期间缓冲的其它帧（由调用方统一交给接收循环）。
        """
        pending = []
        pending_kinds = {"text": 0, "binary": 0, "other": 0}
        seq = seq_holder[0]
        session_frame = build_titan_session_frame(access_token, user_id, seq)
        await websocket.send(session_frame)
        self.logger.info(
            f"P0_TITAN_SESSION_SENT shop_id={shop_id} user_id={user_id} "
            f"seq={seq} size={len(session_frame)}"
        )
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = max(0.1, deadline - asyncio.get_running_loop().time())
            try:
                frame = await asyncio.wait_for(websocket.recv(), timeout=remaining)
            except asyncio.TimeoutError as exc:
                self.logger.warning(
                    f"P0_TITAN_SESSION_TIMEOUT shop_id={shop_id} user_id={user_id} "
                    f"pending_count={len(pending)} pending_kinds={pending_kinds}"
                )
                raise PlatformAuthError("AUTH_TIMEOUT") from exc
            if is_titan_session_ok(frame):
                seq += 1
                seq_holder[0] = seq
                await websocket.send(build_titan_sync_frame(seq))
                self.logger.info(
                    f"P0_TITAN_SESSION_OK shop_id={shop_id} user_id={user_id} "
                    f"seq={seq} sync_sent=1"
                )
                return pending
            pending.append(frame)
            self.logger.info(
                f"P0_TITAN_SESSION_PENDING_FRAME shop_id={shop_id} user_id={user_id} "
                f"frame_desc={json.dumps(describe_titan_frame(frame), ensure_ascii=False)}"
            )
            # 首次收到非预期回帧时落盘原文，供离线协议对比（含脱敏，勿提交）。
            if not getattr(self, "_titan_raw_dumped", False) \
                    and isinstance(frame, (bytes, bytearray, memoryview)):
                dump_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(
                    os.path.dirname(os.path.abspath(__file__))))), "temp")
                os.makedirs(dump_dir, exist_ok=True)
                dump_path = os.path.join(
                    dump_dir, f"titan_session_response_{shop_id}_{int(time.time())}.bin")
                with open(dump_path, "wb") as fh:
                    fh.write(bytes(frame))
                self._titan_raw_dumped = True
                self.logger.info(f"P0_TITAN_SESSION_RAW_DUMP path={dump_path}")
            if isinstance(frame, str):
                pending_kinds["text"] += 1
            elif isinstance(frame, (bytes, bytearray, memoryview)):
                pending_kinds["binary"] += 1
            else:
                pending_kinds["other"] += 1
            if len(pending) >= 32:
                self.logger.warning(
                    f"P0_TITAN_SESSION_NOT_CONFIRMED shop_id={shop_id} user_id={user_id} "
                    f"pending_count={len(pending)}"
                )
                raise PlatformAuthError("AUTH_NOT_CONFIRMED")

    async def _await_ws_auth(
        self,
        websocket,
        shop_id: str,
        user_id: str,
        username: str,
        source: str = "m_ws",
        timeout: float = 10.0,
    ):
        """Wait for explicit platform auth before exposing a socket as ready."""
        pending = []
        pending_kinds = {"text": 0, "binary": 0, "other": 0}
        deadline = asyncio.get_running_loop().time() + timeout
        while True:
            remaining = max(0.1, deadline - asyncio.get_running_loop().time())
            try:
                frame = await asyncio.wait_for(websocket.recv(), timeout=remaining)
            except asyncio.TimeoutError as exc:
                self.logger.warning(
                    f"P0_WS_AUTH_TIMEOUT source={source} shop_id={shop_id} user_id={user_id} "
                    f"pending_count={len(pending)} pending_kinds={pending_kinds}"
                )
                raise PlatformAuthError("AUTH_TIMEOUT") from exc
            result = parse_ws_auth_result(frame)
            if result is True:
                auth_event = "P0_WS_AUTH_OK" if source == "m_ws" else "P0_TITAN_AUTH_OK"
                self.logger.info(
                    f"{auth_event} shop_id={shop_id} "
                    f"user_id={user_id} username={username}"
                )
                return pending
            if result is False:
                raise PlatformAuthError("AUTH_REJECTED")
            pending.append(frame)
            if isinstance(frame, str):
                pending_kinds["text"] += 1
            elif isinstance(frame, (bytes, bytearray, memoryview)):
                pending_kinds["binary"] += 1
            else:
                pending_kinds["other"] += 1
            if len(pending) >= 32:
                self.logger.warning(
                    f"P0_WS_AUTH_NOT_CONFIRMED source={source} shop_id={shop_id} user_id={user_id} "
                    f"pending_count={len(pending)} pending_kinds={pending_kinds}"
                )
                raise PlatformAuthError("AUTH_NOT_CONFIRMED")

    async def _message_loop(
        self, websocket, shop_id: str, user_id: str, username: str,
        queue_name: str, initial_messages=None,
    ):
        """消息接收循环"""
        try:
            self.logger.info(f"消息循环开始: {shop_id}-{username}")

            async def schedule_frame(message, *, preloaded=False):
                if self._stop_event and self._stop_event.is_set():
                    self.logger.info(f"停止事件已设置，退出消息循环: {shop_id}-{username}")
                    return False
                capture = getattr(self, "_reception_capture_frame", None)
                receipt = capture("m_ws", websocket, preloaded=preloaded) if callable(capture) else None
                # 只记录帧级指标，不记录正文，便于区分“连接在线”和“实际收到数据”。
                self._ws_frame_count = getattr(self, "_ws_frame_count", 0) + 1
                self._last_ws_message_at = time.time()
                record_ws_message = getattr(self.status_manager, "record_ws_message", None)
                if record_ws_message:
                    record_ws_message(shop_id, user_id)
                if self._ws_frame_count == 1 or self._ws_frame_count % 100 == 0:
                    frame_kind = "binary" if isinstance(message, (bytes, bytearray, memoryview)) else "text"
                    frame_size = len(message) if hasattr(message, "__len__") else 0
                    self.logger.info(
                        f"P0_WS_FRAME_RECEIVED shop_id={shop_id} user_id={user_id} "
                        f"frame_count={self._ws_frame_count} kind={frame_kind} size={frame_size} "
                        f"received_at={self._last_ws_message_at:.3f}"
                    )
                processing = self._process_websocket_message_concurrent(
                    message, shop_id, user_id, username, queue_name)
                bind = getattr(self, "_reception_bind_receipt", None)
                task = asyncio.create_task(bind(processing, receipt) if callable(bind) else processing)
                self.processing_tasks.add(task)
                task.add_done_callback(self.processing_tasks.discard)
                return True

            for message in initial_messages or []:
                if not await schedule_frame(message, preloaded=True):
                    return

            async for message in websocket:
                if not await schedule_frame(message):
                    break

        except ws_exceptions.ConnectionClosed as cc:
            self.logger.warning(f"WebSocket连接正常关闭: {shop_id}-{username}, 代码: {cc.code}")
        except ws_exceptions.ConnectionClosedError as cce:
            self.logger.error(f"WebSocket连接异常关闭: {shop_id}-{username}, 错误: {cce}")
        except Exception as e:
            self.logger.error(f"消息循环错误: {shop_id}-{username}, 错误: {str(e)}")

    async def _titan_notification_loop(
        self,
        shop_id: str,
        user_id: str,
        username: str,
        queue_name: str,
        access_token: str,
        titan_token: Optional[str] = None,
    ):
        """Receive Titan binary notifications without changing account state.

        The m-ws socket is retained as the account/auth control channel. Titan
        is deliberately best-effort: it reconnects slowly and sends only
        binary frames into the existing parser/Inbox path. Text auth/control
        frames are ignored here because they are not customer messages.
        """
        connection_key = f"{shop_id}_{user_id}"
        retry_delay = TITAN_RETRY_INITIAL_DELAY
        frame_count = 0
        verified_once = False
        try:
            while not (self._stop_event and self._stop_event.is_set()):
                websocket = None
                retry_reason = "transport_error"
                keepalive_task = None
                try:
                    version = getattr(self, "titan_ws_version", None) or self.API_VERSION
                    full_url = build_platform_ws_url(
                        getattr(self, "titan_base_url", "wss://titan-ws.pinduoduo.com/"),
                        access_token,
                        version,
                    )
                    async with websockets.connect(
                        full_url,
                        ping_interval=60,
                        ping_timeout=30,
                        max_size=10**7,
                        compression=None,
                        close_timeout=10,
                    ) as websocket:
                        self.titan_ws = websocket
                        self.resource_manager.register_websocket(
                            websocket,
                            f"PDD Titan WebSocket ({shop_id}-{username})",
                        )
                        frame_count = 0
                        record_titan_status = getattr(self.status_manager, "record_titan_status", None)
                        if record_titan_status:
                            record_titan_status(shop_id, user_id, "TRANSPORT_CONNECTED")
                        self.logger.info(
                            f"P0_TITAN_TRANSPORT_CONNECTED shop_id={shop_id} user_id={user_id} "
                            "business_auth=UNKNOWN reconcile_status=UNKNOWN"
                        )
                        seq_holder = [CLIENT_SEQ_START]
                        titan_registered = self._titan_register_enabled(shop_id)
                        if titan_registered:
                            # 会话帧必须携带 janus 网页 JWT（s=17）；该 JWT 有效
                            # 期约 2-3 分钟，因此每次（重）连接都重新拉取，绝不复用
                            # 可能已过期的旧 token。缺失时退回 getToken 短 token
                            # （预期被拒，仅作诊断可见）。
                            session_token = titan_token or access_token
                            try:
                                fresh_titan_token = GetTitanToken(
                                    shop_id, user_id
                                ).get_auth_token()
                                if fresh_titan_token:
                                    session_token = fresh_titan_token
                            except Exception as exc:  # noqa: BLE001 - 拉取失败不阻塞
                                self.logger.warning(
                                    f"P0_TITAN_TOKEN_REFRESH_FAILED shop_id={shop_id} "
                                    f"user_id={user_id} error={type(exc).__name__}"
                                )
                            if session_token is titan_token or not titan_token:
                                self.logger.warning(
                                    f"P0_TITAN_SESSION_USING_FALLBACK_TOKEN shop_id={shop_id} "
                                    f"user_id={user_id} reason=titan_token_unavailable"
                                )
                            pending_messages = await self._titan_register_handshake(
                                websocket, shop_id, user_id, session_token, seq_holder,
                                timeout=10.0,
                            )
                        else:
                            # 冻结观察：保持既有“只连不注册”行为。
                            pending_messages = await self._await_ws_auth(
                                websocket, shop_id, user_id, username,
                                source="titan", timeout=10.0,
                            )
                        # 注册成功后启动保活：浏览器每 ~45s 发一个 16B 保活帧，
                        # 服务器对闲置连接约 55s 回收；保活可让单连接持续存活。
                        if titan_registered:
                            keepalive_count = [0]

                            async def _titan_keepalive_loop():
                                try:
                                    while True:
                                        await asyncio.sleep(KEEPALIVE_INTERVAL_SECONDS)
                                        seq_holder[0] += 1
                                        keepalive = build_titan_keepalive_frame(seq_holder[0])
                                        await websocket.send(keepalive)
                                        keepalive_count[0] += 1
                                        if keepalive_count[0] == 1 or keepalive_count[0] % 10 == 0:
                                            self.logger.info(
                                                f"P0_TITAN_KEEPALIVE_SENT shop_id={shop_id} "
                                                f"user_id={user_id} seq={seq_holder[0]} "
                                                f"count={keepalive_count[0]}"
                                            )
                                except asyncio.CancelledError:
                                    raise
                                except Exception as exc:  # noqa: BLE001 - 保活失败仅告警
                                    self.logger.warning(
                                        f"P0_TITAN_KEEPALIVE_STOPPED shop_id={shop_id} "
                                        f"user_id={user_id} error={type(exc).__name__}"
                                    )

                            keepalive_task = asyncio.create_task(_titan_keepalive_loop())
                        # 已认证成功。正常情况下保活帧维持连接长期存活；若意外
                        # 断开（保活失效/服务器抖动），用快速重连基线压缩盲区；
                        # 认证失败仍从该值开始指数退避。
                        retry_delay = TITAN_RETRY_INITIAL_DELAY
                        verified_once = True
                        if record_titan_status:
                            record_titan_status(shop_id, user_id, "AUTH_OK")
                        authenticated = getattr(self, "_reception_titan_authenticated", None)
                        if callable(authenticated):
                            authenticated(websocket)
                        self.logger.info(
                            f"P0_TITAN_AUTH_OK shop_id={shop_id} user_id={user_id} "
                            f"business_auth=VERIFIED register={'enabled' if titan_registered else 'legacy_wait'}"
                        )

                        async def schedule_titan_frame(message, *, preloaded=False):
                            if not isinstance(message, (bytes, bytearray, memoryview)):
                                return
                            capture = getattr(self, "_reception_capture_frame", None)
                            receipt = capture("titan", websocket, preloaded=preloaded) if callable(capture) else None
                            nonlocal frame_count
                            frame_count += 1
                            now = time.time()
                            self._last_ws_message_at = now
                            record_ws_message = getattr(self.status_manager, "record_ws_message", None)
                            if record_ws_message:
                                record_ws_message(shop_id, user_id)
                            # Keep transport/control frames out of the generic
                            # customer-message path.  In particular, the
                            # browser-compatible 16B keepalive otherwise
                            # becomes a repeated UNKNOWN_PUSH_TYPE log entry.
                            # We still count it as a raw WebSocket frame above;
                            # Titan business-frame metrics below remain about
                            # frames eligible for message processing.
                            if is_titan_control_frame(message):
                                return
                            record_titan_frame = getattr(self.status_manager, "record_titan_frame", None)
                            if record_titan_frame:
                                record_titan_frame(shop_id, user_id)
                            if frame_count == 1 or frame_count % 100 == 0:
                                self.logger.info(
                                    f"P0_TITAN_FRAME_RECEIVED shop_id={shop_id} user_id={user_id} "
                                    f"frame_count={frame_count} size={len(message)} received_at={now:.3f}"
                                )
                            if titan_registered:
                                push_meta = parse_titan_push_meta(message)
                                if push_meta:
                                    seq_holder[0] += 1
                                    ack = build_titan_ack_frame(
                                        push_meta["msg_id"], push_meta["msg_type"],
                                        push_meta["extensions"], seq_holder[0],
                                    )
                                    try:
                                        await websocket.send(ack)
                                        if frame_count == 1 or frame_count % 20 == 0:
                                            self.logger.info(
                                                f"P0_TITAN_ACK_SENT shop_id={shop_id} user_id={user_id} "
                                                f"msg_id={push_meta['msg_id']} seq={seq_holder[0]} "
                                                f"size={len(ack)}"
                                            )
                                    except Exception as exc:  # noqa: BLE001 - 不影响接收
                                        self.logger.warning(
                                            f"P0_TITAN_ACK_FAILED shop_id={shop_id} user_id={user_id} "
                                            f"error={type(exc).__name__}"
                                        )
                            processing = self._process_websocket_message_concurrent(
                                message, shop_id, user_id, username, queue_name)
                            bind = getattr(self, "_reception_bind_receipt", None)
                            task = asyncio.create_task(bind(processing, receipt) if callable(bind) else processing)
                            self.processing_tasks.add(task)
                            task.add_done_callback(self.processing_tasks.discard)

                        for message in pending_messages:
                            await schedule_titan_frame(message, preloaded=True)
                        async for message in websocket:
                            if self._stop_event and self._stop_event.is_set():
                                break
                            # Titan text frames are auth/control.  Only binary
                            # frames can contain titan.notifyData payloads.
                            if not isinstance(message, (bytes, bytearray, memoryview)):
                                continue
                            await schedule_titan_frame(message)
                        self.logger.warning(
                            f"P0_TITAN_DISCONNECTED shop_id={shop_id} user_id={user_id} "
                            f"frames={frame_count} reason=stream_ended"
                        )
                        retry_reason = "stream_ended"
                except asyncio.CancelledError:
                    raise
                except PlatformAuthError as exc:
                    state = "AUTH_TIMEOUT" if str(exc) == "AUTH_TIMEOUT" else "AUTH_FAILED"
                    retry_reason = state.lower()
                    record_titan_status = getattr(self.status_manager, "record_titan_status", None)
                    if record_titan_status:
                        record_titan_status(shop_id, user_id, state, error=state)
                    self.logger.warning(
                        f"P0_TITAN_AUTH_FAILED shop_id={shop_id} user_id={user_id} "
                        f"reason={state} reconcile_status=UNKNOWN"
                    )
                except Exception as exc:
                    retry_reason = type(exc).__name__
                    record_titan_status = getattr(self.status_manager, "record_titan_status", None)
                    if record_titan_status:
                        record_titan_status(shop_id, user_id, "UNAVAILABLE", error=type(exc).__name__)
                    self.logger.warning(
                        f"P0_TITAN_UNAVAILABLE shop_id={shop_id} user_id={user_id} "
                        f"reason={type(exc).__name__} "
                        "reconcile_status=UNKNOWN"
                    )
                finally:
                    if keepalive_task is not None:
                        keepalive_task.cancel()
                    if websocket is not None and self.titan_ws is websocket:
                        retired = getattr(self, "_reception_titan_retired", None)
                        if callable(retired):
                            retired(websocket, retry_reason)
                        self.titan_ws = None

                if not (self._stop_event and self._stop_event.is_set()):
                    auth_failure = retry_reason in ("auth_timeout", "auth_failed", "auth_not_confirmed")
                    if verified_once and not auth_failure:
                        # 已认证成功的会话被平台 TTL 关闭：快速重连。
                        delay = TITAN_RECONNECT_FAST_DELAY
                        retry_delay = TITAN_RECONNECT_FAST_DELAY
                    else:
                        delay = retry_delay
                        retry_delay = next_titan_retry_delay(retry_delay)
                    record_titan_retry = getattr(self.status_manager, "record_titan_retry", None)
                    if record_titan_retry:
                        record_titan_retry(shop_id, user_id, retry_delay)
                    self.logger.info(
                        f"P0_TITAN_RETRY_SCHEDULED shop_id={shop_id} user_id={user_id} "
                        f"delay={delay:.1f}s next_delay={retry_delay:.1f}s reason={retry_reason} "
                        f"verified_once={verified_once}"
                    )
                    await asyncio.sleep(delay)
        except asyncio.CancelledError:
            self.logger.debug(f"Titan消息通道已取消: {shop_id}-{username}")
            raise
        finally:
            if self.titan_ws is not None:
                await self._safe_close_websocket(self.titan_ws)
                self.titan_ws = None
            current = asyncio.current_task()
            if self._titan_tasks.get(connection_key) is current:
                self._titan_tasks.pop(connection_key, None)

    async def _cancel_titan_task(self, connection_key: str) -> None:
        task = self._titan_tasks.pop(connection_key, None)
        if task and not task.done() and task is not asyncio.current_task():
            task.cancel()
            try:
                await asyncio.wait_for(task, timeout=3.0)
            except (asyncio.CancelledError, asyncio.TimeoutError, asyncio.InvalidStateError):
                pass
            except Exception as exc:
                self.logger.debug(f"清理 Titan 任务失败: {connection_key}, {exc}")
        if self.titan_ws:
            await self._safe_close_websocket(self.titan_ws)
            self.titan_ws = None

    async def _process_websocket_message_concurrent(self, message: str, shop_id: str, user_id: str, username: str, queue_name: str):
        """并发处理WebSocket消息"""
        async with self.message_semaphore:
            try:
                await self._process_websocket_message(message, shop_id, user_id, username, queue_name)
            except Exception as e:
                self.logger.error(f"并发处理消息失败: {e}")

    async def cleanup_processing_tasks(self):
        """清理所有处理任务"""
        if not self.processing_tasks:
            return

        self.logger.info(f"清理 {len(self.processing_tasks)} 个处理任务")
        for task in self.processing_tasks:
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
                except Exception as e:
                    self.logger.error(f"清理任务失败: {e}")

        self.processing_tasks.clear()

    async def _cleanup_reconnect_tasks(self):
        """清理所有重连任务"""
        try:
            for connection_key, task in list(self._reconnect_tasks.items()):
                if not task.done():
                    task.cancel()
                    try:
                        await asyncio.wait_for(task, timeout=5.0)
                    except (asyncio.CancelledError, asyncio.TimeoutError):
                        pass
                    except asyncio.InvalidStateError:
                        self.logger.debug(f"重连任务在不同的的事件循环中: {connection_key}")
                    except Exception as e:
                        self.logger.error(f"清理重连任务失败: {connection_key}, {e}")
            self._reconnect_tasks.clear()
        except Exception as e:
            self.logger.error(f"清理重连任务列表失败: {e}")

    async def _cleanup_heartbeat_tasks(self):
        """清理所有心跳任务"""
        try:
            for connection_key, task in list(self._heartbeat_tasks.items()):
                if not task.done():
                    task.cancel()
                    try:
                        await asyncio.wait_for(task, timeout=3.0)
                    except (asyncio.CancelledError, asyncio.TimeoutError):
                        pass
                    except asyncio.InvalidStateError:
                        self.logger.debug(f"心跳任务在不同的的事件循环中: {connection_key}")
                    except Exception as e:
                        self.logger.error(f"清理心跳任务失败: {connection_key}, {e}")
            self._heartbeat_tasks.clear()
        except Exception as e:
            self.logger.error(f"清理心跳任务列表失败: {e}")

    async def _cleanup_resources(
        self,
        queue_name: str,
        cleanup_reconnect_tasks: bool = True,
        cleanup_heartbeat_tasks: bool = True,
        cleanup_all_websockets: bool = True,
        stop_consumer: bool = True,
    ):
        """清理资源"""
        from Message import message_consumer_manager

        try:
            await self.cleanup_processing_tasks()
            if cleanup_reconnect_tasks:
                await self._cleanup_reconnect_tasks()
            if cleanup_heartbeat_tasks:
                await self._cleanup_heartbeat_tasks()
            # Titan is an independent notification socket; always cancel its
            # task before touching the shared resource manager, even when the
            # primary m-ws cleanup follows the partial/unexpected path.
            await self._cancel_titan_task(queue_name.replace("pdd_", "", 1))
            if cleanup_all_websockets:
                await self.resource_manager.cleanup_all()
            elif self.ws:
                await self._safe_close_websocket(self.ws)

            if stop_consumer:
                try:
                    await message_consumer_manager.stop_consumer(queue_name)
                    self.logger.debug(f"已停止消息消费者: {queue_name}")
                except asyncio.InvalidStateError:
                    self.logger.debug(f"消息消费者已在其他事件循环中停止: {queue_name}")
                except Exception as e:
                    self.logger.warning(f"停止消息消费者失败: {queue_name}, {e}")

            self.ws = None

        except Exception as e:
            self.logger.error(f"清理资源失败: {e}")

    def _sync_account_online(self, shop_id: str, user_id: str, username: str) -> None:
        """WebSocket 成功建立后清除短暂刷新失败留下的离线标记。"""
        try:
            updated = db_manager.update_account_status(
                self.channel_name, shop_id, user_id, 1
            )
            if updated:
                self.logger.info(
                    f"P0_ACCOUNT_STATUS_SYNC shop_id={shop_id} user_id={user_id} "
                    f"username={username} status=ONLINE reason=ws_connected"
                )
            else:
                self.logger.warning(
                    f"P0_ACCOUNT_STATUS_SYNC_FAILED shop_id={shop_id} user_id={user_id} "
                    f"username={username} reason=ws_connected"
                )
        except Exception as exc:
            self.logger.warning(
                f"P0_ACCOUNT_STATUS_SYNC_ERROR shop_id={shop_id} user_id={user_id} "
                f"username={username} error={exc}"
            )

    def _mark_account_auth_expired(self, shop_id: str, user_id: str, username: str) -> None:
        """Persist an expired session as offline so the UI cannot show stale online state."""
        try:
            updated = db_manager.update_account_status(
                getattr(self, "channel_name", "pinduoduo"), shop_id, user_id, 3
            )
            if updated:
                self.logger.info(
                    f"P0_ACCOUNT_STATUS_SYNC shop_id={shop_id} user_id={user_id} "
                    f"username={username} status=OFFLINE reason=auth_expired"
                )
            else:
                self.logger.warning(
                    f"P0_ACCOUNT_STATUS_SYNC_FAILED shop_id={shop_id} user_id={user_id} "
                    f"username={username} reason=auth_expired"
                )
        except Exception as exc:
            self.logger.warning(
                f"P0_ACCOUNT_STATUS_SYNC_ERROR shop_id={shop_id} user_id={user_id} "
                f"username={username} reason=auth_expired error={exc}"
            )


# 延迟导入避免循环依赖
from database import db_manager
from core.connection_status import ConnectionState

__all__ = ['LifecycleMixin']
