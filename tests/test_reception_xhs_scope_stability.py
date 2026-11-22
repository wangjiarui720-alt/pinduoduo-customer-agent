"""小红书 scope 稳定性回归（141 轮遗留：current_scope same=False 最后一环）。

契约（ui/reception_store_source.py）：
1. `_owned_xhs` 缓存命中必须返回同一对象（身份三元组 shop/user/port 决定，
   端口漂移/标题抖动不得重建缓存对象）；
2. 缓存未命中时按 record 身份重建（identity_verified=True 时不重绑 registry），
   每次 `_xhs_owned[sid]` 都要更新为新对象（下个 tick 回到对象稳定态）；
3. `_xhs_scope_matches` 托管通道走「注册身份 + 端点端口」值比较：owned 被重建
   （新对象、身份字段值全等）时 current_scope 仍为 True。
"""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from core.reception_xiaohongshu_cdp import EvaEndpoint
from ui import reception_store_source as src


def _record(shop_id="Cat World", user_id="xhs:Cat World"):
    return {"platform": "xiaohongshu", "identity_verified": True,
            "shop_id": shop_id, "user_id": user_id}


def _fake_host(record_shop="Cat World", record_user="xhs:Cat World",
               hint_port=9223):
    return SimpleNamespace(
        browsers={"s1": SimpleNamespace(port=hint_port)},
        registry=SimpleNamespace(get=lambda sid: _record(record_shop, record_user)),
    )


class XhsScopeStabilityTests(unittest.TestCase):
    def _coordinator(self, **host_kwargs):
        c = src.OwnedNativeStoreSource.__new__(src.OwnedNativeStoreSource)
        c.logger = MagicMock()
        c._xhs_owned = {}
        c.host = _fake_host(**host_kwargs)
        return c

    def test_cache_hit_returns_identical_object(self):
        """缓存命中（shop/user/port 全匹配）返回同一对象，不重建。"""
        c = self._coordinator()
        first = (object(), EvaEndpoint(port=9223), None, 0,
                 "Cat World", "xhs:Cat World", "https://walle", "xiaohongshu")
        c._xhs_owned["s1"] = first
        self.assertIs(c._owned_xhs("s1", _record()), first)

    def test_cache_miss_rebuilds_and_updates_cache(self):
        """无缓存：按 record 身份重建（不碰 registry 绑定，已验证）。"""
        c = self._coordinator()
        owned = c._owned_xhs("s1", _record())
        self.assertIsNotNone(owned)
        self.assertEqual(owned[4], "Cat World")
        self.assertEqual(owned[5], "xhs:Cat World")
        self.assertEqual(owned[1].port, 9223)
        self.assertEqual(owned[7], "xiaohongshu")
        self.assertIs(c._xhs_owned["s1"], owned)

    def test_identity_drift_rebuilds_with_new_record_identity(self):
        """record 身份与缓存不一致（店铺行变更）：按新 record 身份重建并更新缓存，
        绝不伪装旧身份；identity_verified=True 不触发 registry 重绑。"""
        registry = MagicMock()
        c = self._coordinator()
        c.host = SimpleNamespace(
            browsers={"s1": SimpleNamespace(port=9223)}, registry=registry)
        c._xhs_owned["s1"] = (object(), EvaEndpoint(port=9223), None, 0,
                              "Cat World", "xhs:Cat World", "u", "xiaohongshu")
        owned = c._owned_xhs("s1", _record(shop_id="Other Shop",
                                           user_id="xhs:Other Shop"))
        self.assertEqual(owned[4], "Other Shop")
        self.assertEqual(owned[5], "xhs:Other Shop")
        self.assertIs(c._xhs_owned["s1"], owned)
        registry.bind_verified_identity.assert_not_called()

    def test_scope_matches_accepts_rebuilt_owned_with_equal_identity(self):
        """owned 重建（新对象、身份字段全等）：值比较兜底必须为 True。"""
        c = self._coordinator()
        rebuilt = (object(), EvaEndpoint(port=9223), None, 0,
                   "Cat World", "xhs:Cat World", "u2", "xiaohongshu")
        self.assertTrue(c._xhs_scope_matches("s1", rebuilt))

    def test_scope_matches_rejects_port_drift(self):
        """端点端口漂移：判定 False（真值漂移，应 retire）。"""
        c = self._coordinator()
        drifted = (object(), EvaEndpoint(port=9224), None, 0,
                   "Cat World", "xhs:Cat World", "u", "xiaohongshu")
        self.assertFalse(c._xhs_scope_matches("s1", drifted))

    def test_scope_same_true_for_rebuilt_owned(self):
        """端到端：_scope_same 对「重建但身份全等」的 owned 返回 True。"""
        c = self._coordinator()
        old = (object(), EvaEndpoint(port=9223), None, 0,
               "Cat World", "xhs:Cat World", "u", "xiaohongshu")
        new = (object(), EvaEndpoint(port=9223), None, 0,
               "Cat World", "xhs:Cat World", "u", "xiaohongshu")
        self.assertIsNot(old, new)
        self.assertFalse(c._same(old, new))
        self.assertTrue(c._scope_same("s1", old, new))


if __name__ == "__main__":
    unittest.main()
