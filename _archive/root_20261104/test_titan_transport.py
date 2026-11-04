import asyncio
import json
import Channel.pinduoduo.core.pdd_lifecycle as lifecycle_module
from collections import deque
import unittest
from urllib.parse import parse_qs, urlsplit
from unittest.mock import ANY, AsyncMock, Mock, patch

from Channel.pinduoduo.core.pdd_lifecycle import (
    LifecycleMixin,
    PlatformAuthError,
    TITAN_RETRY_INITIAL_DELAY,
    TITAN_RETRY_MAX_DELAY,
    build_platform_ws_url,
    next_titan_retry_delay,
)
from Channel.pinduoduo.core.titan_protocol import build_titan_keepalive_frame
from core.titan_registration import ensure_titan_registration_scope


class _FakeTitanWebSocket:
    """Small in-memory socket used by the transport tests only."""

    def __init__(self, recv_frames=(), stream_frames=(), stop_event=None):
        self._recv_frames = deque(recv_frames)
        self._stream_frames = deque(stream_frames)
        self._stop_event = stop_event
        self.closed = False
        self.recv_started = asyncio.Event()

    async def recv(self):
        self.recv_started.set()
        if self._recv_frames:
            return self._recv_frames.popleft()
        # Keep an auth wait cancellable so cancellation can be asserted without
        # connecting to the real platform.
        await asyncio.Future()

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self._stream_frames:
            frame = self._stream_frames.popleft()
            # Let the processing task run before ending the fake stream.  This
            # also lets the loop observe the stop event without a long retry.
            if not self._stream_frames and self._stop_event is not None:
                asyncio.get_running_loop().call_later(0.02, self._stop_event.set)
            return frame
        await asyncio.sleep(0.05)
        raise StopAsyncIteration

    async def close(self):
        self.closed = True


class _FakeConnect:
    def __init__(self, websocket):
        self.websocket = websocket

    async def __aenter__(self):
        return self.websocket

    async def __aexit__(self, exc_type, exc, tb):
        await self.websocket.close()
        return False


def _lifecycle_harness(*, stop_event=None):
    owner = object.__new__(LifecycleMixin)
    owner.logger = Mock()
    owner.status_manager = Mock()
    owner.resource_manager = Mock()
    owner.processing_tasks = set()
    owner._titan_tasks = {}
    owner.titan_ws = None
    owner.titan_base_url = "wss://titan-ws.pinduoduo.com/"
    owner.titan_ws_version = "202609211105"
    owner.API_VERSION = "202506091557"
    owner._stop_event = stop_event or asyncio.Event()
    owner._safe_close_websocket = AsyncMock()
    owner._process_websocket_message_concurrent = AsyncMock()
    return owner


class TitanTransportContractTests(unittest.TestCase):
    def test_blank_registration_scope_defaults_to_all(self):
        environment = {"PDD_TITAN_REGISTER_SHOPS": "   "}
        self.assertEqual(ensure_titan_registration_scope(environment), "*")
        self.assertEqual(environment["PDD_TITAN_REGISTER_SHOPS"], "*")

    def test_explicit_registration_scope_is_preserved(self):
        environment = {"PDD_TITAN_REGISTER_SHOPS": "shop-1, shop-2"}
        self.assertEqual(
            ensure_titan_registration_scope(environment), "shop-1, shop-2"
        )
        self.assertEqual(environment["PDD_TITAN_REGISTER_SHOPS"], "shop-1, shop-2")

    def test_titan_registration_wildcard_covers_new_shops(self):
        owner = object.__new__(LifecycleMixin)
        original = lifecycle_module._TITAN_REGISTER_SHOPS
        try:
            lifecycle_module._TITAN_REGISTER_SHOPS = frozenset({"*"})
            self.assertTrue(owner._titan_register_enabled("new-shop-id"))
        finally:
            lifecycle_module._TITAN_REGISTER_SHOPS = original

    def test_titan_registration_explicit_list_remains_scoped(self):
        owner = object.__new__(LifecycleMixin)
        original = lifecycle_module._TITAN_REGISTER_SHOPS
        try:
            lifecycle_module._TITAN_REGISTER_SHOPS = frozenset({"shop-1"})
            self.assertTrue(owner._titan_register_enabled("shop-1"))
            self.assertFalse(owner._titan_register_enabled("shop-2"))
        finally:
            lifecycle_module._TITAN_REGISTER_SHOPS = original

    def test_titan_retry_delay_uses_bounded_exponential_backoff(self):
        delay = TITAN_RETRY_INITIAL_DELAY
        observed = []
        for _ in range(5):
            observed.append(delay)
            delay = next_titan_retry_delay(delay)

        self.assertEqual(observed, [30.0, 60.0, 120.0, 240.0, 300.0])
        self.assertEqual(delay, TITAN_RETRY_MAX_DELAY)

    def test_titan_retry_delay_clamps_invalid_or_short_values(self):
        self.assertEqual(next_titan_retry_delay(None), 60.0)
        self.assertEqual(next_titan_retry_delay("invalid"), 60.0)
        self.assertEqual(next_titan_retry_delay(1.0), 60.0)

    def test_url_contains_encoded_platform_context_without_plain_token(self):
        token = "token+/with?reserved"
        url = build_platform_ws_url(
            "wss://titan-ws.pinduoduo.com/", token, "202609211105"
        )
        self.assertEqual(urlsplit(url).scheme, "wss")
        values = parse_qs(urlsplit(url).query)
        self.assertEqual(values["access_token"], [token])
        self.assertEqual(values["role"], ["mall_cs"])
        self.assertEqual(values["client"], ["web"])
        self.assertEqual(values["version"], ["202609211105"])
        self.assertNotIn(token, url)

    def test_url_works_for_both_control_and_titan_hosts(self):
        for host in ("wss://m-ws.pinduoduo.com/", "wss://titan-ws.pinduoduo.com/"):
            url = build_platform_ws_url(host, "safe-token", "v1")
            self.assertTrue(url.startswith(host + "?"))


class TitanAuthGateAsyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_titan_auth_success_returns_pending_frames(self):
        owner = _lifecycle_harness()
        ws = _FakeTitanWebSocket(
            recv_frames=[
                b"pending-business-frame",
                json.dumps({"response": "auth", "auth": {"result": "ok"}}),
            ]
        )

        pending = await owner._await_ws_auth(
            ws,
            "shop-1",
            "user-1",
            "Shop",
            source="titan",
            timeout=0.05,
        )

        self.assertEqual(pending, [b"pending-business-frame"])
        owner.logger.info.assert_called()

    async def test_titan_auth_rejection_is_not_dispatched(self):
        owner = _lifecycle_harness()
        owner._await_ws_auth = AsyncMock(side_effect=PlatformAuthError("AUTH_REJECTED"))
        ws = _FakeTitanWebSocket(stop_event=owner._stop_event)

        with patch(
            "Channel.pinduoduo.core.pdd_lifecycle.websockets.connect",
            return_value=_FakeConnect(ws),
        ):
            task = asyncio.create_task(
                owner._titan_notification_loop(
                    "shop-1", "user-1", "Shop", "pdd_shop-1_user-1", "secret-token"
                )
            )
            await asyncio.sleep(0.03)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        owner._process_websocket_message_concurrent.assert_not_awaited()
        owner.status_manager.update_status.assert_not_called()
        owner._await_ws_auth.assert_awaited()
        call = owner._await_ws_auth.await_args
        self.assertEqual(call.kwargs.get("source"), "titan")
        self.assertNotIn("secret-token", " ".join(str(c) for c in owner.logger.mock_calls))

    async def test_titan_auth_timeout_raises_platform_auth_error(self):
        owner = _lifecycle_harness()
        ws = _FakeTitanWebSocket(recv_frames=[b"pending-binary-frame"])

        with self.assertRaises(PlatformAuthError) as raised:
            await owner._await_ws_auth(
                ws,
                "shop-1",
                "user-1",
                "Shop",
                source="titan",
                timeout=0.05,
            )

        self.assertEqual(str(raised.exception), "AUTH_TIMEOUT")
        calls = " ".join(str(call) for call in owner.logger.mock_calls)
        self.assertIn("pending_count=1", calls)
        self.assertIn("binary", calls)

    async def test_auth_timeout_diagnostics_do_not_include_frame_content(self):
        owner = _lifecycle_harness()
        ws = _FakeTitanWebSocket(recv_frames=["safe-control-frame-without-credentials"])

        with self.assertRaises(PlatformAuthError):
            await owner._await_ws_auth(
                ws,
                "shop-1",
                "user-1",
                "Shop",
                source="titan",
                timeout=0.05,
            )

        calls = " ".join(str(call) for call in owner.logger.mock_calls)
        self.assertIn("pending_count=1", calls)
        self.assertNotIn("safe-control-frame-without-credentials", calls)

    async def test_titan_auth_timeout_is_not_dispatched(self):
        owner = _lifecycle_harness()
        owner._await_ws_auth = AsyncMock(side_effect=PlatformAuthError("AUTH_TIMEOUT"))
        ws = _FakeTitanWebSocket(stop_event=owner._stop_event)

        with patch(
            "Channel.pinduoduo.core.pdd_lifecycle.websockets.connect",
            return_value=_FakeConnect(ws),
        ):
            task = asyncio.create_task(
                owner._titan_notification_loop(
                    "shop-1", "user-1", "Shop", "pdd_shop-1_user-1", "secret-token"
                )
            )
            await asyncio.sleep(0.03)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        owner._process_websocket_message_concurrent.assert_not_awaited()
        owner.status_manager.update_status.assert_not_called()
        self.assertNotIn("secret-token", " ".join(str(c) for c in owner.logger.mock_calls))

    async def test_authenticated_binary_frame_is_dispatched_once(self):
        owner = _lifecycle_harness()
        processed = []

        async def process(frame, *args):
            processed.append(frame)

        owner._process_websocket_message_concurrent = AsyncMock(side_effect=process)
        auth_ok = json.dumps({"response": "auth", "auth": {"result": "ok"}})
        binary_frame = b"\x00\x01titan.notifyData\x1f\x8b\x08payload"
        ws = _FakeTitanWebSocket(
            recv_frames=[auth_ok], stream_frames=[binary_frame], stop_event=owner._stop_event
        )

        with patch(
            "Channel.pinduoduo.core.pdd_lifecycle.websockets.connect",
            return_value=_FakeConnect(ws),
        ):
            await asyncio.wait_for(
                owner._titan_notification_loop(
                    "shop-1", "user-1", "Shop", "pdd_shop-1_user-1", "secret-token"
                ),
                timeout=0.5,
            )

        self.assertEqual(processed, [binary_frame])
        owner.status_manager.update_status.assert_not_called()
        titan_status = owner.status_manager.record_titan_status
        titan_status.assert_called_with("shop-1", "user-1", ANY)

    async def test_titan_keepalive_is_not_dispatched_to_message_handler(self):
        """Transport keepalives must not become UNKNOWN_PUSH_TYPE messages."""
        owner = _lifecycle_harness()
        processed = []

        async def process(frame, *args):
            processed.append(frame)

        owner._process_websocket_message_concurrent = AsyncMock(side_effect=process)
        auth_ok = json.dumps({"response": "auth", "auth": {"result": "ok"}})
        keepalive = build_titan_keepalive_frame(104)
        business_frame = b"\x00\x01titan.notifyData\x1f\x8b\x08payload"
        ws = _FakeTitanWebSocket(
            recv_frames=[auth_ok],
            stream_frames=[keepalive, business_frame],
            stop_event=owner._stop_event,
        )

        with patch(
            "Channel.pinduoduo.core.pdd_lifecycle.websockets.connect",
            return_value=_FakeConnect(ws),
        ):
            await asyncio.wait_for(
                owner._titan_notification_loop(
                    "shop-1", "user-1", "Shop", "pdd_shop-1_user-1", "secret-token"
                ),
                timeout=0.5,
            )

        self.assertEqual(processed, [business_frame])

    async def test_titan_task_cancellation_closes_socket(self):
        owner = _lifecycle_harness()
        gate = asyncio.Event()
        auth_started = asyncio.Event()

        async def wait_for_auth(*args, **kwargs):
            auth_started.set()
            await gate.wait()

        owner._await_ws_auth = wait_for_auth
        ws = _FakeTitanWebSocket(stop_event=owner._stop_event)
        owner._safe_close_websocket = AsyncMock(side_effect=lambda socket: socket.close())

        with patch(
            "Channel.pinduoduo.core.pdd_lifecycle.websockets.connect",
            return_value=_FakeConnect(ws),
        ):
            task = asyncio.create_task(
                owner._titan_notification_loop(
                    "shop-1", "user-1", "Shop", "pdd_shop-1_user-1", "secret-token"
                )
            )
            await asyncio.wait_for(auth_started.wait(), timeout=0.2)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task

        self.assertTrue(ws.closed)
        owner._process_websocket_message_concurrent.assert_not_awaited()
        owner.status_manager.update_status.assert_not_called()


if __name__ == "__main__":
    unittest.main()
