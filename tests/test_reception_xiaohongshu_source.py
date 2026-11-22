# -*- coding: utf-8 -*-
"""小红书 CDP 托管在 OwnedNativeStoreSource 内的集成点测试。

只测「不依赖 QtWebEngine」的纯逻辑：
  * _owned_xhs 在客户端未开调试端口时如实返回 None（不假 owned）
  * 身份解析后返回契约元组，且同一 sid 复用同一组对象（_same 用 is 比较）
  * shop_id/user_id 缺失时经 CDP 解析并回填 record
  * _dispatch_xhs 失败时走 _failed_request（与 Qt 分支同一失败路径）
"""
from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from core import reception_xiaohongshu_cdp as cdp
from ui.reception_store_source import OwnedNativeStoreSource

SID = "xhs-1"
RECORD_WITH_ID = {
    "session_id": SID, "platform": "xiaohongshu",
    "shop_id": "Cat World", "user_id": "xhs:Cat World",
    "identity_verified": True,
}
RECORD_NO_ID = {
    "session_id": SID, "platform": "xiaohongshu",
    "shop_id": "", "user_id": "", "identity_verified": False,
}


def make_source():
    """绕过 __init__ 的依赖，只装配 _owned_xhs 需要的两处状态。"""
    source = object.__new__(OwnedNativeStoreSource)
    source._xhs_owned = {}
    source.host = SimpleNamespace(_identity_epochs={SID: 7},
                                  registry=mock.MagicMock(),
                                  browsers={})
    return source


class OwnedXhsTests(unittest.TestCase):
    def test_no_debug_port_returns_none(self):
        source = make_source()
        with mock.patch.object(cdp, "discover_port", return_value=None):
            self.assertIsNone(source._owned_xhs(SID, dict(RECORD_WITH_ID)))

    def test_wrong_platform_returns_none(self):
        source = make_source()
        record = dict(RECORD_WITH_ID, platform="douyin")
        self.assertIsNone(source._owned_xhs(SID, record))

    def test_owned_tuple_shape_and_identity(self):
        source = make_source()
        with mock.patch.object(cdp, "discover_port", return_value=9223):
            owned = source._owned_xhs(SID, dict(RECORD_WITH_ID))
        self.assertIsNotNone(owned)
        self.assertEqual(len(owned), 8)
        # epoch 固定 0：托管通道没有 QtWebEngine 页面重载语义，用固定值
        # 保证 _same() 的元组比较稳定（否则会被 host 侧 epoch bump 打漂）。
        self.assertEqual(owned[3], 0)
        self.assertEqual(owned[4], "Cat World")
        self.assertEqual(owned[5], "xhs:Cat World")
        self.assertEqual(owned[7], "xiaohongshu")
        # browser stub 必须让 _new_context 的 loadStarted 判空后安全跳过
        self.assertIsNone(owned[0].view.loadStarted)
        # owned[1] 是 CDP 端点（_dispatch_xhs 从中取 port）
        self.assertEqual(owned[1].port, 9223)

    def test_owned_is_cached_for_same_context(self):
        source = make_source()
        with mock.patch.object(cdp, "discover_port", return_value=9223):
            first = source._owned_xhs(SID, dict(RECORD_WITH_ID))
            second = source._owned_xhs(SID, dict(RECORD_WITH_ID))
        # _same() 用 `is` 比较 owned[0..2]，必须复用同一组对象
        self.assertIs(first, second)
        self.assertIs(first[0], second[0])
        self.assertIs(first[1], second[1])

    def test_cache_survives_host_epoch_bumps(self):
        """host 侧 epoch 变化不得使 owned 失效——那是 QtWebEngine 的页面重载
        计数，托管通道没有页面重载；若纳入缓存键会造成 _same() 恒 False、
        _retire(SCOPE_CHANGED) 无限循环（实测每 15s 一轮 preflight）。"""
        source = make_source()
        with mock.patch.object(cdp, "discover_port", return_value=9223):
            first = source._owned_xhs(SID, dict(RECORD_WITH_ID))
            source.host._identity_epochs[SID] = 8
            second = source._owned_xhs(SID, dict(RECORD_WITH_ID))
        self.assertIs(first, second)
        self.assertEqual(second[3], 0)

    def test_cache_invalidated_when_port_changes(self):
        source = make_source()
        with mock.patch.object(cdp, "discover_port", return_value=9223):
            first = source._owned_xhs(SID, dict(RECORD_WITH_ID))
        with mock.patch.object(cdp, "discover_port", return_value=9224):
            second = source._owned_xhs(SID, dict(RECORD_WITH_ID))
        self.assertIsNot(first, second)
        self.assertEqual(second[1].port, 9224)

    def test_missing_identity_resolved_via_cdp(self):
        source = make_source()
        record = dict(RECORD_NO_ID)
        fake_client = mock.MagicMock()
        fake_client.__enter__.return_value = fake_client
        fake_client.snapshot.return_value = {"title": "Cat World-工作台"}
        with mock.patch.object(cdp, "discover_port", return_value=9223), \
                mock.patch.object(cdp, "EvaCdpClient", return_value=fake_client):
            owned = source._owned_xhs(SID, record)
        self.assertIsNotNone(owned)
        self.assertEqual(owned[4], "Cat World")
        self.assertEqual(owned[5], "xhs:Cat World")
        # record 被回填，后续 tick 不再读页面
        self.assertEqual(record["shop_id"], "Cat World")
        self.assertTrue(record["identity_verified"])

    def test_resolution_failure_returns_none(self):
        source = make_source()
        record = dict(RECORD_NO_ID)
        with mock.patch.object(cdp, "discover_port", return_value=9223), \
                mock.patch.object(cdp, "EvaCdpClient", side_effect=RuntimeError("boom")):
            self.assertIsNone(source._owned_xhs(SID, record))


class DispatchXhsTests(unittest.TestCase):
    @staticmethod
    def _request():
        return SimpleNamespace(context=SimpleNamespace(owned=(None, cdp.EvaEndpoint(9223))))

    def test_dispatch_passes_dict_to_callback(self):
        source = make_source()
        callback = mock.MagicMock()
        fake_client = mock.MagicMock()
        fake_client.evaluate.return_value = {"status": "ACTIVE"}
        with mock.patch.object(cdp, "EvaCdpClient", return_value=fake_client):
            source._dispatch_xhs(SID, self._request(), "script", callback)
        callback.assert_called_once_with({"status": "ACTIVE"})
        fake_client.connect.assert_called_once()
        fake_client.close.assert_called_once()

    def test_dispatch_failure_calls_failed_request(self):
        source = make_source()
        callback = mock.MagicMock()
        request = self._request()
        with mock.patch.object(cdp, "EvaCdpClient", side_effect=RuntimeError("boom")), \
                mock.patch.object(source, "_failed_request") as failed:
            source._dispatch_xhs(SID, request, "script", callback)
        failed.assert_called_once_with(SID, request)
        callback.assert_not_called()

    def test_dispatch_non_dict_becomes_none(self):
        source = make_source()
        callback = mock.MagicMock()
        fake_client = mock.MagicMock()
        fake_client.evaluate.return_value = "not-a-dict"
        with mock.patch.object(cdp, "EvaCdpClient", return_value=fake_client):
            source._dispatch_xhs(SID, self._request(), "script", callback)
        callback.assert_called_once_with(None)


class CaptureXhsTests(unittest.TestCase):
    """_capture_xhs：托管通道用 CDP 端点替代 (browser, page, profile)。"""

    @staticmethod
    def _runtime():
        import types as _types

        from ui.reception_store_runtime import StoreReceptionRuntime
        runtime = mock.MagicMock()
        runtime._capture_xhs = _types.MethodType(StoreReceptionRuntime._capture_xhs, runtime)
        # browsers 为空 -> _capture_xhs 走 discover_port() 回退（真实 host 一定
        # 有该字典，fleet.prepare 会把端点提示端口注入其中）。
        runtime.host = SimpleNamespace(_identity_epochs={SID: 3}, browsers={})
        runtime.controller = SimpleNamespace(_epochs={SID: 2}, core=SimpleNamespace())
        return runtime

    @staticmethod
    def _scope(shop_id="Cat World", user_id="xhs:Cat World"):
        from core.reception_ingress import OwnedIngressScope
        return OwnedIngressScope(
            platform="xiaohongshu", session_id=SID,
            shop_id=shop_id, operator_id=user_id,
            page_url="https://walle.xiaohongshu.com/cstools/seller/dashboard",
            document_epoch="2:renderer", connection_epoch="native-listener-x",
            session_exists=True, identity_verified=True, owned_page=True)

    def _record(self, **overrides):
        record = dict(RECORD_WITH_ID, auto_reply_enabled=True, ai_enabled=True)
        record.update(overrides)
        return record

    def test_capture_returns_endpoint_held(self):
        import ui.reception_store_runtime as runtime_module
        record = self._record()
        runtime = self._runtime()
        with mock.patch.object(runtime_module, "effective_session", return_value=record), \
                mock.patch.object(cdp, "discover_port", return_value=9223):
            scope, generation, held = runtime._capture_xhs(
                SID, self._scope(), 5, ("pdd_native_delivery", True))
        self.assertEqual(generation, 5)
        # held[0]/[1] 都是端点 -> controller._page 会转成 CdpPageAdapter
        self.assertEqual(held[0].port, 9223)
        self.assertIs(held[0], held[1])
        self.assertIsNone(held[2])
        # held[3] 必须与 owned[3] 一致（固定 0），否则 _current() 判定漂移
        self.assertEqual(held[3], 0)
        self.assertEqual(held[4], 2)

    def test_capture_rejects_when_client_not_running(self):
        import ui.reception_store_runtime as runtime_module
        runtime = self._runtime()
        with mock.patch.object(runtime_module, "effective_session", return_value=self._record()), \
                mock.patch.object(cdp, "discover_port", return_value=None):
            with self.assertRaises(ValueError) as ctx:
                runtime._capture_xhs(SID, self._scope(), 5, ())
        self.assertIn("page_unverified", str(ctx.exception))

    def test_capture_rejects_when_auto_reply_disabled(self):
        import ui.reception_store_runtime as runtime_module
        runtime = self._runtime()
        record = self._record(auto_reply_enabled=False)
        with mock.patch.object(runtime_module, "effective_session", return_value=record), \
                mock.patch.object(cdp, "discover_port", return_value=9223):
            with self.assertRaises(ValueError) as ctx:
                runtime._capture_xhs(SID, self._scope(), 5, ())
        self.assertIn("binding_unverified", str(ctx.exception))

    def test_capture_rejects_identity_mismatch(self):
        import ui.reception_store_runtime as runtime_module
        runtime = self._runtime()
        record = self._record(shop_id="Other Shop")
        with mock.patch.object(runtime_module, "effective_session", return_value=record), \
                mock.patch.object(cdp, "discover_port", return_value=9223):
            with self.assertRaises(ValueError):
                runtime._capture_xhs(SID, self._scope(), 5, ())


if __name__ == "__main__":
    unittest.main()
